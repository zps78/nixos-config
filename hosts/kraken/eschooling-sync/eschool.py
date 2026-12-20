#!/usr/bin/env python3
"""School platform (annual calendar) -> Nextcloud calendar (two-way synced with Google by vdirsyncer).

  eschool.py sync [--dry-run]       log in, fetch the current school year, mirror it into the
                                    calendar (lessons, assessments with reminders, holidays, breaks)
  eschool.py colors                 give the bot's events their colour in Google (CalDAV can't)
  eschool.py google-cleanup [--dry-run]   delete the old API-made copies (marker source=kraken-eschool)

The bot only writes Nextcloud and only its own events (eschool-*.ics). An event of ours that
someone edited (title, times, description, location - in Nextcloud or in Google, which syncs
back) is never touched again; one someone deleted is never re-added. If the school later
changes or cancels such an event: ntfy.

Private details (platform URL, school address, calendar) come from a JSON config:
$ESCHOOL_CONFIG or the systemd credential "config":
  {"base": "https://...", "location": "<address the car/maps understand>",
   "calendar": "school", "calendar_name": "School",
   "alarms": ["-P2D", "-P1D"], "google": {"calendar_id": "..."}}
Login: $ESCHOOL_LOGIN or credential "login" (line 1 username, line 2 password).
Nextcloud: NEXTCLOUD_URL / NEXTCLOUD_USER, password from credential "nextcloud".
Google (colors, google-cleanup): OAuth client credential "google-client" + vdirsyncer's
token file $GOOGLE_TOKEN_FILE (read only; we refresh our own access token).
"""
import base64, hashlib, html, http.cookiejar, json, os, re, sys, time, urllib.error, urllib.parse, urllib.request
import xml.etree.ElementTree as ET
from xml.sax.saxutils import escape as xesc
from pathlib import Path

CREDS = os.environ.get("CREDENTIALS_DIRECTORY", "/nonexistent")
cred = lambda env, name: Path(os.environ.get(env) or os.path.join(CREDS, name))
CFG = json.loads(cred("ESCHOOL_CONFIG", "config").read_text())
B = CFG["base"].rstrip("/")
UA = "eschooling-sync/1.0 (personal calendar)"
STATE = Path(os.environ.get("ESCHOOL_STATE", "/var/lib/eschooling-sync"))
TZ = "Europe/Lisbon"
ALARMS = CFG.get("alarms", ["-P2D", "-P1D"])   # assessments: 48 h and 24 h before
COLORS = {"lesson": "gray", "assessment": "red", "holiday": "green", **CFG.get("colors", {})}
# short titles for the phone (CFG "short_subjects" / "short_types"); anything unlisted keeps its name
SHORT_SUBJ = CFG.get("short_subjects", {})
SHORT_TYPE = CFG.get("short_types", {})
short_subj = lambda n: SHORT_SUBJ.get(n, n)
short_type = lambda n: SHORT_TYPE.get(n, n)
SKIP = set(CFG.get("skip_subjects", []))                                  # e.g. optional tutoring
CATEGORIES = set(CFG.get("day_categories", ["Interruption"]))           # all-day items: breaks; "FreeDay" = holidays


# ---------------------------------------------------------------- school platform

class School:
    def __init__(self):
        self.cj = http.cookiejar.CookieJar()
        self.op = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(self.cj))
        self.op.addheaders = [("User-Agent", UA)]

    def get(self, path, **kw):
        with self.op.open(B + path, timeout=60, **kw) as r:
            return r.url, r.read().decode(errors="replace")

    def login(self):
        user, pw = cred("ESCHOOL_LOGIN", "login").read_text().splitlines()[:2]
        _, html = self.get("/Account/Login")
        m = re.search(r'name="__RequestVerificationToken" type="hidden" value="([^"]+)"', html)
        if not m:
            raise RuntimeError("login page changed: no verification token")
        form = {"ReturnUrl": "", "SchoolId": "", "Lang": "pt-PT", "Email": user, "password": pw,
                "__RequestVerificationToken": m.group(1)}
        url, _ = self.get("/Account/Login", data=urllib.parse.urlencode(form).encode())
        if "/Account/Login" in url:
            raise SystemExit("school login refused - check the username/password secret")

    def year(self):
        _, html = self.get("/Schedule")
        m = re.search(r"id='ScholarYearId' type='hidden' value='([0-9a-fA-F-]{36})'", html) \
            or re.search(r"_scholarYearId = '([0-9a-fA-F-]{36})'", html)
        if not m:
            raise RuntimeError("schedule page changed: no school year id")
        return m.group(1)

    def calendar(self, year, summaries):
        q = urllib.parse.urlencode({"scholarYearId": year, "includeSummaries": "true" if summaries else "false"})
        _, body = self.get(f"/Schedule/GetAnnualCalendarData?{q}")
        return json.loads(body)


# ---------------------------------------------------------------- items -> events

def uid_of(*parts):
    return "eschool-" + hashlib.sha1("|".join(str(p) for p in parts).encode()).hexdigest()[:20]


def hms(iso):
    return iso[:19].replace("-", "").replace(":", "")


def day_after(iso):
    t = time.mktime(time.strptime(iso[:10] + " 12", "%Y-%m-%d %H")) + 86400
    return time.strftime("%Y%m%d", time.localtime(t))


def room(o):
    r = (o.get("classRoomName") or "").strip()
    return re.sub(r"\s*\(\d+\)$", "", r)          # "Sala de Aula 22 (22)" -> "Sala de Aula 22"


def short_room(o):
    m = re.search(r"(\d+)\s*$", room(o))
    return f"S{m.group(1)}" if m else room(o)     # "Sala de Aula 22" -> "S22"


def details(o, *extra):
    parts = [p for p in (*extra, o.get("teacherName") and f"Prof. {o['teacherName'].strip()}", room(o),
                         (o.get("details") or "").strip()) if p]
    return " · ".join(parts)


def build(evals, full):
    """evals: the plain view (all assessments); full: the view with lessons. -> {uid: event}
    The platform lists every assessment at a placeholder time (08:00/08:30, the start of the
    school day), not when it happens: an assessment takes over its subject's class block that
    day (the lesson event is replaced); with no such class that day it becomes all-day."""
    loc = CFG.get("location", "")
    lessons = {}
    for o in full:
        cat = o.get("category")
        if cat in ("Summary", "TeacherActivity"):          # lessons, study room, tutoring
            subj = (o.get("courseName") or o.get("title") or "").strip()
            if subj in SKIP:
                continue                                    # optional sessions he doesn't attend
            title = short_subj(subj)                        # room, teacher, full name -> description
            extra = o.get("evaluationTitle") if o.get("hasEvaluation") else None
            extra = " · ".join(x for x in ((subj if title != subj else None), extra) if x) or None
            lessons[uid_of("lesson", o["start"][:16], subj)] = dict(
                summary=title, subj=subj, info=details(o), start=hms(o["start"]), end=hms(o["end"]), allday=False,
                desc=details(o, extra), loc=loc, transp="OPAQUE", color=COLORS["lesson"])
    ev = merge_blocks(lessons)                              # back-to-back periods -> one block
    for o in (o for o in evals if o.get("category") == "Evaluation"):
        kind = (o.get("examTypeName") or o.get("evaluationTitle") or o.get("title") or "Avaliação").strip()
        subj = (o.get("courseName") or "").strip()
        title = f"{short_type(kind)} {short_subj(subj)}".strip()     # e.g. "Teste Mat"
        day = o["start"][:10].replace("-", "")
        block = sorted((e["start"], u) for u, e in ev.items()
                       if not e.get("alarms") and not e["allday"] and e.get("subj") == subj and e["start"][:8] == day)
        u = uid_of("eval", o["start"][:16], subj, kind)
        if block:
            lu = block[0][1]
            les = ev.pop(lu)                                # the class slot becomes the assessment
            ev[u] = dict(summary=title, start=les["start"], end=les["end"], allday=False,
                         desc=" · ".join(p for p in (f"{kind}: {subj}", les.get("info")) if p), loc=loc,
                         transp="OPAQUE", color=COLORS["assessment"], alarms=ALARMS)
        else:
            ev[u] = dict(summary=title, start=day, end=None, allday=True,
                         desc=" · ".join(p for p in (f"{kind}: {subj}", details(o)) if p), loc=loc,
                         transp="OPAQUE", color=COLORS["assessment"], alarms=ALARMS)
    for o in full:
        cat = o.get("category")
        if cat in CATEGORIES:                               # school breaks (holidays: off by default): free
            u = uid_of(cat, o["start"][:10], o.get("title"))
            label = "Férias" if cat == "Interruption" else "Sem aulas"
            ev[u] = dict(summary=f"{label}: {o.get('title', '').strip()}", start=o["start"][:10].replace("-", ""),
                         end=day_after(o["end"] or o["start"]), allday=True, desc="", transp="TRANSPARENT",
                         color=COLORS["holiday"])
    # fixed dates from outside the platform (e.g. national exams, results): CFG "fixed_events"
    # [{"summary", "start": "YYYYMMDD[THHMMSS]", "end", "color", "desc", "alarms": bool, "free": bool}]
    for f in CFG.get("fixed_events", []):
        allday = "T" not in f["start"]
        u = uid_of("fixed", f["summary"], f["start"])
        ev[u] = dict(summary=f["summary"], start=f["start"], end=f.get("end"), allday=allday, desc=f.get("desc", ""),
                     loc="" if allday else loc, transp="TRANSPARENT" if f.get("free") else "OPAQUE",
                     color=f.get("color"), **({"alarms": ALARMS} if f.get("alarms") else {}))
    for e in ev.values():
        e.pop("subj", None)
        e.pop("info", None)
    return ev


def merge_blocks(ev):
    """Back-to-back periods of the same class (same subject, teacher, room) -> one event. The
    platform marks only one period of a double with an assessment, so that marker (desc) must
    not keep the two apart."""
    out, cur = {}, None
    for start, u in sorted((e["start"], u) for u, e in ev.items()):
        e = ev[u]
        c = out.get(cur)
        if c and c["end"] == e["start"] and c["summary"] == e["summary"] and c.get("info", c["desc"]) == e.get("info", e["desc"]):
            c["end"] = e["end"]                    # extend the block; its uid stays the first period's
            continue
        out[u] = dict(e)
        cur = u
    return out


VTIMEZONE = """BEGIN:VTIMEZONE
TZID:Europe/Lisbon
BEGIN:STANDARD
DTSTART:19701025T020000
RRULE:FREQ=YEARLY;BYMONTH=10;BYDAY=-1SU
TZOFFSETFROM:+0100
TZOFFSETTO:+0000
TZNAME:WET
END:STANDARD
BEGIN:DAYLIGHT
DTSTART:19700329T010000
RRULE:FREQ=YEARLY;BYMONTH=3;BYDAY=-1SU
TZOFFSETFROM:+0000
TZOFFSETTO:+0100
TZNAME:WEST
END:DAYLIGHT
END:VTIMEZONE"""


def esc(s):
    return s.replace("\\", r"\\").replace(";", r"\;").replace(",", r"\,").replace("\n", r"\n")


def unesc(v):
    return re.sub(r"\\(.)", lambda m: "\n" if m.group(1) in "nN" else m.group(1), v)


def fold(line):
    """Google's folding: 75 characters (not octets), continuations " " + 75."""
    return [line[:75]] + [" " + line[i:i + 75] for i in range(75, len(line), 75)]


def end_of(e):
    if e["allday"]:
        st = e["start"][:8]
        return e["end"] or day_after(f"{st[:4]}-{st[4:6]}-{st[6:8]}")
    return e["end"]


def to_ics(uid, e):
    """Byte-for-byte the shape Google's CalDAV gives back (X-WR-TIMEZONE, SEQUENCE:0, empty
    DESCRIPTION/LOCATION, its reminder text, its folding): vdirsyncer compares content hashes,
    so any difference would make every event bounce back from Google (without its COLOR, which
    Google drops and our patched vdirsyncer ignores)."""
    if e["allday"]:
        when = [f"DTSTART;VALUE=DATE:{e['start'][:8]}", f"DTEND;VALUE=DATE:{end_of(e)}"]
    else:
        when = [f"DTSTART;TZID={TZ}:{e['start']}", f"DTEND;TZID={TZ}:{e['end']}"]
    alarms = []
    for trig in e.get("alarms", []):
        alarms += ["BEGIN:VALARM", "ACTION:DISPLAY", "DESCRIPTION:This is an event reminder", f"TRIGGER:{trig}", "END:VALARM"]
    props = [f"UID:{uid}", "DTSTAMP:" + time.strftime("%Y%m%dT%H%M%SZ", time.gmtime()), *when,
             f"SUMMARY:{esc(e['summary'])}", f"DESCRIPTION:{esc(e.get('desc') or '')}", f"LOCATION:{esc(e.get('loc') or '')}",
             "SEQUENCE:0", *([f"COLOR:{e['color']}"] if e.get("color") else []),
             f"STATUS:{e.get('status', 'CONFIRMED')}",                  # no status = "tentative" in some apps (Tesla)
             f"TRANSP:{e['transp']}"]
    lines = ["BEGIN:VCALENDAR", "VERSION:2.0", "PRODID:-//kraken//eschooling-sync//EN", "CALSCALE:GREGORIAN",
             f"X-WR-TIMEZONE:{TZ}", *([] if e["allday"] else VTIMEZONE.split("\n")),
             "BEGIN:VEVENT", *[f for p in props for f in fold(p)], *alarms, "END:VEVENT", "END:VCALENDAR"]
    return "\r\n".join(lines) + "\r\n"


def vevent(ics):
    """The first VEVENT's own properties {NAME: raw value} (unfolded; alarms skipped)."""
    props, inside, depth = {}, False, 0
    for l in re.sub(r"\r?\n[ \t]", "", ics).splitlines():
        if not inside:
            inside = l == "BEGIN:VEVENT"
        elif l.startswith("BEGIN:"):
            depth += 1
        elif l.startswith("END:"):
            if not depth:
                break
            depth -= 1
        elif not depth:
            name, _, val = l.partition(":")
            props.setdefault(name.split(";")[0].upper(), val)
    return props


def fields(e):
    """What a person sees and might edit: title, start, end, description, location."""
    return (e["summary"], e["start"][:8] if e["allday"] else e["start"], end_of(e), e.get("desc") or "", e.get("loc") or "")


def fields_ics(ics):
    p = vevent(ics)
    return (unesc(p.get("SUMMARY", "")), p.get("DTSTART", ""), p.get("DTEND", ""),
            unesc(p.get("DESCRIPTION", "")), unesc(p.get("LOCATION", "")))


# ---------------------------------------------------------------- Nextcloud

class CalDAV:
    def __init__(self):
        base = os.environ.get("NEXTCLOUD_URL", "").rstrip("/")
        user = os.environ.get("NEXTCLOUD_USER", "zp")
        pw = cred("NEXTCLOUD_PASSWORD_FILE", "nextcloud").read_text().strip()
        self.base, self.auth = base, "Basic " + base64.b64encode(f"{user}:{pw}".encode()).decode()
        self.cal = f"/remote.php/dav/calendars/{user}/{CFG.get('calendar', 'school')}/"

    def req(self, method, path, body=None, headers=None, ok=(200, 201, 204, 207)):
        r = urllib.request.Request(self.base + path, method=method, data=body.encode() if body else None,
                                   headers={"Authorization": self.auth, "User-Agent": UA, **(headers or {})})
        try:
            with urllib.request.urlopen(r, timeout=60) as resp:
                return resp.status, resp.read().decode(errors="replace")
        except urllib.error.HTTPError as e:
            if e.code in ok:
                return e.code, e.read().decode(errors="replace")
            raise RuntimeError(f"Nextcloud {method} {path}: HTTP {e.code}")

    def ensure(self):
        name = CFG.get("calendar_name", "School")
        st, xml = self.req("PROPFIND", self.cal, '<?xml version="1.0"?><d:propfind xmlns:d="DAV:"><d:prop><d:displayname/></d:prop></d:propfind>',
                           {"Depth": "0", "Content-Type": "application/xml"}, ok=(207, 404))
        if st == 404:
            self.req("MKCALENDAR", self.cal, f"""<?xml version="1.0" encoding="utf-8"?>
<c:mkcalendar xmlns:d="DAV:" xmlns:c="urn:ietf:params:xml:ns:caldav"><d:set><d:prop>
<d:displayname>{xesc(name)}</d:displayname>
<c:supported-calendar-component-set><c:comp name="VEVENT"/></c:supported-calendar-component-set>
</d:prop></d:set></c:mkcalendar>""", {"Content-Type": "application/xml"})
            print("created calendar", self.cal)
            return
        m = re.search(r"<d:displayname>([^<]*)</d:displayname>", xml)
        if m and html.unescape(m.group(1)) != name:                     # renamed in the config
            self.req("PROPPATCH", self.cal, f"""<?xml version="1.0" encoding="utf-8"?>
<d:propertyupdate xmlns:d="DAV:"><d:set><d:prop><d:displayname>{xesc(name)}</d:displayname></d:prop></d:set></d:propertyupdate>""",
                     {"Content-Type": "application/xml"})
            print(f"calendar renamed: {html.unescape(m.group(1))} -> {name}")

    def items(self):
        """{uid: (etag, ics)} of the bot's own events (eschool-*.ics) as they are now."""
        _, body = self.req("REPORT", self.cal, '<?xml version="1.0"?><c:calendar-query xmlns:d="DAV:" xmlns:c="urn:ietf:params:xml:ns:caldav">'
                           '<d:prop><d:getetag/><c:calendar-data/></d:prop><c:filter><c:comp-filter name="VCALENDAR"/></c:filter></c:calendar-query>',
                           {"Depth": "1", "Content-Type": "application/xml"})
        ns = {"d": "DAV:", "c": "urn:ietf:params:xml:ns:caldav"}
        out = {}
        for r in ET.fromstring(body).findall("d:response", ns):
            name = urllib.parse.unquote(r.findtext("d:href", "", ns).rstrip("/").split("/")[-1])
            if name.startswith("eschool-") and name.endswith(".ics"):
                out[name[:-4]] = (r.findtext(".//d:getetag", "", ns), r.findtext(".//c:calendar-data", "", ns))
        return out

    def put(self, uid, ics, etag=None, new=False):
        """False if the event changed (or appeared) since we read it - nothing written then."""
        h = {"Content-Type": "text/calendar; charset=utf-8",
             **({"If-Match": etag} if etag else {"If-None-Match": "*"} if new else {})}
        st, _ = self.req("PUT", self.cal + uid + ".ics", ics, h, ok=(200, 201, 204, 412))
        return st != 412

    def delete(self, uid, etag=None):
        self.req("DELETE", self.cal + uid + ".ics", headers={"If-Match": etag} if etag else None, ok=(200, 204, 404, 412))


def ntfy(title, body):
    server, tf = os.environ.get("NTFY_SERVER", ""), cred("NTFY_TOPIC_FILE", "ntfy-topic")
    if not server or not tf.exists():
        print("ntfy (not configured):", title, "|", body.replace("\n", " | "))
        return
    r = urllib.request.Request(f"{server}/{tf.read_text().strip()}", data=body.encode(),
                               headers={"Title": title, "Tags": "school", "User-Agent": UA})
    try:
        urllib.request.urlopen(r, timeout=20).close()
    except Exception as e:
        print("ntfy failed:", e)


# ---------------------------------------------------------------- Google Calendar (colours, cleanup)
# The two-way copy itself is vdirsyncer's job (CalDAV). Google's CalDAV drops COLOR, so the
# bot's events get their colour through the Calendar API, as the calendar's owner (the OAuth
# sign-in vdirsyncer uses; owner changes send no "changed event" mails). A colour change only
# bumps LAST-MODIFIED, which vdirsyncer ignores: it doesn't travel back.

GCOLOR = {"gray": "8", "red": "11", "green": "10", "yellow": "5", "orange": "6"}   # Graphite, Tomato, Basil, Banana, Tangerine


class Google:
    API = "https://www.googleapis.com/calendar/v3"

    def __init__(self, cal_id):
        c = json.loads(cred("GOOGLE_CLIENT", "google-client").read_text())["installed"]
        t = json.loads(Path(os.environ.get("GOOGLE_TOKEN_FILE", "/var/lib/family-calendar-sync/google-token.json")).read_text())
        body = urllib.parse.urlencode({"client_id": c["client_id"], "client_secret": c["client_secret"],
                                       "refresh_token": t["refresh_token"], "grant_type": "refresh_token"}).encode()
        with urllib.request.urlopen(urllib.request.Request("https://oauth2.googleapis.com/token", data=body), timeout=30) as r:
            self.token = json.load(r)["access_token"]
        self.cal = urllib.parse.quote(cal_id, safe="")

    def req(self, method, path, body=None, ok=()):
        for attempt in range(6):
            sep = "&" if "?" in path else "?"
            r = urllib.request.Request(f"{self.API}/calendars/{self.cal}/events{path}{sep}sendUpdates=none", method=method,
                                       data=json.dumps(body).encode() if body is not None else None,
                                       headers={"Authorization": "Bearer " + self.token, "Content-Type": "application/json",
                                                "User-Agent": UA})
            try:
                with urllib.request.urlopen(r, timeout=60) as resp:
                    data = resp.read()
                    return resp.status, json.loads(data) if data else None
            except urllib.error.HTTPError as e:
                if e.code in ok:
                    return e.code, None
                if e.code in (403, 429, 500, 503) and attempt < 5:   # rate limits / hiccups: back off
                    time.sleep(2 ** attempt)
                    continue
                raise RuntimeError(f"Google {method} {path[:60]}: HTTP {e.code} {e.read()[:200]!r}")

    def events(self, **q):
        q = {"maxResults": "2500", "fields": "items(id,iCalUID,colorId),nextPageToken", **q}
        while True:
            _, page = self.req("GET", "?" + urllib.parse.urlencode(q))
            yield from page.get("items", [])
            if not page.get("nextPageToken"):
                return
            q["pageToken"] = page["nextPageToken"]


def cmd_colors():
    """The bot's events (by uid, colour from its own state) -> matching Google colour."""
    st = json.loads((STATE / "events.json").read_text())
    want = {u: GCOLOR.get(e.get("color")) for u, e in [*st["events"].items(), *st.get("handsoff", {}).items()] if e}
    g = Google(CFG["google"]["calendar_id"])
    n = 0
    for ev in g.events():
        c = want.get(ev.get("iCalUID"))
        if c and ev.get("colorId") != c:
            g.req("PATCH", "/" + ev["id"], {"colorId": c})
            n += 1
    print(f"colours: {n} set")


def cmd_google_cleanup(dry=False):
    """Delete the copies the old one-way mirror made through the API (marker source=kraken-eschool)."""
    g = Google(CFG["google"]["calendar_id"])
    old = list(g.events(privateExtendedProperty="source=kraken-eschool"))
    print(f"{len(old)} old mirror copies" + (" (dry run)" if dry else ""))
    if not dry:
        for ev in old:
            g.req("DELETE", "/" + ev["id"], ok=(404, 410))
        print("deleted")


# ---------------------------------------------------------------- sync

def when(e):
    return time.strftime("%a %d %b %H:%M", time.strptime(e["start"][:13], "%Y%m%dT%H%M")) if "T" in e["start"] \
        else time.strftime("%a %d %b", time.strptime(e["start"][:8], "%Y%m%d"))


def cmd_sync(dry=False):
    s = School()
    s.login()
    year = s.year()
    evals, full = s.calendar(year, False), s.calendar(year, True)
    new = build(evals, full)
    lessons = sum(1 for e in new.values() if not e["allday"] and not e.get("alarms"))
    if not lessons:
        raise RuntimeError("no lessons returned - nothing changed")     # never wipe the calendar on a bad reply
    for e in new.values():
        e["fmt"] = 3                       # event format version: bumping it rewrites every event once

    STATE.mkdir(parents=True, exist_ok=True)
    sf = STATE / "events.json"
    st = json.loads(sf.read_text()) if sf.exists() else {}
    old = st.get("events")                 # what we last wrote, per event we still manage (None: first run)
    oldev = old or {}
    handsoff = st.get("handsoff", {})      # uid -> school version last seen (None: school cancelled it);
    deleted = st.get("deleted", {})        #   edited / deleted by hand: never written again
    mine = lambda u: u not in handsoff and u not in deleted
    if dry:
        kinds = {}
        for e in new.values():
            k = "assessment" if e.get("alarms") else "holiday/break" if e["allday"] else "lesson"
            kinds[k] = kinds.get(k, 0) + 1
        print(kinds, f"- {len(handsoff)} hands-off, {len(deleted)} deleted by hand;",
              f"would write {sum(1 for u in new if mine(u) and oldev.get(u) != new[u])}")
        for u, e in sorted(new.items(), key=lambda kv: kv[1]["start"])[:12]:
            print(" ", e["start"], e["summary"], "|", e.get("desc", ""))
        return

    dav = CalDAV()
    dav.ensure()
    cur = dav.items()

    # what people did since the last run (in Nextcloud, or in Google and synced back)
    missing = [u for u in oldev if u not in cur]
    if len(missing) > max(40, len(oldev) // 10):
        raise RuntimeError(f"{len(missing)} of {len(oldev)} events gone from the calendar at once - "
                           "not taking that as deleted by hand; nothing changed")
    for u in missing:
        deleted[u] = oldev[u]
    edited = [u for u in oldev if u in cur and fields_ics(cur[u][1]) != fields(oldev[u])]
    for u in edited:
        handsoff[u] = oldev[u]
    if missing or edited:
        print(f"by hand since the last run: {len(edited)} edited, {len(missing)} deleted - left alone from now on")

    written, wrote, removed, raced = {}, 0, 0, 0
    for u, e in new.items():
        if not mine(u):
            continue
        if u in cur and u in oldev and oldev[u] == e:
            written[u] = e
            continue
        ok = dav.put(u, to_ics(u, e), etag=cur[u][0]) if u in cur else dav.put(u, to_ics(u, e), new=True)
        if ok:
            written[u], wrote = e, wrote + 1
        else:                               # edited in the moment between reading and writing
            raced += 1
            if u in oldev:
                written[u] = oldev[u]       # next run sees the edit against what we wrote
    for u in oldev:
        if mine(u) and u not in new and u in cur:
            dav.delete(u, cur[u][0])        # the school dropped it
            removed += 1
    for u in cur:
        if u not in oldev and u not in new and mine(u):
            dav.delete(u, cur[u][0])        # strays (e.g. a run that died before saving its state)

    # the school changed or cancelled an event that a person had edited/deleted: tell them
    today = time.strftime("%Y%m%d")
    notes = []
    for book, how in ((handsoff, "edited by hand - left as is"), (deleted, "deleted by hand - not re-added")):
        for u, seen in list(book.items()):
            if seen is None:
                continue
            now = new.get(u)
            if now is not None and fields(now) == fields(seen):
                continue
            book[u] = now
            if max(seen["start"][:8], (now or seen)["start"][:8]) < today or (now is None and book is deleted):
                continue
            notes.append(f"cancelled: {seen['summary']} - {when(seen)} ({how})" if now is None else
                         f"changed: {seen['summary']} - {when(seen)} -> {now['summary']} - {when(now)} ({how})")

    tmp = sf.with_suffix(".tmp")
    tmp.write_text(json.dumps({"events": written, "handsoff": handsoff, "deleted": deleted, "updated": int(time.time())}))
    os.replace(tmp, sf)
    print(f"synced {len(written)} events ({wrote} written, {removed} deleted{f', {raced} edited meanwhile' if raced else ''});",
          f"{len(handsoff)} hands-off, {len(deleted)} deleted by hand")
    if notes:
        ntfy(f"School changed edited events ({len(notes)})", "\n".join(notes))

    # new / moved / cancelled assessments from today on -> ntfy (not on the first run)
    if old is None:
        return
    lines = []
    for u in sorted({u for u in set(new) | set(oldev) if mine(u)}, key=lambda u: (new.get(u) or oldev[u])["start"]):
        a, b = oldev.get(u), new.get(u)
        e = b or a
        if not e.get("alarms") or e["start"][:8] < today or (a and b and (a["summary"], a["start"]) == (b["summary"], b["start"])):
            continue
        lines.append(f"{'new' if not a else 'cancelled' if not b else 'changed'}: {e['summary']} - {when(e)}")
    if lines:
        ntfy(f"School assessments ({len(lines)})", "\n".join(lines))


if __name__ == "__main__":
    cmd = sys.argv[1] if len(sys.argv) > 1 else ""
    if cmd == "colors":
        cmd_colors()
    elif cmd == "google-cleanup":
        cmd_google_cleanup(dry="--dry-run" in sys.argv)
    elif cmd == "sync":
        GRACE_H = 12                                        # runs every 6 h: alert after ~2 failed runs
        failing = STATE / "failing-since"
        try:
            cmd_sync(dry="--dry-run" in sys.argv)
            failing.unlink(missing_ok=True)
        except SystemExit:
            raise
        except Exception as e:
            STATE.mkdir(parents=True, exist_ok=True)
            since = float(failing.read_text()) if failing.exists() else time.time()
            failing.write_text(str(since))
            if (time.time() - since) / 3600 >= GRACE_H:
                raise SystemExit(f"sync failing for {(time.time() - since) / 3600:.1f} h: {e!r}")
            print(f"sync failed ({e!r}); retrying next run")
    else:
        raise SystemExit(__doc__)

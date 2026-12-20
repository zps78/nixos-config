#!/usr/bin/env python3
"""School platform (annual calendar) -> Nextcloud calendar.

  eschool.py sync [--dry-run]   log in, fetch the current school year, mirror it into the
                                calendar (lessons, assessments with reminders, holidays, breaks)

Private details (platform URL, school address, calendar) come from a JSON config:
$ESCHOOL_CONFIG or the systemd credential "config":
  {"base": "https://...", "location": "<address the car/maps understand>",
   "calendar": "school", "calendar_name": "School",
   "alarms": ["-P2D", "-P1D"]}
Login: $ESCHOOL_LOGIN or credential "login" (line 1 username, line 2 password).
Nextcloud: NEXTCLOUD_URL / NEXTCLOUD_USER, password from credential "nextcloud".
"""
import base64, hashlib, http.cookiejar, json, os, re, sys, time, urllib.error, urllib.parse, urllib.request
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


def to_ics(uid, e):
    if e["allday"]:
        when = [f"DTSTART;VALUE=DATE:{e['start'][:8]}", f"DTEND;VALUE=DATE:{e['end'] or day_after(e['start'][:4] + '-' + e['start'][4:6] + '-' + e['start'][6:8])}"]
    else:
        when = [f"DTSTART;TZID={TZ}:{e['start']}", f"DTEND;TZID={TZ}:{e['end']}"]
    alarms = []
    for trig in e.get("alarms", []):
        alarms += ["BEGIN:VALARM", "ACTION:DISPLAY", f"DESCRIPTION:{esc(e['summary'])}", f"TRIGGER:{trig}", "END:VALARM"]
    lines = ["BEGIN:VCALENDAR", "VERSION:2.0", "PRODID:-//kraken//eschooling-sync//EN", "CALSCALE:GREGORIAN",
             *([] if e["allday"] else VTIMEZONE.split("\n")),
             "BEGIN:VEVENT", f"UID:{uid}", "DTSTAMP:" + time.strftime("%Y%m%dT%H%M%SZ", time.gmtime()), *when,
             f"SUMMARY:{esc(e['summary'])}", *([f"DESCRIPTION:{esc(e['desc'])}"] if e.get("desc") else []),
             *([f"LOCATION:{esc(e['loc'])}"] if e.get("loc") else []), *([f"COLOR:{e['color']}"] if e.get("color") else []),
             f"STATUS:{e.get('status', 'CONFIRMED')}",                  # no status = "tentative" in some apps (Tesla)
             f"TRANSP:{e['transp']}", *alarms, "END:VEVENT", "END:VCALENDAR"]
    return "\r\n".join(lines) + "\r\n"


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
        st, _ = self.req("PROPFIND", self.cal, headers={"Depth": "0"}, ok=(207, 404))
        if st == 404:
            name = CFG.get("calendar_name", "School")
            self.req("MKCALENDAR", self.cal, f"""<?xml version="1.0" encoding="utf-8"?>
<c:mkcalendar xmlns:d="DAV:" xmlns:c="urn:ietf:params:xml:ns:caldav"><d:set><d:prop>
<d:displayname>{name}</d:displayname>
<c:supported-calendar-component-set><c:comp name="VEVENT"/></c:supported-calendar-component-set>
</d:prop></d:set></c:mkcalendar>""", {"Content-Type": "application/xml"})
            print("created calendar", self.cal)

    def ours(self):
        _, xml = self.req("PROPFIND", self.cal, '<?xml version="1.0"?><d:propfind xmlns:d="DAV:"><d:prop><d:getetag/></d:prop></d:propfind>',
                          {"Depth": "1", "Content-Type": "application/xml"})
        return {m.split("/")[-1][:-4] for m in re.findall(r"<d:href>([^<]*eschool-[^<]*\.ics)</d:href>", xml)}

    def put(self, uid, ics):
        self.req("PUT", self.cal + uid + ".ics", ics, {"Content-Type": "text/calendar; charset=utf-8"})

    def delete(self, uid):
        self.req("DELETE", self.cal + uid + ".ics", ok=(200, 204, 404))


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


# ---------------------------------------------------------------- Google Calendar (optional mirror)
# CFG "google": {"calendar_id": "...@group.calendar.google.com"}; service-account JSON key in
# credential "google" ($GOOGLE_SA_KEY). The calendar is shared with the account's email.
# Only events with our ids (derived from the CalDAV uids) are ever written or deleted.

GCOLOR = {"gray": "8", "red": "11", "green": "10", "yellow": "5", "orange": "6"}   # Graphite, Tomato, Basil, Banana, Tangerine


class Google:
    API = "https://www.googleapis.com/calendar/v3"

    def __init__(self, cal_id):
        from cryptography.hazmat.primitives import hashes, serialization
        from cryptography.hazmat.primitives.asymmetric import padding
        key = json.loads(cred("GOOGLE_SA_KEY", "google").read_text())
        b64 = lambda b: base64.urlsafe_b64encode(b).rstrip(b"=")
        now = int(time.time())
        head = b64(json.dumps({"alg": "RS256", "typ": "JWT"}).encode())
        claim = b64(json.dumps({"iss": key["client_email"], "scope": "https://www.googleapis.com/auth/calendar.events",
                                "aud": key["token_uri"], "iat": now, "exp": now + 3600}).encode())
        pk = serialization.load_pem_private_key(key["private_key"].encode(), password=None)
        sig = b64(pk.sign(head + b"." + claim, padding.PKCS1v15(), hashes.SHA256()))
        body = urllib.parse.urlencode({"grant_type": "urn:ietf:params:oauth:grant-type:jwt-bearer",
                                       "assertion": (head + b"." + claim + b"." + sig).decode()}).encode()
        with urllib.request.urlopen(urllib.request.Request(key["token_uri"], data=body), timeout=30) as r:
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
                    return resp.status
            except urllib.error.HTTPError as e:
                if e.code in ok:
                    return e.code
                if e.code in (403, 429, 500, 503) and attempt < 5:   # rate limits / hiccups: back off
                    time.sleep(2 ** attempt)
                    continue
                raise RuntimeError(f"Google {method} {path}: HTTP {e.code} {e.read()[:200]!r}")

    @staticmethod
    def gid(uid):
        return "kr" + uid.removeprefix("eschool-")         # base32hex-safe: lowercase hex

    @staticmethod
    def body(uid, e):
        if e["allday"]:
            st = f"{e['start'][:4]}-{e['start'][4:6]}-{e['start'][6:8]}"
            en = e["end"] or day_after(st)
            when = {"start": {"date": st}, "end": {"date": f"{en[:4]}-{en[4:6]}-{en[6:8]}"}}
        else:
            iso = lambda v: f"{v[:4]}-{v[4:6]}-{v[6:8]}T{v[9:11]}:{v[11:13]}:{v[13:15]}"
            when = {"start": {"dateTime": iso(e["start"]), "timeZone": TZ}, "end": {"dateTime": iso(e["end"]), "timeZone": TZ}}
        return {"id": Google.gid(uid), "summary": e["summary"], "description": e.get("desc", ""),
                "location": e.get("loc", ""), **when, "status": "confirmed",
                "transparency": "transparent" if e["transp"] == "TRANSPARENT" else "opaque",
                **({"colorId": GCOLOR[e["color"]]} if e.get("color") in GCOLOR else {}),
                "reminders": {"useDefault": False, "overrides": []},
                "extendedProperties": {"private": {"source": "kraken-eschool"}}}

    def upsert(self, uid, e):
        b = self.body(uid, e)
        if self.req("PUT", "/" + b["id"], b, ok=(404,)) == 404:      # not there yet: create with our id
            if self.req("POST", "", b, ok=(409,)) == 409:            # id existed before (deleted): revive it
                self.req("PUT", "/" + b["id"], b)

    def delete(self, uid):
        self.req("DELETE", "/" + self.gid(uid), ok=(404, 410))


def push_google(new):
    """Mirror `new` into the Google calendar; only our own events, only what changed."""
    g = CFG.get("google") or {}
    if not g.get("calendar_id"):
        return
    sf = STATE / "google.json"
    old = json.loads(sf.read_text()) if sf.exists() else {}
    want = {u: hashlib.sha1(json.dumps(e, sort_keys=True).encode()).hexdigest() for u, e in new.items()}
    api = Google(g["calendar_id"])
    done = dict(old)
    try:
        for u in new:
            if old.get(u) != want[u]:
                api.upsert(u, new[u])
                done[u] = want[u]
        for u in [u for u in old if u not in new]:
            api.delete(u)
            done.pop(u, None)
    finally:                                                    # remember progress even if a call failed
        tmp = sf.with_suffix(".tmp")
        tmp.write_text(json.dumps(done))
        os.replace(tmp, sf)
    print(f"google: {sum(1 for u in new if old.get(u) != want[u])} written, {len([u for u in old if u not in new])} deleted")


# ---------------------------------------------------------------- sync

def cmd_sync(dry=False):
    s = School()
    s.login()
    year = s.year()
    evals, full = s.calendar(year, False), s.calendar(year, True)
    new = build(evals, full)
    lessons = sum(1 for e in new.values() if not e["allday"] and not e.get("alarms"))
    if not lessons:
        raise RuntimeError("no lessons returned - nothing changed")     # never wipe the calendar on a bad reply

    STATE.mkdir(parents=True, exist_ok=True)
    sf = STATE / "events.json"
    old = json.loads(sf.read_text())["events"] if sf.exists() else None
    oldev = old or {}
    for e in new.values():
        e["fmt"] = 2                       # event format version: bumping it rewrites every event once
    changed = [u for u in new if oldev.get(u) != new[u]]
    gone = [u for u in oldev if u not in new]
    if dry:
        kinds = {}
        for e in new.values():
            k = "assessment" if e.get("alarms") else "holiday/break" if e["allday"] else "lesson"
            kinds[k] = kinds.get(k, 0) + 1
        print(kinds, f"- would write {len(changed)}, delete {len(gone)}")
        for u, e in sorted(new.items(), key=lambda kv: kv[1]["start"])[:12]:
            print(" ", e["start"], e["summary"], "|", e.get("desc", ""))
        return
    dav = CalDAV()
    dav.ensure()
    present = dav.ours()
    for u in new:
        if u in changed or u not in present:
            dav.put(u, to_ics(u, new[u]))
    for u in gone:
        dav.delete(u)
    for u in present - set(new) - set(gone):
        if old is None or u not in oldev:
            dav.delete(u)                                   # strays from earlier runs
    tmp = sf.with_suffix(".tmp")
    tmp.write_text(json.dumps({"events": new, "updated": int(time.time())}))
    os.replace(tmp, sf)
    print(f"synced {len(new)} events ({len(changed)} written, {len(gone)} deleted)")
    try:
        push_google(new)
    except Exception as e:                       # Nextcloud is done; a lasting Google problem still alerts (grace)
        raise RuntimeError(f"google mirror failed: {e!r}")

    # new / moved / cancelled assessments from today on -> ntfy (not on the first run)
    if old is None:
        return
    today = time.strftime("%Y%m%d")
    when = lambda e: e and (e["summary"], e["start"])
    lines = []
    for u in sorted(set(changed) | set(gone), key=lambda u: (new.get(u) or oldev.get(u))["start"]):
        a, b = oldev.get(u), new.get(u)
        e = b or a
        if not e.get("alarms") or e["start"][:8] < today or when(a) == when(b):
            continue
        d = time.strftime("%a %d %b %H:%M", time.strptime(e["start"][:13], "%Y%m%dT%H%M")) if "T" in e["start"] else e["start"]
        lines.append(f"{'new' if not a else 'cancelled' if not b else 'changed'}: {e['summary']} - {d}")
    if lines:
        ntfy(f"School assessments ({len(lines)})", "\n".join(lines))


if __name__ == "__main__":
    if len(sys.argv) > 1 and sys.argv[1] == "sync":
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

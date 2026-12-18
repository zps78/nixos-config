#!/usr/bin/env python3
"""SkyRoster (work roster) -> Nextcloud calendar.

  skyroster.py login   one-time / monthly: print a login link, read back the
                       address the browser lands on, store the session
  skyroster.py status  show how long the stored session lasts (no secrets)
  skyroster.py sync    fetch the roster, mirror it into the Nextcloud calendar,
                       ntfy on changes (--dry-run: just print the events)

The session (OIDC refresh token of the roster web client) lives in
$SKYROSTER_STATE/session.json, mode 0600. Nothing here prints a token.
"""
import base64, hashlib, json, os, secrets, sys, time, urllib.parse, urllib.request, urllib.error
from pathlib import Path

# Everything specific to the roster system (login server, client, API address and
# paths, shift-type IDs) lives in a private JSON file outside the public repo:
# $SKYROSTER_CONFIG, or the systemd credential "config" (agenix on kraken).
#   {"issuer": ..., "client_id": ..., "redirect_uri": ..., "api": ...,
#    "paths": {"me": ..., "roster": ".../{emp}", "leave": ..., "duty": ...},
#    "shift_codes": {"<type id>": "M06", ...}}
_cfg_file = os.environ.get("SKYROSTER_CONFIG") or os.path.join(os.environ.get("CREDENTIALS_DIRECTORY", "/run/agenix"), "config" if os.environ.get("CREDENTIALS_DIRECTORY") else "skyroster-config")
CFG = json.loads(Path(_cfg_file).read_text())
ISSUER = CFG["issuer"]
TOKEN_URL = f"{ISSUER}/protocol/openid-connect/token"
AUTH_URL = f"{ISSUER}/protocol/openid-connect/auth"
CLIENT_ID = CFG["client_id"]
API = CFG["api"]
PATHS = CFG["paths"]
# Redirect to a static file of the web app, not the app itself: the app would
# try to redeem the one-time code itself (and fail) before it can be copied.
REDIRECT_URI = CFG["redirect_uri"]
# The CDN in front of the roster system blocks the default Python client name;
# identify honestly instead - never pose as a browser.
UA = "skyroster-sync/1.0 (personal roster to calendar)"

STATE_DIR = Path(os.environ.get("SKYROSTER_STATE", "/var/lib/skyroster-sync"))
SESSION = STATE_DIR / "session.json"


def jwt_claims(tok):
    try:
        p = tok.split(".")[1]
        return json.loads(base64.urlsafe_b64decode(p + "=" * (-len(p) % 4)))
    except Exception:
        return {}


def post_form(url, data):
    req = urllib.request.Request(url, data=urllib.parse.urlencode(data).encode(),
                                 headers={"Content-Type": "application/x-www-form-urlencoded", "User-Agent": UA})
    try:
        with urllib.request.urlopen(req, timeout=30) as r:
            return json.load(r)
    except urllib.error.HTTPError as e:
        body = e.read().decode(errors="replace")
        try:
            err = json.loads(body)
            raise SystemExit(f"token endpoint: HTTP {e.code} {err.get('error')}: {err.get('error_description')}")
        except json.JSONDecodeError:
            raise SystemExit(f"token endpoint: HTTP {e.code}")


def save(tok):
    now = int(time.time())
    rc = jwt_claims(tok["refresh_token"])
    old = load(missing_ok=True) or {}
    sess = {
        "access_token": tok["access_token"],
        "access_exp": now + int(tok.get("expires_in", 0)),
        "refresh_token": tok["refresh_token"],
        # offline tokens may have no fixed end (no exp, refresh_expires_in 0) -> None
        "refresh_exp": rc.get("exp") or (now + int(tok["refresh_expires_in"]) if tok.get("refresh_expires_in") else None),
        "token_type": rc.get("typ"),   # "Offline" (offline_access granted) or "Refresh" (normal, capped session)
        "session_start": old.get("session_start") if old.get("sid") == rc.get("sid") else now,
        "sid": rc.get("sid"),
        "updated": now,
    }
    STATE_DIR.mkdir(parents=True, exist_ok=True)
    tmp = SESSION.with_suffix(".tmp")
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w") as f:
        json.dump(sess, f)
    os.replace(tmp, SESSION)
    return sess


def load(missing_ok=False):
    if not SESSION.exists():
        if missing_ok:
            return None
        raise SystemExit("no session - run: skyroster login")
    return json.loads(SESSION.read_text())


def fmt(ts):
    return time.strftime("%a %d %b %H:%M", time.localtime(ts))


def describe(s):
    now = time.time()
    end = (f"renewable until {fmt(s['refresh_exp'])} ({(s['refresh_exp'] - now) / 86400:.1f} days left)"
           if s.get("refresh_exp") else "no fixed end (renewed on each use)")
    return (f"{s.get('token_type') or '?'} session, started {fmt(s['session_start'])}; "
            f"access token valid until {fmt(s['access_exp'])}; {end}")


def cmd_login():
    verifier = base64.urlsafe_b64encode(secrets.token_bytes(32)).rstrip(b"=").decode()
    challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).rstrip(b"=").decode()
    state = secrets.token_urlsafe(16)
    url = AUTH_URL + "?" + urllib.parse.urlencode({
        "client_id": CLIENT_ID, "redirect_uri": REDIRECT_URI, "response_type": "code",
        "response_mode": "query", "scope": os.environ.get("SKYROSTER_SCOPE", "openid offline_access"), "state": state,
        "code_challenge": challenge, "code_challenge_method": "S256",
    })
    print("1. Open this link in your browser and sign in (Microsoft as usual):\n")
    print(url + "\n")
    print("2. You end up on a page showing a small icon (or an error page).")
    print("   Copy that page's FULL address from the address bar and paste it here.\n")
    back = input("address: ").strip()
    q = urllib.parse.parse_qs(urllib.parse.urlsplit(back).query)
    if "error" in q:
        raise SystemExit(f"login refused: {q['error'][0]} {q.get('error_description', [''])[0]}")
    if q.get("state", [""])[0] != state:
        raise SystemExit("that address doesn't belong to this login attempt (state mismatch) - run login again")
    if "code" not in q:
        raise SystemExit("no code in that address - copy the whole address bar")
    tok = post_form(TOKEN_URL, {
        "grant_type": "authorization_code", "client_id": CLIENT_ID, "code": q["code"][0],
        "redirect_uri": REDIRECT_URI, "code_verifier": verifier,
    })
    s = save(tok)
    print("\nlogged in. " + describe(s))


def refresh():
    s = load()
    try:
        tok = post_form(TOKEN_URL, {"grant_type": "refresh_token", "client_id": CLIENT_ID,
                                    "refresh_token": s["refresh_token"]})
    except SystemExit as e:
        if "invalid_grant" in str(e):
            raise SystemExit(f"SkyRoster login expired or revoked ({e}) - log in again: sudo skyroster-login")
        raise
    return save(tok)


def access_token():
    s = load()
    if s["access_exp"] - time.time() < 6 * 3600:   # renew at least ~twice a day: keeps the offline session from idling out
        s = refresh()
    return s["access_token"]


def api(method, path, body=None):
    req = urllib.request.Request(API + path, method=method,
                                 data=json.dumps(body).encode() if body is not None else None,
                                 headers={"Authorization": "Bearer " + access_token(),
                                          "Accept": "application/json", "User-Agent": UA,
                                          "Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=60) as r:
        return json.load(r)


# ---------------------------------------------------------------- roster -> events

LOCAL_TZ = "Europe/Lisbon"   # SkyRoster times are local wall-clock times without an offset
PAST_DAYS = int(os.environ.get("SKYROSTER_PAST_DAYS", "7"))
FUTURE_DAYS = int(os.environ.get("SKYROSTER_FUTURE_DAYS", "120"))
OFF_DAYS = os.environ.get("SKYROSTER_OFF_DAYS", "1") == "1"   # DC/DS as all-day "free" events

# shift type id -> code as the web app shows it (CFG["shift_codes"]). Unknown types fall
# back to a code built from the start time (M = before 12:00, T = 12-21, N = 22+).
SHIFT_CODES = {k.upper(): v for k, v in CFG.get("shift_codes", {}).items()}


def shift_code(sh):
    code = SHIFT_CODES.get((sh.get("shiftTypeId") or "").upper())
    if code:
        return code
    if sh.get("shiftOff"):
        return "Folga"
    h = int(sh["startTime"][11:13])
    return ("M" if h < 12 else "T" if h < 22 else "N") + f"{h:02d}"


def ymd(iso):
    return iso[:10].replace("-", "")


def hms(iso):
    return iso[:19].replace("-", "").replace(":", "")


def roster_days(emp, start, end):
    q = urllib.parse.urlencode({"startTime": start + "T00:00:00", "endTime": end + "T23:59:59"})
    days = api("GET", PATHS["roster"].format(emp=emp) + "?" + q)
    if not days.get("success"):
        raise SystemExit(f"roster API said: {days.get('message')}")
    return days["result"]


def requests_list():
    """Leave + duty requests (all statuses), each with "_kind" = leave/duty."""
    out = []
    for kind in ("leave", "duty"):
        r = api("GET", PATHS[kind])
        items = r.get("items", [])
        if r.get("totalItemsCount", len(items)) > len(items):
            print(f"note: {kind} list returned {len(items)} of {r['totalItemsCount']} requests (older ones not paged in)")
        out += [dict(i, _kind=kind) for i in items]
    return out


def roster_events(emp, start, end, require_shifts=True, reqs=None):
    """{uid: event} for the window; event = dict(summary, start, end, allday, desc, transp)."""
    days = {"result": roster_days(emp, start, end)}
    if require_shifts and not any(d.get("shift") for d in days["result"]):
        # maintenance / permission change / team move: never treat that as "all shifts removed"
        raise RuntimeError(f"roster API returned no shifts for {start}..{end} - nothing changed")
    ev = {}
    for d in days["result"]:
        sh = d.get("shift")
        if not sh:
            continue                      # no shift that day (leave etc. comes from the leave list)
        code = shift_code(sh)
        uid = f"skyroster-day-{d['epochDay']}"
        if sh.get("shiftOff"):
            if OFF_DAYS:
                ev[uid] = dict(summary=code, start=ymd(sh["date"]), end=None, allday=True,
                               desc="Folga (SkyRoster)", transp="TRANSPARENT")
        else:
            ev[uid] = dict(summary=code, start=hms(sh["startTime"]), end=hms(sh["endTime"]), allday=False,
                           desc=(f"{CFG['place']} · " if CFG.get("place") else "")
                                + f"SkyRoster {code}, {sh['startTime'][11:16]}-{sh['endTime'][11:16]}"
                                + (" (troca)" if sh.get("swapped") else "") + (" (substituição)" if sh.get("replacing") else ""),
                           transp="OPAQUE", loc=CFG.get("location"), geo=CFG.get("geo"))   # workplace: working shifts only
    for r in (reqs if reqs is not None else requests_list()):
        if r.get("status") not in ("APPROVED", "PENDING"):
            continue
        s, e = r["startDateTime"], r["endDateTime"]
        if e[:10] < start or s[:10] > end:
            continue
        # title = short code from CFG["leave_codes"] ({"<type number>": "<code>"}, keyed by the
        # type number before " - "); unknown types keep their name. Full name -> description.
        num, _, rest = r["typeName"].partition(" - ")
        name = CFG.get("leave_codes", {}).get(num.strip()) or (rest or r["typeName"])
        if r.get("status") == "PENDING":
            name += " (pendente)"
        uid = f"skyroster-req-{r['requestId'].lower()}"
        if r.get("isTimeBased"):
            ev[uid] = dict(summary=name, start=hms(s), end=hms(e), allday=False,
                           desc=r["typeName"], transp="OPAQUE")
        else:                             # whole days: all-day event, DTEND is exclusive
            last = time.strptime(e[:10], "%Y-%m-%d")
            endx = time.strftime("%Y%m%d", time.localtime(time.mktime(last) + 36 * 3600))
            ev[uid] = dict(summary=name, start=ymd(s), end=endx, allday=True,
                           desc=r["typeName"], transp="OPAQUE")
    return ev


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


def ics_escape(s):
    return s.replace("\\", r"\\").replace(";", r"\;").replace(",", r"\,").replace("\n", r"\n")


def to_ics(uid, e):
    if e["allday"]:
        endd = e["end"] or time.strftime("%Y%m%d", time.localtime(time.mktime(time.strptime(e["start"], "%Y%m%d")) + 36 * 3600))
        when = [f"DTSTART;VALUE=DATE:{e['start']}", f"DTEND;VALUE=DATE:{endd}"]
    else:
        when = [f"DTSTART;TZID={LOCAL_TZ}:{e['start']}", f"DTEND;TZID={LOCAL_TZ}:{e['end']}"]
    lines = ["BEGIN:VCALENDAR", "VERSION:2.0", "PRODID:-//kraken//skyroster-sync//EN", "CALSCALE:GREGORIAN",
             *([] if e["allday"] else VTIMEZONE.split("\n")),
             "BEGIN:VEVENT", f"UID:{uid}", "DTSTAMP:" + time.strftime("%Y%m%dT%H%M%SZ", time.gmtime()),
             *when, f"SUMMARY:{ics_escape(e['summary'])}", f"DESCRIPTION:{ics_escape(e['desc'])}",
             *([f"LOCATION:{ics_escape(e['loc'])}"] if e.get("loc") else []),
             # coordinates for navigation, whatever the shown name: GEO (standard) and
             # Apple's structured location (Calendar/Maps on iOS/macOS); geo = [lat, lon]
             *([f"GEO:{e['geo'][0]};{e['geo'][1]}",
                f"X-APPLE-STRUCTURED-LOCATION;VALUE=URI;X-APPLE-RADIUS=100;X-TITLE={ics_escape(e.get('loc') or '')}:"
                f"geo:{e['geo'][0]},{e['geo'][1]}"] if e.get("geo") else []),
             f"TRANSP:{e['transp']}", "END:VEVENT", "END:VCALENDAR"]
    return "\r\n".join(lines) + "\r\n"


# ---------------------------------------------------------------- Nextcloud (CalDAV, stdlib only)

class CalDAV:
    def __init__(self):
        self.base = os.environ.get("NEXTCLOUD_URL", "https://cloud.jpc.onl").rstrip("/")
        self.user = os.environ.get("NEXTCLOUD_USER", "zp")
        pw_file = os.environ.get("NEXTCLOUD_PASSWORD_FILE") or os.path.join(os.environ.get("CREDENTIALS_DIRECTORY", "/nonexistent"), "nextcloud")
        pw = Path(pw_file).read_text().strip()
        self.auth = "Basic " + base64.b64encode(f"{self.user}:{pw}".encode()).decode()
        self.cal = f"/remote.php/dav/calendars/{self.user}/{os.environ.get('SKYROSTER_CALENDAR', 'roster')}/"

    def req(self, method, path, body=None, headers=None, ok=(200, 201, 204, 207)):
        h = {"Authorization": self.auth, "User-Agent": UA, **(headers or {})}
        r = urllib.request.Request(self.base + path, method=method, data=body.encode() if body else None, headers=h)
        try:
            with urllib.request.urlopen(r, timeout=60) as resp:
                return resp.status, resp.read().decode(errors="replace")
        except urllib.error.HTTPError as e:
            if e.code in ok:
                return e.code, e.read().decode(errors="replace")
            raise SystemExit(f"Nextcloud {method} {path}: HTTP {e.code}")

    def ensure_calendar(self):
        st, _ = self.req("PROPFIND", self.cal, headers={"Depth": "0"}, ok=(207, 404))
        if st == 404:
            self.req("MKCALENDAR", self.cal, f"""<?xml version="1.0" encoding="utf-8"?>
<c:mkcalendar xmlns:d="DAV:" xmlns:c="urn:ietf:params:xml:ns:caldav"><d:set><d:prop>
<d:displayname>{os.environ.get("SKYROSTER_CALENDAR_NAME", "NAV")}</d:displayname>
<c:supported-calendar-component-set><c:comp name="VEVENT"/></c:supported-calendar-component-set>
</d:prop></d:set></c:mkcalendar>""", {"Content-Type": "application/xml"})
            print("created calendar", self.cal)

    def our_hrefs(self):
        _, xml = self.req("PROPFIND", self.cal, '<?xml version="1.0"?><d:propfind xmlns:d="DAV:"><d:prop><d:getetag/></d:prop></d:propfind>',
                          {"Depth": "1", "Content-Type": "application/xml"})
        import re
        return {m.split("/")[-1][:-4] for m in re.findall(r"<d:href>([^<]*skyroster-[^<]*\.ics)</d:href>", xml)}

    def put(self, uid, ics):
        self.req("PUT", self.cal + uid + ".ics", ics, {"Content-Type": "text/calendar; charset=utf-8"})

    def delete(self, uid):
        self.req("DELETE", self.cal + uid + ".ics", ok=(200, 204, 404))


# ---------------------------------------------------------------- sync + change alerts

def ntfy(title, body):
    server = os.environ.get("NTFY_SERVER", "")
    tf = os.environ.get("NTFY_TOPIC_FILE") or os.path.join(os.environ.get("CREDENTIALS_DIRECTORY", "/nonexistent"), "ntfy-topic")
    if not server or not os.path.exists(tf):
        print("ntfy (not configured):", title, "|", body.replace("\n", " | "))
        return
    topic = Path(tf).read_text().strip()
    r = urllib.request.Request(f"{server}/{topic}", data=body.encode(),
                               headers={"Title": title, "Tags": "calendar", "User-Agent": UA})
    try:
        urllib.request.urlopen(r, timeout=20).close()
    except Exception as e:
        print("ntfy failed:", e)


def label(e, with_times=False):
    """Alerts show just the code (M08); times only when the code itself didn't change."""
    if e is None:
        return "—"
    if e["allday"] or not with_times:
        return e["summary"]
    return f"{e['summary']} {e['start'][9:11]}:{e['start'][11:13]}-{e['end'][9:11]}:{e['end'][11:13]}"


def day_of(e):
    s = e["start"][:8]
    return time.strftime("%a %d %b", time.strptime(s, "%Y%m%d"))


def months(frm, to):
    """[(first, last)] day strings per calendar month covering frm..to."""
    y, m = int(frm[:4]), int(frm[5:7])
    out = []
    while f"{y:04d}-{m:02d}" <= to[:7]:
        ny, nm = (y + 1, 1) if m == 12 else (y, m + 1)
        last = time.strftime("%Y-%m-%d", time.localtime(time.mktime((ny, nm, 1, 12, 0, 0, 0, 0, -1)) - 86400))
        out.append((max(frm, f"{y:04d}-{m:02d}-01"), min(to, last)))
        y, m = ny, nm
    return out


def cmd_backfill(frm, to=None):
    """One-off: write frm..to (default: yesterday) into the calendar and the sync state, no alerts."""
    to = to or time.strftime("%Y-%m-%d", time.localtime(time.time() - 86400))
    emp = api("GET", PATHS["me"])["result"]["userId"]
    reqs = requests_list()
    ev = {}
    for a, b in months(frm, to):
        got = roster_events(emp, a, b, require_shifts=False, reqs=reqs)
        print(f"{a[:7]}: {len(got)} events")
        ev.update(got)
    dav = CalDAV()
    dav.ensure_calendar()
    for u, e in ev.items():
        dav.put(u, to_ics(u, e))
    state_file = STATE_DIR / "events.json"
    st = json.loads(state_file.read_text()) if state_file.exists() else {"events": {}}
    st["events"].update(ev)               # the hourly sync keeps (and never deletes) events outside its window that it knows
    tmp = state_file.with_suffix(".tmp")
    tmp.write_text(json.dumps(st))
    os.replace(tmp, state_file)
    print(f"backfilled {len(ev)} events {frm}..{to}")


def cmd_types(frm, to=None):
    """List shift types and leave/duty types seen in frm..to, with counts (to fill the config's codes)."""
    to = to or time.strftime("%Y-%m-%d", time.localtime(time.time() + FUTURE_DAYS * 86400))
    emp = api("GET", PATHS["me"])["result"]["userId"]
    shifts = {}
    for a, b in months(frm, to):
        for d in roster_days(emp, a, b):
            sh = d.get("shift")
            if not sh:
                continue
            k = (sh.get("shiftTypeId") or "?").upper()
            t = shifts.setdefault(k, {"n": 0, "times": set(), "off": sh.get("shiftOff"), "first": sh["date"][:10], "last": ""})
            t["n"] += 1
            t["times"].add(f"{sh['startTime'][11:16]}-{sh['endTime'][11:16]}")
            t["last"] = sh["date"][:10]
    print(f"SHIFT TYPES {frm}..{to}")
    for k, t in sorted(shifts.items(), key=lambda kv: -kv[1]["n"]):
        code = SHIFT_CODES.get(k) or "(not in config: shown as " + shift_code({"shiftTypeId": k, "shiftOff": t["off"], "startTime": "0000-00-00T" + sorted(t["times"])[0][:5]}) + ")"
        print(f"  {k}  {code:<28} off={str(t['off']):<5} x{t['n']:<4} {', '.join(sorted(t['times']))}  ({t['first']}..{t['last']})")
    kinds = {}
    for r in requests_list():
        key = (r["_kind"], r["typeName"])
        k = kinds.setdefault(key, {"n": 0, "status": set(), "timed": r.get("isTimeBased")})
        k["n"] += 1
        k["status"].add(r.get("status"))
    print("LEAVE / DUTY TYPES (all requests the lists return)")
    for (kind, name), k in sorted(kinds.items()):
        num = name.partition(" - ")[0].strip()
        code = CFG.get("leave_codes", {}).get(num) or "(no code: title = name)"
        print(f"  {kind:<5} {name:<45} {code:<24} x{k['n']:<3} {'/'.join(sorted(k['status']))}{'  timed' if k['timed'] else ''}")


def cmd_sync(dry=False):
    emp = api("GET", PATHS["me"])["result"]["userId"]
    today = time.time()
    start = time.strftime("%Y-%m-%d", time.localtime(today - PAST_DAYS * 86400))
    end = time.strftime("%Y-%m-%d", time.localtime(today + FUTURE_DAYS * 86400))
    new = roster_events(emp, start, end)

    state_file = STATE_DIR / "events.json"
    old = json.loads(state_file.read_text()) if state_file.exists() else None
    oldev = (old or {}).get("events", {})
    # only compare within the current window: days scrolling out of it are not changes
    oldev = {u: e for u, e in oldev.items() if ymd(start) <= e["start"][:8] <= ymd(end)}

    changed = [u for u in new if oldev.get(u) != new[u]]
    gone = [u for u in oldev if u not in new]

    if dry:
        for u in sorted(new, key=lambda u: new[u]["start"]):
            print(f"{day_of(new[u])}  {label(new[u])}")
        print(f"{len(new)} events; would write {len(changed)}, delete {len(gone)}")
        return

    dav = CalDAV()
    dav.ensure_calendar()
    present = dav.our_hrefs()
    for u in new:
        if u in changed or u not in present:
            dav.put(u, to_ics(u, new[u]))
    for u in gone:
        dav.delete(u)
    # also remove events of ours in the window that the server has but we no longer know
    for u in present - set(new) - set(gone):
        if u in (old or {}).get("events", {}) and u not in oldev:
            continue                       # outside the window now: leave the history alone
        if u not in (old or {}).get("events", {}):
            dav.delete(u)

    keep = {u: e for u, e in (old or {}).get("events", {}).items() if u not in oldev}   # history outside the window
    keep.update(new)
    tmp = state_file.with_suffix(".tmp")
    tmp.write_text(json.dumps({"events": keep, "updated": int(today)}))
    os.replace(tmp, state_file)

    # alerts: only for changes from today on, and never on the very first run
    todaystr = time.strftime("%Y%m%d", time.localtime(today))
    lines = []
    when = lambda e: e and (e["summary"], e["start"], e["end"], e["allday"])
    for u in sorted(set(changed) | set(gone), key=lambda u: (new.get(u) or oldev.get(u))["start"]):
        e_new, e_old = new.get(u), oldev.get(u)
        if when(e_new) == when(e_old):
            continue                        # only description/location/etc. changed: rewrite, don't alert
        if (e_new or e_old)["start"][:8] < todaystr:
            continue
        same = bool(e_old and e_new and e_old["summary"] == e_new["summary"])
        lines.append(f"{day_of(e_new or e_old)}: {label(e_old, same)} → {label(e_new, same)}")
    print(f"synced {len(new)} events ({len(changed)} written, {len(gone)} deleted)")
    if old is not None and lines:
        ntfy(f"Roster changed ({len(lines)})", "\n".join(lines))
        print("\n".join(lines))


if __name__ == "__main__":
    cmd = sys.argv[1] if len(sys.argv) > 1 else "status"
    if cmd == "login":
        cmd_login()
    elif cmd == "status":
        print(describe(load()))
    elif cmd == "refresh":
        print(describe(refresh()))
    elif cmd == "sync":
        # Login problems fail the unit at once (-> alert "log in again"). Anything else
        # (roster system/CDN/Nextcloud/DNS hiccups, empty roster) is retried by the next
        # hourly run and only fails the unit once it has lasted GRACE_H hours.
        GRACE_H = float(os.environ.get("SKYROSTER_GRACE_HOURS", "3"))
        failing = STATE_DIR / "failing-since"
        try:
            cmd_sync(dry="--dry-run" in sys.argv)
            failing.unlink(missing_ok=True)
        except SystemExit as e:
            if "log in again" in str(e) or "no session" in str(e):
                raise
            err = e
        except Exception as e:
            err = e
        else:
            err = None
        if err is not None:
            since = float(failing.read_text()) if failing.exists() else time.time()
            if not failing.exists():
                failing.write_text(str(since))
            hours = (time.time() - since) / 3600
            if hours >= GRACE_H:
                raise SystemExit(f"sync failing for {hours:.1f} h: {err!r}")
            print(f"sync failed ({err!r}); retrying next run - failing for {hours:.1f} h, alert after {GRACE_H:g} h")
    elif cmd == "backfill":   # skyroster backfill YYYY-MM-DD [YYYY-MM-DD]
        cmd_backfill(*sys.argv[2:4])
    elif cmd == "types":      # skyroster types YYYY-MM-DD [YYYY-MM-DD]
        cmd_types(*sys.argv[2:4])
    elif cmd == "get":   # development: skyroster.py get /path
        print(json.dumps(api("GET", sys.argv[2]), indent=1, ensure_ascii=False))
    else:
        raise SystemExit(__doc__)

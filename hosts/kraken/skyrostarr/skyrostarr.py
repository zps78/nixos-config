#!/usr/bin/env python3
"""SkyRostarr: the work roster (NAV's SkyRoster) -> calendars (Nextcloud, Google) + WhatsApp.

  skyrostarr.py login   one-time / monthly: print a login link, read back the
                       address the browser lands on, store the session
  skyrostarr.py status  show how long the stored session lasts (no secrets)
  skyrostarr.py sync [--full] [--dry-run]
                       mirror the roster into the Nextcloud calendar: hourly window
                       (today-7..+60; my changes go out by WhatsApp) or --full (from 3 months back to +1 year
                       to +120; past changes only in the journal)
  skyrostarr.py sync --history   from SKYROSTARR_HISTORY_FROM (2026-01-01) up to where --full
                       starts: months SkyRoster back-fills late; empty months are fine
  skyrostarr.py sync --onboard N   the first fill of up to N newly enabled colleagues (the
                       regular runs skip them until then)
  skyrostarr.py sync ... --person KEY   only that person (me or a colleague key); --colleagues: all
                       but me; --dry-run lists
                       each event with its colour and description
  skyrostarr.py people  the team (name, short name, id) to pick colleagues for the config
  skyrostarr.py google-login  once: Google sign-in (the calendars this app creates for colleagues)
  skyrostarr.py digest [--dry-run] [--person KEY] [--whatsapp]
                       WhatsApp: what changed since the last message (net); --whatsapp = the
                       after-sync one (whatsapp.json), else the daily summary (digest.json, timer off)
  skyrostarr.py repair [--dry-run] [--person KEY]
                       every 15 min: our events on the colleagues' Google calendars put back
                       from the state if edited or deleted by hand (no SkyRoster requests)
  skyrostarr.py types FROM [TO]  shift + leave/duty types seen, with counts
  skyrostarr.py settings [export]   where people + settings come from (the web page's database,
                       settings.py); export = them as config JSON (a backup for agenix)

The session (OIDC refresh token of the roster web client) lives in
$SKYROSTARR_STATE/session.json, mode 0600. Nothing here prints a token.
"""
import base64, hashlib, json, os, re, secrets, sys, time, urllib.parse, urllib.request, urllib.error
from pathlib import Path

# Everything specific to the roster system (login server, client, API address and
# paths, shift-type IDs) lives in a private JSON file outside the public repo:
# $SKYROSTARR_CONFIG, or the systemd credential "config" (agenix on kraken).
#   {"issuer": ..., "client_id": ..., "redirect_uri": ..., "api": ...,
#    "paths": {"me": ..., "roster": ".../{emp}", "leave": ..., "duty": ...},
#    "shift_codes": {"<type id>": "M06", ...}}
_cfg_file = os.environ.get("SKYROSTARR_CONFIG") or os.path.join(os.environ.get("CREDENTIALS_DIRECTORY", "/run/agenix"), "config" if os.environ.get("CREDENTIALS_DIRECTORY") else "skyrostarr-config")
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
UA = "skyrostarr/1.0 (personal roster to calendar)"

STATE_DIR = Path(os.environ.get("SKYROSTARR_STATE", "/var/lib/skyrostarr"))
SESSION = STATE_DIR / "session.json"

# Who is synced and how (people, e-mail, WhatsApp, night view, ...) comes from the settings
# database the web page edits (settings.py, $SKYROSTARR_STATE/settings/settings.db), seeded
# from the private config on first use; read once, at the start of each run.
# (python -I leaves the script's own folder off sys.path: put it back for settings.py.)
sys.path.insert(0, str(Path(__file__).resolve().parent))
import settings as SETTINGS
SETTINGS_FROM = SETTINGS.apply(CFG, STATE_DIR)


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


class LoginNeeded(SystemExit):
    """a sign-in (SkyRoster or Google) is missing or no longer valid: the unit fails at once"""


def load(missing_ok=False):
    if not SESSION.exists():
        if missing_ok:
            return None
        raise LoginNeeded("no session - run: sudo skyrostarr-login")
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
        "response_mode": "query", "scope": os.environ.get("SKYROSTARR_SCOPE", "openid offline_access"), "state": state,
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
            raise LoginNeeded(f"SkyRoster login expired or revoked ({e}) - log in again: sudo skyrostarr-login")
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
# hourly run: last week + near future; nightly full run: from the 1st of the month FULL_PAST_MONTHS
# back (rolling - a fixed start would grow every month; SkyRoster has nothing before Sep 2026)
HOURLY_PAST = int(os.environ.get("SKYROSTARR_HOURLY_PAST_DAYS", "7"))
HOURLY_FUTURE = int(os.environ.get("SKYROSTARR_HOURLY_FUTURE_DAYS", "60"))
FULL_FROM = os.environ.get("SKYROSTARR_FULL_FROM")          # fixed start (overrides the rolling one)
FULL_PAST_MONTHS = int(os.environ.get("SKYROSTARR_FULL_PAST_MONTHS", "3"))
# fortnightly history run: from here up to the day before full_from() - the months the nightly
# run no longer covers. Empty in SkyRoster for now (Jan-Aug 2026, checked 12-23); expected to be
# back-filled (user 2026-12-26)
HISTORY_FROM = os.environ.get("SKYROSTARR_HISTORY_FROM", "2026-01-01")


def full_from(now):
    """1st of the month FULL_PAST_MONTHS before this one (e.g. 23 Dec -> 1 Sep)."""
    if FULL_FROM:
        return FULL_FROM
    t = time.localtime(now)
    y, m = divmod(t.tm_year * 12 + t.tm_mon - 1 - FULL_PAST_MONTHS, 12)
    return f"{y:04d}-{m + 1:02d}-01"
FULL_FUTURE = int(os.environ.get("SKYROSTARR_FULL_FUTURE_DAYS", "365"))   # a year: leave requested far ahead
OFF_DAYS = os.environ.get("SKYROSTARR_OFF_DAYS", "1") == "1"   # DC/DS as all-day "free" events

# Shift codes: CFG["shift_codes"] overrides > the system's own codes (shift types list,
# PATHS["shift_types"]) > a code built from the start time (M <12:00, T 12-21, N 22+).
SHIFT_CODES = {k.upper(): v for k, v in CFG.get("shift_codes", {}).items()}

# Colleagues (CFG "people"): the same data as my personal lists, from the team-wide versions
# the team calendar uses - POST {"startDate", "endDate", "employeeIds"} -> entries for all of
# them. Fetched once per run for everyone selected (TEAM_EMPS), one month per request, then
# FILTERED to the person: work_by_date / extensions are keyed by date and start time, so
# another person's entry must never reach this person's lookups.
TEAM_PATHS = {k: PATHS[p] for k, p in (("work", "team_work"), ("extensions", "team_extensions"), ("swaps", "team_swaps"),
                                        ("duty_all", "team_duty"), ("leave", "team_leave")) if p in PATHS}
TEAM_EMPS = []                 # employee ids of the colleagues in this run (set by the sync loop)
_team_cache = {}
def team_requests(start, end, emp):
    """A colleague's leave + duty requests in the shape of my personal lists (requestId,
    start/endDateTime, typeName "742 - Férias ...", status, isTimeBased, _kind), so the SAME
    request rules apply (codes, F01 numbering, duties as work, pending = tentative, cancelled =
    removed). The team lists only carry a type id: names from the request-types list (a daily
    static list). Same window as the rest (no own day counting any more)."""
    if "request_types" not in PATHS:
        return []
    # {type id: [name "742 - Férias Operacionais", SkyRoster's code "LF", its colour "#92D050"]}
    fetch = lambda: {str(t["id"]).upper(): [t.get("name") or t.get("rosterCode") or "?", t.get("rosterCode") or "", t.get("color") or ""]
                     for r in [api("GET", PATHS["request_types"])] for k in ("leaveTypes", "dutyTypes") for t in (r.get(k) or [])}
    try:
        names = static("request_types_v3", fetch)
        lists = [(kind, team_list(key, start, end, emp)) for kind, key in (("leave", "leave"), ("duty", "duty_all")) if key in TEAM_PATHS]
        if any(str(x.get("requestTypeId") or "").upper() not in names for _, xs in lists for x in xs):
            static_drop("request_types_v3")        # a type we don't know yet: fetch the list again
            names = static("request_types_v3", fetch)
    except Exception as e:
        print(f"note: request types unavailable ({e!r}) - no leave/duty")
        return []
    out = []
    for kind, xs in lists:
        for x in xs:
            p = x.get("requestPeriod") or {}
            s, e = p.get("startDateTime") or "", p.get("endDateTime") or ""
            if not s or not e:
                continue
            fix = lambda t: t + ":00" if len(t) == 16 else t          # "2026-11-19T00:00" -> seconds too
            t = (names.get(str(x.get("requestTypeId") or "").upper()) or ["?"]) + ["", ""]
            out.append({"requestId": str(x["id"]), "startDateTime": fix(s), "endDateTime": fix(e),
                        "typeName": t[0], "rosterCode": t[1], "color": t[2],
                        "status": x.get("requestStatus"), "isTimeBased": bool(p.get("timeBased")), "_kind": kind,
                        "created": x.get("creationDateInEpochSeconds") or x.get("requestDateInEpochSeconds"),
                        "approved": ((x.get("requestAcceptance") or {}).get("latestStepResponse") or {}).get("timestamp"),
                        "steps": len((x.get("requestAcceptance") or {}).get("steps") or [])})
    return out


# Slow-changing lists, the same for everyone: shift types, the team list (trade partners' names),
# the observed holidays (the company's list, identical for every team member) and the leave/duty
# type names. Fetched by the nightly run and kept in the state dir for a day; hourly runs reuse
# them, and refetch one at once (static_drop) when the data shows something it doesn't know - a
# new shift or leave type, an unknown trade partner.
SHARED_LISTS = ("shift_types", "employees")
STATIC_FILE = STATE_DIR / "static.json"
STATIC_MAX_AGE = 30 * 3600
STATIC_REFRESH = False          # the nightly run sets it: refetch everything
_shared = {}                    # this run's values
_static = None                  # the cache file: {key: {"t": fetched at, "v": value}}


def static(key, fetch):
    global _static
    if key in _shared:
        return _shared[key]
    if _static is None:
        _static = {}
        if not STATIC_REFRESH:
            try:
                _static = json.loads(STATIC_FILE.read_text())
            except Exception:
                pass
    c = _static.get(key)
    if c and time.time() - c["t"] < STATIC_MAX_AGE:
        _shared[key] = c["v"]
    else:
        _shared[key] = fetch()                 # raises on failure: nothing cached
        _static[key] = {"t": time.time(), "v": _shared[key]}
        try:
            STATE_DIR.mkdir(parents=True, exist_ok=True)
            tmp = STATIC_FILE.with_suffix(".tmp")
            tmp.write_text(json.dumps(_static))
            os.replace(tmp, STATIC_FILE)
        except OSError as e:
            print(f"note: could not keep {key} for later runs ({e!r})")
    return _shared[key]


def static_drop(key):
    """Forget a cached list: the next static() call fetches it again (once per run)."""
    if key not in _refetched:
        _refetched.add(key)
        _shared.pop(key, None)
        if _static:
            _static.pop(key, None)


_refetched = set()

# (the team-wide roster request answers 500 to this client even with one id,
# though the web app uses it: rosters stay one request per person per month)


def team_list(key, start, end, emp):
    ck = (key, start, end)
    if ck not in _team_cache:
        out, seen = [], set()
        try:
            # one request for the whole window (checked: same entries as one request per month)
            r = api("POST", TEAM_PATHS[key], {"startDate": start + "T00:00:00", "endDate": end + "T23:59:59",
                                              "employeeIds": TEAM_EMPS or [emp]})
            for i in (r if isinstance(r, list) else r.get("result") or []):
                k = i.get("id") or json.dumps(i, sort_keys=True)
                if k not in seen:
                    seen.add(k)
                    out.append(i)
        except Exception as e:
            print(f"note: team {key} unavailable ({e!r}) - plainer labels")
            out = []
        _team_cache[ck] = out
    me = emp.upper()
    return [i for i in _team_cache[ck]
            if me in {str(i.get(f) or "").upper() for f in ("employeeId", "firstEmployeeId", "secondEmployeeId")}]


class Extras:
    """Optional per-run data: official shift codes and who pays the extra hours (hours bank
    BHT vs overtime TS) for substitutions, extensions and duties. Any list that fails to
    load just means plainer labels - never a failed sync."""

    def __init__(self, load=True, emp=None, team=None):
        """team=(start, end): a colleague - work requests, extensions and trades come from the
        team-wide lists for that window (filtered to emp); no personal duty list."""
        self.codes, self.work, self.ext, self.duty, self.holidays = {}, {}, {}, {}, set()
        self.off_types, self.work_by_date, self.type_names, self.trades = set(), {}, {}, {}
        self.type_colors = {}
        self.emp, self.team = emp, team
        if not load:
            return
        if emp and "holidays" in PATHS:     # the organisation's observed holidays (not the official list)
            # the same list for the whole team: a daily static list (fetched for the first person)
            def fetch():
                r = api("POST", PATHS["holidays"], {"employeeIds": [emp]})
                return sorted({(h.get("observed") or h["dateTime"])[:10] for lst in (r.get("result") or {}).values() for h in lst})
            try:
                self.holidays = set(static("holidays", fetch))
            except Exception as e:
                print(f"note: holidays unavailable ({e!r}) - no holiday colour")
        for t in self._get("shift_types", lambda r: r.get("result", [])):
            if t.get("rosterCode"):
                self.codes[t["id"].upper()] = t["rosterCode"]
            if t.get("name"):
                self.type_names[t["id"].upper()] = t["name"]
            if t.get("shiftOff") or t.get("offShiftType"):
                self.off_types.add(t["id"].upper())
            if t.get("backgroundColor"):
                self.type_colors[t["id"].upper()] = t["backgroundColor"]
        for w in self._get("work", lambda r: r.get("result", [])):
            if (w.get("requestStatus") or w.get("status")) != "APPROVED":
                continue
            v = (w.get("bwhHours") or 0, w.get("otHours") or 0)
            for k in (w.get("id"), w.get("shiftId")):
                if k:
                    self.work[k.upper()] = v
            self.work[(w["date"][:10], (w.get("nextShiftTypeId") or "").upper())] = v
            self.work_by_date[w["date"][:10]] = v
        for x in self._get("extensions", lambda r: r if isinstance(r, list) else r.get("result", [])):
            if x.get("status") != "APPROVED":
                continue
            v = (x.get("bwhHours") or 0, x.get("overtimeHours") or x.get("otHours") or 0)
            if x.get("shiftId"):
                self.ext[x["shiftId"].upper()] = v
            self.ext[x["shiftStartDateTime"][:16]] = v
        for x in self._get("duty_all", lambda r: r.get("items") or (r.get("result") or {}).get("items") or []):
            self.duty[x["id"].upper()] = (x.get("bwhHours") or 0, x.get("otHours") or 0)
        # trades: {my date: [(approved at, partner name, my code before, my code after)]}
        self.trades = {}
        swaps = self._get("swaps", lambda r: r.get("result", [])) if emp else []
        if swaps:
            team = lambda: {e["id"].upper(): nice_name((e.get("personalData") or {}).get("displayName") or "")
                            for e in self._get("employees", lambda r: r.get("result", []))}
            names = team()
            me = emp.upper()
            partners = {(w.get(f) or "").upper() for w in swaps for f in ("firstEmployeeId", "secondEmployeeId")} - {"", me}
            if partners - set(names):                  # someone not in the kept team list: fetch it again
                static_drop("employees")
                names = team()
            for w in swaps:
                if w.get("requestStatus") != "APPROVED":
                    continue
                if (w.get("firstEmployeeId") or "").upper() == me:
                    mine, theirs, other = "first", "second", w.get("secondEmployeeId") or ""
                elif (w.get("secondEmployeeId") or "").upper() == me:
                    mine, theirs, other = "second", "first", w.get("firstEmployeeId") or ""
                else:
                    continue
                gave = w.get(f"{mine}ShiftsList") or [{"date": w[f"{mine}Date"], "shiftTypeId": w[f"{mine}ShiftTypeId"]}]
                got = w.get(f"{theirs}ShiftsList") or [{"date": w[f"{theirs}Date"], "shiftTypeId": w[f"{theirs}ShiftTypeId"]}]
                for i, g in enumerate(gave):
                    r = next((x for x in got if x["date"][:10] == g["date"][:10]), got[min(i, len(got) - 1)])
                    code = lambda t: self.codes.get((t.get("originalShiftTypeId") or t.get("shiftTypeId") or "").upper(), "?")
                    tid = lambda t: (t.get("originalShiftTypeId") or t.get("shiftTypeId") or "").upper()
                    self.trades.setdefault(g["date"][:10], []).append(
                        (w.get("approvalDateInEpochSeconds") or 0, names.get(other.upper(), ""), code(g), code(r), tid(g)))

    def _get(self, key, pick):
        if self.team is not None:              # a colleague: team-wide lists, never my personal ones
            if key in TEAM_PATHS:                  # (duties: the same request as team_requests uses)
                return team_list(key, self.team[0], self.team[1], self.emp)
            if key == "duty_all":
                return []
        if key not in PATHS:
            return []
        try:
            if key in SHARED_LISTS:            # the same for everyone: a daily static list
                fetch = lambda: api("GET", PATHS[key])
                if key == "employees":             # keep only what is used: id + display name
                    fetch = team_directory
                return pick(static(key, fetch)) or []
            return pick(api("GET", PATHS[key])) or []
        except Exception as e:
            print(f"note: {key} unavailable ({e!r}) - plainer labels")
            return []


X = Extras(load=False)


def team_directory():
    """The team list as kept in the daily static cache: id, display name, short name only."""
    return {"result": [{"id": e.get("id"), "personalData": {"displayName": (e.get("personalData") or {}).get("displayName"),
                                                            "abbreviation": (e.get("personalData") or {}).get("abbreviation")}}
                       for e in api("GET", PATHS["employees"]).get("result", [])]}


def check_new_colleagues():
    """Nightly: anyone in the SkyRoster team list who is neither in the config ("me" or
    "people", enabled or not) nor seen before -> one ntfy each, then remembered (team-seen.json).
    The first run only records the current team. Never adds anyone: that's a config edit
    (name, employee id, calendar; projection row and email optional) - user 2026-12-26."""
    seen_file = STATE_DIR / "team-seen.json"
    team = {(e.get("id") or "").upper(): e.get("personalData") or {}
            for e in static("employees", team_directory).get("result", []) if e.get("id")}
    if not team:
        return
    known = {(c.get("employee") or "").upper() for c in (CFG.get("people") or {}).values()}
    known.add(((CFG.get("me") or {}).get("employee") or "").upper())
    first = not seen_file.exists()
    seen = set() if first else set(json.loads(seen_file.read_text()))
    new = [i for i in team if i not in known and i not in seen]
    if new and not first:
        for i in sorted(new, key=lambda i: team[i].get("displayName") or ""):
            name = nice_name(team[i].get("displayName") or "?")
            abbr = team[i].get("abbreviation")
            ntfy("Novo colega no SkyRoster",
                 f"{name}{f' ({abbr})' if abbr else ''} entrou na equipa e não está na configuração - "
                 "ainda sem calendário. Para o sincronizar, adicionar à lista de pessoas.", "low", at=morning())
            print(f"new colleague in SkyRoster, not in the config: {name} ({abbr}) {i}")
    if new or first:
        tmp = seen_file.with_suffix(".tmp")
        tmp.write_text(json.dumps(sorted(seen | set(team))))
        os.replace(tmp, seen_file)
        if first:
            print(f"team list recorded: {len(team)} people ({len(set(team) - known)} not in the config)")


def check_returning_colleagues():
    """Nightly: switched-off colleagues marked "notify_when_back": true in the config (e.g. on
    maternity leave - SkyRoster then has nothing for them, not even the leave) get one roster
    request for today..+60 days; shifts there -> one ntfy, remembered in back-notified.json until
    they have no shifts again (so a later return notifies again). Never re-enables anyone
    (user 2026-12-27)."""
    f = STATE_DIR / "back-notified.json"
    told = json.loads(f.read_text()) if f.exists() else {}
    watch = {k: c for k, c in (CFG.get("people") or {}).items()
             if not c.get("enabled", True) and c.get("notify_when_back")}
    start = time.strftime("%Y-%m-%d")
    end = time.strftime("%Y-%m-%d", time.localtime(time.time() + 60 * 86400))
    now_told = {}
    for k, c in watch.items():
        try:
            days = [d for d in roster_days(c["employee"], start, end) if d.get("shift")]
        except Exception as e:
            print(f"note: back-on-roster check for {k} skipped ({e!r})")
            if k in told:
                now_told[k] = told[k]
            continue
        if not days:
            continue                                   # still away: forget any earlier notice
        now_told[k] = told.get(k) or start
        if k not in told:
            first = time.strftime("%Y%m%d", time.gmtime(min(d["epochDay"] for d in days) * 86400))
            name = c.get("name", k)
            ntfy("Colega de volta à escala",
                 f"{name} voltou a ter turnos no SkyRoster (primeiro: {pt_day(first)}) e está desativado "
                 "na configuração - sem calendário. Ativar para voltar a sincronizar.", "low", at=morning())
            print(f"{name} ({k}) has shifts again from {first}, still switched off in the config")
    if now_told != told:
        tmp = f.with_suffix(".tmp")
        tmp.write_text(json.dumps(now_told))
        os.replace(tmp, f)


def nice_name(n):
    """'ANA MARIA DA SILVA' -> 'Ana Maria da Silva'."""
    small = {"da", "de", "do", "das", "dos", "e"}
    return " ".join(w.lower() if w.lower() in small else w.capitalize() for w in n.split())


def trade_tags(date):
    """['⇄ A. Colega · T14 → T16', ...] for a roster date, in the order they were approved.
    ⇄ instead of "Troca com" (user 2026-12-28); no name known: '⇄ · T14 → T16'. With the day
    history on, only '⇄ A. Colega' here: the time and the shifts are a line of the history
    (day_history, user 2026-12-30)."""
    if hist_on():
        return [f"⇄ {who}".rstrip() for _, who, a, b, _t in sorted(X.trades.get(date[:10], []))]
    return [f"⇄ {who + ' ' if who else ''}· {a} → {b}" for _, who, a, b, _t in sorted(X.trades.get(date[:10], []))]


def first_given_type(date):
    """Type id of the shift I originally had that day, before any trade (None if no trade)."""
    t = sorted(X.trades.get(date[:10], []))
    return t[0][4] if t else None


def pay(bwh, ot):
    """'BHT 8h', 'TS 2h', 'BHT 4h + TS 4h' (hours bank first, then overtime)."""
    return " + ".join(f"{k} {h:g}h" for k, h in (("BHT", bwh), ("TS", ot)) if h)


# The plain rotation shifts (M06, T14, N22...): SkyRoster names them "Manhã|Tarde|Noite hh_mm ..."
# (CFG "plain_types": a regex on the type name). Training, simulator, DCS, HR... don't match.
PLAIN_TYPES = re.compile(CFG.get("plain_types", r"(Manhã|Tarde|Noite)( \d)? \d\d_\d\d"))

# Event colours = SkyRoster's own (its team calendar): each day off, leave, duty and non-rotation
# shift in its type's colour from the type lists (a type SkyRoster recolours follows by itself);
# the rotation shifts all in one colour - SkyRoster's night teal (user 2026-12-24: one colour for
# regular work, SkyRoster shades M/T/N apart) - and shifts worked through a work request painted
# by who pays them, as SkyRoster does: any TS (overtime, also partly BHT or an A/P paid as TS) =
# yellow > BHT only = red > a shift on an observed holiday = peach (sandybrown; user 2026-12-24).
# Trades keep the shift's colour (the title says ⇄), duties
# keep their type's colour (the description says TS/BHT).
# Events carry the hex as SkyRoster has it plus a class (cls); each calendar converts: Nextcloud
# to the nearest CSS3 name, Google by class or its nearest palette colour (GoogleCal.color).
# CFG["colors"] overrides TS / BHT / holiday / rotation / projection; CFG["css_colors"] ({"#hex": "name"}) a Nextcloud match.
COLORS = {"TS": "yellow", "BHT": "red", "holiday": "sandybrown", "rotation": "#004454", "projection": "gray", **CFG.get("colors", {})}


def work_color(splits):
    """(colour, class) for who pays a shift - splits: [(bwh, ot), ...]; None = its type's colour."""
    if any(ot for _, ot in splits):
        return COLORS["TS"], "ts"
    if any(b for b, _ in splits):
        return COLORS["BHT"], "bht"
    return None


def type_color(sh, cls):
    """(colour, class) of a roster day's shift type; rotation shifts share one colour."""
    tid = (sh.get("shiftTypeId") or "").upper()
    if cls == "shift" and PLAIN_TYPES.match(X.type_names.get(tid) or ""):
        return COLORS["rotation"], "rotation"
    return X.type_colors.get(tid), cls


# CSS3 colour names (what DAVx5/Android and Nextcloud understand in COLOR) for the nearest match
CSS3 = dict(x.split(":") for x in """aliceblue:f0f8ff antiquewhite:faebd7 aqua:00ffff aquamarine:7fffd4 azure:f0ffff
beige:f5f5dc bisque:ffe4c4 black:000000 blanchedalmond:ffebcd blue:0000ff blueviolet:8a2be2 brown:a52a2a burlywood:deb887
cadetblue:5f9ea0 chartreuse:7fff00 chocolate:d2691e coral:ff7f50 cornflowerblue:6495ed cornsilk:fff8dc crimson:dc143c
darkblue:00008b darkcyan:008b8b darkgoldenrod:b8860b darkgray:a9a9a9 darkgreen:006400 darkkhaki:bdb76b darkmagenta:8b008b
darkolivegreen:556b2f darkorange:ff8c00 darkorchid:9932cc darkred:8b0000 darksalmon:e9967a darkseagreen:8fbc8f
darkslateblue:483d8b darkslategray:2f4f4f darkturquoise:00ced1 darkviolet:9400d3 deeppink:ff1493 deepskyblue:00bfff
dimgray:696969 dodgerblue:1e90ff firebrick:b22222 floralwhite:fffaf0 forestgreen:228b22 fuchsia:ff00ff gainsboro:dcdcdc
ghostwhite:f8f8ff gold:ffd700 goldenrod:daa520 gray:808080 green:008000 greenyellow:adff2f honeydew:f0fff0 hotpink:ff69b4
indianred:cd5c5c indigo:4b0082 ivory:fffff0 khaki:f0e68c lavender:e6e6fa lavenderblush:fff0f5 lawngreen:7cfc00
lemonchiffon:fffacd lightblue:add8e6 lightcoral:f08080 lightcyan:e0ffff lightgoldenrodyellow:fafad2 lightgray:d3d3d3
lightgreen:90ee90 lightpink:ffb6c1 lightsalmon:ffa07a lightseagreen:20b2aa lightskyblue:87cefa lightslategray:778899
lightsteelblue:b0c4de lightyellow:ffffe0 lime:00ff00 limegreen:32cd32 linen:faf0e6 maroon:800000 mediumaquamarine:66cdaa
mediumblue:0000cd mediumorchid:ba55d3 mediumpurple:9370db mediumseagreen:3cb371 mediumslateblue:7b68ee
mediumspringgreen:00fa9a mediumturquoise:48d1cc mediumvioletred:c71585 midnightblue:191970 mintcream:f5fffa
mistyrose:ffe4e1 moccasin:ffe4b5 navajowhite:ffdead navy:000080 oldlace:fdf5e6 olive:808000 olivedrab:6b8e23 orange:ffa500
orangered:ff4500 orchid:da70d6 palegoldenrod:eee8aa palegreen:98fb98 paleturquoise:afeeee palevioletred:db7093
papayawhip:ffefd5 peachpuff:ffdab9 peru:cd853f pink:ffc0cb plum:dda0dd powderblue:b0e0e6 purple:800080 red:ff0000
rosybrown:bc8f8f royalblue:4169e1 saddlebrown:8b4513 salmon:fa8072 sandybrown:f4a460 seagreen:2e8b57 seashell:fff5ee
sienna:a0522d silver:c0c0c0 skyblue:87ceeb slateblue:6a5acd slategray:708090 snow:fffafa springgreen:00ff7f
steelblue:4682b4 tan:d2b48c teal:008080 thistle:d8bfd8 tomato:ff6347 turquoise:40e0d0 violet:ee82ee wheat:f5deb3
white:ffffff whitesmoke:f5f5f5 yellow:ffff00 yellowgreen:9acd32""".split())


def _rgb(c):
    c = (c or "").strip().lstrip("#").lower()
    if c in CSS3:
        c = CSS3[c]
    if len(c) == 3:
        c = "".join(ch * 2 for ch in c)
    try:
        return tuple(int(c[k:k + 2], 16) / 255 for k in (0, 2, 4)) if len(c) == 6 else None
    except ValueError:
        return None


def _lab(rgb):
    lin = [v / 12.92 if v <= 0.04045 else ((v + 0.055) / 1.055) ** 2.4 for v in rgb]
    x, y, z = (sum(m * v for m, v in zip(row, lin)) / n for row, n in
               (((0.4124, 0.3576, 0.1805), 0.95047), ((0.2126, 0.7152, 0.0722), 1.0), ((0.0193, 0.1192, 0.9505), 1.08883)))
    f = lambda t: t ** (1 / 3) if t > 0.008856 else 7.787 * t + 16 / 116
    return 116 * f(y) - 16, 500 * (f(x) - f(y)), 200 * (f(y) - f(z))


def nearest(c, palette):
    """The palette key ({key: hex}) closest to colour c as the eye sees it (CIELAB); None if c isn't a colour."""
    rgb = _rgb(c)
    if rgb is None:
        return None
    a = _lab(rgb)
    return min(palette, key=lambda k: sum((p - q) ** 2 for p, q in zip(a, _lab(_rgb(palette[k])))))


# A match picked by eye where the nearest name looks wrong (none needed since the rotation shifts
# share one colour): CFG "css_colors" {"#hex": "name"}.
CSS_FIX = {k.lower(): v for k, v in CFG.get("css_colors", {}).items()}


def css_color(c):
    """A CSS3 name as is; a hex colour -> the nearest CSS3 name (CSS_FIX first)."""
    c = (c or "").strip().lower()
    return c if c in CSS3 else CSS_FIX.get(c) or nearest(c, CSS3)


def shift_code(sh):
    tid = (sh.get("shiftTypeId") or "").upper()
    code = SHIFT_CODES.get(tid) or X.codes.get(tid)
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


# A traded day says so in its title, like the trade icon on SkyRoster's grid: "M06 ⇄", "DC ⇄"
# (the description says with whom and what for what). CFG "trade_mark" changes it, "" = none.
TRADE_MARK = CFG.get("trade_mark", "⇄")


def traded(code, swapped):
    return f"{code} {TRADE_MARK}" if swapped and TRADE_MARK else code


# Descriptions: first what we put together from SkyRoster's data (TS/BHT hours, ⇄ <colleague> ...,
# A/P), then on its own line the type's name as SkyRoster has it ("Descanso Semanal",
# "742 - Férias Operacionais", "Manhã Formação") - except the plain rotation shifts (PLAIN_TYPES),
# whose name only repeats code and times.


def with_name(ours, name, code=None):
    """Our description, then SkyRoster's type name on the line below (unless plain/redundant)."""
    name = (name or "").strip()
    if not name or name in ("?", code) or PLAIN_TYPES.match(name):
        return ours
    return "\n".join(x for x in (ours, name) if x)


def pay_lines(tags):
    """One note per line; with the day history on, what the shift pays (Feriado, TS/BHT, A/P) on
    ONE line first, "TS 8h + A/P TS 2h", then the trade line(s) (user 2026-12-31). An A/P is added
    to what the shift pays, so " + " before it (the only case with two items, checked 2026-12-31
    on every calendar); anything else would be " · "."""
    if not hist_on():
        return "\n".join(tags)
    trades = [t for t in tags if "⇄" in t]
    paid = ""
    for t in (t for t in tags if t not in trades):
        paid += (" + " if t.startswith("A/P") else " · ") + t if paid else t
    return "\n".join(x for x in [paid, *trades] if x)


def type_name(sh):
    return X.type_names.get((sh.get("shiftTypeId") or "").upper())


# The day's history at the bottom of its description (user 2026-12-30), from SkyRoster's own
# changeHistory: below an empty line, one line per real change, newest first, just the time and
# before → after ("16/11 14:47  DS → T16" - no labels; the oldest line = when the day was first
# published, "10/11 11:44  DS", on every day, user: the codes speak for themselves); a
# trade is not there but in its own line above, with its time; an A/P is "30/12 12:44  T16 +2h".
# Each history entry holds the shift as it was BEFORE that change (checked on several days); the
# last one is followed by the current shift. Republishes that change nothing are left out, and so
# is the first publish (entry with no shift). Times = when the roster changed, Lisbon time.
# pay_tag() (the WhatsApp diff) reads only the text above the empty line.
HIST_MARK = ""    # an empty line between the description and the history (user 2026-12-31; was "-")
HIST_PAD = "\u2003\u2009"   # ≈ the width of "► " (user 2026-12-31)
# Every change, whatever its kind (user 2026-12-30): SkyRoster's app shows the roster as it is
# right now (checked: approvals and planner edits there before any "published" notification;
# a month is visible from when it is created), so each entry's time = when people could see it.
# SkyRoster's "Escala Publicada published" notifications are only diff snapshots the planners
# send now and then - not when a change became visible.


def above_history(desc):
    lines = [l.strip() for l in (desc or "").split("\n")]
    return "\n".join(lines[:lines.index(HIST_MARK)] if HIST_MARK in lines else lines)


def _hist_sig(sh):
    return sh and ((sh.get("shiftTypeId") or "").upper(), sh.get("startTime"), sh.get("endTime"))


def _hist_epoch(s):
    import calendar
    return calendar.timegm(time.strptime(s[:19], "%Y-%m-%dT%H:%M:%S"))


def day_history(d, now_code=None, extra=(), ap=None):
    """[("17/12 12:54  T16 → T14", True), ("18/09 12:14  T14 +2h", False), ...] newest first, for
    one roster day; the flag = the line may carry the ► (an A/P may not, see with_history).
    Walks the states (entry i = before its change, so the state after it = entry i+1, the last
    one = now). An empty state in between (the planner removes a shift and puts one back a
    minute later) is skipped, so that shows as one change;
    every change makes a line. now_code: the day ends with no shift because a leave/duty
    took it (the request's code, "DA"): that last change is "T14 → DA" (user 2026-12-31).
    extra = more (epoch, line, may carry ►) lines, e.g. the request itself: "RQ DA".
    ap = ("A/P TS 2h", 2): the shift's extension as SkyRoster pays it; the change that added
    exactly those hours reads "+ A/P TS 2h", as the summary has it, not "T16 +2h", and the one that
    took them off "- A/P TS 2h" (user 2026-12-31)."""
    hs = sorted(d.get("changeHistory") or [], key=lambda h: (h.get("changedAt") or "", h.get("version") or 0))
    states = [h.get("shift") for h in hs] + [d.get("shift")]
    cur = next((x for x in states if x), None)
    lines = list(extra)                               # (epoch, line, may carry the ►)
    # the first time the day had a shift (published), even if it never changed (user 2026-12-31):
    # entry i holds the state before it, so a state first seen in entry i>0 came at entry i-1
    first = next((i for i, x in enumerate(states) if x), None)
    if first is not None and hs:
        lines.append((_hist_epoch(hs[max(first - 1, 0)]["changedAt"]), shift_code(states[first]), True))
    for i, h in enumerate(hs):
        b = states[i + 1]
        if not b and now_code and cur and not any(states[i + 1:]):   # from here on no shift: the leave took it
            lines.append((_hist_epoch(h["changedAt"]), f"{shift_code(cur)} → {now_code}", True))
            cur = None
            continue
        if not b or _hist_sig(b) == _hist_sig(cur):
            continue
        a, cur = cur, b
        if h.get("changeReason") in ("SWAP_APPROVAL", "SWAP_MIRROR_APPROVAL") or (b.get("swapped") and not a.get("swapped")):
            continue                                  # a trade: its own line, from the trade list (below)
        ca, cb = shift_code(a), shift_code(b)
        if ca == cb:                                  # same code, longer/shorter (an A/P): "T16 +2h" (user)
            mins = lambda s: (time.mktime(time.strptime(s["endTime"][:16], "%Y-%m-%dT%H:%M"))
                              - time.mktime(time.strptime(s["startTime"][:16], "%Y-%m-%dT%H:%M"))) / 60
            dh = (mins(b) - mins(a)) / 60
            hm = lambda s: f"{s['startTime'][11:16]}-{s['endTime'][11:16]}"
            if ap and abs(dh) == ap[1]:               # the A/P put on or taken off: "+ A/P TS 2h" / "- A/P TS 2h"
                change = ("+ " if dh > 0 else "- ") + ap[0]
            else:                                     # same length, moved: the times
                change = f"{ca} {dh:+g}h" if dh else f"{ca} {hm(a)} → {hm(b)}"
        else:
            change = f"{ca} → {cb}"
        lines.append((_hist_epoch(h["changedAt"]), change, ca != cb))
    date = next((x["date"][:10] for x in states if x and x.get("date")), "")
    for t, who, a, b, _t in X.trades.get(date, []):   # trades: approval time, with whom, given → got
        lines.append((t or 0, f"{TRADE_MARK or '⇄'} {a} → {b}", True))
    # newest first; two in the same minute: the later one in the history first (it is the newer)
    return [(f"{time.strftime('%d/%m %H:%M', time.localtime(t))}  {l}" if t else l, mark)
            for _, (t, l, mark) in sorted(enumerate(lines), key=lambda x: (x[1][0], x[0]), reverse=True)]


# Everyone since 2026-12-31 (user; was mine only); CFG "day_history": "me" = only my calendar again.
HIST_ALL = CFG.get("day_history", "all") != "me"


def hist_on():
    """The day history (and its shorter trade line) for this run's person."""
    return HIST_ALL or (X.emp or "").upper() == ((CFG.get("me") or {}).get("employee") or "").upper()


def with_history(desc, d, now_code=None, extra=(), ap=None):
    if not hist_on() or not (d or extra):
        return desc
    lines = day_history(d or {}, now_code, extra, ap)
    if not lines:
        return desc
    # every line indented by about the width of "► ", which marks the latest change and so hangs
    # out on the left (user 2026-12-31); em space + thin space: not collapsed by Google or Nextcloud.
    # The ► goes on the latest line that put the person on the shift they work: an A/P (same
    # shift, hours added or moved) can be newer but is not that line (user 2026-12-31: a
    # "T16 +2h" is still a T16, so the ► stays on the "DS → T16" above it)
    at = next((i for i, (_, m) in enumerate(lines) if m), 0)
    top = [HIST_PAD + l for l in desc.split("\n")] + [HIST_MARK] if desc else []
    return "\n".join(top + [("► " if i == at else HIST_PAD) + l for i, (l, _) in enumerate(lines)])


def shift_events(days):
    """{uid: event} for roster days; event = dict(summary, start, end, allday, desc, transp[, loc, geo])."""
    ev = {}
    for d in days:
        sh = d.get("shift")
        if not sh:
            continue                      # no shift that day (leave etc. comes from the request lists)
        code = shift_code(sh)
        uid = f"skyroster-day-{d['epochDay']}"
        if sh.get("shiftOff"):
            if OFF_DAYS:
                tt = trade_tags(sh["date"])    # a day off you got through a trade says so
                color, cls = type_color(sh, "off")
                ev[uid] = dict(summary=traded(code, tt or sh.get("swapped")), start=ymd(sh["date"]), end=None, allday=True,
                               desc=with_history(with_name("\n".join(tt), type_name(sh), code), d),   # trade note, then the type's name
                               transp="TRANSPARENT", color=color, cls=cls)
            continue
        tags, splits = [], []
        given = first_given_type(sh["date"]) if sh.get("swapped") else None
        if given:
            # Supplementary work (TS/BHT) = working on one's own rest day at the company's
            # request; a trade only decides who works when. It is mine only if I gave away a
            # rest day (DC/DS) AND took a shift that was itself supplementary (carries a work
            # request) - paid per that request. Anything else is a plain trade: a normal working
            # day given away, or a colleague's regular rotation shift taken on my rest day.
            if given in X.off_types and sh.get("replacing"):
                split = X.work_by_date.get(sh["date"][:10])
                if split and any(split):
                    tags.append(pay(*split))
                    splits.append(split)
        elif sh.get("replacing"):         # worked through my own work request: who pays it
            split = next((X.work[k] for k in ((sh.get("replacementRequestId") or "").upper(), (sh.get("id") or "").upper(),
                                              (sh["date"][:10], (sh.get("shiftTypeId") or "").upper())) if k in X.work), None)
            if split and any(split):
                tags.append(pay(*split))      # no hours found: no tag - only what SkyRoster states
            splits.append(split or (0, 0))
        # Working on an observed holiday: paid for the shift's own working time as SkyRoster states
        # it (workMinutes), on the day SkyRoster files it - a night shift wholly on the day it ends
        # (N22 31 Dec -> 1 Jan = 10 h on 1 Jan; user 2026-12-24: that is how it is paid). A shift
        # that is itself TS/BHT is paid only as that, so no Feriado tag then.
        holiday = sh["date"][:10] in X.holidays
        if holiday and not any(any(s) for s in splits):
            mins = sh.get("workMinutes")
            tags.insert(0, f"Feriado {mins / 60:g}h" if mins else "Feriado")
        if sh.get("swapped"):
            tags += trade_tags(sh["date"])     # no details: nothing - the title already says ⇄
        ext = X.ext.get((sh.get("id") or "").upper()) or X.ext.get(sh["startTime"][:16])
        if ext and any(ext):
            tags.append("A/P " + pay(*ext))   # antecipação/prolongamento (shift extension)
            splits.append(ext)
        color, cls = work_color(splits) or ((COLORS["holiday"], "holiday") if holiday else type_color(sh, "shift"))
        ev[uid] = dict(summary=traded(code, sh.get("swapped")), start=hms(sh["startTime"]), end=hms(sh["endTime"]), allday=False,
                       desc=with_history(with_name(pay_lines(tags), type_name(sh), code), d,
                                         ap=("A/P " + pay(*ext), sum(ext)) if ext and any(ext) else None),   # one note per line (user 2026-12-28): TS/BHT, ⇄ trade, A/P, then the type's name
                       transp="OPAQUE", loc=CFG.get("location"), geo=CFG.get("geo"),   # workplace: working shifts only
                       color=color, cls=cls)
    return ev


def days_of(r):
    """Calendar days (YYYY-MM-DD) a whole-day request covers."""
    t = time.mktime(time.strptime(r["startDateTime"][:10] + " 12", "%Y-%m-%d %H"))
    last = r["endDateTime"][:10]
    out = []
    while time.strftime("%Y-%m-%d", time.localtime(t)) <= last:
        out.append(time.strftime("%Y-%m-%d", time.localtime(t)))
        t += 86400
    return out


def numbering(reqs):
    """{(requestId, YYYY-MM-DD): "F01"} - a running count per year and prefix for the types in
    CFG["numbered_leave"] ({"<type number>": "<prefix>"}), e.g. vacation days F01, F02, ..."""
    num_types = CFG.get("numbered_leave", {})
    days = []
    for r in reqs:
        n = r["typeName"].partition(" - ")[0].strip()
        if n in num_types and r.get("status") in ("APPROVED", "PENDING") and not r.get("isTimeBased"):
            days += [(dd, num_types[n], r["requestId"]) for dd in days_of(r)]
    out, count = {}, {}
    for dd, prefix, rid in sorted(days):
        k = (dd[:4], prefix)
        count[k] = count.get(k, 0) + 1
        out[(rid, dd)] = f"{prefix}{count[k]:02d}"
    return out


# A pending request's title: "RQ Mo", as its history line says (user 2026-12-31). Older state and
# snapshots still hold "Mo (pendente)": norm_title() reads both the same, so the switch itself is
# no change to the WhatsApp messages or alerts.
PENDING = "RQ "
OLD_PENDING = " (pendente)"


def pend_title(name, pending):
    return PENDING + name if pending else name


def norm_title(t):
    return PENDING + t[:-len(OLD_PENDING)] if t and t.endswith(OLD_PENDING) else t


def is_pending(t):
    return norm_title(t or "").startswith(PENDING)


def direct(r):
    """Inserted on the roster already approved - no approval steps, so nobody requested it (the
    team lists say; requests from elsewhere carry no "steps" and count as requested)."""
    return r.get("status") == "APPROVED" and r.get("steps") == 0


def request_events(r, nums, days=None):
    """[(uid, event or None)] for a leave/duty request (None = cancelled/rejected: delete).
    days = {YYYY-MM-DD: roster day}: with the day history on, a whole-day request is one event
    per day (uid-YYYYMMDD), each with its day's history (user 2026-12-31: a DA, vacation...
    split by day, "17/12 14:42  T14 → DA")."""
    days = days or {}
    uid = f"skyroster-req-{r['requestId'].lower()}"
    if r.get("status") not in ("APPROVED", "PENDING"):
        return [(uid, None)]
    s, e = r["startDateTime"], r["endDateTime"]
    num, _, rest = r["typeName"].partition(" - ")
    # title = SkyRoster's own code for the type (LF, DA, FV, IM, fp...), as its grid shows it;
    # CFG["leave_codes"] only for deliberate exceptions; no code at all -> the type's name
    name = CFG.get("leave_codes", {}).get(num.strip()) or r.get("rosterCode") or (rest or r["typeName"])
    pend = r.get("status") == "PENDING"                                   # title "RQ Mo" (user 2026-12-31; was "Mo (pendente)")
    st = {"status": "TENTATIVE"} if pend else {}                      # pending requests really are tentative
    if r["typeName"] in CFG.get("hidden_types", []) or num.strip() in CFG.get("hidden_types", []):
        return [(uid, None)]                               # bookkeeping entries, not days (config)
    split = X.duty.get(r["requestId"].upper())
    desc = with_name(pay(*split) if split and any(split) else "", r["typeName"], name)   # TS/BHT, then the type's name
    # its type's colour, as SkyRoster's grid shows it (duties too, whoever pays them)
    dcol = {"color": r.get("color") or None, "cls": "duty" if r.get("_kind") == "duty" else "leave"}
    transp = "OPAQUE" if r.get("_kind") == "duty" else "TRANSPARENT"   # duties = busy (work), leave = free
    if r.get("isTimeBased"):
        # its own history, apart from the shift that day (user 2026-12-31: an IM is not mixed with
        # the M08): when it was requested, and when it went on the roster ("+ IM 08:00-12:00" - the
        # day's DUTY/LEAVE_APPROVAL for this request, else its last approval step)
        # Put on the roster already approved (no approval steps: the planners inserted it, nobody
        # asked): just the "+ IM" line, no "RQ" (user 2026-12-31)
        tdesc = desc
        if hist_on():
            extra = [(r["created"], f"RQ {name}", True)] if r.get("created") and not direct(r) else []
            if not pend:
                rid = r["requestId"].upper()
                on = [_hist_epoch(h["changedAt"]) for h in ((days.get(s[:10]) or {}).get("changeHistory") or [])
                      if (h.get("leaveDutyRequestId") or "").upper() == rid and h.get("changedAt")]
                at = max(on) if on else r.get("approved") or (r.get("created") if direct(r) else None)
                if at:
                    extra.append((at, f"+ {name} {s[11:16]}-{e[11:16]}", True))
            tdesc = with_history(desc, None, None, extra)
        return [(uid, dict(summary=pend_title(name, pend), start=hms(s), end=hms(e), allday=False, desc=tdesc, transp=transp, **dcol, **st))]
    # (per-day numbering only if CFG "numbered_leave" asks for it - unset since 2026-12-23: we don't count
    # days ourselves; a count SkyRoster itself provides would belong in the description)
    if hist_on() or any((r["requestId"], dd) in nums for dd in days_of(r)):   # one event per day
        out = []
        for dd in days_of(r):
            nxt = time.strftime("%Y%m%d", time.localtime(time.mktime(time.strptime(dd + " 12", "%Y-%m-%d %H")) + 86400))
            dd_desc = " · ".join(x for x in (nums.get((r["requestId"], dd), ""), desc) if x)   # the count, if numbered
            # the day's history, with when the request was made: "28/12 13:11  RQ Mo" (user 2026-12-31);
            # pending: the shift is still there, so no "→ Mo" yet
            # inserted already approved: no "RQ". A whole-day leave REPLACES the shift ("T14 → DA",
            # from the day's history); a day the roster has no history for never had a shift - the
            # leave was there before the month was published - so just "24/08 16:10  DA", the
            # state it started in, like a first publication (user 2026-12-31: a DA is no "+")
            # Requested and approved for a day the roster has no history for (asked before the month
            # was published): "RQ LF" and, at its approval, "LF" - without it, it reads as still pending
            rq = []
            nohist = not (days.get(dd) or {}).get("changeHistory")
            if r.get("created"):
                if not direct(r):
                    rq = [(r["created"], f"RQ {name}", True)]
                    if nohist and not pend and r.get("approved"):
                        rq.append((r["approved"], name, True))
                elif nohist:
                    rq = [(r["created"], name, True)]
            dd_desc = with_history(dd_desc, days.get(dd), None if pend else name, rq)
            out.append((f"{uid}-{dd.replace('-', '')}",
                        dict(summary=pend_title(name, pend), start=dd.replace("-", ""), end=nxt, allday=True,
                             desc=dd_desc, transp=transp, **dcol, **st)))
        return out
    last = time.strptime(e[:10], "%Y-%m-%d")           # whole days: all-day event, DTEND is exclusive
    endx = time.strftime("%Y%m%d", time.localtime(time.mktime(last) + 36 * 3600))
    return [(uid, dict(summary=pend_title(name, pend), start=ymd(s), end=endx, allday=True, desc=desc, transp=transp, **dcol, **st))]


def collect(emp, start, end, own=True):
    """Everything in start..end plus what each part of it may delete (own=False: a colleague -
    the team-wide lists instead of my personal ones, leave and duties included).
    People are synced one after the other, so the module-level X is this person's for the run.
    covered = months (YYYYMM) that returned shifts - only there may missing day events be deleted
    (a month without data = not published yet or a hiccup, never "all removed");
    cancelled = request uids SkyRoster now reports as cancelled/rejected (incl. their per-day events);
    req_from = oldest request date the lists return (they only hold recent requests, so
    older leave events are never deleted for being absent)."""
    global X
    # everyone (me too) from the team-wide lists when they are configured - one source for all;
    # my personal lists are the fallback (and cmd_types still uses them)
    team = "team_work" in PATHS
    ev, covered = {}, set()
    # the whole window in one request (checked: identical to one request per month); "covered"
    # = months that returned shifts, as before - only there may missing day events be deleted
    days = roster_days(emp, start, end)
    if "shift_types" in PATHS and not STATIC_REFRESH:   # a shift type the kept list doesn't know: refetch it
        try:
            known = {t["id"].upper() for t in static("shift_types", lambda: api("GET", PATHS["shift_types"])).get("result", [])}
            if {(d["shift"].get("shiftTypeId") or "").upper() for d in days if d.get("shift")} - known - {""}:
                static_drop("shift_types")
        except Exception:
            pass
    X = Extras(emp=emp, team=(start, end) if team or not own else None)
    for d in days:
        if d.get("shift"):
            covered.add(time.strftime("%Y%m", time.gmtime(d["epochDay"] * 86400)))
    ev.update(shift_events(days))
    reqs = team_requests(start, end, emp) if "team_leave" in PATHS else requests_list() if own else []
    nums = numbering(reqs)
    by_date = {time.strftime("%Y-%m-%d", time.gmtime(d["epochDay"] * 86400)): d for d in days}
    cancelled, req_from = set(), None
    for r in reqs:
        req_from = min(req_from or r["startDateTime"][:10], r["startDateTime"][:10])
        for uid, e in request_events(r, nums, by_date):
            if e is None:
                cancelled.add(uid)
            elif start.replace("-", "") <= e["start"][:8] <= end.replace("-", ""):
                ev[uid] = e
    return ev, covered, cancelled, (req_from or "9999-12-31").replace("-", "")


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
    lines = ["BEGIN:VCALENDAR", "VERSION:2.0", "PRODID:-//kraken//skyrostarr//EN", "CALSCALE:GREGORIAN",
             *([] if e["allday"] else VTIMEZONE.split("\n")),
             "BEGIN:VEVENT", f"UID:{uid}", "DTSTAMP:" + time.strftime("%Y%m%dT%H%M%SZ", time.gmtime()),
             *when, f"SUMMARY:{ics_escape(e['summary'])}", *([f"DESCRIPTION:{ics_escape(e['desc'])}"] if e.get("desc") else []),
             *([f"LOCATION:{ics_escape(e['loc'])}"] if e.get("loc") else []),
             *([f"COLOR:{css_color(e['color'])}"] if css_color(e.get("color")) else []),
             # coordinates for navigation, whatever the shown name: GEO (standard) and
             # Apple's structured location (Calendar/Maps on iOS/macOS); geo = [lat, lon]
             *([f"GEO:{e['geo'][0]};{e['geo'][1]}",
                f"X-APPLE-STRUCTURED-LOCATION;VALUE=URI;X-APPLE-RADIUS=100;X-TITLE={ics_escape(e.get('loc') or '')}:"
                f"geo:{e['geo'][0]},{e['geo'][1]}"] if e.get("geo") else []),
             f"STATUS:{e.get('status', 'CONFIRMED')}",                  # no status = "tentative" in some apps (Tesla)
             f"TRANSP:{e['transp']}", "END:VEVENT", "END:VCALENDAR"]
    return "\r\n".join(lines) + "\r\n"


# ---------------------------------------------------------------- Nextcloud (CalDAV, stdlib only)

# A timed event crossing midnight (night shifts: N22 22:00 -> 08:00) is drawn per person as the
# config's "night_view" says (in "me", in a "people" entry, or top-level for everyone):
#   "whole"           one event 22:00 -> 08:00, as SkyRoster has it
#   "split"           two events, up to midnight and from it (default: user 2026-12-24, Google
#                     first, then Nextcloud too - "looks better")
#   "after-midnight"  only 00:00 -> 08:00 (user 2026-12-28: tidier on Google), description as
#                     any shift's - no length note: "N22" says it, everyone knows the real hours
# Display only: state, diffing, alerts and the digest still see one event 22:00 -> 08:00.
# The part from midnight has UID ours + SPLIT. complete() checks exactly the parts the mode
# wants, so changing the mode rewrites the night events once (the other parts get deleted).
SPLIT = "-after-midnight"
NIGHT_VIEWS = ("whole", "split", "after-midnight")


def calendar_description(p, synced_at):
    """The calendar's own description (user 2026-12-29), only what is switched on (settings page):
         SkyRoster @ 2026.12.29 - 22:09      the last successful read from SkyRoster
         gCalendar                           each e-mail switched to "share"
           someone@example.org
         Whatsapp                            each mobile switched to get the WhatsApp messages
           900000000                         Portuguese numbers without the 351, others +<code>
    A heading without anything switched on is left out. Indented with no-break spaces (a web view
    would swallow plain leading spaces). Written after every run that read SkyRoster."""
    ind = "\u00a0\u00a0"
    lines = [time.strftime("SkyRoster @ %Y.%m.%d - %H:%M", time.localtime(synced_at))]
    if p.get("share_emails"):
        lines += ["gCalendar"] + [ind + a for a in p["share_emails"]]
    if p.get("whatsapp"):
        lines += ["Whatsapp"] + [ind + (n[3:] if n.startswith("351") and len(n) == 12 else "+" + n) for n in p["whatsapp"]]
    return "\n".join(lines)


def night_view(c):
    """A person's night_view (their config entry), else the top-level one, else "split"."""
    v = (c or {}).get("night_view") or CFG.get("night_view") or "split"
    if v not in NIGHT_VIEWS:
        raise RuntimeError(f"night_view {v!r}: must be one of {', '.join(NIGHT_VIEWS)}")
    return v


def split_parts(uid, e, view="split"):
    """[(uid, event)] as the calendar gets them: a timed event running into the next day per view."""
    if not e["allday"] and view != "whole":
        mid = time.strftime("%Y%m%dT000000", time.localtime(time.mktime(time.strptime(e["start"][:8] + " 12", "%Y%m%d %H")) + 86400))
        if e["start"] < mid < e["end"] and e["end"][:8] == mid[:8]:
            if view == "split":
                return [(uid, {**e, "end": mid}), (uid + SPLIT, {**e, "start": mid})]
            return [(uid + SPLIT, {**e, "start": mid})]
    return [(uid, e)]


def stale_parts(uid, parts):
    """The UIDs of this event's parts the view doesn't want (left from another view)."""
    return {uid, uid + SPLIT} - {u for u, _ in parts}


class CalDAV:
    def __init__(self, view="split"):
        self.view = view
        self.base = os.environ.get("NEXTCLOUD_URL", "https://cloud.jpc.onl").rstrip("/")
        self.user = os.environ.get("NEXTCLOUD_USER", "zp")
        pw_file = os.environ.get("NEXTCLOUD_PASSWORD_FILE") or os.path.join(os.environ.get("CREDENTIALS_DIRECTORY", "/nonexistent"), "nextcloud")
        pw = Path(pw_file).read_text().strip()
        self.auth = "Basic " + base64.b64encode(f"{self.user}:{pw}".encode()).decode()
        self.cal = f"/remote.php/dav/calendars/{self.user}/{os.environ.get('SKYROSTARR_CALENDAR', 'roster')}/"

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
<d:displayname>{os.environ.get("SKYROSTARR_CALENDAR_NAME", "SkyRostarr")}</d:displayname>
<c:supported-calendar-component-set><c:comp name="VEVENT"/></c:supported-calendar-component-set>
</d:prop></d:set></c:mkcalendar>""", {"Content-Type": "application/xml"})
            print("created calendar", self.cal)

    def set_description(self, text):
        x = text.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")
        self.req("PROPPATCH", self.cal, f"""<?xml version="1.0" encoding="utf-8"?>
<d:propertyupdate xmlns:d="DAV:" xmlns:c="urn:ietf:params:xml:ns:caldav"><d:set><d:prop>
<c:calendar-description>{x}</c:calendar-description></d:prop></d:set></d:propertyupdate>""", {"Content-Type": "application/xml"})

    def our_hrefs(self):
        _, xml = self.req("PROPFIND", self.cal, '<?xml version="1.0"?><d:propfind xmlns:d="DAV:"><d:prop><d:getetag/></d:prop></d:propfind>',
                          {"Depth": "1", "Content-Type": "application/xml"})
        self.have = {m.split("/")[-1][:-4] for m in re.findall(r"<d:href>([^<]*skyroster-[^<]*\.ics)</d:href>", xml)}
        return {u.removesuffix(SPLIT) for u in self.have}      # either half = the event is there

    def put(self, uid, ics):
        self.req("PUT", self.cal + uid + ".ics", ics, {"Content-Type": "text/calendar; charset=utf-8"})

    def put_event(self, uid, e):
        parts = split_parts(uid, e, self.view)
        for u, pe in parts:
            self.put(u, to_ics(u, pe))
            self.have.add(u)
        for u in stale_parts(uid, parts):      # no longer crossing midnight, or another view
            self._delete(u)

    def delete(self, uid):
        self.req("DELETE", self.cal + uid + ".ics", ok=(200, 204, 404))
        self.have.discard(uid)
        self._delete(uid + SPLIT)

    def _delete(self, uid):
        if uid in self.have:
            self.req("DELETE", self.cal + uid + ".ics", ok=(200, 204, 404))
            self.have.discard(uid)

    def complete(self, uid, e):
        parts = split_parts(uid, e, self.view)
        return all(u in self.have for u, _ in parts) and not stale_parts(uid, parts) & self.have


# ---------------------------------------------------------------- Google Calendar (colleagues)
# The same event dicts through the Calendar API (Google's CalDAV would drop the colours).
# Sign-in: `skyrostarr google-login` (the family sync's OAuth "Desktop app" client, its own
# token in $SKYROSTARR_STATE/google-token.json), scope calendar.app.created = only calendars
# this app made itself - never the primary or the family calendar. So the sync creates each
# colleague's calendar and keeps its id in their state dir; the user shares it in the UI.

# + calendar.acls (user 2026-12-29): share those calendars with the addresses switched to "share"
# on the settings page - the account is a dedicated one, owning only these calendars
GOOGLE_SCOPE = "https://www.googleapis.com/auth/calendar.app.created https://www.googleapis.com/auth/calendar.acls"
ACL_SCOPE = "https://www.googleapis.com/auth/calendar.acls"
ACL_ROLE = "writer"      # "make changes to events" (user 2026-12-29): the level where colleagues see event colours
GOOGLE_TOKEN = STATE_DIR / "google-token.json"
# Google has 11 event colours (ids "1".."11", hex as its UI shows them). SkyRoster's night teal
# would land on Graphite, so classes first: TS Banana, BHT Tomato, holiday Flamingo, rotation Blueberry,
# projection Graphite; anything else (other shifts, leave, duties, days off) its nearest colour,
# and none (the calendar's own) when SkyRoster's is a grey (rest days).
GPALETTE = {"1": "#7986cb", "2": "#33b679", "3": "#8e24aa", "4": "#e67c73", "5": "#f6bf26", "6": "#f4511e",
            "7": "#039be5", "8": "#616161", "9": "#3f51b5", "10": "#0b8043", "11": "#d50000"}
GCLASS = {"ts": "5", "bht": "11", "holiday": "4", "rotation": "9", "proj": "8"}
# Google shows event colours to the owner and to people who may "make changes to events"; with
# "see all event details" only the calendar colour. Colleagues get edit access (2026-12-23), so no
# title markers by default; CFG "google_markers" ({"ts": "🟡", ...} by class) would add them again.
GMARK = dict(CFG.get("google_markers", {}))
GFMT = 5            # Google event format: bumping it rewrites every colleague event once (3 = markers, 4 = none)  # +1 2026-12-31: descriptions in <code>


def google_client():
    f = os.environ.get("GOOGLE_CLIENT_FILE") or os.path.join(os.environ.get("CREDENTIALS_DIRECTORY", "/nonexistent"), "google-client")
    return json.loads(Path(f).read_text())["installed"]


def cmd_google_login(scope=None, token_file=None):
    scope, token_file = scope or GOOGLE_SCOPE, token_file or GOOGLE_TOKEN
    c = google_client()
    verifier = base64.urlsafe_b64encode(secrets.token_bytes(32)).rstrip(b"=").decode()
    challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).rstrip(b"=").decode()
    state, redirect = secrets.token_urlsafe(16), "http://127.0.0.1:8765/"
    print("1. Open this link, sign in with the Google account that should own the calendars, allow:\n")
    print("https://accounts.google.com/o/oauth2/v2/auth?" + urllib.parse.urlencode({
        "client_id": c["client_id"], "redirect_uri": redirect, "response_type": "code", "scope": scope,
        "access_type": "offline", "prompt": "consent", "state": state,
        "code_challenge": challenge, "code_challenge_method": "S256"}) + "\n")
    print("2. The browser then fails to open a 127.0.0.1 page - that's expected.")
    print("   Copy that page's FULL address from the address bar and paste it here.\n")
    q = urllib.parse.parse_qs(urllib.parse.urlsplit(input("address: ").strip()).query)
    if "error" in q:
        raise SystemExit(f"Google refused: {q['error'][0]}")
    if q.get("state", [""])[0] != state or "code" not in q:
        raise SystemExit("that address doesn't belong to this sign-in - run google-login again")
    body = urllib.parse.urlencode({"client_id": c["client_id"], "client_secret": c["client_secret"], "code": q["code"][0],
                                   "redirect_uri": redirect, "grant_type": "authorization_code", "code_verifier": verifier}).encode()
    with urllib.request.urlopen(urllib.request.Request("https://oauth2.googleapis.com/token", data=body), timeout=30) as r:
        tok = json.load(r)
    if not tok.get("refresh_token"):
        raise SystemExit("Google sent no refresh token - remove the app's access at myaccount.google.com and try again")
    STATE_DIR.mkdir(parents=True, exist_ok=True)
    fd = os.open(token_file, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w") as f:
        json.dump({"refresh_token": tok["refresh_token"], "scope": tok.get("scope")}, f)
    print("signed in to Google; token stored")


def google_access(token_file=None, login="google-login"):
    """a fresh access token from a stored Google sign-in"""
    token_file = token_file or GOOGLE_TOKEN
    if not token_file.exists():
        raise LoginNeeded(f"no Google sign-in - run: sudo skyrostarr {login}")
    c, t = google_client(), json.loads(token_file.read_text())
    body = urllib.parse.urlencode({"client_id": c["client_id"], "client_secret": c["client_secret"],
                                   "refresh_token": t["refresh_token"], "grant_type": "refresh_token"}).encode()
    try:
        with urllib.request.urlopen(urllib.request.Request("https://oauth2.googleapis.com/token", data=body), timeout=30) as r:
            return json.load(r)["access_token"]
    except urllib.error.HTTPError as e:
        if e.code in (400, 401):
            raise LoginNeeded(f"Google sign-in rejected (HTTP {e.code}) - log in again: sudo skyrostarr {login}")
        raise


def g_desc(desc):
    """Google: the description in <code> (monospace, so the history lines up; user 2026-12-31,
    tested on the web app). Nextcloud gets the plain text."""
    if not desc:
        return ""
    return "<code>" + desc.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;").replace("\n", "<br>") + "</code>"


class GoogleCal:
    API = "https://www.googleapis.com/calendar/v3"

    def __init__(self, person):
        self.token = google_access()
        self.p, self.idfile, self.ids, self.colors = person, person["state"] / "google-calendar.json", {}, {}
        self.recoloured = set()            # events found in another colour than ours (put back)
        self.cal = json.loads(self.idfile.read_text())["id"] if self.idfile.exists() else None
        # our uid -> the iCalUID it has on Google, where that had to change: an event deleted by
        # hand keeps its iCalUID on Google for good (Bin, then a tombstone once deleted forever),
        # so it comes back under a new one (user 2026-12-29: SkyRoster wins). Everything else
        # here keeps speaking our uid; only the Google side sees the new one.
        self.aliasfile = person["state"] / "google-uids.json"
        self.alias = json.loads(self.aliasfile.read_text()) if self.aliasfile.exists() else {}

    def gid(self, uid):
        """The iCalUID this event of ours has on Google."""
        return self.alias.get(uid, uid)

    def realias(self, uid):
        """A new iCalUID for uid (<uid>-r2, -r3, ...), remembered across runs."""
        m = re.fullmatch(re.escape(uid) + r"-r(\d+)", self.gid(uid))
        self.alias[uid] = f"{uid}-r{int(m.group(1)) + 1 if m else 2}"
        tmp = self.aliasfile.with_suffix(".tmp")
        tmp.write_text(json.dumps(self.alias))
        os.replace(tmp, self.aliasfile)
        return self.alias[uid]

    def req(self, method, path, body=None, ok=(), quiet=True):
        for attempt in range(6):
            sep = "&" if "?" in path else "?"
            r = urllib.request.Request(f"{self.API}{path}{sep}sendUpdates=none" if quiet else f"{self.API}{path}", method=method,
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
                raise RuntimeError(f"Google {method} {path[:70]}: HTTP {e.code} {e.read()[:200]!r}")

    def ev_path(self, eid=""):
        return f"/calendars/{urllib.parse.quote(self.cal, safe='')}/events" + (f"/{eid}" if eid else "")

    def sync_sharing(self, force=False):
        """Share the calendar with every address switched to "share" (settings page), with ACL_ROLE;
        take back access SkyRostarr gave when its switch goes off. Shares made by hand in Google are
        never changed or removed. Google e-mails the address when it is shared (that's how they add
        it); no e-mail on removal. Requests only when the switches changed, and on force (the nightly
        run: catches hand edits in Google, retries failures). Status per address in sharing.json."""
        f = self.p["state"] / "sharing.json"
        st = json.loads(f.read_text()) if f.exists() else {}
        want = {a.lower(): a for a in self.p.get("share_emails") or []}
        scope_ok = ACL_SCOPE in (json.loads(GOOGLE_TOKEN.read_text()).get("scope") or "")
        shared = {a for a, s in st.items() if s.get("status") == "shared"}
        # failures wait for the nightly retry; "needs the sign-in" ones go as soon as the sign-in has it
        tried = {a for a, s in st.items() if s.get("status", "").startswith("failed")
                 or (not scope_ok and s.get("status", "").startswith("needs"))}
        ours_off = {a for a in shared if st[a].get("by_us") and a not in want}
        # switched off and nothing of ours to take back: just forget the status (no request)
        stale = [a for a in st if a not in want and a not in ours_off]
        for a in stale:
            del st[a]
        if not force and not (set(want) - shared - tried) and not ours_off:
            if stale:
                tmp = f.with_suffix(".tmp")
                tmp.write_text(json.dumps(st))
                os.replace(tmp, f)
            return
        now = int(time.time())
        if not scope_ok:
            for a in set(want) - shared:
                st[a] = {"status": "needs the Google sign-in with sharing: sudo skyrostarr google-login", "at": now}
            print(f"note: {self.p['name']}: sharing not applied - Google sign-in lacks the sharing permission")
        else:
            _, acl = self.req("GET", f"/calendars/{urllib.parse.quote(self.cal, safe='')}/acl", quiet=False)
            rules = {(r.get("scope") or {}).get("value", "").lower(): r for r in (acl or {}).get("items", [])
                     if (r.get("scope") or {}).get("type") == "user"}
            for a, addr in want.items():
                if a in rules:                   # shared already (by us, or by hand: then it stays by hand)
                    st[a] = {"status": "shared", "role": rules[a]["role"], "by_us": st.get(a, {}).get("by_us", False),
                             "at": st.get(a, {}).get("at", now)}
                    continue
                try:
                    self.req("POST", f"/calendars/{urllib.parse.quote(self.cal, safe='')}/acl?sendNotifications=true",
                             {"role": ACL_ROLE, "scope": {"type": "user", "value": addr}}, quiet=False)
                    st[a] = {"status": "shared", "role": ACL_ROLE, "by_us": True, "at": now}
                    print(f"{self.p['name']}: calendar shared with {addr}")
                except Exception as e:
                    st[a] = {"status": f"failed: {str(e)[-160:]}", "at": now}
                    print(f"note: {self.p['name']}: sharing with {addr} failed ({e})")
            for a in list(st):
                if a in want:
                    continue
                if st[a].get("by_us") and st[a].get("status") == "shared" and a in rules:
                    rid = urllib.parse.quote(rules[a]["id"], safe="")
                    self.req("DELETE", f"/calendars/{urllib.parse.quote(self.cal, safe='')}/acl/{rid}", ok=(404, 410), quiet=False)
                    print(f"{self.p['name']}: access for {a} taken back")
                del st[a]                        # switched off: no status to keep (hand shares stay in Google)
        tmp = f.with_suffix(".tmp")
        tmp.write_text(json.dumps(st))
        os.replace(tmp, f)

    def set_description(self, text):
        """the calendar's description (calendar_description), only when it changed"""
        info = json.loads(self.idfile.read_text())
        if info.get("description") != text:
            self.req("PATCH", f"/calendars/{urllib.parse.quote(self.cal, safe='')}", {"description": text})
            self._save_info({**info, "description": text})

    def _save_info(self, info):
        tmp = self.idfile.with_suffix(".tmp")
        tmp.write_text(json.dumps(info))
        os.replace(tmp, self.idfile)

    def ensure_calendar(self):
        # a new calendar starts with the description of the last read; each run then sets it (set_description)
        want = calendar_description(self.p, self.p.get("synced_at") or time.time())
        name = self.p.get("calendar") or f"SkyRostarr-{self.p['key']}"
        if self.cal:                    # known: trust it - our_hrefs() recreates it if the listing says 404
            info = json.loads(self.idfile.read_text())
            # the name: set once, again only when the settings change it
            # (a rename keeps the calendar, its events and who it's shared with)
            if info.get("name", name) != name:
                self.req("PATCH", f"/calendars/{urllib.parse.quote(self.cal, safe='')}", {"summary": name})
                self._save_info({**info, "name": name})
                print(f"renamed Google calendar {info['name']!r} -> {name!r}")
            return
        _, c = self.req("POST", "/calendars", {"summary": name, "timeZone": LOCAL_TZ, "description": want})
        self.cal = c["id"]
        self._save_info({"id": self.cal, "name": name, "description": want})
        print(f"created Google calendar {name!r}")

    def our_hrefs(self):
        # our uid is the iCalUID; Google picks the event id (an insert may carry one or the other,
        # never both) - remembered here for updates and deletes
        # colorId too: an event recoloured by hand (colleagues can edit) is put back on the next run,
        # at no extra cost - this listing runs every time anyway
        out, q = set(), {"maxResults": "2500", "showDeleted": "false", "fields": "items(id,iCalUID,colorId),nextPageToken",
                         "privateExtendedProperty": "source=kraken-skyroster"}
        while True:
            st, page = self.req("GET", self.ev_path() + "?" + urllib.parse.urlencode(q), ok=(404,))
            if st == 404:                  # the calendar is gone (deleted by hand): make a new one, empty
                print(f"Google calendar for {self.p['key']} not found - creating it again")
                self.cal = None
                self.ensure_calendar()
                return out
            back = {g: u for u, g in self.alias.items()}
            for i in page.get("items", []):
                if i.get("iCalUID"):
                    u = back.get(i["iCalUID"], i["iCalUID"])          # a recreated event: our uid again
                    self.ids[u] = i["id"]
                    self.colors[u] = i.get("colorId")
                    out.add(u.removesuffix(SPLIT))                    # either half = the event is there
            if not page.get("nextPageToken"):
                return out
            q["pageToken"] = page["nextPageToken"]

    def parts(self, uid, e):
        return split_parts(uid, e, self.p.get("night_view", "split"))

    def complete(self, uid, e):
        """exactly the parts the view wants, each in the colour we gave it"""
        parts = self.parts(uid, e)
        ok = not stale_parts(uid, parts) & self.ids.keys()
        for u, pe in parts:
            if u not in self.ids:
                ok = False
            elif self.colors.get(u) != self.color(pe):
                self.recoloured.add(u)
                ok = False
        return ok

    @staticmethod
    def body(uid, e):
        nxt = lambda d8: time.strftime("%Y-%m-%d", time.localtime(time.mktime(time.strptime(d8 + " 12", "%Y%m%d %H")) + 86400))
        dash = lambda d8: f"{d8[:4]}-{d8[4:6]}-{d8[6:8]}"
        if e["allday"]:
            when = {"start": {"date": dash(e["start"])}, "end": {"date": dash(e["end"]) if e.get("end") else nxt(e["start"])}}
        else:
            t = lambda s: f"{dash(s[:8])}T{s[9:11]}:{s[11:13]}:{s[13:15]}"
            when = {"start": {"dateTime": t(e["start"]), "timeZone": LOCAL_TZ},
                    "end": {"dateTime": t(e["end"]), "timeZone": LOCAL_TZ}}
        mark = GMARK.get(e.get("cls") or "")
        col = GoogleCal.color(e)
        return {"iCalUID": uid, "summary": f"{mark} {e['summary']}" if mark else e["summary"], **when,
                "description": g_desc(e.get("desc")), "location": e.get("loc") or "",
                **({"colorId": col} if col else {}), "transparency": "transparent" if e["transp"] == "TRANSPARENT" else "opaque",
                "status": "tentative" if e.get("status") == "TENTATIVE" else "confirmed",
                "reminders": {"useDefault": False},              # never ping the calendar's owner for a colleague's shift
                "extendedProperties": {"private": {"source": "kraken-skyroster"}}}

    @staticmethod
    def color(e):
        if e.get("cls") in GCLASS:
            return GCLASS[e["cls"]]
        rgb = _rgb(e.get("color"))
        if rgb is None or max(rgb) - min(rgb) < 0.15:          # no colour, or a grey: the calendar's own
            return None
        return nearest(e["color"], GPALETTE)

    def put_event(self, uid, e):
        parts = self.parts(uid, e)
        for u, pe in parts:
            self._put(u, pe)
        for u in stale_parts(uid, parts):      # no longer crossing midnight, or another view
            self._delete(u)

    def _put(self, uid, e):
        b = {**self.body(uid, e), "iCalUID": self.gid(uid)}
        eid = self.ids.get(uid)
        if eid:
            st, _ = self.req("PUT", self.ev_path(eid), b, ok=(404, 410))
            if st not in (404, 410):
                time.sleep(0.1)
                return
        for _ in range(5):
            st, r = self.req("POST", self.ev_path(), b, ok=(409,))
            if st != 409:
                eid = r["id"]
                break
            # 409: a copy on Google holds this iCalUID. A live one our listing didn't see (no source
            # mark): take it over. Only deleted ones - the Bin, or a tombstone once deleted forever:
            # a PUT on those answers 200 without bringing the event back (2026-12-27: rewritten every
            # hour, never shown) or 403 (2026-12-28: the person's whole sync failed every run) ->
            # recreate it under a new iCalUID.
            q = urllib.parse.urlencode({"iCalUID": b["iCalUID"], "showDeleted": "true", "fields": "items(id,status)"})
            _, page = self.req("GET", self.ev_path() + "?" + q)
            live = [i["id"] for i in (page or {}).get("items", []) if i.get("status") != "cancelled"]
            if live:
                st, _ = self.req("PUT", self.ev_path(live[0]), b, ok=(403,))
                if st != 403:
                    eid = live[0]
                    break
            old = b["iCalUID"]
            b["iCalUID"] = self.realias(uid)
            print(f"{self.p['key']}: {old} was deleted on Google (it keeps that iCalUID) - recreating it as {b['iCalUID']}")
        else:
            raise RuntimeError(f"Google: could not create {uid} (last iCalUID {b['iCalUID']})")
        self.ids[uid], self.colors[uid] = eid, b.get("colorId")
        time.sleep(0.1)                                    # gentle on the first full backfill

    def delete(self, uid):
        self._delete(uid)
        self._delete(uid + SPLIT)

    def _delete(self, uid):
        eid = self.ids.get(uid)
        if eid:
            self.req("DELETE", self.ev_path(eid), ok=(404, 410))
            self.ids.pop(uid, None)


# ---------------------------------------------------------------- sync + change alerts

def morning():
    """Unix time of the next 08:00 local if it is earlier than that now, else None (= now). For
    notices found by the midnight run (user 2026-12-29: not at night)."""
    t = time.localtime()
    if t.tm_hour >= 8:
        return None
    return int(time.mktime((t.tm_year, t.tm_mon, t.tm_mday, 8, 0, 0, 0, 0, -1)))


def ntfy(title, body, priority="default", at=None):
    """at: unix time - ntfy.sh holds the message and delivers it then (its "At" header)."""
    server = os.environ.get("NTFY_SERVER", "")
    tf = os.environ.get("NTFY_TOPIC_FILE") or os.path.join(os.environ.get("CREDENTIALS_DIRECTORY", "/nonexistent"), "ntfy-topic")
    if not server or not os.path.exists(tf):
        print("ntfy (not configured):", title, "|", body.replace("\n", " | "))
        return
    topic = Path(tf).read_text().strip()
    r = urllib.request.Request(f"{server}/{topic}", data=body.encode(),
                               headers={"Title": title, "Tags": "calendar", "Priority": priority, "User-Agent": UA,
                                        **({"At": str(at)} if at else {})})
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


# roster notifications and emails are in Portuguese (user 2026-12-24) - system/failure messages stay
# English; names spelled out here, no locale in the service
PT_WDAY = ["Seg", "Ter", "Qua", "Qui", "Sex", "Sáb", "Dom"]
PT_MON = ["jan", "fev", "mar", "abr", "mai", "jun", "jul", "ago", "set", "out", "nov", "dez"]
PT_MONTH = ["janeiro", "fevereiro", "março", "abril", "maio", "junho", "julho", "agosto", "setembro",
            "outubro", "novembro", "dezembro"]


def pt_day(d8):
    """'20261224' -> 'Qui 24 dez'"""
    t = time.strptime(d8, "%Y%m%d")
    return f"{PT_WDAY[t.tm_wday]} {t.tm_mday:02d} {PT_MON[t.tm_mon - 1]}"


def day_of(e):
    return pt_day(e["start"][:8])


def published_summary(fresh, proj, announced=()):
    """A month SkyRoster has just published, against the grey projection (user 2026-12-24: one
    line per month, then only the days that differ - not every day as "added").
    fresh = {YYYYMMDD: summary} of the newly published days, proj = {YYYYMMDD: projected code}.
    The projection only knows the rotation (M/T/N), so M06 on a projected M day is as projected.
    -> (["fevereiro 2027", ...], lines)"""
    names, lines = [], []
    for m, days, diff in published_diff(fresh, proj):
        name = f"{PT_MONTH[int(m[4:]) - 1]} {m[:4]}"
        names.append(name)
        head = name.capitalize() + (f" (mais {len(days)} dia{'s' if len(days) != 1 else ''})" if m in announced else "")
        lines.append(f"{head}: igual ao previsto" if not diff else
                     f"{head}: {len(diff)} de {len(days)} dias diferentes do previsto")
        lines += [f"{pt_day(d)}: {'previsto ' + want if want else 'sem previsão'} → {got}" for d, want, got in diff]
    return names, lines


def published_diff(fresh, proj):
    """[(YYYYMM, days, [(YYYYMMDD, projected or None, published summary)])] - per newly published
    month, the days that differ from the projection (M06 on a projected M day is as projected)."""
    family = lambda c: c[0] if re.fullmatch(r"[MTN]\d\d", c) else c
    out = []
    for m in sorted({d[:6] for d in fresh}):
        days = sorted(d for d in fresh if d[:6] == m)
        diff = []
        for d in days:
            got, code = fresh[d].split(" ")[0], proj.get(d)
            want = PROJ_SHIFTS[code][0] if code in PROJ_SHIFTS else code
            if not want or (code in PROJ_SHIFTS and family(got) != code) or (code not in PROJ_SHIFTS and want != got):
                diff.append((d, want, fresh[d]))
        out.append((m, days, diff))
    return out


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


def cmd_types(frm, to=None):
    """List shift types and leave/duty types seen in frm..to, with counts (to fill the config's codes)."""
    global X
    X = Extras()
    to = to or time.strftime("%Y-%m-%d", time.localtime(time.time() + FULL_FUTURE * 86400))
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
        code = SHIFT_CODES.get(k) or X.codes.get(k) or "(no code: shown as " + shift_code({"shiftTypeId": k, "shiftOff": t["off"], "startTime": "0000-00-00T" + sorted(t["times"])[0][:5]}) + ")"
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


# ---------------------------------------------------------------- projection
# The roster system only publishes ~60 days ahead. A yearly projection (CFG "projection":
# {"days": {"YYYYMMDD": "T|M|N|DC|DS|<other>"}}) fills the days after the last real roster
# day with TENTATIVE events, all grey (that is what marks them as projected); each one is
# deleted once the real roster reaches it.

PROJ_SHIFTS = {"T": ("T14", "140000", "220000"), "M": ("M08", "080000", "140000"), "N": ("N22", "220000", "080000")}
PROJ_OFF = {"DC": "Descanso Complementar", "DS": "Descanso Semanal"}
PROJ_COLOR = COLORS["projection"]


def prev_day(d8):
    return time.strftime("%Y%m%d", time.localtime(time.mktime(time.strptime(d8 + " 12", "%Y%m%d %H")) - 86400))


def projection_events(last_real, proj=None):
    """proj = a person's projection ({"days": {...}}); default: mine (CFG "projection")."""
    p = (CFG.get("projection") if proj is None else proj) or {}
    ev = {}
    for d, code in sorted((p.get("days") or {}).items()):
        if d <= last_real:
            continue
        uid = f"skyroster-proj-{d}"
        if code in PROJ_SHIFTS:
            name, a, b = PROJ_SHIFTS[code]
            # a night shift belongs to the day it ends: N on day D = D-1 22:00 -> D 08:00 (as in the real roster)
            ev[uid] = dict(summary=name, start=f"{d if b > a else prev_day(d)}T{a}", end=f"{d}T{b}", allday=False,
                           transp="OPAQUE", loc=CFG.get("location"), geo=CFG.get("geo"),
                           color=PROJ_COLOR, cls="proj", status="TENTATIVE")
        elif code not in PROJ_OFF or OFF_DAYS:
            ev[uid] = dict(summary=code, start=d, end=None, allday=True, desc="",
                           transp="TRANSPARENT", color=PROJ_COLOR, cls="proj", status="TENTATIVE")
    return ev


def sync_projection(dav, present, events, state=STATE_DIR, proj=None, fmt=None):
    days = [day_uid_date(u) for u in events if u.startswith("skyroster-day-")]     # the roster day, not the start
    last_real = max(days) if days else "00000000"
    want = projection_events(last_real, proj)
    # the projection steps aside where there is an all-day leave/duty event (LF, DA, training...):
    # the request is real, the projected shift that day is not
    off = set()
    for u, e in events.items():
        if u.startswith("skyroster-req-") and e.get("allday"):
            d, last = e["start"][:8], (e.get("end") or "")[:8]
            while True:
                off.add(d)
                d = time.strftime("%Y%m%d", time.localtime(time.mktime(time.strptime(d + " 12", "%Y%m%d %H")) + 86400))
                if not last or d >= last:       # all-day DTEND is exclusive
                    break
    want = {u: e for u, e in want.items() if u[len("skyroster-proj-"):] not in off}
    pf = state / "projection.json"
    old = json.loads(pf.read_text()) if pf.exists() else {}
    stale = old.pop("_fmt", None) != fmt              # writer format changed: rewrite all once
    wrote = [u for u, e in want.items() if stale or old.get(u) != e or u not in present or not dav.complete(u, e)]
    for u in wrote:
        dav.put_event(u, want[u])
    dropped = [u for u in present if u.startswith("skyroster-proj-") and u not in want]
    for u in dropped:
        dav.delete(u)
    tmp = pf.with_suffix(".tmp")
    tmp.write_text(json.dumps({**want, **({"_fmt": fmt} if fmt else {})}))
    os.replace(tmp, pf)
    if wrote or dropped:
        print(f"projection: {len(want)} tentative days after {last_real} ({len(wrote)} written, {len(dropped)} removed - now real or not shown)")


def day_uid_date(uid):
    """YYYYMMDD of a skyroster-day-<epochDay> uid, else None."""
    if uid.startswith("skyroster-day-"):
        return time.strftime("%Y%m%d", time.gmtime(int(uid.rsplit("-", 1)[1]) * 86400))
    return None



def my_id():
    """My employee id: asked once, then kept in the state dir (it never changes)."""
    f = STATE_DIR / "me.json"
    try:
        return json.loads(f.read_text())["id"]
    except Exception:
        emp = api("GET", PATHS["me"])["result"]["userId"]
        STATE_DIR.mkdir(parents=True, exist_ok=True)
        f.write_text(json.dumps({"id": emp}))
        return emp

# ---------------------------------------------------------------- people
# Me (Nextcloud, alerts, my leave/duty lists, my projection) plus the colleagues in the private
# config, each to their own calendar with the SAME rules (everything above):
#   "me": {"employee": "<my employee id>"} (else asked once and kept in the state dir),
#   "people": {"<key>": {"name": "...", "employee": "<employee id>", "sink": "google", "enabled": true,
#                        "calendar": "<calendar name>"}}
# Names and ids live only in the private config; the repo just sees the loop. Colleagues get no
# alerts, and their state in <state>/people/<key>/. Projection: each person's own (team) rotation
# from the yearly draft, under "projection" in their entry (mine: CFG "projection").

def contact_fields(c):
    """from the settings' e-mails/mobiles and their switches: share_emails = the calendar is
    meant to be shared with these; whatsapp = [numbers] that get the roster messages"""
    em, ph = SETTINGS.contacts(c or {})
    return {"share_emails": [x["address"] for x in em if x.get("share")],
            "whatsapp": [x["number"] for x in ph if x.get("whatsapp")]}


def all_people(include_disabled=False):
    out = [dict(key="me", name="me", emp=(CFG.get("me") or {}).get("employee"), own=True, notify=True, sink="nextcloud", state=STATE_DIR,
                projection=CFG.get("projection"), night_view=night_view(CFG.get("me")),
                **contact_fields(CFG.get("me")))]
    # my roster in a Google calendar too (user 2026-12-31), besides Nextcloud: the same data as
    # "me" (history, projection), its own state; no WhatsApp/sharing from this copy
    me_google = os.environ.get("SKYROSTARR_ME_GOOGLE") or (CFG.get("me") or {}).get("google_calendar")
    if me_google:
        out.append(dict(out[0], key="me-google", name="me (Google)", notify=False, sink="google", calendar=me_google,
                        state=STATE_DIR / "people" / "me-google", share_emails=[], whatsapp=[]))
    for k, c in (CFG.get("people") or {}).items():
        if include_disabled or c.get("enabled", True):
            out.append(dict(key=k, name=c.get("name", k), emp=c["employee"], own=False, notify=False,
                            sink=c.get("sink", "google"), calendar=c.get("calendar"), **contact_fields(c),
                            onboard_priority=c.get("onboard_priority", 100), state=STATE_DIR / "people" / k,
                            projection=c.get("projection"),    # their own team's rotation, if given
                            projection_off_only=c.get("projection_off_only", False),
                            night_view=night_view(c)))     # how night shifts are drawn (split_parts)
    return out


def cmd_sync(full=False, dry=False, person=None, history=False):
    """hourly: today-HOURLY_PAST .. today+HOURLY_FUTURE, alerts for changes from today on.
    full (nightly): full_from() .. today+FULL_FUTURE, future changes as a silent alert,
    past changes as a quiet one-line summary. history (fortnightly): HISTORY_FROM up to the
    day before full_from(), changes as that summary, no shifts there = nothing to do (not an
    error). Each run only touches its own window.
    The caller holds the run lock (one run at a time, people one after the other)."""
    p = person or all_people()[0]
    state = p["state"]
    state.mkdir(parents=True, exist_ok=True)

    emp = p["emp"] or my_id()
    now = time.time()
    day = lambda off: time.strftime("%Y-%m-%d", time.localtime(now + off * 86400))
    if history:
        start = HISTORY_FROM
        y, m, _ = map(int, full_from(now).split("-"))
        end = time.strftime("%Y-%m-%d", time.localtime(time.mktime((y, m, 1, 12, 0, 0, 0, 0, -1)) - 86400))
        if start > end:
            print(f"history {p['name']}: nothing before {full_from(now)} from {start}")
            return
    else:
        start, end = (full_from(now), day(FULL_FUTURE)) if full else (day(-HOURLY_PAST), day(HOURLY_FUTURE))
    new, covered, cancelled, req_from = collect(emp, start, end, own=p["own"])
    if not covered and history:
        print(f"history {p['name']} {start}..{end}: no shifts in SkyRoster yet")
        return
    if not covered:
        # No shifts at all. Me: something's wrong (an empty answer must never empty my calendar).
        # A colleague with leave/duty but no shifts (a long absence - leave days have no shift,
        # 2026-12-27: one colleague's onboarding failed every run on this) is synced: with no
        # covered month no shift day is ever deleted, so it can't wipe anything. A colleague with
        # nothing at all still fails. A dry run lists what it found either way.
        msg = f"roster API returned no shifts for {start}..{end}"
        if dry:
            print(f"note: {msg} ({len(new)} leave/duty events)")
        elif p["own"] or not new:
            raise RuntimeError(f"{msg} - nothing changed")
        else:
            print(f"{p['name']}: no shifts {start}..{end}, only {len(new)} leave/duty events - synced those")
    s8, e8 = start.replace("-", ""), end.replace("-", "")

    state_file = state / "events.json"
    old = json.loads(state_file.read_text()) if state_file.exists() else None
    allold = (old or {}).get("events", {})
    oldev = {u: e for u, e in allold.items() if s8 <= e["start"][:8] <= e8}     # this run's window only

    def may_delete(u, e):
        if u.startswith("skyroster-req-"):
            return any(u == c or u.startswith(c + "-") for c in cancelled) or e["start"][:8] >= req_from
        return e["start"][:6] in covered

    for e in new.values():
        e["fmt"] = 2 if p["sink"] == "nextcloud" else GFMT   # format version: bumping it rewrites every event once
    changed = [u for u in new if oldev.get(u) != new[u]]
    gone = [u for u, e in oldev.items() if u not in new and may_delete(u, e)]

    if dry:
        print(f"== {p['name']} (night_view: {p['night_view']})")
        for u in sorted(new, key=lambda u: new[u]["start"]):
            e = new[u]
            print(f"{day_of(e)}  {label(e, True):<18} {e.get('color') or '':<7} {e.get('desc') or ''}")
        print(f"{len(new)} events {start}..{end}; would write {len(changed)}, delete {len(gone)}")
        return

    dav = CalDAV(p["night_view"]) if p["sink"] == "nextcloud" else GoogleCal(p) if p["sink"] == "google" else None
    if dav is None:
        raise RuntimeError(f"unknown calendar type {p['sink']!r} for {p['key']}")
    p["synced_at"] = now                 # SkyRoster has just been read: the time the calendar description shows
    dav.ensure_calendar()
    present = dav.our_hrefs()
    wrote = [u for u in new if u in changed or u not in present or not dav.complete(u, new[u])]
    for u in wrote:                      # changed, or missing on the calendar (or half of it on Google)
        dav.put_event(u, new[u])
    for u in gone:
        dav.delete(u)
    # strays on the server we have no record of (e.g. state lost): day events in a covered month of the window
    for u in present - set(new) - set(allold):
        d = day_uid_date(u)
        if d and s8 <= d <= e8 and d[:6] in covered:
            dav.delete(u)

    # the calendar's description: when SkyRoster was last read + whom it's for (never fails the run)
    try:
        dav.set_description(calendar_description(p, now))
    except (Exception, SystemExit) as err:
        print(f"note: {p['name']}: calendar description not updated ({err})")
    if isinstance(dav, GoogleCal):         # sharing as the settings' switches say (never fails the run)
        try:
            dav.sync_sharing(force=full)
        except (Exception, SystemExit) as err:
            print(f"note: {p['name']}: sharing not updated ({err})")

    # a month SkyRoster has just published: its days arrive as new events after the last day we had.
    # With a projection to compare against, they become one summary instead of a line per day.
    proj_days = (p.get("projection") or {}).get("days") or {}
    old_last = max((day_uid_date(u) for u in allold if u.startswith("skyroster-day-")), default=None)
    today8 = time.strftime("%Y%m%d", time.localtime(now))
    fresh = {} if not (old and old_last and proj_days) else {
        day_uid_date(u): u for u in changed
        if u.startswith("skyroster-day-") and u not in allold and day_uid_date(u) > max(old_last, today8)}
    announced = set((old or {}).get("announced", []))

    keep = {u: e for u, e in allold.items() if u not in gone}
    keep.update(new)
    tmp = state_file.with_suffix(".tmp")
    tmp.write_text(json.dumps({"events": keep, "updated": int(now),
                               "announced": sorted(m for m in announced | {d[:6] for d in fresh} if m >= s8[:6])}))
    os.replace(tmp, state_file)

    # alerts - never on the very first run, never for description/location-only changes
    fresh_uids = set(fresh.values())
    when = lambda e: e and (norm_title(e["summary"]), e["start"], e["end"], e["allday"])
    future, past = [], {"added": 0, "changed": 0, "removed": 0, "months": set()}
    for u in sorted(set(changed) | set(gone), key=lambda u: (new.get(u) or oldev.get(u))["start"]):
        e_new, e_old = new.get(u), oldev.get(u)
        if when(e_new) == when(e_old) or u in fresh_uids:     # published days: in the month summary
            continue
        d = (e_new or e_old)["start"][:8]
        if d >= today8:
            same = bool(e_old and e_new and e_old["summary"] == e_new["summary"])
            future.append(f"{day_of(e_new or e_old)}: {label(e_old, same)} → {label(e_new, same)}")
        else:
            past["added" if not e_old else "removed" if not e_new else "changed"] += 1
            past["months"].add(d[:6])
    print(f"synced {p['name']} {start}..{end}: {len(new)} events ({len(wrote)} written, {len(gone)} deleted)")
    if p.get("projection") and not history:   # each person's own rotation (their team), same rules: grey, tentative
        shown = p["projection"]
        if p.get("projection_off_only"):   # only the projected days off on the calendar (asked for by the person,
            # 2026-12-24); the full projection still feeds the published-month summary
            shown = {**shown, "days": {d: c for d, c in (shown.get("days") or {}).items() if c not in PROJ_SHIFTS}}
        sync_projection(dav, present, keep, state, shown, None if p["sink"] == "nextcloud" else GFMT)
    if getattr(dav, "recoloured", None):
        print(f"{len(dav.recoloured)} Google events had another colour - put back")
    # my roster's changes: to the journal only - they reach me by WhatsApp after the sync (user
    # 2026-12-29: ntfy is for kraken's system warnings; this used to send "Escala alterada",
    # "Escala publicada" and "Escala passada atualizada" there)
    if old is None or not p["notify"]:
        return
    if fresh:
        names, lines = published_summary({d: new[u]["summary"] for d, u in fresh.items()}, proj_days, announced)
        print(f"published ({', '.join(names)}):", *lines, sep="\n")
    if future:
        print(f"changed ({len(future)}):", *future, sep="\n")
    if (full or history) and (past["added"] or past["changed"] or past["removed"]):
        pt = {"added": "adicionados", "changed": "alterados", "removed": "removidos"}
        parts = [f"{pt[k]}: {past[k]}" for k in ("added", "changed", "removed") if past[k]]
        ms = [PT_MON[int(m[4:]) - 1] + (f" {m[:4]}" if m[:4] != today8[:4] else "") for m in sorted(past["months"])]
        print("past:", f"{', '.join(parts)} ({', '.join(ms)})")


# ---------------------------------------------------------------- WhatsApp: what changed

# To whoever has "whatsapp": "<number>" in the private config (me included): what changed in
# their roster since the previous message - net: a shift changed and changed back in between is
# not there (user 2026-12-24). Read from the state the syncs keep (no SkyRoster or calendar
# calls), against a snapshot taken at the previous message. Since 2026-12-29 (user) right after
# every hourly/nightly sync, only when something changed (people/KEY/whatsapp.json); the daily
# 20:10 summary (digest.json) stays as code with its timer off. Sent through GOWA (gowa.nix). In
# Portuguese, like the roster notifications. The email version went 2026-12-29 (user: WhatsApp
# works better).

DIGEST_STALE_H = 6                 # a sync that has not run for this long: no daily summary (it alerts itself)


def _reaches(e, today8):
    """the event covers today or a later day (a leave that started yesterday still counts)"""
    return max(e["start"][:8], (e.get("end") or "")[:8]) >= today8


# WhatsApp: through kraken's GOWA (hosts/kraken/gowa.nix) on loopback - its linked device
# "skyroster", basic auth from gowa-env.age (APP_BASIC_AUTH=user:pass). A person gets the daily
# summary by WhatsApp when their config entry has "whatsapp": "<number, country code first,
# digits only>" (user 2026-12-29: me first).
GOWA_URL = os.environ.get("GOWA_URL", "http://127.0.0.1:3020")


def send_whatsapp(number, text):
    f = os.environ.get("GOWA_ENV_FILE") or os.path.join(os.environ.get("CREDENTIALS_DIRECTORY", "/nonexistent"), "gowa")
    auth = next(l.split("=", 1)[1].strip() for l in Path(f).read_text().splitlines() if l.startswith("APP_BASIC_AUTH="))
    r = urllib.request.Request(f"{GOWA_URL}/send/message", method="POST",
                               data=json.dumps({"phone": re.sub(r"\D", "", str(number)), "message": text}).encode(),
                               headers={"Authorization": "Basic " + base64.b64encode(auth.encode()).decode(),
                                        "Content-Type": "application/json", "X-Device-Id": "skyroster", "User-Agent": UA})
    try:
        with urllib.request.urlopen(r, timeout=60) as resp:
            body = json.loads(resp.read() or b"{}")
    except urllib.error.HTTPError as e:
        raise RuntimeError(f"WhatsApp send: HTTP {e.code} {e.read()[:200]!r}")
    if body.get("code") != "SUCCESS":
        raise RuntimeError(f"WhatsApp send: {str(body)[:200]}")


def pay_tag(desc):
    """The pay kind from a description's "BHT 8h" / "TS 2h" / "BHT 4h + TS 4h" line: "BHT", "TS",
    "BHT+TS" (user 2026-12-29), "" for none."""
    got = set(re.findall(r"\b(BHT|TS) \d+(?:[.,]\d+)?h\b", above_history(desc)))   # never the history below
    return "+".join(k for k in ("BHT", "TS") if k in got)


def with_tag(summary, tag):
    """ "M08" + TS -> "M08 TS"; a trade's mark stays last: "M08 ⇄" + TS -> "M08 TS ⇄"."""
    if not tag:
        return summary
    m = f" {TRADE_MARK}" if TRADE_MARK else None
    if m and summary.endswith(m):
        return f"{summary[:-len(m)]} {tag}{m}"
    return f"{summary} {tag}"


def digest_snapshot(events, today8):
    return {"events": {u: {**{k: e.get(k) for k in ("summary", "start", "end", "allday")}, "tag": pay_tag(e.get("desc"))}
                       for u, e in events.items() if _reaches(e, today8)},
            "last_real": max((day_uid_date(u) for u in events if u.startswith("skyroster-day-")), default=None)}


# The summaries compare DAY by DAY, not event by event (user 2026-12-28): a 3-day DA leave is one
# calendar event and the shifts it replaces are gone - per event that read "— → DA" once and
# "T14 → —" per day; per day it is "T14 → DA" on each day. A day's code: its all-day leave/duty
# events if any (a multi-day one on every day it covers), else its roster day (shift or day off -
# a night on the roster day it belongs to, as SkyRoster files it); timed requests are added
# ("M08 + X"). No code at all: "?" (never seen - a day always has one).
# Pending requests ("RQ Mo"; was "Mo (pendente)") replace nothing - the shift stays until SkyRoster
# approves them, and then the shift goes (user 2026-12-28). So they are kept apart:
#   new pending request          "Dom 17: [+] RQ Mo"
#   gone (refused, cancelled,    "Dom 17: [-] RQ Mo"              (user 2026-12-28: [+]/[-], no guessing
#   withdrawn)                                                      what a refusal looks like)
#   approved (the shift goes)    "Dom 17: RQ Mo → Mo"             - the shift's removal not mentioned

def day_codes(events, today8):
    """{YYYYMMDD: {"req": [...], "shift": [...], "timed": [...], "pend": [...]}} for today on."""
    out = {}
    for u, e in events.items():
        if u.startswith("skyroster-proj-"):
            continue
        if u.startswith("skyroster-day-"):
            kind, days = "shift", [day_uid_date(u)]
        elif e["allday"]:
            kind, days, d = "req", [], e["start"][:8]
            last = (e.get("end") or "")[:8]
            while True:
                days.append(d)
                d = time.strftime("%Y%m%d", time.localtime(time.mktime(time.strptime(d + " 12", "%Y%m%d %H")) + 86400))
                if not last or d >= last:          # all-day DTEND is exclusive
                    break
        else:
            kind, days = "timed", [e["start"][:8]]
        if is_pending(e["summary"]):
            kind = "pend"
        for d in days:
            if d >= today8:
                out.setdefault(d, {}).setdefault(kind, []).append(e)
    return out


def day_view(entry, with_times):
    """(the day's code, (its pending requests, ...))"""
    parts = sorted(entry.get("req") or entry.get("shift") or [], key=lambda e: e["start"])
    parts += sorted(entry.get("timed", []), key=lambda e: e["start"])
    pend = sorted(entry.get("pend", []), key=lambda e: e["start"])
    return " + ".join(label(e, with_times) for e in parts) or "?", tuple(label(e, with_times) for e in pend)


def day_change(a, b):
    """One day's change, a/b = day_view before/after -> (kind, before, after); None = no change.
    kind "+"/"-": a pending request appeared/went (before None); " ": before -> after."""
    (ba, pa), (bb, pb) = a, b
    if a == b:
        return None
    added, gone = [x for x in pb if x not in pa], [x for x in pa if x not in pb]
    if ba == bb:                                   # only the pending requests changed
        if added and gone:
            return (" ", " + ".join(gone), " + ".join(added))
        return ("+", None, " + ".join(added)) if added else ("-", None, " + ".join(gone))
    if gone and bb == " + ".join(x.removeprefix(PENDING) for x in gone):
        return (" ", " + ".join(gone), bb)          # approved: the shift it replaces goes unmentioned
    extra = "".join([f"; [-] {x}" for x in gone] + [f"; [+] {x}" for x in added])   # rare: both at once
    return (" ", ba, bb + extra)


def change_text(c):
    """A change as text: "[+] RQ Mo", "DC → T14 ⇄"."""
    kind, x, y = c
    return f"[{kind}] {y}" if kind in "+-" else f"{x} > {y}"


def digest_changes(base, events, today8, proj_days):
    """Net differences between the snapshot and now, from today on ->
    dict(days=[(YYYYMMDD, day_change)], published=published_diff(...), names, proj=bool)."""
    now = {u: e for u, e in events.items() if _reaches(e, today8)}
    # TS/BHT after the code (user 2026-12-29) - for these messages only, alerts keep plain codes. A
    # snapshot from before the tags has no "tag": then now's tag for the same event, but only if
    # its code is the same - a DS that became "M08 BHT" was never BHT itself (user 2026-12-29:
    # a rest day can't be BHT, only the work day replacing it)
    ntag = {u: pay_tag(e.get("desc")) for u, e in now.items()}
    def old_tag(u, e):
        if "tag" in e:
            return e["tag"]
        return ntag.get(u, "") if u in now and norm_title(now[u]["summary"]) == norm_title(e["summary"]) else ""
    before = {u: {**e, "summary": with_tag(norm_title(e["summary"]), old_tag(u, e))}
              for u, e in base["events"].items() if _reaches(e, today8)}
    now = {u: {**e, "summary": with_tag(norm_title(e["summary"]), ntag[u])} for u, e in now.items()}
    last = base.get("last_real")
    # a newly published month: its days are new roster days after the last one we had
    fresh = {} if not last else {
        day_uid_date(u): now[u]["summary"] for u in now
        if u.startswith("skyroster-day-") and u not in before and day_uid_date(u) > max(last, today8)}
    a, b = day_codes(before, today8), day_codes(now, today8)
    days = []
    for d in sorted(set(a) | set(b)):
        if d in fresh:
            continue
        ta, tb = day_view(a.get(d, {}), True), day_view(b.get(d, {}), True)
        if ta == tb:
            continue
        ca, cb = day_view(a.get(d, {}), False), day_view(b.get(d, {}), False)
        days.append((d, day_change(ta, tb) if ca == cb else day_change(ca, cb)))   # times only when the codes match
    published = published_diff(fresh, proj_days) if fresh else []
    return dict(days=days, published=published, proj=bool(proj_days),
                names=[f"{PT_MONTH[int(m[4:]) - 1]} {m[:4]}" for m, _, _ in published])


def digest_lines(base, events, today8, proj_days):
    """(published month names, change lines, published lines, the changes for whatsapp_text)."""
    ch = digest_changes(base, events, today8, proj_days)
    lines = [f"{pt_day(d)}: {change_text(c)}" for d, c in ch["days"]]
    pub = []
    for (m, days, diff), name in zip(ch["published"], ch["names"]):
        n = len(days)
        if not ch["proj"]:
            pub.append(f"{name.capitalize()}: escala publicada ({n} dia{'s' if n != 1 else ''})")
            continue
        pub.append(f"{name.capitalize()}: igual ao previsto" if not diff else
                   f"{name.capitalize()}: {len(diff)} de {n} dias diferentes do previsto")
        pub += [f"{pt_day(d)}: {'previsto ' + want if want else 'sem previsão'} → {got}" for d, want, got in diff]
    return ch["names"], lines, pub, ch


def whatsapp_text(ch, today8):
    """The WhatsApp version (user 2026-12-28/29): minimal, like the event descriptions - no
    greeting, no footer, no "since"; the whole message in monospace (``` ... ```) so it lines up.
    One block per month, a blank line between blocks, its lines indented two spaces; after the
    day a marker column - "+"/"-" a pending request appeared/went, else blank - then the change,
    the "before" codes padded so the ">" line up. After each code its pay kind (TS, BHT, BHT+TS)
    and a trade's ⇄, in that order (user 2026-12-29):
        Δ Jan                          (changed days of a month already published)
          Sáb 02:   T14    > M08 BHT
          Dom 03:   DC ⇄   > T14
          Ter 05:   Fo     > M08 TS
          Dom 10: + RQ Mo

        + Fev                          (a newly published month: only the days that differ
          Ter 02:   M08    > T14        from the projected rotation, projected -> published)
    Months in order, a month's Δ block before its + block."""
    mon = lambda m: PT_MON[int(m[4:]) - 1].capitalize()
    day = lambda d: pt_day(d).rsplit(" ", 1)[0]                     # "Sex 08 jan" -> "Sex 08"
    def rows(items):                       # items: (YYYYMMDD, kind, before, after)
        out = [(d, kind if kind in "+-" else " ", x, y) for d, kind, x, y in items]
        w = max((len(x) for _, _, x, _ in out if x is not None), default=0)
        return [f"  {day(d)}: {mark} " + (y if x is None else f"{x.ljust(w)} > {y}") for d, mark, x, y in out]

    blocks = []
    for m in sorted({d[:6] for d, _ in ch["days"]}):
        blocks.append((m, 0, [f"Δ {mon(m)}", *rows([(d, *c) for d, c in ch["days"] if d[:6] == m])]))
    for m, days, diff in ch["published"]:
        blocks.append((m, 1, [f"+ {mon(m)}", *(rows([(d, " ", want or "?", got) for d, want, got in diff]) if ch["proj"] else [])]))
    if not blocks:
        return ""
    return "```\n" + "\n\n".join("\n".join(b) for _, _, b in sorted(blocks, key=lambda x: x[:2])) + "\n```"


def cmd_digest(dry=False, only=None, after_sync=False):
    """WhatsApp to everyone with a number: what changed since their last message. after_sync
    (user 2026-12-29): right after each hourly/nightly sync, its own snapshot (whatsapp.json);
    a send that fails never fails the sync - the snapshot stays, the next run sends it all. The
    caller (the sync) holds the lock then: taking it again here would wait on ourselves.
    Otherwise the daily summary (digest.json; its 20:10 timer is off - kept for later)."""
    import fcntl
    now = time.time()
    today8 = time.strftime("%Y%m%d", time.localtime(now))
    people = [p for p in all_people() if p.get("whatsapp") and only in (None, p["key"])]
    if not after_sync:
        lock = open(STATE_DIR / "lock", "w")
        fcntl.flock(lock, fcntl.LOCK_EX)         # never read halfway through a sync
    failures = []
    for p in people:
        sf, bf = p["state"] / "events.json", p["state"] / ("whatsapp.json" if after_sync else "digest.json")
        if not sf.exists():
            continue
        st = json.loads(sf.read_text())
        if not after_sync and now - st.get("updated", 0) > DIGEST_STALE_H * 3600:
            print(f"{p['key']}: roster state is {(now - st.get('updated', 0)) / 3600:.0f} h old - no summary today")
            continue
        snap = {**digest_snapshot(st["events"], today8), "taken": int(now)}
        if after_sync and not bf.exists() and (p["state"] / "digest.json").exists():
            bf.write_text((p["state"] / "digest.json").read_text())   # from the last daily summary on: nothing lost
        if not bf.exists():
            if not dry:
                bf.write_text(json.dumps(snap))
            print(f"{p['key']}: first snapshot - messages from the next change on")
            continue
        base = json.loads(bf.read_text())
        _, lines, pub, ch = digest_lines(base, st["events"], today8, (p.get("projection") or {}).get("days") or {})
        if lines or pub:
            wa = whatsapp_text(ch, today8)
            if dry:
                print(f"--- {p['key']}: would send:\n{wa}\n")
            else:
                try:
                    # each number switched on; one failing keeps the snapshot, so the next run sends
                    # again - to all of them (rare: a repeat beats a lost message)
                    for number in p["whatsapp"]:
                        send_whatsapp(number, wa)
                    print(f"{p['key']}: whatsapp sent to {len(p['whatsapp'])} ({len(wa.splitlines())} lines)")
                except Exception as e:
                    if after_sync:
                        print(f"{p['key']}: whatsapp not sent ({e!r}) - next run tries again")
                    else:
                        failures.append(f"{p['key']}: whatsapp {e!r}")
                    continue                     # snapshot kept: the next message still has it all
        elif not after_sync:
            print(f"{p['key']}: no changes")
        if not dry:
            tmp = bf.with_suffix(".tmp")
            tmp.write_text(json.dumps(snap))
            os.replace(tmp, bf)
    if failures:
        raise SystemExit("digest failing - " + "; ".join(failures))


# ---------------------------------------------------------------- repair: hand edits on the colleagues' Google calendars
# Every 15 min (user 2026-12-29): our events on the colleagues' Google calendars are put back as
# the state says they should be - edited by hand (title, times, description, colour...) or
# deleted (back under a new iCalUID, see GoogleCal._put). From the state alone: no SkyRoster
# requests; the hourly sync stays the only one that reads the roster. Google's sync token means
# each round only fetches what changed since the last one (nothing, most of the time). Events
# the colleagues created themselves are left alone (user 2026-12-29). Not for my own calendar
# (Nextcloud).

def _g_when(w):
    """A Google start/end, comparable: ("date", "YYYY-MM-DD") or ("t", epoch seconds)."""
    if not w:
        return None
    if w.get("date"):
        return ("date", w["date"])
    s = w.get("dateTime") or ""
    if not s:
        return None
    if s.endswith("Z") or re.search(r"[+-]\d\d:\d\d$", s):
        from datetime import datetime
        return ("t", int(datetime.fromisoformat(s.replace("Z", "+00:00")).timestamp()))
    # no offset: wall time in the event's zone - ours are Lisbon, this host's zone (as everywhere here)
    return ("t", int(time.mktime(time.strptime(s[:19], "%Y-%m-%dT%H:%M:%S"))))


def g_norm(ev):
    """The fields a hand edit can change, as Google returns them (defaults filled in)."""
    return {"summary": ev.get("summary") or "", "description": ev.get("description") or "",
            "location": ev.get("location") or "", "colorId": ev.get("colorId") or None,
            "transparency": ev.get("transparency") or "opaque", "status": ev.get("status") or "confirmed",
            "start": _g_when(ev.get("start")), "end": _g_when(ev.get("end"))}


def repair_person(p, dry=False):
    dav = GoogleCal(p)
    if not dav.cal:
        return
    events = json.loads((p["state"] / "events.json").read_text()).get("events", {})
    pf = p["state"] / "projection.json"
    proj = {u: e for u, e in (json.loads(pf.read_text()) if pf.exists() else {}).items() if not u.startswith("_")}
    want = {pu: pe for uid, e in {**events, **proj}.items() if e for pu, pe in dav.parts(uid, e)}

    sf = p["state"] / "google-sync.json"
    st = json.loads(sf.read_text()) if sf.exists() else {}
    if st.get("cal") != dav.cal:                     # first round, or the calendar was made again
        st = {}
    fields = ("items(id,iCalUID,status,summary,description,location,colorId,transparency,start,end,"
              "extendedProperties),nextPageToken,nextSyncToken")
    while True:
        full = not st.get("token")
        q = {"maxResults": "2500", "fields": fields, **({"showDeleted": "false"} if full else {"syncToken": st["token"]})}
        items, token, expired = [], None, False
        while True:
            code, page = dav.req("GET", dav.ev_path() + "?" + urllib.parse.urlencode(q), ok=(410,))
            if code == 410:                          # the sync token expired: one full listing again
                expired = True
                break
            items += page.get("items", [])
            if page.get("nextPageToken"):
                q["pageToken"] = page["nextPageToken"]
            else:
                token = page.get("nextSyncToken")
                break
        if not expired:
            break
        st = {}

    ids = st.get("ids", {})                          # Google event id -> our (part) uid
    tries = st.get("tries", {})                      # our uid -> rounds in a row it was put back
    back = {g: u for u, g in dav.alias.items()}
    ours = lambda i: ((i.get("extendedProperties") or {}).get("private") or {}).get("source") == "kraken-skyroster"
    edited, deleted, live = [], [], set()
    for i in items:
        if i.get("status") == "cancelled":           # deleted (or moved away): only its id is left
            pu = ids.pop(i["id"], None)
            if pu in want:
                deleted.append(pu)
            continue
        if not ours(i):                              # theirs: left alone
            continue
        pu = back.get(i.get("iCalUID"), i.get("iCalUID"))
        ids[i["id"]] = pu
        live.add(pu)
        if pu not in want:                           # ours but not in the state: the hourly sync's business
            continue
        got, should = g_norm(i), g_norm({**dav.body(pu, want[pu]), "iCalUID": dav.gid(pu)})
        if got != should:
            edited.append((pu, i["id"], [k for k in should if got[k] != should[k]]))
    if full:                                         # a full listing also shows what is missing altogether
        deleted += [pu for pu in want if pu not in live and pu not in deleted]

    done = {}
    for pu, eid, diff in edited:
        if tries.get(pu, 0) >= 3:                    # put back 3 rounds running and still different: our
            print(f"{p['key']}: {pu} still differs in {', '.join(diff)} - not put back again")   # comparison, not a person
            done[pu] = tries[pu]
            continue
        print(f"{p['key']}: {pu} edited by hand ({', '.join(diff)}){' - would put back' if dry else ' - put back'}")
        if not dry:
            dav.ids[pu] = eid
            dav._put(pu, want[pu])
        done[pu] = tries.get(pu, 0) + 1
    for pu in deleted:
        print(f"{p['key']}: {pu} deleted by hand{' - would recreate' if dry else ' - recreated'}")
        if not dry:
            dav.ids.pop(pu, None)
            dav._put(pu, want[pu])
            ids[dav.ids[pu]] = pu
    if dry:
        print(f"{p['key']}: {len(items)} {'events' if full else 'changes'} looked at, "
              f"{len(edited)} edited, {len(deleted)} deleted (dry run, nothing written)")
        return
    tmp = sf.with_suffix(".tmp")
    tmp.write_text(json.dumps({"cal": dav.cal, "token": token, "ids": ids, "tries": done}))
    os.replace(tmp, sf)


def cmd_repair(dry=False, only=None):
    import fcntl
    grace = float(os.environ.get("SKYROSTARR_GRACE_HOURS", "3"))
    lock = open(STATE_DIR / "lock", "w")
    try:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)   # a sync is writing: it wins, next round
    except BlockingIOError:
        print("a sync is running - next round")
        return
    failures = []
    for p in all_people(include_disabled=bool(only)):
        if p["sink"] != "google" or only not in (None, p["key"]):
            continue
        if not (p["state"] / "events.json").exists() or not (p["state"] / "google-calendar.json").exists():
            continue                                 # no first fill yet (skyrostarr-onboard)
        # a sync of theirs failing: it may have written Google before failing, the state is saved only at
        # the end - Google can be AHEAD of the state (2026-12-29: two descriptions), and putting back
        # would undo our own newer writes. Wait for their next good sync.
        lagging = sorted(f.name for f in p["state"].glob("failing-since*") if f.name != "failing-since-repair")
        if lagging:
            print(f"{p['key']}: skipped - a sync is failing ({', '.join(lagging)}), the state may be behind Google")
            continue
        failing = p["state"] / "failing-since-repair"
        try:
            repair_person(p, dry)
            failing.unlink(missing_ok=True)
        except LoginNeeded:
            raise
        except Exception as e:
            if dry:
                failures.append(f"{p['key']}: {e!r}")
                continue
            since = float(failing.read_text()) if failing.exists() else time.time()
            failing.write_text(str(since))
            hours = (time.time() - since) / 3600
            if hours >= grace:
                failures.append(f"{p['key']}: failing for {hours:.1f} h: {e!r}")
            else:
                print(f"{p['key']}: repair failed ({e!r}); retrying next round - alert after {grace:g} h")
    if failures:
        raise SystemExit("repair failing - " + "; ".join(failures))


if __name__ == "__main__":
    cmd = sys.argv[1] if len(sys.argv) > 1 else "status"
    if cmd == "login":
        cmd_login()
    elif cmd == "status":
        print(describe(load()))
    elif cmd == "refresh":
        print(describe(refresh()))
    elif cmd == "sync":
        # Login problems (LoginNeeded) fail the unit at once (-> alert "log in again"). Anything else
        # (roster system/CDN/Nextcloud/DNS hiccups, empty roster) is retried by the next
        # hourly run and only fails the unit once it has lasted GRACE_H hours.
        # Each person has their own grace; one person failing never stops the others.
        import fcntl
        GRACE_H = float(os.environ.get("SKYROSTARR_GRACE_HOURS", "3"))
        full, dry, history = "--full" in sys.argv, "--dry-run" in sys.argv, "--history" in sys.argv
        STATIC_REFRESH = full                    # the nightly run refreshes the daily static lists
        only = sys.argv[sys.argv.index("--person") + 1] if "--person" in sys.argv else None
        people = [p for p in all_people(include_disabled=bool(only)) if only in (None, p["key"])]
        if "--colleagues" in sys.argv:          # the colleagues' own schedule (mine runs more often)
            people = [p for p in people if not p["own"]]
        if not people:
            raise SystemExit(f"no person {only!r} (keys: {', '.join(p['key'] for p in all_people(include_disabled=True))})")
        # A newly enabled colleague's first fill is slow (~500 Google events, ~5 min). The regular runs
        # leave them to `sync --onboard N` (skyrostarr-onboard, hourly): N at a time, the whole window,
        # the lock taken per person so the regular runs only ever wait for one (user 2026-12-24).
        onboard = int(sys.argv[sys.argv.index("--onboard") + 1]) if "--onboard" in sys.argv else 0
        new = lambda p: not p["own"] and not (p["state"] / "events.json").exists()
        if onboard:
            people = sorted((p for p in people if new(p)), key=lambda p: p.get("onboard_priority", 100))[:onboard]
            if not people:
                sys.exit(0)                      # nobody waiting: no requests at all
            full = True
        elif not only:
            waiting = [p["key"] for p in people if new(p)]
            if waiting:
                print(f"{len(waiting)} colleagues waiting for their first fill (skyrostarr-onboard): {', '.join(waiting)}")
            people = [p for p in people if not new(p)]
        for p in people:                         # my employee id too: I am in the team lists like everyone
            if not p["emp"]:
                p["emp"] = my_id()
        TEAM_EMPS[:] = [p["emp"] for p in people]
        STATE_DIR.mkdir(parents=True, exist_ok=True)
        lock = open(STATE_DIR / "lock", "w")
        # onboarding and history fills can be long: lock per person, so the regular runs wait for one at most
        per_person = bool(onboard or history)
        if not per_person:
            fcntl.flock(lock, fcntl.LOCK_EX)     # the nightly and hourly runs never write at the same time
        failures = []
        for p in people:
            failing = p["state"] / ("failing-since-onboard" if onboard else "failing-since-history" if history
                                    else "failing-since-full" if full else "failing-since")
            try:
                if per_person:
                    fcntl.flock(lock, fcntl.LOCK_EX)
                    if onboard:
                        print(f"first fill: {p['name']}")
                try:
                    cmd_sync(full=full and not history, dry=dry, person=p, history=history)
                finally:
                    if per_person:
                        fcntl.flock(lock, fcntl.LOCK_UN)
                failing.unlink(missing_ok=True)
            except LoginNeeded:
                raise
            except SystemExit as e:
                err = e
            except Exception as e:
                err = e
            else:
                err = None
            if err is not None:
                if dry:
                    failures.append(f"{p['key']}: {err!r}")
                    continue
                p["state"].mkdir(parents=True, exist_ok=True)
                since = float(failing.read_text()) if failing.exists() else time.time()
                if not failing.exists():
                    failing.write_text(str(since))
                hours = (time.time() - since) / 3600
                if hours >= GRACE_H:
                    failures.append(f"{p['key']}: failing for {hours:.1f} h: {err!r}")
                else:
                    print(f"{p['key']}: sync failed ({err!r}); retrying next run - failing for {hours:.1f} h, alert after {GRACE_H:g} h")
        if not (onboard or history):           # WhatsApp to whoever's schedule changed (lock still held)
            try:
                cmd_digest(dry=dry, only=only, after_sync=True)
            except LoginNeeded:
                raise
            except Exception as e:
                print(f"note: whatsapp step skipped ({e!r})")
        if full and not (onboard or history or only or dry):   # once a day, after everyone's sync
            for check in (check_new_colleagues, check_returning_colleagues):
                try:
                    check()
                except Exception as e:
                    print(f"note: {check.__name__} skipped ({e!r})")
        if failures:
            raise SystemExit("sync failing - " + "; ".join(failures))
    elif cmd == "google-login":   # once: Google sign-in for the colleagues' calendars
        cmd_google_login()
    elif cmd == "repair":         # every 15 min: hand edits on the colleagues' Google calendars put back
        cmd_repair(dry="--dry-run" in sys.argv, only=sys.argv[sys.argv.index("--person") + 1] if "--person" in sys.argv else None)
    elif cmd == "digest":         # the daily summary (timer off since 2026-12-29); --whatsapp: the after-sync step by hand
        cmd_digest(dry="--dry-run" in sys.argv, only=sys.argv[sys.argv.index("--person") + 1] if "--person" in sys.argv else None,
                   after_sync="--whatsapp" in sys.argv)
    elif cmd == "settings":   # skyrostarr settings [export]: where people come from; export = JSON for agenix
        if sys.argv[2:3] == ["export"]:
            print(json.dumps(SETTINGS.export(STATE_DIR), indent=1, ensure_ascii=False))
        else:
            print(f"people + settings from the {SETTINGS_FROM} ({SETTINGS.db_path(STATE_DIR)}); "
                  f"{len(all_people())} synced, {len(all_people(True))} in total - edit them in the web page")
    elif cmd == "people":     # the team list, to pick colleagues for the config (name, short name, id)
        for e in sorted(api("GET", PATHS["employees"]).get("result", []), key=lambda e: (e.get("personalData") or {}).get("displayName") or ""):
            pd = e.get("personalData") or {}
            print(f"  {nice_name(pd.get('displayName') or ''):<34} {pd.get('abbreviation') or '':<6} {e.get('id')}")
        on = all_people()
        print(f"syncing: {', '.join(f'{p["key"]} = {p["name"]}' for p in on)}; in the config but off: {len(all_people(True)) - len(on)}")
    elif cmd == "types":      # skyrostarr types YYYY-MM-DD [YYYY-MM-DD]
        cmd_types(*sys.argv[2:4])
    elif cmd == "get":   # development: skyrostarr.py get /path ['{"json": "body"}' -> POST; "@me" = my employee id]
        body = None
        if len(sys.argv) > 3:
            raw = sys.argv[3]
            if "@me" in raw:
                raw = raw.replace("@me", api("GET", PATHS["me"])["result"]["userId"])
            body = json.loads(raw)
        print(json.dumps(api("POST" if body is not None else "GET", sys.argv[2], body), indent=1, ensure_ascii=False))
    else:
        raise SystemExit(__doc__)

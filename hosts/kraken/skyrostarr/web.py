#!/usr/bin/env python3
"""SkyRostarr settings page: everyone who is synced, how, and how their last runs went.

  /            the people: on/off, calendar, e-mail, WhatsApp, night view, last sync, problems
  /p/KEY       one person: edit, the next three weeks as their calendar has them, their changes
  /settings    settings for everyone (default night view, trade mark, hidden types, colours)
  /history     every change, with who made it

Reads and writes only the settings database (settings.py); reads the sync's state files for
status and preview (events.json, failing-since*) - never a token, never a SkyRoster request.
Saved changes apply from the next sync run. Listens on 127.0.0.1 only: reached through the
Cloudflare tunnel behind Access (the signed-in address is logged as who changed what).
"""
import html, json, os, sys, time, urllib.parse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import settings as S

STATE = Path(os.environ.get("SKYROSTARR_STATE", "/var/lib/skyrostarr"))
PORT = int(os.environ.get("SKYROSTARR_WEB_PORT", "8099"))
PREVIEW_DAYS = 21
NIGHT_LABEL = {"whole": "whole (22:00-08:00)", "split": "split at midnight", "after-midnight": "only 00:00-08:00"}
DEFAULT_COLORS = {"TS": "yellow", "BHT": "red", "holiday": "sandybrown", "rotation": "#004454", "projection": "gray"}
WD = ["Seg", "Ter", "Qua", "Qui", "Sex", "Sáb", "Dom"]
e = lambda s: html.escape("" if s is None else str(s), quote=True)

CSS = """
:root { --bg:#f6f5f2; --card:#fff; --ink:#1d1d1f; --mute:#6b6b70; --line:#e4e2dd; --acc:#004454; --bad:#b3261e; --warn:#8a5a00; --ok:#1e6b3a; }
@media (prefers-color-scheme: dark) { :root { --bg:#151517; --card:#1f1f22; --ink:#ececee; --mute:#9a9aa2; --line:#333338; --acc:#5fb3c4; --bad:#ff8a80; --warn:#e0b050; --ok:#7bd19a; } }
* { box-sizing:border-box } body { margin:0; font:15px/1.45 system-ui,-apple-system,"Segoe UI",sans-serif; background:var(--bg); color:var(--ink) }
header { display:flex; gap:20px; align-items:baseline; padding:14px 24px; border-bottom:1px solid var(--line); background:var(--card) }
header b { font-size:17px } header a { color:var(--mute); text-decoration:none } header a.on, header a:hover { color:var(--ink) }
main { max-width:1180px; margin:0 auto; padding:20px 24px 60px }
h1 { font-size:22px; margin:4px 0 14px } h2 { font-size:16px; margin:26px 0 10px }
table { width:100%; border-collapse:collapse; background:var(--card); border:1px solid var(--line); border-radius:8px; overflow:hidden }
th, td { text-align:left; padding:7px 10px; border-bottom:1px solid var(--line); vertical-align:top } th { font-size:12px; color:var(--mute); font-weight:600; text-transform:uppercase; letter-spacing:.03em }
tr:last-child td { border-bottom:0 } td a { color:var(--ink); font-weight:600; text-decoration:none } td a:hover { text-decoration:underline }
.mute { color:var(--mute) } .bad { color:var(--bad) } .warn { color:var(--warn) } .ok { color:var(--ok) } .small { font-size:13px }
.off td { opacity:.5 } .tag { display:inline-block; padding:0 7px; border-radius:9px; font-size:12px; border:1px solid var(--line) }
form.card { background:var(--card); border:1px solid var(--line); border-radius:8px; padding:16px 18px; display:grid; grid-template-columns:190px 1fr; gap:10px 16px; align-items:center }
form.card label { color:var(--mute) } form.card .hint { grid-column:2; margin-top:-6px; font-size:13px; color:var(--mute) }
form.card .hint.ok { color:var(--ok) } form.card .hint.bad { color:var(--bad) } form.card .hint.warn { color:var(--warn) }
input[type=text], input[type=email], input[type=tel], input[type=number], select, textarea { font:inherit; padding:6px 8px; border:1px solid var(--line); border-radius:6px; background:var(--bg); color:var(--ink); width:100%; max-width:420px }
textarea { min-height:70px } button { font:inherit; padding:7px 16px; border:0; border-radius:6px; background:var(--acc); color:#fff; cursor:pointer }
.row2 { grid-column:2 } .pair { display:flex; gap:12px; align-items:center; max-width:560px } .pair label { white-space:nowrap; color:inherit; font-size:13px } .msg { padding:10px 14px; border-radius:8px; margin-bottom:14px; border:1px solid var(--line); background:var(--card) }
.msg.bad { border-color:var(--bad) } .msg.ok { border-color:var(--ok) }
.sw { display:inline-block; width:12px; height:12px; border-radius:3px; vertical-align:-1px; margin-right:6px; border:1px solid var(--line) }
.cols { display:grid; grid-template-columns:minmax(0,1fr) minmax(0,1fr); gap:24px } @media (max-width:900px) { .cols { grid-template-columns:1fr } form.card { grid-template-columns:1fr } form.card .hint, .row2 { grid-column:1 } }
"""


# ---------------------------------------------------------------- state (read-only)
def person_state(key):
    return STATE if key == "me" else STATE / "people" / key


def ago(ts):
    if not ts:
        return "never"
    s = time.time() - ts
    return f"{s / 60:.0f} min ago" if s < 5400 else f"{s / 3600:.0f} h ago" if s < 172800 else f"{s / 86400:.0f} days ago"


def status(key, c):
    """(last successful write, problem text or None, waiting for onboarding)"""
    d = person_state(key)
    ev = d / "events.json"
    last = ev.stat().st_mtime if ev.exists() else None
    probs = []
    for f in sorted(d.glob("failing-since*")) if d.exists() else []:
        try:
            since = float(f.read_text())
        except (OSError, ValueError):
            continue
        what = f.name.removeprefix("failing-since").lstrip("-") or "daytime"
        probs.append(f"{what} runs failing since {time.strftime('%d %b %H:%M', time.localtime(since))}")
    waiting = key != "me" and c.get("enabled", True) and last is None
    return last, "; ".join(probs) or None, waiting


def preview(key):
    ev = person_state(key) / "events.json"
    if not ev.exists():
        return []
    events = json.loads(ev.read_text()).get("events", {})
    t0 = time.strftime("%Y%m%d")
    t1 = time.strftime("%Y%m%d", time.localtime(time.time() + PREVIEW_DAYS * 86400))
    return sorted((x for x in events.values() if t0 <= x["start"][:8] < t1), key=lambda x: x["start"])


def when(x):
    d = time.strptime(x["start"][:8], "%Y%m%d")
    day = f"{WD[d.tm_wday]} {d.tm_mday:02d}/{d.tm_mon:02d}"
    if x.get("allday"):
        return day, "all day"
    hm = lambda s: f"{s[9:11]}:{s[11:13]}"
    return day, f"{hm(x['start'])}–{hm(x['end'])}" if x.get("end") else hm(x["start"])


# ---------------------------------------------------------------- pages
def page(title, body, nav=""):
    links = "".join(f'<a href="{h}" class="{"on" if nav == n else ""}">{n}</a>'
                    for n, h in (("People", "/"), ("Settings", "/settings"), ("History", "/history")))
    return (f'<!DOCTYPE html><html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">'
            f'<title>{e(title)} · SkyRostarr</title><style>{CSS}</style></head><body>'
            f'<header><b>SkyRostarr</b>{links}</header><main>{body}</main></body></html>')


def not_seeded():
    return page("Not set up", '<h1>Not set up yet</h1><p>The settings database is created by the next sync run '
                '(it copies everyone from the private config once). Or now: <code>sudo skyrostarr settings</code></p>')


def read_json(path):
    try:
        return json.loads(path.read_text())
    except (OSError, ValueError):
        return {}


def share_status(sharing, x):
    """the line under an e-mail: what Google has for it (from the sync's sharing.json)"""
    s = sharing.get((x.get("address") or "").lower())
    if not x.get("address") or not (x.get("share") or s):
        return ""
    if not s:
        txt, cls = "will be shared on the next sync", "warn"
    elif s.get("status") == "shared":
        txt = ("shared" if s.get("by_us") else "shared by hand in Google") + f' ({s.get("role", "")}, {time.strftime("%d %b %H:%M", time.localtime(s.get("at", 0)))})'
        cls = "ok"
    else:
        txt, cls = s["status"], "bad"
    return f'<div class="hint {cls}">{e(txt)}</div>'


def pad(xs, n, blank):
    return list(xs[:n]) + [dict(blank) for _ in range(n - len(xs))]


def listed(xs, key, flag):
    """people table: each value, ✓ when its switch is on"""
    return "<br>".join(f'{e(x[key])}{" <span class=ok>✓</span>" if x.get(flag) else ""}' for x in xs)


def people_page(st, msg=""):
    ppl = st.people()
    g = st.globals()
    rows = []
    for key, c in ppl.items():
        last, prob, waiting = status(key, c)
        on = key == "me" or c.get("enabled", True)
        nv = e(c["night_view"]) if c.get("night_view") else '<span class="mute">default</span>'
        st_txt = (f'<span class="bad">{e(prob)}</span>' if prob else
                  '<span class="warn">waiting for its first fill</span>' if waiting else
                  '<span class="mute">off</span>' if not on else f'<span class="ok">✓</span> {ago(last)}')
        name = c.get("name") or key
        em, ph = S.contacts(c)
        rows.append(f'<tr class="{"" if on else "off"}"><td><a href="/p/{e(key)}">{e(name)}</a>'
                    f'{" <span class=tag>me</span>" if key == "me" else ""}<div class="mute small">{e(c.get("abbr") or key)}</div></td>'
                    f'<td>{"Nextcloud" if key == "me" else e(c.get("calendar"))}</td>'
                    f'<td class="small">{listed(em, "address", "share")}</td><td class="small">{listed(ph, "number", "whatsapp")}</td>'
                    f'<td class="small">{nv}</td><td class="small">{st_txt}</td></tr>')
    n_on = sum(1 for k, c in ppl.items() if k == "me" or c.get("enabled", True))
    body = (msg + f'<h1>People <span class="mute small">{n_on} synced of {len(ppl)}</span></h1>'
            f'<p class="mute small">Default night view: {e(NIGHT_LABEL.get(g.get("night_view") or "split"))}. '
            'Changes apply from the next sync run.</p>'
            '<table><tr><th>Name</th><th>Calendar</th><th>E-mail <span class="mute">(✓ share)</span></th><th>Mobile <span class="mute">(✓ WhatsApp)</span></th><th>Night view</th><th>Last sync</th></tr>'
            + "".join(rows) + "</table>")
    return page("People", body, "People")


def opt(v, cur, label=None):
    return f'<option value="{e(v)}"{" selected" if v == (cur or "") else ""}>{e(label or v)}</option>'


def person_page(st, key, errs=(), saved=False, form=None):
    ppl = st.people()
    if key not in ppl:
        return None
    c = form if form is not None else ppl[key]
    g = st.globals()
    me = key == "me"
    chk = lambda f, d=False: " checked" if c.get(f, d) else ""
    em, ph = S.contacts(c)
    sharing = read_json(person_state(key) / "sharing.json")
    nv_default = f'default ({NIGHT_LABEL.get(g.get("night_view") or "split")})'
    f = ['<form class="card" method="post">']
    if not me:
        f.append(f'<label>Synced</label><label style="color:inherit"><input type="checkbox" name="enabled"{chk("enabled", True)}> on</label>'
                 '<div class="hint">Switching someone on: their first fill runs within two hours (onboarding).</div>')
    f.append(f'<label>Name</label><input type="text" name="name" value="{e(c.get("name"))}">')
    if not me:
        f.append(f'<label>Calendar</label><input type="text" name="calendar" value="{e(c.get("calendar"))}">'
                 '<div class="hint">A new name renames their Google calendar on the next run.</div>'
                 + "".join(f'<label>E-mail {i + 1}</label><div class="pair"><input type="email" name="email{i + 1}" value="{e(x["address"])}">'
                           f'<label><input type="checkbox" name="share{i + 1}"{" checked" if x["share"] else ""}> share calendar</label></div>'
                           + share_status(sharing, x)
                           for i, x in enumerate(pad(em, S.MAX_EMAILS, {"address": "", "share": False}))) +
                 '<div class="hint">"Share calendar" ON = on the next sync their Google calendar is shared with this address '
                 '("make changes to events") and Google e-mails them an invitation; it also gets a "gCalendar:" line in the description. '
                 'OFF = access SkyRostarr gave is taken back (no e-mail). Shares made by hand in Google are never touched.</div>')
    f.append("".join(f'<label>Mobile {i + 1}</label><div class="pair"><input type="tel" name="phone{i + 1}" value="{e(x["number"])}" placeholder="351900000000">'
                     f'<label><input type="checkbox" name="wa{i + 1}"{" checked" if x["whatsapp"] else ""}> WhatsApp messages</label></div>'
                     for i, x in enumerate(pad(ph, 1 if me else S.MAX_PHONES, {"number": "", "whatsapp": False}))) +
             '<div class="hint">"WhatsApp messages" = this number GETS the roster messages after each sync when the roster changed '
             '(the first run only takes a snapshot), and shows as a "Whatsapp:" line in the calendar description. Off = only kept here.</div>'
             f'<label>Night shifts</label><select name="night_view">{opt("", c.get("night_view"), nv_default)}'
             + "".join(opt(v, c.get("night_view"), NIGHT_LABEL[v]) for v in S.NIGHT_VIEWS) + '</select>'
             '<div class="hint">How 22:00-08:00 is drawn; existing nights are redrawn on the next run.</div>')
    if not me:
        f.append(f'<label>Projection</label><label style="color:inherit"><input type="checkbox" name="projection_off_only"{chk("projection_off_only")}> only days off</label>'
                 f'<label>When back</label><label style="color:inherit"><input type="checkbox" name="notify_when_back"{chk("notify_when_back")}> tell me when a switched-off person has shifts again</label>'
                 f'<label>Onboarding order</label><input type="number" name="onboard_priority" value="{e(c.get("onboard_priority", ""))}" placeholder="100">'
                 '<div class="hint">Lower goes first; only matters while waiting for the first fill.</div>')
    ro = [(k, v) for k, v in ppl[key].items() if k not in S.PERSON_FIELDS + S.ME_FIELDS + S.LEGACY_CONTACT and not isinstance(v, (dict, list))]
    if ro:
        f.append('<label>Fixed</label><div class="small mute">' + " · ".join(f"{e(k)}: {e(v)}" for k, v in ro) + "</div>")
    f.append('<span></span><div><button>Save</button></div></form>')
    msg = ("".join(f'<div class="msg bad">{e(x)}</div>' for x in errs) if errs else
           '<div class="msg ok">Saved - applies from the next sync run.</div>' if saved else "")
    last, prob, waiting = status(key, ppl[key])
    stat = (f'<p class="small">{"<span class=bad>" + e(prob) + "</span> · " if prob else ""}'
            f'{"waiting for its first fill" if waiting else "last sync " + ago(last)}</p>')
    ev = preview(key)
    rows = []
    for x in ev:
        day, t = when(x)
        col = x.get("color")
        rows.append(f'<tr><td class="small">{e(day)}</td><td class="small mute">{e(t)}</td>'
                    f'<td>{f"<span class=sw style=background:{e(col)}></span>" if col else "<span class=sw></span>"}{e(x.get("summary"))}</td>'
                    f'<td class="small mute">{e(x.get("desc") or "").replace(chr(10), "<br>")}</td></tr>')
    prev = (f'<h2>Next {PREVIEW_DAYS} days <span class="mute small">as last written</span></h2>' +
            ('<table><tr><th>Day</th><th>Time</th><th>Event</th><th>Description</th></tr>' + "".join(rows) + "</table>"
             if rows else '<p class="mute">Nothing written yet.</p>'))
    hist = st.history(30, key)
    h = ("<h2>Changes</h2><table>" + "".join(
        f'<tr><td class="small mute">{time.strftime("%d %b %H:%M", time.localtime(ts))}</td><td class="small">{e(who)}</td>'
        f'<td class="small"><b>{e(fl)}</b> {e(o) if o is not None else "<span class=mute>-</span>"} → {e(n) if n is not None else "<span class=mute>-</span>"}</td></tr>'
        for ts, who, _, fl, o, n in hist) + "</table>") if hist else ""
    name = ppl[key].get("name") or key
    body = (f'<p class="small"><a href="/" class="mute">← People</a></p><h1>{e(name)}</h1>{stat}{msg}'
            f'<div class="cols"><div>{"".join(f)}{h}</div><div>{prev}</div></div>')
    return page(name, body)


def settings_page(st, errs=(), saved=False, form=None):
    g = form if form is not None else st.globals()
    cols = g.get("colors") or {}
    f = ['<form class="card" method="post">',
         f'<label>Night shifts</label><select name="night_view">{opt("", g.get("night_view"), "split at midnight (built-in)")}'
         + "".join(opt(v, g.get("night_view"), NIGHT_LABEL[v]) for v in S.NIGHT_VIEWS) + '</select>'
         '<div class="hint">For everyone without their own choice.</div>',
         f'<label>Trade mark</label><input type="text" name="trade_mark" value="{e(g.get("trade_mark"))}" placeholder="⇄">'
         '<div class="hint">After the code of a traded day (M06 ⇄).</div>',
         f'<label>Hidden types</label><textarea name="hidden_types">{e(chr(10).join(g.get("hidden_types") or []))}</textarea>'
         '<div class="hint">One per line: leave/duty type names or numbers never written to a calendar.</div>']
    for k in S.COLOR_KEYS:
        f.append(f'<label>Colour {e(k)}</label><input type="text" name="color_{e(k)}" value="{e(cols.get(k))}" placeholder="{e(DEFAULT_COLORS[k])}">')
    f.append('<div class="hint">Your Nextcloud calendar only (Google has its own fixed palette). Empty = built-in.</div>'
             '<span></span><div><button>Save</button></div></form>')
    msg = ("".join(f'<div class="msg bad">{e(x)}</div>' for x in errs) if errs else
           '<div class="msg ok">Saved - applies from the next sync run.</div>' if saved else "")
    return page("Settings", f"<h1>Settings for everyone</h1>{msg}{''.join(f)}", "Settings")


def history_page(st):
    rows = "".join(
        f'<tr><td class="small mute">{time.strftime("%d %b %Y %H:%M", time.localtime(ts))}</td><td class="small">{e(who)}</td>'
        f'<td>{"<a href=/p/" + e(w) + ">" + e(w) + "</a>" if w != "*" else "everyone"}</td><td class="small"><b>{e(fl)}</b> '
        f'{e(o) if o is not None else "-"} → {e(n) if n is not None else "-"}</td></tr>' for ts, who, w, fl, o, n in st.history(500))
    return page("History", f'<h1>History</h1><table><tr><th>When</th><th>Who</th><th>Whom</th><th>Change</th></tr>{rows}</table>', "History")


# ---------------------------------------------------------------- forms -> entries
def person_from_form(old, form, me):
    v = lambda k: (form.get(k) or [""])[0].strip()
    new = {k: x for k, x in old.items()}      # keep what the page doesn't edit (employee, abbr, sink, ...)
    new["name"] = v("name")
    # e-mails with their "share" switch, mobiles with their "WhatsApp messages" switch
    emails = [] if me else [(v(f"email{i + 1}"), f"share{i + 1}" in form) for i in range(S.MAX_EMAILS)]
    if me:                                    # nothing to share: keep whatever the entry had
        emails = [(x["address"], x["share"]) for x in S.contacts(old)[0]]
    phones = [(S.clean_phone(v(f"phone{i + 1}")), f"wa{i + 1}" in form) for i in range(1 if me else S.MAX_PHONES)]
    S.set_contacts(new, emails, phones)
    for k, val in (("night_view", v("night_view")),) + (
            () if me else (("calendar", v("calendar")),)):
        if val:
            new[k] = val
        else:
            new.pop(k, None)
    if not me:
        new["enabled"] = "enabled" in form
        for k in ("projection_off_only", "notify_when_back"):
            if k in form:
                new[k] = True
            else:
                new.pop(k, None)
        pr = v("onboard_priority")
        if pr:
            try:
                new["onboard_priority"] = int(pr)
            except ValueError:
                new["onboard_priority"] = pr      # validation reports it
        else:
            new.pop("onboard_priority", None)
    return new


def globals_from_form(form):
    v = lambda k: (form.get(k) or [""])[0].strip()
    g = {"night_view": v("night_view") or None, "trade_mark": v("trade_mark") or None,
         "hidden_types": [x.strip() for x in v("hidden_types").splitlines() if x.strip()] or None,
         "colors": {k: v(f"color_{k}") for k in S.COLOR_KEYS if v(f"color_{k}")} or None}
    return {k: x for k, x in g.items() if x is not None}


# ---------------------------------------------------------------- server
class H(BaseHTTPRequestHandler):
    server_version = "skyrostarr-web"

    def send(self, code, body, ctype="text/html; charset=utf-8", headers=()):
        b = body.encode()
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(b)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Frame-Options", "DENY")
        self.send_header("Content-Security-Policy", "default-src 'none'; style-src 'unsafe-inline'; form-action 'self'; frame-ancestors 'none'")
        for k, x in headers:
            self.send_header(k, x)
        self.end_headers()
        self.wfile.write(b)

    def who(self):
        return self.headers.get("Cf-Access-Authenticated-User-Email") or "local"

    def store(self):
        return S.Store(S.db_path(STATE))

    def do_GET(self):
        path = urllib.parse.urlsplit(self.path).path
        st = self.store()
        try:
            if not st.seeded():
                return self.send(200, not_seeded())
            if path == "/":
                return self.send(200, people_page(st))
            if path == "/settings":
                return self.send(200, settings_page(st, saved="saved" in self.path))
            if path == "/history":
                return self.send(200, history_page(st))
            if path.startswith("/p/"):
                out = person_page(st, urllib.parse.unquote(path[3:]), saved="saved" in self.path)
                if out:
                    return self.send(200, out)
            self.send(404, page("Not found", "<h1>Not found</h1>"))
        finally:
            st.close()

    def do_POST(self):
        # forms only from this page itself (Access already in front; this stops cross-site posts)
        origin = urllib.parse.urlsplit(self.headers.get("Origin") or "").netloc
        if not origin or origin != self.headers.get("Host"):
            return self.send(403, page("Refused", "<h1>Refused</h1><p>That form didn't come from this page.</p>"))
        n = int(self.headers.get("Content-Length") or 0)
        if n > 100_000:
            return self.send(413, page("Too big", "<h1>Too big</h1>"))
        form = urllib.parse.parse_qs(self.rfile.read(n).decode(), keep_blank_values=True)
        path = urllib.parse.urlsplit(self.path).path
        st = self.store()
        try:
            if not st.seeded():
                return self.send(409, not_seeded())
            if path == "/settings":
                g = globals_from_form(form)
                errs = S.validate_globals(g)
                if errs:
                    return self.send(400, settings_page(st, errs, form=g))
                st.save_globals(g, self.who())
                return self.send(303, "", headers=[("Location", "/settings?saved")])
            if path.startswith("/p/"):
                key = urllib.parse.unquote(path[3:])
                ppl = st.people()
                if key not in ppl:
                    return self.send(404, page("Not found", "<h1>Not found</h1>"))
                new = person_from_form(ppl[key], form, key == "me")
                errs = S.validate_person(key, new, ppl)
                if errs:
                    return self.send(400, person_page(st, key, errs, form=new))
                st.save_person(key, new, self.who())
                return self.send(303, "", headers=[("Location", f"/p/{urllib.parse.quote(key)}?saved")])
            self.send(404, page("Not found", "<h1>Not found</h1>"))
        finally:
            st.close()

    def log_message(self, fmt, *args):
        if self.command == "POST":           # saves to the journal; page views stay quiet
            sys.stderr.write(f"{self.who()} {self.command} {self.path} -> {args[1] if len(args) > 1 else ''}\n")


if __name__ == "__main__":
    srv = ThreadingHTTPServer(("127.0.0.1", PORT), H)
    print(f"skyrostarr-web on http://127.0.0.1:{PORT}/ (state {STATE})", flush=True)
    srv.serve_forever()

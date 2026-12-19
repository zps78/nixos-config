#!/usr/bin/env python3
"""Watch a university application-status page and alert on any change.

  uniwatch.py check [--print]   log in, read the status page, compare with the last check;
                                on a change: ntfy with what changed (--print: just show it)

Private details come from a JSON config ($UNIWATCH_CONFIG or credential "config"):
  {"base": "https://portal.example", "login_url": "<path of the login page>",
   "menu_label": "<menu item that opens the application>", "status_path": "<status frame path>"}
Login: $UNIWATCH_LOGIN or credential "login" (line 1 username, line 2 password).

Watched: the applications table (year, study option, status, additional information), the
additional-information details and the info notices. Personal data is never logged.
"""
import html, http.cookiejar, json, os, re, sys, time, urllib.parse, urllib.request
from pathlib import Path

CREDS = os.environ.get("CREDENTIALS_DIRECTORY", "/nonexistent")
cred = lambda env, name: Path(os.environ.get(env) or os.path.join(CREDS, name))
CFG = json.loads(cred("UNIWATCH_CONFIG", "config").read_text())
B = CFG["base"].rstrip("/")
UA = "uniwatch/1.0 (personal application status check)"
STATE = Path(os.environ.get("UNIWATCH_STATE", "/var/lib/uniwatch"))


def text(fragment):
    return re.sub(r"\s+", " ", html.unescape(re.sub(r"<[^>]+>", " ", fragment))).strip()


class Portal:
    def __init__(self):
        self.cj = http.cookiejar.CookieJar()
        self.op = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(self.cj))
        self.op.addheaders = [("User-Agent", UA)]

    def get(self, url, data=None):
        with self.op.open(url, data, timeout=60) as r:
            return r.url, r.read().decode("utf-8", "replace")

    def status_page(self):
        user, pw = cred("UNIWATCH_LOGIN", "login").read_text().splitlines()[:2]
        u, h = self.get(B + CFG["login_url"])
        m = re.search(r'<form method="post" action="([^"]+)"[^>]*name="formu"', h, re.S)
        if not m:
            raise RuntimeError("login page changed: no login form")
        u, h = self.get(urllib.parse.urljoin(u, html.unescape(m.group(1))),
                        urllib.parse.urlencode({"idUsuario": user, "password": pw}).encode())
        link = None
        for m in re.finditer(r'<a[^>]*href="javascript:lanzarUrlNaus\(\'([^\']+)\'\)"[^>]*>(.*?)</a>', h, re.S):
            if CFG["menu_label"] in text(m.group(2)):
                link = html.unescape(m.group(1))
        if not link:
            if 'name="idUsuario"' in h:
                raise SystemExit("portal login refused - check the username/password secret")
            raise RuntimeError("menu changed: application link not found")
        # hand-off page: a script builds a one-time link (token) to the admissions module
        u, h = self.get(urllib.parse.urljoin(u, link))
        parts = re.findall(r'tmp \+= "([^"]*)"(?:\+"([^"]*)")?(?:\+"([^"]*)")?', h)
        path = "".join("".join(p) for p in parts).split("&protocol=")[0]
        if "token=" not in path:
            raise RuntimeError("hand-off page changed: no token link")
        host = urllib.parse.urlsplit(B).hostname
        for c in list(self.cj):                     # the page drops the old session cookie
            if c.name == "JSESSIONID":
                self.cj.clear(c.domain, c.path, c.name)
        u, h = self.get(B + path + f"&protocol=https&hostname={host}&port=")
        m = re.search(r'<form name="formu" action="([^"]+)"', h)      # auto-submitting form -> frameset
        if m:
            fields = dict(re.findall(r'<input type="hidden" name="([^"]+)" value="([^"]*)"', h))
            self.get(urllib.parse.urljoin(u, m.group(1)) + "?" + urllib.parse.urlencode(fields))
        _, h = self.get(B + CFG["status_path"])
        return h


def snapshot(h):
    """What we watch, as plain lines (no ids, no personal numbers)."""
    m = re.search(r'<table id="tablaResultados">(.*?)</table>', h, re.S)
    if not m:
        raise RuntimeError("status page changed: no applications table")
    rows = []
    for tr in re.findall(r"<tr[^>]*>(.*?)</tr>", re.search(r"<tbody>(.*?)</tbody>", m.group(1), re.S).group(1), re.S):
        cells = [text(td) for td in re.findall(r"<td[^>]*>(.*?)</td>", tr, re.S)][1:]   # skip the icons cell
        if cells:
            year, option, status, extra = (cells + ["", "", "", ""])[:4]
            rows.append(f"{year} · {option}: status = {status or '—'}; additional information = {extra or '—'}")
    m = re.search(r'<tbody id="infoAdicional">(.*?)</tbody>', h, re.S)
    details = [text(tr) for tr in re.findall(r"<tr[^>]*>(.*?)</tr>", m.group(1), re.S)] if m else []
    notices = [text(x) for c, x in re.findall(r'<div[^>]*class="([^"]*)"[^>]*>(.*?)</div>', h, re.S)
               if re.search(r"info", c, re.I) and not re.search(r"aviso|dialog|adicional", c, re.I)]
    return {"applications": rows, "details": [d for d in details if d], "notices": [n for n in notices if n]}


def ntfy(title, body, prio="high"):
    server, tf = os.environ.get("NTFY_SERVER", ""), cred("NTFY_TOPIC_FILE", "ntfy-topic")
    if not server or not tf.exists():
        print("ntfy (not configured):", title, "|", body.replace("\n", " | "))
        return
    r = urllib.request.Request(f"{server}/{tf.read_text().strip()}", data=body.encode(),
                               headers={"Title": title, "Tags": "mortar_board", "Priority": prio, "User-Agent": UA})
    urllib.request.urlopen(r, timeout=20).close()


def diff(old, new):
    out = []
    for k, label in (("applications", "Application"), ("details", "Additional information"), ("notices", "Notice")):
        a, b = old.get(k, []), new.get(k, [])
        out += [f"- {label}: {x}" for x in a if x not in b] + [f"+ {label}: {x}" for x in b if x not in a]
    return out


def check(show=False):
    snap = snapshot(Portal().status_page())
    if show:
        print(json.dumps(snap, indent=1, ensure_ascii=False))
        return
    STATE.mkdir(parents=True, exist_ok=True)
    sf = STATE / "snapshot.json"
    old = json.loads(sf.read_text()) if sf.exists() else None
    tmp = sf.with_suffix(".tmp")
    tmp.write_text(json.dumps(snap, ensure_ascii=False))
    os.replace(tmp, sf)
    if old is None:
        print("first check stored:", len(snap["applications"]), "application(s)")
        return
    changes = diff(old, snap)
    print(f"checked: {len(changes)} change(s)")
    if changes:
        ntfy("University application changed", "\n".join(changes))


if __name__ == "__main__":
    if len(sys.argv) < 2 or sys.argv[1] != "check":
        raise SystemExit(__doc__)
    GRACE_H = 6                                         # checks every 2 h: alert after ~3 failed checks
    failing = STATE / "failing-since"
    try:
        check(show="--print" in sys.argv)
        failing.unlink(missing_ok=True)
    except SystemExit:
        raise
    except Exception as e:
        STATE.mkdir(parents=True, exist_ok=True)
        since = float(failing.read_text()) if failing.exists() else time.time()
        failing.write_text(str(since))
        if (time.time() - since) / 3600 >= GRACE_H:
            raise SystemExit(f"check failing for {(time.time() - since) / 3600:.1f} h: {e!r}")
        print(f"check failed ({e!r}); retrying next run")

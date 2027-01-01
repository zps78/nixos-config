#!/usr/bin/env python3
"""SkyRostarr grid: the whole team's roster for one month as an A4 PDF - colleagues down the
left (by team), days across - framed on the row of whoever asked (user 2027-01-01).

  grid.py MON YY [--person KEY] [--out FILE.pdf] [--html FILE.html] [--refresh]
                 one month by hand ("JAN 27"); --person: whose row is framed (default me);
                 --html: only the page (no Chromium); --refresh: read everyone now
  grid.py drain  the WhatsApp requests waiting in the spool (wahook.py puts them there):
                 who asked (their number, switched on in the settings), which month, send the PDF

Data: everyone's roster (colleagues switched off too) read from SkyRoster into a state of its
own, <state>/grid/ - never the calendars' events.json, so a switched-off colleague's calendar
state stays what their calendar holds. Read on demand only (no timer): when a PDF is asked
for and the last read of everyone is older than FRESH_H hours (user 2027-01-01). Past the
last published day, each person's projection (the yearly draft), in grey.

Rules for a day (learned the hard way, 2027-01-01):
  - a roster shift or an all-day request = that code;
  - no shift but timed duty blocks (a travel day of DL blocks) = that duty, as leave;
  - nothing at all on a day SkyRoster has already published = a grey "no data" cell, never the
    projection (a projected code there looks like real data).

The layout (who is in which team, in what order; the unit's name; the local holiday; the
draft's label) lives in the private config under "grid" - names stay out of this repo:
  "grid": {"unit": "...", "draft": "rascunho 18-12", "local_holidays": ["06-24"],
           "teams": {"A": ["ROW", ...], ...}, "others": ["ROW", ...]}
where ROW is a person's "projection_row" (their line in the draft)."""
import datetime as dt, fcntl, html, json, os, re, shutil, subprocess, sys, tempfile, time, uuid
import urllib.request, urllib.error, base64
from pathlib import Path

_argv, sys.argv = sys.argv, [sys.argv[0]]
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import skyrostarr as S   # noqa: E402  (reads the private config and the settings at import)
sys.argv = _argv

GRID = S.CFG.get("grid") or {}
GRID_DIR = S.STATE_DIR / "grid"
SPOOL = Path(os.environ.get("SKYROSTARR_WA_SPOOL", "/var/lib/skyrostarr-wa/spool"))
FRESH_H = float(os.environ.get("SKYROSTARR_GRID_FRESH_HOURS", "2"))
DAILY_CAP = int(os.environ.get("SKYROSTARR_GRID_DAILY", "8"))     # PDFs per person per day (GOWA's send limit is shared)
LOCK_WAIT = int(os.environ.get("SKYROSTARR_GRID_LOCK_WAIT", "600"))   # seconds to wait for a running sync
CHROMIUM = os.environ.get("SKYROSTARR_CHROMIUM", "chromium")

MON = ["JAN", "FEV", "MAR", "ABR", "MAI", "JUN", "JUL", "AGO", "SET", "OUT", "NOV", "DEZ"]
MONTHS = ["Janeiro", "Fevereiro", "Março", "Abril", "Maio", "Junho", "Julho", "Agosto",
          "Setembro", "Outubro", "Novembro", "Dezembro"]
WD = ["SEG", "TER", "QUA", "QUI", "SEX", "SÁB", "DOM"]
SHORT = {"T14": "T", "M08": "M", "N22": "N", "M06": "M6", "M07": "MG", "T16": "T16", "T12": "MT"}
OFF = {"DC", "DS", "FS", "FER"}
REQUEST = re.compile(r"^\s*(" + "|".join(MON) + r")\s?(\d{2})\s*$", re.I)


# ---------------------------------------------------------------- the window and the snapshot

def window(now=None):
    """What a read of everyone covers: the 1st of last month .. the end of the same month next
    year - one fixed window, so any month asked within it is in the snapshot."""
    t = dt.date.fromtimestamp(now or time.time())
    y, m = (t.year, t.month - 1) if t.month > 1 else (t.year - 1, 12)
    start = dt.date(y, m, 1)
    ey, em = t.year + 1, t.month
    end = (dt.date(ey + (em == 12), em % 12 + 1, 1) - dt.timedelta(1))
    return start.isoformat(), end.isoformat()


def people():
    """Everyone with a row: me + every colleague (on or off); me-google is the same person."""
    out = []
    for p in S.all_people(include_disabled=True):
        if p["key"] == "me-google":
            continue
        c = S.CFG.get("me") if p["key"] == "me" else (S.CFG.get("people") or {}).get(p["key"], {})
        row = (c or {}).get("projection_row") or p["name"]
        # the name shown: the draft's line without its team letter ("A NAME" -> "NAME")
        label = row[2:] if row[1:2] == " " and row[:1] in (GRID.get("teams") or {}) else row
        out.append(dict(p, row=row, label=label))
    return out


def meta():
    try:
        return json.loads((GRID_DIR / "meta.json").read_text())
    except Exception:
        return {}


def fresh(m, start, end):
    return (m.get("refreshed") and time.time() - m["refreshed"] < FRESH_H * 3600
            and m.get("from", "9") <= start and m.get("to", "0") >= end)


def refresh(force=False):
    """Read everyone's roster for window() into <state>/grid/people/<key>.json. Under the sync's
    lock (one SkyRoster session user at a time; never during an hourly run), waiting at most
    LOCK_WAIT s - then the last snapshot is used. Returns the meta."""
    start, end = window()
    m = meta()
    if not force and fresh(m, start, end):
        return m
    S.STATE_DIR.mkdir(parents=True, exist_ok=True)
    lock = open(S.STATE_DIR / "lock", "w")
    t0 = time.time()
    while True:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            break
        except BlockingIOError:
            if time.time() - t0 > LOCK_WAIT:
                print(f"note: a sync still holds the lock after {LOCK_WAIT} s - last snapshot used")
                return m
            time.sleep(5)
    try:
        m = meta()
        if not force and fresh(m, start, end):     # someone else read everyone meanwhile
            return m
        ps = people()
        for p in ps:
            if not p["emp"]:
                p["emp"] = S.my_id()
        S.TEAM_EMPS[:] = [p["emp"] for p in ps]   # the team lists: fetched once for everyone
        (GRID_DIR / "people").mkdir(parents=True, exist_ok=True)
        failed = []
        for p in ps:
            try:
                ev, covered, _, _ = S.collect(p["emp"], start, end, own=p["own"])
            except S.LoginNeeded:
                raise
            except (Exception, SystemExit) as e:
                print(f"note: grid read {p['key']} failed ({e!r}) - their last data kept")
                failed.append(p["key"])
                continue
            f = GRID_DIR / "people" / f"{p['key']}.json"
            tmp = f.with_suffix(".tmp")
            tmp.write_text(json.dumps({"events": ev, "updated": int(time.time()), "from": start, "to": end}))
            os.replace(tmp, f)
        if len(failed) == len(ps):                  # nobody read: keep the old time, retry next request
            print("grid: every read failed - last snapshot used")
            return meta()
        m = {"refreshed": int(time.time()), "from": start, "to": end, "failed": failed}
        tmp = GRID_DIR / "meta.tmp"
        tmp.write_text(json.dumps(m))
        os.replace(tmp, GRID_DIR / "meta.json")
        print(f"grid: read {len(ps) - len(failed)} of {len(ps)} people {start}..{end}")
        return m
    finally:
        fcntl.flock(lock, fcntl.LOCK_UN)


def events_of(p, failed=()):
    """(events, when read, stale) from the grid snapshot; none yet (their read failed the first
    time) = their calendar state, read only. stale: not read in the last refresh."""
    for f, fallback in ((GRID_DIR / "people" / f"{p['key']}.json", False), (p["state"] / "events.json", True)):
        try:
            d = json.loads(f.read_text())
        except Exception:
            continue
        return d.get("events") or {}, d.get("updated"), fallback or p["key"] in failed
    return {}, None, True


# ---------------------------------------------------------------- one month's cells

def month_dates(y, mo):
    first = dt.date(y, mo, 1)
    n = ((dt.date(y + (mo == 12), mo % 12 + 1, 1)) - first).days
    return [first + dt.timedelta(i) for i in range(n)]


def cells_of(p, dates, failed=()):
    events, updated, fallback = events_of(p, failed)
    from8 = dates[0].strftime("%Y%m%d")
    dc = S.day_codes(events, from8)
    real_days = sorted(S.day_uid_date(u) for u in events if u.startswith("skyroster-day-"))
    last_real = real_days[-1] if real_days else "0"
    proj = (p.get("projection") or {}).get("days") or {}
    tidy = lambda s: s.replace(" " + S.TRADE_MARK, "").strip() if S.TRADE_MARK else s.strip()
    out = {}
    for day in dates:
        d = day.strftime("%Y%m%d")
        x = dc.get(d) or {}
        cell = {"proj": proj.get(d)}
        pend = sorted({S.norm_title(e["summary"]).removeprefix(S.PENDING) for e in x.get("pend", [])})
        if d <= last_real and (x.get("shift") or x.get("req")):
            req, sh = x.get("req", []), x.get("shift", [])
            main = (req or sh)[0]
            code = main["summary"]
            cell.update(real=True, code=tidy(code), trade=bool(S.TRADE_MARK) and S.TRADE_MARK in code,
                        leave=bool(req), pay=S.pay_tag(main.get("desc")) or "",
                        extra=sorted({e["summary"] for e in x.get("timed", [])}), pend=pend)
        elif d <= last_real and (x.get("timed") or x.get("pend")):
            # no roster day, only timed duty (e.g. a travel day made of DL blocks): that duty is the day
            timed = sorted({e["summary"] for e in x.get("timed", [])})
            cell.update(real=True, code="/".join(timed), trade=False, leave=bool(timed), pay="", extra=[], pend=pend)
        elif d <= last_real:
            cell.update(gap=True)          # published, but SkyRoster gave nothing: never the projection
        else:
            cell.update(real=False, code=proj.get(d) or "")
        out[d] = cell
    return out, last_real, updated, fallback


# ---------------------------------------------------------------- the page

def easter(y):
    a, b, c = y % 19, y // 100, y % 100
    d, e = b // 4, b % 4
    f = (b + 8) // 25
    g = (b - f + 1) // 3
    h = (19 * a + b - d - g + 15) % 30
    i, k = c // 4, c % 4
    l = (32 + 2 * e + 2 * i - h - k) % 7
    m = (a + 11 * h + 22 * l) // 451
    mo = (h + l - 7 * m + 114) // 31
    return dt.date(y, mo, (h + l - 7 * m + 114) % 31 + 1)


def holidays(y):
    """Portuguese national holidays + the config's local ones ("MM-DD")."""
    e = easter(y)
    fixed = [(1, 1), (4, 25), (5, 1), (6, 10), (8, 15), (10, 5), (11, 1), (12, 1), (12, 8), (12, 25)]
    fixed += [tuple(map(int, s.split("-"))) for s in GRID.get("local_holidays", [])]
    return {dt.date(y, m, d) for m, d in fixed} | {e - dt.timedelta(2), e, e + dt.timedelta(60)}


def rot(code):
    c = (code or "").strip()
    return c[:1] if c[:1] in "TMN" and c[1:2].isdigit() else c


def stype(code, leave=False):
    c = (code or "").strip()
    if leave:
        return "s-lv"
    if c in OFF:
        return "s-off"
    r = c if c in ("T", "M", "N") else rot(c) if c[1:2].isdigit() else ""
    return {"M": "s-M", "T": "s-T", "N": "s-N"}.get(r, "s-oth")


def cell(x, we=""):
    if x.get("gap"):
        return f'<td class="none gap {we}"></td>'
    code = x.get("code") or ""
    real = x.get("real")
    show = SHORT.get(code, code) if real else code
    cls = [stype(code, real and x.get("leave"))]
    if we:
        cls.append("we")
    if not real:
        cls.append("proj")
    else:
        if x.get("trade"):
            cls.append("trade")
        pay = x.get("pay") or ""
        if "BHT" in pay:
            cls.append("bht")
        elif "TS" in pay:
            cls.append("ts")
    sub = "".join(f'<span class="x">+{html.escape(e)}</span>' for e in x.get("extra") or [])
    sub += "".join(f'<span class="x rq">RQ {html.escape(e)}</span>' for e in x.get("pend") or [])
    return f'<td class="{" ".join(cls)}"><span class="v">{html.escape(show)}</span>{sub}</td>'


def legend():
    samples = [({"real": True, "code": "M08"}, "escala publicada"),
               ({"real": False, "code": "T"}, "projeção"),
               ({"real": True, "code": "LF", "leave": True}, "licença / serviço"),
               ({"real": True, "code": "T14", "pay": "TS"}, "TS"),
               ({"real": True, "code": "M08", "pay": "BHT"}, "BHT"),
               ({"real": True, "code": "N22", "trade": True}, "troca"),
               ({"real": True, "code": "M08", "extra": ["OJA"]}, "serviço com horas"),
               ({"real": True, "code": "T14", "pend": ["DA"]}, "pedido pendente"),
               ({"gap": True}, "sem dados no SkyRoster")]
    items = "".join(f'<span class="li"><table class="lt"><tr>{cell(x)}</tr></table>{html.escape(t)}</span>' for x, t in samples)
    return (f'<div class="legend">{items}<span class="codes">T 14–22 · M 08–14 · N 22–08 · M6 06–12 · MG 07–13 · '
            f'T16 16–24 · MT 12–20</span></div>')


def layout(ps):
    """[(team letter or "", [person, ...]), ...] from the config's grid layout; anyone not in it
    goes to the team-less group at the end (a new colleague still shows up)."""
    by_row = {p["row"]: p for p in ps}
    used, groups = set(), []
    for team, rows in (GRID.get("teams") or {}).items():
        members = [by_row[r] for r in rows if r in by_row]
        used |= {p["key"] for p in members}
        if members:
            groups.append((team, members))
    rest = [by_row[r] for r in GRID.get("others", []) if r in by_row]
    used |= {p["key"] for p in rest}
    rest += [p for p in ps if p["key"] not in used]
    if rest:
        groups.append(("", rest))
    return groups


def page_html(y, mo, framed="me", refreshed=None, failed=()):
    dates = month_dates(y, mo)
    hol = holidays(y)
    we = ["we" if d.weekday() >= 5 or d in hol else "" for d in dates]
    hd = "".join(f'<th class="d {c}"><span class="wd">{WD[d.weekday()]}</span><span class="dn">{d.day}</span></th>'
                 for d, c in zip(dates, we))
    ps = people()
    rows, lasts = [], []
    for team, members in layout(ps):
        for i, p in enumerate(members):
            cells, last_real, updated, fallback = cells_of(p, dates, failed)
            if last_real != "0":
                lasts.append(last_real)
            cls = [f"team-{team or 'x'}"] + (["first"] if i == 0 else []) + (["last"] if i == len(members) - 1 else [])
            if p["key"] == framed:
                cls.append("me")
            tcell = (f'<td class="team t-{team or "x"}" rowspan="{len(members)}"><span>{team}</span></td>' if i == 0 else "")
            old = (f'dados de {dt.datetime.fromtimestamp(updated).strftime("%d/%m %H:%M")}' if updated else "dados anteriores")
            note = ('<span class="note">sem escala</span>' if last_real == "0" else
                    f'<span class="note">{old}</span>' if fallback else "")
            tds = "".join(cell(cells[d.strftime("%Y%m%d")], c) for d, c in zip(dates, we))
            name = p["label"].title()
            rows.append(f'<tr class="{" ".join(cls)}">{tcell}<th class="nm">{html.escape(name)}{note}</th>{tds}</tr>')
    last_real = max(lasts) if lasts else "0"
    when = dt.datetime.fromtimestamp(refreshed).strftime("%d/%m/%Y %H:%M") if refreshed else "?"
    status = ("Escala publicada" if dates[-1].strftime("%Y%m%d") <= last_real else
              f"Publicada até {last_real[6:]}/{last_real[4:6]} · restante projeção"
              + (f" ({html.escape(GRID['draft'])})" if GRID.get("draft") else "") if last_real != "0" else "Projeção")
    unit = html.escape(GRID.get("unit", ""))
    n = len(dates)
    return f'''<!DOCTYPE html><html lang="pt"><head><meta charset="utf-8"><title>Escala {unit} {MONTHS[mo - 1]} {y}</title>
<style>{CSS}</style></head><body><section class="page">
<header><div class="unit">{unit}</div><h1>{MONTHS[mo - 1]} <span>{y}</span></h1>
<div class="meta">{status} · dados de {when}</div></header>
<div class="card"><table class="grid"><colgroup><col class="c-team"><col class="c-name">{"<col>" * n}</colgroup>
<thead><tr><th class="c0"></th><th class="c1"></th>{hd}</tr></thead>
<tbody>{"".join(rows)}</tbody></table></div>
{legend()}
</section></body></html>'''


# Material look, A4 landscape, one page (the version the user picked, 2027-01-01): teams in the
# Okabe-Ito colours, the requester's row framed, full-cell colour only for leave (light blue),
# TS (yellow) and BHT (pale red); trades in green; TS/BHT/trades semi-bold; projection grey.
CSS = """
@page { size: A4 landscape; margin: 6mm 7mm; }
* { box-sizing: border-box; -webkit-print-color-adjust: exact; print-color-adjust: exact; }
body { margin: 0; font-family: 'Fira Sans', sans-serif; color: #1c1b1f; }
table.grid { border-collapse: separate; border-spacing: 0; width: 100%; table-layout: fixed; }
col.c-team { width: 12px; } col.c-name { width: 74px; }
.grid td, .grid th { padding: 0; text-align: center; white-space: nowrap; overflow: hidden; }
.grid td { height: ROWpx; line-height: 1; position: relative; }
.grid th.nm { text-align: left; font-weight: 500; padding-left: 5px; font-size: 7pt; }
.grid th.d span { display: block; }
.note { display: block; font-size: 4.6pt; font-weight: normal; }
header { display: flex; align-items: baseline; gap: 14px; background: #3f51b5; color: #fff; padding: 6px 12px; border-radius: 9px 9px 0 0; }
header h1 { margin: 0; font-size: 14pt; font-weight: 500; }
header h1 span { font-weight: 300; opacity: .8; }
header .unit { font-size: 7pt; font-weight: 600; letter-spacing: .1em; opacity: .85; }
header .meta { margin-left: auto; font-size: 6.4pt; opacity: .85; }
.card { background: #fff; border-radius: 0 0 9px 9px; box-shadow: 0 1px 3px rgba(0,0,0,.2), 0 2px 8px rgba(0,0,0,.08); padding: 1px 5px 4px; }
.grid { font-size: 7.4pt; }
.grid thead th { background: #e8eaf6; color: #303f9f; padding: 2px 0; font-weight: 500; }
.grid th.d .wd { font-size: 4.6pt; } .grid th.d .dn { font-size: 7.6pt; font-weight: 700; }
.grid thead th.we { background: #c5cae9; }
.grid td.we { background: #f3f4fb; }
.grid td, .grid th.nm { border-bottom: 1px solid #eceef5; }
.grid tr.last td, .grid tr.last th { border-bottom: 2px solid #c5cae9; }
tr.me > th, tr.me > td { border-top: 1.6px solid #303f9f !important; border-bottom: 1.6px solid #303f9f !important; }
tr.me > th.nm { border-left: 1.6px solid #303f9f; } tr.me > td:last-child { border-right: 1.6px solid #303f9f; }
td.team { color: #fff; font-weight: 700; font-size: 7pt; }
td.t-A { background: #0072B2; } td.t-B { background: #E69F00; } td.t-C { background: #CC79A7; } td.t-D { background: #009E73; } td.t-E { background: #D55E00; } td.t-x { background: #9e9e9e; }
.v { display: inline-block; min-width: 17px; line-height: 11px; border-radius: 3px; padding: 0 2px; }
td:has(.x) .v { line-height: 6.8pt; }
.x { display: block; font-size: 5.8pt; line-height: 5.8pt; color: #3f51b5; } .x.rq { color: #ef6c00; }
td.proj .v { color: #9e9e9e; }
td.s-lv { background: #e3f2fd !important; } td.s-lv .v { color: #0d47a1; }
td.ts { background: #fff59d !important; } td.ts .v { color: #5d4600; font-weight: 600; }
td.bht { background: #ffcdd2 !important; } td.bht .v { color: #1c1b1f; font-weight: 600; }
td.trade .v { color: #2e7d32; font-weight: 600; }
td.gap { background: #e6e6e6 !important; }
.note { color: #9e9e9e; }
.legend { display: flex; flex-wrap: wrap; align-items: center; gap: 2px 11px; margin-top: 4px; font-size: 6.2pt; color: #49454f; }
.legend .li { display: inline-flex; align-items: center; gap: 6px; }
.legend .codes { margin-left: auto; }
table.lt { border-collapse: collapse; }
table.lt td { width: 24px; height: 15px; font-size: 7pt; text-align: center; position: relative; padding: 0; }
"""


def pdf_pages(data):
    return len(re.findall(rb"/Type\s*/Page(?![s\w])", data))


def render_pdf(page, out):
    """page(row height) -> HTML; Chromium prints it. One page or a smaller row height."""
    with tempfile.TemporaryDirectory(prefix="skyrostarr-grid-") as tmp:
        for row in (17, 16, 15, 14):
            src = Path(tmp) / "page.html"
            src.write_text(page.replace("height: ROWpx", f"height: {row}px"))
            dst = Path(tmp) / "page.pdf"
            subprocess.run([CHROMIUM, "--headless=new", "--no-sandbox", "--disable-gpu", "--disable-dev-shm-usage",
                            "--no-first-run", "--no-pdf-header-footer", f"--user-data-dir={tmp}/profile",
                            f"--print-to-pdf={dst}", src.as_uri()],
                           check=True, timeout=120, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                           env=dict(os.environ, HOME=tmp))
            data = dst.read_bytes()
            if pdf_pages(data) == 1:
                Path(out).write_bytes(data)
                return row
        raise RuntimeError("the month does not fit on one page")


def month_pdf(y, mo, framed, out, force=False):
    m = refresh(force=force)
    page = page_html(y, mo, framed, m.get("refreshed"), m.get("failed") or ())
    return render_pdf(page, out)


# ---------------------------------------------------------------- WhatsApp requests

def gowa_auth():
    f = os.environ.get("GOWA_ENV_FILE") or os.path.join(os.environ.get("CREDENTIALS_DIRECTORY", "/nonexistent"), "gowa")
    auth = next(l.split("=", 1)[1].strip() for l in Path(f).read_text().splitlines() if l.startswith("APP_BASIC_AUTH="))
    return "Basic " + base64.b64encode(auth.encode()).decode()


def send_file(number, path, filename, caption):
    """A PDF by WhatsApp through GOWA's /send/file (multipart)."""
    b = uuid.uuid4().hex
    parts = [(f'--{b}\r\nContent-Disposition: form-data; name="phone"\r\n\r\n{re.sub(r"[^0-9]", "", number)}\r\n').encode(),
             (f'--{b}\r\nContent-Disposition: form-data; name="caption"\r\n\r\n{caption}\r\n').encode(),
             (f'--{b}\r\nContent-Disposition: form-data; name="file"; filename="{filename}"\r\n'
              f'Content-Type: application/pdf\r\n\r\n').encode() + Path(path).read_bytes() + b"\r\n",
             f"--{b}--\r\n".encode()]
    r = urllib.request.Request(f"{S.GOWA_URL}/send/file", method="POST", data=b"".join(parts),
                               headers={"Authorization": gowa_auth(), "Content-Type": f"multipart/form-data; boundary={b}",
                                        "X-Device-Id": "skyroster", "User-Agent": S.UA})
    try:
        with urllib.request.urlopen(r, timeout=120) as resp:
            body = json.loads(resp.read() or b"{}")
    except urllib.error.HTTPError as e:
        raise RuntimeError(f"WhatsApp file: HTTP {e.code} {e.read()[:200]!r}")
    if body.get("code") != "SUCCESS":
        raise RuntimeError(f"WhatsApp file: {str(body)[:200]}")


def same_number(a, b):
    a, b = re.sub(r"\D", "", a or ""), re.sub(r"\D", "", b or "")
    return bool(a) and bool(b) and (a == b or (len(a) >= 9 and len(b) >= 9 and a[-9:] == b[-9:]))


def who(number):
    """The person whose settings have this number with WhatsApp switched on, else None."""
    return next((p for p in people() if any(same_number(number, n) for n in p.get("whatsapp") or [])), None)


def take(p):
    """One more PDF for p today, unless over DAILY_CAP. {"day": ..., "n": {key: count}, "told": [...]}"""
    f = GRID_DIR / "requests.json"
    today = time.strftime("%Y-%m-%d")
    try:
        d = json.loads(f.read_text())
    except Exception:
        d = {}
    if d.get("day") != today:
        d = {"day": today, "n": {}, "told": []}
    n = d["n"].get(p["key"], 0)
    ok = n < DAILY_CAP
    first_refusal = not ok and p["key"] not in d["told"]
    if ok:
        d["n"][p["key"]] = n + 1
    elif first_refusal:
        d["told"].append(p["key"])
    GRID_DIR.mkdir(parents=True, exist_ok=True)
    f.write_text(json.dumps(d))
    return ok, first_refusal


def cmd_drain():
    """Each request waiting in the spool: taken out first (a crash never loops it), then answered.
    Unknown numbers and anything that isn't a request are dropped without a reply."""
    files = sorted(SPOOL.glob("*.json")) if SPOOL.is_dir() else []
    for f in files:
        try:
            req = json.loads(f.read_text())
        except Exception:
            req = None
        f.unlink(missing_ok=True)
        if not req:
            continue
        p = who(req.get("number"))
        if not p:
            print(f"grid: request from a number not in the settings - ignored")
            continue
        m = REQUEST.match(req.get("text") or "")
        if not m:
            continue
        number = req["number"]
        ok, first_refusal = take(p)
        if not ok:
            if first_refusal:
                S.send_whatsapp(number, f"Já foram enviadas {DAILY_CAP} escalas hoje. Amanhã há mais.")
            print(f"grid: {p['key']} over the daily cap")
            continue
        mo, y = MON.index(m.group(1).upper()) + 1, 2000 + int(m.group(2))
        start, end = window()
        ym = f"{y:04d}-{mo:02d}"
        if not (start[:7] <= ym <= end[:7]):
            s, e = dt.date.fromisoformat(start), dt.date.fromisoformat(end)
            S.send_whatsapp(number, f"Só há escala de {MON[s.month - 1]} {s.year % 100:02d} a {MON[e.month - 1]} {e.year % 100:02d}.")
            continue
        try:
            with tempfile.TemporaryDirectory(prefix="skyrostarr-grid-") as tmp:
                out = Path(tmp) / "escala.pdf"
                month_pdf(y, mo, p["key"], out)
                unit = GRID.get("unit", "")
                send_file(number, out, f"Escala_{MON[mo - 1]}{y % 100:02d}{'_' + unit if unit else ''}.pdf",
                          f"Escala {MONTHS[mo - 1].lower()} {y}")
            print(f"grid: {MON[mo - 1]} {y % 100:02d} sent to {p['key']}")
        except S.LoginNeeded:
            S.send_whatsapp(number, "Não foi possível ler a escala agora. Tenta mais tarde.")
            raise
        except Exception as e:
            print(f"grid: {p['key']} {MON[mo - 1]} {y % 100:02d} failed ({e!r})")
            try:
                S.send_whatsapp(number, "Não foi possível gerar a escala agora. Tenta mais tarde.")
            except Exception:
                pass


def main(argv):
    if argv[:1] == ["drain"]:
        return cmd_drain()
    valued = {i + 1 for i, a in enumerate(argv) if a in ("--person", "--out", "--html")}
    m = REQUEST.match(" ".join(a for i, a in enumerate(argv) if not a.startswith("--") and i not in valued))
    if not m:
        raise SystemExit(__doc__)
    opt = lambda k, d=None: argv[argv.index(k) + 1] if k in argv else d
    mo, y = MON.index(m.group(1).upper()) + 1, 2000 + int(m.group(2))
    framed = opt("--person", "me")
    if "--html" in argv:
        mt = refresh(force="--refresh" in argv)
        Path(opt("--html")).write_text(page_html(y, mo, framed, mt.get("refreshed"), mt.get("failed") or ())
                                       .replace("height: ROWpx", "height: 17px"))
        return
    out = opt("--out", f"escala-{MON[mo - 1].lower()}{y % 100:02d}.pdf")
    row = month_pdf(y, mo, framed, out, force="--refresh" in argv)
    print(f"{out} ({row}px rows)")


if __name__ == "__main__":
    main(sys.argv[1:])

"""SkyRostarr settings: who is synced and how, editable in the web page (web.py).

The private config (agenix) keeps what is specific to the roster system (login server,
client, API, type ids, workplace, projection days). Everything a person would want to
change - who is on, their calendar, e-mail, WhatsApp number, night view - lives here, in
SQLite in the state dir: $SKYROSTARR_STATE/settings/settings.db (root, 0700, on a
snapshotted dataset).

  apply(cfg, state_dir)   the sync: seeds the database from the config the first time, then
                          overlays its people + global settings on the config (the database wins)
  Store(path)             the web page: read, validate, save (every change logged with who)

stdlib only, like the sync.
"""
import json, re, sqlite3, time
from pathlib import Path

NIGHT_VIEWS = ("whole", "split", "after-midnight")
SINKS = ("google", "nextcloud")
# per person: what the page edits; everything else in an entry (projection_row, employee, ...) is shown, kept
PERSON_FIELDS = ("enabled", "name", "calendar", "emails", "phones", "night_view",
                 "projection_off_only", "notify_when_back", "onboard_priority")
ME_FIELDS = ("name", "phones", "night_view")
# legacy single fields (seeded from the private config), read by contacts(), replaced on the first save
LEGACY_CONTACT = ("email", "emails", "phone", "phones", "whatsapp")
# Contacts (user 2026-12-29): up to 4 e-mails, each with a switch "share" (the sync shares the Google
# calendar with it - "make changes to events" - and lists it as "gCalendar:"), and up to 2 mobiles, each with a
# switch "whatsapp" (this number gets the roster messages - its "Whatsapp:" line). Own entry: 1 mobile.
#   "emails": [{"address": "...", "share": true}], "phones": [{"number": "351...", "whatsapp": false}]
MAX_EMAILS, MAX_PHONES = 4, 2


def contacts(entry):
    """(emails, phones) as lists of dicts, also from older entries: their single "email" comes in with
    "share" OFF (user 2026-12-29: switching it on now really shares the calendar and Google e-mails
    them - each one deliberately), "whatsapp" the message number (on), "phone" shown only (off)"""
    em, ph = entry.get("emails"), entry.get("phones")
    if not (isinstance(em, list) and all(isinstance(x, dict) for x in em)):
        em = [{"address": x, "share": False} for x in em or []] if isinstance(em, list) else (
            [{"address": entry["email"], "share": False}] if entry.get("email") else [])
    if not (isinstance(ph, list) and all(isinstance(x, dict) for x in ph)):
        ph = [{"number": x, "whatsapp": False} for x in ph] if isinstance(ph, list) else []
        for n, wa in ((entry.get("whatsapp"), True), (entry.get("phone"), False)):
            if n and n not in [x["number"] for x in ph]:
                ph.append({"number": n, "whatsapp": wa})
            elif n and wa:
                next(x for x in ph if x["number"] == n)["whatsapp"] = True
    return em, ph


def set_contacts(entry, emails, phones):
    """store from form rows [(value, switch)]: blanks dropped, duplicates once (switch on if any was)"""
    def clean(rows, key, flag):
        out = []
        for v, on in rows:
            if not v:
                continue
            same = [x for x in out if x[key].lower() == v.lower()]
            if same:
                same[0][flag] = same[0][flag] or on
            else:
                out.append({key: v, flag: bool(on)})
        return out
    for k in LEGACY_CONTACT:
        entry.pop(k, None)
    em, ph = clean(emails, "address", "share"), clean(phones, "number", "whatsapp")
    if em:
        entry["emails"] = em
    if ph:
        entry["phones"] = ph


# never copied into the database: the projection days stay in the config (365 per person)
CONFIG_ONLY = ("projection",)
# top-level settings the page edits (defaults are the sync's own)
GLOBAL_FIELDS = ("night_view", "trade_mark", "hidden_types", "colors")
COLOR_KEYS = ("TS", "BHT", "holiday", "rotation", "projection")

SCHEMA = """
create table if not exists people (key text primary key, data text not null, updated integer not null);
create table if not exists globals (key text primary key, value text not null);
create table if not exists changes (id integer primary key, ts integer not null, who text, what text not null,
                                    field text not null, old text, new text);
create table if not exists meta (key text primary key, value text not null);
"""


def db_path(state_dir):
    return Path(state_dir) / "settings" / "settings.db"


class Store:
    def __init__(self, path, readonly=False):
        self.path = Path(path)
        if readonly:
            self.db = sqlite3.connect(f"file:{self.path}?mode=ro", uri=True, timeout=30)
        else:
            self.path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
            self.db = sqlite3.connect(self.path, timeout=30)
            self.db.execute("pragma journal_mode=wal")
            self.db.executescript(SCHEMA)

    def close(self):
        self.db.close()

    # ---------------------------------------------------------------- reading
    def seeded(self):
        return self.db.execute("select 1 from meta where key='seeded'").fetchone() is not None

    def people(self):
        """{"me": {...}, key: {...}, ...} in insertion order"""
        return {k: json.loads(d) for k, d in self.db.execute("select key, data from people order by rowid")}

    def globals(self):
        return {k: json.loads(v) for k, v in self.db.execute("select key, value from globals")}

    def history(self, limit=200, what=None):
        q = "select ts, who, what, field, old, new from changes"
        args = ()
        if what:
            q, args = q + " where what = ?", (what,)
        return self.db.execute(q + " order by id desc limit ?", args + (limit,)).fetchall()

    # ---------------------------------------------------------------- writing
    def seed(self, cfg):
        """first start: me + people + the editable globals from the config, once"""
        with self.db:
            if self.seeded():
                return False
            me = {k: v for k, v in (cfg.get("me") or {}).items() if k not in CONFIG_ONLY}
            self.db.execute("insert or replace into people values ('me', ?, ?)", (json.dumps(me, ensure_ascii=False), int(time.time())))
            for k, c in (cfg.get("people") or {}).items():
                c = {f: v for f, v in c.items() if f not in CONFIG_ONLY}
                self.db.execute("insert or replace into people values (?, ?, ?)", (k, json.dumps(c, ensure_ascii=False), int(time.time())))
            for k in GLOBAL_FIELDS:
                if k in cfg:
                    self.db.execute("insert or replace into globals values (?, ?)", (k, json.dumps(cfg[k], ensure_ascii=False)))
            self.db.execute("insert into meta values ('seeded', ?)", (str(int(time.time())),))
            self.db.execute("insert into changes (ts, who, what, field, old, new) values (?, 'sync', '*', 'imported from the private config', null, ?)",
                            (int(time.time()), f"{len(cfg.get('people') or {})} colleagues + me"))
        return True

    def save_person(self, key, new, who):
        """new = the full entry (validated); logs each changed field"""
        old = self.people().get(key) or {}
        with self.db:
            for f in sorted(set(old) | set(new)):
                if old.get(f) != new.get(f):
                    self.db.execute("insert into changes (ts, who, what, field, old, new) values (?, ?, ?, ?, ?, ?)",
                                    (int(time.time()), who, key, f, _txt(old.get(f)), _txt(new.get(f))))
            self.db.execute("insert or replace into people values (?, ?, ?)", (key, json.dumps(new, ensure_ascii=False), int(time.time())))

    def save_globals(self, new, who):
        old = self.globals()
        with self.db:
            for f in GLOBAL_FIELDS:
                if old.get(f) != new.get(f):
                    self.db.execute("insert into changes (ts, who, what, field, old, new) values (?, ?, '*', ?, ?, ?)",
                                    (int(time.time()), who, f, _txt(old.get(f)), _txt(new.get(f))))
                    if new.get(f) in (None, "", [], {}):
                        self.db.execute("delete from globals where key = ?", (f,))
                    else:
                        self.db.execute("insert or replace into globals values (?, ?)", (f, json.dumps(new[f], ensure_ascii=False)))


def _txt(v):
    return None if v is None else v if isinstance(v, str) else json.dumps(v, ensure_ascii=False)


# ---------------------------------------------------------------- validation (the page, before saving)
PHONE = re.compile(r"^\d{8,15}$")
EMAIL = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")


def clean_phone(s):
    """'+351 912 345 678' -> '351912345678' (country code first, digits only)"""
    return re.sub(r"[\s+().-]", "", s or "")


def validate_person(key, entry, everyone):
    """list of problems (empty = fine); entry as it would be saved"""
    errs = []
    if entry.get("night_view") and entry["night_view"] not in NIGHT_VIEWS:
        errs.append(f"night view must be one of {', '.join(NIGHT_VIEWS)}")
    em, ph = contacts(entry)
    for x in ph:
        if not PHONE.match(x["number"]):
            errs.append(f"mobile {x['number']!r}: digits only, country code first (e.g. 351...), 8-15 digits")
    for x in em:
        if not EMAIL.match(x["address"]):
            errs.append(f"e-mail {x['address']!r} doesn't look like an address")
    if len(em) > MAX_EMAILS or len(ph) > (1 if key == "me" else MAX_PHONES):
        errs.append("too many e-mails or mobiles")
    if not (entry.get("name") or "").strip():
        errs.append("name can't be empty")
    if key != "me":
        if entry.get("sink", "google") not in SINKS:
            errs.append(f"calendar type must be one of {', '.join(SINKS)}")
        cal = (entry.get("calendar") or "").strip()
        if not cal:
            errs.append("calendar name can't be empty")
        clash = [k for k, c in everyone.items() if k not in (key, "me") and (c.get("calendar") or "").strip().lower() == cal.lower()]
        if cal and clash:
            errs.append(f"calendar name {cal!r} is already {clash[0]}'s")
        if not isinstance(entry.get("onboard_priority", 100), int):
            errs.append("onboarding priority must be a whole number")
    return errs


def validate_globals(g):
    errs = []
    if g.get("night_view") and g["night_view"] not in NIGHT_VIEWS:
        errs.append(f"default night view must be one of {', '.join(NIGHT_VIEWS)}")
    for k, v in (g.get("colors") or {}).items():
        if k not in COLOR_KEYS:
            errs.append(f"unknown colour {k!r}")
        elif not re.match(r"^(#[0-9a-fA-F]{6}|[a-z]+)$", v):
            errs.append(f"colour {k}: a #rrggbb code or a CSS colour name")
    return errs


# ---------------------------------------------------------------- the sync
def apply(cfg, state_dir):
    """Overlay the database on the config, seeding it the first time. Returns where people came
    from ("database" / "config"). Projection days stay in the config, joined by key."""
    path = db_path(state_dir)
    try:
        st = Store(path)
    except (sqlite3.OperationalError, PermissionError, OSError):
        if not path.exists():
            return "config"           # e.g. a by-hand run with a state dir we can't write: plain config
        st = Store(path, readonly=True)
    try:
        if not st.seeded():
            if not (cfg.get("people") or cfg.get("me")):
                return "config"
            st.seed(cfg)
        ppl = st.people()
        g = st.globals()
    finally:
        st.close()
    me = ppl.pop("me", {})
    old_people = cfg.get("people") or {}
    cfg["me"] = {**{f: v for f, v in (cfg.get("me") or {}).items() if f in CONFIG_ONLY}, **me}
    cfg["people"] = {k: {**{f: v for f, v in (old_people.get(k) or {}).items() if f in CONFIG_ONLY}, **c} for k, c in ppl.items()}
    for k in GLOBAL_FIELDS:
        if k in g:
            cfg[k] = g[k]
        else:
            cfg.pop(k, None)
    return "database"


def export(state_dir):
    """the database as config JSON (me + people + globals), e.g. to re-encrypt into agenix as a backup"""
    st = Store(db_path(state_dir), readonly=True)
    try:
        ppl, g = st.people(), st.globals()
    finally:
        st.close()
    return {**g, "me": ppl.pop("me", {}), "people": ppl}

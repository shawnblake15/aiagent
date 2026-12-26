"""SQLite store for everything the call centre knows: agents, leads, calls, campaigns, users, do-not-call list."""
import asyncio
import datetime as dt
import hashlib
import hmac
import json
import os
import sqlite3
import threading
import time
import uuid
from collections import Counter
from itertools import islice

from . import config, phones
from .phones import key as phone_key, normalize as normalize_phone      # noqa: F401  (other files import them from here)

DEFAULT_RULES = (
    "You're calling people who showed interest in what we offer. Be warm, confident and genuinely helpful, "
    "never pushy. Respect their time: if it's a bad moment, offer to call back and ask when works better. "
    "Never invent prices, promises or facts you weren't given; say a specialist will confirm the details instead."
)
# The rules text shipped before the retention handover existed; upgraded in place if the owner never edited it.
_OLD_RULES_START = "You're calling people who showed interest in what we offer. Be warm, confident and genuinely helpful, "

DEFAULT_SETTINGS = {
    "company_name": "",
    "rules": DEFAULT_RULES,
    "interest_threshold": 70,          # score from which a call is flagged as interesting
    "transfer_ring_s": 30,             # how long the retention desk rings before the agent offers a callback
    "transfer_phone": "",              # optional: phone number to transfer to when nobody is at a desk
    "max_call_min": 10,
    "record_calls": False,
    "disclose_ai": True,               # the agent says that it is an AI assistant
    "country": "US",                   # where phone numbers without a country code are from
    "hours_enabled": True,             # real phone campaigns only dial inside this window
    "hours_start": "09:00",
    "hours_end": "19:00",
    "hours_days": [0, 1, 2, 3, 4, 5],  # Monday = 0
    "hours_local": True,               # by the clock where the lead lives, not this computer's
    "max_per_day": 3,                  # calls to one number in 24 hours, over all campaigns
}
OLD_HOURS = {"hours_start": "10:00", "hours_days": [0, 1, 2, 3, 4]}     # what these defaults were; older installs keep them

DEFAULT_AGENTS = [
    {
        "name": "Jessica", "voice": "Maya" if config.VOICE_ENGINE in ("voxcpm2", "drama3") else "Nora",
        "first_message": "Hi {lead_first_name}, it's {agent_name} with Brightside Solar. Do you have a minute?",
        "instructions": (
            "You work for Brightside Solar, which puts solar panels on people's homes. They asked for a free quote on the "
            "website. Mention that when they have a minute. Find out two things, one at a time: whether they own their home, and "
            "roughly what they pay for power each month. As soon as you know both, offer to get a solar specialist on the "
            "line who works out their quote with them. If they rent, ask whether the owner might be interested; if not, "
            "thank them and say goodbye."
        ),
        "knowledge": ("The quote is free and there is no obligation.\n"
                      "Typical customers save sixty to ninety dollars a month. That is a saving, not a price.\n"
                      "There is no price until a specialist has looked at the home and the power bill."),
    },
    {
        "name": "Marcus", "voice": "Ben" if config.VOICE_ENGINE in ("voxcpm2", "drama3") else "Owen",
        "first_message": "Hi {lead_first_name}, it's {agent_name} with Northline Insurance. Is now a good time?",
        "instructions": (
            "You work for Northline Insurance. They filled in a form about car insurance on the website, and you're calling "
            "about that; say so early on. Find out when their current policy runs out and whether they'd like a quote before "
            "then. If they would, offer to get a licensed agent on the line who can price it for them. If they don't know "
            "the date, never mind, offer the quote anyway."
        ),
        "knowledge": ("The quote is free and there is no obligation.\n"
                      "There is no price until a licensed agent knows the car and the driver."),
    },
]

STYLE = {"tempo": 1, "murmurs": 1, "breaths": True, "hesitations": "some", "room": "none"}     # how an agent talks
# Voices used to be called af_..., bf_... (women) and am_..., bm_... (men). These took over.
VOICES = {"f": "Nora", "m": "Owen"}

SCHEMA = """
CREATE TABLE IF NOT EXISTS settings(key TEXT PRIMARY KEY, value TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS agents(
  id TEXT PRIMARY KEY, name TEXT NOT NULL, voice TEXT NOT NULL DEFAULT 'Nora', speed REAL NOT NULL DEFAULT 1.0,
  first_message TEXT NOT NULL DEFAULT '', instructions TEXT NOT NULL DEFAULT '', knowledge TEXT NOT NULL DEFAULT '',
  created REAL NOT NULL);
CREATE TABLE IF NOT EXISTS leads(
  id TEXT PRIMARY KEY, name TEXT NOT NULL, phone TEXT NOT NULL DEFAULT '', email TEXT NOT NULL DEFAULT '',
  company TEXT NOT NULL DEFAULT '', notes TEXT NOT NULL DEFAULT '', list TEXT NOT NULL DEFAULT '',
  extra TEXT NOT NULL DEFAULT '{}', status TEXT NOT NULL DEFAULT 'new', score INTEGER, attempts INTEGER NOT NULL DEFAULT 0,
  practice INTEGER NOT NULL DEFAULT 0, callback_at TEXT NOT NULL DEFAULT '', last_summary TEXT NOT NULL DEFAULT '',
  last_call_id TEXT, last_call_at REAL, created REAL NOT NULL, updated REAL NOT NULL);
CREATE INDEX IF NOT EXISTS leads_phone ON leads(phone);
CREATE INDEX IF NOT EXISTS leads_status ON leads(status);
CREATE INDEX IF NOT EXISTS leads_list ON leads(list);
CREATE TABLE IF NOT EXISTS calls(
  id TEXT PRIMARY KEY, agent_id TEXT, agent_name TEXT NOT NULL DEFAULT '', lead_id TEXT, lead_name TEXT NOT NULL DEFAULT '',
  phone TEXT NOT NULL DEFAULT '', campaign_id TEXT, channel TEXT NOT NULL, started REAL NOT NULL, ended REAL,
  duration INTEGER, end_reason TEXT NOT NULL DEFAULT '', outcome TEXT NOT NULL DEFAULT 'live', summary TEXT NOT NULL DEFAULT '',
  score INTEGER, hot INTEGER NOT NULL DEFAULT 0, stage TEXT NOT NULL DEFAULT '', facts TEXT NOT NULL DEFAULT '[]',
  objections TEXT NOT NULL DEFAULT '[]', next_step TEXT NOT NULL DEFAULT '', callback_at TEXT NOT NULL DEFAULT '',
  transfer_status TEXT NOT NULL DEFAULT '', transferred_to TEXT NOT NULL DEFAULT '', disposition TEXT NOT NULL DEFAULT '',
  disposition_note TEXT NOT NULL DEFAULT '', recording TEXT NOT NULL DEFAULT '', avg_response_ms INTEGER,
  metrics TEXT NOT NULL DEFAULT '[]', transcript TEXT NOT NULL DEFAULT '[]');
CREATE INDEX IF NOT EXISTS calls_started ON calls(started DESC);
CREATE INDEX IF NOT EXISTS calls_lead ON calls(lead_id);
CREATE TABLE IF NOT EXISTS campaigns(
  id TEXT PRIMARY KEY, name TEXT NOT NULL, agent_ids TEXT NOT NULL, line TEXT NOT NULL, concurrency INTEGER NOT NULL,
  max_attempts INTEGER NOT NULL DEFAULT 2, retry_min INTEGER NOT NULL DEFAULT 60, status TEXT NOT NULL DEFAULT 'paused',
  created REAL NOT NULL, ended REAL);
CREATE TABLE IF NOT EXISTS campaign_leads(
  campaign_id TEXT NOT NULL, lead_id TEXT NOT NULL, state TEXT NOT NULL DEFAULT 'pending', attempts INTEGER NOT NULL DEFAULT 0,
  next_at REAL NOT NULL DEFAULT 0, pos INTEGER NOT NULL, PRIMARY KEY(campaign_id, lead_id));
CREATE INDEX IF NOT EXISTS cl_next ON campaign_leads(campaign_id, state, next_at, pos);
CREATE TABLE IF NOT EXISTS dnc(phone TEXT PRIMARY KEY, reason TEXT NOT NULL DEFAULT '', added REAL NOT NULL);
CREATE TABLE IF NOT EXISTS users(
  id TEXT PRIMARY KEY, name TEXT NOT NULL, username TEXT NOT NULL UNIQUE COLLATE NOCASE, role TEXT NOT NULL,
  pw TEXT NOT NULL, created REAL NOT NULL);
"""
# Columns that came later, for new and old databases alike.
COLUMNS = {
    "agents": {"style": "TEXT NOT NULL DEFAULT '{}'", "voicemail": "TEXT NOT NULL DEFAULT ''"},
    "leads": {"tz": "TEXT NOT NULL DEFAULT ''", "callback_ts": "REAL"},
    "calls": {"marks": "TEXT NOT NULL DEFAULT '[]'", "trace": """TEXT NOT NULL DEFAULT '{"step": 0.25, "c": [], "a": []}'"""},
    "campaigns": {"problem": "TEXT NOT NULL DEFAULT ''"},
    "campaign_leads": {"status0": "TEXT NOT NULL DEFAULT ''"},       # the lead's status when the campaign was made
}
INDEXES = """
CREATE INDEX IF NOT EXISTS leads_tail ON leads(substr(phone,-8));
CREATE INDEX IF NOT EXISTS leads_callback ON leads(callback_ts);
CREATE INDEX IF NOT EXISTS dnc_tail ON dnc(substr(phone,-8));
CREATE INDEX IF NOT EXISTS calls_campaign ON calls(campaign_id, outcome, ended);
CREATE INDEX IF NOT EXISTS calls_phone ON calls(phone, started);
-- For DB.stats only. A query must repeat the condition to use them, or SQLite would pick them for others that they are slow for.
CREATE INDEX IF NOT EXISTS stats_hours ON calls(channel, started, duration, agent_id, campaign_id) WHERE channel<>'';
CREATE INDEX IF NOT EXISTS stats_outcomes ON calls(channel, agent_id, outcome, started, campaign_id) WHERE channel<>'';
CREATE INDEX IF NOT EXISTS stats_talks ON calls(channel, agent_id, started, campaign_id, outcome, duration, hot, transfer_status, disposition,
  avg_response_ms) WHERE duration>0;
"""

JSON_COLS = {"extra", "facts", "objections", "metrics", "transcript", "agent_ids", "style", "marks", "trace"}
TABLES = {"agents", "leads", "calls", "campaigns", "users"}


def new_id():
    return uuid.uuid4().hex[:12]


def hash_password(pw, salt=None):
    salt = salt or os.urandom(16)
    return salt.hex() + ":" + hashlib.scrypt(pw.encode(), salt=salt, n=2 ** 14, r=8, p=1).hex()


def check_password(pw, stored):
    salt, _ = stored.split(":")
    return hmac.compare_digest(hash_password(pw, bytes.fromhex(salt)), stored)


# How calls that somebody or something picked up (duration>0) are counted, everywhere.
STEPS = ("answered", "talked", "interested", "transferred", "won")
COUNTS = """COUNT(*), SUM(outcome NOT IN ('voicemail','no_response','pending')), SUM(hot), SUM(transfer_status IN ('bridged','phone')),
    SUM(disposition='won')"""
REPLIES = "json_group_array(avg_response_ms) FILTER (WHERE avg_response_ms>0)"


def replies(ms):
    """How long callers waited for an answer: the usual time and the slow end."""
    ms = sorted(ms)
    return {"reply_p50": ms[len(ms) // 2], "reply_p95": ms[len(ms) * 95 // 100]} if ms else {"reply_p50": None, "reply_p95": None}


def parts(rows, size=100):
    """A long list in small pieces, with a pause after each that is twice as long as the work. Only one thread at a time can run Python,
    and with 15 calls the event loop needs it for every one of its hundreds of sends a second."""
    rows, t = iter(rows), time.perf_counter()
    while part := list(islice(rows, size)):
        yield part
        if len(part) == size:
            time.sleep(2 * (time.perf_counter() - t))
            t = time.perf_counter()


class DB:
    """Every thread has its own connection, and only writers take turns: a search over the whole history in a worker thread
    never keeps the event loop, and so the live calls, waiting."""

    def __init__(self, path=None):
        self.path = path or config.DB_PATH
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.lock = threading.RLock()       # for writing
        self.mine = threading.local()
        fresh = not self.con.execute("SELECT 1 FROM sqlite_master WHERE name='settings'").fetchone()
        self.con.executescript(SCHEMA)
        self._add_columns(fresh)
        if fresh:
            self._first_run()
        self._convert()
        self._recover()
        threading.Thread(target=self._tidy, daemon=True).start()

    @property
    def con(self):
        if not hasattr(self.mine, "con"):
            con = self.mine.con = sqlite3.connect(self.path, isolation_level=None)
            con.row_factory = sqlite3.Row
            con.execute("PRAGMA journal_mode=WAL")
            con.execute("PRAGMA synchronous=NORMAL")
            con.execute("PRAGMA wal_autocheckpoint=0")      # see _tidy
        return self.mine.con

    def _tidy(self):
        """Carry what was written over from the log to the database file. SQLite would do that in the middle of somebody's write, which
        is no good if the calls wait for it."""
        while True:
            time.sleep(20)
            self.con.execute("PRAGMA wal_checkpoint(PASSIVE)")

    # ------------------------------------------------------------------ plumbing
    def q(self, sql, args=()):
        return [self._row(r) for r in self.con.execute(sql, args).fetchall()]

    async def read(self, sql, args=()):
        """q in a worker thread, for everything that could take more than a few milliseconds."""
        return await asyncio.to_thread(self.q, sql, args)

    def one(self, sql, args=()):
        rows = self.q(sql, args)
        return rows[0] if rows else None

    def x(self, sql, args=()):
        with self.lock:
            return self.con.execute(sql, args).rowcount

    def many(self, sql, rows):
        """One statement for many rows, some at a time, so that live calls get to write in between."""
        n = 0
        for i, part in enumerate(parts(rows)):
            if i % 10 == 9:
                self.con.execute("PRAGMA wal_checkpoint(PASSIVE)")
            with self.lock:
                self.con.execute("BEGIN IMMEDIATE")
                try:
                    n += self.con.executemany(sql, part).rowcount
                    self.con.execute("COMMIT")
                except Exception:
                    self.con.execute("ROLLBACK")
                    raise
        return n

    @staticmethod
    def _row(r):
        d = dict(r)
        for k in JSON_COLS & d.keys():
            d[k] = json.loads(d[k]) if d[k] else None
        if "style" in d:
            d["style"] = {**STYLE, **(d["style"] or {})}
        return d

    @staticmethod
    def _enc(d):
        return {k: json.dumps(v, ensure_ascii=False) if k in JSON_COLS and not isinstance(v, str) else v for k, v in d.items()}

    def get(self, table, id_):
        assert table in TABLES
        return self.one(f"SELECT * FROM {table} WHERE id=?", (id_,)) if id_ else None

    def insert(self, table, item):
        assert table in TABLES
        item = {"id": new_id(), "created": time.time(), **item}
        if table == "agents":
            item.setdefault("voice", VOICES["f"])
        if table == "leads":
            item.setdefault("updated", item["created"])
            item.setdefault("tz", phones.zone(item.get("phone")))
        if table == "calls":
            item.pop("created")
        d = self._enc(item)
        self.x(f"INSERT INTO {table}({','.join(d)}) VALUES({','.join('?' * len(d))})", tuple(d.values()))
        return self.get(table, item["id"])

    def update(self, table, id_, fields):
        assert table in TABLES
        fields = {k: v for k, v in fields.items() if k != "id"}
        if table == "leads":
            fields["updated"] = time.time()
            if "phone" in fields:
                fields.setdefault("tz", phones.zone(fields["phone"]))
        if fields:
            d = self._enc(fields)
            self.x(f"UPDATE {table} SET {','.join(k + '=?' for k in d)} WHERE id=?", (*d.values(), id_))
        return self.get(table, id_)

    def delete(self, table, id_):
        assert table in TABLES
        return self.x(f"DELETE FROM {table} WHERE id=?", (id_,))

    # ------------------------------------------------------------------ settings
    def settings(self):
        saved = {r["key"]: json.loads(r["value"]) for r in self.con.execute("SELECT key, value FROM settings")}
        return {k: saved.get(k, v) for k, v in DEFAULT_SETTINGS.items()}

    def save_settings(self, fields):
        for k, v in fields.items():
            if k in DEFAULT_SETTINGS:
                self.x("INSERT INTO settings(key,value) VALUES(?,?) ON CONFLICT(key) DO UPDATE SET value=excluded.value",
                       (k, json.dumps(v, ensure_ascii=False)))
        return self.settings()

    # ------------------------------------------------------------------ do-not-call, doubles
    def _find(self, table, numbers):
        """{number: the same numbers as they stand in `table`} for those that are there. Looked up by the last 8 digits: thousands take
        milliseconds."""
        country, out = self.settings()["country"], {}
        for part in parts({n for n in numbers if n}):
            keys, there = {n: phones.key(n, country) for n in part}, {}
            for r in self.q(f"SELECT phone, substr(phone,-8) tail FROM {table} WHERE substr(phone,-8) IN (SELECT value FROM json_each(?))",
                            (json.dumps([k[-8:] for k in keys.values()]),)):
                there.setdefault(r["tail"], set()).add(r["phone"])
            out |= {n: same for n, k in keys.items() if (same := [p for p in there.get(k[-8:], ()) if phones.same(k, p)])}
        return out

    def blocked(self, numbers):
        """Which of these numbers are on the do-not-call list. Made for thousands at once."""
        return set(self._find("dnc", numbers))

    def is_dnc(self, phone):
        return bool(self.blocked([phone]))

    def add_dnc(self, numbers, reason=""):
        """Never call these again, one number or many. Blocks every lead that has one. Returns how many are new on the list."""
        country, now = self.settings()["country"], time.time()
        numbers = {k for part in parts([numbers] if isinstance(numbers, str) else numbers) for n in part if (k := phones.key(n, country))}
        self.con.execute("PRAGMA synchronous=FULL")        # on the disk right away: not even a power cut may lose this
        n = self.many("INSERT OR IGNORE INTO dnc(phone,reason,added) VALUES(?,?,?)", ((k, reason, now) for k in numbers))
        self.con.execute("PRAGMA synchronous=NORMAL")
        self.many("UPDATE leads SET status='do_not_call', updated=? WHERE phone=?",
                  ((now, p) for same in self._find("leads", numbers).values() for p in same))
        return n

    def remove_dnc(self, phone):
        self.many("DELETE FROM dnc WHERE phone=?", [(p,) for same in self._find("dnc", [phone]).values() for p in same])
        self.many("UPDATE leads SET status='new', updated=? WHERE phone=? AND status='do_not_call' AND practice=0",
                  [(time.time(), p) for same in self._find("leads", [phone]).values() for p in same])

    def fresh(self, rows):
        """The leads whose number we don't have yet."""
        country, have, out = self.settings()["country"], set(self._find("leads", (l["phone"] for l in rows))), []
        for part in parts(rows):
            for l in part:
                k = phones.key(l["phone"], country)
                if not k or l["phone"] not in have and k not in have:
                    out.append(l)
                    have.add(k)
        return out

    def add_leads(self, rows, list_name):
        """Save new leads, without a second copy of any number. Who is on the do-not-call list is saved as blocked."""
        fresh = self.fresh(rows)
        blocked, now = self.blocked(l["phone"] for l in fresh), time.time()
        self.many("""INSERT INTO leads(id,name,phone,email,company,notes,list,extra,status,practice,tz,created,updated)
                     VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                  ((new_id(), l["name"], l["phone"], l.get("email", ""), l.get("company", ""), l.get("notes", ""), l.get("list") or list_name,
                    json.dumps(l.get("extra") or {}, ensure_ascii=False), "do_not_call" if l["phone"] in blocked else "new",
                    l.get("practice", 0), l.get("tz") or phones.zone(l["phone"]), now, now) for l in fresh))
        return {"added": len(fresh), "duplicates": len(rows) - len(fresh), "blocked": len(blocked)}

    # ------------------------------------------------------------------ numbers for the dashboard
    def today(self):
        """What happened since midnight, by this computer's clock."""
        midnight = dt.datetime.combine(dt.date.today(), dt.time())
        since = "channel<>'' AND channel IN ('phone','practice') AND started>=?"
        dialed, = self.con.execute(f"SELECT COUNT(*) FROM calls WHERE {since}", (midnight.timestamp(),)).fetchone()
        *counts, missed, ms = self.con.execute(f"""SELECT {COUNTS}, SUM(transfer_status='missed'), {REPLIES} FROM calls
            WHERE duration>0 AND {since}""", (midnight.timestamp(),)).fetchone()
        due, = self.con.execute("""SELECT COUNT(*) FROM leads WHERE callback_ts<? AND status NOT IN
            ('do_not_call','won','lost','not_interested','wrong_number')""", ((midnight + dt.timedelta(days=1)).timestamp(),)).fetchone()
        return {"dialed": dialed, **{k: n or 0 for k, n in zip(STEPS, counts)}, "missed": missed or 0, "callbacks_due": due,
                **replies(json.loads(ms))}

    def stats(self, days=30, agent="", campaign="", practice=False):
        """Everything on the Results page, for the last `days` days including today. Call it in a thread: 100,000 calls take a moment."""
        first = dt.date.today() - dt.timedelta(days=days - 1)
        dates = [first + dt.timedelta(days=i) for i in range(days + 1)]
        ticks = [dt.datetime.combine(d, dt.time(h)).timestamp() for d in dates for h in range(24)][:days * 24 + 1]
        camp = self.get("campaigns", campaign)
        where, args = "channel<>'' AND channel=?", [camp["line"] if camp else "practice" if practice else "phone"]
        for col, v in (("agent_id", agent), ("campaign_id", campaign)):
            if v:
                where, args = f"{where} AND {col}=?", args + [v]

        def each(step, what, where, *args):
            """`what` for every hour (step 1) or day (24). Looking each one up in an index is 20 times faster than grouping the calls."""
            spans = json.dumps(list(zip(ticks[::step], ticks[step::step])))
            return json.loads(self.con.execute(f"""SELECT json_group_array(json(n)) FROM (SELECT (SELECT json_array({what}) FROM calls
                WHERE {where} AND started>=t.value->>0 AND started<t.value->>1) n FROM json_each(?) t)""", (*args, spans)).fetchone()[0])

        by_day, waits, week = [dict.fromkeys(("dialed", *STEPS), 0) for _ in range(days)], [[] for _ in range(days)], {}
        for i, (dialed, answered) in enumerate(each(1, "COUNT(*), SUM(duration>0)", where, *args)):
            if dialed:
                day = i // 24
                by_day[day]["dialed"] += dialed
                hour = week.setdefault((dates[day].weekday(), i % 24), {"dialed": 0, "answered": 0})
                hour["dialed"] += dialed
                hour["answered"] += answered or 0
        outcomes, agents = Counter(), {}
        for id_, outcome, n in self.con.execute(f"SELECT agent_id, outcome, COUNT(*) FROM calls WHERE {where} AND started>=? GROUP BY 1, 2",
                                                (*args, ticks[0])):
            outcomes[outcome] += n
            agents.setdefault(id_, dict.fromkeys(("calls", "seconds", *STEPS), 0))["calls"] += n
        rows = []
        for id_, a in agents.items():
            mine = []
            talks = each(24, f"SUM(duration), {REPLIES}, {COUNTS}", f"{where} AND duration>0 AND agent_id IS ?", *args, id_)
            for day, wait, (seconds, ms, *counts) in zip(by_day, waits, talks):
                if seconds:
                    a["seconds"] += seconds
                    for k, n in zip(STEPS, counts):
                        a[k] += n
                        day[k] += n
                    wait += ms
                    mine += ms
            who = self.get("agents", id_) or self.one(f"SELECT agent_name name FROM calls WHERE {where} AND agent_id IS ? LIMIT 1", (*args, id_))
            rows.append({"id": id_, "name": who["name"], "talk_min": round(a["seconds"] / 60), "reply_p50": replies(mine)["reply_p50"],
                         **{k: a[k] for k in ("calls", "talked", "interested", "transferred", "won")}})
        return {"days": [{"day": str(d), **n, **replies(ms)} for d, n, ms in zip(dates, by_day, waits)],
                "hours": [{"weekday": d, "hour": h, **n} for (d, h), n in sorted(week.items())],
                "funnel": {k: sum(day[k] for day in by_day) for k in ("dialed", *STEPS)},
                "outcomes": {o: n for o, n in outcomes.most_common() if o not in ("live", "pending")},
                "agents": sorted(rows, key=lambda r: -r["calls"])}

    # ------------------------------------------------------------------ first run / restart
    def _first_run(self):
        """Create the starting data, bringing over what the earlier JSON-file version had saved."""
        if config.VOICE_TEST:
            for name, opening, manner in (
                ("Maya", "Hey, I'm Maya, your AI assistant. How's your day going?", "Warm and curious, with a playful streak."),
                ("Ben", "Hey, it's Ben, your AI assistant. What's on your mind?", "Relaxed, with a dry sense of humor."),
            ):
                self.insert("agents", {"name": name, "voice": name, "first_message": opening, "instructions": manner})
            return

        def old(name):
            p = config.DATA_DIR / f"{name}.json"
            try:
                return json.loads(p.read_text(encoding="utf-8")) if p.exists() else {}
            except ValueError:
                return {}
        rules = old("settings").get("global_instructions", "")
        if rules and not rules.startswith(_OLD_RULES_START):
            self.save_settings({"rules": rules})
        agents = list(old("agents").values())
        defaults = {a["name"]: a for a in DEFAULT_AGENTS}
        for a in agents or DEFAULT_AGENTS:
            a = {k: a[k] for k in ("id", "name", "voice", "first_message", "instructions", "knowledge", "created") if k in a}
            if a["name"] in defaults and a.get("instructions", "").startswith("You work for ") and "book a" in a["instructions"]:
                a.update(instructions=defaults[a["name"]]["instructions"], knowledge=defaults[a["name"]]["knowledge"])
            self.insert("agents", a)
        for l in old("leads").values():
            self.insert("leads", {"id": l["id"], "name": l.get("name", ""), "phone": phone_key(l.get("phone")),
                                  "notes": l.get("notes", ""), "list": "Imported", "status": l.get("status", "new"),
                                  "last_summary": l.get("last_summary", ""), "created": l.get("created", time.time())})
        for c in old("calls").values():
            hot = c.get("outcome") in ("interested", "appointment_booked")
            self.insert("calls", {k: c[k] for k in ("id", "agent_id", "agent_name", "lead_id", "lead_name", "channel", "started",
                                                    "ended", "duration", "end_reason", "outcome", "summary", "metrics",
                                                    "transcript", "avg_response_ms") if k in c} | {"hot": int(hot)})

    def _add_columns(self, fresh):
        for table, columns in COLUMNS.items():
            have = {r["name"] for r in self.q(f"PRAGMA table_info({table})")}
            for name, kind in columns.items():
                if name not in have:
                    self.x(f"ALTER TABLE {table} ADD COLUMN {name} {kind}")
                    if name == "style" and not fresh:       # a database from before this version: keep the hours it was running with
                        self.many("INSERT OR IGNORE INTO settings(key,value) VALUES(?,?)", [(k, json.dumps(v)) for k, v in OLD_HOURS.items()])
        self.con.executescript(INDEXES)

    def _convert(self):
        """Voices and phone numbers from earlier versions. Finds nothing to do the next time."""
        for a in self.q("SELECT id, voice FROM agents WHERE voice GLOB '[ab][fm]_*'"):
            self.update("agents", a["id"], {"voice": VOICES[a["voice"][1]]})
        # Numbers used to be stored as they were typed. One that can't be read for certain stays that way.
        country = self.settings()["country"]
        for table in ("leads", "calls"):
            old = [r["phone"] for r in self.q(f"SELECT DISTINCT phone FROM {table} WHERE phone<>'' AND phone NOT LIKE '+%'")]
            self.many(f"UPDATE {table} SET phone=? WHERE phone=?", [(n, p) for p in old if (n := phones.normalize(p, country))])
        for r in self.q("SELECT phone FROM dnc WHERE phone NOT LIKE '+%'"):
            # This list was kept without the +. 6592234567 may be +65 9223 4567 or +1 659 223 4567: left as it is, it blocks both.
            read = {phones.normalize(r["phone"], country), phones.parse("+" + r["phone"], None)} - {""}
            if len(read) == 1:
                self.x("UPDATE OR REPLACE dnc SET phone=? WHERE phone=?", (*read, r["phone"]))
        new = self.q("SELECT DISTINCT phone FROM leads WHERE tz='' AND phone LIKE '+%'")
        self.many("UPDATE leads SET tz=? WHERE phone=?", [(z, r["phone"]) for r in new if (z := phones.zone(r["phone"]))])

    def _recover(self):
        """Calls can't survive a restart. If anything was said, the call keeps its lead and waits as 'pending' for its summary, which
        CallCenter.finish_open_calls writes: nobody who just said no is called again. The other dials count as if they had never been
        made, and campaigns wait to be resumed by hand."""
        length = "COALESCE((SELECT MAX(value->>'t') FROM json_each(transcript)), 0)"
        self.x(f"""UPDATE calls SET ended=started+{length}, duration=ROUND({length}), end_reason='app restarted', outcome='pending'
                   WHERE outcome='live'""")
        self.x("""UPDATE calls SET outcome='no_response', summary='The app was restarted before anybody spoke.'
                  WHERE outcome='pending' AND end_reason='app restarted' AND marks='[]'
                  AND NOT EXISTS (SELECT 1 FROM json_each(transcript) WHERE value->>'role'='user')""")
        self.x("""UPDATE leads SET attempts=MAX(attempts-(status='calling'),0), status=COALESCE((SELECT NULLIF(status0,'') FROM campaign_leads
                  WHERE lead_id=leads.id AND state='calling'), IIF(callback_ts IS NULL,'new','callback')) WHERE status IN ('calling','queued')
                  AND id NOT IN (SELECT lead_id FROM calls WHERE outcome='pending' AND lead_id IS NOT NULL)""")
        self.x("""UPDATE campaign_leads SET state='pending', attempts=MAX(attempts-1,0) WHERE state='calling'
                  AND NOT EXISTS (SELECT 1 FROM calls c WHERE c.outcome='pending' AND c.campaign_id=campaign_leads.campaign_id
                  AND c.lead_id=campaign_leads.lead_id)""")
        self.x("UPDATE campaigns SET status='paused', problem='The app was restarted. Press Resume to carry on.' WHERE status='running'")

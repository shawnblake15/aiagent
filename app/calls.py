"""Runs the floor: live calls and their lines, live scoring, the handover to a person, wrap-up, and campaigns.

What the dashboards see of a call is in Live.snapshot. Its parts change in many places, so nobody has to announce them: ten
times a second CallCenter._tick compares every call with what the dashboards know and sends the difference.
"""
import asyncio
import contextlib
import datetime as dt
import json
import math
import re
import subprocess
import time
from collections import deque
from zoneinfo import ZoneInfo

from . import config, phones
from .db import new_id
from .coach import answer_to_offer, offered, wants_person
from .llm import LIVE_PROMPT, LIVE_SCHEMA, NOTE_PROMPT, NOTE_SCHEMA, SUMMARY_PROMPT, SUMMARY_SCHEMA, transcript_text
from .pipeline import CallSession, wants_no_calls
from .practice import PracticeCustomer
from .telephony import BadNumber, provider

LEAD_STATUS = {"no_response": "no_answer", "other": "contacted"}   # call outcome -> lead status, where they differ
RETRY = {"no_answer", "busy", "failed", "voicemail", "no_response"}
NOT_DIALABLE = {"do_not_call", "won", "wrong_number", "invalid_number"}
SETTLED = {"transferred", "interested", "callback", "not_interested", "lost"}      # what else happened to a lead: the campaign leaves it alone
NOBODY_THERE = {"voicemail", "no_response"}
AGREED = 85                    # the least somebody scores who asked for a specialist
ANALYSIS_GAP_S = 5             # a call is scored at most this often,
LAST_WORDS = 2600              # by this many letters from its end: reading more would slow down everybody's answers
NO_WORD_S = 75                 # by now the provider should have told us how a dial ended
OUTAGE_S = 60                  # what calls can't do without is missing for this long: the campaign pauses itself
REFUSED, LOST = 5, 3           # as it does after this many dials in a row that were refused, or that we never heard of again
DAY = 86400

# What the dashboard shows of a lead during a call, and what it gets where there is nothing.
LEAD_PART = {"company": "", "email": "", "notes": "", "last_summary": "", "extra": {}, "list": "", "attempts": 0, "callback_at": ""}

# What a session flags, as a mark on the call: that is also how it survives a restart.
FLAG_MARKS = {"voicemail": ("voicemail", "An answering machine picked up"), "message_left": ("voicemail", "The agent left its message"),
              "dead_number": ("trouble", "A recording said that this number is not in service"),
              "trouble": ("trouble", "They have trouble hearing each other"), "do_not_call": ("refused", "Asked not to be called again")}

# What the agent says around a handover, and what only the agent hears.
GETTING_THEM = "You know what, let me get one of our specialists on the line for you. Stay with me for a second."
NOBODY_FREE = "I'm sorry, all of our specialists are with other customers right now. What day and time would suit you for a call back?"
NOBODY_FREE_NOTE = ("No specialist is available. Don't offer to connect them again. Agree on a day and time for a specialist to call them back, "
                    "then wrap up.")
CALLED_OFF = "Sorry, that's taking longer than I thought. What else would you like to know in the meantime?"
CALLED_OFF_NOTE = "Your team stopped the handover. Carry on yourself, and don't offer it again unless they ask for it."
STAYS_NOTE = "They decided not to talk to a specialist now. Carry on, and offer a call back if it fits."
LOST_THEM = "Sorry, it looks like we just lost my colleague. When would be a good time for them to call you back?"
SAME_AGENT = "Sorry about that, I'm back with you. Where were we?"
MY_TURN = "Okay, it's me again. So, is there anything else you'd like to know?"
CLOSING = "I'm so sorry, I have to go now. We'll call you back. Take care, bye!"


def loudness(rms):
    """0 to 100 the way ears judge it: -55 dB is silence, -12 dB is loud speech."""
    return round(max(0, min(100, (20 * math.log10(rms + 1e-9) + 55) / 43 * 100)))


def share(values, part):
    """The value that this part of the sorted ones doesn't exceed: .5 gives the median."""
    return values[int((len(values) - 1) * part)] if values else None


def spoken_name(name):
    """How the agent introduces a person: by first name, but nobody is called Owner."""
    return "my colleague" if name.lower() in ("owner", "admin", "supervisor") else name.split()[0]


def next_open(settings, tz, now):
    """When calls to this time zone are next allowed: `now` if they are already, None if never. Hours like 18:00 to 03:00 end on
    the next day, and that part still belongs to the day before. The same start and end mean all day."""
    if not settings["hours_enabled"]:
        return now
    zone = ZoneInfo(tz) if tz and settings["hours_local"] else None          # None: this computer's clock
    start, end = dt.time.fromisoformat(settings["hours_start"]), dt.time.fromisoformat(settings["hours_end"])
    today = dt.datetime.fromtimestamp(now, zone).date()
    for d in (today + dt.timedelta(days=i) for i in range(-1, 8)):
        if d.weekday() in settings["hours_days"]:
            last = d + dt.timedelta(days=start >= end)
            if now < dt.datetime.combine(last, end, zone).timestamp():
                return max(now, dt.datetime.combine(d, start, zone).timestamp())
    return None


def agreed_time(iso, zone, when=""):
    """The moment a call back was agreed for. None if there is no exact one, or if it can't be right."""
    try:
        local = dt.datetime.strptime(iso, "%Y-%m-%dT%H:%M").replace(tzinfo=zone)
        t = local.timestamp()
    except (ValueError, OSError):
        return None
    # Preserve the words for review, but don't schedule a generated date that contradicts them.
    days = re.findall(r"\b(?:monday|tuesday|wednesday|thursday|friday|saturday|sunday)\b", when.lower())
    if days and local.strftime("%A").lower() not in days:
        return None
    return t if time.time() < t < time.time() + 90 * DAY else None


def read_gpu():
    """How the graphics card is doing, or None if there is no such card."""
    try:
        out = subprocess.run(["nvidia-smi", "--query-gpu=name,memory.used,memory.total,temperature.gpu", "--format=csv,noheader,nounits"],
                             capture_output=True, text=True, timeout=8, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0)).stdout
        name, used, total, temp = out.splitlines()[0].split(", ")
        return {"name": name, "used_mb": int(used), "total_mb": int(total), "temp_c": round(float(temp))}
    except (OSError, ValueError, IndexError, subprocess.SubprocessError):
        return None


class Client:
    """One dashboard connection. Events are queued so a slow browser never holds up a call."""

    def __init__(self, ws, user):
        self.id = new_id()
        self.ws, self.user = ws, user
        self.desk_name = user["name"]
        self.available = False         # ready to take handovers
        self.call_id = None            # the call they are on
        self.q = asyncio.Queue(maxsize=2000)
        self.task = asyncio.create_task(self._pump())

    def send(self, data):
        if data["type"] == "levels" and self.q.qsize() > 50:
            return                     # it can't keep up; what matters goes first
        try:
            self.q.put_nowait(json.dumps(data, ensure_ascii=False))
        except asyncio.QueueFull:
            self.task.cancel()         # hopelessly behind

    async def _pump(self):
        try:
            while True:
                await self.ws.send_text(await self.q.get())
        except Exception:
            pass
        finally:                       # a page whose connection closes connects again and reloads
            with contextlib.suppress(Exception):
                await self.ws.close()


class Live:
    """A call in progress, and what the dashboards show of it."""

    def __init__(self, rec, lead, slot, tx, session, threshold):
        self.rec, self.lead, self.slot, self.tx, self.session = rec, lead, slot, tx, session
        self.threshold = threshold     # the score from which a call is interesting
        self.score, self.trend, self.stage, self.note, self.hot, self.upset = None, 0, "opening", "", False, False
        self.facts = []                # what they have said about themselves
        self.scores = deque(maxlen=3)
        self.marked_score = self.noted_score = None            # what the timeline knows, and what it has words for
        self.agreed = False            # they asked for a specialist, or said yes to one
        self.said_at = None            # when the customer said something that isn't scored yet
        self.scored_at, self.moved = 0.0, False
        self.unread, self.noted_at = False, time.monotonic() - 2 * ANALYSIS_GAP_S    # the note is about what was said before that
        self.transfer = None           # {status, since, to, by}, and while it rings: only, declined, ring_s
        self.hold = None               # the agent keeping them company meanwhile
        self.desk = None               # (Client, DeskTransport, role, since) while a person is on the call
        self.needs = None              # why a person should look at this call
        self.ears = {}                 # who is listening in: where the sound goes -> their name
        self.marks = []
        self.flags = set()             # what the session had flagged when we last looked
        self.levels = deque(maxlen=900)                        # (customer, us) ten times a second, for a page that opens
        self.trace = {"step": 0.25, "c": [], "a": []}          # the whole call, saved with it
        self.end_reason = ""           # set when a person ends the call
        self.over_since = None
        self.outbox = asyncio.Queue()
        self.shown = self.changing()   # what the dashboards know

    def hear(self, *rms):
        """Remember how loud the last tenth of a second was. Returns [customer, us]."""
        now = [loudness(x) for x in rms]
        self.levels.append(now)
        i = max(0, int((time.time() - self.rec["started"]) / 0.25))
        for row, v in zip((self.trace["c"], self.trace["a"]), now):
            row.extend([0] * (i + 1 - len(row)))
            row[i] = max(row[i], v)
        return now

    def _why_look(self):
        """The first reason that fits, as (why, text, level)."""
        s, t = self.session, self.transfer or {"status": None}
        high = (self.score or 0) >= self.threshold
        slow = len(s.metrics) > 1 and all(m["total_ms"] > 3000 for m in s.metrics[-2:])
        if self.desk or t["status"] in ("connecting", "bridged"):
            return None
        if t["status"] == "ringing":
            return "ringing", f"Ringing {t['to'] or 'the desk'}", 2
        if t["status"] == "missed":
            return "missed", f"{t['by']} was cut off" if t["by"] else "Nobody picked up", 2
        if self.agreed or high and self.stage == "ready_for_specialist":
            return "ready", "Ready for a specialist", 2
        if self.upset:
            return "upset", "Sounds upset", 2
        if slow or "trouble" in s.flags:
            return "trouble", "Line trouble", 1
        return ("interested", "Interested", 1) if high else None

    def changing(self):
        """Everything about a call that changes while it runs and has no event of its own."""
        s, look = self.session, self._why_look()
        if look:
            since = self.needs["since"] if self.needs and self.needs["why"] == look[0] else time.time()
            self.needs = {"why": look[0], "text": look[1], "since": since, "level": look[2]}
        else:
            self.needs = None
        return {"mode": s.mode, "person": self.desk[0].desk_name if self.desk else "", "person_role": self.desk[2] if self.desk else "",
                "score": self.score, "trend": self.trend, "stage": self.stage, "note": self.note, "facts": self.facts, "hot": self.hot,
                "needs": self.needs, "reply_ms": s.metrics[-1]["total_ms"] if s.metrics else None,
                "listeners": list(dict.fromkeys(self.ears.values())),          # somebody may listen in two windows
                "transfer": {k: self.transfer[k] for k in ("status", "since", "to", "by")} if self.transfer else None}

    def snapshot(self, full=False):
        """Live of api.md, or LiveFull."""
        r, s = self.rec, self.session
        d = {k: r[k] for k in ("id", "agent_id", "agent_name", "lead_id", "lead_name", "phone", "channel", "campaign_id", "started")}
        d.update(self.changing(), phone_text=phones.text(r["phone"]), line=self.slot + 1, state=s.state or "connecting",
                 last_line=s.transcript[-1] if s.transcript else None)
        if full:
            c, a = [list(x) for x in zip(*self.levels)] or ([], [])
            d.update(transcript=s.transcript, marks=self.marks, trace={"step": 0.1, "c": c, "a": a},
                     lead={k: self.lead.get(k) or empty for k, empty in LEAD_PART.items()})
        return d


class CallCenter:
    def __init__(self, db, llm, services):
        self.db, self.llm, self.services = db, llm, services
        self.ears = self.voice = None  # loaded while the dashboard is already open
        self.live = {}                 # call_id -> Live
        self.pending = {}              # call_id -> a dial that is still ringing
        self.wrapping = {}             # call_id -> the record of a finished call whose summary isn't written yet
        self.clients = set()
        self.tasks, self.loops = set(), []
        self.closing = False
        self.one_summary = asyncio.Lock()
        self.replies = deque(maxlen=200)                       # how long the last answers took
        self.gpu = None
        self.news, self.today_at = {"today"}, 0.0              # which numbers are out of date on the dashboards
        self.refused, self.lost = [], []                       # dials in a row that went wrong on our side
        self.turn = 0                  # which agent makes the next call
        self.look_at = self.check_at = 0.0
        self.trouble_since = None      # calls would go wrong since then
        self.opens_at = None           # the campaign waits for calling hours until then
        self.shown_campaign = None     # its id
        self.paused_for = ""           # why it has just paused itself, until the dashboards know

    # ------------------------------------------------------------------ what runs all the time
    def spawn(self, coro):
        t = asyncio.create_task(coro)
        self.tasks.add(t)

        def done(t):
            self.tasks.discard(t)
            if not t.cancelled() and t.exception():
                print(f"[calls] background task failed: {t.exception()!r}", flush=True)
        t.add_done_callback(done)
        return t

    def start(self):
        for step in ((0.1, self._tick), (0.3, self._score_next, 2), (0.5, self._note_next, 2), (0.4, self._campaign_step), (1, self._second),
                              (5, self._tell_health), (10, self._look_at_gpu)):
            self.loops.append(self.spawn(self._every(*step)))

    async def _every(self, seconds, step, rest=0):
        """An error in one round must not end the rounds after it. `rest`: what keeps the graphics card busy pauses this many times as long."""
        due = began = time.monotonic()
        while True:
            now = time.monotonic()
            due = max(due + seconds, now + rest * (now - began))
            await asyncio.sleep(due - now)
            began = time.monotonic()
            try:
                await step()
            except Exception as e:
                print(f"[calls] {step.__name__}: {e!r}", flush=True)
                await asyncio.sleep(1)

    async def _tick(self):
        """Ten times a second: how loud everybody is, desks that can't pick up any more, and what changed on each call."""
        if not self.live:
            return
        threshold, loud = self.db.settings()["interest_threshold"], {}
        for call_id, live in list(self.live.items()):
            live.threshold = threshold
            loud[call_id] = live.hear(*live.session.take_levels())
            self._check_ring(live)
            self._refresh(live)
            if live.session.ended:     # its line is freed by on_end; should that never come, we do it
                live.over_since = live.over_since or time.monotonic()
                if time.monotonic() - live.over_since > 20:
                    await self.on_end(live.session)
        for c in list(self.clients):
            if mine := {i: v for i, v in loud.items() if i in self.live and self.sees(c, self.live[i])}:
                c.send({"type": "levels", "calls": mine})

    async def _second(self):
        """Once a second: dials that nobody has told us about, and the numbers that changed."""
        now = time.time()
        for call_id, info in list(self.pending.items()):
            if now - info["t"] > NO_WORD_S:
                self.spawn(self._stop_ringing(info))
                self.not_answered(call_id, "lost")
        news, self.news = self.news, set()
        if "today" in news or now - self.today_at > 60:        # at midnight it starts again
            self.today_at = now
            self.broadcast({"type": "today", "today": await asyncio.to_thread(self.today)})
        if "campaign" in news:
            camp = await asyncio.to_thread(self.current_campaign)
            if self.shown_campaign and self.shown_campaign != (camp or {}).get("id"):      # finished, stopped or deleted: show that once
                last = self.db.get("campaigns", self.shown_campaign)
                self.broadcast({"type": "campaign", "campaign": last and await asyncio.to_thread(self.campaign_stats, last)})
            if camp:
                error, self.paused_for = self.paused_for, ""
                self.broadcast({"type": "campaign", "campaign": camp, **({"error": error} if error else {})})
            self.shown_campaign = camp and camp["id"]

    async def finish_open_calls(self):
        """Write up the calls that the last run of the app left open, whether it crashed or was closed."""
        calls = [r for r in self.db.q("SELECT id, lead_id, phone, channel, transfer_status FROM calls WHERE outcome='pending'")
                 if r["id"] not in self.wrapping]
        for r in calls:
            self.wrapping[r["id"]] = r
            if r["transfer_status"] in ("ringing", "connecting"):
                self.db.update("calls", r["id"], {"transfer_status": "missed", "transferred_to": ""})
        if calls:
            await asyncio.wait([self.spawn(self._wrap_up(r["id"])) for r in calls])

    async def stop(self, hurry=False):
        """Closing the app: phones stop ringing, the agents say goodbye, and the last summaries get a few seconds. What isn't written
        by then is written at the next start. `hurry`: the window was closed, and Windows gives us 5 s for everything."""
        self.closing = True
        for t in self.loops:
            t.cancel()
        jobs = [self._cancel(c) for c in list(self.pending)] + [self._say_goodbye(l, 2.5 if hurry else 10) for l in list(self.live.values())]
        if jobs:
            await asyncio.wait([self.spawn(j) for j in jobs], timeout=3.5 if hurry else 14)
        until = time.monotonic() + (0.5 if hurry else 6)
        while (self.live or self.wrapping) and time.monotonic() < until:      # one that has just hung up may still be telling us why
            await asyncio.sleep(0.05)
        for t in self.tasks - {asyncio.current_task()}:
            t.cancel()

    async def _say_goodbye(self, live, limit):
        s = live.session
        if s.mode in ("ai", "holding") and live.rec["channel"] != "practice":
            with contextlib.suppress(TimeoutError):
                async with asyncio.timeout(limit):             # first it finishes its sentence
                    await s.say(CLOSING)
                    await self._heard(s)
        if not s.ended:
            live.end_reason = "The app was closed"
            await s.hang_up(live.end_reason)

    @staticmethod
    async def _heard(session):
        """Wait until the customer has heard what the agent was given to say."""
        await asyncio.sleep(0.2)
        until = time.monotonic() + 10
        while session.state == "speaking" and not session.ended and time.monotonic() < until:
            await asyncio.sleep(0.05)

    # ------------------------------------------------------------------ dashboards
    def sees(self, client, live):
        """Admins see every call. Specialists see the one they are on, and those that ring for them."""
        return client.user["role"] == "admin" or client.call_id == live.rec["id"] or self._rings_for(live, client.user)

    @staticmethod
    def _rings_for(live, user):
        t = live.transfer
        return bool(t and t["status"] == "ringing" and t["only"] in (None, user["id"]))

    def ringing(self, user):
        """The calls this user could pick up now."""
        return [l.snapshot(True) for l in self.live.values()
                if self._rings_for(l, user) or user["role"] == "admin" and l.transfer and l.transfer["status"] == "ringing"]

    def broadcast(self, data, call_id=None):
        """Tell every dashboard that may know: specialists hear of the desks, of handovers, and of the calls they see."""
        live, t = self.live.get(call_id), data["type"]
        if t in ("call_ended", "call_summary", "dial_ended", "leads") or t.startswith("transfer_"):
            self.news.add("today")
        for c in list(self.clients):
            if c.user["role"] == "admin" or t == "desks" or t.startswith("transfer_") or live and self.sees(c, live) \
                    or t == "call_summary" and data["call"]["transferred_to"] == c.desk_name:
                c.send(data)

    def mark(self, live, kind, text, value=None):
        """Something worth seeing on the call's timeline."""
        m = {"t": round(time.time() - live.rec["started"], 1), "kind": kind, "text": text, **({"value": value} if value is not None else {})}
        live.marks.append(m)
        self.db.update("calls", live.rec["id"], {"marks": live.marks})
        self.broadcast({"type": "mark", "call_id": live.rec["id"], "mark": m}, live.rec["id"])

    def _refresh(self, live):
        """Tell the dashboards what is different about this call."""
        for flag in sorted(live.session.flags - live.flags, reverse=True):       # the voicemail comes before the message left on it
            if flag in FLAG_MARKS:
                self.mark(live, *FLAG_MARKS[flag])
        live.flags = set(live.session.flags)
        now = live.changing()
        if changed := {k: v for k, v in now.items() if v != live.shown[k]}:
            live.shown = now
            self.broadcast({"type": "live", "call_id": live.rec["id"], **changed}, live.rec["id"])

    def desks(self):
        return [{"id": c.id, "name": c.desk_name, "available": c.available, "on_call": c.call_id, "role": c.user["role"]}
                for c in self.clients if c.available or c.call_id]

    def desks_changed(self):
        self._follow()
        self.broadcast({"type": "desks", "desks": self.desks()})

    def _follow(self):
        """A page that lost its connection during a call comes back with a new one. The call stays with the person, not with the window."""
        for live in self.live.values():
            if live.desk and live.desk[0] not in self.clients:
                old = live.desk[0]
                if new := next((c for c in self.clients if c.user["id"] == old.user["id"] and not c.call_id), None):
                    live.desk, new.call_id, new.desk_name = (new, *live.desk[1:]), live.rec["id"], old.desk_name

    def call_of(self, user):
        """The call this person has taken."""
        return [l.snapshot(True) for l in self.live.values() if l.desk and l.desk[0].user["id"] == user["id"]]

    def dialing(self):
        return [self._dial(call_id, info) for call_id, info in self.pending.items()]

    @staticmethod
    def _dial(call_id, info):
        lead, agent = info["lead"], info["agent"]
        return {"call_id": call_id, "agent_id": agent["id"], "agent_name": agent["name"], "lead_id": lead["id"], "lead_name": lead["name"],
                "phone_text": phones.text(lead["phone"]), "campaign_id": info["campaign_id"], "since": info["t"]}

    def today(self):
        return self.db.today()

    def health(self):
        ms = {k: sorted(m[k] for m in self.replies) for k in ("total_ms", "turn_ms", "llm_ms", "tts_ms")}
        return {"ready": self.ready, "services": self.services.status(), "voice": "clear" if self.voice and not self.voice.natural else "natural",
                "recognition": config.STT_LABELS[config.STT_ENGINE], "hearing": bool(self.ears),
                "voice_engine": config.VOICE_ENGINE, "voice_fallbacks": getattr(self.voice, "fell_back", 0),
                "gpu": self.gpu, "lines": {"max": config.MAX_CALLS, "live": len(self.live), "dialing": len(self.pending)},
                "replies": {"n": len(self.replies), "p50": share(ms["total_ms"], .5), "p95": share(ms["total_ms"], .95),
                            "listen": share(ms["turn_ms"], .5), "think": share(ms["llm_ms"], .5), "speak": share(ms["tts_ms"], .5)}}

    def health_changed(self):
        self.broadcast({"type": "health", "health": self.health()})

    async def _tell_health(self):
        self.health_changed()

    async def _look_at_gpu(self):
        self.gpu = await asyncio.to_thread(read_gpu)

    @property
    def model_up(self):
        return any(s["name"] == "brain" and s["up"] for s in self.services.status())

    @property
    def ready(self):
        return (bool(self.ears and self.voice) and self.model_up
                and (config.VOICE_ENGINE != "drama3" or self.voice.natural))

    def free_lines(self):
        return config.MAX_CALLS - len(self.live) - len(self.pending)

    # ------------------------------------------------------------------ a call from start to end
    async def begin(self, call_id, agent, lead, tx, channel, campaign_id=None):
        """Somebody picked up. Every call has a line, which is also its slot in the language model."""
        lead, settings, now, used = lead or {}, self.db.settings(), time.time(), {l.slot for l in self.live.values()}
        try:
            if self.closing or self.free_lines() <= 0:         # a phone that is still ringing has its line already
                raise RuntimeError("The app is closing" if self.closing else "All lines are busy")
            slot = next(i for i in range(config.MAX_CALLS) if i not in used)
            session = CallSession(self.ears, self.voice, self.llm, agent, settings, lead, tx, self, slot=slot, phone=channel == "phone",
                                  recording=config.RECORDINGS_DIR / f"{call_id}.mp3" if settings["record_calls"] else None,
                                  desk=any(c.available for c in self.clients) or bool(self._backup_phone(channel)))
        except Exception as e:
            if lead.get("id"):
                self._no_call(call_id, {"lead": lead, "agent": agent, "line": channel, "campaign_id": campaign_id, "t": now}, "failed",
                              f"The call could not be started: {e}")
            raise
        session.call_id = call_id
        rec = self.db.insert("calls", {
            "id": call_id, "agent_id": agent["id"], "agent_name": agent["name"], "lead_id": lead.get("id"),
            "lead_name": lead.get("name") or phones.text(lead.get("phone")) or "Test caller", "phone": lead.get("phone") or "",
            "campaign_id": campaign_id, "channel": channel, "started": now})
        live = self.live[call_id] = Live(rec, lead, slot, tx, session, settings["interest_threshold"])
        self.spawn(self._outbox(live))
        if rec["lead_id"]:
            self.db.update("leads", rec["lead_id"], {"status": "calling", "last_call_id": call_id, "last_call_at": now})
        self.broadcast({"type": "call_started", "call": live.snapshot(True)}, call_id)
        try:
            await session.start()
        except Exception:
            await session.stop("could not start")
            raise
        return session

    async def _outbox(self, live):
        """Deliver events to the caller's side (browser test calls and practice customers) in order."""
        while (data := await live.outbox.get()) is not None:
            await live.tx.on_event(data)

    # CallSession hooks -------------------------------------------------
    def on_event(self, session, data):
        live = self.live.get(session.call_id)
        if not live:
            return
        live.outbox.put_nowait(data)
        self.broadcast({**data, "call_id": session.call_id}, session.call_id)
        if data["type"] in ("line", "line_cut"):
            self.db.update("calls", session.call_id, {"transcript": session.transcript})
            if data.get("role") == "user" and "do_not_call" not in session.flags:
                live.said_at, live.unread = live.said_at or time.monotonic(), True
                self._wants_person(live, data)
        elif data["type"] == "metrics":
            self.replies.append(data)

    def on_no_calls(self, session):
        """"Don't call me again." Written down the moment it is said, so nothing that happens to this call later can lose it."""
        live = self.live.get(session.call_id)
        if not live:
            return
        if live.rec["channel"] == "phone":
            self.db.add_dnc(live.rec["phone"], "Asked on a call")
        # Cancel queued scoring and notes immediately. Already running requests check the flag on return.
        live.said_at, live.unread = None, False
        live.score, live.hot, live.agreed = 0, False, False
        self._refresh(live)

    async def on_end(self, session):
        call_id, now = session.call_id, time.time()
        live = self.live.get(call_id)
        if not live:
            return
        try:
            self._refresh(live)
            ringing, m = live.transfer and live.transfer["status"] == "ringing", session.metrics
            fields = {
                "ended": now, "duration": max(1, round(now - live.rec["started"])), "end_reason": live.end_reason or session.end_reason,
                "transcript": session.transcript, "outcome": "pending", "score": live.score, "stage": live.stage, "hot": int(live.hot),
                "metrics": m, "avg_response_ms": round(sum(x["total_ms"] for x in m) / len(m)) if m else None, "trace": live.trace}
            if ringing or live.desk and live.transfer and live.transfer["status"] == "connecting":
                fields.update(transfer_status="missed", transferred_to="")
            rec = self.wrapping[call_id] = self.db.update("calls", call_id, fields)
            if ringing:
                live.hold.cancel()
                self.broadcast({"type": "transfer_cancelled", "call_id": call_id, "why": "The customer hung up"
                                if fields["end_reason"] == "caller hung up" else "The call is over"}, call_id)
            self.broadcast({"type": "call_ended", "call_id": call_id, "reason": rec["end_reason"],
                            "bridged": rec["transfer_status"] in ("bridged", "phone")}, call_id)
            for ear in list(live.ears):
                ear.ended()
            if live.desk:
                live.desk[1].send_json({"type": "ended", "reason": rec["end_reason"]})
                live.desk[1].close()
        finally:                       # whatever goes wrong here, the line is free and nobody at a desk stays busy
            live.outbox.put_nowait(None)
            self._leaves(live)
            self.live.pop(call_id, None)
        self.campaign_changed()
        self.spawn(self._wrap_up(call_id, live.lead))

    # ------------------------------------------------------------------ live scoring
    async def _score_next(self):
        """One call at a time over all calls, so that scoring never slows the answers down much. Whoever waits longest goes first, and for
        hot calls and those that just changed the wait counts double."""
        now = time.monotonic()
        due = [l for l in self.live.values() if l.said_at and now - l.said_at >= 1 and now - l.scored_at >= ANALYSIS_GAP_S
               and l.session.mode in ("ai", "holding") and not l.session.ended]
        if not due:
            return
        live = max(due, key=lambda l: (now - l.said_at) * (2 if l.hot else 1) * (2 if l.moved else 1))
        live.said_at, live.scored_at = None, now
        s = live.session
        d = await self.llm.json(LIVE_PROMPT, self._so_far(live, LAST_WORDS // 2), LIVE_SCHEMA, slot=config.SLOT_SCORE, max_tokens=60)
        if s.ended or "do_not_call" in s.flags:
            return
        score, stage = d["interest"], d["stage"]
        if live.agreed:
            score, stage = max(score, AGREED), stage if stage in ("closing", "ending") else "ready_for_specialist"
        elif score <= 50 and stage in ("interested", "ready_for_specialist") or stage == "opening" and sum(t["role"] == "user" for t in s.transcript) > 2:
            stage = "discovery"                                # the model is a little generous with some words
        live.upset = d["upset"]
        self._scored(live, score, stage)

    def _scored(self, live, score, stage):
        usual = sum(live.scores) / len(live.scores) if live.scores else score
        live.moved = live.score is None or abs(score - live.score) >= 5 or stage != live.stage
        live.trend = (score - usual >= 5) - (usual - score >= 5)
        live.scores.append(score)
        live.score, live.stage, live.hot = score, stage, live.hot or score >= live.threshold
        self.db.update("calls", live.rec["id"], {"score": score, "stage": stage, "hot": int(live.hot)})
        if live.marked_score is None or abs(score - live.marked_score) >= 5:
            live.marked_score, text = score, ""
            if live.noted_score is None and live.note:         # the first note was quicker than the first score
                live.noted_score, text = score, live.note
            self.mark(live, "interest", text, score)

    async def _note_next(self):
        """What a supervisor reads about a call. That takes the model longer than a score, so each call gets it less often, and those that
        are going somewhere come first."""
        now = time.monotonic()
        due = [l for l in self.live.values() if l.unread and now - l.noted_at >= 3 * ANALYSIS_GAP_S
               and l.session.mode in ("ai", "holding") and not l.session.ended]
        if not due:
            return
        live = max(due, key=lambda l: (now - l.noted_at) * (3 if l.hot or l.ears else 1))
        live.unread, live.noted_at = False, now
        d = await self.llm.json(NOTE_PROMPT, self._so_far(live, LAST_WORDS), NOTE_SCHEMA, slot=config.SLOT_ANALYSIS, max_tokens=160)
        if live.session.ended or "do_not_call" in live.session.flags:
            return
        live.note, live.facts = d["note"], d["facts"]
        if live.score is not None and (live.noted_score is None or abs(live.score - live.noted_score) >= 5):
            live.noted_score = live.score
            self.mark(live, "interest", live.note, live.score)

    @staticmethod
    def _so_far(live, letters):
        # Live scoring needs the latest words. The final CRM record uses evidence from the entire call.
        who = {"agent": "AI agent", "user": "CUSTOMER", "human": "Human specialist"}
        text = "\n".join(f"{who[t['role']]}: {t['text']}" for t in live.session.transcript)[-letters:]
        if len(text) == letters and live.facts:
            text = f"Said earlier in the call: {'; '.join(live.facts)}.\n\n{text}"
        return text

    # ------------------------------------------------------------------ after a call
    async def _summary(self, rec):
        d = {"outcome": "other", "interest": rec["score"], "facts": [], "objections": [], "next_step": "", "callback_time": "", "callback_iso": ""}
        marks = [m["text"] for m in rec["marks"]]
        if FLAG_MARKS["dead_number"][1] in marks:
            return {**d, "outcome": "wrong_number", "interest": None, "summary": FLAG_MARKS["dead_number"][1] + "."}
        if FLAG_MARKS["voicemail"][1] in marks:
            did = "left its message" if FLAG_MARKS["message_left"][1] in marks else "hung up without leaving a message"
            return {**d, "outcome": "voicemail", "interest": None, "summary": f"Voicemail picked up; the agent {did}."}
        if not any(t["role"] == "user" for t in rec["transcript"]):
            return {**d, "outcome": "no_response", "interest": None, "summary": "Nobody spoke."}
        t = dt.datetime.fromtimestamp(rec["started"], self._zone(rec))
        date = f"Call on {t:%A, %B} {t.day} {t.year}, {t:%H:%M}."
        if config.LLM_MODEL.name in (config.HUIHUI_2B, config.HUIHUI_4B):
            dates = [t.date() + dt.timedelta(days=i) for i in range(1, 8)]
            date += "\nCalendar for interpreting agreed callbacks only. " + ", ".join(f"{d:%A %Y-%m-%d}" for d in dates)
        text = date + "\n\n" + transcript_text(rec["transcript"])
        for wait in (2, 10, 30, 60, 0):                        # the language model may be starting again
            try:
                async with self.one_summary:                   # they take seconds; waiting their turn here, none runs into a timeout
                    return await self.llm.json(SUMMARY_PROMPT, text, SUMMARY_SCHEMA, slot=config.SLOT_ANALYSIS, max_tokens=600)
            except Exception as e:
                print(f"[calls] summary failed: {e!r}", flush=True)
            await asyncio.sleep(wait)
        return {**d, "summary": "The summary could not be written. The transcript is complete."}

    def _zone(self, rec):
        """The clock of the person we called, or None for this computer's."""
        lead = self.db.get("leads", rec["lead_id"])
        tz = lead and lead["tz"] or phones.zone(rec["phone"])
        return ZoneInfo(tz) if tz else None

    async def _wrap_up(self, call_id, before=None):
        """Write the summary, then draw the consequences for the lead and its campaign. Needs only the saved record, so it works after a
        restart too. `before` is the lead as it was when we dialled: what people have changed since then is theirs."""
        try:
            rec = self.db.get("calls", call_id)
            d = rec and await self._summary(rec)
            rec = self.db.get("calls", call_id)                # again: writing took a while
            if not rec:
                return
            # What we know for certain beats the model's reading of the call.
            missed, talked = rec["transfer_status"] == "missed", d["outcome"] not in NOBODY_THERE
            if d["outcome"] == "do_not_call" or any(m["kind"] == "refused" for m in rec["marks"]) \
                    or any(t["role"] == "user" and wants_no_calls(t["text"]) for t in rec["transcript"]):
                d.update(outcome="do_not_call", interest=0)
            elif rec["transfer_status"] in ("bridged", "phone"):
                d.update(outcome="transferred", interest=max(d["interest"] or 0, 80))
            elif missed and rec["transferred_to"] and d["outcome"] in ("interested", "other"):
                d["outcome"] = "callback"                      # the backup phone wasn't picked up or a specialist was cut off, so we owe them a call
            outcome, score = d["outcome"], d["interest"]
            open_end = outcome in ("callback", "interested", "transferred", "other")
            again_words = d["callback_time"] if open_end else ""
            again_at = agreed_time(d["callback_iso"], self._zone(rec), again_words) if open_end else None
            if again_words and d["callback_iso"] and again_at is None:
                d["next_step"] = f"Confirm the callback time before scheduling ({again_words})."
            hot = open_end and (outcome in ("interested", "transferred") or missed or (score or 0) >= self.db.settings()["interest_threshold"])
            name = f"{call_id}.mp3"
            rec = self.db.update("calls", call_id, {
                "outcome": outcome, "summary": d["summary"], "score": score, "hot": int(hot), "facts": d["facts"], "objections": d["objections"],
                "next_step": d["next_step"], "callback_at": again_words, "recording": name if (config.RECORDINGS_DIR / name).exists() else ""})
            if outcome == "do_not_call" and rec["channel"] == "phone":
                self.db.add_dnc(rec["phone"], "Asked on a call")
            lead, status = self.db.get("leads", rec["lead_id"]), None
            if lead:
                f = {"last_summary": d["summary"], "score": score} if talked else {}
                if not rec["disposition"]:                     # the specialist's own verdict is the last word
                    if lead["status"] == "calling":
                        status = f["status"] = LEAD_STATUS.get(outcome, outcome)
                    if talked and (status if before is None else all(lead[k] == before.get(k) for k in ("callback_at", "callback_ts"))):
                        f.update(callback_at=again_words, callback_ts=again_at)
                again_at = self.db.update("leads", lead["id"], f)["callback_ts"]       # a person may have agreed on another time
            promised = status and open_end and outcome != "transferred" and (again_at or 0) > time.time()
            self._campaign_result(rec["campaign_id"], rec["lead_id"], outcome, status, again_at if promised else None)
            self.broadcast({"type": "call_summary", "call_id": call_id, "call": brief(rec)}, call_id)
        finally:
            self.wrapping.pop(call_id, None)

    # ------------------------------------------------------------------ handover to a person
    def _ready(self):
        """Who could pick up right now."""
        return [c for c in self.clients if c.available and not c.call_id]

    def _backup_phone(self, channel):
        """The number to transfer to when nobody is at a desk, if this call can be transferred at all."""
        s = self.db.settings()
        return channel == "phone" and provider().can_transfer and phones.normalize(s["transfer_phone"], s["country"])

    async def on_transfer(self, session, source):
        """The customer has agreed to talk to a specialist."""
        live = self.live.get(session.call_id)
        if live and not live.desk and (not live.transfer or live.transfer["status"] == "missed"):
            self._agreed(live)
            self._find_person(live)

    def _wants_person(self, live, line):
        """The most important thing a customer can say doesn't wait for the model, and doesn't depend on somebody being at the desk."""
        if live.session.mode != "ai":
            return
        ours = next((t["text"] for t in reversed(live.session.transcript[:line["n"]]) if t["role"] == "agent"), "")
        answer = answer_to_offer(line["text"]) if offered(ours) else None
        if answer == "yes" or wants_person(line["text"]):
            self._agreed(live)
        elif answer == "no":
            live.agreed = False

    def _agreed(self, live):
        if not live.agreed:
            live.agreed = live.hot = True
            self.mark(live, "agreed", "Agreed to talk to a specialist")
            self._scored(live, max(live.score or 0, AGREED), "ready_for_specialist")

    def _find_person(self, live, desk=None):
        if desk or self._ready():
            name = desk.desk_name if desk else ""
            live.transfer = {"status": "ringing", "since": time.time(), "to": name, "by": "", "only": desk.user["id"] if desk else None,
                             "declined": set(), "ring_s": self.db.settings()["transfer_ring_s"]}
            live.hot = True
            self.db.update("calls", live.rec["id"], {"transfer_status": "ringing", "hot": 1})
            self.mark(live, "ringing", f"Ringing {name or 'the desk'}")
            self._ring_desks(live)
            live.hold = self.spawn(live.session.hold())
        elif phone := self._backup_phone(live.rec["channel"]):
            self.spawn(self._to_phone(live, phone))
        else:
            self._nobody(live, "Nobody was at the desk")

    def _ring_desks(self, live):
        data = {"type": "transfer_ringing", "call_id": live.rec["id"], "call": live.snapshot(True), "to": live.transfer["to"]}
        for c in list(self.clients):
            if c not in live.transfer["declined"] and self.sees(c, live):
                c.send(data)
        self._refresh(live)            # they have just been shown all of this, so later changes count from here

    def _check_ring(self, live):
        """Nobody is kept on hold for a desk that won't answer: it declined, left, took another call, or just doesn't pick up."""
        t = live.transfer
        if not t or t["status"] != "ringing":
            return
        waited, can = time.time() - t["since"], [c for c in self._ready() if c not in t["declined"]]
        if t["only"] and (waited > t["ring_s"] / 2 or not any(c.user["id"] == t["only"] for c in can)):
            t.update(only=None, to="")                         # that one doesn't answer: now everybody
            if can:
                self.mark(live, "ringing", "Ringing the desk")
                self._ring_desks(live)
        if not can or waited > t["ring_s"]:
            self._nobody(live, "Nobody at the desk could take the call" if not can else "Nobody at the desk picked up")

    def _nobody(self, live, why, line=NOBODY_FREE, by=""):
        """The handover failed. The agent carries on and agrees on a call back. `by` is who had the customer already."""
        call_id = live.rec["id"]
        if live.hold:
            live.hold.cancel()
        live.hot, live.transfer = True, {"status": "missed", "since": time.time(), "to": "", "by": by}
        self.db.update("calls", call_id, {"transfer_status": "missed", "transferred_to": by, "hot": 1})
        self.mark(live, "missed", why)
        self.broadcast({"type": "transfer_missed", "call_id": call_id, "lead_name": live.rec["lead_name"], "why": why}, call_id)
        self.spawn(live.session.resume_ai(line, NOBODY_FREE_NOTE))

    def _stop_handover(self, live, why, line, note):
        """The desk stops ringing, and the agent carries on as if nothing had been."""
        live.hold.cancel()
        live.transfer = None
        self.db.update("calls", live.rec["id"], {"transfer_status": ""})
        self.broadcast({"type": "transfer_cancelled", "call_id": live.rec["id"], "why": why}, live.rec["id"])
        self.spawn(live.session.resume_ai(line, note))

    def on_stay(self, session):
        """The customer changed their mind while the desk was ringing."""
        live = self.live.get(session.call_id)
        if live and live.transfer and live.transfer["status"] == "ringing":
            live.agreed = False
            self._stop_handover(live, "The customer changed their mind", None, STAYS_NOTE)

    async def _to_phone(self, live, phone):
        """Nobody is at a desk, so the provider connects the customer to the backup phone. Our side of the call ends with that, and how
        it went comes with phone_transfer_ended."""
        call_id = live.rec["id"]
        live.hot, live.transfer = True, {"status": "connecting", "since": time.time(), "to": "", "by": phones.text(phone)}
        live.session.mode, live.end_reason = "connecting", "Handed over by phone"      # the agent says nothing more
        self.db.update("calls", call_id, {"transfer_status": "phone", "transferred_to": phone, "hot": 1})
        self.mark(live, "ringing", f"Ringing {phones.text(phone)}")
        try:
            await provider().transfer(live.tx.ref, phone, call_id)
        except Exception as e:
            print(f"[calls] phone transfer failed: {e!r}", flush=True)
            if call_id in self.live and not live.session.ended:
                live.end_reason = ""
                self._nobody(live, "The backup phone could not be called")
            else:
                self.phone_transfer_ended(call_id, False)

    def phone_transfer_ended(self, call_id, answered):
        """Whether anybody picked up the backup phone. This can come before or after the summary."""
        rec, live = self.db.get("calls", call_id), self.live.get(call_id)
        if answered or not rec or rec["transfer_status"] != "phone":
            return
        self.db.update("calls", call_id, {"transfer_status": "missed"})
        why = "Nobody picked up the backup phone"
        if live:
            return self.mark(live, "missed", why)
        f = {"marks": [*rec["marks"], {"t": round(time.time() - rec["started"], 1), "kind": "missed", "text": why}]}
        if rec["outcome"] == "transferred":                    # the summary was quicker and took it for a success
            f["outcome"] = "callback"
            self.db.x("UPDATE leads SET status='callback' WHERE id=? AND status='transferred'", (rec["lead_id"],))
        rec = self.db.update("calls", call_id, f)
        if rec["outcome"] != "pending":
            self.broadcast({"type": "call_summary", "call_id": call_id, "call": brief(rec)})

    def decline(self, client, call_id):
        live = self.live.get(call_id)
        if live and live.transfer and live.transfer["status"] == "ringing":
            live.transfer["declined"].add(client)
            self._check_ring(live)

    def _joins(self, live, client, desk, role):
        live.desk, client.call_id = (client, desk, role, time.time()), live.rec["id"]
        self.desks_changed()

    def _leaves(self, live):
        if live.desk:
            live.desk[0].call_id = live.desk = None
            self.desks_changed()

    def _bridged(self, live, name):
        """A person has the customer they were asked to take."""
        live.transfer = {"status": "bridged", "since": time.time(), "to": "", "by": name}
        self.db.update("calls", live.rec["id"], {"transfer_status": "bridged", "transferred_to": name})
        self.broadcast({"type": "transfer_bridged", "call_id": live.rec["id"], "by": name}, live.rec["id"])

    async def accept(self, client, call_id, desk):
        """The first to pick up gets the call, the others stop ringing. Returns whether they are connected with the customer."""
        live = self.live.get(call_id)
        if not live or not live.transfer or live.transfer["status"] != "ringing" or client.call_id or desk.closed:
            return False
        live.hold.cancel()
        live.transfer = {"status": "connecting", "since": time.time(), "to": "", "by": client.desk_name}
        self._joins(live, client, desk, "specialist")
        self.db.update("calls", call_id, {"transfer_status": "connecting", "transferred_to": client.desk_name})
        self.broadcast({"type": "transfer_accepted", "call_id": call_id, "by": client.desk_name}, call_id)
        connected = await live.session.bridge(desk, spoken_name(client.desk_name))
        if live.session.ended or not live.desk or live.desk[1] is not desk:      # one of the two hung up during the introduction
            return False
        if not connected:
            await self._lost_person(live)
            return False
        self._bridged(live, client.desk_name)
        self.mark(live, "person", f"{client.desk_name} picked up")
        return True

    async def take_over(self, client, call_id, desk):
        """A supervisor takes the call from the agent at once. If a specialist was wanted, that is now them."""
        live = self.live.get(call_id)
        if not live or live.desk or client.call_id or desk.closed or live.session.mode not in ("ai", "holding"):
            return False
        self._joins(live, client, desk, "supervisor")
        if not await live.session.take_over(desk, spoken_name(client.desk_name)):
            self._leaves(live)
            return False
        if live.transfer:
            if live.transfer["status"] == "ringing":
                live.hold.cancel()
                self.broadcast({"type": "transfer_accepted", "call_id": call_id, "by": client.desk_name}, call_id)
            self._bridged(live, client.desk_name)
        self.mark(live, "person", f"{client.desk_name} took over")
        return True

    async def give_back(self, client, call_id):
        """The person is done, the customer isn't: the agent goes on."""
        live = self.live.get(call_id)
        if not live or not live.desk or live.desk[0].user["id"] != client.user["id"] or live.session.mode != "bridged" or not await self._agent_again(live):
            return False
        live.transfer = None
        self.mark(live, "back", f"{client.desk_name} gave the call back")
        self.spawn(live.session.say(MY_TURN))
        return True

    async def _agent_again(self, live):
        since = live.desk[3]
        self._leaves(live)
        if not await live.session.hand_back():
            return False
        live.session.max_call_s += time.time() - since         # the agent's time limit is for the agent's part of the call
        return True

    async def desk_left(self, client, call_id, hung_up):
        """A person at a desk hung up, or their connection dropped. A dropped connection must not cost us the customer."""
        live = self.live.get(call_id)
        if not live or not live.desk or live.desk[0].user["id"] != client.user["id"] or live.session.ended:
            return
        if hung_up and live.session.mode == "bridged":
            live.end_reason = f"{client.desk_name} ended the call"
            await live.session.hang_up(live.end_reason)
        else:
            await self._lost_person(live)

    async def _lost_person(self, live):
        """The agent takes the customer back and says what happened."""
        client, desk, *_ = live.desk
        desk.close()
        if live.session.mode != "bridged":                     # the two hadn't talked yet
            self._leaves(live)
            self._nobody(live, f"{client.desk_name} was gone before they were connected", LOST_THEM)
        elif await self._agent_again(live):
            why = f"{client.desk_name} lost the connection, so the agent took over"
            if live.transfer:          # the customer had asked for a person, and still needs one
                self._nobody(live, why, LOST_THEM, client.desk_name)
            else:
                self.mark(live, "back", why)
                self.spawn(live.session.say(SAME_AGENT))

    # ------------------------------------------------------------------ what a supervisor can do to a live call
    def _with_agent(self, call_id):
        """The live call, as long as the agent is the one talking."""
        live = self.live.get(call_id)
        if not live or live.session.ended:
            raise ValueError("That call is already over")
        if live.session.mode not in ("ai", "holding"):
            raise ValueError(f"{live.desk[0].desk_name if live.desk else 'Somebody'} has this call now")
        return live

    def note(self, call_id, text, who):
        """A whisper that only the agent hears."""
        live = self._with_agent(call_id)
        live.session.steer(text)
        self.mark(live, "note", f"{who}: {text}")

    async def say(self, call_id, text, who):
        """The agent says exactly this, as soon as it can."""
        live = self._with_agent(call_id)
        self.mark(live, "said", text)
        self.spawn(live.session.say(text))

    async def transfer(self, call_id, to=None):
        """Get a specialist on the line: whoever is free, or the one at desk `to`."""
        live = self._with_agent(call_id)
        s, desk = live.session, next((c for c in self._ready() if c.id == to), None)
        if live.transfer and live.transfer["status"] == "ringing":
            raise ValueError("A specialist is being called already")
        if to and not desk:
            raise ValueError("That specialist isn't free any more")
        ready = desk or self._ready()
        if not ready and not self._backup_phone(live.rec["channel"]):
            raise ValueError("Nobody is free at the desk right now. Ask somebody to become available, or take the call yourself.")
        s.transfer_wanted = True       # from here on it isn't the agent's idea any more
        if ready:
            self._find_person(live, desk)                      # they can pick up while the agent is still explaining

        async def tell():
            await s.say(GETTING_THEM)
            if not ready:
                await self._heard(s)
                if s.mode == "ai" and not s.ended:
                    self._find_person(live)
        self.spawn(tell())

    async def cancel_ring(self, call_id, who):
        """Stop ringing the desk; the agent carries on."""
        live = self.live.get(call_id)
        if not live or not live.transfer or live.transfer["status"] != "ringing":
            raise ValueError("The desk isn't ringing any more")
        self._stop_handover(live, f"{who} stopped the handover", CALLED_OFF, CALLED_OFF_NOTE)

    async def hang_up(self, call_id, who):
        """End a call, or stop a phone that is still ringing."""
        if info := self.pending.get(call_id):                  # its campaign must not dial them again at once
            camp = self.db.get("campaigns", info["campaign_id"])
            return await self._cancel(call_id, time.time() + camp["retry_min"] * 60 if camp else 0)
        live = self.live.get(call_id)
        if not live or live.session.ended:
            raise ValueError("That call is already over")
        live.end_reason = f"{who} ended the call"
        await live.session.hang_up(live.end_reason)

    def listen(self, call_id, name, ear):
        """`ear` gets both sides of the call as they are heard."""
        live = self.live[call_id]
        live.ears[ear] = name
        live.session.taps.add(ear)

    def unlisten(self, call_id, ear):
        if live := self.live.get(call_id):
            live.ears.pop(ear, None)
            live.session.taps.discard(ear)

    # ------------------------------------------------------------------ dialing
    def on_a_call(self, lead):
        """Whether we are ringing this person, talking with them, or still writing up what they said. Decided from the calls and not from
        the lead's status, which people change."""
        calls = [*(l.rec for l in self.live.values()), *self.wrapping.values(),
                 *({"lead_id": p["lead"]["id"], "phone": p["lead"]["phone"], "channel": p["line"]} for p in self.pending.values())]
        return any(c["lead_id"] == lead["id"] or c["channel"] == "phone" and c["phone"] == lead["phone"] for c in calls)

    def why_not(self, lead, line):
        """The reason this lead can't be dialed, or None."""
        if self.on_a_call(lead):
            return "They are on a call already, or the last one is still being written up"
        if line == "practice":
            return None if lead["practice"] else "The practice line only calls practice leads"
        if lead["practice"]:
            return "Practice leads can't be called on a real phone line"
        if not self._number(lead):
            return "This lead has no valid phone number"
        if lead["status"] in NOT_DIALABLE or self.db.is_dnc(lead["phone"]):
            return "This number must not be called"
        return None

    def _number(self, lead):
        return phones.normalize(lead["phone"], self.db.settings()["country"])

    async def dial(self, lead, agent, line, campaign_id=None):
        """Ring somebody. If they pick up, begin is next, otherwise not_answered."""
        if why := self.why_not(lead, line) or self.closing and "The app is closing" or self.free_lines() <= 0 and "All lines are busy":
            raise ValueError(why)
        call_id, now = new_id(), time.time()
        info = self.pending[call_id] = {"lead": lead, "agent": agent, "line": line, "campaign_id": campaign_id, "t": now, "ref": None,
                                        "cancelled": False, "next_at": 0}
        self.db.update("leads", lead["id"], {"status": "calling", "attempts": lead["attempts"] + 1, "last_call_at": now})
        if campaign_id:
            row = (campaign_id, lead["id"])
            info["next_at"] = self.db.one("SELECT next_at FROM campaign_leads WHERE campaign_id=? AND lead_id=?", row)["next_at"]
            self.db.x("UPDATE campaign_leads SET state='calling', attempts=attempts+1 WHERE campaign_id=? AND lead_id=?", row)
            self.campaign_changed()
        self.broadcast({"type": "dialing", "dial": self._dial(call_id, info)})
        if line == "practice":
            self.spawn(self._practice_call(call_id, info))
            return call_id
        try:
            info["ref"] = await provider().dial(self._number(lead), call_id)
        except Exception as e:
            if self.pending.pop(call_id, None):
                bad = isinstance(e, BadNumber)
                self._no_call(call_id, info, "failed", str(e)[:200], "wrong_number" if bad else "failed")
                if not bad:
                    self._our_fault(self.refused, info, REFUSED, f"{REFUSED} calls in a row could not be placed. {e}")
            raise ValueError(str(e)) from e
        self.refused.clear()
        if info["cancelled"]:          # while the provider was still thinking about it
            await self._stop_ringing(info)
        return call_id

    async def _practice_call(self, call_id, info):
        cust = PracticeCustomer(self.voice, self.llm, info["lead"])
        await asyncio.sleep(2 + 3 * (hash(call_id) % 100) / 100)
        if cust.persona in ("no_answer", "busy_line"):
            return self.not_answered(call_id, "busy" if cust.persona == "busy_line" else "no_answer")
        if not self.answered(call_id):
            return
        session = await self.begin(call_id, info["agent"], info["lead"], cust, "practice", info["campaign_id"])
        await cust.run(session)
        await session.stop("caller hung up")

    def answered(self, call_id):
        """The phone provider connected a call we placed. Returns its dial info, or None if it isn't ours or was cancelled."""
        if info := self.pending.pop(call_id, None):
            self.lost.clear()
        return info

    def not_answered(self, call_id, status, detail=""):
        """A dial that never became a conversation: no_answer, busy, failed, or lost (it went out, and we never heard its sound)."""
        info = self.pending.pop(call_id, None)
        if not info:
            return
        if status != "lost":
            self.lost.clear()
            return self._no_call(call_id, info, status, detail)
        self._no_call(call_id, info, "no_answer", "The call went out, but its sound never reached this app.")
        if info["line"] != "practice":
            self._our_fault(self.lost, info, LOST, f"{LOST} calls in a row went out, but their sound never reached this app, so whoever picks up "
                                                   "hears nothing. Check the tunnel and PUBLIC_URL in the .env file.")

    def _no_call(self, call_id, info, outcome, detail, status=None):
        """Write down a dial that led to nothing. `status` is what the lead becomes, if that isn't the outcome."""
        lead, status = info["lead"], status or outcome
        self.db.insert("calls", {
            "id": call_id, "agent_id": info["agent"]["id"], "agent_name": info["agent"]["name"], "lead_id": lead["id"],
            "lead_name": lead["name"], "phone": lead["phone"], "campaign_id": info["campaign_id"], "channel": info["line"],
            "started": info["t"], "ended": time.time(), "duration": 0, "outcome": outcome, "summary": detail, "end_reason": outcome})
        if not self.db.x("UPDATE leads SET status=?, updated=? WHERE id=? AND status='calling'", (status, time.time(), lead["id"])):
            status = None              # somebody has decided about this lead while its phone was ringing
        self._campaign_result(info["campaign_id"], lead["id"], outcome, status)
        self.broadcast({"type": "dial_ended", "call_id": call_id, "status": outcome, "lead_name": lead["name"], "detail": detail})

    def _our_fault(self, dials, info, limit, problem):
        """One bad dial counts like any other, there are numbers that never work. Several in a row mean that something is down on our side: the
        campaign pauses, and these people get their attempt back."""
        dials.append(info)
        if len(dials) >= limit:
            for i in dials:
                self._undo(i)
            dials.clear()
            camp = self.running_campaign()
            if camp and camp["line"] == "phone":
                self._pause(camp, problem)

    def _undo(self, info, next_at=None):
        """Put a lead and its place in the campaign back to how they were before this dial."""
        was, lead = info["lead"], self.db.get("leads", info["lead"]["id"])
        if self.on_a_call(was):        # it has already been dialed again
            return
        if lead:
            mine = lead["status"] in ("calling", "no_answer", "failed")
            self.db.update("leads", lead["id"], {"attempts": max(0, lead["attempts"] - 1), "last_call_at": was["last_call_at"],
                                                 "status": was["status"] if mine else lead["status"]})
        self.db.x("UPDATE campaign_leads SET state='pending', attempts=MAX(attempts-1,0), next_at=? WHERE campaign_id=? AND lead_id=?",
                  (info["next_at"] if next_at is None else next_at, info["campaign_id"], was["id"]))
        self.campaign_changed()

    async def _cancel(self, call_id, next_at=None):
        """Stop a phone that is still ringing, as if we had never dialed."""
        if info := self.pending.pop(call_id, None):
            info["cancelled"] = True
            self._undo(info, next_at)
            self.broadcast({"type": "dial_ended", "call_id": call_id, "status": "cancelled", "lead_name": info["lead"]["name"], "detail": ""})
            await self._stop_ringing(info)

    async def _stop_ringing(self, info):
        if info["ref"]:                # without one the provider hasn't answered yet, then dial() does this
            try:
                await provider().hangup(info["ref"])
            except Exception as e:
                print(f"[calls] could not stop a ringing phone: {e!r}", flush=True)

    # ------------------------------------------------------------------ campaigns
    def running_campaign(self):
        return self.db.one("SELECT * FROM campaigns WHERE status='running' LIMIT 1")

    def current_campaign(self):
        """What the overview shows: the running campaign, or else a paused one, best the one it showed before or that waits for help."""
        camp = self.db.one("""SELECT * FROM campaigns WHERE status IN ('running','paused')
                              ORDER BY status='running' DESC, id=? DESC, problem<>'' DESC, created DESC LIMIT 1""", (self.shown_campaign or "",))
        return camp and self.campaign_stats(camp)

    def campaign_changed(self):
        """The dashboards hear of it within a second, and the next lead is looked for at once."""
        self.look_at = 0.0
        self.news.add("campaign")

    def campaign_stats(self, camp):
        """Campaign of api.md."""
        states, next_retry = dict.fromkeys(("waiting", "retry", "calling", "done", "skipped"), 0), None
        for r in self.db.q("""SELECT state, next_at>0 later, COUNT(*) n, MIN(IIF(next_at>?, next_at, NULL)) t FROM campaign_leads
                              WHERE campaign_id=? GROUP BY 1, 2""", (time.time(), camp["id"])):
            if r["state"] == "pending":
                r["state"] = "retry" if r["later"] else "waiting"
                next_retry = r["t"] or next_retry
            states[r["state"]] += r["n"]
        outcomes = self.db.q("""SELECT outcome, COUNT(*) n FROM calls WHERE campaign_id=? AND outcome NOT IN ('live','pending')
                                GROUP BY 1""", (camp["id"],))
        opens_at = self.opens_at if camp["status"] == "running" and camp["line"] == "phone" else None
        return {**camp, "total": sum(states.values()), "states": states, "outcomes": {r["outcome"]: r["n"] for r in outcomes},
                "next_retry": next_retry, "waiting_for_hours": bool(opens_at), "opens_at": opens_at}

    def open_now(self, lead=None):
        """Whether it is calling time: where this lead lives, or by this computer's clock."""
        now = time.time()
        return next_open(self.db.settings(), lead and lead["tz"], now) == now

    async def line_problem(self, line):
        """Why nobody we call could talk with us right now, as a sentence, or ""."""
        if not self.model_up:
            return ("The language model isn't running, so the agents can't answer anybody. It starts again by itself; if that takes longer than "
                    "two minutes, restart the app.")
        return await provider().check() if line == "phone" else ""

    async def _can_call(self, camp):
        """Nobody is dialed while a call would go wrong. If that lasts, the campaign pauses and says why."""
        now = time.time()
        if now < self.check_at and self.model_up:
            return not self.trouble_since
        problem = await self.line_problem(camp["line"])
        self.check_at = now + (5 if problem else 30)
        self.trouble_since = (self.trouble_since or now) if problem else None
        if problem and now - self.trouble_since > OUTAGE_S:
            self.trouble_since = None
            self._pause(camp, problem)
        return not problem

    def _pause(self, camp, problem):
        """The campaign stops by itself. Phones that ring now would be picked up for nothing."""
        print(f"[campaign] paused: {problem}", flush=True)
        self.db.update("campaigns", camp["id"], {"status": "paused", "problem": problem})
        self.paused_for = problem
        for call_id in [c for c, info in self.pending.items() if info["campaign_id"] == camp["id"]]:
            self.spawn(self._cancel(call_id))
        self.campaign_changed()

    async def stop_campaign(self, cid):
        """No more calls, and the phones that are still ringing stop."""
        self.db.update("campaigns", cid, {"status": "stopped", "ended": time.time(), "problem": ""})
        self.campaign_changed()
        await asyncio.gather(*(self._cancel(c) for c, info in list(self.pending.items()) if info["campaign_id"] == cid))

    def _campaign_result(self, cid, lead_id, outcome, status, again_at=None):
        """What a finished call means for the lead's place in the campaign: done, try again later, or call when they asked us to.
        `status` is what we made of the lead, None if somebody else had decided about it."""
        camp = self.db.get("campaigns", cid)
        row = camp and self.db.one("SELECT attempts FROM campaign_leads WHERE campaign_id=? AND lead_id=? AND state='calling'", (cid, lead_id))
        if row:
            retry = outcome in RETRY and row["attempts"] < camp["max_attempts"]
            next_at = again_at or (time.time() + camp["retry_min"] * 60 if retry else 0)
            self.db.x("UPDATE campaign_leads SET state=?, next_at=?, status0=COALESCE(?, status0) WHERE campaign_id=? AND lead_id=?",
                      ("pending" if next_at else "done", next_at, status, cid, lead_id))
            self.campaign_changed()

    def _next_row(self, camp):
        """Whose turn it is where it is calling time now: first those we promised to call or to try again, then new leads. Returns (row, None),
        or (None, when the next time zone opens). Runs in a thread, a long list takes a while."""
        now, s, closed, opens = time.time(), self.db.settings(), [], []
        while True:
            for due, order in ((f"c.next_at>0 AND c.next_at<={now}", "c.next_at"), ("c.next_at=0", "c.pos")):
                row = self.db.one(f"""SELECT c.*, COALESCE(l.tz,'') tz FROM campaign_leads c LEFT JOIN leads l ON l.id=c.lead_id
                                      WHERE c.campaign_id=? AND c.state='pending' AND {due}
                                      AND COALESCE(l.tz,'') NOT IN (SELECT value FROM json_each(?))
                                      ORDER BY {order} LIMIT 1""", (camp["id"], json.dumps(closed)))
                if row:
                    break
            if not row:
                return None, min(opens, default=None)
            at = now if camp["line"] == "practice" else next_open(s, row["tz"], now)
            if at == now:
                return row, None
            if not s["hours_local"]:
                return None, at
            closed.append(row["tz"])
            opens.append(at or now + 8 * DAY)

    def _not_now(self, camp, row, lead):
        """What becomes of a lead that isn't called although it's their turn, as (state, next_at), or None if nothing speaks against it."""
        now = time.time()
        if lead and self.on_a_call(lead):
            return "pending", now + 60
        if not lead or self.why_not(lead, camp["line"]):
            return "skipped", 0
        if row["status0"] and lead["status"] != row["status0"] and lead["status"] in SETTLED:
            return "done", 0           # somebody has talked with them meanwhile
        if (lead["callback_ts"] or 0) > now:
            return "pending", lead["callback_ts"]              # they told us when to call
        if row["attempts"] and row["status0"] == lead["status"] == "callback" and not lead["callback_ts"]:
            return "done", 0           # somebody has crossed out what we had agreed on
        if camp["line"] == "phone":
            most = self.db.settings()["max_per_day"]
            calls = self.db.q("""SELECT started FROM calls WHERE phone=? AND started>? AND channel='phone' AND outcome<>'failed'
                                 ORDER BY started DESC LIMIT ?""", (lead["phone"], now - DAY, most))
            if len(calls) == most:
                return "pending", calls[-1]["started"] + DAY
        return None

    async def _campaign_step(self):
        """Keep the running campaign's lines full. One dial at a time, so that the greetings don't all hit the graphics card at once."""
        camp = self.running_campaign()
        if not camp or not self.ears or not self.voice or time.time() < self.look_at:
            return
        cid = camp["id"]
        ours = sum(l.rec["campaign_id"] == cid for l in self.live.values()) + sum(info["campaign_id"] == cid for info in self.pending.values())
        if ours >= camp["concurrency"] or self.free_lines() <= 0:
            return
        agents = [a for a in (self.db.get("agents", i) for i in camp["agent_ids"]) if a]
        if not agents:
            return self._pause(camp, "The agents of this campaign were deleted. Stop it and start a new one with other agents.")
        while True:
            row, opens_at = await asyncio.to_thread(self._next_row, camp)
            if row and not await self._can_call(camp) or self.running_campaign() != camp:      # or it was paused or changed while we looked
                return
            if opens_at != self.opens_at:
                self.opens_at = opens_at
                self.campaign_changed()
            if not row:
                break
            lead = self.db.get("leads", row["lead_id"])
            if not (instead := self._not_now(camp, row, lead)):
                self.turn += 1
                with contextlib.suppress(ValueError):          # it is written down already, and counted if it is our fault
                    await self.dial(lead, agents[self.turn % len(agents)], camp["line"], cid)
                return
            self.db.x("UPDATE campaign_leads SET state=?, next_at=? WHERE campaign_id=? AND lead_id=?", (*instead, cid, row["lead_id"]))
            self.campaign_changed()
        self.look_at = time.time() + (30 if opens_at else 3)
        if not self.db.one("SELECT 1 FROM campaign_leads WHERE campaign_id=? AND state IN ('pending','calling') LIMIT 1", (cid,)):
            self.db.update("campaigns", cid, {"status": "finished", "ended": time.time()})
            self.campaign_changed()


BRIEF = ("id", "agent_id", "agent_name", "lead_id", "lead_name", "phone", "campaign_id", "channel", "started", "ended", "duration", "end_reason",
         "outcome", "summary", "score", "stage", "facts", "objections", "next_step", "callback_at", "transfer_status", "transferred_to",
         "disposition", "disposition_note", "avg_response_ms")


def brief(c):
    """A call record without its heavy parts, the way lists and dashboards want it."""
    return {**{k: c[k] for k in BRIEF}, "phone_text": phones.text(c["phone"]), "hot": bool(c["hot"]), "recording": bool(c["recording"])}

"""The floor under stress: every way a call can start, change hands and end, and campaigns while things around them fail. calls.py,
telephony.py and the database are the real ones. The conversation, the phone network, the language model and the dashboards are
small fakes that follow the interfaces."""
import asyncio
import contextlib
import contextvars
import datetime as dt
import gc
import json
import random
import shutil
import time
from types import SimpleNamespace
from zoneinfo import ZoneInfo

import httpx
import numpy as np
import pytest

from app import calls, config, telephony
from app.calls import CallCenter, Client, agreed_time, loudness, next_open, read_gpu, spoken_name
from app.db import DB, DEFAULT_SETTINGS, new_id
from app.llm import LIVE_SCHEMA, NOTE_SCHEMA
from app.pipeline import wants_no_calls
from app.telephony import BadNumber, PhoneProvider, TwilioProvider, TwilioTransport

PHONES, LOG = contextvars.ContextVar("the phone network"), contextvars.ContextVar("what calls.py printed")      # one per scenario
GATE = contextvars.ContextVar("they all start at the same time")
LIVE = {"id", "line", "agent_id", "agent_name", "lead_id", "lead_name", "phone", "phone_text", "channel", "campaign_id", "started", "mode", "state",
        "person", "person_role", "score", "trend", "stage", "note", "facts", "hot", "needs", "reply_ms", "transfer", "listeners", "last_line"}
METRICS = {"turn_ms": 210, "stt_turn_ms": 90, "llm_ttft_ms": 120, "llm_ms": 260, "tts_ms": 110, "covered": False, "total_ms": 600}


class Session:
    """pipeline.CallSession without sound: the same methods, modes and events. What the agent says is in the transcript."""

    def __init__(self, ears, voice, llm, agent, settings, lead, transport, hooks, slot=-1, recording=None, phone=False, desk=True):
        if ears == "broken":
            raise RuntimeError("no ears")
        self.settings, self.lead, self.tx, self.hooks, self.slot, self.recording, self.phone, self.desk = \
            settings, lead, transport, hooks, slot, recording, phone, desk
        self.mode, self.state, self.ended, self.end_reason, self.last_words = "ai", "", False, "", ""
        self.transcript, self.metrics, self.flags, self.taps, self.notes = [], [], set(), set(), []
        self.started, self.t0, self.max_call_s = time.time(), time.monotonic(), settings["max_call_min"] * 60
        self.rep_name, self.rep_tx, self.transfer_wanted, self.loud, self.slow = "", None, False, (0.0, 0.0), 0.02

    def event(self, type_, **data):
        self.hooks.on_event(self, {"type": type_, **data})

    def _state(self, state):
        if state != self.state and not self.ended:
            self.state = state
            self.event("state", state=state)

    def line(self, role, text):
        line = {"role": role, "text": text, "t": round(time.time() - self.started, 1)}
        self.transcript.append(line)
        self.event("line", n=len(self.transcript) - 1, **line)

    async def start(self):
        if self.lead.get("notes") == "breaks at the start":
            raise RuntimeError("no voice")
        self._state("listening")

    async def stop(self, reason="hangup"):
        if self.ended:
            return
        self.ended, self.end_reason = True, reason
        await asyncio.sleep(self.slow)                         # reading the last words, saving the recording
        if self.last_words:
            self.hear(self.last_words)
        await self.hooks.on_end(self)

    async def hang_up(self, reason):
        if not self.ended:
            with contextlib.suppress(Exception):
                await self.tx.hangup()
            await self.stop(reason)

    def steer(self, text):
        self.notes.append(text)

    async def say(self, text):
        if self.ended or self.mode == "bridged":
            return
        self._state("speaking")
        self.line("agent", text)
        asyncio.get_running_loop().call_later(0.2, lambda: self.state == "speaking" and self._state("listening"))
        await asyncio.sleep(0.02)

    async def hold(self):
        self.mode = "holding"
        await asyncio.sleep(9)
        if self.mode == "holding":
            await self.say("Just getting them on the line for you.")

    async def resume_ai(self, line=None, note=None):
        if self.ended or self.mode == "bridged":
            return
        self.mode, self.transfer_wanted = "ai", False
        self.notes += [note] if note else []
        if line:
            await self.say(line)

    async def bridge(self, desk, name):
        self.mode, self.rep_name = "connecting", name
        await self.say(f"I've got {name} on the line for you now.")
        await asyncio.sleep(0.25)
        return not (self.ended or desk.closed) and self._person(desk, name)

    async def take_over(self, desk, name):
        return not self.ended and self.mode in ("ai", "holding") and self._person(desk, name)

    def _person(self, desk, name):
        self.mode, self.rep_tx, self.rep_name = "bridged", desk, name
        self._state("bridged")
        return True

    async def hand_back(self, line=None):
        if self.ended or self.mode != "bridged":
            return False
        await asyncio.sleep(0.05)
        self.mode, self.transfer_wanted, self.rep_tx = "ai", False, None
        self._state("listening")
        if line:
            await self.say(line)
        return True

    def feed(self, x):
        for tap in list(self.taps):
            tap(0, x)

    def take_levels(self):
        out, self.loud = self.loud, (0.0, 0.0)
        return out

    # what happens in the conversation -----------------------------------
    def hear(self, text):
        self.line("user", text)
        if wants_no_calls(text) and "do_not_call" not in self.flags:
            self.flags.add("do_not_call")
            self.hooks.on_no_calls(self)

    def answer(self, text, **metrics):
        self.metrics.append({**METRICS, **metrics})
        self.event("metrics", **self.metrics[-1])
        self.line("agent", text)

    async def agree(self):
        self.hear("Yes, put me through.")
        self.transfer_wanted = True
        await self.hooks.on_transfer(self, "agent")

    @property
    def said(self):
        return [t["text"] for t in self.transcript if t["role"] == "agent"]


class Customer:
    """A practice customer: the name says how it goes."""

    def __init__(self, voice, llm, lead):
        self.persona, self.closed = lead["name"], False

    async def on_event(self, data):
        pass

    async def run(self, session):
        session.hear("Hello?")
        await asyncio.sleep(0.1)


class Line:
    """The customer's side of a phone call."""
    ref = "the call"

    def __init__(self):
        self.closed, self.got = False, []

    async def on_event(self, data):
        self.got.append(data)

    async def hangup(self):
        self.closed = True


class Phones(PhoneProvider):
    """The phone network. Whoever is dialed rings until the scenario says something else."""
    label = "Test line"

    def __init__(self):
        self.ringing, self.dialed, self.stopped, self.transfers = {}, [], [], []
        self.problem, self.refuses, self.slow, self.can = "", None, 0, True

    def configured(self):
        return True

    @property
    def can_transfer(self):
        return self.can

    async def check(self):
        return self.problem

    async def dial(self, to_number, call_id):
        await asyncio.sleep(self.slow)
        self.dialed.append(to_number)
        if self.refuses:
            raise self.refuses
        self.ringing[to_number] = call_id
        return "ref " + call_id

    async def hangup(self, ref):
        self.stopped.append(ref)

    async def transfer(self, ref, to_number, call_id):
        if self.refuses:
            raise self.refuses
        self.transfers.append((ref, to_number, call_id))


class LLM:
    """Scores and summaries: fixed ones, or a function of the text."""

    def __init__(self):
        self.score = {"interest": 50, "stage": "discovery", "upset": False, "note": "Asks questions"}
        self.summary = {"summary": "They talked.", "outcome": "other", "interest": 45, "facts": ["Owns a house"], "objections": [], "next_step": "",
                        "callback_time": "", "callback_iso": ""}
        self.down, self.slow, self.asked, self.busy = False, 0.01, [], {"score": [0, 0], "note": [0, 0], "summary": [0, 0]}

    async def json(self, system, user, schema, slot=-1, max_tokens=400):
        kind = "score" if schema is LIVE_SCHEMA else "note" if schema is NOTE_SCHEMA else "summary"
        self.asked.append((kind, user))
        n = self.busy[kind]
        n[0] += 1
        n[1] = max(n)
        try:
            await asyncio.sleep(self.slow)
            if self.down:
                raise httpx.ConnectError("nobody there")
            d = getattr(self, "summary" if kind == "summary" else "score")
            return {"facts": [], **(d(user) if callable(d) else d)}
        finally:
            n[0] -= 1


class Services:
    up = True

    def status(self):
        return [{"name": "brain", "label": "Language model", "up": self.up, "restarts": 0}, {"name": "voice", "label": "Natural voice", "up": True, "restarts": 0}]


class Desk:
    """The audio connection of a person who has a call."""

    def __init__(self):
        self.closed, self.got = False, []

    def send_json(self, data):
        self.got.append(data)

    def close(self):
        self.closed = True


class Ear:
    """Somebody listening in."""

    def __init__(self):
        self.heard, self.over = [], 0

    def __call__(self, side, x):
        self.heard.append(side)

    def ended(self):
        self.over += 1


class Page:
    """Somebody's open dashboard. Writes down what it is told, and keeps its own picture of the calls from that."""

    def __init__(self, floor, name, role, available):
        self.floor, self.got, self.closed, self.calls = floor, [], False, {}
        self.client = Client(self, {"id": name.lower(), "name": name, "role": role})
        self.client.available = available
        floor.cc.clients.add(self.client)
        floor.cc.desks_changed()

    async def send_text(self, text):
        d = json.loads(text)
        self.got.append(d)
        t, c = d.pop("type"), self.calls.get(d.get("call_id"))
        d["type"] = t
        if t in ("call_started", "transfer_ringing"):
            self.calls[d["call"]["id"]] = json.loads(json.dumps(d["call"]))
        elif c and t == "state":
            c["state"] = d["state"]
        elif c and t == "line":
            c["transcript"][d["n"]:d["n"] + 1] = [{k: d[k] for k in ("role", "text", "t")}]
            c["last_line"] = c["transcript"][-1]
        elif c and t == "live":
            c.update({k: v for k, v in d.items() if k not in ("type", "call_id")})
        elif c and t == "mark":
            c["marks"].append(d["mark"])

    async def close(self, code=1000):
        self.closed = True

    def leave(self):
        self.floor.cc.clients.discard(self.client)
        self.client.task.cancel()
        self.floor.cc.desks_changed()

    def heard(self, type_, call_id=None):
        return [d for d in self.got if d["type"] == type_ and call_id in (None, d.get("call_id"), d.get("call", {}).get("id"))]

    def campaign(self, **like):
        """The campaign as this page shows it, once it looks like that."""
        c = (self.heard("campaign") or [{"campaign": {}}])[-1]["campaign"]
        return all(c.get(k) == v for k, v in like.items()) and c


class Floor:
    """A call centre in which nothing around it is real. Prints of calls.py that a scenario doesn't expect make it fail."""

    def __init__(self, expect=(), **settings):
        self.expect, self.settings = expect, settings

    async def __aenter__(self):
        self.path, self.log = config.DATA_DIR / f"floor-{new_id()}" / "cc.db", []
        LOG.set(self.log)
        self.db = DB(self.path)
        self.db.save_settings({"hours_enabled": False, "transfer_ring_s": 1, **self.settings})
        self.agent = self.db.q("SELECT * FROM agents ORDER BY created")[0]
        await GATE.get().wait()        # making all these databases takes seconds, and from here on time matters
        self.open()
        return self

    def open(self):
        """Start the app (again)."""
        self.phones, self.llm, self.services = Phones(), LLM(), Services()
        PHONES.set(self.phones)
        self.cc = CallCenter(self.db, self.llm, self.services)
        self.cc.ears, self.cc.voice = "ears", SimpleNamespace(natural=True)
        self.cc.start()
        self.owner = self.page("Owner")

    def kill(self):
        """The app is gone from one moment to the next."""
        for t in [*self.cc.tasks, *(c.task for c in self.cc.clients)]:
            t.cancel()
        self.db.con.close()

    def restart(self):
        self.kill()
        self.db = DB(self.path)
        self.open()

    async def __aexit__(self, *error):
        self.kill()
        strange = [x for x in self.log if not any(e in x for e in self.expect)]
        assert error[0] or not strange, strange

    def page(self, name, role="admin", available=False):
        return Page(self, name, role, available)

    def lead(self, name="Ann Lee", phone=None, **fields):
        n = self.db.one("SELECT COUNT(*) n FROM leads")["n"]
        return self.db.insert("leads", {"name": name, "phone": phone or f"+1555{2000000 + n}", **fields})

    def fresh(self, lead):
        return self.db.get("leads", lead["id"])

    async def ring(self, lead=None, **more):
        return await self.cc.dial(self.fresh(lead or self.lead()), self.agent, "phone", **more)

    async def picks_up(self, call_id):
        info = self.cc.answered(call_id)
        return info and await self.cc.begin(call_id, info["agent"], info["lead"], Line(), "phone", info["campaign_id"])

    async def call(self, lead=None, **more):
        return await self.picks_up(await self.ring(lead, **more))

    async def until(self, what, timeout=8):
        t = time.monotonic()
        while not (r := what()):
            assert time.monotonic() - t < timeout, "never happened"
            await asyncio.sleep(0.01)
        return r

    async def tick(self):
        """Until every call was looked at again, and the dashboards know."""
        n = len(self.owner.heard("levels"))
        await self.until(lambda: len(self.owner.heard("levels")) > n + 1)

    async def written(self, s):
        """The record of a call once its summary is there."""
        return await self.until(lambda: (r := self.db.get("calls", s if isinstance(s, str) else s.call_id)) and r["outcome"] not in ("live", "pending") and r)

    async def bridged(self, name="Nino Beridze"):
        """A customer who is talking with a specialist."""
        nino, desk, s = self.page(name, "retention", True), Desk(), await self.call()
        await s.agree()
        assert await self.cc.accept(nino.client, s.call_id, desk)
        return s, nino, desk

    def campaign(self, leads, **fields):
        c = self.db.insert("campaigns", {"name": "Spring", "agent_ids": [self.agent["id"]], "line": "phone", "concurrency": 3, "max_attempts": 2,
                                         "retry_min": 60, "status": "running", **fields})
        self.db.many("INSERT INTO campaign_leads(campaign_id,lead_id,pos,status0) VALUES(?,?,?,?)",
                     [(c["id"], l["id"], i, l["status"]) for i, l in enumerate(leads)])
        self.cc.campaign_changed()
        return c["id"]

    def row(self, cid, lead):
        return self.db.one("SELECT * FROM campaign_leads WHERE campaign_id=? AND lead_id=?", (cid, lead["id"]))

    def states(self, cid):
        return [r["state"] for r in self.db.q("SELECT state FROM campaign_leads WHERE campaign_id=? ORDER BY pos", (cid,))]


# ---------------------------------------------------------------------------- how a call starts
async def a_dial_that_is_answered_becomes_a_call():
    async with Floor() as f:
        lead = f.lead("Ann Lee", company="Acme", callback_at="Tuesday")
        call_id = await f.ring(lead)
        assert f.phones.dialed == [lead["phone"]] and f.cc.free_lines() == 14
        dial, = f.cc.dialing()
        assert dial == {"call_id": call_id, "agent_id": f.agent["id"], "agent_name": "Jessica", "lead_id": lead["id"], "lead_name": "Ann Lee",
                        "phone_text": "+1 555-200-0000", "campaign_id": None, "since": dial["since"]}
        s = await f.picks_up(call_id)
        await f.until(lambda: f.owner.heard("call_started"))
        assert f.owner.heard("dialing")[0]["dial"] == dial and not f.cc.pending and s.phone
        now = f.fresh(lead)
        assert (now["status"], now["attempts"], now["last_call_id"]) == ("calling", 1, call_id)
        live = f.cc.live[call_id]
        assert set(live.snapshot()) == LIVE and set(live.snapshot(True)) == LIVE | {"transcript", "marks", "trace", "lead"}
        assert live.snapshot(True)["lead"] == {"company": "Acme", "email": "", "notes": "", "last_summary": "", "extra": {}, "list": "", "attempts": 0,
                                               "callback_at": "Tuesday"}
        assert (live.snapshot()["line"], live.snapshot()["state"], live.snapshot()["phone_text"]) == (1, "listening", "+1 555-200-0000")


async def every_call_has_a_line_and_the_sixteenth_has_none():
    async with Floor() as f:
        sessions = [await f.call() for _ in range(15)]
        assert sorted(s.slot for s in sessions) == list(range(15))
        with pytest.raises(ValueError, match="All lines are busy"):
            await f.ring()
        with pytest.raises(RuntimeError, match="All lines are busy"):
            await f.cc.begin(new_id(), f.agent, {"name": "Me"}, Line(), "browser")
        await sessions[7].stop("caller hung up")
        call_id = await f.ring()                               # who rings has a line: nobody else can take it meanwhile
        with pytest.raises(RuntimeError, match="All lines are busy"):
            await f.cc.begin(new_id(), f.agent, {"name": "Me"}, Line(), "browser")
        assert (await f.picks_up(call_id)).slot == 7


async def a_call_that_cannot_start_leaves_nothing_behind():
    async with Floor() as f:
        a, b = f.lead("Ann"), f.lead("Ben", notes="breaks at the start")
        cid = f.campaign([])
        for lead in (a, b):
            f.db.x("INSERT INTO campaign_leads(campaign_id,lead_id,pos,next_at) VALUES(?,?,1,?)", (cid, lead["id"], time.time() + 999))
        f.cc.ears = "broken"
        with pytest.raises(RuntimeError):
            await f.call(a, campaign_id=cid)
        f.cc.ears = "ears"
        with pytest.raises(RuntimeError):
            await f.call(b, campaign_id=cid)
        await f.until(lambda: not f.cc.wrapping)
        assert not f.cc.live and f.cc.free_lines() == 15
        assert [f.fresh(l)["status"] for l in (a, b)] == ["failed", "no_answer"]
        assert [f.row(cid, l)["state"] for l in (a, b)] == ["pending", "pending"]


async def nobody_is_on_two_calls_at_once():
    async with Floor() as f:
        ann = f.lead("Ann")
        twin = f.lead("Ann again", ann["phone"])
        f.llm.slow = 0.5

        async def refused(lead):
            with pytest.raises(ValueError, match="on a call already"):
                await f.ring(lead)
        call_id = await f.ring(ann)
        f.db.update("leads", ann["id"], {"status": "new"})     # somebody saves the lead's card while it rings
        await refused(ann)
        await refused(twin)
        s = await f.picks_up(call_id)
        await refused(ann)
        s.hear("Hello?")
        await s.stop("caller hung up")
        await refused(twin)                                    # the summary isn't written yet
        await f.written(s)
        f.db.update("leads", ann["id"], {"status": "calling"})     # a card opened during the call brings this back: it locks nobody
        assert await f.ring(ann)


async def a_ringing_phone_can_be_stopped():
    async with Floor() as f:
        lead = f.lead(status="interested")
        cid = f.campaign([lead], status="paused")
        call_id = await f.ring(lead, campaign_id=cid)
        assert f.row(cid, lead)["state"] == "calling"
        await f.cc.hang_up(call_id, "Owner")
        assert f.phones.stopped == ["ref " + call_id] and not f.cc.pending
        assert (f.fresh(lead)["status"], f.fresh(lead)["attempts"]) == ("interested", 0)
        row = f.row(cid, lead)                                 # not at once again, they were stopped on purpose
        assert (row["state"], row["attempts"]) == ("pending", 0) and 3500 < row["next_at"] - time.time() < 3700
        assert f.cc.answered(call_id) is None and not f.db.get("calls", call_id)
        await f.until(lambda: f.owner.heard("dial_ended"))
        assert f.owner.heard("dial_ended")[0]["status"] == "cancelled"


async def stopped_while_the_provider_is_still_dialing():
    async with Floor() as f:
        f.phones.slow = 0.3
        lead = f.lead()
        dialing = asyncio.create_task(f.ring(lead))
        call_id = await f.until(lambda: next(iter(f.cc.pending), None))
        await f.cc.hang_up(call_id, "Owner")
        assert not f.phones.stopped                            # there is nothing to hang up yet
        await dialing
        assert f.phones.stopped == ["ref " + call_id] and f.fresh(lead)["status"] == "new"


async def dials_that_lead_to_nothing_are_written_down():
    async with Floor() as f:
        for status in ("no_answer", "busy", "failed"):
            lead = f.lead(status="callback")
            call_id = await f.ring(lead)
            f.cc.not_answered(call_id, status)
            rec = f.db.get("calls", call_id)
            assert (rec["outcome"], rec["duration"], rec["channel"]) == (status, 0, "phone") and f.fresh(lead)["status"] == status
        lead = f.lead()
        call_id = await f.ring(lead)
        f.db.update("leads", lead["id"], {"status": "won"})    # somebody decided about them in the meantime
        f.cc.not_answered(call_id, "no_answer")
        assert f.fresh(lead)["status"] == "won"
        f.phones.refuses = BadNumber("The number is not a valid phone number.")
        lead = f.lead()
        for _ in range(7):                                     # never a sign of an outage
            with pytest.raises(ValueError, match="not a valid"):
                await f.ring(lead)
            assert f.fresh(lead)["status"] == "wrong_number"
            lead = f.lead()
        assert not f.cc.refused


async def practice_customers_answer_or_not():
    async with Floor() as f:
        leads = [f.lead(name, practice=1) for name in ("keen", "no_answer", "busy_line")]
        for lead in leads:
            await f.cc.dial(lead, f.agent, "practice")
        await f.until(lambda: not f.cc.pending and not f.cc.live and not f.cc.wrapping)
        assert [f.fresh(l)["status"] for l in leads] == ["contacted", "no_answer", "busy"] and not f.phones.dialed
        with pytest.raises(ValueError, match="real phone line"):
            await f.ring(leads[0])
        with pytest.raises(ValueError, match="only calls practice leads"):
            await f.cc.dial(f.lead(), f.agent, "practice")


# ---------------------------------------------------------------------------- while it runs
async def dashboards_hear_of_everything_once():
    """What a page makes of the events must be what it would get by reloading."""
    async with Floor() as f:
        gio = f.page("Giorgi", "retention", True)
        s = await f.call()
        s.answer("Hey, is this Ann?")
        s.hear("Yes, who is this?")
        s.loud = (0.1, 0.02)
        f.llm.score = {**f.llm.score, "facts": ["Owns the house"]}
        f.cc.listen(s.call_id, "Owner", Ear())
        f.cc.listen(s.call_id, "Owner", Ear())                 # in a second window: still one name
        f.cc.note(s.call_id, "Mention the free quote", "Owner")
        await f.until(lambda: f.cc.live[s.call_id].score is not None and f.cc.live[s.call_id].note)
        await s.agree()
        desk = Desk()
        await f.until(lambda: gio.heard("transfer_ringing"))
        assert await f.cc.accept(gio.client, s.call_id, desk)
        s.line("human", "Hi Ann, Giorgi here.")
        await f.tick()
        page, now = f.owner.calls[s.call_id], json.loads(json.dumps(f.cc.live[s.call_id].snapshot(True)))
        for d in (page, now):
            d.pop("trace")
        assert page == now
        assert (now["mode"], now["person"], now["person_role"], now["listeners"], now["reply_ms"]) == ("bridged", "Giorgi", "specialist", ["Owner"], 600)
        assert (now["score"], now["stage"], now["note"], now["facts"]) == (85, "ready_for_specialist", "Asks questions", ["Owns the house"])
        assert now["transfer"] == {"status": "bridged", "since": now["transfer"]["since"], "to": "", "by": "Giorgi"} and now["needs"] is None
        assert [m["kind"] for m in now["marks"] if m["kind"] != "interest"] == ["note", "agreed", "ringing", "person"]
        assert {(m["value"], m["text"]) for m in now["marks"] if m["kind"] == "interest"} >= {(50, "Asks questions"), (85, "")}
        assert now["marks"][-1]["text"] == "Giorgi picked up" and f.db.get("calls", s.call_id)["marks"] == now["marks"]
        n = len(f.owner.got)
        await f.tick()
        assert {d["type"] for d in f.owner.got[n:]} <= {"levels", "today", "health"}       # nothing happens, nothing is said


async def a_specialist_whose_page_reconnects_keeps_the_call():
    async with Floor() as f:
        s, nino, desk = await f.bridged()
        nino.leave()
        assert not any(d["on_call"] for d in f.cc.desks())
        again = f.page("Nino Beridze", "retention", True)
        assert [d["on_call"] for d in f.cc.desks()] == [s.call_id] and [c["id"] for c in f.cc.call_of(again.client.user)] == [s.call_id]
        s.line("user", "Are you still there?")
        await f.until(lambda: again.heard("line", s.call_id))
        t = await f.call()
        await t.agree()                                        # another customer wants a person: Nino is busy
        assert not again.heard("transfer_ringing", t.call_id)
        assert await f.cc.give_back(nino.client, s.call_id) and not again.client.call_id      # her audio connection never broke


async def loudness_is_told_ten_times_a_second_and_saved():
    async with Floor() as f:
        s, t = await f.call(), await f.call()
        n = len(f.owner.heard("levels"))
        for _ in range(20):
            s.loud = (0.25, 0.001)                             # -12 dB, -60 dB
            await asyncio.sleep(0.1)
        got = f.owner.heard("levels")[n:]
        assert 15 <= len(got) <= 27 and set(got[-1]["calls"]) == {s.call_id, t.call_id}
        assert max(d["calls"][s.call_id][0] for d in got) == 100 and got[-1]["calls"][t.call_id] == [0, 0]
        live = f.cc.live[s.call_id].snapshot(True)["trace"]
        assert live["step"] == 0.1 and max(live["c"]) == 100 and max(live["a"]) == 0
        await s.stop("caller hung up")
        trace = f.db.get("calls", s.call_id)["trace"]
        assert trace["step"] == 0.25 and len(trace["c"]) == len(trace["a"]) >= 8 and max(trace["c"]) == 100
        assert [loudness(x) for x in (0, 0.0017783, 0.0211, 0.25119, 1)] == [0, 0, 50, 100, 100]


async def scoring_goes_one_call_at_a_time_and_hot_calls_first():
    async with Floor() as f:
        f.llm.slow = 0.25
        f.llm.score = lambda text: {"interest": 90 if "HOT" in text else 40, "stage": "discovery", "upset": False, "note": text[-20:]}
        sessions = [await f.call() for _ in range(5)]
        sessions[4].hear("HOT stuff")
        await f.until(lambda: f.cc.live[sessions[4].call_id].hot)
        for i, s in enumerate(sessions):
            s.hear(f"number {i}")
        n, scored = len(f.llm.asked), lambda: [text for kind, text in f.llm.asked[n:] if kind == "score"]
        await f.until(lambda: len(scored()) >= 5)
        assert f.llm.busy["score"][1] == 1 and "number 4" in scored()[0]
        assert len(set(scored()[:5])) == 5                    # and nobody is forgotten


async def who_wants_a_person_is_known_at_once():
    async with Floor() as f:
        f.llm.slow, f.llm.score = 0.4, {"interest": 25, "stage": "opening", "upset": False, "note": "Polite"}      # the model lags behind and is wrong
        a, b = await f.call(), await f.call()
        live = f.cc.live[a.call_id]
        a.answer("Want me to get a specialist on the line?")
        a.hear("Hm yes. I'd like to speak with a specialist.")
        assert (live.score, live.stage, live.hot) == (85, "ready_for_specialist", True)
        await f.tick()
        assert live.needs["why"] == "ready" and live.needs["level"] == 2       # although nobody is at the desk
        n = len(f.llm.asked)
        a.hear("And what does it cost?")
        await f.until(lambda: len(f.llm.asked) > n + 1)
        await f.tick()
        assert live.score == 85
        a.answer("Shall I put you through to a specialist now?")
        a.hear("No, not now, thanks.")
        await f.until(lambda: live.score == 25)
        await f.tick()
        assert f.cc.live[b.call_id].score is None and live.needs is None


async def scoring_a_long_call_remembers_how_it_began():
    async with Floor() as f:
        f.llm.score = {**f.llm.score, "facts": ["Owns the house", "Bill about $150 a month"]}
        s = await f.call()
        s.hear("I own the house.")
        await f.until(lambda: f.cc.live[s.call_id].facts)
        assert f.llm.asked[0][1] == "CUSTOMER: I own the house."
        s.transcript += [{"role": "agent", "text": "Let me tell you a little about how this works.", "t": 1}] * 60
        s.hear("Go on.")
        # Notes and scores run on separate clocks. Both can arrive on the same event-loop tick.
        def latest():
            return {kind: text for kind, text in f.llm.asked if text.endswith("CUSTOMER: Go on.")}
        await f.until(lambda: {"score", "note"} <= latest().keys())
        for text in latest().values():
            assert text.startswith("Said earlier in the call: Owns the house; Bill about $150 a month.\n\n")
            assert len(text) < 2750


async def interest_leaves_marks_when_it_moves():
    async with Floor() as f:
        s = await f.call()
        live = f.cc.live[s.call_id]

        async def says(interest, stage="discovery", upset=False):
            f.llm.score = {"interest": interest, "stage": stage, "upset": upset, "note": f"about {interest}"}
            live.scored_at = live.noted_at = 0
            s.hear("Well.")
            await f.until(lambda: live.score == interest and live.note == f"about {interest}")
            await f.tick()
            return live.trend, (live.needs or {}).get("why")
        assert await says(50) == (0, None)
        assert await says(53) == (0, None)
        assert await says(71) == (1, "interested")
        since = live.needs["since"]
        assert await says(72) == (1, "interested") and live.needs["since"] == since
        assert await says(88, "ready_for_specialist") == (1, "ready")
        assert await says(60, upset=True) == (-1, "upset") and live.hot       # once interesting, a call stays on the list
        s.flags.add("trouble")
        await f.tick()
        assert live.needs["why"] == "upset"
        assert await says(61) == (-1, "trouble") and live.needs["level"] == 1
        s.flags.clear()
        s.answer("Hm.", total_ms=3100)
        await f.tick()
        assert live.needs is None
        s.answer("Yes.", total_ms=4000)
        await f.tick()
        assert live.needs["why"] == "trouble"                  # two slow answers in a row
        marks = [m for m in live.marks if m["kind"] == "interest"]
        assert list(dict.fromkeys(m["value"] for m in marks)) == [50, 71, 88, 60]
        assert marks[0]["text"] == "about 50" or marks[1]["text"] == "about 50"      # whichever was ready first, the words are there
        assert [m["kind"] for m in live.marks if m["kind"] != "interest"] == ["trouble"]


async def a_refusal_counts_the_moment_it_is_said():
    async with Floor(expect=("summary failed",)) as f:
        f.llm.down = True                                      # nothing here may depend on the model
        words = "Take me off your list."
        ai, holding = await f.call(), await f.call()
        bridged, nino, _ = await f.bridged()
        g = f.page("Giorgi", "retention", True)
        await holding.agree()
        await asyncio.sleep(0.05)
        assert [s.mode for s in (ai, holding, bridged)] == ["ai", "holding", "bridged"]
        for s in (ai, holding, bridged):
            number = f.cc.live[s.call_id].rec["phone"]
            assert not f.db.is_dnc(number)
            f.db.update("leads", f.cc.live[s.call_id].rec["lead_id"], {"phone": "+15559999999"})      # somebody corrects the card during the call
            s.hear(words)
            assert f.db.is_dnc(number) and not f.db.is_dnc("+15559999999")
            assert (f.cc.live[s.call_id].score, f.cc.live[s.call_id].hot) == (0, False)
            assert f.cc.live[s.call_id].said_at is None and not f.cc.live[s.call_id].unread
        last = await f.call()
        last.last_words = "Never call me again"                # and hangs up
        number = f.cc.live[last.call_id].rec["phone"]
        f.db.delete("leads", f.cc.live[last.call_id].rec["lead_id"])
        await last.stop("caller hung up")
        assert f.db.is_dnc(number)
        assert [m["text"] for m in f.db.get("calls", ai.call_id)["marks"]] == ["Asked not to be called again"]
        g.leave()


async def a_refusal_beats_every_other_reading_of_the_call():
    async with Floor() as f:
        f.llm.summary = {**f.llm.summary, "outcome": "interested", "interest": 90, "callback_iso": f"{dt.datetime.now() + dt.timedelta(days=1):%Y-%m-%dT%H:%M}"}
        s, *_ = await f.bridged()
        lead = f.cc.live[s.call_id].lead
        s.hear("Don't call me again.")
        await s.stop("caller hung up")
        r = await f.written(s)
        assert (r["outcome"], r["score"], r["hot"], f.fresh(lead)["status"], f.fresh(lead)["callback_ts"]) == ("do_not_call", 0, 0, "do_not_call", None)
        # A score that was on its way when they said it does not count.
        f.llm.slow, f.llm.asked = 0.3, []
        s = await f.call()
        s.hear("Go on.")
        await f.until(lambda: f.llm.asked)
        s.hear("No. Never call me again.")
        await asyncio.sleep(0.6)
        assert (f.cc.live[s.call_id].score, f.cc.live[s.call_id].hot) == (0, False)
        f.llm.slow = 0.01
        # The model may understand what our pattern doesn't. That counts too, for the number we dialed.
        f.llm.summary = {**f.llm.summary, "outcome": "do_not_call"}
        s = await f.call()
        number = f.cc.live[s.call_id].rec["phone"]
        s.hear("I do not wish to hear from you people.")
        f.db.delete("leads", f.cc.live[s.call_id].rec["lead_id"])
        await s.stop("caller hung up")
        await f.written(s)
        assert f.db.is_dnc(number)


async def practice_and_rehearsals_block_nobody():
    async with Floor() as f:
        lead = f.lead("keen", practice=1)
        s = await f.cc.begin(new_id(), f.agent, lead, Line(), "practice")
        s.hear("Don't call me again.")
        await s.stop("caller hung up")
        await f.written(s)
        assert f.fresh(lead)["status"] == "do_not_call" and not f.db.is_dnc(lead["phone"])
        real = f.lead()
        s = await f.cc.begin(new_id(), f.agent, {k: v for k, v in real.items() if k != "id"}, Line(), "browser")
        s.hear("Don't call me again.")
        await s.stop("caller hung up")
        assert (await f.written(s))["outcome"] == "do_not_call"
        assert f.fresh(real)["status"] == "new" and not f.db.is_dnc(real["phone"])


async def supervisors_can_whisper_speak_and_listen():
    async with Floor() as f:
        s = await f.call()
        ear, other = Ear(), Ear()
        f.cc.listen(s.call_id, "Owner", ear)
        f.cc.listen(s.call_id, "Lena", other)
        s.feed(np.zeros(320, np.float32))
        await f.tick()
        assert ear.heard == other.heard == [0] and f.owner.calls[s.call_id]["listeners"] == ["Owner", "Lena"]
        f.cc.unlisten(s.call_id, other)
        f.cc.note(s.call_id, "Offer a call back", "Owner")
        await f.cc.say(s.call_id, "We are open on Sunday.", "Owner")
        await f.until(lambda: "We are open on Sunday." in s.said)
        assert s.notes == ["Offer a call back"]
        assert [(m["kind"], m["text"]) for m in f.cc.live[s.call_id].marks] == [("note", "Owner: Offer a call back"), ("said", "We are open on Sunday.")]
        assert await f.cc.take_over(f.owner.client, s.call_id, Desk())
        for act in (lambda: f.cc.note(s.call_id, "x", "Lena"), lambda: f.cc.say(s.call_id, "x", "Lena"), lambda: f.cc.transfer(s.call_id)):
            with pytest.raises(ValueError, match="Owner has this call now"):
                r = act()
                await r
        await s.stop("caller hung up")
        assert (ear.over, other.over) == (1, 0)
        with pytest.raises(ValueError, match="already over"):
            f.cc.note(s.call_id, "x", "Lena")
        f.cc.unlisten(s.call_id, ear)


# ---------------------------------------------------------------------------- handover to a person
async def the_first_to_pick_up_gets_the_call():
    async with Floor() as f:
        nino, gio, busy = f.page("Nino Beridze", "retention", True), f.page("Giorgi", "retention", True), f.page("Lena", "retention")
        s = await f.call()
        assert s.desk                                          # the agent may offer a specialist
        await s.agree()
        for p in (nino, gio, f.owner):
            r, = await f.until(lambda: p.heard("transfer_ringing"))
            assert r["to"] == "" and set(r["call"]) == LIVE | {"transcript", "marks", "trace", "lead"} and r["call"]["needs"]["text"] == "Ringing the desk"
        assert [c["id"] for c in f.cc.ringing(nino.client.user)] == [s.call_id] and s.mode == "holding"
        desks = Desk(), Desk()
        got = await asyncio.gather(f.cc.accept(nino.client, s.call_id, desks[0]), f.cc.accept(gio.client, s.call_id, desks[1]))
        assert got == [True, False] and s.mode == "bridged" and s.rep_name == "Nino" and s.rep_tx is desks[0]
        assert f.cc.ringing(gio.client.user) == [] and {d["name"]: d["on_call"] for d in f.cc.desks()} == {"Nino Beridze": s.call_id, "Giorgi": None}
        await f.until(lambda: gio.heard("transfer_bridged"))
        assert gio.heard("transfer_accepted")[0]["by"] == "Nino Beridze"
        n = len(gio.heard("line")) + len(gio.heard("live"))
        s.line("human", "Hi, Nino here.")
        await f.until(lambda: any(d["text"] == "Hi, Nino here." for d in nino.heard("line")))
        await f.tick()
        assert len(gio.heard("line")) + len(gio.heard("live")) == n       # it isn't Giorgi's call
        await f.cc.desk_left(nino.client, s.call_id, hung_up=True)
        r = await f.written(s)
        assert (r["outcome"], r["score"], r["hot"], r["end_reason"], r["transfer_status"], r["transferred_to"]) == \
            ("transferred", 80, 1, "Nino Beridze ended the call", "bridged", "Nino Beridze")
        assert s.tx.closed and desks[0].closed and desks[0].got[-1] == {"type": "ended", "reason": "Nino Beridze ended the call"}
        assert nino.client.call_id is None and nino.heard("call_ended")[0]["bridged"]
        await f.until(lambda: nino.heard("call_summary"))
        assert not gio.heard("call_summary") and not busy.heard("call_ended")


async def one_specialist_is_rung_before_everybody():
    async with Floor(transfer_ring_s=2) as f:
        nino, gio = f.page("Nino", "retention", True), f.page("Giorgi", "retention", True)
        s, t = await f.call(), await f.call()
        await f.cc.transfer(s.call_id, gio.client.id)          # answers too late
        await f.cc.transfer(t.call_id, gio.client.id)          # declines
        await f.until(lambda: len(gio.heard("transfer_ringing")) == 2)
        assert f.cc.live[s.call_id].changing()["needs"]["text"] == "Ringing Giorgi" and s.said == [calls.GETTING_THEM]
        assert not nino.heard("transfer_ringing") and f.cc.ringing(nino.client.user) == [] and len(f.cc.ringing(gio.client.user)) == 2
        since = f.cc.live[s.call_id].needs["since"]
        f.cc.decline(gio.client, t.call_id)
        r, = await f.until(lambda: nino.heard("transfer_ringing", t.call_id), 0.5)
        assert r["to"] == "" and len(gio.heard("transfer_ringing", t.call_id)) == 1      # who declined isn't rung again
        t0 = f.cc.live[s.call_id].transfer["since"]
        await f.until(lambda: nino.heard("transfer_ringing", s.call_id) and len(gio.heard("transfer_ringing", s.call_id)) == 2)
        assert 0.9 < time.time() - t0 < 1.4
        needs = f.cc.live[s.call_id].changing()["needs"]
        assert (needs["text"], needs["since"]) == ("Ringing the desk", since)
        assert await f.cc.accept(gio.client, s.call_id, Desk())      # better late than never


async def nobody_waits_for_a_desk_that_cannot_answer():
    async with Floor(transfer_ring_s=30) as f:
        async def off_hold(s):
            await f.until(lambda: s.mode == "ai" and calls.NOBODY_FREE in s.said, 0.6)
        one = f.page("Nino", "retention", True)
        s = await f.call()
        await s.agree()
        await f.tick()
        f.cc.decline(one.client, s.call_id)
        await off_hold(s)
        assert "call them back" in s.notes[-1]
        await s.agree()                                        # they insist: it rings again
        await f.tick()
        one.client.available = False
        f.cc.desks_changed()
        await off_hold(s)
        one.client.available = True
        t = await f.call()
        await s.agree()
        await t.agree()
        assert await f.cc.accept(one.client, t.call_id, Desk())      # their only specialist takes the other one
        await off_hold(s)
        two = f.page("Lena", "retention", True)
        await s.agree()
        await f.tick()
        assert s.mode == "holding"
        two.leave()
        await off_hold(s)
        assert f.db.get("calls", s.call_id)["transfer_status"] == "missed" and f.owner.heard("transfer_missed")
        await s.agree()                                        # nobody there at all
        await off_hold(s)
        assert f.cc.live[s.call_id].needs["text"] == "Nobody picked up"


async def a_supervisor_can_still_save_a_missed_handover():
    async with Floor() as f:
        f.page("Nino", "retention", True)
        s = await f.call()
        await s.agree()
        await f.until(lambda: f.owner.heard("transfer_missed"))
        assert 0.9 < time.time() - f.cc.live[s.call_id].rec["started"] < 1.6
        desk = Desk()
        assert await f.cc.take_over(f.owner.client, s.call_id, desk) and s.rep_name == "my colleague"
        live = f.cc.live[s.call_id].changing()
        assert (live["person"], live["person_role"], live["needs"], live["transfer"]["status"]) == ("Owner", "supervisor", None, "bridged")
        await f.cc.desk_left(f.owner.client, s.call_id, hung_up=True)
        r = await f.written(s)
        assert (r["outcome"], r["transfer_status"], r["transferred_to"]) == ("transferred", "bridged", "Owner")


async def the_customer_hangs_up_while_the_desk_rings():
    async with Floor(transfer_ring_s=30) as f:
        nino, s = f.page("Nino", "retention", True), await f.call()
        await s.agree()
        await f.until(lambda: nino.heard("transfer_ringing"))
        await s.stop("caller hung up")
        c, = await f.until(lambda: nino.heard("transfer_cancelled"))
        assert c["why"] == "The customer hung up"
        assert not await f.cc.accept(nino.client, s.call_id, Desk()) and nino.client.call_id is None
        r = await f.written(s)
        assert (r["transfer_status"], r["hot"], r["outcome"]) == ("missed", 1, "other")


async def the_customer_hangs_up_during_the_introduction():
    async with Floor() as f:
        nino, desk, s = f.page("Nino", "retention", True), Desk(), await f.call()
        await s.agree()
        joining = asyncio.create_task(f.cc.accept(nino.client, s.call_id, desk))
        await f.until(lambda: s.mode == "connecting")
        await s.stop("caller hung up")
        assert not await joining and desk.closed and nino.client.call_id is None
        r = await f.written(s)
        assert (r["transfer_status"], r["transferred_to"]) == ("missed", "") and not s.notes


async def a_dropped_connection_does_not_cost_the_customer():
    async with Floor(max_call_min=1) as f:
        s, nino, desk = await f.bridged()
        f.cc.live[s.call_id].desk = (nino.client, desk, "specialist", time.time() - 300)      # they have talked for five minutes
        nino.leave()
        await f.cc.desk_left(nino.client, s.call_id, hung_up=False)
        await f.until(lambda: s.said[-1] == calls.LOST_THEM)
        live = f.cc.live[s.call_id].changing()
        assert s.mode == "ai" and not s.ended and not s.tx.closed and live["person"] == "" and "call them back" in s.notes[-1]
        assert (live["needs"]["why"], live["needs"]["text"], live["needs"]["level"]) == ("missed", "Nino Beridze was cut off", 2)
        assert 355 < s.max_call_s < 370                        # the agent still has its minute
        mark = f.cc.live[s.call_id].marks[-1]
        assert mark["kind"] == "missed" and mark["text"].startswith("Nino Beridze lost the connection")
        gio = f.page("Giorgi", "retention", True)              # and it can go on from there
        await s.agree()
        assert await f.cc.accept(gio.client, s.call_id, Desk())
        await f.cc.desk_left(nino.client, s.call_id, hung_up=False)      # an old connection says goodbye once more
        assert s.mode == "bridged" and gio.client.call_id == s.call_id


async def a_customer_whose_specialist_was_cut_off_is_owed_a_call():
    async with Floor() as f:
        for outcome, becomes in (("other", "callback"), ("not_interested", "not_interested")):
            f.llm.summary = {**f.llm.summary, "outcome": outcome}
            s, nino, _ = await f.bridged()
            s.hear("Hello Nino.")
            await f.cc.desk_left(nino.client, s.call_id, hung_up=False)
            await s.stop("caller hung up")                     # before anybody could agree on anything
            r = await f.written(s)
            assert (r["outcome"], r["transfer_status"], f.db.get("leads", r["lead_id"])["status"]) == (becomes, "missed", becomes)
            await f.until(lambda: nino.heard("call_summary", s.call_id))       # it is still Nino's customer
            nino.leave()


async def a_specialist_who_is_gone_before_the_introduction_ends():
    async with Floor() as f:
        for hung_up in (True, False):
            nino, desk, s = f.page("Nino", "retention", True), Desk(), await f.call()
            await s.agree()
            joining = asyncio.create_task(f.cc.accept(nino.client, s.call_id, desk))
            await f.until(lambda: s.mode == "connecting")
            desk.close()
            await f.cc.desk_left(nino.client, s.call_id, hung_up)
            assert not await joining
            await f.until(lambda: s.said[-1] == calls.LOST_THEM)
            assert s.mode == "ai" and not s.ended and f.cc.live[s.call_id].needs["why"] == "missed" and nino.client.call_id is None
            nino.leave()
        # The browser is gone, but nobody says so: the introduction itself finds out.
        nino, desk, s = f.page("Nino", "retention", True), Desk(), await f.call()
        await s.agree()
        joining = asyncio.create_task(f.cc.accept(nino.client, s.call_id, desk))
        await f.until(lambda: s.mode == "connecting")
        desk.closed = True
        assert not await joining and nino.client.call_id is None
        await f.until(lambda: s.said[-1] == calls.LOST_THEM)
        assert not await f.cc.accept(nino.client, s.call_id, desk)      # nor does a dead connection get another call
        # A supervisor who jumps in while the introduction is still being broken off keeps the call.
        gio, desk, mine, s = f.page("Giorgi", "retention", True), Desk(), Desk(), await f.call()
        await s.agree()
        joining = asyncio.create_task(f.cc.accept(gio.client, s.call_id, desk))
        await f.until(lambda: s.mode == "connecting")
        desk.close()
        await f.cc.desk_left(gio.client, s.call_id, hung_up=False)
        await f.until(lambda: s.mode == "ai")
        assert await f.cc.take_over(f.owner.client, s.call_id, mine) and not joining.done()
        assert not await joining and s.mode == "bridged" and not mine.closed and f.owner.client.call_id == s.call_id


async def a_supervisor_takes_a_call_and_gives_it_back():
    async with Floor() as f:
        s, desk = await f.call(), Desk()
        assert await f.cc.take_over(f.owner.client, s.call_id, desk) and s.mode == "bridged"
        lena = f.page("Lena")
        assert not await f.cc.take_over(lena.client, s.call_id, Desk())
        f.owner.client.call_id, held = s.call_id, f.cc.live[s.call_id].changing()
        assert (held["person"], held["person_role"], held["transfer"]) == ("Owner", "supervisor", None)
        assert not await f.cc.give_back(lena.client, s.call_id)
        assert await f.cc.give_back(f.owner.client, s.call_id) and s.mode == "ai"
        await f.until(lambda: s.said == [calls.MY_TURN])
        assert [(m["kind"], m["text"]) for m in f.cc.live[s.call_id].marks] == [("person", "Owner took over"), ("back", "Owner gave the call back")]
        assert f.owner.client.call_id is None and not await f.cc.give_back(f.owner.client, s.call_id)
        assert await f.cc.take_over(lena.client, s.call_id, Desk())
        await f.cc.desk_left(lena.client, s.call_id, hung_up=False)
        await f.until(lambda: s.said[-1] == calls.SAME_AGENT)
        s.hear("Bye.")
        await s.hang_up("agent ended call")
        r = await f.written(s)
        assert (r["outcome"], r["transfer_status"], r["transferred_to"], r["end_reason"]) == ("other", "", "", "agent ended call")


async def taking_over_while_the_desk_rings_is_the_handover():
    async with Floor(transfer_ring_s=30) as f:
        nino, s = f.page("Nino", "retention", True), await f.call()
        await s.agree()
        await f.until(lambda: nino.heard("transfer_ringing"))
        assert await f.cc.take_over(f.owner.client, s.call_id, Desk())
        a, = await f.until(lambda: nino.heard("transfer_accepted"))
        assert a["by"] == "Owner" and f.cc.live[s.call_id].transfer["status"] == "bridged"
        await f.tick()
        assert s.mode == "bridged" and s.said == []            # the ring is really over
        assert f.cc.live[s.call_id].hold.done()                # or the agent would keep them company twice, the next time it rings
        assert f.db.get("calls", s.call_id)["transferred_to"] == "Owner"


async def a_handover_can_be_called_off():
    async with Floor(transfer_ring_s=30) as f:
        nino, s, t = f.page("Nino", "retention", True), await f.call(), await f.call()
        await s.agree()
        await t.agree()
        await f.until(lambda: len(nino.heard("transfer_ringing")) == 2 and s.mode == t.mode == "holding")
        with pytest.raises(ValueError, match="being called already"):
            await f.cc.transfer(s.call_id)
        await f.cc.cancel_ring(s.call_id, "Owner")
        t.hear("Actually, no.")
        f.cc.on_stay(t)
        await f.until(lambda: s.mode == t.mode == "ai" and len(nino.heard("transfer_cancelled")) == 2)
        assert [d["why"] for d in nino.heard("transfer_cancelled")] == ["Owner stopped the handover", "The customer changed their mind"]
        await f.until(lambda: s.said == [calls.CALLED_OFF])
        assert t.said == [] and [f.db.get("calls", x.call_id)["transfer_status"] for x in (s, t)] == ["", ""]
        with pytest.raises(ValueError, match="isn't ringing any more"):
            await f.cc.cancel_ring(s.call_id, "Owner")


async def a_supervisor_asks_for_a_specialist_but_nobody_is_free():
    async with Floor() as f:
        s, gone = await f.call(), f.page("Nino", "retention", True)
        assert not s.desk                                      # nobody was there when it began: the agent offers call backs only
        gone.leave()
        for to in (None, gone.client.id):
            with pytest.raises(ValueError, match="Nobody is free at the desk" if not to else "isn't free any more"):
                await f.cc.transfer(s.call_id, to)
        await f.tick()
        assert s.said == [] and s.mode == "ai" and not s.transfer_wanted and not f.cc.live[s.call_id].transfer      # the customer noticed nothing


async def the_backup_phone_takes_over_when_nobody_is_at_a_desk():
    async with Floor(expect=("phone transfer failed",), transfer_phone="+15558880000") as f:
        async def moved(answered=None, by_supervisor=False):
            s = await f.call()
            s.hear("Hello?")
            assert s.desk
            if by_supervisor:
                await f.cc.transfer(s.call_id)
            else:
                await s.agree()
            n = len(f.phones.transfers)
            await f.until(lambda: len(f.phones.transfers) > n or f.phones.transfers and f.phones.transfers[-1][2] == s.call_id)
            assert f.phones.transfers[-1] == ("the call", "+15558880000", s.call_id) and s.mode == "connecting"
            assert f.cc.live[s.call_id].changing()["transfer"]["by"] == "+1 555-888-0000" and f.cc.live[s.call_id].needs is None
            if answered is not None:
                f.cc.phone_transfer_ended(s.call_id, answered)
            await s.stop("caller hung up")                     # that is what it looks like when Twilio takes the call away from us
            return s
        r = await f.written(await moved())
        assert (r["outcome"], r["transfer_status"], r["transferred_to"], r["end_reason"]) == ("transferred", "phone", "+15558880000", "Handed over by phone")
        f.cc.phone_transfer_ended(r["id"], True)
        assert f.db.get("calls", r["id"])["outcome"] == "transferred"
        for early in (True, False):                            # nobody picks it up: we learn that before or after the summary
            s = await moved(answered=False if early else None, by_supervisor=early)
            assert early == (calls.GETTING_THEM in s.said)
            r = await f.written(s)
            if not early:
                f.cc.phone_transfer_ended(s.call_id, False)
                r = f.db.get("calls", s.call_id)
            assert (r["outcome"], r["transfer_status"], r["hot"], f.db.get("leads", r["lead_id"])["status"]) == ("callback", "missed", 1, "callback")
            assert r["marks"][-1]["text"] == "Nobody picked up the backup phone"
        s = await f.call()                                     # and Twilio may refuse
        f.phones.refuses = RuntimeError("no")
        await s.agree()
        await f.until(lambda: calls.NOBODY_FREE in s.said)
        await s.stop("caller hung up")
        r = await f.written(s)
        assert (r["transfer_status"], r["transferred_to"], r["end_reason"]) == ("missed", "", "caller hung up")
        f.phones.refuses, f.phones.can = None, False
        assert not (await f.call()).desk


async def specialists_only_see_what_is_theirs():
    async with Floor(transfer_ring_s=30) as f:
        nino, s, t = f.page("Nino", "retention", True), await f.call(), await f.call()
        s.hear("Hello?")
        await f.tick()
        assert {d["type"] for d in nino.got} == {"desks"}
        await s.agree()
        t.hear("Hello?")
        await f.tick()
        assert {d.get("call_id") or d["call"]["id"] for d in nino.got if d["type"] not in ("desks", "levels")} == {s.call_id}
        assert nino.heard("levels") and all(set(d["calls"]) == {s.call_id} for d in nino.heard("levels"))
        assert not nino.heard("health") and not nino.heard("today") and not nino.heard("campaign")


# ---------------------------------------------------------------------------- after a call
def soon(days=1, zone="America/New_York"):
    """A time as the model writes it down. Our test numbers are in New York."""
    return f"{dt.datetime.now(ZoneInfo(zone)) + dt.timedelta(days=days):%Y-%m-%dT%H:%M}"


def about(ts, days):
    return ts and abs(ts - time.time() - days * 86400) < 90


async def what_people_decide_beats_the_summary():
    async with Floor() as f:
        f.llm.slow, then = 0.25, time.time() + 5 * 86400
        f.llm.summary = {**f.llm.summary, "outcome": "interested", "interest": 75, "callback_time": "tomorrow at four", "callback_iso": soon()}
        sessions = [await f.call() for _ in range(5)]
        plain, won, verdict, moved, gone = [f.cc.live[s.call_id].lead for s in sessions]
        for s in sessions:
            s.hear("Call me tomorrow at four.")
            await s.stop("caller hung up")
        f.db.update("leads", won["id"], {"status": "won"})
        f.db.update("calls", sessions[2].call_id, {"disposition": "follow_up"})
        f.db.update("leads", verdict["id"], {"status": "callback", "callback_ts": then})
        f.db.update("leads", moved["id"], {"callback_at": "Friday", "callback_ts": then})
        f.db.delete("leads", gone["id"])
        assert [(await f.written(s))["outcome"] for s in sessions] == ["interested"] * 5
        now = f.fresh(plain)
        assert (now["status"], now["score"], now["callback_at"]) == ("interested", 75, "tomorrow at four") and about(now["callback_ts"], 1)
        assert f.fresh(won)["status"] == "won"
        assert (f.fresh(verdict)["status"], f.fresh(verdict)["callback_ts"]) == ("callback", then)
        assert (f.fresh(moved)["status"], f.fresh(moved)["callback_at"], f.fresh(moved)["callback_ts"]) == ("interested", "Friday", then)
        assert f.llm.busy["summary"][1] == 1                   # one after the other


async def a_voicemail_says_whether_a_message_was_left():
    async with Floor() as f:
        then = time.time() + 86400
        for left in (True, False):
            lead = f.lead(status="callback", score=64, last_summary="Wants a quote", callback_at="tomorrow", callback_ts=then)
            s = await f.call(lead)
            s.hear("Please leave a message after the tone.")
            s.flags |= {"voicemail", "message_left"} if left else {"voicemail"}
            await s.stop("voicemail")
            r = await f.written(s)
            assert r["summary"] == f"Voicemail picked up; the agent {'left its message' if left else 'hung up without leaving a message'}."
            assert r["outcome"] == "voicemail" and [m["kind"] for m in r["marks"]] == ["voicemail"] * (1 + left)
            now = f.fresh(lead)                                # what we knew about them still holds
            assert [now[k] for k in ("status", "score", "last_summary", "callback_at", "callback_ts")] == ["voicemail", 64, "Wants a quote", "tomorrow", then]
        s = await f.call(lead := f.lead())
        await s.stop("no response")
        assert (await f.written(s))["outcome"] == "no_response" and f.fresh(lead)["status"] == "no_answer"
        s = await f.call(lead := f.lead())
        s.hear("The number you have dialed is not in service.")
        s.flags.add("dead_number")
        await s.stop("number not in service")
        assert (await f.written(s))["summary"] == "A recording said that this number is not in service."
        assert f.fresh(lead)["status"] == "wrong_number" and f.cc.why_not(f.fresh(lead), "phone") and not f.llm.asked


async def a_summary_waits_for_the_model():
    async with Floor(expect=("summary failed",)) as f:
        f.llm.down, lead = True, f.lead()
        s = await f.call(lead)
        s.hear("Hello?")
        await s.stop("caller hung up")
        await f.until(lambda: f.log)
        assert f.db.get("calls", s.call_id)["outcome"] == "pending" and f.fresh(lead)["status"] == "calling"
        f.llm.down = False
        assert (await f.written(s))["summary"] == "They talked." and f.fresh(lead)["status"] == "contacted"


async def agreed_times_are_by_the_customers_clock():
    async with Floor() as f:
        tokyo = "Asia/Tokyo"
        for iso, days in ((soon(2, tokyo), 2), (soon(-1, tokyo), None), (soon(200, tokyo), None), ("Tuesday", None), ("", None)):
            f.llm.summary = {**f.llm.summary, "outcome": "callback", "callback_time": "at four", "callback_iso": iso}
            s = await f.call(lead := f.lead(tz=tokyo))
            s.hear("Call me then.")
            await s.stop("caller hung up")
            await f.written(s)
            now = f.fresh(lead)
            assert (now["status"], now["callback_at"]) == ("callback", "at four") and (about(now["callback_ts"], days) if days else now["callback_ts"] is None)
        there = dt.datetime.now(ZoneInfo(tokyo))
        assert f.llm.asked[-1][1].startswith(f"Call on {there:%A, %B} {there.day} {there.year}, {there:%H}:")


async def conflicting_callback_date_stays_unscheduled():
    async with Floor() as f:
        iso = soon(2)
        different_day = dt.datetime.fromisoformat(iso) + dt.timedelta(days=1)
        requested = different_day.strftime("%A at noon")
        f.llm.summary = {**f.llm.summary, "outcome": "callback", "callback_time": requested,
                         "callback_iso": iso, "next_step": "Call on the wrong date."}
        s = await f.call(lead := f.lead())
        s.hear(f"Call me {requested}.")
        await s.stop("caller hung up")
        record = await f.written(s)
        assert f.fresh(lead)["callback_ts"] is None
        assert record["callback_at"] == requested and "Confirm" in record["next_step"]


async def nothing_is_lost_when_the_app_dies():
    async with Floor() as f:
        talking, refused, ended, silent, ringing = leads = [f.lead() for _ in range(5)]
        cid = f.campaign(leads, concurrency=5)
        await f.until(lambda: len(f.phones.ringing) == 5)
        a, b, c, _ = [await f.picks_up(f.phones.ringing[l["phone"]]) for l in leads[:4]]
        a.hear("Yes, I own the house.")
        b.hear("Never call me again.")
        c.hear("Not now, thanks.")
        f.llm.slow = 9
        await c.stop("caller hung up")
        f.restart()
        assert f.db.is_dnc(refused["phone"])
        camp = f.cc.current_campaign()
        assert camp["status"] == "paused" and "restarted" in camp["problem"]
        await f.cc.finish_open_calls()
        assert [f.db.get("calls", s.call_id)["outcome"] for s in (a, b, c)] == ["other", "do_not_call", "other"]
        assert [f.fresh(l)["status"] for l in leads] == ["contacted", "do_not_call", "contacted", "new", "new"]
        assert f.states(cid) == ["done", "done", "done", "pending", "pending"]
        await asyncio.sleep(0.6)
        assert not f.phones.dialed                             # nobody is called until somebody says so
        f.db.update("campaigns", cid, {"status": "running", "problem": ""})
        f.cc.campaign_changed()
        await f.until(lambda: f.phones.dialed == [silent["phone"], ringing["phone"]])


async def closing_ends_every_call_politely():
    async with Floor(transfer_ring_s=60) as f:
        ringing = await f.ring(lead := f.lead())
        bridged, _, desk = await f.bridged()
        f.page("Giorgi", "retention", True)
        ai, held, left = await f.call(), await f.call(), await f.call()
        practice = await f.cc.begin(new_id(), f.agent, f.lead("keen", practice=1), Line(), "practice")
        for s in (ai, held, bridged, practice):
            s.hear("Hello.")
        await held.agree()
        await asyncio.sleep(0.05)
        assert held.mode == "holding"
        left.last_words, left.slow, number = "Never call me again.", 1, f.cc.live[left.call_id].rec["phone"]
        hanging_up = asyncio.create_task(left.stop("caller hung up"))        # we are still working out what they said last
        t = time.monotonic()
        await f.cc.stop()
        assert time.monotonic() - t < 3 and not f.cc.live and not f.cc.pending and not f.cc.wrapping and hanging_up.done()
        assert f.db.is_dnc(number) and f.db.get("calls", left.call_id)["end_reason"] == "caller hung up"
        assert [s.said[-1:] == [calls.CLOSING] for s in (ai, held, bridged, practice)] == [True, True, False, False]
        assert f.phones.stopped == ["ref " + ringing] and f.fresh(lead)["status"] == "new"
        assert desk.closed and desk.got == [{"type": "ended", "reason": "The app was closed"}]
        for s in (ai, held, bridged, practice):
            r = f.db.get("calls", s.call_id)
            assert s.tx.closed and r["end_reason"] == "The app was closed" and r["summary"] == "They talked."
        with pytest.raises(ValueError, match="closing"):
            await f.ring()


async def closing_in_a_hurry():
    async with Floor() as f:
        busy, idle = await f.call(), await f.call()
        for s in (busy, idle):
            s.hear("Hello.")
        busy.say = lambda text: asyncio.sleep(30)                 # it is still in the middle of a long sentence
        t = time.monotonic()
        await f.cc.stop(hurry=True)
        assert time.monotonic() - t < 4 and all(s.tx.closed for s in (busy, idle)) and idle.said[-1:] == [calls.CLOSING]


async def closing_does_not_wait_forever():
    async with Floor() as f:
        f.llm.slow, stuck = 99, await f.call()
        stuck.hear("Hello?")

        async def hangs():
            await asyncio.sleep(99)
        stuck.tx.hangup = hangs
        done = await f.call()
        done.hear("Hello?")
        t = time.monotonic()
        await f.cc.stop()
        assert time.monotonic() - t < 21
        assert f.db.get("calls", done.call_id)["outcome"] == "pending"      # the next start writes it up
        f.restart()
        await f.cc.finish_open_calls()
        assert {f.db.get("calls", s.call_id)["summary"] for s in (done, stuck)} == {"They talked."}


async def health_says_how_fast_and_how_well():
    async with Floor() as f:
        s = await f.call()
        await f.ring()
        for i in range(1, 251):                                # only the last 200 count
            s.answer("Sure.", total_ms=i * 10, turn_ms=i, llm_ms=i * 2, tts_ms=i * 3)
        h = f.cc.health()
        assert h["replies"] == {"n": 200, "p50": 1500, "p95": 2400, "listen": 150, "think": 300, "speak": 450}
        assert (h["ready"], h["voice"], h["lines"]) == (True, "natural", {"max": 15, "live": 1, "dialing": 1}) and len(h["services"]) == 2
        f.services.up, f.cc.voice.natural = False, False
        assert not f.cc.ready and f.cc.health()["voice"] == "clear"
        f.services.up, n = True, len(f.owner.heard("health"))
        f.cc.health_changed()
        await f.until(lambda: len(f.owner.heard("health")) == n + 1, 0.3)
        await f.until(lambda: f.owner.heard("health")[-1]["health"]["gpu"], 16)      # and every few seconds by itself
        assert f.owner.got[-1]["type"] != "today" or f.owner.heard("today")[-1]["today"]["answered"] == 1


# ---------------------------------------------------------------------------- campaigns
def paused(f, cid):
    return f.db.get("campaigns", cid)["status"] == "paused" and f.db.get("campaigns", cid)["problem"]


def resume(f, cid):
    f.db.update("campaigns", cid, {"status": "running", "problem": ""})
    f.cc.campaign_changed()


async def a_campaign_calls_everybody_in_order_and_ends():
    async with Floor() as f:
        leads = [f.lead() for _ in range(6)]
        cid, nums = f.campaign(leads, concurrency=2), [l["phone"] for l in leads]

        async def ends(i, status=None):
            if status:
                return f.cc.not_answered(f.phones.ringing[nums[i]], status)
            s = await f.picks_up(f.phones.ringing[nums[i]])
            s.hear("Hello?")
            await s.stop("caller hung up")
            await f.written(s)
        await f.until(lambda: f.phones.dialed == nums[:2])
        await asyncio.sleep(0.6)
        assert f.phones.dialed == nums[:2]                     # two lines are two lines
        await ends(1, "no_answer")
        row = f.row(cid, leads[1])
        assert (row["state"], row["attempts"]) == ("pending", 1) and 3500 < row["next_at"] - time.time() <= 3600
        await f.until(lambda: f.phones.dialed == nums[:3])
        stats = f.cc.campaign_stats(f.db.get("campaigns", cid))
        assert stats["states"] == {"waiting": 3, "retry": 1, "calling": 2, "done": 0, "skipped": 0} and stats["total"] == 6
        assert stats["outcomes"] == {"no_answer": 1} and stats["next_retry"] == row["next_at"] and not stats["waiting_for_hours"]
        f.db.x("UPDATE campaign_leads SET next_at=? WHERE next_at>0", (time.time() - 1,))
        await ends(0)
        await f.until(lambda: f.phones.dialed == [*nums[:3], nums[1]])       # a second try comes before new people
        await ends(1, "busy")
        assert f.row(cid, leads[1])["state"] == "done"         # that was their last one
        f.db.update("campaigns", cid, {"concurrency": 4})      # more lines while it runs
        f.cc.campaign_changed()
        await f.until(lambda: f.phones.dialed[4:] == nums[3:])
        for i in (2, 3, 4, 5):
            await ends(i)
        last = await f.until(lambda: f.owner.campaign(status="finished"))
        assert last["states"]["done"] == 6 and last["outcomes"] == {"no_answer": 1, "busy": 1, "other": 5} and last["ended"]
        assert f.cc.current_campaign() is None and not f.cc.running_campaign()


async def a_campaign_leaves_alone_who_is_dealt_with():
    async with Floor() as f:
        now = time.time()
        won, settled, deleted, blocked, later, crossed, tired, busy, back, plain = leads = [
            f.lead(status="callback" if i in (5, 8) else "new", callback_ts=now - 60 if i == 8 else None) for i in range(10)]
        for i in range(3):
            f.db.insert("calls", {"phone": tired["phone"], "channel": "phone", "started": now - 80000 + i, "duration": 0, "outcome": "no_answer"})
        for i in range(9):                                     # what never rang doesn't count
            f.db.insert("calls", {"phone": plain["phone"], "channel": "phone", "started": now - 80000 + i, "duration": 0, "outcome": "failed"})
        await f.ring(f.lead("Somebody at the same number", busy["phone"]))
        cid = f.campaign(leads, status="paused", concurrency=9)
        f.db.x("UPDATE campaign_leads SET attempts=1 WHERE lead_id=?", (crossed["id"],))
        f.db.update("leads", won["id"], {"status": "won"})
        f.db.update("leads", settled["id"], {"status": "not_interested"})
        f.db.delete("leads", deleted["id"])
        f.db.add_dnc(blocked["phone"], "Asked by mail")
        f.db.update("leads", later["id"], {"callback_ts": now + 7200})
        f.phones.dialed.clear()
        resume(f, cid)
        await f.until(lambda: len(f.phones.dialed) == 2 and f.states(cid).count("pending") == 3)
        assert f.phones.dialed == [back["phone"], plain["phone"]]
        assert f.states(cid) == ["skipped", "done", "skipped", "skipped", "pending", "done", "pending", "pending", "calling", "calling"]
        assert f.row(cid, later)["next_at"] == now + 7200 and abs(f.row(cid, tired)["next_at"] - (now + 6400)) < 1
        assert 50 < f.row(cid, busy)["next_at"] - now < 70


async def somebody_who_asked_for_a_call_back_gets_it():
    async with Floor() as f:
        lead, f.llm.summary = f.lead(), {**f.llm.summary, "outcome": "callback", "callback_time": "tomorrow", "callback_iso": soon()}
        cid = f.campaign([lead], max_attempts=1)

        async def talks():
            s = await f.picks_up(await f.until(lambda: f.phones.ringing.pop(lead["phone"], None)))
            s.hear("Call me tomorrow.")
            await s.stop("caller hung up")
            await f.written(s)

        def due(**card):
            f.db.x("UPDATE campaign_leads SET next_at=?", (time.time() - 1,))
            f.db.update("leads", lead["id"], card)
            f.cc.campaign_changed()
        await talks()
        row = f.row(cid, lead)
        assert row["state"] == "pending" and about(row["next_at"], 1) and row["next_at"] == f.fresh(lead)["callback_ts"]
        due(callback_ts=time.time() + 172800)                  # somebody moves it by a day
        await f.until(lambda: about(f.row(cid, lead)["next_at"], 2))
        assert len(f.phones.dialed) == 1
        due(callback_ts=time.time() - 1)                       # the time has come
        await f.until(lambda: len(f.phones.dialed) == 2)
        await talks()
        due(callback_ts=None)                                  # somebody crosses it out
        await f.until(lambda: f.db.get("campaigns", cid)["status"] == "finished")
        assert f.states(cid) == ["done"] and len(f.phones.dialed) == 2


async def everybody_is_called_by_their_own_clock():
    there = dt.datetime.now(ZoneInfo("Asia/Tokyo"))
    clock = {k: f"{there + dt.timedelta(hours=h):%H:%M}" for k, h in (("hours_start", -1), ("hours_end", 1))}
    async with Floor(hours_enabled=True, hours_days=list(range(7)), **clock) as f:
        ny, tokyo, ny2 = leads = [f.lead(tz=z) for z in ("America/New_York", "Asia/Tokyo", "America/New_York")]
        assert [f.cc.open_now(l) for l in leads] == [False, True, False]
        cid = f.campaign(leads)
        await f.until(lambda: f.phones.dialed == [tokyo["phone"]])
        camp = await f.until(lambda: f.owner.campaign(waiting_for_hours=True))
        opens = dt.datetime.fromtimestamp(camp["opens_at"], ZoneInfo("America/New_York"))
        assert f"{opens:%H:%M}" == clock["hours_start"] and 0 < camp["opens_at"] - time.time() < 86400 and f.states(cid).count("pending") == 2
        f.db.save_settings({"hours_enabled": False})
        f.cc.campaign_changed()
        await f.until(lambda: f.phones.dialed == [tokyo["phone"], ny["phone"], ny2["phone"]])
        assert not f.cc.campaign_stats(f.db.get("campaigns", cid))["waiting_for_hours"]


async def a_campaign_pauses_when_calls_would_go_wrong():
    async with Floor(expect=("paused",)) as f:
        leads = [f.lead() for _ in range(3)]
        f.services.up = False
        cid = f.campaign(leads)
        await f.until(lambda: f.cc.trouble_since)
        f.services.up = True                                   # the model is back before it matters
        await f.until(lambda: len(f.phones.dialed) == 1)
        f.services.up = False
        await f.until(lambda: f.cc.trouble_since)
        f.cc.trouble_since -= 61
        why = await f.until(lambda: paused(f, cid))
        assert why.startswith("The language model isn't running")
        await f.until(lambda: not f.cc.pending)                # whoever rang would have picked up for nothing
        assert [(l["status"], l["attempts"]) for l in map(f.fresh, leads)] == [("new", 0)] * 3 and f.states(cid) == ["pending"] * 3
        await f.until(lambda: [d["campaign"]["problem"] for d in f.owner.heard("campaign") if d.get("error") == why] == [why])
        f.services.up, f.phones.problem, f.cc.check_at, n = True, "The public address can't be reached.", 0, len(f.phones.dialed)
        assert await f.cc.line_problem("phone") == f.phones.problem and not await f.cc.line_problem("practice")
        resume(f, cid)
        await f.until(lambda: f.cc.trouble_since)
        f.cc.trouble_since -= 61
        f.cc.check_at = 0
        assert await f.until(lambda: paused(f, cid)) == f.phones.problem and len(f.phones.dialed) == n
        newer = f.campaign([], status="paused")
        assert f.cc.current_campaign()["id"] == cid            # a page that loads now can still resume it, even after a restart
        f.restart()
        assert f.cc.current_campaign()["id"] == cid
        await f.cc.stop_campaign(cid)
        assert f.cc.current_campaign()["id"] == newer


async def refused_dials_are_not_the_leads_fault():
    async with Floor(expect=("paused",)) as f:
        leads = [f.lead(status="interested" if i == 1 else "new") for i in range(7)]
        f.phones.refuses = RuntimeError("Twilio doesn't accept the login.")
        cid = f.campaign(leads, concurrency=1)
        assert await f.until(lambda: paused(f, cid)) == "5 calls in a row could not be placed. Twilio doesn't accept the login."
        assert len(f.phones.dialed) == 5 and f.states(cid) == ["pending"] * 7
        assert [(l["status"], l["attempts"]) for l in map(f.fresh, leads[:2])] == [("new", 0), ("interested", 0)]
        assert f.db.one("SELECT SUM(attempts) n, MAX(next_at) t FROM campaign_leads") == {"n": 0, "t": 0}
        assert f.db.one("SELECT COUNT(*) n FROM calls WHERE outcome='failed'")["n"] == 5
        f.phones.refuses = None
        resume(f, cid)
        await f.until(lambda: len(f.phones.dialed) == 6)
        assert f.phones.dialed[5] == leads[0]["phone"] and not f.cc.refused


async def calls_that_vanish_pause_the_campaign():
    async with Floor(expect=("paused",)) as f:
        leads = [f.lead() for _ in range(6)]
        cid = f.campaign(leads, concurrency=4)
        await f.until(lambda: len(f.phones.ringing) == 4)
        a, b, c, d = list(f.phones.ringing.values())
        f.cc.not_answered(a, "lost")                           # picked up, says Twilio, but we never got the sound
        f.cc.pending[b]["t"] -= 80                             # and nobody ever told us about these
        f.cc.pending[c]["t"] -= 80
        assert "3 calls in a row went out" in await f.until(lambda: paused(f, cid))
        await f.until(lambda: not f.cc.pending)
        assert {"ref " + x for x in (b, c, d)} <= set(f.phones.stopped)
        assert {(l["status"], l["attempts"]) for l in map(f.fresh, leads)} == {("new", 0)} and f.states(cid) == ["pending"] * 6


async def stopping_a_campaign_also_stops_the_phones():
    async with Floor() as f:
        leads = [f.lead() for _ in range(5)]
        cid = f.campaign(leads, concurrency=3)
        await f.until(lambda: len(f.phones.ringing) == 3)
        s = await f.picks_up(f.phones.ringing[leads[0]["phone"]])
        s.hear("Hello?")
        f.phones.slow = 0.4                                    # the next request is still on its way when somebody presses Stop
        f.db.update("campaigns", cid, {"concurrency": 4})
        f.cc.campaign_changed()
        late = await f.until(lambda: next((c for c, p in f.cc.pending.items() if p["lead"]["id"] == leads[3]["id"]), None))
        await f.cc.stop_campaign(cid)
        assert not f.cc.pending and len(f.phones.stopped) == 2 and not s.ended
        await f.until(lambda: "ref " + late in f.phones.stopped)
        assert [(l["status"], l["attempts"]) for l in map(f.fresh, leads[1:])] == [("new", 0)] * 4
        await f.until(lambda: f.owner.campaign(status="stopped"))
        await s.stop("caller hung up")
        await f.written(s)
        assert f.states(cid) == ["done"] + ["pending"] * 4
        await asyncio.sleep(0.6)
        assert len(f.phones.dialed) == 4


async def a_campaign_without_agents_pauses():
    async with Floor(expect=("paused",)) as f:
        cid = f.campaign([f.lead()], agent_ids=["gone", "gone too"])
        assert "were deleted" in await f.until(lambda: paused(f, cid))


async def practice_campaigns_need_no_phone_line_and_no_calling_hours():
    async with Floor(hours_enabled=True, hours_days=[], transfer_ring_s=60) as f:
        f.phones.problem = "Twilio isn't set up yet."
        leads = [f.lead(n, practice=1) for n in ("keen", "no_answer", "busy_line")]
        cid = f.campaign([*leads, f.lead()], line="practice", concurrency=4, max_attempts=1)
        await f.until(lambda: f.db.get("campaigns", cid)["status"] == "finished", 14)
        assert f.states(cid) == ["done", "done", "done", "skipped"] and not f.phones.dialed
        assert [f.fresh(l)["status"] for l in leads] == ["contacted", "no_answer", "busy"]


# ---------------------------------------------------------------------------- all at once
class Day:
    """People who do what they like on 15 lines while everything around them fails now and then."""

    def __init__(self, f, seed):
        self.f, self.rnd, self.jobs, self.wrong, self.refused, self.odd = f, random.Random(seed), set(), [], set(), {}
        self.lines = []
        self.leads = [f.lead() for _ in range(200)]
        self.cid = f.campaign(self.leads, concurrency=9, max_attempts=3, retry_min=0.01, status="paused")

    def go(self, coro):
        t = asyncio.create_task(coro)
        self.jobs.add(t)
        return t

    def chance(self, p):
        return self.rnd.random() < p

    def pause(self, *seconds):
        return asyncio.sleep(self.rnd.uniform(*seconds))

    def open(self):
        """Everybody comes to work."""
        f, dial = self.f, self.f.phones.dial

        async def checked(number, call_id):
            if f.db.is_dnc(number):
                self.wrong.append(f"{number} must not be called")
            return await dial(number, call_id)
        f.phones.dial = checked
        resume(f, self.cid)
        for job in (self.network(), self.office(), self.trouble(), *(self.caller() for _ in range(4)),
                    *(self.specialist(n) for n in ("Nino", "Giorgi", "Lena")), *(self.supervisor(n) for n in ("Owner", "Dana"))):
            self.go(job)

    async def close(self):
        """Everybody stops where they are, as if the power were gone."""
        jobs, self.jobs = self.jobs, set()
        for t in jobs:
            t.cancel()
        self.wrong += [repr(e) for e in await asyncio.gather(*jobs, return_exceptions=True)
                       if e is not None and not isinstance(e, asyncio.CancelledError)]

    async def network(self):
        while True:
            await asyncio.sleep(0.03)
            for number, call_id in list(self.f.phones.ringing.items()):
                if self.chance(0.12):
                    del self.f.phones.ringing[number]
                    if self.chance(0.75):
                        self.go(self.customer(call_id))
                    else:
                        self.f.cc.not_answered(call_id, self.rnd.choice(("no_answer", "busy", "failed", "lost")))

    async def caller(self):
        """Somebody who dials by hand as long as there is a line."""
        while True:
            await self.pause(0.05, 0.3)
            with contextlib.suppress(ValueError):
                if lead := self.f.fresh(self.rnd.choice(self.leads)):
                    await self.f.cc.dial(lead, self.f.agent, "phone")

    async def customer(self, call_id):
        if s := await self.f.picks_up(call_id):
            await self.talk(s, self.f.cc.live[call_id].rec["phone"])

    async def talk(self, s, number=None):
        for _ in range(self.rnd.randint(1, 14)):
            await self.pause(0.02, 0.5)
            if s.ended:
                return
            what = self.rnd.randrange(10)
            if what < 3:
                s.hear("Well, I own the house.")
            elif what < 5 and s.mode in ("ai", "holding"):
                s.answer("I see.", total_ms=self.rnd.choice((500, 4000)))
            elif what < 8 and s.mode == "ai" and not s.transfer_wanted:
                await s.agree()
            elif what == 8 and s.mode == "holding":
                f = self.f
                s.hear("Actually, no.")
                f.cc.on_stay(s)
            elif what == 9 and self.chance(0.3):
                s.flags.add(self.rnd.choice(("trouble", "voicemail")))
            elif what == 9 and self.chance(0.4):
                s.hear("Never call me again.")
                self.refused.add(number)
        if self.chance(0.1):
            s.last_words = "Take me off your list."
            self.refused.add(number)
        await asyncio.shield(s.stop("caller hung up") if self.chance(0.7) else s.hang_up("agent ended call"))

    async def specialist(self, name):
        while True:
            page = self.f.page(name, "retention", True)
            for _ in range(self.rnd.randint(4, 15)):
                await self.pause(0.05, 0.4)
                if self.chance(0.1):
                    page.client.available = not page.client.available
                    self.f.cc.desks_changed()
                if page.client.available and (ringing := self.f.cc.ringing(page.client.user)):
                    call_id = self.rnd.choice(ringing)["id"]
                    if self.chance(0.25):
                        self.f.cc.decline(page.client, call_id)
                    else:
                        await self.at_the_desk(page.client, call_id, self.f.cc.accept)
            page.leave()

    async def at_the_desk(self, client, call_id, take):
        """The connection of a person with a call, handled the way ws_desk of server.py does."""
        cc, desk, refused = self.f.cc, Desk(), False

        async def join():
            nonlocal refused
            if not await take(client, call_id, desk):
                refused = True
                desk.close()
        joining, until = self.go(join()), time.monotonic() + self.rnd.choice((0, 0.05, 0.2, 0.6, 1.5))
        try:
            while not desk.closed and time.monotonic() < until:
                await asyncio.sleep(0.02)
            if joining.done() and self.chance(0.4) and await cc.give_back(client, call_id):
                desk.close()
        finally:
            desk.close()
            if not refused:
                await cc.desk_left(client, call_id, self.chance(0.5))

    async def supervisor(self, name):
        cc, me = self.f.cc, self.f.page(name).client
        while True:
            await self.pause(0.05, 0.3)
            if not (ids := [*cc.live, *cc.pending]):
                continue
            call_id, what = self.rnd.choice(ids), self.rnd.randrange(8)
            with contextlib.suppress(ValueError):
                if what == 0:
                    await self.at_the_desk(me, call_id, cc.take_over)
                elif what == 1:
                    cc.note(call_id, "Ask about the roof", name)
                elif what == 2:
                    await cc.say(call_id, "We are open on Sunday.", name)
                elif what < 5:
                    await cc.transfer(call_id, self.rnd.choice((None, *(d["id"] for d in cc.desks()))))
                elif what == 5:
                    await cc.cancel_ring(call_id, name)
                elif what == 6 and self.chance(0.3):
                    await cc.hang_up(call_id, name)
                elif what == 7 and call_id in cc.live:
                    ear = Ear()
                    cc.listen(call_id, name, ear)
                    await self.pause(0.1, 0.4)
                    cc.unlisten(call_id, ear)

    async def office(self):
        """Edits cards, notes results and starts calls of its own."""
        f, db = self.f, self.f.db
        while True:
            await self.pause(0.03, 0.2)
            lead, what = self.rnd.choice(self.leads), self.rnd.randrange(9)
            if what == 0:
                db.update("leads", lead["id"], {"status": self.rnd.choice(("new", "interested", "callback", "won", "not_interested"))})
            elif what == 1:
                db.update("leads", lead["id"], {"callback_ts": self.rnd.choice((None, time.time() + 1, time.time() + 86400))})
            elif what == 2 and self.chance(0.2):
                db.delete("leads", lead["id"])
            elif what == 3 and (r := db.one("SELECT id, lead_id FROM calls WHERE duration>0 ORDER BY RANDOM() LIMIT 1")):
                db.update("calls", r["id"], {"disposition": "lost"})
                db.update("leads", r["lead_id"], {"status": "lost"})
            elif what == 4:
                db.save_settings({"interest_threshold": self.rnd.choice((40, 70)), "transfer_ring_s": self.rnd.choice((1, 2)),
                                  "transfer_phone": self.rnd.choice(("", "+15558880000"))})
            elif what == 5:
                db.update("campaigns", self.cid, {"concurrency": self.rnd.randint(4, 13)})
                f.cc.campaign_changed()
            elif what == 6:
                with contextlib.suppress(ValueError):
                    await f.cc.dial(f.lead("keen", practice=1), f.agent, "practice")
            elif what == 7:
                with contextlib.suppress(RuntimeError):
                    self.go(self.talk(await f.cc.begin(new_id(), f.agent, {"name": "Me"}, Line(), "browser")))
            elif what == 8 and paused(f, self.cid):
                resume(f, self.cid)

    async def trouble(self):
        """Things break, and work again a little later."""
        f = self.f
        while True:
            await self.pause(0.2, 0.8)
            what = self.rnd.randrange(5)
            f.llm.down, f.services.up, f.phones.problem = what == 0, what != 1, "The address is gone." if what == 2 else ""
            f.phones.refuses = {3: RuntimeError("no"), 4: BadNumber("not a number")}.get(what) if self.chance(0.5) else None
            f.phones.can = self.chance(0.7)
            f.cc.check_at = 0

    def look(self):
        """What must hold at any moment, or again within two seconds."""
        cc, now, odd = self.f.cc, time.monotonic(), set()
        self.lines.append(len(cc.live))
        calls_ = [(l.rec["phone"], l.slot) for l in cc.live.values() if l.rec["channel"] == "phone"]
        slots, numbers = [l.slot for l in cc.live.values()], [p for p, _ in calls_] + [
            i["lead"]["phone"] for i in cc.pending.values() if i["line"] == "phone"]
        if len(set(slots)) < len(slots) or len(cc.live) + len(cc.pending) > config.MAX_CALLS or len(set(numbers)) < len(numbers):
            self.wrong.append(f"lines: {slots}, dialing {len(cc.pending)}, numbers {sorted(numbers)}")
        for call_id, l in cc.live.items():
            ring, mode = l.transfer and l.transfer["status"], l.session.mode
            odd |= {(call_id, what) for what, so in {
                "talks with nobody": mode == "bridged" and not l.desk, "is held for nothing": mode == "holding" and ring != "ringing",
                "rings while the agent talks on": ring == "ringing" and mode != "holding", "is over": l.session.ended,
                "is being connected with nobody": mode == "connecting" and not l.desk and ring != "connecting",
                "has somebody who is elsewhere": l.desk and l.desk[0].call_id != call_id,
                "waits for a desk too long": ring == "ringing" and time.time() - l.transfer["since"] > l.transfer["ring_s"] + 0.3}.items() if so}
        odd |= {(c.desk_name, "is busy with nothing") for c in cc.clients if c.call_id and not (
            c.call_id in cc.live and cc.live[c.call_id].desk and cc.live[c.call_id].desk[0] is c)}
        busy = {l.rec["lead_id"] for l in cc.live.values()} | {i["lead"]["id"] for i in cc.pending.values()} | {r["lead_id"] for r in cc.wrapping.values()}
        odd |= {(r["id"], f"{r['what']} says calling") for r in self.f.db.q("""SELECT id, 'the lead' what FROM leads WHERE status='calling'
                UNION SELECT lead_id, 'the campaign' FROM campaign_leads WHERE state='calling'""") if r["id"] not in busy}
        self.odd = {k: self.odd.get(k, now) for k in odd}
        self.wrong += [f"{k} for {now - t:.1f} s" for k, t in self.odd.items() if now - t > 2]

    async def runs(self, seconds):
        self.open()
        until = time.monotonic() + seconds
        while time.monotonic() < until and not self.wrong:
            await asyncio.sleep(0.05)
            self.look()
            self.wrong += [repr(t.exception()) for t in self.jobs if t.done() and not t.cancelled() and t.exception()]
        await self.close()
        assert not self.wrong, self.wrong[:3]


async def a_busy_day_leaves_nobody_behind(seconds=5, seed=7):
    async with Floor(expect=("summary failed", "_score_next", "_note_next", "phone transfer failed", "paused"), transfer_ring_s=1) as f:
        day = Day(f, seed)
        await day.runs(seconds)
        f.restart()                                            # the app crashes at noon,
        await f.cc.finish_open_calls()
        day.look()
        assert not day.odd, day.odd
        await day.runs(seconds)
        f.llm.down, f.services.up, page, t = False, True, f.owner, time.monotonic()
        await f.cc.stop()                                      # and somebody closes it while everybody is on the phone
        left = {i: (l.session.mode, l.session.ended, l.rec["channel"], l.rec["started"] - time.time(), l.end_reason) for i, l in f.cc.live.items()}
        assert time.monotonic() - t < 21, time.monotonic() - t
        assert not left and not f.cc.pending and not any(c.call_id for c in f.cc.clients), (
            left, [(i, p["line"], p["t"] - time.time()) for i, p in f.cc.pending.items()], [c.call_id for c in f.cc.clients], time.monotonic() - t)
        await asyncio.sleep(0.05)
        rows = {r["id"]: r for r in f.db.q("SELECT * FROM calls")}
        started, ended = [sorted(x) for x in ([d["call"]["id"] for d in page.heard("call_started")], [d["call_id"] for d in page.heard("call_ended")])]
        assert started == ended
        for call_id in started:                                # what the page made of the events is what was saved
            assert page.calls[call_id]["transcript"] == rows[call_id]["transcript"] and page.calls[call_id]["marks"] == rows[call_id]["marks"]
        f.restart()
        await f.cc.finish_open_calls()
        day.look()
        assert not day.odd and not day.wrong, [*day.odd, *day.wrong]
        assert not f.db.q("SELECT id FROM calls WHERE outcome IN ('live','pending') OR ended IS NULL")
        assert not [n for n in day.refused - {None} if not f.db.is_dnc(n)]
        return f"{len(rows)} calls, lines {sum(day.lines) / len(day.lines):.1f}", {r["transfer_status"] for r in rows.values()}


SCENARIOS = [v for k, v in list(globals().items()) if asyncio.iscoroutinefunction(v) and v.__module__ == __name__]
RESULTS = {}


@pytest.fixture(scope="module")
def results():
    """All of them at once, which is a busy floor in itself."""
    async def one(f):
        try:
            await f()
        except BaseException as e:
            return e

    async def everything():
        GATE.set(asyncio.Barrier(len(SCENARIOS)))
        return await asyncio.gather(*(asyncio.create_task(one(f)) for f in SCENARIOS))
    with pytest.MonkeyPatch.context() as mp:
        for name, value in {"CallSession": Session, "PracticeCustomer": Customer, "provider": PHONES.get, "ANALYSIS_GAP_S": 0.3,
                            "read_gpu": lambda: {"name": "A card", "used_mb": 9000, "total_mb": 10240, "temp_c": 61}}.items():
            mp.setattr(calls, name, value)
        mp.setattr(calls, "print", lambda *a, **k: LOG.get().append(" ".join(map(str, a))), raising=False)
        mp.setattr(DB, "_tidy", lambda self: None)             # it would open the files again
        yield dict(zip([f.__name__ for f in SCENARIOS], asyncio.run(everything())))
        gc.collect()                                           # only this closes the databases of threads that have ended
        for folder in config.DATA_DIR.glob("floor-*"):
            shutil.rmtree(folder, ignore_errors=True)


@pytest.mark.parametrize("name", [f.__name__ for f in SCENARIOS])
def test_floor(results, name):
    if results[name]:
        raise results[name]


# ---------------------------------------------------------------------------- without a floor
def test_calling_hours():
    def at(text, zone="America/New_York"):
        return dt.datetime.strptime(text, "%Y-%m-%d %H:%M").replace(tzinfo=ZoneInfo(zone)).timestamp()

    def opens(now, zone="America/New_York", **settings):
        s = {**DEFAULT_SETTINGS, **settings}
        return next_open(s, zone, now)
    sat, sun = at("2026-12-26 12:00"), at("2026-12-27 12:00")
    assert opens(sat) == sat and opens(at("2026-12-26 08:59")) == at("2026-12-26 09:00")
    assert opens(at("2026-12-26 19:00")) == opens(sun) == at("2026-12-28 09:00")      # closed on Sunday
    assert opens(sun, hours_days=[6]) == sun and opens(sat, hours_days=[5], hours_end="12:00") == at("2027-01-02 09:00")
    assert opens(sat, hours_days=[]) is None and opens(sat, hours_enabled=False, hours_days=[]) == sat
    assert opens(at("2026-12-26 12:00", "Asia/Tokyo")) == at("2026-12-26 09:00")      # 22:00 the evening before in New York
    night = {"hours_start": "18:00", "hours_end": "03:00", "hours_days": [4]}         # Friday evening, until Saturday at three
    assert opens(at("2026-12-26 02:59"), **night) == at("2026-12-26 02:59")
    assert opens(at("2026-12-26 03:00"), **night) == at("2027-01-01 18:00") and opens(at("2026-12-25 12:00"), **night) == at("2026-12-25 18:00")
    assert opens(at("2026-12-27 04:00"), hours_start="00:00", hours_end="00:00", hours_days=[6]) == at("2026-12-27 04:00")
    here = dt.datetime(2026, 12, 26, 12).timestamp()                                  # by this computer's clock, wherever that is
    assert next_open({**DEFAULT_SETTINGS, "hours_local": False}, "Asia/Tokyo", here) == next_open(DEFAULT_SETTINGS, "", here) == here


def test_small_things(monkeypatch):
    assert [spoken_name(n) for n in ("Owner", "Nino Beridze", "admin", "Giorgi")] == ["my colleague", "Nino", "my colleague", "Giorgi"]
    assert agreed_time("2026-13-45T99:99", None) is None and agreed_time(soon(), None)
    out = SimpleNamespace(stdout="NVIDIA GeForce RTX 3080, 9120, 10240, 61\n")
    monkeypatch.setattr(calls.subprocess, "run", lambda *a, **k: out)
    assert read_gpu() == {"name": "NVIDIA GeForce RTX 3080", "used_mb": 9120, "total_mb": 10240, "temp_c": 61}
    for out.stdout in ("", "NVIDIA-SMI has failed because it couldn't communicate with the driver\n", "A card, [N/A], [N/A], 40\n"):
        assert read_gpu() is None

    def missing(*a, **k):
        raise FileNotFoundError
    monkeypatch.setattr(calls.subprocess, "run", missing)
    assert read_gpu() is None


@pytest.fixture
def twilio(monkeypatch):
    """Twilio, answering what the test tells it to. Collects what it was asked."""
    for k, v in {"TWILIO_ACCOUNT_SID": "AC1", "TWILIO_AUTH_TOKEN": "secret", "TWILIO_FROM_NUMBER": "+15550001111", "PUBLIC_URL": "https://x.example"}.items():
        monkeypatch.setattr(config, k, v)
    p, p.asked = TwilioProvider(), []

    def answer(r):
        p.asked.append((r.method, str(r.url), dict(httpx.QueryParams(r.content.decode()))))
        out = p.answer(r) if callable(p.answer) else p.answer
        if isinstance(out, Exception):
            raise out
        return out
    p.answer = httpx.Response(201, json={"sid": "CA7"})
    p.http = httpx.AsyncClient(transport=httpx.MockTransport(answer))
    return p


def test_twilio_calls_and_transfers(twilio):
    async def go():
        assert await twilio.dial("+15552223333", "c1") == "CA7"
        await twilio.hangup("CA7")
        await twilio.transfer("CA7", "+15554445555", "c1")
        await twilio.hangup(None)
    asyncio.run(go())
    (_, url, dial), (_, url2, end), (_, _, move) = twilio.asked
    assert url.endswith("/Accounts/AC1/Calls.json") and (dial["To"], dial["From"], dial["Timeout"]) == ("+15552223333", "+15550001111", "25")
    assert 'url="wss://x.example/twilio/stream"' in dial["Twiml"] and 'value="c1"' in dial["Twiml"]
    assert dial["StatusCallback"] == "https://x.example/twilio/status?call_id=c1"
    assert url2.endswith("/Calls/CA7.json") and end == {"Status": "completed"}
    assert 'action="https://x.example/twilio/dialed?call_id=c1"' in move["Twiml"] and ">+15554445555</Dial>" in move["Twiml"]
    assert "call you back" in twilio.after_transfer(False) and "Say" not in twilio.after_transfer(True)
    assert [twilio.result({"CallStatus": s}) for s in ("busy", "no-answer", "canceled", "completed", "failed", "")] == \
        ["busy", "no_answer", "no_answer", "lost", "failed", "failed"]


def test_twilio_says_what_is_wrong(twilio):
    async def why(answer, kind=RuntimeError):
        twilio.answer = answer
        with pytest.raises(kind) as e:
            await twilio.dial("+1", "c1")
        assert type(e.value) is kind
        return str(e.value)

    async def go():
        assert "internet connection" in await why(httpx.ConnectError("no route"))
        assert "TWILIO_AUTH_TOKEN" in await why(httpx.Response(401, json={"message": "Authenticate"}))
        assert await why(httpx.Response(400, json={"code": 21211, "message": "The 'To' number is not valid."}), BadNumber) == "The 'To' number is not valid."
        assert await why(httpx.Response(400, json={"code": 20003, "message": "No money left."})) == "No money left."
        assert "problem right now" in await why(httpx.Response(503, text="<html>"))
        twilio.answer = httpx.Response(200, text=telephony.PING)
        assert await twilio.check() == "" and twilio.asked[-1][1] == "https://x.example/twilio/ping"
        twilio.answer = httpx.Response(200, text="another app")
        assert "doesn't lead to this app" in await twilio.check()
        twilio.answer = httpx.ConnectTimeout("nobody")
        assert "can't be reached" in await twilio.check()
        config.PUBLIC_URL = ""
        assert (await twilio.check()).startswith("Twilio isn't set up yet.") and twilio.can_transfer
    asyncio.run(go())


def test_a_line_that_twilio_does_not_end_is_closed_anyway(twilio):
    class Socket:
        closed, sent = 0, []

        async def send_text(self, text):
            self.sent.append(json.loads(text))

        async def close(self):
            self.closed += 1

    async def go():
        ws = Socket()
        tx = TwilioTransport(ws, twilio)
        tx.ref, tx.stream_sid = "CA7", "MZ1"
        await tx.send_audio(np.zeros(160, np.int16))
        twilio.answer = httpx.ConnectError("no route")
        with pytest.raises(RuntimeError):
            await tx.hangup()
        await tx.send_audio(np.zeros(160, np.int16))
        assert ws.closed == 1 and tx.closed and len(ws.sent) == 1 and ws.sent[0]["streamSid"] == "MZ1"
    asyncio.run(go())

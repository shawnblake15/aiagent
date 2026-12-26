"""Exercise both sides of an overlap without models or a sound device."""
import asyncio
import time
from types import SimpleNamespace

import numpy as np

from app.ear import Ear, FRAME_S, GAP, PAUSE, patience


def test_quick_endings_do_not_shorten_hesitations_or_dictation():
    assert patience("Yeah.", 1) <= 0.31
    assert patience("Mm-hmm.", 1) <= 0.31
    assert patience("I'm doing well.", 1) <= 0.31
    assert patience("We have coverage", 0.95) < 0.6
    assert patience("We have coverage", 0.3) > 1.3
    assert patience("Okay,", 0.3) > 1.2
    for text in ("Um...", "Let me think.", "Well...", "I have a—", "My number is five five five."):
        assert patience(text, 0.99) >= 1.4


class Conversation:
    def __init__(self, text):
        self.text = text
        self.speaking, self.expecting, self.waiting = True, False, False
        self.events = []
        self.paused = asyncio.Event()
        eng = SimpleNamespace(vad=SimpleNamespace(new_state=lambda: None),
                              stt=SimpleNamespace(transcribe=lambda x: self.text),
                              turn=SimpleNamespace(complete_prob=lambda x: 0.3),
                              hum=lambda x: True)
        self.ear = Ear(eng, self)

    def frames(self, count, talking):
        for _ in range(count):
            self.ear._frame(np.zeros(512, np.float32), float(talking))

    def heard_start(self):
        self.events.append("start")

    def heard_over(self, text, seconds):
        self.events.append(("over", text, seconds))
        if text == "Wait!":
            self.speaking = False
            return True
        return False

    def heard_pause(self, text, at):
        self.events.append(("pause", text))
        self.paused.set()

    def heard_more(self):
        self.events.append("continued")

    def heard_turn(self, text):
        self.events.append(("turn", text))

    def heard_gap(self):
        self.events.append("listening")
        return 0.35


def test_short_wait_yields_before_the_turn_ends_and_continuation_cancels_the_draft():
    async def run():
        c = Conversation("Wait!")
        c.frames(6, True)               # 192 ms, too short for the periodic overlap check
        c.frames(PAUSE, False)
        await asyncio.wait_for(c.paused.wait(), 1)
        assert c.events == ["start", ("over", "Wait!", 6 * FRAME_S), ("pause", "Wait!")]
        task = c.ear.check_task
        assert not c.speaking and not task.done()
        c.frames(1, True)
        await asyncio.gather(task, return_exceptions=True)
        assert c.events[-1] == "continued" and task.cancelled()
        c.ear.close()
    asyncio.run(run())


def test_first_overlap_check_keeps_listening_during_a_backchannel():
    async def run():
        c = Conversation("Mm-hmm.")
        c.frames(8, True)
        await c.ear.over["task"]
        assert c.speaking and c.events[-1] == ("over", "Mm-hmm.", 8 * FRAME_S)
        assert c.ear._or_hum("Um...", np.zeros(512)) == "Um..."
    asyncio.run(run())


def test_missing_turn_score_does_not_lose_a_rejection():
    async def run():
        c = Conversation("Please stop calling.")
        c.speaking = False
        c.frames(6, True)
        c.ear.eng.turn.complete_prob = lambda x: 1 / 0
        c.ear.quiet_at = time.monotonic() - 2
        await c.ear._check(c.ear.uid)
        assert c.events[-1] == ("turn", c.text)
    asyncio.run(run())


def test_batched_audio_splits_once_and_keeps_the_start_of_a_long_turn(monkeypatch):
    monkeypatch.setattr("app.ear.MAX_PIECE_S", 9 * FRAME_S)

    async def run():
        c = Conversation("the rest.")
        c.speaking = False
        c.ear.eng.stt.transcribe = lambda x: "Here is" if len(x) == 10 * 512 else c.text
        c.frames(13, True)
        assert len(c.ear.pieces) == 1 and len(c.ear.seg) == 5
        c.ear.quiet_at = time.monotonic() - 2
        await c.ear._check(c.ear.uid)
        assert c.events[-1] == ("turn", "Here is the rest.")
    asyncio.run(run())


def test_handoff_drops_pending_checks_and_preceding_audio():
    async def run():
        c = Conversation("Last few words.")
        c.speaking = False
        c.frames(6, True)
        c.frames(PAUSE, False)
        task = c.ear.check_task
        c.ear.spelling = True
        c.ear.start_over()
        await asyncio.gather(task, return_exceptions=True)
        assert task.cancelled() and not c.ear.busy and not c.ear.spelling
        assert c.events == ["start"]
    asyncio.run(run())


def test_cue_waits_for_a_real_gap_and_never_affirms_a_number_or_refusal(monkeypatch):
    monkeypatch.setattr("app.ear.random.random", lambda: 0)

    async def run():
        c = Conversation("The other thing about our roof,")
        c.speaking = False
        ear = c.ear
        ear.voiced = ear.phrase = 100
        ear.silent = GAP
        for text in ("My code is five four zero,", "I'm driving right now,", "I'm not interested,", "Wait, let me check."):
            ear.pause = {"text": text, "at": time.monotonic(), "done": 0.2}
            ear._maybe_murmur()
        c.waiting = True
        ear.pause = {"text": c.text, "at": time.monotonic(), "done": 0.2}
        ear._maybe_murmur()
        assert not c.events
        c.waiting = False
        ear._maybe_murmur()
        ear._maybe_murmur()
        assert c.events == ["listening"]
        assert ear.pause["at"] >= ear.last_murmur + 0.44
    asyncio.run(run())

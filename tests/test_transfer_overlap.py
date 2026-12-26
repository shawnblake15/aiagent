"""What happens if the caller talks during the last few frames before a handoff."""
import asyncio
import time

import numpy as np
import pytest

from app.mouth import Mouth, N, SR, STEP, Speech
from app.pipeline import Reply
from test_call import Call


async def announce(session):
    session.greet_pending = False
    r = session.reply = Reply("Yes, please.", time.monotonic())
    r.offer, r.text = "yes", "Sure, I'll get someone on the line."
    r.open, r.began = False, time.monotonic() - 1
    r.tags.add("TRANSFER")
    speech = Speech(r.text)
    speech.add(np.ones(2 * SR, np.float32))
    speech.done = speech.started = True
    speech.heard = SR
    r.speeches.append(speech)
    session.mouth.say(speech)
    session.add_line("agent", r.text)
    await session._wrote(r)
    task, = session.tasks
    await asyncio.sleep(0)
    assert not task.done() and not session.hooks.calls
    return task


def test_cutting_the_announced_transfer_does_not_ring_the_desk():
    async def go():
        s = Call([]).s
        task = await announce(s)
        assert s.heard_over("Wait, no.", 0.5)
        await asyncio.wait_for(task, 1)
        assert not s.hooks.calls and not s.transfer_wanted and not s.cut_off
        assert s.transcript[-1]["cut"] and "on the line" not in s.history[-1]["content"]
        await s.stop()
    asyncio.run(go())


@pytest.mark.parametrize("overlap", ["", "Mm-hmm.", "Right.", "Thank you.", "Yes, please."])
def test_confirmation_still_transfers_once_after_overlapping_listener_cues(overlap):
    async def go():
        s = Call([]).s
        task = await announce(s)
        s.ear.run = 1                                 # onset, before voice activity is confirmed
        s.mouth.queue.clear()
        await asyncio.sleep(0.05)
        assert not s.hooks.calls
        s.ear.run, s.ear.talking = 0, True
        await asyncio.sleep(0.05)
        assert not s.hooks.calls
        s.ear.talking = False
        s.heard_turn(overlap)
        await asyncio.wait_for(task, 1)
        assert s.hooks.calls == ["transfer"] and not s.llm.asked
        await s.stop()
    asyncio.run(go())


@pytest.mark.parametrize("overlap", ["Wait.", "No.", "Hold on a second.", "Is it free?", "Don't transfer me."])
def test_reconsideration_at_the_end_of_the_announcement_stops_transfer(overlap):
    async def go():
        s = Call(["Sure."]).s
        task = await announce(s)
        s.mouth.queue.clear()
        s.heard_turn(overlap)
        await asyncio.wait_for(task, 1)
        assert not s.hooks.calls and not s.transfer_wanted
        await s.stop()
    asyncio.run(go())


def test_supervisor_handoff_is_never_duplicated_by_the_agent():
    async def go():
        s = Call([]).s
        task = await announce(s)
        s.transfer_wanted = True
        s.mouth.queue.clear()
        await asyncio.wait_for(task, 1)
        assert not s.hooks.calls and s.transfer_wanted
        await s.stop()
    asyncio.run(go())


class Transport:
    rate = SR

    def __init__(self):
        self.pcm, self.clears = [], 0

    async def send_audio(self, pcm):
        self.pcm.append(pcm)

    async def clear(self):
        self.pcm.clear()
        self.clears += 1


def test_next_chunk_can_arrive_while_the_previous_one_is_playing():
    async def go():
        tx = Transport()
        m = Mouth(tx)
        s = Speech("Wednesday.")
        m.say(s)
        s.add(np.full(10 * N, 0.15, np.float32))
        await m._fill(0)
        await m._fill(0.06)       # 140 ms on the line, still waiting for the next chunk
        assert len(tx.pcm) == 10
        s.add(np.full(6 * N, 0.15, np.float32))
        s.done = True
        await m._fill(0.13)
        assert len(tx.pcm) == 16
        assert all(np.max(pcm) > 3000 for pcm in tx.pcm)
        await m._fill(0.4)
        assert not m.queue and len(tx.pcm) > 16
    asyncio.run(go())


@pytest.mark.parametrize("already_heard", [True, False])
def test_cut_clears_future_words_and_fades_only_an_audible_sound(already_heard):
    async def go():
        tx = Transport()
        m = Mouth(tx)
        speech = Speech("Hi.")
        frame = np.full(N, 0.5, np.float32)
        speech.add(np.tile(frame, 10))
        speech.started = speech.done = True
        for _ in range(10):
            await m._send(frame, 0.5, speech, N)
        now = STEP if already_heard else 0.0
        m._heard(now)
        assert not speech.heard_words()               # a short word needs more than a single frame
        m.cut()
        await m._cut(now)
        assert tx.clears == 1 and len(m.sent) == len(tx.pcm) == int(already_heard)
        assert m.next == m.voice_end <= now + STEP
        if already_heard:
            fade, = tx.pcm
            assert fade[0] > 0 and fade[-1] == 0 and np.all(np.diff(fade) <= 0)
    asyncio.run(go())

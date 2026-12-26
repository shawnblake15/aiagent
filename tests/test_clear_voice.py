"""CPU voice timing, using synthetic chunks instead of loading Phonon."""
import asyncio
import contextlib
import threading
from types import SimpleNamespace

import numpy as np
import pytest

from app.voice import SR, Voice


def samples(ms, level=0):
    return np.full(SR * ms // 1000, level, np.float32)


def render(text, chunks, speed=1):
    async def run():
        v = Voice()
        v.phonon = SimpleNamespace(stream=lambda *a, **kw: contextlib.nullcontext(chunks))
        with v.pool:
            return np.concatenate([x async for x in v.clear(text, "test", speed)])
    return asyncio.run(run())


@pytest.mark.parametrize("text, pause", [
    ("Okay.", 160), ("When you're ready,", 160), ("I'll call on Tuesday.", 220), ("Ready?", 240)
])
def test_one_pause_even_when_padding_shares_the_last_chunk(text, pause):
    word = samples(180, 0.15)
    expected = np.concatenate([word, samples(pause)])
    for chunks in ([word], [word, samples(800)], [np.concatenate([word, samples(700)]), samples(200)]):
        np.testing.assert_array_equal(render(text, chunks), expected)


def test_soft_edges_and_internal_pauses_survive_chunk_boundaries():
    lead, word, tail = samples(40, 0.003), samples(160, 0.12), samples(80, 0.003)
    start = np.concatenate([samples(180), lead])
    middle = np.concatenate([word, tail, samples(90)])
    end = np.concatenate([lead, word, tail, samples(700)])
    out = render("I'm here. Are you there?", [start, middle, samples(60), end])
    expected = np.concatenate([lead, middle, samples(60), lead, word, tail, samples(160)])
    np.testing.assert_array_equal(out, expected)


@pytest.mark.parametrize("speed", [0.8, 1.3])
def test_pacing_changes_speech_rate_without_stretching_the_pause(speed):
    out = render("What time works?", [np.concatenate([samples(600, 0.16), samples(670)])], speed)
    end = np.flatnonzero(out > 0.01)[-1] + 1
    assert abs(end / SR - 0.6 / speed) < 0.04
    assert abs((len(out) - end) / SR - 0.24) < 0.04


def test_first_chunk_streams_immediately_and_closing_stops_the_worker():
    resume, closed, overran = threading.Event(), threading.Event(), threading.Event()

    def chunks():
        yield samples(160, 0.15)
        resume.wait(3)
        yield samples(160, 0.15)
        overran.set()

    @contextlib.contextmanager
    def stream(*args, **kwargs):
        try:
            yield chunks()
        finally:
            closed.set()

    async def run():
        v = Voice()
        v.phonon = SimpleNamespace(stream=stream)
        with v.pool:
            try:
                async with contextlib.aclosing(v.say("Hello.", "Zoey", "turn")) as audio:
                    first = await asyncio.wait_for(anext(audio), 1)
                    assert len(first) == len(samples(160))
            finally:
                resume.set()
            assert await asyncio.to_thread(closed.wait, 1)
            assert not overran.is_set()
    asyncio.run(run())

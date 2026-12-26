import asyncio
from types import SimpleNamespace

import numpy as np
import pytest
import torch

from app import delivery
from app.voice import pack
from app.voice.server import Job, Speaker
from app.voice.spero import Spero
from test_call import Call


@pytest.mark.parametrize("text, expected", [
    ("Could you speak up a little bit, please?", 1),
    ("I can barely hear you.", 1),
    ("You're too loud!", -1),
    ("Please lower your voice.", -1),
    ("Can you speak a little more softly?", -1),
    ("Normal volume please.", 0),
    ("Please don't speak up.", None),
    ("They asked me to speak up.", None),
    ("I can't hear you, don't call again.", None),
    ("My TV is too loud.", None),
])
def test_standalone_volume_requests(text, expected):
    assert delivery.volume_request(text) == expected


def test_gain_limited_before_mixing_and_original_audio_unchanged():
    x = np.array([-1, -0.1, 0, 0.1, 1], np.float32)
    original = x.copy()
    y = delivery.adjust_level(x, 2)
    assert abs(y).max() < 0.97 and 0.19 < y[3] < 0.21 and y[2] == 0
    assert 0.049 < delivery.adjust_level(x, -2)[3] < 0.051
    assert np.array_equal(x, original)


def test_level_changes_only_on_approval_and_does_not_leak_between_calls():
    async def go():
        s, other = Call([]).s, Call([]).s
        r = s._answer("Please speak up.", 0)
        assert r.level == 1 and s.level == 0
        s._approve(r)
        await r.task
        assert s.level == 1 and other.level == 0 and not s.llm.asked
        assert r.speeches[0].parts[0][0] > 0.27
        s._withdraw()
        assert s.level == 0
        await s.stop()
        await other.stop()
    asyncio.run(go())


def test_measured_speech_tempo_and_readback_priority():
    assert delivery.rhythm(10, 2.6) > 1 > delivery.rhythm(10, 6.5)
    assert delivery.rhythm(2, 0.3) == delivery.rhythm(20, 1.4) == 1
    assert delivery.style("Hi, is this Sam?") == "warm"
    assert delivery.style("Hi, is this Sam?", gentle=True) == "soft"
    assert delivery.style("My mistake. Was it $185?", gentle=True) == "clear"
    assert delivery.style("Let me repeat that.", careful=True) == "clear"
    assert delivery.style("I'm sorry about that.") == "soft"


def test_only_the_target_rows_first_codebook_changes_for_the_first_fifteen_frames():
    engine = SimpleNamespace(noise=torch.ones(2, 50, 16, 3), who=torch.ones(2, 2), temp=0.7)
    Spero.expression(engine, 1, 12, temp=0.85, strength=0.9)
    assert (engine.who[0] == 1).all() and (engine.who[1] == 0.9).all()
    assert (engine.noise[1, 12:27, 0] > 1).all()
    assert (engine.noise != 1).sum() == 15 * 3


@pytest.mark.parametrize("voice", ["Ava", "Eli", "Lena", "Nora", "Owen"])
def test_style_reference_only_primes_the_first_sentence_and_clear_mode_is_conservative(voice):
    sp = Speaker(None)
    sp.references = {voice: pack.references()[voice][:2]}
    sp.takes = {(voice, tone): pack.references(tone)[voice][:2] for tone in ("warm", "soft")}
    changes, reads = [], []
    sp.eng = SimpleNamespace(tokens=str.strip, start=lambda *args: reads.append(args) or 400,
                             reset_decoder=lambda *args: None,
                             expression=lambda *args, **kwargs: changes.append((args, kwargs)))
    for tone in ("warm", "soft", "clear"):
        j = Job(None, dict(id=1, voice=voice, text="Can we talk now?", turn=tone, tone=tone))
        sp._start(j, 0)
        expected = sp.references[voice] if tone == "clear" else sp.takes[voice, tone]
        assert reads[-1][4] is expected[1] and j.skip == len(expected[1])
        assert not j.state.said
    assert len(changes) == 2


def test_opening_contour_is_local_to_a_named_introduction():
    assert delivery.introduction("Hi Alex, it's Jessica.") == "Hi, Alex? It's Jessica."
    assert delivery.introduction("Hey, Anne-Marie, I'm Lee.") == "Hey, Anne-Marie? I'm Lee."
    for line in ("Hi there, it's Lee.", "Hi Alex, what happened?", "Hello, can you hear me?",
                 "Hi Alex. It's Lee.", "Hi 123, it's Lee.", "Hi, is this Alex?"):
        assert delivery.introduction(line) == line


@pytest.mark.parametrize("voice", ["Nora", "Owen", "Lena"])
def test_opening_preview_and_call_share_delivery_without_altering_the_script(voice):
    sp = Speaker(None)
    reads = []
    sp.eng = SimpleNamespace(tokens=str.strip, start=lambda *args: reads.append(args) or 400,
                             reset_decoder=lambda *args: None, expression=lambda *args, **kwargs: None)
    line = "Hi Alex, it's Sam, an AI assistant with Oak Street."
    for turn in ("preview-42", "actual-call", "readback"):
        job = Job(None, dict(id=1, voice=voice, text=line, turn=turn,
                             tone="clear" if turn == "readback" else "warm"))
        sp._start(job, 0)
        assert job.text == line
    assert reads[0] == reads[1]
    assert reads[0][1] == "Hi, Alex? It's Sam, an AI assistant with Oak Street."
    assert reads[2][1] == line
    assert all(pack.clips(voice)[kind] for kind in ("mmhm", "uhhuh", "yeah"))


def test_previous_voices_are_still_available_as_classic():
    for voice, original in (("Nora", "spero-f1"), ("Owen", "spero-m1")):
        old = voice + " Classic"
        assert pack.about()[old]["natural"] == original
        assert old in pack.references() and pack.clips(old)["mmhm"]
        assert pack.about()[voice]["natural"] == voice

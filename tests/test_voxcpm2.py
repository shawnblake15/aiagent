"""Checks for the optional streaming engine. No GPU, downloaded model or network required."""
import asyncio
from types import SimpleNamespace

import numpy as np
import pytest
import torch
from safetensors.torch import load_file

from app import config
from app.voice import pack, PreviewUnavailable, Voice
from app.voice.server import Job, VoxSpeaker
from app.voice.vox import Vox


def test_single_voice_chat_uses_its_own_agents_and_prompt(monkeypatch, tmp_path):
    from app import llm
    from app.db import DB

    monkeypatch.setattr(config, "VOICE_TEST", True)
    monkeypatch.setattr(llm, "VOICE_TEST", True)
    db = DB(tmp_path / "test.db")
    agents = db.q("SELECT * FROM agents ORDER BY name")
    assert [(a["name"], a["voice"]) for a in agents] == [("Ben", "Ben"), ("Maya", "Maya")]
    assert not db.settings()["record_calls"]
    sent = []

    async def post(url, json):
        sent.append((url, json))

    async def go():
        model = llm.LLM()
        try:
            monkeypatch.setattr(model.client, "post", post)
            for agent in agents:
                prompt = llm.build_system_prompt(agent, db.settings(), {}, desk=False)
                assert agent["name"] in prompt and llm.CALLBACK_RULES not in prompt
                await model.warm([{"role": "system", "content": prompt}], 0)
        finally:
            await model.client.aclose()

    asyncio.run(go())
    assert [url for url, _ in sent] == [llm.LLM_URL] * 2
    assert all(body["id_slot"] == 0 for _, body in sent)


def test_same_agents_keep_a_synthetic_reference():
    refs = load_file(str(config.ASSETS_DIR / "voxcpm2.safetensors"))
    assert set(refs) == {name for name, info in pack.about().items() if info.get("natural")}
    for features in refs.values():
        assert 12 <= len(features) <= 64
        assert features.shape[1:] == (4, 64)
        assert torch.isfinite(features).all()


def test_final_patch_is_speech_and_continuation_belongs_to_one_turn():
    speaker = VoxSpeaker(None)
    starts = []
    hist = torch.ones((1, 3, 4, 64))
    speaker.eng = SimpleNamespace(start=lambda *args: starts.append(args) or 500, hist=hist)
    client = object()

    def start(turn="a", voice="Nora", ws=client):
        j = Job(ws, dict(id=1, text="I'm so sorry.", voice=voice, turn=turn, tone="soft"))
        speaker._start(j, 0)
        return j

    j = start()
    assert starts[-1] == (0, "Nora", j.text, "soft", None)
    patch = (0.15 * np.sin(np.arange(3840) * 0.04)).astype(np.float32)
    for stop in (False, False, True):
        pcm, ended = speaker._piece(j, patch, stop)
        assert len(pcm) == len(patch) and ended == stop
    assert pcm[-1] == 0
    speaker._remember(j, 0)
    hist.zero_()
    start()
    text, previous = starts[-1][-1]
    assert text == j.text and len(previous) == 3 and previous.min() == 1
    start(turn="b")
    start(voice="Owen")
    start(ws=object())
    assert all(row[-1] is None for row in starts[-3:])


def test_interruption_moves_every_buffer_and_resampler_with_its_speaker():
    engine = Vox.__new__(Vox)
    engine.base = torch.arange(3).view(1, 1, 3, 1)
    engine.residual = engine.base.clone()
    row_state = ("h", "r", "pos", "prev", "made", "hist")
    for name in row_state:
        setattr(engine, name, torch.arange(3))
    engine.memory = {"conv": torch.arange(3)}
    engine.resamplers = ["a", "b", "c"]
    engine.drop(0, 3)
    assert engine.resamplers == ["c", "b", None]
    assert all(getattr(engine, name).flatten().tolist() == [2, 1, 2]
               for name in (*row_state, "base", "residual"))
    assert engine.memory["conv"].tolist() == [2, 1, 2]


def test_failed_audition_is_explicit_but_live_calls_still_have_a_backup(monkeypatch):
    monkeypatch.setattr(config, "VOICE_ENGINE", "voxcpm2")
    v = Voice()

    async def clear(*args):
        yield np.ones(480, np.float32)

    async def go():
        v.clear = clear
        v.ws = object()
        v.available = {"Owen"}
        with pytest.raises(PreviewUnavailable):
            await anext(v.say("Hello.", "Nora", "preview-1"))
        assert not v.jobs
        assert len(await anext(v.say("Hello.", "Nora", "call-1"))) == 480
        assert "call-1" in v.clear_turns

    asyncio.run(go())


def test_only_exact_acknowledgments_use_matching_prepared_takes(monkeypatch):
    monkeypatch.setattr(config, "VOICE_ENGINE", "voxcpm2")
    v = Voice()
    v.ws = object()
    generated = []

    async def natural(text, *args):
        generated.append(text)
        yield np.zeros(6000, np.float32)

    async def go():
        v._natural = natural
        for voice in ("Maya", "Ben"):
            for text in ("Okay.", "Right.", "Yeah.", "Hmm..."):
                audio = np.concatenate([x async for x in v.say(text, voice, "reply", speed=0.96)])
                assert 2400 < len(audio) < 24000 and np.abs(audio).max() > 0.02
            for text in ("Right?", "Yeah, I understand."):
                assert [len(x) async for x in v.say(text, voice, "reply")] == [6000]
        assert generated == ["Right?", "Yeah, I understand."] * 2

    asyncio.run(go())

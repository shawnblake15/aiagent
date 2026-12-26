"""Check the CPU recognizer's ONNX contract without downloading model weights."""
import json
from pathlib import Path
from types import SimpleNamespace

import numpy as np
import pytest

from app import engines


@pytest.fixture
def nano(monkeypatch, tmp_path):
    monkeypatch.setattr(engines, "STT_ENGINE", "cohere-nano")
    monkeypatch.setattr(engines, "STT_DIR", tmp_path)
    prompt = [13764, 7, 4, 5, 221, 62]
    meta = {"modes": {"verbatim": {"en": prompt}}, "special": [0, 1], "eos": 1}
    vocab = ["<marker>", "<end>", "▁Um,", "▁Jos", "<0xC3>", "<0xA9>", "."]
    (tmp_path / "prompts.json").write_text(json.dumps(meta), encoding="utf-8")
    (tmp_path / "vocab.json").write_text(json.dumps(vocab), encoding="utf-8")
    frames = []
    tokens = [0, 2, 3, 4, 5, 6, 1]

    def encode(names, inputs):
        assert names == ["cross_k", "cross_v"]
        x = inputs["waveform"]
        assert x.dtype == np.float32 and x.ndim == 2 and x.shape[0] == 1
        assert 8000 <= x.shape[1] <= 480000
        frames.append(x)
        return "keys", "values"

    def decode(names, inputs):
        assert names == ["logits", "present_k", "present_v"]
        assert (inputs["cross_k"], inputs["cross_v"]) == ("keys", "values")
        ids = inputs["input_ids"]
        assert ids.dtype == np.int64
        k, v = inputs["past_k"], inputs["past_v"]
        n = k.shape[3]
        assert k.shape == v.shape == (4, 1, 4, n, 128)
        assert k.dtype == v.dtype == np.float32
        step = n - len(prompt) + 1 if n else 0
        assert ids.tolist() == ([prompt] if not step else [[tokens[step - 1]]])
        cache = np.zeros((4, 1, 4, n + ids.shape[1], 128), np.float32)
        scores = np.zeros((1, len(vocab)), np.float32)
        scores[0, tokens[step]] = 1
        return scores, cache, cache

    def session(path, sess_options, providers):
        assert providers == ["CPUExecutionProvider"]
        assert Path(path).parent == tmp_path
        fn = {"encoder.onnx": encode, "decoder.int8.onnx": decode}[Path(path).name]
        return SimpleNamespace(run=fn)

    monkeypatch.setattr(engines.ort, "InferenceSession", session)
    return engines.load_stt(), frames


def test_nano_verbatim_english_short_reply_and_utf8(nano):
    model, frames = nano
    assert model.transcribe(np.ones(1500)) == ""
    assert model.transcribe(np.zeros(16000)) == ""
    assert not frames
    assert model.transcribe(np.ones(3200)) == "Um, José."
    assert frames[0].shape == (1, 8000) and not frames[0][0, 3200:].any()


def test_nano_resets_cache_for_each_segment_and_limits_runaway_output(nano):
    model, frames = nano
    clip = np.linspace(-0.2, 0.2, 480001, dtype=np.float32)
    assert model.transcribe(clip) == "Um, José. Um, José."
    np.testing.assert_array_equal(np.concatenate(frames, axis=1)[0], clip)
    model.MAX_TOKENS = 2
    assert model.transcribe(clip[:16000]) == "Um,"


def test_missing_nano_does_not_load_another_recognizer(monkeypatch, tmp_path):
    monkeypatch.setattr(engines, "STT_DIR", tmp_path)
    monkeypatch.setattr(engines, "STT_ENGINE", "cohere-nano")
    with pytest.raises(FileNotFoundError, match="prompts.json"):
        engines.load_stt()
    monkeypatch.setattr(engines, "STT_ENGINE", "parakeet")
    monkeypatch.setattr(engines, "STT", lambda: "original")
    assert engines.load_stt() == "original"

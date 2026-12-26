"""The voices. Each folder in assets/voices is one person.

  about.json  gender, accent and a description for the dashboard. Natural voices (graphics card) also have
              natural: the voice's name in the model   clear: the processor voice most like it, which steps in for it
              loud: how loud the model makes it
  reference.safetensors   optional synthetic studio take, encoded as 12.5 frames/s and a speaker vector
  warm.safetensors, soft.safetensors   alternative phrasing examples for the same speaker
  mmhm-*.flac yeah-*.flac right-*.flac breath-*.flac   short sounds, already at speaking level
"""
import json
from functools import lru_cache

from .. import config

DIR = config.ASSETS_DIR / "voices"


@lru_cache
def about():
    """{name: {"gender", "accent", "description", ...}} for every voice, in display order."""
    out = {}
    for p in sorted(DIR.glob("*/about.json")):
        if config.VOICE_ENGINE == "drama3" and p.parent.name not in ("Maya", "Ben"):
            continue  # Drama requires a matching reference waveform and transcript.
        out[p.parent.name] = json.loads(p.read_text(encoding="utf-8"))
    return dict(sorted(out.items(), key=lambda kv: kv[1].get("order", 99)))


@lru_cache
def references(tone="reference"):
    """Short, fixed examples of each voice's delivery. Never derived from call audio."""
    from safetensors import safe_open
    import torch
    result = {}
    for path in sorted(DIR.glob(f"*/{tone}.safetensors")):
        name = path.parent.name
        with safe_open(str(path), "pt") as ref:
            text = (ref.metadata() or {}).get("text", "").strip()
            codes = ref.get_tensor("codes")
            speaker = ref.get_tensor("speaker") if "speaker" in ref.keys() else None
        # Validate on CPU before embedding lookup. Long takes would crowd out the actual reply.
        if (not text or codes.ndim != 2 or codes.shape[1] != 16 or not 1 <= len(codes) <= 100
                or codes.dtype != torch.int16 or codes.min() < 0 or codes.max() >= 2048
                or speaker is not None and (speaker.shape != (2048,) or not torch.isfinite(speaker).all())):
            raise ValueError(f"Invalid speech reference for {name}")
        result[name] = (text, codes.long(), speaker)
    return result


def people():
    """{name: (what tells the model who is speaking, whose manner they have)} for the natural voices that don't come with the model."""
    from safetensors.torch import load_file
    tags = load_file(DIR / "people.safetensors")
    tags.update(load_file(DIR / "designed.safetensors"))
    tags.update({n: tag for n, (_, _, tag) in references().items() if tag is not None})
    return {n: (tag, about()[n]["manner"]) for n, tag in tags.items()}


@lru_cache
def clips(name):
    """{"mmhm": [float32 at 24 kHz, ...], "breath": [...], ...}"""
    import soundfile as sf
    out = {}
    for p in sorted((DIR / name).glob("*.flac")):
        x, sr = sf.read(p, dtype="float32")
        assert sr == 24000, p
        out.setdefault(p.stem.split("-")[0], []).append(x)
    return out

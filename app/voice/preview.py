"""How an agent sounds, for the settings page: one line, or a short exchange in which every setting can be heard where it
happens on a real call: the "mm-hm" while they talk, the pause before the answer, the breath, the "um", the room."""
import io
import itertools

import numpy as np

from .. import config
from ..ear import patience
from ..mouth import SR, room_sound
from ..resample import StreamResampler
from . import pack

LINE = "Hey, it's {name}. I was calling about your quote. Do you have a minute?"
CUSTOMER = ("Well, we've been thinking about it for a while now,", "and the bills keep going up,", "but honestly, I'm not sure what it would even cost.")
ANSWER = {"none": "That depends on the roof.", "some": "Well, that depends a bit on the roof.", "many": "Hmm, that depends... a bit on the roof."}
OFFER = "Want me to get someone to work it out with you?"
_ids = itertools.count(1)
_customer = []                 # their three pieces, made once


async def _sound(pieces):
    x = [p async for p in pieces]
    x = np.concatenate(x) if x else np.zeros(1, np.float32)
    loud = np.flatnonzero(np.abs(x) > 0.01)
    return x[max(0, loud[0] - 960):loud[-1] + 1920] if len(loud) else x[:1]


def _on_the_phone(x):
    """The narrow sound of a phone line, so it is clear who is who."""
    down, up = StreamResampler(SR, 8000), StreamResampler(8000, SR)
    return up(down(x)) * 0.8


async def render(voice, fields, kind="line", text=""):
    """(WAV file, [{t, end, what, text}]): the sound, and what can be heard when."""
    person, speed, style = fields.get("voice"), fields.get("speed") or 1.0, fields.get("style") or {}
    track, marks, turn = [], [], f"preview-{next(_ids)}"

    def put(at, x, what, text=""):
        track.append((int(at * SR), x))
        end = at + len(x) / SR
        marks.append({"t": round(at, 2), "end": round(end, 2), "what": what, "text": text})
        return end

    t = 0.3
    if kind == "exchange":
        if not _customer:
            customer = "Miles" if config.PROFILE_3090 else "Preston"
            _customer[:] = [_on_the_phone(await _sound(voice.clear(x, customer))) for x in CUSTOMER]
        clips = pack.clips(person) if person in pack.about() else {}
        # Always the same clips, so that two tries differ only by what was changed.
        heard = {"mmhm": "Mm-hm", "yeah": "Yeah"}
        for i, kind in enumerate(heard):
            t = put(t, _customer[i], "customer", CUSTOMER[i])
            if float(style.get("murmurs", 1)) > 0.5 * i and clips.get(kind):       # "now and then": only the first
                put(t + 0.15, clips[kind][0] * 0.55, "murmur", heard[kind])
            t += 0.55
        t = put(t, _customer[2], "customer", CUSTOMER[2])
        answer = ANSWER.get(style.get("hesitations", "some"), ANSWER["some"])
        begin = t + patience(CUSTOMER[2], 0.8, tempo=float(style.get("tempo", 1)))
        if style.get("breaths", True) and clips.get("breath"):
            begin = put(begin, clips["breath"][0] * 0.55, "breath") + 0.05
        else:
            begin += 0.12
        marks.append({"t": round(t, 2), "end": round(begin, 2), "what": "pause", "text": ""})
        t = put(begin, await _sound(voice.say(answer, person, turn, speed)), "agent", answer)
        t = put(t + 0.2, await _sound(voice.say(OFFER, person, turn, speed)), "agent", OFFER)
    else:
        text = text.strip() or LINE.format(name=fields.get("name") or person)
        t = put(t, await _sound(voice.say(text, person, turn, speed)), "agent", text)

    room = room_sound(style.get("room", "none"))
    out = np.resize(room, int((t + 0.5) * SR)).copy()
    for at, x in track:
        out[at:at + len(x)] += x[:len(out) - at]
    import soundfile as sf
    f = io.BytesIO()
    sf.write(f, np.clip(out, -1, 1), SR, format="WAV", subtype="PCM_16")
    return f.getvalue(), sorted(marks, key=lambda m: m["t"])

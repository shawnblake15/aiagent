"""Speaking. The natural voices run on the graphics card (voice/server.py), the clear ones on the processor. The app asks for
a sentence and gets audio back; if a natural voice is down or slow, the clear voice most like it says the sentence.
"""
import asyncio
import contextlib
import itertools
import json
import random
import re
import struct
from collections import deque
from concurrent.futures import ThreadPoolExecutor

import numpy as np

from .. import config, delivery
from ..spoken import spoken
from . import pack
from .pace import Pace

SR = 24000
FIRST_SOUND_S = 1.2            # the natural voice gets this long to start before the clear voice takes the sentence
NEXT_SOUND_S = 2.5             # and this long for the next bit, before the clear voice says the rest
PREROLL = SR * 40 // 1000      # keep soft consonants before the first strong sound
RELEASE = SR * 120 // 1000     # and let the last consonant die away inside the pause
_JUNK = re.compile(r"[*_#`~<>{}|\\^]|\[[^\]]*\]|[\U0001F000-\U0001FAFF\u2600-\u27BF]")
# A full stop between an acknowledgement and its continuation can sound like a second take.
# Only soften the pause before ordinary sentence starters, preserving names, IDs and readbacks.
_LEAD_IN = re.compile(
    r"^(Okay|Sure|Yeah|Oh|Right|Sorry|Oh, sorry|Of course|Got it|No worries|No problem)\. "
    r"(I|I'll|I'm|I'd|We|You|It|It's|That's|That|The|Let's|Let|What|How|Do|Does|Did|Would|Can|Could|Is|Are)\b", re.I)


def clean_for_speech(text):
    """What can be said out loud: no markdown, tags or emoji; numbers, prices, times and addresses as words."""
    # Keep #, underscores in addresses and dashes in ranges until the numbers and words have been read.
    text = re.sub(r"\[[^\]]*\]?|\*+|~~", " ", text)
    text = re.sub(r"\s+", " ", _JUNK.sub(" ", spoken(text))).strip()
    text = _LEAD_IN.sub(lambda m: m[1] + ", " + (m[2] if m[2].split("'")[0] == "I" else m[2].lower()), text)
    return re.sub(r"\s+([,.!?])", r"\1", text)


def unsaid(text, seconds):
    """What is left of a sentence that broke off after so many seconds, from the start of the clause it was in."""
    w = text.split()
    at = min(int(seconds / 0.33), len(w) - 1)
    return " ".join(w[next((i for i in range(at, 0, -1) if w[i - 1][-1] in ",.;:!?"), max(0, at - 1)):])


def _clear_pause(text):
    """Samples after the last strong sound, including any soft release."""
    text = text.rstrip(" '\")")
    if text.endswith("?"):
        ms = 240
    elif text.endswith((",", ":", ";")) or len(text.split()) <= 2:
        ms = 160
    else:
        ms = 220
    return SR * ms // 1000


class PreviewUnavailable(RuntimeError):
    """An audition should never be mistaken for the selected model's voice."""


class Voice:
    def __init__(self):
        self.ws = None                 # connection to the natural voice, while it is up
        self.available = set(pack.about())
        self.ids = itertools.count(1)
        self.jobs = {}                 # id -> Queue of (samples, last)
        self.phonon = None
        self.pool = ThreadPoolExecutor(config.MAX_CALLS + 4, "clear-voice")
        self.fell_back = 0             # sentences the clear voice had to take over
        self.clear_turns = deque(maxlen=2 * config.MAX_CALLS + 4)

    def load(self):
        """The clear voice: small, always there."""
        import ptts
        ptts.set_num_threads(1)
        self.phonon = ptts.TTS(str(config.PHONON_DIR), lang="en", quant="q8")
        for name, v in pack.about().items():
            pack.clips(name)
            self.phonon.synth("Hi.", voice=v.get("clear", name))       # the first use of a voice is slow

    @property
    def natural(self):
        """Is the graphics card voice up?"""
        return self.ws is not None

    async def run(self):
        """Keep a line open to the voice server, for as long as the app runs."""
        import websockets
        while True:
            try:
                async with websockets.connect(f"ws://127.0.0.1:{config.VOICE_PORT}", max_size=2 ** 22, compression=None) as ws:
                    hello = json.loads(await ws.recv())
                    if hello.get("engine", "spero") != config.VOICE_ENGINE:
                        raise ConnectionError("A different speech engine owns the voice port")
                    self.available = set(hello["voices"])
                    self.ws = ws
                    async for m in ws:
                        id_, last = struct.unpack_from("<IB", m)
                        if q := self.jobs.get(id_):
                            q.put_nowait((np.frombuffer(m, np.int16, offset=5).astype(np.float32) / 32768, bool(last)))
            except (OSError, websockets.WebSocketException):
                pass
            finally:
                self.ws = None
                for q in self.jobs.values():
                    q.put_nowait((None, True))     # tell every sentence in progress that no more is coming
            await asyncio.sleep(1)

    async def say(self, text, voice, turn, speed=1.0, clear=False, *, tone=None):
        """Speak one sentence: yields float32 pieces at 24 kHz as soon as they exist. Close the generator to stop it."""
        if voice not in pack.about():
            voice = next(iter(pack.about()))
        tone = tone or delivery.style(text)
        text = clean_for_speech(text)
        if not text:
            return
        if self.ws and voice in self.available and not clear and turn not in self.clear_turns:
            got, broke, pace = 0, False, Pace(speed)
            # Very short standalone cues can turn into sustained vowels or extra words.
            # Use the speaker's auditioned takes. Leave questions and longer phrases intact.
            if config.VOICE_ENGINE == "voxcpm2" and tone == "normal" and len(text) <= 8:
                key = text.lower().rstrip(".")
                if key in {"yeah", "okay", "right", "hmm"} and (takes := pack.clips(voice).get(key)):
                    yield np.concatenate([pace(random.choice(takes)), pace.rest(), np.zeros(SR // 7, np.float32)])
                    return
            # Don't leak a false start onto the line before falling back. A short "Hi" or "Thanks"
            # can legitimately finish in less than a third of a second and must only play once.
            start = SR // 8 if len(text.split()) <= 3 else SR // 5
            prefix = []
            try:
                async with contextlib.aclosing(self._natural(text, voice, turn, speed, tone)) as pieces:
                    async for x in pieces:
                        got += len(x)
                        if got < start:
                            prefix.append(x)
                            continue
                        if prefix:
                            x = np.concatenate([*prefix, x])
                            prefix.clear()
                        y = pace(x)
                        if len(y):
                            yield y
            except Exception as e:
                print(f"[voice] natural voice missed a sentence: {e!r}", flush=True)
                broke = True
            if got >= start:
                y = pace.rest()
                if len(y):
                    yield y
                if not broke:
                    return
                text = unsaid(text, got / SR)
            self.fell_back += 1
        if not clear and turn.startswith("preview-") and config.VOICE_ENGINE in ("voxcpm2", "drama3"):
            label = config.VOICE_LABELS[config.VOICE_ENGINE]
            raise PreviewUnavailable(f"{label} couldn't finish this preview. Check its status in Settings and try again.")
        if not clear and turn not in self.clear_turns:
            # If the GPU comes back mid-reply, wait for the next turn before switching voices.
            self.clear_turns.append(turn)
        async with contextlib.aclosing(self.clear(text, voice, speed)) as pieces:
            async for x in pieces:
                yield x

    async def _natural(self, text, voice, turn, speed, tone):
        id_, q = next(self.ids), asyncio.Queue()
        self.jobs[id_] = q
        last = False
        try:
            await self.ws.send(json.dumps({"op": "say", "id": id_, "voice": voice, "text": text, "turn": turn,
                                           "speed": speed, "tone": tone}))
            heard = False
            while not last:
                timeout = NEXT_SOUND_S if heard else FIRST_SOUND_S
                if config.VOICE_ENGINE == "drama3":
                    timeout = 5.0 if heard else 8.0
                x, last = await asyncio.wait_for(q.get(), timeout)
                if x is None:
                    raise ConnectionError("the voice server is gone")
                if len(x):
                    heard = True
                    yield x
        finally:
            del self.jobs[id_]
            if not last and self.ws:
                asyncio.ensure_future(self._stop(id_))

    async def _stop(self, id_):
        with contextlib.suppress(Exception):
            await self.ws.send(json.dumps({"op": "stop", "id": id_}))

    async def clear(self, text, person, speed=1.0):
        """Stream the processor voice, replacing variable model padding with one pause."""
        person = pack.about().get(person, {}).get("clear", person)
        loop, q, stop = asyncio.get_running_loop(), asyncio.Queue(), []

        def work():
            try:
                with self.phonon.stream(text, voice=person, temperature=0.5, seed=random.getrandbits(32)) as s:
                    for x in s:
                        if stop:
                            break
                        loop.call_soon_threadsafe(q.put_nowait, np.array(x, np.float32))
            except Exception as e:
                print(f"[voice] clear voice failed: {e!r}", flush=True)
            loop.call_soon_threadsafe(q.put_nowait, None)

        gain = pack.about().get(person, {}).get("clear_gain", 1.0)
        self.pool.submit(work)
        quiet, begun, pace = np.zeros(0, np.float32), False, Pace(speed)
        try:
            while (x := await q.get()) is not None:
                # A single chunk can contain both a word and nearly a second of padding.
                # Send speech immediately. Only hold its quiet suffix for the next word.
                loud = np.flatnonzero(np.abs(x) > 0.008)
                if len(loud):
                    end = loud[-1] + 1
                    part = np.concatenate([quiet, x[:end]])
                    if not begun:
                        part = part[max(0, len(quiet) + loud[0] - PREROLL):]
                        begun = True
                    quiet = x[end:]
                    audio = pace(part * gain)
                    if len(audio):
                        yield audio
                else:
                    quiet = np.concatenate([quiet, x])
                if not begun:
                    quiet = quiet[-PREROLL:]
                elif len(quiet) > SR // 2:
                    # Keep both edges of a long internal pause.
                    quiet = np.concatenate([quiet[:RELEASE], quiet[-(SR // 2 - RELEASE):]])
            if begun:
                release = quiet[:RELEASE] * gain
                pad = _clear_pause(text) - round(len(release) / speed)
                fade = min(len(release), SR // 100)
                if fade:
                    release[-fade:] *= np.linspace(1, 0, fade, dtype=np.float32)
                    release = pace(release)
                yield np.concatenate([release, pace.rest(), np.zeros(max(0, pad), np.float32)])
        finally:
            stop.append(1)

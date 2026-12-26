"""What the other side hears from us, 20 ms at a time: room sound from pickup to hang-up, speech on top of it, and short
sounds ("mm-hm") over that. Nothing counts as heard until its moment has passed, so after an interruption we know exactly
how far the agent got.
"""
import asyncio
import re
import time
from collections import deque
from functools import lru_cache
from itertools import accumulate

import numpy as np

from . import config
from .resample import StreamResampler
from .voice import clean_for_speech

SR = 24000
N = SR // 50                   # samples in a 20 ms frame
STEP = 0.02
LEAD = 0.20                    # how far ahead of real time we push speech to the line
LEAD_IDLE = 0.06               # the same while there is only room sound: whatever we say next waits this long
CUSHION = SR // 5              # cover the first push to the line even for a two-word reply
FADE = np.linspace(1, 0, N, dtype=np.float32)
ROOMS = ("none", "office", "callcentre")


@lru_cache
def room_sound(name):
    """A loop of quiet background sound. Even "none" is not digital silence: that sounds like a dropped call."""
    if name in ("office", "callcentre"):
        import soundfile as sf
        return sf.read(config.ASSETS_DIR / f"{name}.flac", dtype="float32")[0] / 8
    white = np.random.default_rng(1).standard_normal(SR * 20).astype(np.float32)
    return np.convolve(white, np.ones(8, np.float32) / 8, "same") * 0.0012


class Speech:
    """A sentence on its way to the line. Its audio may still be arriving while it plays."""
    __slots__ = ("text", "parts", "waiting", "size", "done", "heard", "started", "yields", "gap")

    def __init__(self, text="", yields=False, gap=0.0):
        self.text = text
        self.gap = gap                               # seconds of quiet to leave after whatever we said before
        self.yields = yields                         # a breath: ends early once the words after it are ready
        self.parts, self.waiting = deque(), 0        # audio not sent yet
        self.size = self.heard = 0                   # samples made, samples the other side has heard
        self.done = self.started = False

    def add(self, x):
        if len(x):
            self.parts.append(x)
            self.waiting += len(x)
            self.size += len(x)

    def take(self, n):
        out, k = np.zeros(n, np.float32), 0
        while k < n and self.parts:
            x = self.parts.popleft()
            m = min(len(x), n - k)
            out[k:k + m] = x[:m]
            if m < len(x):
                self.parts.appendleft(x[m:])
            k += m
        self.waiting -= k
        return out

    def heard_words(self):
        """The part of the text that was actually heard."""
        if not self.heard:
            return ""
        w = self.text.split()
        if self.done and self.heard >= self.size - min(self.size // 4, SR // 4):
            return self.text
        long = [max(1, len(re.findall(r"[\w']+", clean_for_speech(x)))) for x in w]       # "$1,250" is one word to read and four to say
        whole = self.size if self.done else max(self.size, int(sum(long) * 0.29 * SR))
        at = sum(long) * self.heard / max(whole, 1) + 0.3
        return " ".join(x for x, end in zip(w, accumulate(long)) if end <= at)


class Mouth:
    def __init__(self, tx, room="none", on_start=None, on_heard=None):
        """on_start(speech): it is about to be heard. on_heard(frame, voice_level): 20 ms the other side just heard."""
        self.tx, self.on_start, self.on_heard = tx, on_start or (lambda s: None), on_heard or (lambda f, v: None)
        self.room, self.at = room_sound(room if room in ROOMS else "none"), 0
        self.down = StreamResampler(SR, tx.rate)
        self.queue = deque()
        self.sent = deque()            # (when it plays, frame, its voice level, speech, samples of it) not heard yet
        self.over = []                 # [clip, position]
        self.live = None               # a person's voice going straight through: deque of 24 kHz pieces
        self.next = 0.0                # when the next frame we send will be heard
        self.quiet_since = time.monotonic()
        self.stop = False              # stop talking as soon as possible
        self.wait = 0.0                # they are making a sound: don't start another sentence before this moment
        self.voice_end = 0.0           # when the last bit of voice we sent will have been heard

    # ------------------------------------------------------------------ what to say
    def say(self, speech):
        self.queue.append(speech)

    def murmur(self, clip, gain=1.0):
        """A short sound over whatever is going on. It isn't a turn: `speaking` stays as it was."""
        self.over.append([clip * gain, 0])

    @property
    def busy(self):
        """There is something left to say, or still to be heard of what we said."""
        return bool(self.queue) or not self.stop and any(f[3] for f in self.sent)

    def open_mic(self):
        """From now on a person speaks to them. Returns where to put their voice (16 kHz float32)."""
        self.live = deque()
        up = StreamResampler(16000, SR)

        def feed(x):
            self.live.append(up(x))
            while sum(map(len, self.live)) > SR // 4:       # fell behind: a short skip beats a growing delay
                self.live.popleft()
        return feed

    def close_mic(self):
        self.live = None

    def cut(self):
        """Discard queued speech. Fade the current sound over at most one frame."""
        self.queue.clear()
        self.over.clear()
        self.stop = True

    async def _cut(self, now):
        """Clear the transport first. Never start an unheard sentence just to fade it out."""
        self.stop = False
        if not any(f[3] for f in self.sent):
            return
        _, x, level, speech, took = self.sent[0]
        self.sent.clear()
        await self.tx.clear()
        self.next = self.voice_end = now
        self.down = StreamResampler(SR, self.tx.rate)
        if speech and speech.heard and took:
            await self._send(x * FADE, level * 0.58, speech, took)  # RMS of a linear fade

    # ------------------------------------------------------------------ the clock
    async def run(self):
        self.next = time.monotonic()
        while True:
            now = time.monotonic()
            self._heard(now)
            if self.stop:
                await self._cut(now)
            if self.next < now - 0.1:                       # we were held up: start again from now
                self.next = now
            await self._fill(now)
            await asyncio.sleep(0.01)

    async def _fill(self, now):
        """Use the playback reserve to wait for the next chunk instead of inserting a gap mid-word."""
        while not self.stop:
            s = self.queue[0] if self.queue and self.live is None else None
            ready = s is not None and s.started and s.waiting >= N
            if self.next >= now + (LEAD if ready else LEAD_IDLE):
                return
            await self._send(*self._frame())

    def _frame(self):
        """The next 20 ms: (audio, voice level, speech it belongs to, how many samples of that speech)."""
        x = self.room[self.at:self.at + N]
        if len(x) < N:
            x = np.concatenate([x, self.room[:N - len(x)]])
        self.at = (self.at + N) % len(self.room)
        voice, speech, took = None, None, 0
        if self.live is not None:
            if sum(map(len, self.live)) >= N:
                s = Speech()
                s.parts, s.waiting = self.live, N
                voice = s.take(N)
        else:
            if len(self.queue) > 1 and self.queue[0].yields and self.queue[0].heard >= 0.2 * SR and self.queue[1].waiting >= CUSHION:
                b = self.queue[0]
                rest = b.take(min(b.waiting, 2 * N))        # fade the breath out over 40 ms, then the words
                b.parts, b.waiting, b.yields = deque([rest * np.linspace(1, 0, len(rest), dtype=np.float32)]), len(rest), False
            while self.queue:
                s = self.queue[0]
                if not s.started and self.next < max(self.wait, self.voice_end + s.gap):
                    break
                if s.waiting >= (N if s.started else CUSHION) or (s.done and s.waiting):
                    if not s.started:
                        s.started = True
                        self.on_start(s)
                    took = min(N, s.waiting)
                    voice, speech = s.take(N), s
                elif s.done:
                    self.queue.popleft()
                    continue
                elif s.started:
                    speech = s                              # its audio is late: still our turn
                break
        level = float(np.sqrt((voice * voice).mean())) if voice is not None else 0.0
        if voice is not None:
            x = x + voice
        for o in list(self.over):
            clip, k = o
            part = clip[k:k + N]
            x = x + np.pad(part, (0, N - len(part)))
            o[1] = k + N
            if o[1] >= len(clip):
                self.over.remove(o)
        return x, level, speech, took

    async def _send(self, x, level, speech, took):
        self.sent.append((self.next, x, level, speech, took))
        self.next += STEP
        if speech:
            self.voice_end = self.next
        y = np.clip(self.down(x), -1, 1)
        await self.tx.send_audio((y * 32767).astype(np.int16))

    def _heard(self, now):
        while self.sent and self.sent[0][0] + STEP <= now:
            _, x, level, speech, took = self.sent.popleft()
            if speech:
                speech.heard += took
                if level > 0.004:
                    self.quiet_since = now
            self.on_heard(x, level)

"""Listening to one caller: when they start, what they say, and when they are really done.

People stop in the middle of a thought all the time, so silence alone never ends a turn. At every pause (~0.1 s) we read
what they said so far, look at how the sentence ends ("my number is, uh..."), and ask the turn model how finished it sounds.
That decides how long to wait: a question is answered at once, an unfinished sentence gets up to 2.2 s.

After our own question we listen more closely: of the soft "mm-hmm"s people answer with, the voice detector notices a third.
"""
import asyncio
import random
import re
import time
from collections import deque

import numpy as np

from .engines import P_BACKGROUND, P_BARGE, P_TURN, hear

FRAME_S = 0.032                # Silero VAD frame (512 samples at 16 kHz)
START = 3                      # frames of voice (~0.1 s) that count as somebody talking
PAUSE = 3                      # frames of silence after which we check whether they are done
GAP = 7                        # frames of silence (~0.22 s) before a listener could say "mm-hm"
OVER_S = 0.25                  # eight voiced frames, enough to distinguish "wait" from "we"
PIECE_S = 8                    # from here on, a pause closes a piece of a long story, so reading it stays quick
MAX_PIECE_S = 24
NO_PAUSE_S = 20                # nobody talks this long without a pause: it's a TV, so stop waiting for it
PARTIAL_S = 1.0                # how often the words so far go to the dashboard
SOFT = 0.2                     # while we wait for an answer, this much voice for 3 frames is worth a look
SOFT_END = 6                   # frames of silence after it

# Nobody ends on these; and nobody ends on the second kind unless the sentence sounded finished ("worried about that.")
_DANGLING = set("uh um er erm hmm and but so because cause or the a an to of my your our his her their i i'm it's he's she's we're "
                "they're is are was were if than plus dot".split())
_LOOSE = set("for with that which like then when where while at in on from by about as not very really just maybe also".split())
_HELLO = {"hello", "hi", "hey", "oh", "high"}                # "Oh, hi." is often heard as "Oh high."
_QUICK = {"yes", "yeah", "yep", "no", "nope", "sure", "okay", "ok", "speaking", "bye", "goodbye", "thanks"} | _HELLO
_SOFT_ANSWERS = {"mm-hmm", "mm-hm", "mhm", "mmhmm", "uh-huh", "mm", "mmm", "yeah", "yes", "yep", "yup", "okay", "ok", "sure", "right", "no", "nope", "nah"}
_NO_ANSWER = _DANGLING | _LOOSE | {"man", "meal", "matter", "him", "mom", "ham", "dang", "you", "do", "now", "then", "ah", "eh", "hm", "mm", "mmm"}
_WORD = re.compile(r"[^\W_][\w'-]*")
_THINKING = re.compile(r"(?:(?<!-)\b(?:u+h+|u+m+|h+m+|er+m*|let me (?:see|think|check))|^(?:i (?:think|mean)|well|actually))"
                       r"[\s.,…:–—-]*$", re.I)
_DICTATING = re.compile(r"\b(?:my (?:phone )?number is|my (?:e-?mail|address) is|(?:zip|postal) code is|spell that|"
                        r"(?:zero|one|two|three|four|five|six|seven|eight|nine)[, ]+(?:zero|one|two|three|four|five|six|seven|eight|nine))\b", re.I)
_NO_MURMUR = re.compile(r"\d|@|\b(?:stop|wait|hang on|hold on|no thanks|not interested|leave me|remove|unsubscribe|"
                        r"(?:don['’]t|do not) call|busy|driving|in a meeting|have to go|can['’]t talk|"
                        r"complaint|angry|upset|frustrated|sorry|actually|correction|i meant|my (?:e-?mail|address|number))\b", re.I)


def words(text):
    return _WORD.findall(text.lower().replace("\u2019", "'"))


def dangling(text):
    w = words(text)
    return bool(w) and (w[-1] in _DANGLING or w[-1] in _LOOSE and text.rstrip()[-1:] not in (".", "?", "!"))


def patience(text, done, spelling=False, tempo=1.0, opening=False):
    """Seconds of silence after which it is our turn. `opening`: they just picked up, and we haven't said anything yet.

    On 900 pauses in real phone talk, the transcriber's punctuation told more about who was finished than the turn model
    did (its 0-1 score is `done`), and people paused up to 0.4 s between two sentences. Having an answer ready takes us
    about that long anyway, so waiting for it costs nothing."""
    t = text.rstrip()
    x, w, end = 1 - done, words(t), t[-1:]
    # Shorten the gap only when the words and the model agree. Punctuation on
    # its own is unreliable, especially an automatic period after "uh...".
    early = max(0.0, done - 0.6) * 0.25
    if _THINKING.search(t) or t.endswith(("...", "…", "—", "-")):
        wait = 1.5 + 0.7 * x
    elif w and len(w) <= 2 and end != "?" and all(k in _HELLO for k in w):
        wait = 0.4 - early if opening else 1.0         # "Oh, hi." later on is only the start of what they want to say
    elif end in (",", ":", ";"):
        wait = 1.5 + 0.7 * x if dangling(t) else 0.9 + 0.7 * x
    elif w and len(w) <= 2 and all(k in _QUICK or k in _SOFT_ANSWERS for k in w):
        wait = 0.4 - early
    elif w and end not in ("?", "!") and dangling(text):
        wait = 1.5 + 0.7 * x
    elif end == "?":
        wait = 0.25 + 0.3 * x
    elif end and end in ".!":
        wait = 0.4 + 0.45 * x - early
    elif done >= 0.85 and len(w) > 1:
        wait = 0.5 + 0.7 * x                         # confident speech with no final punctuation
    else:
        wait = 0.9 + 0.7 * x
    if spelling or (end != "?" and _DICTATING.search(t)):
        wait = max(wait, 1.4)
    return wait * tempo


class Ear:
    def __init__(self, eng, call, tempo=1.0, murmurs=1.0):
        """`call` is told what we hear: heard_start(), heard_so_far(text), heard_pause(text, at) with the moment it becomes
        our turn, heard_more() if they go on after all, heard_turn(text), heard_gap() when a "mm-hm" fits,
        heard_over(text) when they talk while `call.speaking`, and heard_softly(text) while `call.expecting` an answer."""
        self.eng, self.call, self.tempo, self.murmurs = eng, call, tempo, murmurs
        self.vad = eng.vad.new_state()
        self.rest = np.zeros(0, np.float32)
        self.before = deque(maxlen=10)      # the 0.3 s before the voice was noticed
        self.recent = deque(maxlen=250)     # the last 8 s of this turn, for the turn model
        self.talking = False
        self.run = 0
        self.uid = 0                        # changes whenever they start or go on: older checks are out of date
        self.spelling = False               # we asked for a number, an email or an address
        self.opening = True                 # they just picked up and we haven't said anything yet
        self.last_murmur = 0.0
        self.quiet_at = time.monotonic()    # when they last stopped making sound
        self.began = 0.0                    # when they last started
        self.endless = False                # a sound that never pauses: it can't interrupt us
        self.check_ms = 0
        self.tasks = set()
        self._reset()

    def _reset(self):
        self.talking = False
        self.seg, self.said, self.pieces = [], [], []
        self.voiced = self.phrase = self.silent = self.run = 0
        self.pause = None
        self.check_task = self.partial_task = None
        self.over = None                    # talking over us: {"checks": n, "task": running}
        self.soft = None                    # a sound too soft to count as talking: [frames, voiced, silent]
        self.partial_at = 0
        self.recent.clear()

    def start_over(self):
        """Forget what they were saying (a person has the call now)."""
        self.close()
        self._reset()
        self.rest = self.rest[:0]
        self.before.clear()
        self.vad = self.eng.vad.new_state()
        self.endless = self.spelling = False
        self.uid += 1

    def _spawn(self, coro):
        t = asyncio.create_task(coro)
        self.tasks.add(t)

        def done(t):
            self.tasks.discard(t)
            if not t.cancelled() and t.exception():
                print(f"[ear] {t.exception()!r}", flush=True)
        t.add_done_callback(done)
        return t

    def close(self):
        for t in list(self.tasks):
            t.cancel()

    # ------------------------------------------------------------------ frames in
    def feed(self, x):
        """16 kHz float32 audio from the caller."""
        self.rest = np.concatenate([self.rest, x])
        while len(self.rest) >= 512:
            frame, self.rest = self.rest[:512], self.rest[512:]
            self._frame(frame, self.eng.vad.prob(self.vad, frame))

    def _frame(self, frame, p):
        if not self.talking:
            self.before.append(frame)
            self.run = self.run + 1 if p > 0.5 else 0
            self.endless &= p > 0.4
            if self.run >= START:
                self._begin()
            else:
                self._listen_closely(frame, p)
            return
        self.seg.append(frame)
        self.recent.append(frame)
        if p > 0.4:
            self.voiced += 1
            self.phrase += 1
            if self.silent:
                if self.silent >= PAUSE:
                    self.uid += 1
                    self.phrase = 1
                    if self.check_task:
                        self.check_task.cancel()       # free the hearing queue for the rest of their sentence
                        self.check_task = None
                    if self.pause:
                        self.pause = None
                        self.call.heard_more()
                self.silent = 0
            self._talking_over_us()
            size = len(self.seg) * FRAME_S
            if self.phrase * FRAME_S > NO_PAUSE_S:
                self.quiet_at, self.endless, self.phrase = time.monotonic(), True, 0
                self.uid += 1
                self.check_task = self._spawn(self._check(self.uid, force=True))
            elif size > MAX_PIECE_S:
                # Split immediately. A single incoming packet can contain several frames.
                seg, self.seg = self.seg, self.seg[-2:]
                self.said.append("")
                self.pieces.append(self._spawn(self._close_piece(seg, self.said, len(self.said) - 1)))
            elif self.voiced - self.partial_at > PARTIAL_S / FRAME_S:
                self.partial_at = self.voiced
                if not self.partial_task or self.partial_task.done():
                    self.partial_task = self._spawn(self._partial(self.uid))
            return
        if not self.silent:
            self.quiet_at = time.monotonic()
        self.silent += 1
        self.endless = False
        if self.silent == PAUSE:
            if self.partial_task:
                self.partial_task.cancel()
            self.check_task = self._spawn(self._check(self.uid))
        elif self.silent == GAP:
            self._maybe_murmur()

    @property
    def busy(self):
        """They are saying something (a TV that never stops doesn't count)."""
        return self.talking and not self.endless

    @property
    def turn_s(self):
        return self.voiced * FRAME_S

    def _begin(self):
        self._reset()
        self.talking = True
        self.uid += 1
        self.seg = list(self.before)
        self.recent.extend(self.seg)
        self.before.clear()
        self.voiced = self.phrase = START
        self.began = time.monotonic() - START * FRAME_S
        if not self.endless:
            self.over = {"checks": 0, "task": None}
            self.call.heard_start()

    # ------------------------------------------------------------------ a soft "mm-hmm"
    def _listen_closely(self, frame, p):
        if not self.call.expecting:
            self.soft = None
            return
        if p > SOFT and not self.soft:
            self.soft = [list(self.before), 1, 0]
        elif self.soft:
            s = self.soft
            s[0].append(frame)
            s[1], s[2] = (s[1] + 1, 0) if p > SOFT else (s[1], s[2] + 1)
            if s[2] >= SOFT_END:
                self.soft = None
                if s[1] >= START:
                    self.quiet_at = time.monotonic() - SOFT_END * FRAME_S
                    self._spawn(self._soft_answer(np.concatenate(s[0]), self.uid))

    async def _soft_answer(self, x, uid):
        text = self._or_hum(await hear(self.eng.stt.transcribe, x, prio=P_TURN), x)
        w = words(text)
        if uid != self.uid or not self.call.expecting or not self.call.heard_softly(text if w and all(k in _SOFT_ANSWERS for k in w) else ""):
            return
        at = self.quiet_at + 0.4 * self.tempo
        self.call.heard_pause(text, at)
        await asyncio.sleep(max(0.0, at - time.monotonic()))
        if uid == self.uid:                            # else it was only the start of what they had to say
            self.call.heard_turn(text)

    def _or_hum(self, text, x):
        """ "Mm-hmm." where the transcriber heard nothing, or only "And" or "Man.", in what was a hum. """
        w = words(text)
        if _THINKING.search(text):
            return text                                # "um" isn't assent
        return "Mm-hmm." if w in (["mm"], ["mmm"], ["mhm"]) or all(k in _NO_ANSWER for k in w) and len(w) < 3 and self.eng.hum(x) else text

    # ------------------------------------------------------------------ are they done?
    async def _check(self, uid, force=False):
        if uid != self.uid or not self.talking:
            return
        t0 = time.monotonic()
        audio = np.concatenate(self.seg)
        text, done = await asyncio.gather(
            hear(self.eng.stt.transcribe, audio, prio=P_TURN),
            hear(self.eng.turn.complete_prob, np.concatenate(self.recent), prio=P_TURN),
            return_exceptions=True)
        if self.pieces:
            # Don't answer the last few words of a long story while its start is still being read.
            # Cancelling this pause on resumed speech leaves those earlier pieces running.
            await asyncio.wait(self.pieces)
        if uid != self.uid or not self.talking:
            return
        if isinstance(text, Exception):
            print(f"[ear] could not transcribe a pause: {text!r}", flush=True)
            text = ""
        elif self.call.expecting and not self.said:
            text = self._or_hum(text, audio)
        if isinstance(done, Exception):
            print(f"[ear] could not score a pause: {done!r}", flush=True)
            done = 0.5                                  # the words are still usable
        self.check_ms = round((time.monotonic() - t0) * 1000)
        full = " ".join(x for x in (*self.said, text) if x).strip()
        # "Stop!" can finish before the first overlap probe. Yield as soon as
        # the call accepts the interruption, still waiting for them to finish.
        if not force and full and self.over and self.call.speaking:
            if self.call.heard_over(full, self.turn_s):
                self.over = None
        # A cough or a door is over at once: whoever was talking can go on.
        at = 0.0 if force or not words(full) else self.quiet_at + patience(full, done, self.spelling, self.tempo, self.opening)
        self.pause = {"text": full, "done": done, "at": at}
        if done < 0.5 and len(self.seg) * FRAME_S > PIECE_S:
            self.said.append(text)
            self.seg = self.seg[-2:]
        self.call.heard_pause(full, at)
        if self.silent >= GAP:                         # reading it took at least as long as the gap
            self._maybe_murmur()
        while (left := self.pause["at"] - time.monotonic()) > 0:
            await asyncio.sleep(left)
            if uid != self.uid or not self.talking:
                return
        self._reset()
        self.uid += 1
        self.call.heard_turn(full)

    async def _close_piece(self, seg, said, index):
        """Always put the result back into the turn it came from."""
        said[index] = await hear(self.eng.stt.transcribe, np.concatenate(seg), prio=P_TURN)

    async def _partial(self, uid):
        if uid != self.uid or not self.talking:
            return
        seg = self.seg
        text = await hear(self.eng.stt.transcribe, np.concatenate(seg), prio=P_BACKGROUND)
        if uid == self.uid and seg is self.seg and self.talking and not self.pause:
            self.call.heard_so_far(" ".join(x for x in (*self.said, text) if x).strip())

    def _maybe_murmur(self):
        """They told us a good bit and take a breath: show that we're listening. It isn't a turn, they can just go on."""
        now, p = time.monotonic(), self.pause
        if (not p or self.murmurs <= 0 or self.silent > 14 or self.call.speaking or self.spelling or self.turn_s < 2.5
                or self.phrase * FRAME_S < 1 or now - self.last_murmur < 6 / self.murmurs
                or getattr(self.call, "waiting", False) or now - getattr(self, "quiet_at", now) > 0.45):
            return
        text, done = p["text"], p["done"]
        if (not text or done >= 0.65 or text.endswith(("?", "!")) or (text.endswith(".") and done >= 0.45)
                or dangling(text) or _THINKING.search(text) or _DICTATING.search(text) or _NO_MURMUR.search(text)
                or random.random() >= (0.7 - 0.5 * done) * self.murmurs):
            return
        duration = self.call.heard_gap()
        if duration:
            self.last_murmur = now
            p["at"] = max(p["at"], now + duration + 0.1)

    # ------------------------------------------------------------------ talking over us
    def _talking_over_us(self):
        o = self.over
        if not o or o["task"] or not self.call.speaking:
            return
        if self.voiced * FRAME_S >= OVER_S + 0.2 * o["checks"]:
            o["task"] = self._spawn(self._what_over(o, self.uid))

    async def _what_over(self, o, uid):
        try:
            if uid != self.uid or self.over is not o:
                return
            text = await hear(self.eng.stt.transcribe, np.concatenate(self.seg), prio=P_BARGE)
        finally:
            o["task"] = None
        o["checks"] += 1
        if self.over is o and uid == self.uid and not self.pause and self.call.speaking and self.call.heard_over(text, self.turn_s):
            self.over = None

    async def last_words(self):
        """The line went dead: what they were saying when it did, if anything."""
        if not self.talking or self.voiced < 8:
            return " ".join(self.said).strip()
        seg, said, pieces = self.seg, self.said, self.pieces
        self._reset()
        self.uid += 1
        try:
            text = await asyncio.wait_for(hear(self.eng.stt.transcribe, np.concatenate(seg), prio=P_BARGE), 5)
        except Exception as e:
            print(f"[ear] last words lost: {e!r}", flush=True)
            text = ""
        if pieces:
            await asyncio.wait(pieces, timeout=1)
        return " ".join(x for x in (*said, text) if x).strip()


class Listener:
    """Writes down one side of a conversation between two people."""

    def __init__(self, eng, on_text):
        self.eng, self.on_text = eng, on_text
        self.vad = eng.vad.new_state()
        self.before = deque(maxlen=10)
        self.rest = np.zeros(0, np.float32)
        self.seg, self.run, self.silent = [], 0, 0
        self.tasks = set()

    def feed(self, x):
        self.rest = np.concatenate([self.rest, x])
        while len(self.rest) >= 512:
            frame, self.rest = self.rest[:512], self.rest[512:]
            p = self.eng.vad.prob(self.vad, frame)
            if not self.seg:
                self.before.append(frame)
                self.run = self.run + 1 if p > 0.5 else 0
                if self.run >= START:
                    self.seg, self.silent, self.run = list(self.before), 0, 0
                    self.before.clear()
                continue
            self.seg.append(frame)
            self.silent = 0 if p > 0.4 else self.silent + 1
            if self.silent >= 20 or len(self.seg) * FRAME_S > MAX_PIECE_S:
                self.flush()

    def flush(self):
        if self.seg:
            audio, self.seg = np.concatenate(self.seg), []
            t = asyncio.create_task(self._write(audio))
            self.tasks.add(t)
            t.add_done_callback(self.tasks.discard)

    async def finish(self):
        self.flush()
        if self.tasks:
            await asyncio.wait(self.tasks, timeout=5)

    async def _write(self, audio):
        try:
            text = await hear(self.eng.stt.transcribe, audio, prio=P_BACKGROUND)
        except Exception as e:
            print(f"[ear] could not write a line down: {e!r}", flush=True)
            return
        if words(text):
            self.on_text(text)

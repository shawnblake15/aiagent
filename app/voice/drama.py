"""Local Drama 3 P95 speech for Switchboard. Built with Fish Audio.

Run python -m app.voice.drama with the dashboard stopped to exercise both voices
on the new GPU. No output is played, stored, or sent to a phone.
"""
import contextlib
import os
import queue
import threading
import time
import traceback
from collections import deque

import numpy as np
import soundfile as sf

from .. import config
from ..resample import StreamResampler
from .drama_native import DramaSession

SR = 24000


def references():
    """Use only the project's synthetic speech, never audio from a customer."""
    def read(name):
        audio, rate = sf.read(config.ROOT / "samples" / name, dtype="float32")
        if rate != SR or audio.ndim != 1:
            raise ValueError(f"Expected a mono 24 kHz synthetic voice sample in {name}")
        return audio

    # Maya finishes by 4.8 s. Ben starts after 5.3 s. In the exchange, the
    # simulated customer's last sentence ends before Ben's reply at 8.8 s.
    both = read("maya-and-ben.wav")
    shared = "Oh, I'm sorry. I had that backwards. Was it Thursday morning that worked for you?"
    maya = np.concatenate((both[:int(4.9 * SR)], read("maya-callback.wav")))
    ben = np.concatenate((both[int(5.3 * SR):], read("ben-exchange.wav")[int(8.6 * SR):]))
    return {
        "Maya": (maya, shared + " Yeah, I get that. Do you want me to call you back when you're home?"),
        "Ben": (ben, shared + " Well, that depends a bit on the roof. Want me to get someone to work it out with you?"),
    }


class Speech:
    """Resample continuously across codec events and keep a brief natural release."""
    def __init__(self):
        self.resample = StreamResampler(44100, SR)
        self.quiet = np.empty(0, np.float32)
        self.started = False

    def convert(self, chunk, last=False):
        if not np.isfinite(chunk).all():
            raise ValueError("Drama 3 emitted invalid audio")
        if last:
            # Flush both the resampler's partial input block and filter delay.
            chunk = np.concatenate((chunk, np.zeros(294, np.float32)))
        audio = self.resample(chunk)
        loud = np.flatnonzero(np.abs(audio) > .004)
        sound = np.empty(0, np.float32)
        if len(loud):
            end = loud[-1] + 1
            sound = np.concatenate((self.quiet, audio[:end]))
            if not self.started:
                sound = sound[max(0, len(self.quiet) + loud[0] - SR // 25):]
                self.started = True
            self.quiet = audio[end:]
        else:
            self.quiet = np.concatenate((self.quiet, audio))
        self.quiet = self.quiet[-(SR // 2 if self.started else SR // 25):]
        if last and self.started:
            tail = self.quiet[:SR // 8]
            sound = np.concatenate((sound, tail, np.zeros(SR // 5 - len(tail), np.float32)))
        return (np.clip(sound, -1, 1) * 32767).astype(np.int16)


def warmup(session, refs):
    """Verify actual CUDA speech with each reference and prime the in-memory reference cache."""
    for name, ref in refs.items():
        chunks = []
        start = time.monotonic()
        session.speak("Hello, how are you today?", ref, chunks.append)
        audio = np.concatenate(chunks) if chunks else np.empty(0)
        if len(audio) < 4410 or not np.isfinite(audio).all() or np.max(np.abs(audio)) < .01:
            raise RuntimeError(f"Drama 3 produced no usable speech for {name}")
        print(f"[voice] Drama 3 P95 {name}: {len(audio)/44100:.2f} s audio in "
              f"{time.monotonic()-start:.2f} s", flush=True)


class DramaSpeaker(threading.Thread):
    """Single resident CUDA session. Concurrent sentences wait for their turn."""
    def __init__(self, deliver):
        super().__init__(daemon=True)
        self.deliver = deliver
        self.ready = threading.Event()
        self.inbox = queue.Queue()
        self.waiting = deque()
        self.voices = references()
        self.busy = 0.0

    def _drain(self, active=None):
        # The native callback is synchronous. Stop forwarding as soon as a caller
        # interrupts, even though the native session must finish the current line.
        while True:
            try:
                op, arg = self.inbox.get(block=active is None and not self.waiting)
            except queue.Empty:
                return
            if op == "say":
                self.waiting.append(arg)
            elif op == "stop":
                client, number = arg
                for job in [active, *self.waiting]:
                    if job is not None and job.client is client and number in (None, job.id):
                        job.stopped = True
                self.waiting = deque(job for job in self.waiting if not job.stopped)

    def _say(self, session, job):
        speech = Speech()

        def send(chunk, last=False):
            self.busy = time.monotonic()
            self._drain(job)
            if not job.stopped:
                samples = speech.convert(chunk, last)
                if len(samples) or last:
                    self.deliver(job, samples, last)

        self.busy = time.monotonic()
        try:
            session.speak(job.text, self.voices[job.voice], send)
            send(np.empty(0, np.float32), True)
        finally:
            self.busy = 0.0

    def _watch(self):
        while True:
            time.sleep(1)
            since = self.busy
            if since and time.monotonic() - since > 45:
                print("[voice] Drama 3 stopped producing audio", flush=True)
                os._exit(3)

    def run(self):
        try:
            with contextlib.closing(DramaSession(config.RUNTIME)) as session:
                warmup(session, self.voices)
                self.ready.set()
                threading.Thread(target=self._watch, daemon=True).start()
                while True:
                    self._drain()
                    self._say(session, self.waiting.popleft())
        except BaseException:
            # Closing the WebSocket tells all pending callers to use the same
            # failure path as a stopped Spero/VoxCPM2 helper.
            traceback.print_exc()
            os._exit(3)


if __name__ == "__main__":
    with contextlib.closing(DramaSession(config.RUNTIME)) as engine:
        warmup(engine, references())

"""The natural voice, in its own process. It owns the graphics card's speech model, so if the card faults, this process
dies and comes back while the calls carry on with the processor voice.

    python -m app.voice.server

One local WebSocket carries every call:
  to here    {"op": "say", "id": 7, "voice": "Hadley", "text": "...", "turn": "c1-12", "speed": 1.0}
             {"op": "stop", "id": 7}
  from here  {"engine": "...", "voices": [...]} once, then binary: id (uint32), last (uint8), 16-bit audio at 24 kHz
Sentences with the same "turn" are spoken as one stretch of speech: each carries on from how the last one sounded.
"""
import asyncio
import json
import os
import queue
import struct
import threading
import time
import traceback
from collections import OrderedDict

import numpy as np
from scipy.signal import butter, sosfilt
import torch
import websockets

from .. import config, delivery, gpu
from . import pack
from .spero import SR, Spero

FRAME = SR // 50               # 20 ms
QUIET = 0.004                  # below this a 20 ms frame counts as silence
PREROLL = 2                    # keep 40 ms of soft consonants before the first strong sound
TAIL = 9                       # emit up to 180 ms of trailing quiet without looking ahead
LONGEST_PAUSE = 25             # an internal pause can last half a second
FADE_IN = np.linspace(0, 1, SR * 3 // 1000, dtype=np.float32)
FADE_OUT = np.linspace(1, 0, SR * 8 // 1000, dtype=np.float32)
CONTEXT = 200                  # pieces of 80 ms (16 s) of what was just said that the next sentence hears
FIRST = 0.4                    # seconds of a sentence that are made as fast as the card can,
AHEAD = 1.0                    # and what is kept in hand later. More only makes the others wait
LOUDNESS = 0.075               # what every voice is brought to while it speaks (about -22 dBFS)
LOW_CUT = butter(2, 48, btype="highpass", fs=SR, output="sos")


class Job:
    __slots__ = ("id", "client", "voice", "text", "turn", "speed", "state", "limit", "skip", "count", "stopped", "words",
                 "since", "sent", "pending", "key", "tone")

    def __init__(self, client, d):
        self.id, self.client, self.voice, self.text, self.turn = d["id"], client, d["voice"], d["text"], d["turn"]
        self.speed, self.words = d.get("speed", 1.0), len(self.text.split())
        tone = d.get("tone")
        self.tone = tone if tone in ("warm", "soft", "clear") else "normal"
        self.key = (client, self.voice, self.turn)
        self.count, self.stopped, self.since = 0, False, 0.0
        self.sent, self.pending = 0, []       # playable samples and quiet frames still awaiting a word

    def can_wait(self):
        """Whether it has enough sound in hand: it gets the first bit at once, and then runs up a reserve little by little."""
        if self.turn.startswith("preview-"):           # the dashboard plays it when all of it is there
            return False
        # Generated silence that was trimmed gives the listener no buffer.
        made, played = self.sent / SR, self.speed * (time.monotonic() - self.since)
        return made > min(FIRST + 1.5 * played, AHEAD + played)


class Turn:
    """What a voice has said so far without the other side speaking."""
    __slots__ = ("said", "decoder", "quiet", "loud", "gain", "filter_state")

    def __init__(self, loud):
        self.said = []
        self.loud = loud                # how loud the voice has been lately, before we even it out
        self.gain = LOUDNESS / loud
        self.decoder = None
        self.filter_state = np.zeros((len(LOW_CUT), 2))
        self.quiet = 0                  # how many quiet frames have actually been sent since the last word

    def filter_audio(self, samples):
        """Remove decoder rumble before the silence detector can mistake it for a first consonant."""
        # Carry phase across chunks of one turn, even if the scheduler moves it to another row.
        out, self.filter_state = sosfilt(LOW_CUT, samples, zi=self.filter_state)
        return out.astype(np.float32)

    def lead(self):
        """A pause belongs to both sentences. Leave a little more room after a question than after 'Sure.'."""
        if not self.said:
            return PREROLL
        previous = self.said[-1][0]
        if previous.endswith("?"):
            gap = 18
        elif len(previous.split()) <= 2 or previous.endswith(","):
            gap = 10
        else:
            gap = 15
        return max(PREROLL, gap - self.quiet)

    def context(self):
        while sum(len(p) for _, p in self.said) > CONTEXT:
            self.said.pop(0)
        return " ".join(t for t, _ in self.said), torch.cat([p for _, p in self.said]) if self.said else None


def soften(x):
    """Rounds off the odd shout and leaves everything else exactly as it is."""
    a = np.abs(x)
    return np.where(a < 0.6, x, np.sign(x) * (0.6 + 0.35 * np.tanh((a - 0.6) / 0.35)))


class Speaker(threading.Thread):
    """Speaks up to `rows` sentences at once. Not everybody talks at the same time, so that is enough for more calls than that."""

    def __init__(self, deliver, rows=8 if config.MAX_CALLS <= 10 else 16):
        super().__init__(daemon=True)
        self.deliver, self.rows = deliver, rows
        self.inbox = queue.Queue()
        self.turns = OrderedDict()
        self.ready = threading.Event()
        self.busy = 0.0                 # since when the card works on something, 0 while there is nothing to do
        self.voices = {name: v for name, v in pack.about().items() if v.get("natural")}
        self.references = {}
        self.takes = {}

    def _load(self):
        self.eng = Spero(config.SPERO_DIR, rows=self.rows, people=pack.people())
        self.references = {name: (text, codes.cuda()) for name, (text, codes, _) in pack.references().items()}
        self.takes = {(name, tone): (text, codes.cuda()) for tone in ("warm", "soft")
                      for name, (text, codes, _) in pack.references(tone).items()}

    def run(self):
        try:
            t = time.time()
            self._load()
            print(f"[voice] {config.VOICE_ENGINE} ready in {time.time() - t:.1f} s", flush=True)
            self.ready.set()
            threading.Thread(target=self._watch, daemon=True).start()
            self._loop()
        except BaseException:
            traceback.print_exc()
            print(f"[voice] {config.VOICE_ENGINE} stopped", flush=True)
            os._exit(3)

    def _watch(self):
        """A card can also hang without a word. A new process gets it going again."""
        while True:
            time.sleep(1)
            since = self.busy
            if since and time.monotonic() - since > 5:
                print("[voice] the graphics card doesn't answer any more", flush=True)
                os._exit(3)

    def _turn(self, job, loud):
        turn = self.turns.get(job.key)
        if turn is None:
            turn = self.turns[job.key] = Turn(loud)
            if len(self.turns) > 2 * config.MAX_CALLS + 4:         # each keeps 5 MB on the graphics card
                self.turns.popitem(last=False)
        else:
            self.turns.move_to_end(job.key)
        job.state = turn
        return turn

    def _start(self, job, row):
        turn = self._turn(job, self.voices[job.voice]["loud"])
        text0, before = turn.context()
        decoder = turn.decoder if before is not None else None
        # The example sets the speaker's rhythm before the first word of a fresh reply. Feed its
        # codes only to the talker, never to the audio decoder or to the caller's history. Within
        # a reply the voice can follow its own previous sentence and resume its decoder instead.
        if before is None and job.voice in self.references:
            text0, before = self.takes.get((job.voice, job.tone), self.references[job.voice])
        job.skip = 0 if before is None else len(before)
        voice = self.voices[job.voice]
        # Keep the auditioned attack for introductions in preview and live speech.
        # Unrelated lines still get a different performance on every turn.
        seed = hash((job.turn, job.id)) & 0x7FFFFFFF
        line = job.text
        if decoder is None and job.tone == "warm" and "intro_seed" in voice:
            line = delivery.introduction(line)
            if line != job.text:
                seed = voice["intro_seed"]
        room = self.eng.start(row, self.eng.tokens(text0 + " " + line), voice["natural"],
                              seed, before, max(2, job.words))
        self.eng.reset_decoder(row, decoder)
        onset = voice.get("onset")
        if onset and decoder is None and job.tone != "clear" and job.words >= 3:
            self.eng.expression(row, job.skip, **onset)
        job.limit = min(room, 20 + 8 * job.words)      # nobody needs 0.6 s per word: it has lost its way

    def _piece(self, job, audio, stop):
        job.count += not stop
        last = bool(stop) or job.count >= job.limit
        return self._tidy(job, job.state.filter_audio(audio), last, stop), last

    def _remember(self, job, row):
        job.state.said.append((job.text, self.eng.hist[row, job.skip:job.skip + job.count].clone()))
        job.state.decoder = self.eng.save_decoder(row)

    def _loop(self):
        waiting, active = [], []
        while True:
            self.busy = 0.0
            while not (waiting or active) or not self.inbox.empty():
                op, arg = self.inbox.get()
                if op == "say":
                    waiting.append(arg)
                else:                                  # stop: arg = (client, id or None for everything)
                    for j in waiting + active:
                        if j.client is arg[0] and arg[1] in (None, j.id):
                            j.stopped = True
                    waiting = [j for j in waiting if not j.stopped]
                    if arg[1] is None:
                        for key in list(self.turns):
                            if key[0] is arg[0]:
                                del self.turns[key]
            self.busy = time.monotonic()
            for r in range(len(active) - 1, -1, -1):
                if active[r].stopped:
                    self.turns.pop(active[r].key, None)
                    self._free(active, r)
            busy, new = {j.key for j in active}, 0
            for j in list(waiting):
                if len(active) >= self.rows or new == 2:
                    break
                if j.key not in busy:
                    waiting.remove(j)
                    busy.add(j.key)
                    try:
                        self._start(j, len(active))
                    except ValueError as e:            # far too long: the clear voice reads it
                        print(f"[voice] {e}", flush=True)
                        self.turns.pop(j.key, None)
                        self.deliver(j, np.zeros(0, np.int16), True)
                        continue
                    new += 1
                    active.append(j)
            if not active:
                continue
            if all(j.can_wait() for j in active):
                with self.inbox.not_empty:             # until somebody wants something, or it is time to go on
                    if not self.inbox.queue:
                        self.inbox.not_empty.wait(0.03)
                continue
            audio, stop = self.eng.tick(len(active))
            for r in range(len(active) - 1, -1, -1):
                j = active[r]
                pcm, last = self._piece(j, audio[r], stop[r])
                if len(pcm) or last:
                    self.deliver(j, pcm, last)
                if last:
                    if j.sent and stop[r]:
                        self._remember(j, r)
                    else:  # Never teach the next sentence a pairing of text and missing or truncated audio.
                        self.turns.pop(j.key, None)
                    self._free(active, r)

    def _free(self, active, r):
        self.eng.drop(r, len(active))
        active[r] = active[-1]
        active.pop()

    def _tidy(self, job, audio, last, eos=False):
        """Keep the soft starts and ends of words, with one natural pause across each sentence boundary."""
        turn = job.state
        if eos:
            # At EOS the decoder rings out on a copy of the last code. Keep just enough for a
            # smooth release if the speaker stopped abruptly, never replay a whole syllable.
            if not job.sent or turn.quiet:
                return np.zeros(0, np.int16)
            audio = audio[:FRAME]
        f = audio.reshape(-1, FRAME)
        level = np.sqrt((f * f).mean(1))
        voiced = level[level > 0.3 * turn.loud]
        if len(voiced) > 2:
            turn.loud += 0.04 * (float(np.sqrt((voiced ** 2).mean())) - turn.loud)
        gain = min(LOUDNESS / max(turn.loud, 0.01), 6)
        frames = (audio * np.linspace(turn.gain, gain, len(audio), dtype=np.float32)).reshape(f.shape)
        turn.gain = gain

        out = []
        for frame, loud in zip(frames, level > QUIET):
            if loud:
                out.extend(job.pending)
                job.pending.clear()
                turn.quiet = 0
            elif (job.sent or out) and turn.quiet < TAIL:
                turn.quiet += 1
            else:
                # Keep the frames nearest the next word, not the ones nearest the cutoff.
                hold = LONGEST_PAUSE - TAIL if job.sent or out else turn.lead()
                job.pending.append(frame)
                del job.pending[:-hold]
                continue
            out.append(frame)
        if not out:
            return np.zeros(0, np.int16)
        x = np.concatenate(out)
        if not job.sent:
            job.since = time.monotonic()
            x[:len(FADE_IN)] *= FADE_IN
        if last:
            x[-len(FADE_OUT):] *= FADE_OUT
        job.sent += len(x)
        return (soften(x) * 32767).astype(np.int16)


class VoxSpeaker(Speaker):
    """The last VoxCPM2 patch contains real audio, including the end of the last word."""

    def _load(self):
        from .vox import Vox
        self.eng = Vox(self.rows)
        if missing := self.voices.keys() - self.eng.refs.keys():
            raise ValueError(f"Missing VoxCPM2 references for {sorted(missing)}")

    def _start(self, job, row):
        turn = self._turn(job, 0.085)
        previous = turn.said[-1] if turn.said and len(turn.said[-1][1]) <= 80 else None
        room = self.eng.start(row, job.voice, job.text, job.tone, previous)
        job.limit = min(room, 10 + 4 * job.words)

    def _piece(self, job, audio, stop):
        job.count += 1
        last = bool(stop) or job.count >= job.limit
        return self._tidy(job, job.state.filter_audio(audio), last), last

    def _remember(self, job, row):
        # One previous sentence is enough for continuity. Never reuse another call's audio.
        job.state.said[:] = [(job.text, self.eng.hist[row, :job.count].clone())]


async def main():
    gpu.goes_first()
    loop = asyncio.get_running_loop()
    boxes = {}

    def deliver(job, pcm, last):
        msg = struct.pack("<IB", job.id, last) + pcm.tobytes()
        loop.call_soon_threadsafe(lambda: job.client in boxes and boxes[job.client].put_nowait(msg))

    if config.VOICE_ENGINE == "drama3":
        from .drama import DramaSpeaker
        speaker = DramaSpeaker(deliver)
    else:
        speaker_type = VoxSpeaker if config.VOICE_ENGINE == "voxcpm2" else Speaker
        speaker = speaker_type(deliver, rows=2) if config.VOICE_TEST else speaker_type(deliver)
    speaker.start()
    await asyncio.to_thread(speaker.ready.wait)

    async def client(ws):
        box = boxes[ws] = asyncio.Queue()
        await ws.send(json.dumps({"voices": list(speaker.voices), "engine": config.VOICE_ENGINE}))

        async def pump():
            while True:
                await ws.send(await box.get())
        sender = asyncio.create_task(pump())
        try:
            async for m in ws:
                d = json.loads(m)
                if d["op"] == "stop":
                    speaker.inbox.put(("stop", (ws, d["id"])))
                elif d["voice"] in speaker.voices:
                    speaker.inbox.put(("say", Job(ws, d)))
        except websockets.ConnectionClosed:
            pass
        finally:
            sender.cancel()
            boxes.pop(ws, None)
            speaker.inbox.put(("stop", (ws, None)))

    async with websockets.serve(client, "127.0.0.1", config.VOICE_PORT, max_size=2 ** 20, compression=None):
        print(f"[voice] listening on port {config.VOICE_PORT}", flush=True)
        await asyncio.Future()


if __name__ == "__main__":
    asyncio.run(main())

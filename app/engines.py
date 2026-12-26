"""The agents' ears, shared by every call: is someone speaking, have they finished, and what did they say.

- VAD   Silero v5: speech or not, for every 32 ms of audio (<0.1 ms each). State is kept per call.
- Turn  Smart Turn v3.2: "have they finished their thought?" from the sound of it (~12 ms).
- STT   English Cohere Transcribe 2 Nano or NVIDIA Parakeet TDT 0.6B v3.
- Hum   is this sound an "mm-hmm"? (~1 ms) Soft ones come out of the STT as nothing, or as "Man."

All of it runs on the processor. The graphics card is left to the language model and the voice, and a graphics
fault can't make a live call go deaf.
"""
import asyncio
import itertools
import json
import queue
import threading
import time
from collections import deque

import numpy as np
import onnxruntime as ort

from .config import ASSETS_DIR, STT_DIR, STT_ENGINE, TURN_MODEL, VAD_MODEL

SR_IN = 16000   # everything the agents hear is 16 kHz mono


def _session(path, threads=1):
    so = ort.SessionOptions()
    so.inter_op_num_threads = 1
    so.intra_op_num_threads = threads
    so.add_session_config_entry("session.intra_op.allow_spinning", "0")   # idle threads sleep instead of burning a core
    return ort.InferenceSession(str(path), sess_options=so, providers=["CPUExecutionProvider"])


class VAD:
    FRAME = 512  # 32 ms at 16 kHz; what Silero v5 expects
    CONTEXT = 64

    def __init__(self):
        self.sess = _session(VAD_MODEL)

    def new_state(self):
        return {"state": np.zeros((2, 1, 128), np.float32), "ctx": np.zeros((1, self.CONTEXT), np.float32)}

    def prob(self, st, frame):
        x = np.concatenate([st["ctx"], frame.reshape(1, -1)], axis=1)
        out, st["state"] = self.sess.run(None, {"input": x, "state": st["state"], "sr": np.array(SR_IN, np.int64)})
        st["ctx"] = x[:, -self.CONTEXT:]
        return float(out[0][0])


class TurnDetector:
    WINDOW = 8 * SR_IN

    def __init__(self):
        from transformers import WhisperFeatureExtractor
        self.fe = WhisperFeatureExtractor(chunk_length=8)
        self.sess = _session(TURN_MODEL, threads=2)

    def complete_prob(self, audio):
        audio = audio[-self.WINDOW:]
        if len(audio) < self.WINDOW:  # pad at the front, like the reference implementation
            audio = np.concatenate([np.zeros(self.WINDOW - len(audio), np.float32), audio])
        feats = self.fe(audio, sampling_rate=SR_IN, return_tensors="np", padding="max_length",
                        max_length=self.WINDOW, truncation=True, do_normalize=True).input_features
        return float(self.sess.run(None, {"input_features": feats.astype(np.float32)})[0].reshape(-1)[0])


class Hum:
    """A small linear classifier over 20 frequency bands, trained on 378 hums and 4,000 words of the AMI meeting corpus. On people
    it had not heard it found 72 % of the hums on a headset and 64 % on a phone line, and took 3 % of short words for one."""
    def __init__(self):
        d = np.load(ASSETS_DIR / "hum.npz")
        self.w, self.b, self.bank = d["w"], float(d["b"]), d["bank"]

    def __call__(self, x):
        n = 1 + max(0, len(x) - 512) // 160
        x = np.pad(x, (0, max(0, 512 - len(x))))
        frames = np.lib.stride_tricks.sliding_window_view(x, 512)[::160][:n]
        power = np.abs(np.fft.rfft(frames * np.hanning(512), axis=1)) ** 2 @ self.bank.T + 1e-9
        total = power.sum(1)
        loud = total > total.max() * 0.01
        bands = 10 * np.log10(power[loud] / total[loud, None] + 1e-5)
        change = np.abs(np.diff(bands, axis=0)).mean(0) if loud.sum() > 2 else np.zeros(bands.shape[1])
        x = np.concatenate([bands.mean(0), np.percentile(bands, 85, axis=0), np.percentile(bands, 15, axis=0), change, [np.log(loud.sum())]])
        return float(x @ self.w + self.b) > 1.5


class STT:
    """Greedy transducer decoding around the exported encoder and decoder."""
    DURATIONS = (0, 1, 2, 3, 4)   # frames a token can cover; read from the scores after the vocabulary
    MAX_SYMBOLS = 10              # per frame, so a confused decoder can't loop

    def __init__(self):
        from transformers import AutoProcessor
        self.proc = AutoProcessor.from_pretrained("nvidia/parakeet-tdt-0.6b-v3")
        self.vocab = [line.rsplit(" ", 1)[0] for line in (STT_DIR / "vocab.txt").read_text(encoding="utf-8").splitlines()]
        self.enc = _session(STT_DIR / "encoder-model.int8.onnx", threads=4)
        self.dec = _session(STT_DIR / "decoder_joint-model.int8.onnx")
        shapes = {i.name: [d if isinstance(d, int) else 1 for d in i.shape] for i in self.dec.get_inputs()}
        self.zero = tuple(np.zeros(shapes[k], np.float32) for k in ("input_states_1", "input_states_2"))

    def transcribe(self, audio):
        if len(audio) < SR_IN // 10:
            return ""
        peak = float(np.abs(audio).max())
        if 0 < peak < 0.3:        # quiet phone audio: gentle normalisation helps recognition
            audio = audio * (0.3 / peak)
        feats = self.proc(audio.astype(np.float32), sampling_rate=SR_IN, return_tensors="np")["input_features"].astype(np.float32)
        out, n = self.enc.run(None, {"audio_signal": feats.transpose(0, 2, 1), "length": np.array([feats.shape[1]], np.int64)})
        enc, n = out[0].T, int(n[0])
        size = len(self.vocab)
        blank = prev = size - 1
        state, tokens, t, same_frame = self.zero, [], 0, 0
        one = np.array([1], np.int32)
        while t < n:
            scores, s1, s2 = self.dec.run(["outputs", "output_states_1", "output_states_2"], {
                "encoder_outputs": enc[t][None, :, None], "targets": np.array([[prev]], np.int32), "target_length": one,
                "input_states_1": state[0], "input_states_2": state[1]})
            scores = scores.reshape(-1)
            k, step = int(scores[:size].argmax()), self.DURATIONS[int(scores[size:].argmax())]
            if k != blank:
                tokens.append(k)
                prev, state = k, (s1, s2)
            elif step == 0:
                step = 1
            same_frame = same_frame + 1 if step == 0 else 0
            if same_frame >= self.MAX_SYMBOLS:
                step, same_frame = 1, 0
            t += step
        return "".join(self.vocab[k] for k in tokens).replace("\u2581", " ").strip()


class CohereNano:
    """Local no1s-aip-hf/cohere-transcribe-2.0-nano-onnx export, English verbatim.

    The encoder includes its own feature extractor. Keep hesitations and corrections
    because the turn detector uses them to tell when someone is still thinking.
    """
    WINDOW = 30 * SR_IN
    MAX_TOKENS = 448

    def __init__(self):
        meta = json.loads((STT_DIR / "prompts.json").read_text(encoding="utf-8"))
        self.prompt = np.array([meta["modes"]["verbatim"]["en"]], dtype=np.int64)
        self.eos = meta["eos"]
        special = set(meta["special"])
        vocab = json.loads((STT_DIR / "vocab.json").read_text(encoding="utf-8"))
        self.pieces = [b"" if i in special else self._piece(t) for i, t in enumerate(vocab)]
        self.enc = _session(STT_DIR / "encoder.onnx", threads=4)
        self.dec = _session(STT_DIR / "decoder.int8.onnx", threads=2)

    @staticmethod
    def _piece(token):
        # A name can span several UTF-8 byte tokens. Decode only after joining.
        if len(token) == 6 and token.startswith("<0x") and token.endswith(">"):
            return bytes.fromhex(token[3:5])
        return token.replace("\u2581", " ").encode("utf-8")

    def transcribe(self, audio):
        if len(audio) < SR_IN // 10 or not np.any(audio):
            return ""
        audio = np.asarray(audio, dtype=np.float32)
        # Ear normally splits at pauses or 24 s. Also handle longer standalone clips.
        if len(audio) > self.WINDOW:
            count = (len(audio) + self.WINDOW - 1) // self.WINDOW
            parts = (self.transcribe(chunk) for chunk in np.array_split(audio, count))
            return " ".join(filter(None, parts))
        # Keep brief answers like "no" even when the entire clip is under half a second.
        if len(audio) < SR_IN // 2:
            audio = np.pad(audio, (0, SR_IN // 2 - len(audio)))
        keys, values = self.enc.run(["cross_k", "cross_v"], {"waveform": audio[None, :]})
        # Only the sessions and immutable prompt are shared across the hearing workers.
        empty = np.empty((4, 1, 4, 0, 128), dtype=np.float32)
        inputs = {"cross_k": keys, "cross_v": values, "input_ids": self.prompt,
                  "past_k": empty, "past_v": empty}
        result = bytearray()
        for _ in range(self.MAX_TOKENS):
            scores, inputs["past_k"], inputs["past_v"] = self.dec.run(
                ["logits", "present_k", "present_v"], inputs)
            token = int(scores[0].argmax())
            if token == self.eos:
                break
            result.extend(self.pieces[token])
            inputs["input_ids"] = np.array([[token]], dtype=np.int64)
        return result.decode("utf-8", errors="replace").strip()


def load_stt():
    if STT_ENGINE == "cohere-nano":
        return CohereNano()
    if STT_ENGINE == "parakeet":
        return STT()
    raise ValueError(f"Unknown STT_ENGINE {STT_ENGINE!r}")


# With 15 calls sharing one processor the order matters: whatever a waiting caller would notice as silence goes first.
P_TURN, P_BARGE, P_BACKGROUND = range(3)   # end-of-turn checks, interruption checks, handed-over calls


class _Workers:
    def __init__(self, threads):
        self.q = queue.PriorityQueue()
        self.n = itertools.count()
        self.waits = deque(maxlen=400)     # recent queue waits in ms (urgent jobs only)
        for i in range(threads):
            threading.Thread(target=self._run, name=f"hearing-{i}", daemon=True).start()

    def submit(self, prio, fn, args):
        loop = asyncio.get_running_loop()
        fut = loop.create_future()
        self.q.put((prio, next(self.n), time.monotonic(), loop, fut, fn, args))
        return fut

    @staticmethod
    def _resolve(fut, result, error):
        if not fut.done():
            fut.set_exception(error) if error else fut.set_result(result)

    def _run(self):
        while True:
            prio, _, t, loop, fut, fn, args = self.q.get()
            if fut.cancelled():            # the caller spoke again: skip stale work
                continue
            if prio == P_TURN:
                self.waits.append((time.monotonic() - t) * 1000)
            result = error = None
            try:
                result = fn(*args)
            except Exception as e:
                error = e
            try:
                loop.call_soon_threadsafe(self._resolve, fut, result, error)
            except RuntimeError:           # that event loop has closed
                pass


WORKERS = _Workers(3)


async def hear(fn, *args, prio=P_TURN):
    return await WORKERS.submit(prio, fn, args)


class Ears:
    def __init__(self):
        t = time.perf_counter()
        self.vad, self.turn, self.stt, self.hum = VAD(), TurnDetector(), load_stt(), Hum()
        self.turn.complete_prob(np.zeros(SR_IN, np.float32))       # warm up, so the first call is as fast as the hundredth
        for seconds in (1, 3):
            self.stt.transcribe(np.random.randn(SR_IN * seconds).astype(np.float32) * 0.01)
        print(f"[ears] {STT_ENGINE} on CPU ready in {time.perf_counter() - t:.1f}s", flush=True)

"""Direct 24 kHz speech from Kyutai Pocket TTS 4.0.1, using the stock English presets.

The upstream streaming iterator owns two threads and assumes that every row starts
at once. Here a single scheduler advances the model one 80 ms frame at a time.
Each live line has its own attention offsets, decoder, noise and stopping point.
"""
import json
import math
from pathlib import Path
from tempfile import TemporaryDirectory

import torch
from torch import nn


class RowCache:
    """Use an independent write position for each speaker, including newly arrived calls."""
    def __init__(self, original):
        self.init_state = original.init_state
        self.increment_step = original.increment_step

    def rope_offset(self, state, batch_size, device):
        return state["offset"]

    def append_and_get(self, k, v, state):
        cache, start = state["cache"], state["offset"]
        length, capacity = k.shape[1], cache.shape[2]
        index = (start[:, None] + torch.arange(length, device=k.device)) % capacity
        cache.scatter_(2, index[None, :, :, None, None].expand(2, *k.shape), torch.stack((k, v)))
        # Mimi only attends to the most recent 250 positions. Its ring holds a full
        # window plus all new queries, so even the first query sees its entire past.
        end = start[:, None] + length - 1
        positions = end - (end - torch.arange(capacity, device=k.device)) % capacity
        return cache[0].transpose(1, 2), cache[1].transpose(1, 2), positions, start


class RowRotation(nn.Module):
    def __init__(self, attention):
        super().__init__()
        d = attention.dim_per_head
        power = -2 * math.log(attention.rope.max_period) / d
        self.register_buffer("frequency", torch.exp(torch.arange(d // 2, dtype=torch.float32) * power))

    def forward(self, q, k, offset):
        pos = offset[:, None] + torch.arange(q.shape[1], device=q.device)
        angle = pos[:, :, None, None] * self.frequency
        c, s = angle.cos(), angle.sin()

        def rotate(x):
            a, b = x[..., ::2], x[..., 1::2]
            return torch.stack((a * c - b * s, a * s + b * c), dim=-1).flatten(-2)
        return rotate(q), rotate(k)


def _rows(state, start, stop):
    """Views into a batch. Only the attention cache has a K/V dimension before the batch."""
    return {name: {key: x[:, start:stop] if key == "cache" else x[start:stop] for key, x in layer.items()}
            for name, layer in state.items()}


def load_local(folder):
    """Resolve model paths without changing the working directory of other threads."""
    from pocket_tts import TTSModel
    source = (folder / "local.yaml").read_text(encoding="utf-8-sig")
    for filename in ("model.safetensors", "tokenizer.json"):
        source = source.replace(": " + filename, ": " + json.dumps(str(folder / filename)))
    with TemporaryDirectory() as temp:
        cfg = Path(temp) / "english.yaml"
        cfg.write_text(source, encoding="utf-8")
        return TTSModel.load_model(config=cfg).eval()


class Pocket:
    CAPACITY = 640

    @torch.inference_mode()
    def __init__(self, folder, voices, rows, device="cuda"):
        from pocket_tts.modules.attention import StreamingMultiheadAttention
        from pocket_tts.modules.stateful_module import init_states
        self.model = m = load_local(folder)
        self.rows, self.device = rows, device
        self.speakers = {}
        for voice in set(voices):
            state = m.get_state_for_audio_prompt(str(folder / (voice + ".safetensors")))
            self.speakers[voice] = {k: {n: v.to(device) for n, v in st.items()} for k, st in state.items()}
        for a in m.modules():
            if isinstance(a, StreamingMultiheadAttention):
                a._cache_backend = RowCache(a._cache_backend)
                a.rope = RowRotation(a)
        m.to(device)
        self.stride = int(m.mimi.encoder_frame_rate / m.mimi.frame_rate)
        self.flow = init_states(m.flow_lm, rows, self.CAPACITY)
        self.mimi = init_states(m.mimi, rows, 250 + self.stride)
        self.latent = torch.empty(rows, 1, m.flow_lm.ldim, device=device)
        self.noise = torch.empty(rows, self.CAPACITY, m.flow_lm.ldim, device=device)
        self.step = torch.zeros(rows, dtype=torch.long, device=device)
        self.end = [None] * rows
        self.tails = [0] * rows
        self.count = [0] * rows
        self.state = [self.latent, self.noise, self.step]
        for layer in (*self.flow.values(), *self.mimi.values()):
            for key, x in layer.items():
                if key == "cache":
                    x.zero_()  # Masked keys must be finite in scaled dot product attention.
                    x = x.transpose(0, 1)
                self.state.append(x)

    @torch.inference_mode()
    def start(self, row, voice, text, temp, seed):
        from pocket_tts.models.text_chunking import prepare_text_prompt
        from pocket_tts.modules.stateful_module import increment_steps
        m = self.model
        text, after = prepare_text_prompt(text, m.pad_with_spaces_for_short_inputs, m.remove_semicolons,
                                          m.append_terminal_punctuation, m.capitalize_first_letter, m.replace_characters)
        tokens = m.flow_lm.conditioner.prepare(text).to(self.device)
        prompt = self.speakers[voice]
        room = self.CAPACITY - next(iter(prompt.values()))["cache"].shape[2] - tokens.shape[1]
        if room < 8:
            raise ValueError("Line is too long for a single utterance")
        state = _rows(self.flow, row, row + 1)
        for name, values in prompt.items():
            size = values["cache"].shape[2]
            state[name]["cache"][:, :, :size].copy_(values["cache"])
            state[name]["offset"].copy_(values["offset"])
        m.flow_lm.transformer(m.flow_lm.conditioner(tokens), model_state=state)
        increment_steps(m.flow_lm, state, tokens.shape[1])
        for layer in _rows(self.mimi, row, row + 1).values():
            for key, x in layer.items():
                if key != "cache":
                    x.fill_(key == "first")
        self.latent[row, 0].copy_(m.flow_lm.bos_emb)
        gen = torch.Generator(device=self.device).manual_seed(seed)
        self.noise[row].normal_(std=math.sqrt(temp), generator=gen)
        self.count[row], self.step[row], self.end[row], self.tails[row] = 0, 0, None, after + 2
        return room

    def _frame(self, n):
        from pocket_tts.models.flow_lm import lsd_decode
        from pocket_tts.modules.stateful_module import increment_steps
        m = self.model
        lm = m.flow_lm
        state, decoder = _rows(self.flow, 0, n), _rows(self.mimi, 0, n)
        x = self.latent[:n]
        embedded = lm.input_linear(x)
        h = lm.backbone(embedded, embedded[:, :0], x, model_state=state)[:, -1]
        increment_steps(lm, state)
        done = lm.out_eos(h)[:, 0] > m.eos_threshold
        noise = self.noise[:n].gather(1, self.step[:n, None, None].expand_as(x))[:, 0]
        frame = lsd_decode(lambda *args: lm.flow_net(h, *args), noise, m.sampler_decode_steps)
        x[:, 0].copy_(frame)
        self.step[:n].add_(1)
        audio = m.mimi.decode_from_latent(x * lm.emb_std + lm.emb_mean, decoder)
        increment_steps(m.mimi, decoder, self.stride)
        return audio[:, 0], done

    @torch.inference_mode()
    def tick(self, n):
        audio, done = self._frame(n)
        stop = []
        for i, eos in enumerate(done.tolist()):
            if eos and self.count[i] >= self.model._MIN_FRAMES_BEFORE_EOS and self.end[i] is None:
                self.end[i] = self.count[i] + self.tails[i]
            self.count[i] += 1
            stop.append(self.count[i] == self.end[i])
        return audio.cpu().numpy(), stop

    @torch.inference_mode()
    def drop(self, row, n):
        if row != n - 1:
            for state in self.state:
                state[row].copy_(state[n - 1])
            for counts in (self.count, self.end, self.tails):
                counts[row] = counts[n - 1]

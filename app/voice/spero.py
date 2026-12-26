"""Spero-1 speech for many calls at once on one NVIDIA card.

Voices by PatientDesk AI, Spero Voice Lab (Apache-2.0), trained on top of Qwen3-TTS 1.7B by Alibaba Qwen (Apache-2.0): see
NOTICE. The networks and the sampling recipe follow QwenLM/Qwen3-TTS and 0daycloud/spero-1. New here: one batch shared by
every speaking agent, whichever voice they have; a cache with its own position per row; continuing a reply sentence by
sentence; and the sound decoder inside the graph.

The model speaks in frames of 80 ms. One tick() makes the next frame for every active row.
"""
import json
from pathlib import Path

import numpy as np
import torch
import torch.nn.functional as F
from safetensors import safe_open
from safetensors.torch import load_file
from tokenizers import Tokenizer

BF = torch.bfloat16
SR = 24000
PATCH = 1920                      # samples per frame
KV, GROUP, DIM = 8, 2, 128        # each of the 8 key/value heads serves 2 query heads of 128
CTX = 512                         # positions per row: 10 for the opening, then one per frame (41 s)
BUCKETS = (1, 2, 4, 8, 16)
CODES, TOP = 16, 50               # numbers per frame; each is drawn from the 50 likeliest
WINDOW = 72                       # frames the sound decoder looks back
IM_START, ASSISTANT, NEWLINE, PAD_T, BOS_T, EOS_T = 151644, 77091, 198, 151671, 151672, 151673          # text side
PAD, BOS, EOS, THINK, THINK_BOS, THINK_EOS, ENGLISH = 2148, 2149, 2150, 2154, 2156, 2157, 2050          # sound side


def rms(x, w=None, eps=1e-6):
    return torch._fused_rms_norm(x, x.shape[-1:], w, eps)[0]                # one step on the card; written out it takes eight


def rope(theta, dim, length):
    angle = torch.outer(torch.arange(length, dtype=torch.float32), theta ** (-torch.arange(0, dim, 2, dtype=torch.float32) / dim))
    return torch.polar(torch.ones_like(angle), angle).cuda()


def pair(w, dim=DIM):
    """Reorder each head so the two values that RoPE rotates together sit side by side."""
    return w.view(-1, 2, dim // 2, *w.shape[1:]).transpose(1, 2).reshape(w.shape)


def turn(x, cis):
    """Rotate [B, T, heads, dim] (float32) by its position."""
    return torch.view_as_real(torch.view_as_complex(x.unflatten(-1, (-1, 2))) * cis).flatten(-2)


class Lin:
    """One weight for everybody, and beside it narrow lanes that make each voice: `who` opens a row's own lanes."""

    def __init__(self, parts):
        """parts: [(weight, [(a, b) per voice]), ...], whose outputs are laid side by side."""
        width, self.voices = [w.shape[0] for w, _ in parts], len(parts[0][1])
        self.w = torch.cat([w for w, _ in parts] + [ab[v][0] for v in range(self.voices) for _, ab in parts]).to(BF)
        self.b = torch.cat([F.pad(ab[v][1].T, (sum(width[:i]), sum(width[i + 1:]))) for v in range(self.voices)
                            for i, (_, ab) in enumerate(parts)]).to(BF).contiguous()

    def __call__(self, x, who):
        y, lanes = F.linear(x, self.w).split([self.b.shape[1], self.b.shape[0]], -1)
        lanes = (lanes.unflatten(-1, (self.voices, -1)) * who).view(-1, self.b.shape[0])
        y.flatten(0, 1).addmm_(lanes, self.b)
        return y


class Stack:
    """Qwen3 layers with their voice lanes."""

    def __init__(self, get, prefix, layers, anchor, voices):
        """get(name): a base weight. anchor: what every voice adds to it. voices: what each one adds on top."""
        def part(name, reorder=lambda w: w):
            ab = lambda d: (d[f"{name}.adapter.lora_a"].cuda(), d[f"{name}.adapter.lora_b"].cuda())
            a, b = ab(anchor)
            return reorder(get(f"{name}.weight").float() + b @ a), [(x, reorder(y)) for x, y in map(ab, voices)]
        self.layers = []
        for i in range(layers):
            p = f"{prefix}.layers.{i}."
            self.layers.append((
                get(p + "input_layernorm.weight").to(BF),
                Lin([part(p + "self_attn.q_proj", pair), part(p + "self_attn.k_proj", pair), part(p + "self_attn.v_proj")]),
                torch.cat([pair(get(p + "self_attn.q_norm.weight").float()).expand(KV * GROUP, DIM),
                           pair(get(p + "self_attn.k_norm.weight").float()).expand(KV, DIM)]),
                Lin([part(p + "self_attn.o_proj")]),
                get(p + "post_attention_layernorm.weight").to(BF),
                Lin([part(p + "mlp.gate_proj"), part(p + "mlp.up_proj")]),
                Lin([part(p + "mlp.down_proj")])))
        self.norm = get(prefix + ".norm.weight").to(BF)

    def __call__(self, x, cis, cache, put, mask, who):
        """put(cache entry, new values) stores them and returns what to attend to."""
        B, T, _ = x.shape
        for i, (n1, qkv, n_qk, o, n2, gate_up, down) in enumerate(self.layers):
            qk, v = qkv(rms(x, n1), who).split([(KV * GROUP + KV) * DIM, KV * DIM], -1)
            qk = turn(rms(qk.view(B, T, KV * GROUP + KV, DIM)) * n_qk, cis)
            q = qk[:, :, :KV * GROUP].to(BF).reshape(B, T, KV, GROUP, DIM).transpose(1, 2).reshape(B, KV, T * GROUP, DIM)
            k = put(cache[2 * i], qk[:, :, KV * GROUP:].transpose(1, 2))
            v = put(cache[2 * i + 1], v.view(B, T, KV, DIM).transpose(1, 2))
            h = F.scaled_dot_product_attention(q, k, v, attn_mask=mask)
            h = h.view(B, KV, T, GROUP, DIM).transpose(1, 2).reshape(B, T, KV * GROUP * DIM)
            x = x + o(h, who)
            g, u = gate_up(rms(x, n2), who).chunk(2, -1)
            x = x + down(F.silu(g) * u, who)
        return rms(x, self.norm)


class Decoder:
    """From 16 numbers per frame to 80 ms of sound, keeping each row's history between frames. The convolutions are written
    as matrix products over the last few steps: the same result, but several times faster for pieces this short."""

    def __init__(self, path, rows, dt=torch.half):
        sd = {k[8:]: v.cuda().float() for k, v in load_file(str(path)).items() if k.startswith("decoder.")}
        self.state, self.dt = [], dt

        def book(p, i):
            b = f"quantizer.{p}.vq.layers.{i}._codebook."
            return (sd[b + "embedding_sum"] / sd[b + "cluster_usage"].clamp(min=1e-5)[:, None]) @ sd[f"quantizer.{p}.output_proj.weight"][:, :, 0].T
        self.books = torch.cat([book("rvq_first", 0)] + [book("rvq_rest", i) for i in range(CODES - 1)])
        self.at = torch.arange(CODES, device="cuda") * 2048

        def conv(p, d=1, dt=dt):
            w = sd[p + ".conv.weight"]                            # [out, in, steps]
            out, C, k = w.shape
            return w.transpose(1, 2).flatten(1).to(dt), sd[p + ".conv.bias"].to(dt), k, d, out, self._keep(rows, (k - 1) * d, C, dtype=dt)

        def widen(p, r, dt=dt):                                   # one step in, r steps out
            w = sd[p + ".conv.weight"].unflatten(-1, (-1, r)).flip(2)                        # [in, out, steps, r], oldest first
            C, out, k, _ = w.shape
            return w.permute(3, 1, 2, 0).flatten(2).flatten(0, 1).to(dt), sd[p + ".conv.bias"].repeat(r).to(dt), k, 1, out, self._keep(rows, k - 1, C, dtype=dt)

        def snake(p):
            return sd[p + ".alpha"].exp().to(dt), (sd[p + ".beta"].exp() + 1e-9).rsqrt().to(dt)
        self.pre = conv("pre_conv", dt=torch.float32)

        t = "pre_transformer."
        self.t_in, self.t_out = [(sd[t + p + ".weight"], sd[t + p + ".bias"]) for p in ("input_proj", "output_proj")]
        self.layers = [(sd[p + "input_layernorm.weight"],
                        torch.cat([pair(sd[p + "self_attn.q_proj.weight"], 64), pair(sd[p + "self_attn.k_proj.weight"], 64), sd[p + "self_attn.v_proj.weight"]]),
                        sd[p + "self_attn.o_proj.weight"] * sd[p + "self_attn_layer_scale.scale"][:, None],
                        sd[p + "post_attention_layernorm.weight"],
                        torch.cat([sd[p + "mlp.gate_proj.weight"], sd[p + "mlp.up_proj.weight"]]),
                        sd[p + "mlp.down_proj.weight"] * sd[p + "mlp_layer_scale.scale"][:, None])
                       for p in (f"{t}layers.{i}." for i in range(8))]
        self.t_norm, self.cis = sd[t + "norm.weight"], rope(10000.0, 64, 4096)
        self.kv = [self._keep(rows, 16, WINDOW, 64) for _ in range(16)]
        self.count = torch.zeros(rows, dtype=torch.long, device="cuda")
        self.state.append(self.count)
        self.index = torch.arange(WINDOW, device="cuda")

        self.up = [(widen(f"upsample.{i}.0", 2, torch.float32), sd[f"upsample.{i}.1.dwconv.conv.weight"][:, 0].T, sd[f"upsample.{i}.1.dwconv.conv.bias"], self._keep(rows, 6, 1024),
                    *(sd[f"upsample.{i}.1.{n}"] for n in ("norm.weight", "norm.bias", "pwconv1.weight", "pwconv1.bias", "pwconv2.weight", "pwconv2.bias", "gamma")))
                   for i in range(2)]
        self.first = conv("decoder.0")
        self.blocks = [(snake(f"decoder.{i}.block.0"), widen(f"decoder.{i}.block.1", r),
                        [(snake(f"{p}.act1"), conv(f"{p}.conv1", d), snake(f"{p}.act2"), conv(f"{p}.conv2"))
                         for p, d in ((f"decoder.{i}.block.{j}", d) for j, d in ((2, 1), (3, 3), (4, 9)))])
                       for i, r in enumerate((8, 5, 4, 3), 1)]
        self.last = snake("decoder.5"), conv("decoder.6")

    def _keep(self, *shape, dtype=torch.float32):
        self.state.append(torch.zeros(*shape, device="cuda", dtype=dtype))
        return self.state[-1]

    @staticmethod
    def _seen(x, k, d, hist):
        """For every step of [n, T, C]: the k steps up to it, d apart: [n, T, k, C]."""
        n, T, C = x.shape
        x = torch.cat([hist[:n], x], 1)
        hist[:n].copy_(x[:, T:])
        return x.as_strided((n, T, k, C), (x.stride(0), C, d * C, 1))

    def _conv(self, x, w, b, k, d, out, hist):
        n = x.shape[0]
        if k > 1:
            x = self._seen(x, k, d, hist)
        return F.linear(x.reshape(-1, w.shape[1]), w, b).view(n, -1, out)

    @staticmethod
    def _snake(x, a, b):
        s = torch.sin(x * a).mul_(b)
        return torch.addcmul(x, s, s)

    def __call__(self, codes):
        n = codes.shape[0]
        x = F.linear(self._conv(F.embedding(codes + self.at, self.books).sum(1)[:, None], *self.pre), *self.t_in)
        count = self.count[:n]
        cis, mask = self.cis[count][:, None, None], torch.where(self.index[None] <= count[:, None], 0.0, -torch.inf)[:, None, None]
        at = (count % WINDOW).view(-1, 1, 1, 1).expand(-1, 16, 1, 64)
        for i, (n1, wqkv, wo, n2, wg, wd) in enumerate(self.layers):
            qk, v = F.linear(rms(x, n1, 1e-5), wqkv).split([2048, 1024], -1)
            qk = turn(qk.reshape(n, 1, 32, 64), cis)
            k, vs = self.kv[2 * i][:n], self.kv[2 * i + 1][:n]
            k.scatter_(2, at, qk[:, :, 16:].transpose(1, 2))
            vs.scatter_(2, at, v.view(n, 1, 16, 64).transpose(1, 2))
            h = F.scaled_dot_product_attention(qk[:, :, :16].transpose(1, 2), k, vs, attn_mask=mask)
            x = x + F.linear(h.transpose(1, 2).reshape(n, 1, 1024), wo)
            g, u = F.linear(rms(x, n2, 1e-5), wg).chunk(2, -1)
            x = x + F.linear(F.silu(g) * u, wd)
        count.add_(1).clamp_(max=len(self.cis) - 1)
        x = F.linear(rms(x, self.t_norm, 1e-5), *self.t_out)
        for wide, dw, db, hist, nw, nb, w1, b1, w2, b2, gamma in self.up:
            x = self._conv(x, *wide)
            y = F.layer_norm((self._seen(x, 7, 1, hist) * dw).sum(2) + db, (1024,), nw, nb, 1e-6)
            x = x + gamma * F.linear(F.gelu(F.linear(y, w1, b1)), w2, b2)
        x = self._conv(x.to(self.dt), *self.first)
        for bend, wide, units in self.blocks:
            x = self._conv(self._snake(x, *bend), *wide)
            for s1, c1, s2, c2 in units:
                x = x + self._conv(self._snake(self._conv(self._snake(x, *s1), *c1), *s2), *c2)
        return self._conv(self._snake(x, *self.last[0]), *self.last[1])[:, :, 0].float().clamp(-1, 1)


class Spero:
    """Voices are named as in the adapters: spero-f1, spero-m1. people: {name: (tag, adapter)}, more voices in the manner of these."""

    def __init__(self, folder, rows=8, people=None, graphs=True, temp=0.7, sub_temp=0.8, repeat=1.05):
        folder = Path(folder)
        self.tok = Tokenizer.from_file(str(folder / "tokenizer.json"))
        base = safe_open(str(folder / "base.safetensors"), "pt", device="cpu")
        get = lambda name: base.get_tensor("talker." + name).cuda()
        tags = load_file(str(folder / "voices.safetensors"))
        self.names = sorted(tags)
        anchor, *voices = (load_file(str(folder / f"{n}.safetensors")) for n in ("anchor", *self.names))
        self.rows, self.temp, self.sub_temp, self.repeat = rows, temp, sub_temp, repeat

        self.big = Stack(get, "model", 28, anchor, voices)
        self.small = Stack(get, "code_predictor.model", 5, anchor, voices)
        self.head = get("codec_head.weight").to(BF)
        self.heads = [get(f"code_predictor.lm_head.{i}.weight").to(BF) for i in range(CODES - 1)]
        first = get("model.codec_embedding.weight")
        rest = [get(f"code_predictor.model.codec_embedding.{i}.weight") for i in range(CODES - 1)]
        self.sound = torch.cat([first[:2048], *rest]).to(BF)                                 # what a frame adds to the next step
        self.at = torch.arange(CODES, device="cuda") * 2048
        self.shrink = [get(f"code_predictor.small_to_mtp_projection.{n}").to(BF) for n in ("weight", "bias")]
        self.inner = [F.linear(e[:2048].to(BF), *self.shrink) for e in (first, *rest[:-1])]
        self.words = base.get_slice("talker.model.text_embedding.weight")                    # 600 MB: stays on disk
        self.to_talker = [get(f"text_projection.linear_fc{i}.{n}").to(BF) for i in (1, 2) for n in ("weight", "bias")]
        self.cis, self.cis_s = rope(1e6, DIM, CTX), rope(1e6, DIM, CODES)
        self.never = torch.arange(3072, device="cuda") >= 2048
        self.never[EOS] = False
        self.after = self._text([EOS_T, PAD_T])

        kv = lambda layers, rows, ctx: torch.zeros(2 * layers, rows, KV, ctx, DIM, device="cuda", dtype=BF)
        self.kv, self.kv_s = kv(28, rows, CTX), kv(5, rows, CODES)
        self.h = torch.zeros(rows, 2048, device="cuda", dtype=BF)
        self.text = torch.zeros(rows, CTX, 2048, device="cuda", dtype=BF)                    # what each step reads
        self.noise = torch.zeros(rows, CTX, CODES, TOP, device="cuda")
        self.hist = torch.zeros(rows, CTX, CODES, dtype=torch.long, device="cuda")           # frames made so far
        self.seen = torch.zeros(rows, 3072, dtype=torch.bool, device="cuda")
        self.pos = torch.zeros(rows, dtype=torch.long, device="cuda")
        self.made = torch.zeros(rows, dtype=torch.long, device="cuda")
        self.least = torch.zeros(rows, dtype=torch.long, device="cuda")                      # it may not stop before this frame
        self.who = torch.zeros(rows, 1, len(self.names), 1, device="cuda", dtype=BF)
        self.voc = Decoder(folder / "decoder.safetensors", rows)
        self.out = torch.zeros(rows, 1 + PATCH, device="cuda")                               # stop flag, then the sound
        self.host = torch.zeros(rows, 1 + PATCH).pin_memory()
        self.index, self.zero = torch.arange(CTX, device="cuda"), torch.zeros((), device="cuda", dtype=BF)
        self.pair_mask = torch.zeros(2 * GROUP, 2, device="cuda", dtype=BF)
        self.pair_mask[:GROUP, 1] = -torch.inf
        self.state = [self.h, self.text, self.noise, self.hist, self.seen, self.pos, self.made, self.least, self.who, *self.voc.state]

        # What comes before the words is the same every time: read it once per voice.
        role = self._text([IM_START, ASSISTANT, NEWLINE])
        side = self._text([PAD_T] * 5 + [BOS_T])
        self.voices = {}
        with torch.inference_mode():
            for name, (tag, manner) in ({n: (tags[n], n) for n in self.names} | (people or {})).items():
                codec = first[torch.tensor([THINK, THINK_BOS, ENGLISH, THINK_EOS, PAD, PAD], device="cuda")].to(BF)
                codec[4] = tag.cuda().to(BF)
                who = torch.zeros(1, 1, len(self.names), 1, device="cuda", dtype=BF)
                who[0, 0, self.names.index(manner)] = 1
                cache = kv(28, 1, 9)
                self._read(torch.cat([role, side + codec])[None], cache, 0, who)
                self.voices[name] = (cache[:, 0], who)
        self.begin = first[BOS].to(BF)

        self.done = torch.cuda.Event(blocking=True)
        self.run = {}
        pool = torch.cuda.graph_pool_handle()
        with torch.inference_mode():
            for n in [x for x in BUCKETS if x <= rows][::-1]:
                step = lambda n=n: self._frame(n)
                if graphs:
                    for _ in range(2):
                        step()
                    graph = torch.cuda.CUDAGraph()
                    with torch.cuda.graph(graph, pool=pool):
                        step()
                    self.run[n] = graph.replay
                else:
                    self.run[n] = step

    def tokens(self, text):
        return self.tok.encode(" ".join(text.split()), add_special_tokens=False).ids

    @torch.inference_mode()
    def _text(self, ids):
        """Words as the talker reads them: [len(ids), 2048]."""
        w1, b1, w2, b2 = self.to_talker
        x = torch.cat([self.words[i:i + 1] for i in ids]).cuda().to(BF)
        return F.linear(F.silu(F.linear(x, w1, b1)), w2, b2)

    def _read(self, x, cache, at, who):
        """Read a sequence into the cache of one row, from position `at`. Returns the last state."""
        T = x.shape[1]

        def put(c, new):
            c[:, :, at:at + T] = new
            return c[:, :, :at + T]
        rows = torch.arange(at, at + T, device="cuda")
        mask = (torch.arange(at + T, device="cuda")[None] <= rows[:, None]).repeat_interleave(GROUP, 0)
        return self.big(x, self.cis[at:at + T, None], cache, put, mask, who)[0, -1]

    @staticmethod
    def _pick(logits, noise):
        """Draw from the 50 likeliest. The noise was drawn beforehand, so the graph needs no random numbers."""
        v, i = logits.topk(TOP, -1)
        return i.gather(-1, (v + noise).argmax(-1, keepdim=True))

    def _frame(self, n):
        """The next 80 ms for rows 0..n-1. Only fixed addresses in here: this is what the graph replays."""
        h, pos, made, who, seen = self.h[:n], self.pos[:n], self.made[:n], self.who[:n], self.seen[:n]
        noise = self.noise[:n].gather(1, made.view(-1, 1, 1, 1).expand(-1, 1, CODES, TOP))[:, 0]
        x = F.linear(h, self.head).float().masked_fill(self.never, -torch.inf)
        x = torch.where(seen, torch.where(x > 0, x / self.repeat, x * self.repeat), x)
        x[:, EOS] = torch.where(made < self.least[:n], -torch.inf, x[:, EOS])
        c = self._pick(x / self.temp, noise[:, 0])
        seen.scatter_(1, c, True)
        stop = c[:, 0] == EOS
        self.out[:n, 0].copy_(stop)
        codes = [c.clamp(max=2047)]
        x = torch.stack([F.linear(h, *self.shrink), F.embedding(codes[0][:, 0], self.inner[0])], 1)
        cache, end = self.kv_s[:, :n], 0
        for j in range(CODES - 1):
            T = x.shape[1]

            def put(c, new, a=end, b=end + T):
                c[:, :, a:b] = new
                return c[:, :, :b]
            y = self.small(x, self.cis_s[end:end + T, None], cache, put, self.pair_mask if T == 2 else None, who)
            end += T
            codes.append(self._pick(F.linear(y[:, -1], self.heads[j]).float() / self.sub_temp, noise[:, j + 1]))
            if j < CODES - 2:
                x = F.embedding(codes[-1], self.inner[j + 1])
        last = self.hist[:n].gather(1, (made - 1).clamp(min=0).view(-1, 1, 1).expand(-1, 1, CODES))[:, 0]
        codes = torch.where(stop[:, None], last, torch.cat(codes, 1))       # the stop is no sound: let the silence before it ring on
        self.hist[:n].scatter_(1, made.view(-1, 1, 1).expand(-1, 1, CODES), codes[:, None])
        self.out[:n, 1:].copy_(self.voc(codes))

        x = self._heard(codes) + self.text[:n].gather(1, (made + 1).view(-1, 1, 1).expand(-1, 1, 2048))[:, 0]
        at = pos.view(-1, 1, 1, 1).expand(-1, KV, 1, DIM)
        mask = torch.where(self.index[None] <= pos[:, None], self.zero, -torch.inf)[:, None, None]
        h.copy_(self.big(x[:, None], self.cis[pos][:, None, None], self.kv[:, :n], lambda c, new: c.scatter_(2, at, new.to(BF)), mask, who)[:, 0])
        pos.add_(1).clamp_(max=CTX - 1)          # free rows inside the bucket move too: keep them in range
        made.add_(1).clamp_(max=CTX - 2)

    def _heard(self, codes):
        return F.embedding(codes + self.at, self.sound).float().sum(-2).to(BF)

    @torch.inference_mode()
    def start(self, row, ids, voice, seed, before=None, least=2):
        """Get a row ready to say the words. `before`: frames [N, 16] already spoken for the start of these words; the voice
        carries straight on from them. `least`: it says at least this many frames. Returns how many still fit."""
        cache, who = self.voices[voice]
        done = 0 if before is None else before.shape[0]
        P = cache.shape[2]
        room = CTX - P - 1 - done
        if not ids:
            raise ValueError("no words to pronounce")
        if room < 8 or len(ids) + 1 > CTX:
            raise ValueError("text too long for one breath of speech")
        words = self.text[row]
        words[:len(ids)] = self._text(ids)
        words[len(ids)] = self.after[0]
        words[len(ids) + 1:] = self.after[1]
        x = words[:1] + self.begin
        self.seen[row] = False
        if done:
            x = torch.cat([x, self._heard(before) + words[1:done + 1]])
            self.seen[row, before[:, 0]] = True
            self.hist[row, :done] = before
        kv = self.kv[:, row:row + 1]
        kv[:, 0, :, :P].copy_(cache)
        self.h[row] = self._read(x[None], kv, P, who)
        self.who[row] = who[0]
        self.pos[row], self.made[row], self.least[row] = P + 1 + done, done, done + least
        gen = torch.Generator("cuda").manual_seed(seed)
        u = torch.rand(self.noise.shape[1:], device="cuda", generator=gen).clamp_(1e-20)
        self.noise[row] = -torch.log(-torch.log(u))
        return room

    @torch.inference_mode()
    def expression(self, row, skip, temp, strength=1.0):
        """Allow more pitch movement during the first 1.2 s without changing anyone else's sampling.

        In _frame, logits / T + noise has the same ordering as logits + T * noise.
        Adjust only the first codebook, leaving the timbre codebooks at their usual temperature.
        start() refreshes both buffers every time a row is assigned.
        """
        self.noise[row, skip:skip + 15, 0].mul_(temp / self.temp)
        self.who[row].mul_(strength)

    @torch.inference_mode()
    def reset_decoder(self, row, saved=None):
        """Start the sound decoder from silence, or from what save_decoder() returned."""
        for i, s in enumerate(self.voc.state):
            s[row] = 0 if saved is None else saved[i]

    @torch.inference_mode()
    def save_decoder(self, row):
        return [s[row].clone() for s in self.voc.state]

    @torch.inference_mode()
    def drop(self, row, n):
        """Free a row: the last active one moves into its place."""
        last = n - 1
        if row != last:
            self.kv[:, row].copy_(self.kv[:, last])
            for s in self.state:
                s[row].copy_(s[last])

    @torch.inference_mode()
    def tick(self, n):
        """Advance rows 0..n-1. Returns (sound [n, PATCH] at 24 kHz, stop flags [n]) in ordinary memory."""
        size = next(b for b in BUCKETS if b >= n)
        self.run[size]()
        self.host[:n].copy_(self.out[:n], non_blocking=True)
        self.done.record()
        self.done.synchronize()
        out = self.host[:n].numpy().copy()
        return out[:, 1:], out[:, 0] > 0

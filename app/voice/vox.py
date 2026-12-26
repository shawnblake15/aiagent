"""Streaming VoxCPM2 for the 24 GB profile. One model, independent positions and audio
decoder state for each call. A graph makes 160 ms of sound for all active rows.

Uses OpenBMB's VoxCPM 2.0.3 networks and sampling procedure (Apache-2.0, see NOTICE).
The package's single shared decoding position cannot be used across asynchronous calls.
"""
import sys

import torch
import torch.nn.functional as F
from safetensors.torch import load_file

from .. import config
from ..resample import StreamResampler

BF = torch.bfloat16
CONTEXT = 512
FRAME_SAMPLES = 7680               # 4 latent steps, at 48 kHz
STEPS = 10                         # full diffusion schedule
STYLES = {
    "normal": "Casual and conversational, talking to a friend",
    "warm": "Warm and friendly, relaxed, a small smile in the voice",
    "soft": "Gentle and sincere, a little quieter, speaking naturally",
    "clear": "Calm and matter-of-fact, speaking clearly",
}


def _model():
    # The optional packages live outside the app venv and only enter the voice process.
    sys.path.insert(0, str(config.RUNTIME / "vox-libs"))
    from transformers import LlamaTokenizerFast
    from voxcpm.model.voxcpm2 import VoxCPM2Model, VoxCPMConfig, AudioVAEV2
    from voxcpm.modules.minicpm4.model import MiniCPMModel, MiniCPMLongRoPE

    folder = config.VOX_DIR
    cfg = VoxCPMConfig.model_validate_json((folder / "config.json").read_text(encoding="utf-8"))
    tok = LlamaTokenizerFast.from_pretrained(str(folder), local_files_only=True)
    cfg.max_length = 1             # we allocate our own multi-row caches
    # Skip allocating a second, randomly initialized 9 GB copy on the CPU.
    with torch.device("meta"):
        m = VoxCPM2Model(cfg, tok, AudioVAEV2(cfg.audio_vae_config), device="cuda")
    state = load_file(str(folder / "model.safetensors"), device="cuda")
    vae = torch.load(folder / "audiovae.pth", map_location="cuda", weights_only=True)
    state.update({"audio_vae." + k: v for k, v in vae.get("state_dict", vae).items()})
    m.load_state_dict(state, assign=True)
    # Rotary positions are computed at initialization, not stored in the checkpoint.
    for mod in list(m.modules()):
        if isinstance(mod, MiniCPMModel) and mod.rope_emb is not None:
            mod.rope_emb = MiniCPMLongRoPE(mod.config).to(device="cuda", dtype=BF)
    for layer in m.audio_vae.modules():
        if hasattr(layer, "weight_g"):
            torch.nn.utils.remove_weight_norm(layer)
    return m.eval()


def _step(lm, x, kv, pos, mask):
    """One MiniCPM step. Each row writes to its own position and sees only its past."""
    from voxcpm.modules.minicpm4.model import apply_rotary_pos_emb
    batch = len(x)
    cos_sin = lm.rope_emb(pos[:, None, None]) if lm.rope_emb is not None else None
    index = pos[:, None, None, None].expand(-1, 2, 1, 128)
    for i, layer in enumerate(lm.layers):
        attn = layer.self_attn
        h = layer.input_layernorm(x)
        q = attn.q_proj(h).view(batch, 16, 1, 128)
        k = attn.k_proj(h).view(batch, 2, 1, 128)
        v = attn.v_proj(h).view_as(k)
        if cos_sin is not None:
            q, k = apply_rotary_pos_emb(q, k, *cos_sin)
        keys = kv[0, i, :batch].scatter_(2, index, k)
        values = kv[1, i, :batch].scatter_(2, index, v)
        # Eight queries share each key/value head. Keep them together instead of repeating the cache.
        a = F.scaled_dot_product_attention(q.view(batch, 2, 8, 128), keys, values, attn_mask=mask)
        x = x + attn.o_proj(a.reshape(batch, -1))
        x = x + layer.mlp(layer.post_attention_layernorm(x))
    return lm.norm(x)


class Vox:
    @torch.inference_mode()
    def __init__(self, rows):
        torch.set_num_threads(2)
        self.m = m = _model()
        self.refs = load_file(str(config.ASSETS_DIR / "voxcpm2.safetensors"), device="cuda")
        self.resamplers = [None] * rows
        self.base = torch.zeros(2, 28, rows, 2, CONTEXT, 128, dtype=BF, device="cuda")
        self.residual = torch.zeros(2, 8, rows, 2, CONTEXT, 128, dtype=BF, device="cuda")
        self.pos = torch.zeros(rows, dtype=torch.long, device="cuda")
        self.index = torch.arange(CONTEXT, device="cuda")
        self.h = torch.zeros(rows, 2048, device="cuda", dtype=BF)
        self.r = torch.zeros_like(self.h)
        self.prev = torch.zeros(rows, 64, 4, device="cuda", dtype=BF)
        self.made = torch.zeros_like(self.pos)
        self.hist = torch.zeros(rows, CONTEXT, 4, 64, device="cuda", dtype=BF)
        self.out = torch.zeros(rows, FRAME_SAMPLES + 1, device="cuda")
        self.sr = torch.full((rows,), 48000, dtype=torch.int32, device="cuda")
        self.ids = torch.zeros(1, CONTEXT, device="cuda", dtype=torch.long)
        self.feats = torch.zeros(1, CONTEXT, 4, 64, device="cuda", dtype=BF)
        self.is_audio = torch.zeros(1, CONTEXT, 1, device="cuda", dtype=torch.bool)
        self.prompts = {}

        # Discover the causal convolution history shapes using the vendor's streaming decoder.
        # Give each one a permanent address so graphs of different sizes can share them.
        self.graphs = {}
        stream = torch.cuda.Stream()
        stream.wait_stream(torch.cuda.current_stream())
        with torch.cuda.stream(stream), m.audio_vae.streaming_decode() as decoder:
            # Right padding is invisible to causal attention. Only copy the real prefix
            # into a row, so a new speaker can join without delaying the other calls.
            for size in (128, 256, CONTEXT):
                self._prefill(size)
                graph = torch.cuda.CUDAGraph()
                with torch.cuda.graph(graph, stream=stream):
                    inputs = self._prefill(size)
                self.prompts[size] = graph, inputs
            m.audio_vae.decode(self.prev.float(), self.sr)
            self.memory = {k: torch.zeros_like(v) for k, v in decoder._states.items()}
            for n in sorted({1, min(4, rows), min(8, rows), rows}):
                for _ in range(2):
                    self._frame(n, decoder)
                graph = torch.cuda.CUDAGraph()
                with torch.cuda.graph(graph, stream=stream):
                    self._frame(n, decoder)
                self.graphs[n] = graph
        torch.cuda.current_stream().wait_stream(stream)

    def _prefill(self, length):
        m = self.m
        x = m.base_lm.embed_tokens(self.ids[:, :length])
        mask = self.is_audio[:, :length]
        audio = m.enc_to_lm_proj(m.feat_encoder(self.feats[:, :length]))
        h, base = m.base_lm(inputs_embeds=torch.where(mask, audio, x), is_causal=True)
        h = torch.where(mask, m.fsq_layer(h), h)
        fused = m.fusion_concat_proj(torch.cat([h, mask * audio], -1))
        r, residual = m.residual_lm(inputs_embeds=fused, is_causal=True)

        def stack(pairs):
            return torch.stack([torch.stack(pair) for pair in pairs], 1).squeeze(2)

        return h[0], r[0], stack(base), stack(residual)

    def _frame(self, n, decoder):
        m, h, r = self.m, self.h[:n], self.r[:n]
        pos, made = self.pos[:n], self.made[:n]
        cond = torch.cat([m.lm_to_dit_proj(h), m.res_to_dit_proj(r)], -1)
        patch = m.feat_decoder(mu=cond, patch_size=4, cond=self.prev[:n],
                               n_timesteps=STEPS, cfg_value=2.0)
        self.prev[:n].copy_(patch)
        self.hist[:n].scatter_(1, made[:, None, None, None].expand(-1, 1, 4, 64), patch.transpose(1, 2)[:, None])
        stop = m.stop_head(m.stop_actn(m.stop_proj(h))).argmax(-1)
        self.out[:n, 0].copy_((made >= 3) & (stop == 1))

        decoder._states.update({k: v[:n] for k, v in self.memory.items()})
        self.out[:n, 1:].copy_(m.audio_vae.decode(patch.float(), self.sr[:n])[:, 0])
        for k, buf in self.memory.items():
            buf[:n].copy_(decoder._states[k])

        embed = m.enc_to_lm_proj(m.feat_encoder(patch.transpose(1, 2)[:, None]))[:, 0]
        mask = (self.index[None] <= pos[:, None])[:, None, None]
        h.copy_(m.fsq_layer(_step(m.base_lm, embed, self.base, pos, mask)))
        fused = m.fusion_concat_proj(torch.cat([h, embed], -1))
        r.copy_(_step(m.residual_lm, fused, self.residual, pos, mask))
        pos.add_(1).clamp_(max=CONTEXT - 1)
        made.add_(1).clamp_(max=CONTEXT - 1)

    @torch.inference_mode()
    def start(self, row, voice, text, tone, previous=None):
        """Prime with a fixed synthetic speaker and, for a continuation, the preceding sentence."""
        m = self.m
        ref = self.refs[voice]
        # On brief acknowledgments a long instruction can drown out the actual words.
        direction = f"({STYLES[tone]})" if len(text.split()) > 6 else ""
        before = None
        if previous:
            prefix, before = previous
            text = prefix + " " + text
        # Only the engine's own cue occupies the style field.
        text = text.translate(str.maketrans("()（）", "    "))
        ids = m.text_tokenizer(direction + text) + [m.audio_start_token]
        length = len(ref) + 2 + len(ids) + (len(before) if previous else 0)
        if length > CONTEXT - 10:
            raise ValueError("VoxCPM2 sentence exceeds the context window")

        tokens = [m.ref_audio_start_token] + [0] * len(ref) + [m.ref_audio_end_token] + ids
        if previous:
            tokens.extend([0] * len(before))
        self.ids[0, :length].copy_(torch.tensor(tokens))
        self.is_audio.zero_()
        self.feats.zero_()
        for start, feat in ((1, ref), (len(ref) + 2 + len(ids), before)):
            if feat is None:
                continue
            place = slice(start, start + len(feat))
            self.feats[0, place] = feat
            self.is_audio[0, place] = True

        graph, (h, r, base, residual) = self.prompts[next(k for k in self.prompts if k >= length)]
        graph.replay()
        self.base[:, :, row, :, :length].copy_(base[:, :, :, :length])
        self.residual[:, :, row, :, :length].copy_(residual[:, :, :, :length])
        self.h[row], self.r[row] = h[length - 1], r[length - 1]
        self.pos[row], self.made[row] = length, 0
        self.prev[row] = 0 if before is None else before[-1].T
        for buf in self.memory.values():
            buf[row].zero_()
        self.resamplers[row] = StreamResampler(48000, 24000)
        return CONTEXT - length

    @torch.inference_mode()
    def tick(self, n):
        self.graphs[next(k for k in self.graphs if k >= n)].replay()
        out = self.out[:n].cpu().numpy()
        return [self.resamplers[i](out[i, 1:]) for i in range(n)], out[:, 0] > 0

    @torch.inference_mode()
    def drop(self, row, n):
        """Keep every piece of decoder history with the call when compacting the batch."""
        last = n - 1
        if row != last:
            for cache in (self.base, self.residual):
                cache[:, :, row].copy_(cache[:, :, last])
            for buf in (self.h, self.r, self.pos, self.prev, self.made, self.hist, *self.memory.values()):
                buf[row].copy_(buf[last])
            self.resamplers[row] = self.resamplers[last]
        self.resamplers[last] = None

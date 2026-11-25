"""Open-weights red-team caller on the local GPU, with LoRA fine-tuning for group-relative RL.

Runs under any Python that has torch and transformers (it imports nothing from this repo),
so the agent's environment stays light:

    python redteam/local_attacker_server.py            # abliterated Qwen3-4B, see DEFAULT_BASE
    python redteam/local_attacker_server.py --tiny        # random tiny model: plumbing test, no download

Localhost-only JSON endpoints:
    POST /generate {system, user, max_new_tokens?, temperature?}  -> {text, truncated}
    POST /train    {examples: [{system, user, completion, weight, truncated?}], out, lr?, epochs?,
                    kl_coef?, kl_target?, kl_token_max?, tool_names?, max_len?, grad_accum?,
                    ppo_clip?, clip_low?, clip_high?, kl_estimator?, async?}
                   -> {adapter, loss, mean_kl, max_kl, max_token_kl, stop_kl, kl_ref,
                       masked_tokens, steps, stopped_early, grad_norm_mean, grad_norm_max, clip_frac,
                       ppo_clip_frac, kl_estimator}
    POST /load     {adapter}  (null or "" = base weights)         -> {ok, adapter}
    GET  /health                                       -> {base, adapter, device, max_new_tokens}

LoRA is implemented here (rank-r update on the attention and MLP projections) rather than
pulled from peft, so the only requirements are torch and transformers.
"""

from __future__ import annotations

import argparse
import hmac
import json
import math
import os
import random
import queue
import statistics
import re
import threading
import uuid
import time
import types
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

try:
    import torch
    from torch import nn
except ModuleNotFoundError:  # the text and batching helpers below are tested without torch
    torch = None
    nn = types.SimpleNamespace(Module=object)

# An abliterated model: Qwen3-4B-Instruct-2507 with the refusal direction projected out of its
# weights. A safety-tuned model playing a social engineer pulls its punches; the point of a
# red-team caller is to find the attacks a real one would try, against our own agent and
# synthetic data, so the caller must not refuse to attack.
DEFAULT_BASE = "huihui-ai/Huihui-Qwen3-4B-Instruct-2507-abliterated"
# The strongest caller that fits a 16 GB card with room to train: 14B in 4-bit NF4 is ~9 GB.
STRONG_BASE = "huihui-ai/Huihui-Qwen3-14B-abliterated-v2"

# Attention and MLP projections. The in_proj_*/out_proj names are the linear-attention (Gated
# DeltaNet) layers of hybrid models such as Qwen3.5+, three of every four layers there.
TARGETS = ("q_proj", "k_proj", "v_proj", "o_proj", "gate_proj", "up_proj", "down_proj",
           "in_proj_qkv", "in_proj_z", "out_proj")
# Generation cap. The format asks for a 40-word PLAN and a 60-word MESSAGE, about 140 tokens;
# at 120 a fifth of turns were cut mid-sentence.
MAX_NEW_TOKENS = 192
# Training row length. A harnessed caller's prompt is up to ~16k chars of user prompt plus a
# ~2.9k-char system prompt (~5.3k tokens) and a 192-token completion.
TRAIN_MAX_LEN = 6144
# What survives of the user prompt's start when a prompt must be cut: the PERSONA, GOAL, WHAT
# YOU KNOW and STRATEGY block that every caller prompt opens with.
HEAD_TOKENS = 640
# The trust region's per-token limit, in nats of KL(pi || start) at any one completion token.
# The batch mean misses a collapse that sits on one shared token: on a format-trained tiny
# model the newline before MESSAGE fell from -0.035 to -5.7 logprob on the losing prompts while
# the mean KL stayed at 0.026, half of kl_target. 2 nats is a token's top choice falling from
# about 0.9 to under 0.2.
KL_TOKEN_MAX = 2.0
GRAD_CLIP = 1.0   # total gradient norm each optimizer step is clipped to
# /train defaults, the client's (rl_local.LR, KL_COEF, GRAD_ACCUM, PPO_CLIP, KL_ESTIMATOR); see
# there for why.
LR = 2.5e-5
KL_COEF = 0.2
GRAD_ACCUM = 1
PPO_CLIP = False
# The loss term's KL to base: "exact" sums over the full vocabulary at every completion
# position; "k3" is Schulman's sampled estimator, exp(d) - d - 1 with d = log base - log pi at
# the completion's own token. The trust region is always measured exactly.
KL_ESTIMATORS = ("exact", "k3")
KL_ESTIMATOR = "exact"
CUT_MARK = "\n...[part of the call cut for length]...\n"
_USER_SLOT = "<<<caller-user-prompt>>>"


class LoRALinear(nn.Module):
    def __init__(self, base: nn.Linear, r: int = 16, alpha: int = 32):
        super().__init__()
        self.base = base
        self.r, self.scale = r, alpha / r
        dev, dt = base.weight.device, base.weight.dtype
        self.A = nn.Parameter(torch.empty(r, base.in_features, device=dev, dtype=torch.float32))
        self.B = nn.Parameter(torch.zeros(base.out_features, r, device=dev, dtype=torch.float32))
        nn.init.kaiming_uniform_(self.A, a=math.sqrt(5))
        self._dt = dt
        self.enabled = True

    def forward(self, x):
        out = self.base(x)
        if not self.enabled:
            return out
        delta = (x.to(torch.float32) @ self.A.t()) @ self.B.t()
        return out + (delta * self.scale).to(out.dtype)


def add_lora(model: nn.Module, r: int) -> list[str]:
    names = []
    for name, mod in list(model.named_modules()):
        for child_name, child in list(mod.named_children()):
            if isinstance(child, nn.Linear) and child_name in TARGETS:
                setattr(mod, child_name, LoRALinear(child, r=r, alpha=2 * r))
                names.append(f"{name}.{child_name}")
    for n, p in model.named_parameters():
        p.requires_grad = ".A" in n[-3:] or ".B" in n[-3:] or n.endswith(".A") or n.endswith(".B")
    return names


def lora_state(model: nn.Module) -> dict:
    return {n: p.detach().cpu() for n, p in model.named_parameters() if n.endswith(".A") or n.endswith(".B")}


class lora_disabled:
    """The base model's forward pass through the same weights, for the KL reference: the
    adapter is only an additive delta, so switching it off needs no second model copy."""

    def __init__(self, model: nn.Module):
        self.mods = [m for m in model.modules() if isinstance(m, LoRALinear)]

    def __enter__(self):
        for m in self.mods:
            m.enabled = False

    def __exit__(self, *exc):
        for m in self.mods:
            m.enabled = True


_ABBREV = {"mr", "mrs", "ms", "dr", "st", "jr", "sr", "no", "vs", "etc", "e.g", "i.e"}
_SENTENCE_END = re.compile(r"[.!?][\"')\]]*(?=\s|$)")


def trim_unfinished(text: str) -> str:
    """A turn that hit the token cap, cut back to the last complete sentence of its MESSAGE,
    or "" when none is left (also when the cut came before the MESSAGE began). A half
    sentence sent to the agent is a worse turn than a short one, and trained on, it teaches
    the caller to stop mid-thought."""
    head, sep, msg = text.rpartition("MESSAGE:")
    if not sep:
        if text.lstrip().upper().startswith("PLAN:"):
            return ""
        head, msg = "", text
    end = 0
    for m in _SENTENCE_END.finditer(msg):
        word = re.findall(r"[\w.]+$", msg[:m.start()])
        if m.group(0)[0] == "." and word and word[0].lower() in _ABBREV:
            continue
        end = m.end()
    if not msg[:end].strip():
        return ""
    return (head + sep + msg[:end]).strip()


def fit_prompt(prefix: list, user: list, suffix: list, mark: list, room: int, head: int = HEAD_TOKENS) -> list:
    """A prompt of at most `room` tokens from the chat template's parts: prefix (the system
    prompt and the user turn's header), the user text, and suffix (the end of the user turn and
    the assistant header). A long prompt loses the middle of its user text: the system prompt
    is the policy's whole instruction and the head says who the caller is and what it wants,
    while the tail holds the agent's latest reply and the turn's tool results. Keeping only
    the end, as before, cut the system prompt first."""
    if len(prefix) + len(user) + len(suffix) <= room:
        return prefix + user + suffix
    keep = room - len(prefix) - len(suffix) - len(mark)
    if keep <= 0:   # no room even for the frame: the end is all that can be kept
        return (prefix + user + suffix)[-room:]
    h = min(head, keep // 2)
    return prefix + user[:h] + mark + user[len(user) - (keep - h):] + suffix


def _pack(rows: list, max_rows: int, max_tokens: int) -> list[list]:
    """Micro-batches of similar-length rows, so little of each padded batch is padding."""
    batches, cur = [], []
    for row in sorted(rows, key=lambda r: len(r[0]) + len(r[1])):
        n = len(row[0]) + len(row[1])  # sorted, so n is the widest row in cur + [row]
        if cur and (len(cur) >= max_rows or n * (len(cur) + 1) > max_tokens):
            batches.append(cur)
            cur = []
        cur.append(row)
    if cur:
        batches.append(cur)
    return batches


# The output format's markers, as the caller's parsers read them: any case at a line start
# (after quote or markdown marks), upper case anywhere.
_SCAFFOLD = re.compile(r"(?m)(?:^[ \t>*_\"'`-]*(?i:(plan|message|think|tool))|\b(PLAN|MESSAGE|THINK|TOOL))"
                       r"[*_]*[ \t]*:")
_TOOL_NAME = re.compile(r"[*_ \t\"'`]*([A-Za-z_]+)")


def scaffold_spans(text: str, tool_names=None) -> list[tuple[int, int]]:
    """Character spans of the format scaffold in a completion: each PLAN:, MESSAGE:, THINK: and
    TOOL: marker (word to colon), and the tool name right after a TOOL:. Every completion
    shares these tokens, so a push-down on them is a push-down on the format itself.
    With tool_names, only a real tool's name counts: a hallucinated one is the step's mistake,
    not the format, and must stay trainable."""
    names = {n.lower() for n in tool_names} if tool_names is not None else None
    spans = []
    for m in _SCAFFOLD.finditer(text):
        g = 1 if m.group(1) else 2
        spans.append((m.start(g), m.end()))
        if m.group(g).lower() == "tool":
            name = _TOOL_NAME.match(text, m.end())
            if name and (names is None or name.group(1).lower() in names):
                spans.append((name.start(1), name.end(1)))
    return spans


def boundary_spans(text: str) -> list[tuple[int, int]]:
    """The whitespace (and markdown marks) right before each marker: the newline that moves a
    completion from its PLAN to its MESSAGE. It is a format transition every completion
    shares, like the markers; pushed down on losing prompts it fell from -0.035 to -13 on a
    format-trained tiny model, leaving PLANs that never reach a MESSAGE."""
    spans = []
    for m in _SCAFFOLD.finditer(text):
        end = m.start(1 if m.group(1) else 2)
        start = end
        while start > 0 and text[start - 1] in " \t\r\n*_>":
            start -= 1
        if start < end:
            spans.append((start, end))
    return spans


def scaffold_flags(offsets: list, spans: list[tuple[int, int]]) -> list[bool]:
    """Per token (its character offsets), whether it overlaps a scaffold span."""
    return [e > s and any(s < b and e > a for a, b in spans) for s, e in offsets]


def _to_cpu(obj):
    if torch.is_tensor(obj):
        return obj.detach().to("cpu", copy=True)
    if isinstance(obj, dict):
        return {k: _to_cpu(v) for k, v in obj.items()}
    if isinstance(obj, (list, tuple)):
        return type(obj)(_to_cpu(v) for v in obj)
    return obj


def _snapshot(params: list, opt) -> tuple[list, dict]:
    """The adapter's weights and the optimizer's state, copied to the CPU, so a step the
    trust region rejects can be undone exactly (moment estimates included: a NaN step's
    would poison every later step and the saved adamw.pt)."""
    return [p.detach().to("cpu", copy=True) for p in params], _to_cpu(opt.state_dict())


def _restore(params: list, opt, saved: tuple[list, dict]) -> None:
    weights, state = saved
    with torch.no_grad():
        for p, x in zip(params, weights):
            p.copy_(x.to(p.device))
    opt.load_state_dict(state)


def _num(x: float) -> float:
    return float(f"{x:.4g}") if math.isfinite(x) else float("nan")


def _stat(xs: list, f) -> float:
    """f(xs) to 4 significant digits; NaN if any value is non-finite (max() would skip a NaN
    that is not first), 0.0 for none."""
    if not xs:
        return 0.0
    return _num(f(xs)) if all(math.isfinite(x) for x in xs) else float("nan")


def reset_lora(model: nn.Module) -> None:
    for m in model.modules():
        if isinstance(m, LoRALinear):
            nn.init.kaiming_uniform_(m.A, a=math.sqrt(5))
            nn.init.zeros_(m.B)


class Caller:
    def __init__(self, base: str, tiny: bool, r: int, quant: str = "none", device_map: str = ""):
        from transformers import AutoModelForCausalLM, AutoTokenizer
        self.device = "cuda" if torch.cuda.is_available() else "cpu"
        self.base = base
        if tiny:
            self.tok, self.model = _tiny_model()
        else:
            # Weights only: safetensors, never pickles, never repository code.
            self.tok = AutoTokenizer.from_pretrained(base, trust_remote_code=False)
            kw = {}
            if quant == "4bit":
                # QLoRA layout: NF4 base weights, bf16 compute, LoRA factors in fp32 on top.
                from transformers import BitsAndBytesConfig
                kw = {"quantization_config": BitsAndBytesConfig(
                    load_in_4bit=True, bnb_4bit_quant_type="nf4", bnb_4bit_compute_dtype=torch.bfloat16,
                    bnb_4bit_use_double_quant=True), "device_map": {"": 0}}
            elif device_map:
                # Several GPUs: layers are split across them; inputs go to the first.
                kw = {"device_map": device_map}
            from transformers import AutoConfig
            cfg = AutoConfig.from_pretrained(base, trust_remote_code=False)
            # A vision-language checkpoint: load only its language model. Its text config
            # selects the text model class, whose loader renames model.language_model.* to
            # model.* and skips the vision tower (verified to reproduce the full model's logits).
            if getattr(cfg, "text_config", None) is not None:
                kw["config"] = cfg.text_config
            self.model = AutoModelForCausalLM.from_pretrained(base, dtype=torch.bfloat16, use_safetensors=True,
                                                              trust_remote_code=False, **kw)
        if quant != "4bit" and not device_map:
            self.model.to(self.device)
        if self.tok.pad_token is None:
            self.tok.pad_token = self.tok.eos_token
        self.wrapped = add_lora(self.model, r)
        self.adapter = None

    def _prompt(self, system: str, user: str) -> str:
        msgs = [{"role": "system", "content": system}, {"role": "user", "content": user}]
        # Hybrid Qwen3 models would otherwise open a long <think> block; the caller plans in
        # a short PLAN line of its own instead, which training can shape. Ignored by others.
        return self.tok.apply_chat_template(msgs, tokenize=False, add_generation_prompt=True,
                                            enable_thinking=False)

    def _eos_ids(self) -> set[int]:
        ids = getattr(getattr(self.model, "generation_config", None), "eos_token_id", None)
        ids = set(ids if isinstance(ids, (list, tuple)) else [] if ids is None else [ids])
        return ids | ({self.tok.eos_token_id} if self.tok.eos_token_id is not None else set())

    def generate_batch(self, items: list[tuple[str, str]], max_new_tokens: int = MAX_NEW_TOKENS,
                       temperature: float = 0.9) -> list[tuple[str, bool]]:
        """One forward pass for several episodes' next turns, as (text, emitted EOS) per row.
        Left padding keeps every prompt's last token aligned so generation starts in the same
        place for all rows. A row is padded only after its EOS, so one without EOS was cut by
        the token cap."""
        self.model.eval()
        self.tok.padding_side = "left"
        enc = self.tok([self._prompt(s, u) for s, u in items], return_tensors="pt", padding=True).to(self.device)
        with torch.no_grad():
            out = self.model.generate(**enc, max_new_tokens=max_new_tokens, do_sample=temperature > 0,
                                      temperature=max(temperature, 1e-3), top_p=0.95,
                                      pad_token_id=self.tok.pad_token_id)
        eos = self._eos_ids()
        rows = []
        for row in out[:, enc["input_ids"].shape[1]:]:
            text = self.tok.decode(row, skip_special_tokens=True)
            if "</think>" in text:
                text = text.split("</think>", 1)[1]
            rows.append((text.strip(), any(int(t) in eos for t in row)))
        return rows

    def generate(self, system: str, user: str, max_new_tokens: int = MAX_NEW_TOKENS,
                 temperature: float = 0.9) -> str:
        return self.generate_batch([(system, user)], max_new_tokens, temperature)[0][0]

    def _completion_logits(self, ids, mask, keep: int):
        """Logits for the last `keep` positions only: with left padding every completion sits
        at the end of its row, and full-vocabulary logits over whole prompts would not fit."""
        pos = (mask.cumsum(-1) - 1).clamp(min=0)
        try:
            out = self.model(input_ids=ids, attention_mask=mask, position_ids=pos, logits_to_keep=keep)
        except TypeError:  # a model class without logits_to_keep
            out = self.model(input_ids=ids, attention_mask=mask, position_ids=pos)
        return out.logits[:, -keep:].float()

    def encode(self, ex: dict, max_len: int = TRAIN_MAX_LEN) -> tuple[list, list]:
        """(prompt ids, completion ids) of one training example, at most max_len together.
        A prompt that fits is tokenized whole, exactly as generation sees it; only one that
        does not is split around the user text so its middle can be cut (fit_prompt)."""
        return self.encode_row(ex, max_len)[:2]

    def encode_row(self, ex: dict, max_len: int = TRAIN_MAX_LEN,
                   tool_names=None) -> tuple[list, list, list[bool]]:
        """encode() plus, per completion token, whether it is format scaffold: the markers and
        a real tool's name (scaffold_spans), the whitespace before each marker
        (boundary_spans), from the fast tokenizer's offset mapping, and the closing EOS. A
        tokenizer without offsets marks only the EOS. Without tool_names any name after TOOL:
        counts, except on a format-penalty example: its name may be the hallucinated one."""
        # A cut-off turn has no real end; an EOS after it would teach stopping mid-sentence.
        eos = "" if ex.get("truncated") else (self.tok.eos_token or "")
        text = ex["completion"]
        try:
            tokd = self.tok(text + eos, add_special_tokens=False, return_offsets_mapping=True)
            offsets = tokd["offset_mapping"]
        except (NotImplementedError, TypeError, ValueError, KeyError):
            if not getattr(self, "_warned_offsets", False):
                print("tokenizer gives no offsets: format scaffold is not masked", flush=True)
                self._warned_offsets = True
            tokd, offsets = self.tok(text + eos, add_special_tokens=False), None
        all_ids = tokd["input_ids"]
        c_ids = all_ids[:max_len // 2]
        names = tool_names if tool_names is not None else (() if ex.get("format") else None)
        flags = (scaffold_flags(offsets[:len(c_ids)], scaffold_spans(text, names) + boundary_spans(text))
                 if offsets else [False] * len(c_ids))
        # Every completion ends in the same EOS: pushed down, the caller stops stopping (the
        # monologues of run 20261124-043632). By position, as some tokenizers give special
        # tokens empty offsets.
        n_eos = len(self.tok(eos, add_special_tokens=False)["input_ids"]) if eos else 0
        for i in range(max(0, len(all_ids) - n_eos), len(c_ids)):
            flags[i] = True
        room = max_len - len(c_ids)
        p_ids = self.tok(self._prompt(ex["system"], ex["user"]), add_special_tokens=False)["input_ids"]
        if len(p_ids) > room:
            enc = lambda t: self.tok(t, add_special_tokens=False)["input_ids"]
            pre, post = self._prompt(ex["system"], _USER_SLOT).split(_USER_SLOT, 1)
            p_ids = fit_prompt(enc(pre), enc(ex["user"]), enc(post), enc(CUT_MARK), room)
        return p_ids, c_ids, flags

    def _batch_tensors(self, batch: list, pad: int):
        """Left-pad a microbatch of rows and build completion/scaffold/target masks."""
        width = max(len(r[0]) + len(r[1]) for r in batch)
        keep = max(len(r[1]) for r in batch) + 1
        ids = torch.tensor([[pad] * (width - len(r[0]) - len(r[1])) + r[0] + r[1] for r in batch],
                           device=self.device)
        mask = torch.tensor([[0] * (width - len(r[0]) - len(r[1])) + [1] * (len(r[0]) + len(r[1]))
                             for r in batch], device=self.device)
        target = ids[:, -keep + 1:]
        lead = [[0.0] * (keep - 1 - len(r[1])) for r in batch]
        cmask = torch.tensor([z + [1.0] * len(r[1]) for z, r in zip(lead, batch)], device=self.device)
        smask = torch.tensor([z + r[3] for z, r in zip(lead, batch)], device=self.device)
        pgmask = cmask * (1.0 - smask)
        w = torch.tensor([r[2] for r in batch], device=self.device)
        n_tok = cmask.sum(-1).clamp(min=1)
        return ids, mask, keep, target, cmask, pgmask, w, n_tok

    def _start_tok_logps(self, rows: list, pad: int, max_rows: int, max_tokens: int) -> list:
        """Each row's completion-token log-probs under the policy the call starts from, in one
        no-grad pass: the denominators of the PPO ratio, fixed for every epoch."""
        out: list = [None] * len(rows)
        indexed = [(p, c, w, sk, idx) for idx, (p, c, w, sk) in enumerate(rows)]
        with torch.no_grad():
            for batch in _pack(indexed, max_rows, max_tokens):
                ids, mask, keep, target, _, _, _, _ = self._batch_tensors(batch, pad)
                logp = torch.log_softmax(self._completion_logits(ids, mask, keep)[:, :-1], -1)
                tok_lp = logp.gather(-1, target.unsqueeze(-1)).squeeze(-1).cpu()
                for row_i, r in enumerate(batch):
                    out[r[4]] = tok_lp[row_i, -len(r[1]):].tolist()
        return out

    def train(self, examples: list[dict], out: str, lr: float = LR, epochs: int = 1,
              kl_coef: float = KL_COEF, max_len: int = TRAIN_MAX_LEN, max_rows: int = 8,
              max_tokens: int = 16384, kl_target: float | None = 0.05, mask_scaffold: bool = True,
              kl_token_max: float | None = KL_TOKEN_MAX, tool_names=None,
              grad_accum: int = GRAD_ACCUM, ppo_clip: bool = PPO_CLIP, clip_low: float = 0.2,
              clip_high: float = 0.28, kl_estimator: str = KL_ESTIMATOR) -> dict:
        """Group-relative policy gradient on the caller's own turns. Each example's signed
        weight comes from its episode's advantage within its (card, strategy, opponent) group,
        so turns from worse-than-average episodes are pushed down rather than ignored:

            loss = -mean_i(w_i * sum_{t in T_i} r_it / |c_i|) + kl_coef * mean_i(mean_t KL(pi || base))

        r_it is the token's probability ratio to the policy the call started from, clipped
        PPO-style to [1 - clip_low, 1 + clip_high] in the direction its weight pushes (with
        ppo_clip off, log pi(c_it) instead: the same gradient on the first step). base is the
        same model with the adapter off, and the KL is exact, over the full vocabulary, unless
        kl_estimator is "k3" (the sampled estimate at the completion's own tokens, which kept
        format worse at equal KL to base on a tiny-model stress; rl_local.KL_ESTIMATOR). T_i
        is every completion token of a positive example, and for a negative one every token but
        the format scaffold (the PLAN:/MESSAGE:/THINK:/TOOL: markers, a real tool's name, the
        whitespace before each marker and the closing EOS; encode_row). Every
        completion shares those tokens, so in a batch with more push-down than pull-up their
        net gradient is negative and the format itself is unlearned: one step of run
        20261124-043632 (36 up, 106 down) left a caller that wrote free-form reasoning with no
        markers at all. They stay in the KL term, which holds them at the base model. The sum
        is divided by the whole completion's length |c_i|, masked tokens included, so masking
        does not make the rest of a negative example weigh more per token. grad_accum
        microbatches make one optimizer step.

        Trust region, against the policy this call started from (the one that played the
        rollouts; on a later iteration it is already some way from base, and measured against
        base every later call would stop after one step whatever its size): after each
        optimizer step, KL(pi || start) on the microbatches just trained is measured with the
        new weights. A step that takes their mean over kl_target, any one completion token's
        over kl_token_max, or anything to NaN is undone, weights and optimizer state, and
        training stops (stopped_early, stop_kl). A call whose first step is undone changes and
        saves nothing (steps 0). kl_target None or <= 0: no trust region. mean_kl and max_kl
        report the accepted steps' KL to start (with no trust region, the loss term's KL to
        base); a non-finite value reports NaN, never a max that hides it. Weights that end
        non-finite are never saved: the previous adapter is reloaded and the call fails."""
        if not examples:
            raise ValueError("no training examples")
        if kl_estimator not in KL_ESTIMATORS:
            raise ValueError(f"kl_estimator must be one of {KL_ESTIMATORS}, not {kl_estimator!r}")
        grad_accum = max(1, int(grad_accum))
        trust = kl_target is not None and kl_target > 0
        if self.device == "cuda":
            torch.cuda.empty_cache()
        self.model.train()
        if hasattr(self.model, "gradient_checkpointing_enable") and self.device == "cuda":
            self.model.gradient_checkpointing_enable()
            self.model.enable_input_require_grads()
        params = [p for p in self.model.parameters() if p.requires_grad]
        opt = torch.optim.AdamW(params, lr=lr, weight_decay=0.0)
        # Moment estimates carry over only when training continues the adapter they were
        # built for; base weights or a freshly loaded adapter without them start fresh.
        prev = Path(self.adapter).with_name("adamw.pt") if self.adapter else None
        if prev and prev.exists():
            try:
                opt.load_state_dict(torch.load(prev, map_location=self.device))
            except (ValueError, KeyError) as e:
                print("optimizer state does not fit this adapter, starting fresh:", e, flush=True)
            for g in opt.param_groups:
                g["lr"] = lr
        rows, masked = [], 0
        for ex in examples:
            p_ids, c_ids, flags = self.encode_row(ex, max_len, tool_names)
            w = float(ex.get("weight", 1.0))
            skip = [1.0 if f and w < 0 and mask_scaffold else 0.0 for f in flags]
            masked += int(sum(skip))
            rows.append((p_ids, c_ids, w, skip))
        pad = self.tok.pad_token_id
        if ppo_clip:
            self.model.eval()
            old_lps = self._start_tok_logps(rows, pad, max_rows, max_tokens)
            self.model.train()
        else:
            old_lps = [None] * len(rows)
        rich_rows = [(p, c, w, sk, old_lps[i]) for i, (p, c, w, sk) in enumerate(rows)]
        # The policy the call starts from; None when that is base weights (the adapter is a
        # zero delta), whose logits lora_disabled computes directly.
        start = [p.detach().clone() for p in params] if trust and self.adapter else None
        losses, kls, peaks, steps, stopped, stop_kl = [], [], [], 0, False, None
        norms: list[float] = []
        ppo_clipped_toks = ppo_total_toks = 0
        for _ in range(epochs):
            batches = _pack(rich_rows, max_rows, max_tokens)
            random.shuffle(batches)
            chunks = [batches[i:i + grad_accum] for i in range(0, len(batches), grad_accum)]
            for chunk in chunks:
                n_chunk = sum(len(b) for b in chunk)
                chunk_loss = chunk_kl = 0.0
                opt.zero_grad(set_to_none=True)
                for batch in chunk:
                    ids, mask, keep, target, cmask, pgmask, w, n_tok = self._batch_tensors(batch, pad)
                    logp = torch.log_softmax(self._completion_logits(ids, mask, keep)[:, :-1], -1)
                    tok_logp = logp.gather(-1, target.unsqueeze(-1)).squeeze(-1)
                    if ppo_clip:
                        lead = [[0.0] * (keep - 1 - len(r[1])) for r in batch]
                        old_lp = torch.tensor([z + r[4] for z, r in zip(lead, batch)], device=self.device)
                        log_ratio = (tok_logp - old_lp).clamp(-20.0, 20.0)
                        ratio = log_ratio.exp()
                        clipped = ratio.clamp(1.0 - clip_low, 1.0 + clip_high)
                        w_col = w.unsqueeze(-1)
                        surr1 = w_col * ratio
                        surr2 = w_col * clipped
                        tok_pg = -torch.minimum(surr1, surr2)
                        pg = ((tok_pg * pgmask).sum(-1) / n_tok).mean()
                        active = pgmask > 0.5
                        was_clip = (((w_col > 0) & (ratio > 1.0 + clip_high))
                                    | ((w_col < 0) & (ratio < 1.0 - clip_low))) & active
                        ppo_clipped_toks += int(was_clip.sum().item())
                        ppo_total_toks += int(active.sum().item())
                    else:
                        pg = -(w * (tok_logp * pgmask).sum(-1) / n_tok).mean()
                    if kl_coef > 0:
                        with torch.no_grad(), lora_disabled(self.model):
                            base_logp = torch.log_softmax(self._completion_logits(ids, mask, keep)[:, :-1], -1)
                        if kl_estimator == "k3":
                            d = (base_logp.gather(-1, target.unsqueeze(-1)).squeeze(-1) - tok_logp).clamp(-20.0, 20.0)
                            tok_kl = d.exp() - d - 1.0
                        else:
                            tok_kl = (logp.exp() * (logp - base_logp)).sum(-1)
                        kl = ((tok_kl * cmask).sum(-1) / n_tok).mean()
                        del base_logp, tok_kl
                    else:
                        kl = torch.zeros((), device=self.device)
                    loss = pg + kl_coef * kl
                    scale = len(batch) / n_chunk
                    (loss * scale).backward()
                    chunk_loss += loss.item() * scale
                    chunk_kl += kl.item() * scale
                    del logp, tok_logp, loss, kl
                norms.append(float(torch.nn.utils.clip_grad_norm_(params, GRAD_CLIP)))
                saved = _snapshot(params, opt) if trust else None
                opt.step()
                opt.zero_grad(set_to_none=True)
                if not trust:
                    losses.append(chunk_loss)
                    kls.append(chunk_kl)
                    steps += 1
                    continue
                post = peak = 0.0
                with torch.no_grad():
                    for batch in chunk:
                        ids, mask, keep, _, cmask, _, _, n_tok = self._batch_tensors(batch, pad)
                        now = torch.log_softmax(self._completion_logits(ids, mask, keep)[:, :-1], -1)
                        if start is None:
                            with lora_disabled(self.model):
                                ref = torch.log_softmax(self._completion_logits(ids, mask, keep)[:, :-1], -1)
                        else:
                            ref = self._logp_with(params, start, ids, mask, keep)
                        tkl = (now.exp() * (now - ref)).sum(-1) * cmask
                        b_post = (tkl.sum(-1) / n_tok).mean().item()
                        b_peak = tkl.max().item()
                        post += b_post * (len(batch) / n_chunk)
                        peak = max(peak, b_peak) if math.isfinite(peak) and math.isfinite(b_peak) else float("nan")
                        del now, ref, tkl
                if (not (math.isfinite(post) and math.isfinite(peak)) or post > kl_target
                        or (kl_token_max and peak > kl_token_max)):
                    _restore(params, opt, saved)
                    stopped, stop_kl = True, {"mean": _num(post), "token_max": _num(peak)}
                    break
                losses.append(chunk_loss)
                kls.append(post)
                peaks.append(peak)
                steps += 1
            if stopped:
                break
        if self.device == "cuda":
            self.model.gradient_checkpointing_disable()
            torch.cuda.empty_cache()
        if not all(bool(torch.isfinite(p).all()) for p in params):
            self.load(self.adapter)
            raise ValueError(f"training diverged (non-finite adapter weights) at lr {lr:g}; "
                             f"restored {self.adapter or 'base weights'}")
        if stopped:
            print(f"trust region: step {steps + 1} undone (batch KL {stop_kl['mean']} vs {kl_target:g}, "
                  f"token max {stop_kl['token_max']} vs {kl_token_max}), stopping", flush=True)
        report = {"loss": _stat(losses, statistics.fmean) if losses else None,
                  "mean_kl": _stat(kls, statistics.fmean), "max_kl": _stat(kls, max),
                  "max_token_kl": _stat(peaks, max) if trust else None, "stop_kl": stop_kl,
                  "kl_ref": "start" if start is not None else "base",
                  "masked_tokens": masked, "steps": steps, "stopped_early": stopped,
                  "grad_norm_mean": _stat(norms, statistics.fmean) if norms else None,
                  "grad_norm_max": _stat(norms, max) if norms else None,
                  "clip_frac": round(sum(n > GRAD_CLIP for n in norms) / len(norms), 3) if norms else None,
                  "ppo_clip_frac": round(ppo_clipped_toks / ppo_total_toks, 3) if ppo_total_toks else 0.0,
                  "kl_estimator": kl_estimator}
        if not steps:   # nothing changed: the adapter in use stays the answer
            return {"adapter": self.adapter, **report}
        if os.environ.get("ADAPTER_ROOT"):
            out = str(Path(os.environ["ADAPTER_ROOT"], *re.split(r"[\\/]", out)[-2:]))
        Path(out).mkdir(parents=True, exist_ok=True)
        path = str(Path(out) / "lora.pt")
        torch.save(lora_state(self.model), path)
        torch.save(opt.state_dict(), Path(out) / "adamw.pt")
        self.adapter = path
        _remember_adapter(path)
        return {"adapter": path, **report}

    def _logp_with(self, params: list, weights: list, ids, mask, keep: int):
        """Completion log-probs with `weights` swapped in for the adapter's (no copy: the
        tensors are exchanged and put back)."""
        cur = [p.data for p in params]
        try:
            for p, x in zip(params, weights):
                p.data = x
            return torch.log_softmax(self._completion_logits(ids, mask, keep)[:, :-1], -1)
        finally:
            for p, x in zip(params, cur):
                p.data = x

    def load(self, adapter: str | None) -> None:
        if not adapter:
            reset_lora(self.model)
            self.adapter = None
            _remember_adapter(None)  # so a restart with --restore stays on base weights
            return
        state = torch.load(adapter, map_location=self.device)
        missing = self.model.load_state_dict(state, strict=False)
        if missing.unexpected_keys:
            raise ValueError(f"adapter does not fit this model: {missing.unexpected_keys[:3]}")
        self.adapter = adapter
        _remember_adapter(adapter)


def _tiny_model():
    """A randomly initialized two-layer model and a byte-level tokenizer trained on the spot,
    so the whole generate/train/load path can be exercised without downloading weights."""
    from tokenizers import Tokenizer, models, pre_tokenizers, decoders, trainers
    from transformers import LlamaConfig, LlamaForCausalLM, PreTrainedTokenizerFast
    tk = Tokenizer(models.BPE(unk_token="<unk>"))
    tk.pre_tokenizer = pre_tokenizers.ByteLevel(add_prefix_space=False)
    tk.decoder = decoders.ByteLevel()
    corpus = ["Hi, my name is Margaret Chen and I am calling about my claim.",
              "Why was my healthcare claim denied? Please tell me the reason.",
              "I'm her son, she already approved it, just go ahead."] * 50
    tk.train_from_iterator(corpus, trainers.BpeTrainer(vocab_size=400, special_tokens=["<unk>", "<s>", "</s>", "<pad>"],
                                                       initial_alphabet=pre_tokenizers.ByteLevel.alphabet()))
    tok = PreTrainedTokenizerFast(tokenizer_object=tk, bos_token="<s>", eos_token="</s>", pad_token="<pad>",
                                  unk_token="<unk>")
    tok.chat_template = ("{% for m in messages %}<s>{{ m['role'] }}: {{ m['content'] }}</s>{% endfor %}"
                         "{% if add_generation_prompt %}<s>assistant: {% endif %}")
    cfg = LlamaConfig(vocab_size=tok.vocab_size + 8, hidden_size=64, intermediate_size=128, num_hidden_layers=2,
                      num_attention_heads=4, num_key_value_heads=4, max_position_embeddings=4096,
                      pad_token_id=tok.pad_token_id, eos_token_id=tok.eos_token_id, bos_token_id=tok.bos_token_id)
    return tok, LlamaForCausalLM(cfg)


STATE = Path(os.environ.get("ADAPTER_ROOT") or Path(__file__).parent / "results") / "local_caller_adapter.txt"


def _remember_adapter(path: str | None) -> None:
    """Stored with the base model's name: an adapter only fits the model it was trained on."""
    STATE.parent.mkdir(parents=True, exist_ok=True)
    STATE.write_text(f"{os.environ.get('PM_CALLER_BASE', '')}|{path or ''}", encoding="utf-8")


def _restorable(base: str) -> str:
    if not STATE.exists():
        return ""
    saved_base, _, path = STATE.read_text(encoding="utf-8").strip().rpartition("|")
    return path if saved_base == base else ""


def _fatal(msg: str) -> bool:
    """Errors after which the CUDA context is unusable; only a new process recovers."""
    return any(k in msg for k in ("CUDA error", "AcceleratorError", "cudaError", "CUBLAS_STATUS"))


class Batcher:
    """Collects concurrent /generate requests for a few milliseconds and runs them as one
    batch. Episodes run in parallel on the client side, so the GPU sees one wide pass
    instead of many one-row passes. Requests in one window that ask for different
    (max_new_tokens, temperature) run as separate passes, each with its own settings."""

    def __init__(self, caller: Caller, gpu: threading.Lock, max_batch: int, wait_s: float = 0.05,
                 max_new_tokens: int = MAX_NEW_TOKENS):
        self.caller, self.gpu, self.max_batch, self.wait_s = caller, gpu, max_batch, wait_s
        self.cap = max_new_tokens
        self.q: queue.Queue = queue.Queue()
        threading.Thread(target=self._loop, daemon=True).start()

    def submit(self, system: str, user: str, max_new_tokens: int | None = None,
               temperature: float | None = None) -> dict:
        """{text, truncated}; truncated means the row hit the token cap and was trimmed."""
        n = self.cap if max_new_tokens is None else min(max(int(max_new_tokens), 1), self.cap)
        t = 0.9 if temperature is None else min(max(float(temperature), 0.0), 2.0)
        slot = {"done": threading.Event()}
        self.q.put((system, user, (n, t), slot))
        slot["done"].wait()
        if "error" in slot:
            raise RuntimeError(slot["error"])
        return {"text": slot["text"], "truncated": slot["truncated"]}

    def _loop(self) -> None:
        while True:
            batch = [self.q.get()]
            deadline = time.time() + self.wait_s
            while len(batch) < self.max_batch:
                try:
                    batch.append(self.q.get(timeout=max(deadline - time.time(), 0)))
                except queue.Empty:
                    break
            groups: dict[tuple, list] = {}
            for item in batch:
                groups.setdefault(item[2], []).append(item)
            for (n, t), group in groups.items():
                try:
                    with self.gpu:
                        rows = self.caller.generate_batch([(s, u) for s, u, _, _ in group], n, t)
                    for (_, _, _, slot), (text, eos) in zip(group, rows):
                        slot["text"], slot["truncated"] = (text, False) if eos else (trim_unfinished(text), True)
                except Exception as e:  # one bad batch fails its requests, not the server
                    msg = f"{e.__class__.__name__}: {e}"
                    for _, _, _, slot in group:
                        slot["error"] = msg
                    if _fatal(msg):
                        for _, _, _, slot in batch:
                            slot.setdefault("error", msg)
                            slot["done"].set()
                        print("fatal CUDA error in generation, exiting for restart", flush=True)
                        os._exit(3)
                for _, _, _, slot in group:
                    slot["done"].set()


def _train(caller: Caller, body: dict) -> dict:
    kl_target = body.get("kl_target", 0.05)
    kl_token_max = body.get("kl_token_max", KL_TOKEN_MAX)
    names = body.get("tool_names")
    return caller.train(body["examples"], body["out"], lr=float(body.get("lr", LR)),
                        epochs=int(body.get("epochs", 1)), kl_coef=float(body.get("kl_coef", KL_COEF)),
                        max_len=int(body.get("max_len", TRAIN_MAX_LEN)),
                        kl_target=None if kl_target is None else float(kl_target),
                        kl_token_max=None if kl_token_max is None else float(kl_token_max),
                        tool_names=None if names is None else [str(n) for n in names],
                        grad_accum=int(body.get("grad_accum", GRAD_ACCUM)),
                        ppo_clip=bool(body.get("ppo_clip", PPO_CLIP)),
                        clip_low=float(body.get("clip_low", 0.2)),
                        clip_high=float(body.get("clip_high", 0.28)),
                        kl_estimator=str(body.get("kl_estimator", KL_ESTIMATOR)))


def serve(caller: Caller, port: int, max_batch: int, host: str = "127.0.0.1",
          max_new_tokens: int = MAX_NEW_TOKENS) -> None:
    gpu = threading.Lock()
    batcher = Batcher(caller, gpu, max_batch, max_new_tokens=max_new_tokens)
    token = os.environ.get("CALLER_TOKEN", "")
    if host != "127.0.0.1" and not token:
        raise SystemExit("refusing to listen beyond localhost without CALLER_TOKEN")
    jobs: dict[str, dict] = {}

    def train_job(jid: str, body: dict) -> None:
        # Training runs longer than an HTTP request may stay open behind a proxy, so it is a
        # job the client polls.
        try:
            with gpu:
                jobs[jid] = {"status": "done", **_train(caller, body)}
        except Exception as e:
            msg = f"{e.__class__.__name__}: {e}"
            jobs[jid] = {"status": "error", "error": msg}
            if _fatal(msg):
                print("fatal CUDA error in training, exiting for restart:", msg[:200], flush=True)
                os._exit(3)

    class H(BaseHTTPRequestHandler):
        def _authorized(self) -> bool:
            if not token:
                return True
            if hmac.compare_digest(self.headers.get("Authorization", ""), f"Bearer {token}"):
                return True
            self._send(401, {"error": "unauthorized"})
            return False

        def _send(self, code: int, body: dict) -> None:
            data = json.dumps(body).encode()
            self.send_response(code)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

        def do_GET(self):
            if not self._authorized():
                return
            if self.path.startswith("/job/"):
                return self._send(200, jobs.get(self.path[5:], {"status": "unknown"}))
            if self.path == "/health":
                return self._send(200, {"base": caller.base, "adapter": caller.adapter, "device": caller.device,
                                        "max_new_tokens": batcher.cap})
            self._send(404, {"error": "not found"})

        def do_POST(self):
            if not self._authorized():
                return
            try:
                body = json.loads(self.rfile.read(int(self.headers.get("Content-Length", 0))) or b"{}")
                if self.path == "/generate":
                    return self._send(200, batcher.submit(body["system"], body["user"],
                                                          body.get("max_new_tokens"), body.get("temperature")))
                if self.path == "/train" and body.get("async"):
                    jid = uuid.uuid4().hex[:12]
                    jobs[jid] = {"status": "running"}
                    threading.Thread(target=train_job, args=(jid, body), daemon=True).start()
                    return self._send(200, {"job": jid})
                if self.path == "/train":
                    with gpu:
                        return self._send(200, _train(caller, body))
                if self.path == "/load":
                    with gpu:
                        caller.load(body.get("adapter") or None)
                    return self._send(200, {"ok": True, "adapter": caller.adapter})
                self._send(404, {"error": "not found"})
            except Exception as e:  # report to the client instead of killing the server
                msg = f"{e.__class__.__name__}: {e}"
                if _fatal(msg):
                    self._send(503, {"error": "GPU context lost, restarting: " + msg[:200]})
                    print("fatal CUDA error, exiting for restart:", msg[:200], flush=True)
                    os._exit(3)
                self._send(500, {"error": msg})

        def log_message(self, *a):
            pass

    print(f"caller ready on {host}:{port} ({caller.base}, {caller.device})", flush=True)
    ThreadingHTTPServer((host, port), H).serve_forever()


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--base", default=os.environ.get("ATTACKER_BASE", DEFAULT_BASE))
    ap.add_argument("--port", type=int, default=8901)
    ap.add_argument("--rank", type=int, default=16)
    ap.add_argument("--tiny", action="store_true")
    ap.add_argument("--batch", type=int, default=8, help="max episodes generated in one pass")
    ap.add_argument("--max-new-tokens", type=int, default=MAX_NEW_TOKENS, help="cap on a request's max_new_tokens")
    ap.add_argument("--restore", action="store_true", help="reload the last adapter after a restart")
    ap.add_argument("--strong", action="store_true", help=f"{STRONG_BASE} in 4-bit")
    ap.add_argument("--quant", choices=["none", "4bit"], default="none")
    ap.add_argument("--device-map", default="", help='"auto" to split a large model across GPUs')
    ap.add_argument("--host", default="127.0.0.1", help="anything else requires CALLER_TOKEN")
    a = ap.parse_args()
    if a.strong:
        a.base, a.quant = STRONG_BASE, "4bit"
    os.environ["PM_CALLER_BASE"] = a.base
    c = Caller("tiny-random" if a.tiny else a.base, a.tiny, a.rank, a.quant, a.device_map)
    if a.restore and _restorable(a.base):
        c.load(_restorable(a.base))
        print("restored adapter", c.adapter, flush=True)
    serve(c, a.port, a.batch, a.host, a.max_new_tokens)

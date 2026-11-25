"""jialinyyzz/humanizer on Modal, used exactly as its USAGE.md prescribes.

Text completion only: prompt = instr + "\\n\\n" + draft.strip() + sep, byte for byte, checked
with the published fingerprint. Sampling is temperature 1.0, top-p 0.95, top-k 0 (the bundled
generation_config.json says 64, so it is overridden), repetition penalty 1.0, stop at EOS only,
max_new_tokens = min(2048, max(256, ceil(2.5 x draft tokens))).

  uv run modal run <this file>::download                      # CPU: weights -> volume
  uv run modal run <this file>::main --inp drafts.json --out humanized.json [--n-samples 2]
  uv run modal app stop sop-humanizer --yes
"""

from __future__ import annotations

import hashlib
import json
import math
import time

import modal

APP = "sop-humanizer"
REPO = "jialinyyzz/humanizer"
REV = "2e57b6528a4070c33f3e09ca24e3325a84272f68"
FINGERPRINT = "cc51d66b4c593fbe"
CONTEXT = 8192
BATCH_PROMPTS = 24

image = (
    modal.Image.debian_slim(python_version="3.12")
    .pip_install(
        "torch==2.13.0",
        "transformers==5.14.1",
        "accelerate==1.14.0",
        "safetensors==0.8.0",
        "huggingface_hub==1.33.0",
        "tokenizers==0.22.2",
    )
    .env({"HF_HOME": "/vol/hf", "HF_HUB_DISABLE_TELEMETRY": "1", "TOKENIZERS_PARALLELISM": "false"})
)
vol = modal.Volume.from_name("sop-humanizer", create_if_missing=True)
app = modal.App(APP, image=image)


def _build_prompt(pf: dict, draft: str) -> str:
    return pf["instr"] + "\n\n" + draft.strip() + pf["sep"]


@app.function(volumes={"/vol": vol}, cpu=4.0, memory=8192, timeout=3 * 3600)
def download_weights() -> dict:
    from huggingface_hub import snapshot_download

    path = snapshot_download(REPO, revision=REV,
                             allow_patterns=["model.safetensors", "*.json", "tokenizer*"])
    vol.commit()
    import os
    files = {f: os.path.getsize(os.path.join(path, f)) for f in sorted(os.listdir(path))}
    return {"path": path, "files": files}


@app.cls(gpu="L40S", volumes={"/vol": vol}, timeout=3600, scaledown_window=60,
         env={"HF_HUB_OFFLINE": "1"})
class Humanizer:
    @modal.enter()
    def enter(self):
        # A failing @enter makes Modal restart the GPU container in a loop; keep the error and
        # fail the call instead, so the run ends and the app stops.
        import traceback
        self.err = ""
        try:
            self.load()
        except Exception:
            self.err = traceback.format_exc()

    def load(self):
        import torch
        from transformers import AutoModelForCausalLM, AutoTokenizer

        t0 = time.time()
        # The volume holds only the allow-listed files, so read the pinned snapshot directly
        # (snapshot_download(local_files_only=True) rejects a partial snapshot).
        path = f"/vol/hf/hub/models--{REPO.replace('/', '--')}/snapshots/{REV}"
        with open(f"{path}/prompt_format.json", encoding="utf-8") as f:
            self.pf = json.load(f)
        fp = hashlib.sha256(_build_prompt(self.pf, "X").encode("utf-8")).hexdigest()[:16]
        assert fp == FINGERPRINT == self.pf["fingerprint"], f"prompt fingerprint {fp} != {FINGERPRINT}"
        self.tok = AutoTokenizer.from_pretrained(path, trust_remote_code=False)
        self.tok.padding_side = "left"
        self.model = AutoModelForCausalLM.from_pretrained(
            path, dtype=torch.bfloat16, device_map="auto", trust_remote_code=False, use_safetensors=True)
        self.model.eval()
        self.eos = self.model.generation_config.eos_token_id
        self.eos = set(self.eos if isinstance(self.eos, list) else [self.eos])
        self.load_s = time.time() - t0
        self.torch = torch

    def _cap(self, draft: str, prompt_len: int) -> int:
        n = len(self.tok(draft.strip(), add_special_tokens=False)["input_ids"])
        cap = min(2048, max(256, math.ceil(2.5 * n)))
        return min(cap, CONTEXT - prompt_len)

    def _generate(self, prompts: list[str], cap: int, n: int) -> tuple[list[list[dict]], float]:
        torch = self.torch
        enc = self.tok(prompts, return_tensors="pt", padding=True).to(self.model.device)
        t0 = time.time()
        with torch.inference_mode():
            out = self.model.generate(
                **enc, do_sample=True, temperature=1.0, top_p=0.95, top_k=0,
                repetition_penalty=1.0, max_new_tokens=cap, num_return_sequences=n)
        torch.cuda.synchronize()
        dt = time.time() - t0
        gen = out[:, enc["input_ids"].shape[1]:].tolist()
        res: list[list[dict]] = [[] for _ in prompts]
        for k, ids in enumerate(gen):
            ended = next((j for j, t in enumerate(ids) if t in self.eos), None)
            body = ids if ended is None else ids[:ended]
            res[k // n].append({
                "text": self.tok.decode(body, skip_special_tokens=True).strip(),
                "new_tokens": len(body),
                "hit_cap": ended is None,
            })
        return res, dt

    @modal.method()
    def humanize(self, drafts: list[str], n_samples: int = 2) -> dict:
        if self.err:
            raise RuntimeError(self.err)
        prompts = [_build_prompt(self.pf, d) for d in drafts]
        plen = [len(self.tok(p)["input_ids"]) for p in prompts]
        caps = [self._cap(d, pl) for d, pl in zip(drafts, plen)]
        results: list[dict | None] = [None] * len(drafts)
        calls = []
        # Batches share one max_new_tokens, so group by each draft's own cap: every sequence
        # is generated under exactly the limit USAGE.md gives for its draft.
        for cap in sorted(set(caps)):
            idx = [i for i, c in enumerate(caps) if c == cap]
            for b in range(0, len(idx), BATCH_PROMPTS):
                chunk = idx[b:b + BATCH_PROMPTS]
                outs, dt = self._generate([prompts[i] for i in chunk], cap, n_samples)
                calls.append({"cap": cap, "prompts": len(chunk), "sequences": len(chunk) * n_samples,
                              "latency_s": round(dt, 3)})
                for i, samples in zip(chunk, outs):
                    results[i] = {"samples": samples, "cap": cap, "prompt_tokens": plen[i],
                                  "batch_latency_s": round(dt, 3), "batch_size": len(chunk) * n_samples}
        return {"results": results, "calls": calls, "load_s": round(self.load_s, 1),
                "fingerprint": FINGERPRINT, "revision": REV,
                "gpu": self.torch.cuda.get_device_name(0)}

    @modal.method()
    def latency_probe(self, drafts: list[str]) -> list[dict]:
        """Batch size 1, one sample: the latency one live agent turn would see."""
        if self.err:
            raise RuntimeError(self.err)
        out = []
        for d in drafts:
            p = _build_prompt(self.pf, d)
            cap = self._cap(d, len(self.tok(p)["input_ids"]))
            res, dt = self._generate([p], cap, 1)
            out.append({"draft_chars": len(d), "new_tokens": res[0][0]["new_tokens"], "latency_s": round(dt, 3)})
        return out


@app.local_entrypoint()
def download():
    info = download_weights.remote()
    print(json.dumps(info, indent=1))


@app.local_entrypoint()
def main(inp: str, out: str, n_samples: int = 2, probe: int = 12):
    with open(inp, encoding="utf-8") as f:
        items = json.load(f)
    t0 = time.time()
    h = Humanizer()
    res = h.humanize.remote([it["draft"] for it in items], n_samples)
    probe_res = h.latency_probe.remote([it["draft"] for it in items[:probe]]) if probe else []
    wall = time.time() - t0
    for it, r in zip(items, res.pop("results")):
        it.update(r)
    with open(out, "w", encoding="utf-8") as f:
        json.dump({"meta": {**res, "n_samples": n_samples, "wall_s": round(wall, 1),
                            "latency_probe": probe_res}, "items": items}, f, indent=1, ensure_ascii=False)
    print(json.dumps({k: v for k, v in res.items()}, indent=1))
    print("probe", probe_res)
    print(f"wall {wall:.1f}s -> {out}")

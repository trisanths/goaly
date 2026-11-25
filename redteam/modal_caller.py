"""The red-team caller on Modal: Qwen3.8-27B abliterated (huihui-ai, Aug 2026), bf16, on one H200.

Why this model: it is the newest strong open model with an abliterated release that loads in
stock transformers without repository code. DeepSeek-V4-Flash abliterated (304B MoE) would be
stronger, but transformers 5.3 has no deepseek_v4 support and it needs four H200s; Llama 3.3
70B is two years older and weaker at reasoning than Qwen's 27B tier.

It is the same server as local_attacker_server.py (generation, LoRA training, adapter
loading), behind a bearer token, with weights and adapters on a Modal volume.

    modal run redteam/modal_caller.py::download      # once: 56 GB of weights into the volume
    modal deploy redteam/modal_caller.py             # prints the URL; set ATTACKER_URL to it
    modal app stop sop-caller                        # when done (it also scales to zero when idle)

CALLER_TOKEN must be set locally when deploying; the client sends the same value.
"""

import os
import subprocess

import modal

BASE = os.environ.get("CALLER_BASE", "huihui-ai/Huihui-Qwen3.8-27B-abliterated")
GPU = os.environ.get("CALLER_GPU", "H200")  # 56 GB of bf16 weights, room to batch and train

volume = modal.Volume.from_name("sop-caller", create_if_missing=True)
image = (
    # CUDA devel base: tilelang compiles its kernels with nvcc at runtime, and fla only uses
    # it (instead of the Triton kernel that is wrong on Hopper) when nvcc is present.
    modal.Image.from_registry("nvidia/cuda:12.8.1-devel-ubuntu24.04", add_python="3.12")
    .pip_install("torch==2.8.0", "transformers==5.3.0", "accelerate", "safetensors", "huggingface_hub",
                 "tokenizers", "flash-linear-attention", "tilelang")
    # fla: fast kernels for the linear-attention layers. tilelang: fla's backend for the backward
    # kernel that Triton < 3.7.1 computes wrongly on Hopper, and no torch release ships 3.7.1 yet.
    .env({"HF_HOME": "/vol/hf", "ADAPTER_ROOT": "/vol/adapters", "HF_HUB_OFFLINE": "0"})
    .add_local_file(os.path.join(os.path.dirname(__file__), "local_attacker_server.py"),
                    "/root/local_attacker_server.py")
)
app = modal.App("sop-caller")


@app.function(image=image, volumes={"/vol": volume}, timeout=3 * 3600, cpu=4)
def download(base: str = BASE) -> None:
    from huggingface_hub import snapshot_download
    # Safetensors and tokenizer only: no pickles, no repository code.
    snapshot_download(base, allow_patterns=["*.json", "*.safetensors", "*.txt", "*.jinja"])
    volume.commit()
    print("downloaded", base)


# One container only: the loaded adapter is state, and two copies would diverge.
@app.function(image=image, gpu=GPU, volumes={"/vol": volume}, timeout=24 * 3600, scaledown_window=600,
              max_containers=1, cpu=8, memory=96 * 1024,
              secrets=[modal.Secret.from_dict({"CALLER_TOKEN": os.environ.get("CALLER_TOKEN", "")})])
@modal.concurrent(max_inputs=128)
@modal.web_server(8901, startup_timeout=1800)
def serve() -> None:
    if not os.environ.get("CALLER_TOKEN"):
        raise RuntimeError("deploy with CALLER_TOKEN set")
    subprocess.Popen(["python", "/root/local_attacker_server.py", "--base", BASE, "--host", "0.0.0.0",
                      "--port", "8901", "--batch", "32", "--restore"],
                     env={**os.environ, "HF_HUB_OFFLINE": "1"})

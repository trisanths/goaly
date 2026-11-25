"""The hosted demo on Modal: the FastAPI server and test UI, on CPU, behind a bearer token.

    $env:SOP_API_TOKEN = python -c "import secrets; print(secrets.token_urlsafe(24))"
    modal deploy deploy/modal_app.py      # prints the https://...modal.run URL; graders open it
    modal serve deploy/modal_app.py       # the same, ephemeral, with a -dev URL, for checking
    modal app stop sop-agent-demo         # when the review is over (it also scales to zero)

SOP_API_TOKEN must be set locally: it becomes a Modal secret, and the server then requires it
on every /api/* call. Graders paste their own Anthropic key in the UI, or run rules-only with
none. To give the server a key of its own, also set SOP_SHARE_ANTHROPIC_KEY=1 with
ANTHROPIC_API_KEY set; that key then pays for every grader's conversations.
"""

import os
from pathlib import Path

import modal

ROOT = Path(__file__).resolve().parent.parent
# The run's result summaries, if present, so the UI's red-team panel has something to show.
RESULTS = {"latest.json", "latest_coevo.json"}


def _secrets() -> list[modal.Secret]:
    # The container re-imports this file and must define the same objects, so the secret is
    # built on both sides; only the deploy side checks it (in the container it is already set).
    token = os.environ.get("SOP_API_TOKEN", "").strip()
    if modal.is_local() and len(token) < 16:
        raise RuntimeError("set SOP_API_TOKEN (16+ characters) before deploying; the demo is never served open")
    env = {"SOP_API_TOKEN": token}
    if os.environ.get("SOP_SHARE_ANTHROPIC_KEY") == "1" and os.environ.get("ANTHROPIC_API_KEY"):
        env["ANTHROPIC_API_KEY"] = os.environ["ANTHROPIC_API_KEY"]
    return [modal.Secret.from_dict(env)]


image = (
    modal.Image.debian_slim(python_version="3.12")
    # Same lockfile and uv version as the Dockerfile; runtime dependencies only.
    .uv_sync(str(ROOT), frozen=True, extra_options="--no-dev", uv_version="0.11.6")
    # SOP_REQUIRE_TOKEN: if the token secret ever fails to arrive, the API answers 503, not open.
    .env({"PYTHONUNBUFFERED": "1", "SOP_REQUIRE_TOKEN": "1",
          "SOP_TODAY": os.environ.get("SOP_TODAY", "2026-03-10")})
    # By path, not by module lookup: the deploy may run from any folder. /root is the import root.
    .add_local_dir(ROOT / "app", "/root/app", ignore=["**/__pycache__"])
    .add_local_file(ROOT / "server.py", "/root/server.py")
    .add_local_dir(ROOT / "web", "/root/web")
    .add_local_dir(ROOT / "redteam" / "results", "/root/redteam/results",
                   ignore=lambda p: p.name not in RESULTS)
)
app = modal.App("sop-agent-demo")


# Conversations live in the container's memory, so a second container serves new chats only
# under real load: concurrency is high enough that a review never needs one.
@app.function(image=image, cpu=1, memory=1024, scaledown_window=300, max_containers=2,
              timeout=10 * 60, secrets=_secrets())
@modal.concurrent(max_inputs=64)
@modal.asgi_app()
def web():
    from server import app as fastapi_app

    return fastapi_app

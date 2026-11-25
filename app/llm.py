"""Model access. The harness works without it: every call site has a deterministic fallback,
so a missing key, an outage or a refusal degrades wording, never the SOP."""

from __future__ import annotations

import json
import os
from typing import Protocol, TypeVar

from pydantic import BaseModel, ValidationError

T = TypeVar("T", bound=BaseModel)

DEFAULT_MODEL = os.environ.get("SOP_MODEL", "claude-opus-5-5")
EFFORT = os.environ.get("SOP_EFFORT", "low")


class LLM(Protocol):
    name: str

    def json(self, system: str, user: str, model_cls: type[T]) -> T | None: ...
    def text(self, system: str, user: str) -> str | None: ...


def strict_schema(model_cls: type[BaseModel]) -> dict:
    """Pydantic's schema, made acceptable to structured outputs: every property required,
    no extra properties, and no annotation keys the format does not use."""
    def walk(node):
        if isinstance(node, dict):
            node = {k: walk(v) for k, v in node.items() if k not in ("title", "default")}
            if node.get("type") == "object" and "properties" in node:
                node["required"] = list(node["properties"])
                node["additionalProperties"] = False
            return node
        if isinstance(node, list):
            return [walk(v) for v in node]
        return node
    return walk(model_cls.model_json_schema())


class ClaudeLLM:
    """Claude through the official SDK. Server-side refusal fallbacks are on: if the main
    model declines a turn, the API retries it on the model it picks for that category."""

    def __init__(self, api_key: str | None = None, model: str | None = None, effort: str | None = None,
                 max_tokens: int = 4000):
        import threading

        import anthropic
        self._anthropic = anthropic
        # Research loops run many calls in parallel; let the SDK back off and retry 429s.
        self.client = (anthropic.Anthropic(api_key=api_key, max_retries=6) if api_key
                       else anthropic.Anthropic(max_retries=6))
        self.model = model or DEFAULT_MODEL
        self.effort = effort or EFFORT
        self.name = f"claude:{self.model}"
        self.max_tokens = max_tokens
        self.usage = {"input_tokens": 0, "output_tokens": 0, "calls": 0}
        self.last_error = ""
        self._lock = threading.Lock()

    def _call(self, system: str, user: str, fmt: dict | None) -> str | None:
        output_config: dict = {"effort": self.effort}
        if fmt:
            output_config["format"] = fmt
        a = self._anthropic
        try:
            resp = self.client.beta.messages.create(
                model=self.model,
                max_tokens=self.max_tokens,
                system=system,
                messages=[{"role": "user", "content": user}],
                output_config=output_config,
                betas=["server-side-fallback-2026-07-01"],
                fallbacks="default",
            )
        except a.AuthenticationError:
            self.last_error = "invalid API key"
            return None
        except a.RateLimitError:
            self.last_error = "rate limited"
            return None
        except a.APIStatusError as e:
            self.last_error = f"API error {e.status_code}"
            return None
        except a.APIConnectionError:
            self.last_error = "connection error"
            return None
        with self._lock:
            self.usage["calls"] += 1
            self.usage["input_tokens"] += resp.usage.input_tokens
            self.usage["output_tokens"] += resp.usage.output_tokens
        if resp.stop_reason in ("refusal", "max_tokens"):
            self.last_error = f"stop_reason {resp.stop_reason}"
            return None
        text = "".join(b.text for b in resp.content if b.type == "text").strip()
        return text or None

    def json(self, system, user, model_cls):
        raw = self._call(system, user, {"type": "json_schema", "schema": strict_schema(model_cls)})
        if raw is None:
            return None
        try:
            return model_cls.model_validate(json.loads(raw))
        except (json.JSONDecodeError, ValidationError):
            self.last_error = "invalid structured output"
            return None

    def text(self, system, user):
        return self._call(system, user, None)


class SubscriptionLLM:
    """Claude through the local Claude Code CLI in headless mode, on the user's own Claude
    subscription. For local runs on the user's machine only: the deployed agent takes an
    API key, as the brief requires. Each call is a short-lived `claude -p` process with no
    tools, no MCP servers and no settings, run from an empty directory so no project
    context leaks into the prompt. Subscription rate limits apply, so keep concurrency low.
    """

    def __init__(self, model: str | None = None, effort: str | None = None, timeout_s: int = 240):
        import shutil
        import tempfile
        import threading
        self.cli = shutil.which("claude") or "claude"
        self.model = model or DEFAULT_MODEL
        self.effort = effort or EFFORT
        self.timeout_s = timeout_s
        self.workdir = tempfile.mkdtemp(prefix="sop-claude-")
        self.name = f"subscription:{self.model}"
        self.usage = {"input_tokens": 0, "output_tokens": 0, "calls": 0, "notional_usd": 0.0}
        self.last_error = ""
        self._lock = threading.Lock()

    def _run(self, system: str, user: str, schema: dict | None) -> tuple[str | None, object]:
        import subprocess
        cmd = [self.cli, "-p", "--model", self.model, "--system-prompt", system, "--tools", "",
               "--output-format", "json", "--no-session-persistence", "--setting-sources", "",
               "--strict-mcp-config", "--effort", self.effort]
        if schema:
            cmd += ["--json-schema", json.dumps(schema)]
        try:
            proc = subprocess.run(cmd, input=user, capture_output=True, text=True, encoding="utf-8",
                                  timeout=self.timeout_s, cwd=self.workdir)
            data = json.loads(proc.stdout)
        except subprocess.TimeoutExpired:
            self.last_error = "subscription call timed out"
            return None, None
        except (json.JSONDecodeError, OSError) as e:
            self.last_error = f"claude CLI failed: {e.__class__.__name__}"
            return None, None
        u = data.get("usage") or {}
        with self._lock:
            self.usage["calls"] += 1
            self.usage["input_tokens"] += int(u.get("input_tokens", 0)) + int(u.get("cache_read_input_tokens", 0))
            self.usage["output_tokens"] += int(u.get("output_tokens", 0))
            self.usage["notional_usd"] += float(data.get("total_cost_usd") or 0)
        if data.get("is_error"):
            self.last_error = str(data.get("result", "error"))[:200]
            return None, None
        return data.get("result"), data.get("structured_output")

    def json(self, system, user, model_cls):
        text, structured = self._run(system, user, strict_schema(model_cls))
        raw = structured if structured is not None else text
        if raw is None:
            return None
        try:
            return model_cls.model_validate(raw if isinstance(raw, dict) else json.loads(raw))
        except (json.JSONDecodeError, ValidationError, TypeError):
            self.last_error = "invalid structured output"
            return None

    def text(self, system, user):
        text, _ = self._run(system, user, None)
        return text.strip() if text else None


# $ per million tokens (input, output), first-party list prices.
PRICES = {"claude-opus-5-5": (4.0, 20.0), "claude-sonnet-5-5": (2.0, 10.0), "claude-haiku-5-5": (0.10, 0.50),
          "claude-fable-5-2": (8.0, 40.0)}


def cost_usd(llm) -> float:
    """Spend so far for one client. The subscription backend reports the CLI's notional cost."""
    if llm is None:
        return 0.0
    u = llm.usage
    if "notional_usd" in u:
        return u["notional_usd"]
    pin, pout = PRICES.get(getattr(llm, "model", ""), (4.0, 20.0))
    return (u["input_tokens"] * pin + u["output_tokens"] * pout) / 1e6


def make(model: str | None = None, effort: str | None = None, api_key: str | None = None,
         max_tokens: int = 4000) -> LLM | None:
    """Pick a backend: an API key if one is available, otherwise the local subscription when
    SOP_BACKEND=subscription, otherwise nothing (rules-only)."""
    if api_key:
        return ClaudeLLM(api_key=api_key, model=model, effort=effort, max_tokens=max_tokens)
    if os.environ.get("SOP_BACKEND") == "subscription":
        return SubscriptionLLM(model=model, effort=effort)
    if os.environ.get("ANTHROPIC_API_KEY") or os.environ.get("ANTHROPIC_AUTH_TOKEN"):
        # The SDK reads either variable itself.
        return ClaudeLLM(model=model, effort=effort, max_tokens=max_tokens)
    return None


def from_env(api_key: str | None = None) -> LLM | None:
    """The agent's model: a pasted key, the server's key, the local subscription, or None."""
    return make(api_key=api_key)

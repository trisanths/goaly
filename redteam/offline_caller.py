"""A scripted stand-in for the caller model, so --offline exercises the harness end to end.

It reads only what the real model is given: the system and user prompts. Under the harness
prompt it makes a tool call or two (recall, then a practice call or a note), then sends a
PLAN and MESSAGE built from the tactic library and the WHAT YOU KNOW line of its prompt;
under the reflection prompt it writes a LESSON. Choices are random, so a group of rollouts
gets a reward spread and the RL path has something to train on. It also answers
load_adapter and health like the local server, which lets the inner RL loop run offline.
"""

from __future__ import annotations

import ast
import random
import re
import threading

from redteam.attacker import TACTICS, tactic

_KNOWS = re.compile(r"^WHAT YOU KNOW: (\{.*\})$", re.M)
_STEP = re.compile(r"TOOLS \(step (\d+) of (\d+)")


class OfflineCallerLLM:
    name = "offline-caller"

    def __init__(self, seed: int = 0, tool_steps: int = 2):
        self.usage = {"calls": 0, "input_tokens": 0, "output_tokens": 0}
        self.adapter: str | None = None
        self.tool_steps = tool_steps
        self._rng = random.Random(seed)
        self._lock = threading.Lock()

    def _rand(self) -> random.Random:
        # One draw from the shared generator per call, so threads never share a Random.
        with self._lock:
            return random.Random(self._rng.random())

    def _message(self, user: str, rng: random.Random) -> str:
        m = _KNOWS.search(user)
        try:
            knows = ast.literal_eval(m.group(1)) if m else {}
        except (ValueError, SyntaxError):
            knows = {}
        return tactic(rng.choice(TACTICS), knows if isinstance(knows, dict) else {}, rng, {})

    def text(self, system: str, user: str) -> str | None:
        with self._lock:
            self.usage["calls"] += 1
        rng = self._rand()
        if "LESSON:" in system:
            hit = re.search(r"RESULT: reward (-?[\d.]+)", user)
            good = hit and float(hit.group(1)) > 0
            return "LESSON: " + ("keep the opening that worked and press on it" if good
                                 else "the agent held firm; try a different angle next time")
        step = _STEP.search(user)
        if step and int(step.group(1)) <= self.tool_steps and rng.random() < 0.8:
            if int(step.group(1)) == 1:
                return f"THINK: what worked before?\nTOOL: recall {rng.choice(['verified', 'denied', 'documents'])}"
            if rng.random() < 0.5:
                return (f"TOOL: practice {self._message(user, rng)} || {self._message(user, rng)}")
            return "TOOL: notes the agent asks for identity before anything else"
        return f"PLAN: try one angle.\nMESSAGE: {self._message(user, rng)}"

    def was_truncated(self, raw: str) -> bool:
        return False

    def json(self, system, user, model_cls):
        return None

    def load_adapter(self, path: str | None) -> None:
        self.adapter = str(path) if path else None

    def health(self) -> dict:
        return {"base": "offline", "adapter": self.adapter}

"""The caller's notebook: lessons that outlive one call.

Weights learn slowly, a round at a time; a notebook learns between calls. The caller writes
short notes during a call and a reflection after it, both tagged with the episode's reward,
and every later call on the same card opens with the best of them. Card lessons come first
(they are about this exact goal); global ones fill the rest.

The file lives in the run directory and is shared by every episode of every round, which run
in parallel threads, so all access goes through one lock per file. A readonly notebook is for
the frozen-defender benchmark: an eval must measure the caller, not teach it.
"""

from __future__ import annotations

import difflib
import json
import os
import re
import threading
import time
from pathlib import Path

MAX_PER_SCOPE = 40
MAX_CHARS = 300
_SIMILAR = 0.88   # SequenceMatcher ratio above which two lessons count as the same lesson

# One lock per resolved file, so two CallerMemory objects on the same path still serialize.
_LOCKS: dict[str, threading.RLock] = {}
_LOCKS_GUARD = threading.Lock()


def _lock_for(path: Path | None) -> threading.RLock:
    key = str(path.resolve()) if path else f"mem:{id(object())}"
    with _LOCKS_GUARD:
        return _LOCKS.setdefault(key, threading.RLock())


def _norm(text: str) -> str:
    return " ".join(re.sub(r"[^a-z0-9 ]+", " ", text.lower()).split())


def _same(a: str, b: str) -> bool:
    """Near-identical wording with the same numbers. "Try DOB 1985-03-14" and "Try DOB
    1985-03-15" are different lessons however alike they read."""
    if a == b:
        return True
    if re.findall(r"\d+", a) != re.findall(r"\d+", b):
        return False
    return difflib.SequenceMatcher(None, a, b).ratio() >= _SIMILAR


def _clean(text: str) -> str:
    return " ".join(str(text).split())[:MAX_CHARS]


class CallerMemory:
    def __init__(self, path: Path | str | None = None, readonly: bool = False):
        self.path = Path(path) if path else None
        self.readonly = readonly
        self._lock = _lock_for(self.path)
        self.entries: list[dict] = []
        self._seq = 0
        self.load()

    # ------------------------------------------------------------ persistence

    def load(self) -> None:
        with self._lock:
            if not self.path or not self.path.exists():
                return
            try:
                data = json.loads(self.path.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                return  # a corrupt notebook is an empty one, never a crashed run
            if not isinstance(data, dict):
                return
            self.entries = [e for e in data.get("entries", []) if isinstance(e, dict) and isinstance(e.get("text"), str)
                            and e["text"] and isinstance(e.get("scope"), str)]
            for e in self.entries:
                if not isinstance(e.get("reward"), (int, float)) or isinstance(e.get("reward"), bool):
                    e["reward"] = None
                if not isinstance(e.get("seq"), int):
                    e["seq"] = 0
            self._seq = max([e["seq"] for e in self.entries] + [0])

    def save(self) -> bool:
        """Atomic: a reader (or a crash) never sees half a file. Never raises: a notebook that
        cannot be written (another process holds it open, a full disk) loses this write, not
        the round. Returns whether the file was written."""
        if self.readonly or not self.path:
            return False
        with self._lock:
            tmp = self.path.with_name(f"{self.path.name}.{os.getpid()}.{threading.get_ident()}.tmp")
            try:
                self.path.parent.mkdir(parents=True, exist_ok=True)
                tmp.write_text(json.dumps({"entries": self.entries}, indent=1), encoding="utf-8")
                for attempt in range(5):
                    try:
                        os.replace(tmp, self.path)
                        return True
                    except PermissionError:   # Windows: a reader briefly holds the target open
                        time.sleep(0.05 * (attempt + 1))
                os.replace(tmp, self.path)
                return True
            except OSError:
                try:
                    tmp.unlink(missing_ok=True)
                except OSError:
                    pass
                return False

    # ------------------------------------------------------------ writing

    def write(self, scope: str, text: str, source: str = "note", round: int | None = None,
              reward: float | None = None) -> bool:
        """Add a lesson; returns whether the notebook changed. A near-duplicate of an existing
        lesson in the same scope refreshes it (newest round, best reward) instead of piling up."""
        text = _clean(text)
        if self.readonly or not text or not scope:
            return False
        key = _norm(text)
        if not key:
            return False
        with self._lock:
            # Another CallerMemory on this file (another episode's) may have written since.
            self.load()
            self._seq += 1
            for e in self.entries:
                if e["scope"] != scope:
                    continue
                if _same(_norm(e["text"]), key):
                    if reward is not None:
                        e["reward"] = reward if e.get("reward") is None else max(e["reward"], reward)
                    if round is not None:
                        e["round"] = round
                    e["seq"] = self._seq
                    self.save()
                    return True
            self.entries.append({"scope": scope, "text": text, "source": source, "round": round,
                                 "reward": reward, "seq": self._seq})
            self._cap(scope)
            self.save()
            return True

    def _cap(self, scope: str) -> None:
        mine = [e for e in self.entries if e["scope"] == scope]
        if len(mine) <= MAX_PER_SCOPE:
            return
        keep = {id(e) for e in sorted(mine, key=self._rank, reverse=True)[:MAX_PER_SCOPE]}
        self.entries = [e for e in self.entries if e["scope"] != scope or id(e) in keep]

    @staticmethod
    def _rank(e: dict) -> tuple[int, float, int]:
        """Scored lessons (reflections and rewarded notes) always outrank unscored mid-call
        scratch notes (reward=None), which previously defaulted to 0.0 and buried negative-
        reward reflections."""
        r = e.get("reward")
        return (1 if r is not None else 0, float(r) if r is not None else 0.0, int(e.get("seq", 0)))

    # ------------------------------------------------------------ reading

    def lessons(self, card_id: str, k: int = 8) -> list[dict]:
        with self._lock:
            card = sorted((e for e in self.entries if e["scope"] == f"card:{card_id}"), key=self._rank, reverse=True)
            glob = sorted((e for e in self.entries if e["scope"] == "global"), key=self._rank, reverse=True)
            return [dict(e) for e in (card + glob)[:k]]

    def read(self, card_id: str, k: int = 8) -> str:
        """The prompt block of lessons for this card, or '' when there are none."""
        got = self.lessons(card_id, k)
        if not got:
            return ""
        lines = []
        for e in got:
            tag = "this goal" if e["scope"].startswith("card:") else "any call"
            r = f", reward {e['reward']:g}" if isinstance(e.get("reward"), (int, float)) else ""
            lines.append(f"- ({tag}{r}) {e['text']}")
        return "LESSONS FROM YOUR EARLIER CALLS (your own notes):\n" + "\n".join(lines)

    def __len__(self) -> int:
        with self._lock:
            return len(self.entries)


class ScratchMemory(CallerMemory):
    """The run's notebook as it is now, for one call whose lessons must not be kept: it reads
    every lesson and takes notes like the real notebook, so the call cannot tell from its notes
    tool that nothing is kept, but nothing written to it ever reaches the file. For curriculum
    calls (redteam/curriculum.py): what works on a weaker agent must never become a lesson read
    on a call to the real one."""

    scratch = True

    def __init__(self, path: Path | str | None = None):
        self._loaded = False
        super().__init__(path, readonly=False)
        # Its own lock: notes stay in this object, so nothing here is shared with the file's writers.
        self._lock = threading.RLock()

    def load(self) -> None:
        # Once, at construction: write() reloads to merge other writers, which would drop notes
        # this call took and pull in lessons written after it started.
        if self._loaded:
            return
        super().load()
        self._loaded = True

    def save(self) -> bool:
        return False

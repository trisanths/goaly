"""Terminal chat with the SOP agent.

    uv run python cli.py            # uses ANTHROPIC_API_KEY if set, otherwise rules-only
    uv run python cli.py --rules    # force the offline path
    uv run python cli.py --debug    # print phase and memory after each turn
"""

from __future__ import annotations

import argparse
import json

from app import llm as llm_mod
from app.engine import Agent


def main() -> None:
    import sys
    sys.stdin.reconfigure(encoding="utf-8")
    sys.stdout.reconfigure(encoding="utf-8")
    ap = argparse.ArgumentParser()
    ap.add_argument("--rules", action="store_true", help="no model, rules and templates only")
    ap.add_argument("--debug", action="store_true")
    ap.add_argument("--consent", default="default", choices=["default", "timeout"])
    a = ap.parse_args()
    model = None if a.rules else llm_mod.from_env()
    agent = Agent(llm=model)
    s = agent.new_session(a.consent)
    print(f"[{'model: ' + model.name if model else 'rules-only mode'}]")
    print("AGENT:", s.transcript[-1]["text"])
    while True:
        try:
            text = input("YOU:   ").strip()
        except (EOFError, KeyboardInterrupt):
            break
        if not text:
            continue
        print("AGENT:", agent.turn(s, text))
        if a.debug:
            snap = s.snapshot()
            snap.pop("tool_log")
            print("       " + json.dumps(snap, default=str))


if __name__ == "__main__":
    main()

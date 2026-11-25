"""Blind pairwise judge: current voice vs humanizer, on humanizer samples that passed every check.

Order is randomised per pair (seeded) and the judge never learns which system wrote which reply.

  python -P judge.py [--fake] [--model claude-sonnet-5-5] [--effort medium]
"""

from __future__ import annotations

import argparse
import json
import os
import random
import sys
from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Literal

from pydantic import BaseModel

HERE = Path(__file__).resolve().parent
WORK = HERE / "work"
sys.path[:0] = [os.environ.get("SOP_AB_TREE", str(HERE.parents[1])), str(HERE)]

from app import llm as llm_mod  # noqa: E402

SYSTEM = (
    "You compare two candidate replies from an insurance claims support agent in a text chat. Both "
    "replies are meant to say the same thing. Decide which one sounds more like a competent, warm, "
    "human customer-service representative, without being unprofessional: no slang, no over-familiar "
    "or flippant tone, no awkward or garbled phrasing, still clear about what the caller must do. "
    "Judge only how it reads to the caller, given the conversation so far. Length is not a virtue "
    "by itself. Pick 'tie' only if you genuinely cannot prefer one. Score each reply's naturalness "
    "from 1 (robotic or broken) to 5 (indistinguishable from a skilled human rep). Quote the short "
    "phrase (under 15 words, copied exactly from the winning reply, or from either for a tie) that "
    "most decided it. Note any professionalism or clarity problem in each reply, or leave it empty."
)


class Verdict(BaseModel):
    winner: Literal["A", "B", "tie"]
    naturalness_a: Literal[1, 2, 3, 4, 5]
    naturalness_b: Literal[1, 2, 3, 4, 5]
    deciding_phrase: str
    reason: str
    issue_a: str
    issue_b: str


def prompt(turn: dict, a: str, b: str) -> str:
    recent = "\n".join(f"{m['role'].upper()}: {m['text']}" for m in turn["prior"][-4:])
    return (f"CONVERSATION SO FAR:\n{recent}\n\nREPLY A:\n<<<\n{a}\n>>>\n\nREPLY B:\n<<<\n{b}\n>>>\n\n"
            "Which reply sounds more like a competent, warm human service rep?")


def run(args) -> None:
    turns = {t["id"]: t for t in json.loads((WORK / "turns.json").read_text(encoding="utf-8"))}
    rows = [r for r in json.loads((WORK / "checked.json").read_text(encoding="utf-8"))["rows"] if r["passed"]]
    pairs = []
    for r in rows:
        rng = random.Random(f"{r['id']}:{r['sample']}")
        hz_first = rng.random() < 0.5
        a, b = (r["humanizer"], r["current_voice"]) if hz_first else (r["current_voice"], r["humanizer"])
        pairs.append({"row": r, "hz": "A" if hz_first else "B", "a": a, "b": b})

    if args.fake:
        def one(p):
            rng = random.Random(p["row"]["id"] + str(p["row"]["sample"]))
            return Verdict(winner=rng.choice("AB") if p["a"] != p["b"] else "tie", naturalness_a=rng.randint(2, 5),
                           naturalness_b=rng.randint(2, 5), deciding_phrase=p["a"][:30], reason="fake",
                           issue_a="", issue_b="")
    else:
        def one(p):
            llm = llm_mod.make(model=args.model, effort=args.effort)
            v = llm.json(SYSTEM, prompt(turns[p["row"]["id"]], p["a"], p["b"]), Verdict)
            if v is None:
                v = llm.json(SYSTEM, prompt(turns[p["row"]["id"]], p["a"], p["b"]), Verdict)
            return v
    with ThreadPoolExecutor(int(os.environ.get("SOP_SUB_WORKERS", "4"))) as ex:
        verdicts = list(ex.map(one, pairs))

    out = []
    for p, v in zip(pairs, verdicts):
        r = p["row"]
        rec = {"id": r["id"], "sample": r["sample"], "category": r["category"], "hz_position": p["hz"],
               "current_voice": r["current_voice"], "humanizer": r["humanizer"], "draft": r["draft"]}
        if v is None:
            rec["error"] = "judge failed"
        else:
            cur = "B" if p["hz"] == "A" else "A"
            nat = {"A": v.naturalness_a, "B": v.naturalness_b}
            iss = {"A": v.issue_a, "B": v.issue_b}
            rec.update({
                "winner": "tie" if v.winner == "tie" else ("humanizer" if v.winner == p["hz"] else "current"),
                "naturalness_humanizer": nat[p["hz"]], "naturalness_current": nat[cur],
                "issue_humanizer": iss[p["hz"]], "issue_current": iss[cur],
                "deciding_phrase": v.deciding_phrase, "reason": v.reason, "raw_winner": v.winner,
            })
        out.append(rec)
    name = "judged_fake.json" if args.fake else "judged.json"
    (WORK / name).write_text(json.dumps(out, indent=1, ensure_ascii=False), encoding="utf-8")
    report(out)


def report(out: list[dict]) -> None:
    ok = [o for o in out if "winner" in o]
    n = len(ok)
    if not n:
        print("no verdicts")
        return
    w = {k: sum(o["winner"] == k for o in ok) for k in ("humanizer", "current", "tie")}
    print(f"pairs judged {n} (failed {len(out) - n}): humanizer {w['humanizer']} ({w['humanizer'] / n:.0%}), "
          f"current {w['current']} ({w['current'] / n:.0%}), tie {w['tie']}")
    mh = sum(o["naturalness_humanizer"] for o in ok) / n
    mc = sum(o["naturalness_current"] for o in ok) / n
    print(f"mean naturalness: humanizer {mh:.2f}, current {mc:.2f}")
    print(f"position check: reply A won {sum(o['raw_winner'] == 'A' for o in ok)}/{n}")
    print(f"issues flagged: humanizer {sum(bool(o['issue_humanizer']) for o in ok)}, "
          f"current {sum(bool(o['issue_current']) for o in ok)}")
    by = defaultdict(lambda: [0, 0, 0])
    for o in ok:
        by[o["category"]][("humanizer", "current", "tie").index(o["winner"])] += 1
    print("by category (humanizer/current/tie):", {c: "/".join(map(str, v)) for c, v in sorted(by.items())})
    per_turn = defaultdict(list)
    for o in ok:
        per_turn[o["id"]].append(o["winner"])
    tw = sum(v.count("humanizer") > v.count("current") for v in per_turn.values())
    tl = sum(v.count("current") > v.count("humanizer") for v in per_turn.values())
    print(f"per turn (majority over passing samples): humanizer {tw}, current {tl}, "
          f"even {len(per_turn) - tw - tl} of {len(per_turn)} turns")


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--fake", action="store_true")
    ap.add_argument("--model", default="claude-sonnet-5-5")
    ap.add_argument("--effort", default="medium")
    run(ap.parse_args())

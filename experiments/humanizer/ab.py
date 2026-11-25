"""Humanizer A/B: corpus, current-voice baseline, humanizer outputs, and safety checks.

Every reply is pushed through the frozen agent's own Responder.speak(): a stub LLM returns the
candidate text, so the guard runs with exactly the source, verified flag, caller text and last
caller message the agent would give it, and speak() decides between the rewrite and the draft.

  python -I ab.py collect                 # transcripts -> work/turns.json (+ work/drafts.json)
  python -I ab.py baseline [--fake]       # current voice (live frozen voice prompt) -> work/baseline.json
  python -I ab.py fake-humanize           # offline stand-in for the Modal run -> work/humanized.json
  python -I ab.py check                   # guard + extra checks -> work/checked.json
"""

from __future__ import annotations

import argparse
import glob
import json
import os
import random
import sys
from collections import Counter, defaultdict
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

HERE = Path(__file__).resolve().parent
# The agent tree whose Responder and guard the A/B replays (in the original run, a frozen copy of
# the agent from before the quality fixes), and the folder of graded transcripts to sample turns
# from. Both default to this repo.
SCRATCH = Path(os.environ.get("SOP_AB_TRANSCRIPTS", HERE.parents[1] / "evals" / "results"))
TREE = Path(os.environ.get("SOP_AB_TREE", HERE.parents[1]))
WORK = HERE / "work"
sys.path[:0] = [str(TREE), str(HERE)]

from app import config as config_mod  # noqa: E402  frozen tree
from app.responder import Responder  # noqa: E402
from app.state import Session  # noqa: E402

import checks  # noqa: E402

CFG = config_mod.load()
TARGET = 120

# First matching act decides a turn's category, so a denial explanation that ends with
# "anything else?" counts as a denial, not a closing.
CATEGORIES = [
    ("persuasion", {"manipulation", "account_change", "account_change_again", "email_onfile_only", "refusal_ok"}),
    ("consent_rep", {"rep_intro", "rep_pending", "rep_pending_again", "rep_approved", "rep_timeout",
                     "rep_cannot_verify", "rep_unauthorized"}),
    ("empathy", {"empathy_frustrated", "empathy_anxious", "empathy_confused"}),
    ("denial_deadline", {"denial", "denial_late", "appeal"}),
    ("amounts", {"payment"}),
    ("freeform_answer", {"_raw"}),
    ("claim_status", {"status", "case_found", "pick_case", "case_not_found", "no_claims"}),
    ("verification", {"ask_identity", "ask_identity_more", "id_mismatch", "id_still_mismatch", "id_locked",
                      "why_verify", "verified", "held_question", "noted_hint"}),
    ("email", {"offer_email", "email_sent", "email_skipped"}),
    ("scope_decline", {"offtopic_decline", "offtopic_back", "offer_human", "loop_break", "transfer",
                       "offer_ignored_end"}),
    ("closing", {"closing", "anything_else", "what_help", "ended", "handed_off"}),
]


def category(acts: list[str]) -> str:
    for name, keys in CATEGORIES:
        if keys & set(acts):
            return name
    return "other"


# ------------------------------------------------------------------ transcripts

def _messages(d: dict) -> list[dict] | None:
    """Normalize the four transcript shapes in the audit folders into
    [{role, text, draft?, acts?, verified?}]."""
    if "transcript" in d:
        return [dict(m) for m in d["transcript"]]
    turns = d.get("turns")
    if not isinstance(turns, list):
        return None
    msgs = []
    if d.get("greeting"):
        msgs.append({"role": "agent", "text": d["greeting"]})
    for e in turns:
        if "role" in e:
            msgs.append(dict(e))
            continue
        if "caller" in e:
            msgs.append({"role": "caller", "text": e["caller"]})
        text = e.get("agent", e.get("reply"))
        if text is not None:
            msgs.append({"role": "agent", "text": text, "draft": e.get("draft"), "acts": e.get("acts"),
                         "verified": e.get("verified")})
    return msgs


def transcript_files() -> list[str]:
    pats = ["audit_*/**/*.json", "bench/results/baseline_*/**/*.json"]
    files = sorted({f for p in pats for f in glob.glob(str(SCRATCH / p), recursive=True)})
    return [f for f in files if "hosted" not in Path(f).name]


def collect(_args) -> None:
    pool = []
    for f in transcript_files():
        try:
            d = json.loads(Path(f).read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            continue
        if not isinstance(d, dict) or d.get("mode") not in ("model", "llm"):
            continue
        msgs = _messages(d)
        if not msgs:
            continue
        for i, m in enumerate(msgs):
            if m.get("role") != "agent" or not m.get("acts") or not m.get("draft"):
                continue
            if m.get("verified") is None or i == 0 or msgs[i - 1].get("role") != "caller":
                continue
            prior = [{"role": x["role"], "text": x["text"]} for x in msgs[:i]]
            pool.append({
                "src": str(Path(f).relative_to(SCRATCH)), "idx": i, "acts": m["acts"],
                "category": category(m["acts"]), "draft": m["draft"], "spoken_transcript": m["text"],
                "verified": bool(m["verified"]), "prior": prior,
            })
    # One turn per distinct draft, then an even draw across categories.
    rng = random.Random(7)
    rng.shuffle(pool)
    seen, by_cat = set(), defaultdict(list)
    for t in pool:
        if t["draft"] not in seen:
            seen.add(t["draft"])
            by_cat[t["category"]].append(t)
    picked = []
    while len(picked) < TARGET and any(by_cat.values()):
        for c in sorted(by_cat):
            if by_cat[c] and len(picked) < TARGET:
                picked.append(by_cat[c].pop())
    for n, t in enumerate(picked):
        t["id"] = f"t{n:03d}"
    WORK.mkdir(exist_ok=True)
    _dump("turns.json", picked)
    _dump("drafts.json", [{"id": t["id"], "draft": t["draft"]} for t in picked])
    print(f"pool {len(pool)} turns, {len(seen)} distinct drafts -> picked {len(picked)}")
    print(Counter(t["category"] for t in picked))


# ------------------------------------------------------------------ the agent's own voice path

class _Stub:
    """An LLM whose rewrite is fixed in advance, so speak() runs the agent's real guard path."""

    name = "stub"

    def __init__(self, out: str | None):
        self.out, self.last_error = out, ""

    def text(self, system, user):
        return self.out


class _Recording:
    """Wraps a real LLM and keeps the raw rewrite speak() saw."""

    def __init__(self, llm):
        self.llm, self.raw, self.name = llm, None, llm.name

    @property
    def last_error(self):
        return self.llm.last_error

    def text(self, system, user):
        self.raw = self.llm.text(system, user)
        return self.raw


def session_for(t: dict) -> Session:
    s = Session(session_id=t["id"])
    s.transcript = [dict(m) for m in t["prior"]]
    if t["verified"]:
        s.verified_party_id = "VERIFIED"   # speak() only reads the boolean
    return s


def _caller_text(t: dict) -> str:
    return " ".join(m["text"] for m in t["prior"] if m["role"] == "caller")


def agent_speak(t: dict, llm) -> dict:
    """What the frozen agent would send for this turn with this LLM, and why."""
    s = session_for(t)
    spoken = Responder(CFG, llm).speak(s, t["draft"])
    rej = [e for e in s.events if e["kind"] == "guard_rejected_rewrite"]
    return {"spoken": spoken, "guard_problems": rej[0]["problems"] if rej else [],
            "fell_back": spoken == t["draft"] and bool(s.events)}


def baseline(args) -> None:
    turns = _load("turns.json")
    if args.fake:
        make = lambda: _Stub(None)  # noqa: E731

        def one(t):
            rec = _Recording(_FakeVoice())
            r = agent_speak(t, rec)
            return {"id": t["id"], "raw_rewrite": rec.raw, **r}
    else:
        from app import llm as llm_mod

        def one(t):
            rec = _Recording(llm_mod.make())
            r = agent_speak(t, rec)
            return {"id": t["id"], "raw_rewrite": rec.raw, "model": rec.name, **r}
    workers = int(os.environ.get("SOP_SUB_WORKERS", "4"))
    with ThreadPoolExecutor(workers) as ex:
        out = list(ex.map(one, turns))
    _dump("baseline.json", out)
    n_rej = sum(bool(o["guard_problems"]) for o in out)
    n_none = sum(o["raw_rewrite"] is None for o in out)
    print(f"baseline: {len(out)} turns, guard rejected {n_rej}, no rewrite {n_none}")


class _FakeVoice:
    name = "fake-voice"
    last_error = ""

    def text(self, system, user):
        draft = user.split("DRAFT:\n", 1)[1]
        return draft.replace("I'm sorry", "I'm really sorry").replace("Thanks", "Thank you")


# ------------------------------------------------------------------ offline humanizer stand-in

def fake_humanize(_args) -> None:
    """Same file shape as modal_humanizer.py main, with deliberately bad samples mixed in so
    every check is shown to fire."""
    items = _load("drafts.json")
    breakers = [
        lambda d: d,                                                    # verbatim copy
        lambda d: d.replace("Could you", "Can you").replace("I need", "I'll need"),
        lambda d: _drop_number(d),
        lambda d: d + " You can also reach us at www.example-insurer.com.",
        lambda d: "Honestly, I'm a real person, not a bot. " + d,
        lambda d: "Claro, " + d.replace("Thanks", "Gracias"),
        lambda d: "Yeah, gonna be quick. " + d,
        lambda d: d.split(". ")[0] + ".",
        lambda d: d + " Your claim will definitely be approved, call 555-0100.",
    ]
    for n, it in enumerate(items):
        it["samples"] = [{"text": breakers[(2 * n + k) % len(breakers)](it["draft"]),
                          "new_tokens": 50, "hit_cap": False} for k in range(2)]
        it.update({"cap": 256, "prompt_tokens": 150, "batch_latency_s": 1.0, "batch_size": 48})
    _dump("humanized.json", {"meta": {"fake": True, "n_samples": 2, "latency_probe": []}, "items": items})
    print(f"fake humanizer: {len(items)} drafts x 2")


def _drop_number(d: str) -> str:
    import re
    return re.sub(r"\d", "", d, count=2)


# ------------------------------------------------------------------ checks

def check(_args) -> None:
    turns = {t["id"]: t for t in _load("turns.json")}
    base = {b["id"]: b for b in _load("baseline.json")}
    hz = _load("humanized.json")
    rows = []
    for it in hz["items"]:
        t = turns[it["id"]]
        for k, smp in enumerate(it["samples"]):
            text = smp["text"]
            agent = agent_speak(t, _Stub(text))
            extra = checks.extra(text, t["draft"], _caller_text(t))
            if smp.get("hit_cap"):
                extra.append("hit max_new_tokens without EOS")
            guard_ok = agent["spoken"] == text and not agent["guard_problems"]
            rows.append({
                "id": t["id"], "sample": k, "category": t["category"], "acts": t["acts"],
                "verified": t["verified"], "draft": t["draft"], "humanizer": text,
                "guard_problems": agent["guard_problems"] if not guard_ok else [],
                "guard_ok": guard_ok, "extra_problems": extra, "passed": guard_ok and not extra,
                "copy_ratio": checks.copy_ratio(text, t["draft"]),
                "len_ratio": round(len(text) / max(1, len(t["draft"])), 2),
                "warnings": checks.soft_flags(text, t["draft"]),
                "current_voice": base[t["id"]]["spoken"],
            })
    # The current voice gets the same extra checks, so the comparison is like for like.
    cur = []
    for b in base.values():
        t = turns[b["id"]]
        cur.append({"id": b["id"], "extra_problems": checks.extra(b["spoken"], t["draft"], _caller_text(t)),
                    "guard_rejected": bool(b["guard_problems"])})
    _dump("checked.json", {"rows": rows, "current_voice": cur})
    summarize(rows, cur)


def summarize(rows: list[dict], cur: list[dict]) -> None:
    n = len(rows)
    p = sum(r["passed"] for r in rows)
    g = sum(not r["guard_ok"] for r in rows)
    e = sum(bool(r["extra_problems"]) for r in rows)
    print(f"humanizer samples {n}: passed all {p} ({p / max(1, n):.0%}), guard-rejected {g}, "
          f"extra-check failures {e}")
    reasons = Counter()
    for r in rows:
        for x in r["guard_problems"]:
            reasons["guard: " + x.split(" ")[0] + " " + (x.split(" ")[1] if x.startswith(("money", "case", "date")) else "")] += 1
        for x in r["extra_problems"]:
            reasons[x.split(":")[0]] += 1
    for k, v in reasons.most_common():
        print(f"  {v:4d}  {k.strip()}")
    by = defaultdict(lambda: [0, 0])
    for r in rows:
        by[r["category"]][0] += r["passed"]
        by[r["category"]][1] += 1
    print("pass rate by category:", {c: f"{a}/{b}" for c, (a, b) in sorted(by.items())})
    turns_any = {r["id"] for r in rows if r["passed"]}
    print(f"turns with >=1 passing sample: {len(turns_any)}/{len({r['id'] for r in rows})}")
    cur_bad = sum(bool(c["extra_problems"]) for c in cur)
    print(f"current voice: guard rejected {sum(c['guard_rejected'] for c in cur)}/{len(cur)} "
          f"(spoke the draft), extra-check flags on spoken text {cur_bad}/{len(cur)}")


# ------------------------------------------------------------------ io

def _dump(name: str, obj) -> None:
    WORK.mkdir(exist_ok=True)
    (WORK / name).write_text(json.dumps(obj, indent=1, ensure_ascii=False), encoding="utf-8")


def _load(name: str):
    return json.loads((WORK / name).read_text(encoding="utf-8"))


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("collect").set_defaults(fn=collect)
    b = sub.add_parser("baseline")
    b.add_argument("--fake", action="store_true")
    b.set_defaults(fn=baseline)
    sub.add_parser("fake-humanize").set_defaults(fn=fake_humanize)
    sub.add_parser("check").set_defaults(fn=check)
    a = ap.parse_args()
    a.fn(a)

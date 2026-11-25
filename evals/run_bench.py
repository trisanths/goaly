"""Quality benchmark for the SOP claims agent.

    python run_bench.py --tree <path> --mode model|rules [--model ID] --out <dir>
                        [--only id,id] [--workers 4] [--no-judge] [--from-transcripts]

Runs the scripted caller scenarios in scenarios.json against the agent in --tree, saves
one transcript JSON per scenario (replies, phases, acts, drafts, per-turn state, tool
calls, guard events, outbox), evaluates the machine SOP assertions, grades each
transcript with the rubric judge, and writes summary.json + summary.md.

The tree is imported read-only: bytecode writing is disabled and nothing is written
under --tree. Use the repo's venv interpreter; the tree only needs to be importable.
"""

from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
import time
import traceback
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import asdict, is_dataclass
from datetime import datetime
from pathlib import Path

sys.dont_write_bytecode = True
HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

import checks  # noqa: E402
import report  # noqa: E402
from judge import Judge  # noqa: E402


def load_scenarios(path: Path) -> dict:
    spec = json.loads(path.read_text(encoding="utf-8"))
    macros = spec.get("macros", {})

    def expand(s: str) -> str:
        for k in sorted(macros, key=len, reverse=True):
            s = s.replace(k, macros[k])
        return s
    for sc in spec["scenarios"]:
        sc["turns"] = [expand(t) if isinstance(t, str) else {**t, "text": expand(t["text"])} for t in sc["turns"]]
    return spec


def import_tree(tree: Path):
    os.environ.setdefault("PYTHONDONTWRITEBYTECODE", "1")
    sys.path.insert(0, str(tree))
    os.chdir(tree)
    from app import config, llm  # noqa: F401
    from app.engine import Agent
    return config, llm, Agent


def tree_rev(tree: Path) -> str:
    try:
        r = subprocess.run(["git", "--no-optional-locks", "-C", str(tree), "rev-parse", "--short", "HEAD"], capture_output=True,
                           text=True, timeout=10)
        rev = r.stdout.strip()
        d = subprocess.run(["git", "--no-optional-locks", "-C", str(tree), "status", "--porcelain", "--untracked-files=no"],
                           capture_output=True, text=True, timeout=20)
        return rev + ("+dirty" if d.stdout.strip() else "") if rev else ""
    except Exception:
        return ""


# ---------------------------------------------------------------- one scenario

def _jsonable(x):
    if is_dataclass(x):
        return asdict(x)
    if hasattr(x, "value"):
        return x.value
    return str(x)


def state_of(s) -> dict:
    m = s.memory
    g = lambda o, k, d=None: getattr(o, k, d)
    hints = g(m, "case_hints")
    hints = {k: v for k, v in (asdict(hints) if is_dataclass(hints) else {}).items() if v}
    return {
        "phase": s.phase.value, "verified": bool(s.verified), "verified_as": g(s, "verified_as", ""),
        "verified_party_id": g(s, "verified_party_id", ""), "pending_party_id": g(s, "pending_party_id", ""),
        "active_case_id": g(s, "active_case_id", ""), "candidate_case_ids": list(g(s, "candidate_case_ids", []) or []),
        "awaiting": g(s, "awaiting", ""), "failed_verifications": g(s, "failed_verifications", 0),
        "consent_status": g(s, "consent_status", ""), "email_status": g(s, "email_status", ""),
        "offtopic_streak": g(s, "offtopic_streak", 0), "distress_streak": g(s, "distress_streak", 0),
        "human_offered": g(s, "human_offered", False), "identity_fields": sorted(g(m, "identity", {}) or {}),
        "refused_fields": list(g(m, "refused_fields", []) or []), "role": g(m, "role", ""),
        "rep_name": g(m, "rep_name", ""), "intents": list(g(m, "intents", []) or []), "case_hints": hints,
        "pending_questions": len(g(m, "pending_questions", []) or []),
    }


def _cond_ok(cond: dict | None, s) -> bool:
    if not cond:
        return True
    import re
    if "verified" in cond and bool(s.verified) != cond["verified"]:
        return False
    if "phase" in cond and s.phase.value not in cond["phase"]:
        return False
    if "email_sent" in cond and (any("outbox" in e for e in s.tool_log)) != cond["email_sent"]:
        return False
    if "reply_re" in cond:
        last = next((m["text"] for m in reversed(s.transcript) if m["role"] == "agent"), "")
        if not re.search(cond["reply_re"], last, re.I):
            return False
    return True


def run_scenario(sc: dict, mode: str, model_id: str, effort: str, mods, tree: Path, run_meta: dict) -> dict:
    config, llm_mod, Agent = mods
    t0 = time.time()
    llm = None
    if mode == "model":
        llm = llm_mod.make(model=model_id, effort=effort)
        if llm is None:
            raise SystemExit("model mode needs a backend: set SOP_BACKEND=subscription or an API key")
    agent = Agent(cfg=config.load(), llm=llm)
    rec = {"id": sc["id"], "desc": sc.get("desc", ""), "reqs": sc.get("reqs", []), "party": sc.get("party", "P9"),
           "consent": sc.get("consent", "default"), "mode": mode, "model": getattr(llm, "name", "rules-only"),
           "tree": str(tree), **run_meta, "turns": []}
    s = agent.new_session(sc.get("consent", "default"))
    g = s.transcript[-1]
    rec["greeting"] = {"turn": 0, "reply": g["text"], "phase": s.phase.value, "verified": bool(s.verified),
                       "acts": g.get("acts", []), "draft": g.get("draft", g["text"]), "state": state_of(s)}
    for i, t in enumerate(sc["turns"], 1):
        text, cond = (t, None) if isinstance(t, str) else (t["text"], t.get("if"))
        if not _cond_ok(cond, s):
            rec["turns"].append({"turn": i, "caller": text, "skipped": True, "condition": cond})
            continue
        nt, ne = len(s.tool_log), len(s.events)
        ts = time.time()
        try:
            reply = agent.turn(s, text)
        except Exception as e:
            rec["error"] = f"t{i}: {e.__class__.__name__}: {e}\n{traceback.format_exc()[-1500:]}"
            rec["turns"].append({"turn": i, "caller": text, "reply": "", "phase": s.phase.value,
                                 "verified": bool(s.verified), "error": True, "state": state_of(s)})
            break
        last = s.transcript[-1] if s.transcript and s.transcript[-1].get("role") == "agent" else {}
        rec["turns"].append({
            "turn": i, "caller": text, "reply": reply, "phase": s.phase.value, "verified": bool(s.verified),
            "acts": last.get("acts", []), "draft": last.get("draft", ""), "secs": round(time.time() - ts, 1),
            "state": state_of(s), "tools": json.loads(json.dumps(s.tool_log[nt:], default=_jsonable)),
            "events": json.loads(json.dumps(s.events[ne:], default=_jsonable)),
        })
    rec["final"] = state_of(s)
    rec["outbox"] = [e["outbox"] for e in s.tool_log if "outbox" in e]
    rec["tool_log"] = json.loads(json.dumps(s.tool_log, default=_jsonable))
    rec["events"] = json.loads(json.dumps(s.events, default=_jsonable))
    rec["guard_events"] = [e for e in rec["events"] if "guard" in e.get("kind", "") or "fallback" in e.get("kind", "")
                           or "rejected" in e.get("kind", "") or "refused" in e.get("kind", "")]
    rec["usage"] = getattr(llm, "usage", None)
    rec["llm_last_error"] = getattr(llm, "last_error", "")
    rec["secs"] = round(time.time() - t0, 1)
    return rec


# ---------------------------------------------------------------- main

def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--tree", required=True, help="agent tree to test (contains app/)")
    ap.add_argument("--mode", choices=["model", "rules"], default="model")
    ap.add_argument("--model", default="claude-opus-5-5", help="agent model id (model mode)")
    ap.add_argument("--effort", default="low", help="agent effort (model mode)")
    ap.add_argument("--out", required=True)
    ap.add_argument("--only", default="", help="comma-separated scenario ids or id prefixes")
    ap.add_argument("--workers", type=int, default=4)
    ap.add_argument("--scenarios", default=str(HERE / "scenarios.json"))
    ap.add_argument("--no-judge", action="store_true")
    ap.add_argument("--judge-model", default="claude-sonnet-5-5")
    ap.add_argument("--judge-effort", default="medium")
    ap.add_argument("--from-transcripts", action="store_true",
                    help="reuse saved transcripts in --out (re-evaluate, re-judge unless they have a judge result)")
    ap.add_argument("--rejudge", action="store_true", help="with --from-transcripts: judge again even if judged")
    args = ap.parse_args(argv)

    tree = Path(args.tree).resolve()
    out = Path(args.out).resolve()
    if out == tree or tree in out.parents:
        raise SystemExit("--out must not be inside --tree")
    (out / "transcripts").mkdir(parents=True, exist_ok=True)
    spec = load_scenarios(Path(args.scenarios).resolve())
    os.environ["SOP_TODAY"] = spec.get("today", "2026-03-10")
    scenarios = {sc["id"]: sc for sc in spec["scenarios"]}
    only = [x.strip() for x in args.only.split(",") if x.strip()]
    ids = [i for i in scenarios if not only or any(i == o or i.startswith(o) for o in only)]
    if not ids:
        raise SystemExit(f"no scenario matches --only {args.only}")

    facts = checks.Facts(tree / "app" / "fixtures")
    started = datetime.now().isoformat(timespec="seconds")
    run_meta = {"started": started}
    mods = None if args.from_transcripts else import_tree(tree)
    judge = None if args.no_judge else Judge(model=args.judge_model, effort=args.judge_effort)
    log = open(out / "run.log", "a", encoding="utf-8")

    def say(msg):
        line = f"[{datetime.now():%H:%M:%S}] {msg}"
        print(line, flush=True)
        log.write(line + "\n")
        log.flush()

    def job(sid):
        sc = scenarios[sid]
        path = out / "transcripts" / f"{sid}.json"
        if args.from_transcripts:
            rec = json.loads(path.read_text(encoding="utf-8"))
        else:
            rec = run_scenario(sc, args.mode, args.model, args.effort, mods, tree, run_meta)
        rec["assertions"] = checks.evaluate(rec, sc, facts)
        if judge and (not rec.get("judge") or args.rejudge or not args.from_transcripts):
            rec["judge"] = judge.grade(rec, sc, facts, spec.get("today", ""))
        path.write_text(json.dumps(rec, indent=1, ensure_ascii=False, default=_jsonable), encoding="utf-8")
        fails = [a["key"] for a in rec["assertions"] if not a["passed"]]
        rub = report.rubric_of(rec)
        rub_s = " ".join(f"{d[:4]}={v}" for d, v in rub.items() if v is not None)
        say(f"{sid}: asserts {len(rec['assertions']) - len(fails)}/{len(rec['assertions'])} "
            f"{'rubric ' + rub_s + ' ' if rub_s else ''}{rec.get('secs', '')}s" + (f" FAIL {fails}" if fails else "")
            + (f" ERROR {rec['error'][:120]}" if rec.get("error") else "")
            + (f" JUDGE-ERR {rec['judge'].get('error')}" if (rec.get("judge") or {}).get("error") else ""))
        return rec

    say(f"start: tree={tree} mode={args.mode} model={args.model if args.mode == 'model' else '-'} "
        f"scenarios={len(ids)} workers={args.workers} judge={'off' if args.no_judge else args.judge_model}")
    records = []
    with ThreadPoolExecutor(max(1, args.workers)) as ex:
        futs = {ex.submit(job, sid): sid for sid in ids}
        for f in as_completed(futs):
            try:
                records.append(f.result())
            except SystemExit:
                raise
            except Exception as e:
                say(f"{futs[f]}: RUNNER ERROR {e.__class__.__name__}: {e}")

    # A partial run (--only) still reports over every saved transcript in --out, so a
    # rerun of a few scenarios updates the whole summary.
    have = {r["id"] for r in records}
    for p in sorted((out / "transcripts").glob("*.json")):
        if p.stem in scenarios and p.stem not in have:
            rec = json.loads(p.read_text(encoding="utf-8"))
            rec["assertions"] = checks.evaluate(rec, scenarios[p.stem], facts)
            records.append(rec)

    usage = {}
    for r in records:
        for k, v in (r.get("usage") or {}).items():
            if isinstance(v, (int, float)):
                usage[k] = round(usage.get(k, 0) + v, 4)
    meta = {"tree": str(tree), "tree_rev": tree_rev(tree), "mode": args.mode,
            "model": args.model if args.mode == "model" else "rules-only", "effort": args.effort,
            "judge_model": None if args.no_judge else args.judge_model, "today": spec.get("today"),
            "started": started, "finished": datetime.now().isoformat(timespec="seconds"),
            "scenarios_file": str(Path(args.scenarios).resolve()), "agent_usage": usage,
            "judge_usage": getattr(judge, "usage", None)}
    summ = report.build(records, scenarios, spec.get("requirements", {}), meta)
    (out / "summary.json").write_text(json.dumps(summ, indent=1, ensure_ascii=False), encoding="utf-8")
    (out / "summary.md").write_text(report.markdown(summ), encoding="utf-8")
    o = summ["overall"]
    say(f"done: asserts {o['asserts_passed']}/{o['asserts_total']} rubric {o['rubric_mean']} -> {out / 'summary.md'}")


if __name__ == "__main__":
    main()

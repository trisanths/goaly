"""summary.json / summary.md from evaluated, judged scenario records."""

from __future__ import annotations

import statistics
from collections import defaultdict

from judge import DIMS


def _mean(xs):
    xs = [x for x in xs if x is not None]
    return round(statistics.mean(xs), 3) if xs else None


def rubric_of(rec: dict) -> dict:
    j = rec.get("judge") or {}
    return {d: ((j.get("scores") or {}).get(d) or {}).get("score") for d in DIMS}


def build(records: list[dict], scenarios: dict, req_desc: dict, meta: dict) -> dict:
    reqs = defaultdict(lambda: {"passed": 0, "total": 0, "failures": [], "scenarios": set()})
    scen_out = {}
    all_pass = all_total = 0
    for rec in sorted(records, key=lambda r: r["id"]):
        sc = scenarios[rec["id"]]
        results = rec.get("assertions") or []
        failed = [r for r in results if not r["passed"]]
        for r in results:
            for q in r["reqs"]:
                e = reqs[q]
                e["total"] += 1
                e["passed"] += r["passed"]
                e["scenarios"].add(rec["id"])
                if not r["passed"]:
                    e["failures"].append(f"{rec['id']} {r['key']}: {r['detail'][:200]}")
        for q in sc.get("reqs", []):
            reqs[q]["scenarios"].add(rec["id"])
        all_pass += len(results) - len(failed)
        all_total += len(results)
        rub = rubric_of(rec)
        j = rec.get("judge") or {}
        scen_out[rec["id"]] = {
            "reqs": sc.get("reqs", []), "desc": sc.get("desc", ""),
            "asserts_passed": len(results) - len(failed), "asserts_total": len(results),
            "assert_results": {r["key"]: r["passed"] for r in results},
            "failed": [{"key": r["key"], "desc": r["desc"], "detail": r["detail"]} for r in failed],
            "rubric": rub, "rubric_mean": _mean(rub.values()),
            "judge_summary": j.get("summary", ""), "judge_error": j.get("error", ""),
            "judge_missing_evidence": j.get("missing_evidence", []), "quotes_verbatim": j.get("quotes_verbatim", ""),
            "low_scores": {d: {"score": s["score"], "evidence": s["evidence"], "rationale": s["rationale"]}
                           for d, s in (j.get("scores") or {}).items() if s.get("score") is not None and s["score"] <= 3},
            "final_phase": (rec.get("final") or {}).get("phase"), "secs": rec.get("secs"),
            "error": rec.get("error", ""),
        }
    dims = {d: {"mean": _mean([s["rubric"][d] for s in scen_out.values()]),
                "n": sum(1 for s in scen_out.values() if s["rubric"][d] is not None)} for d in DIMS}
    req_out = {}
    for q in sorted(reqs, key=_req_key):
        e = reqs[q]
        req_out[q] = {"desc": req_desc.get(q, ""), "passed": e["passed"], "total": e["total"],
                      "rate": round(e["passed"] / e["total"], 3) if e["total"] else None,
                      "rubric_mean": _mean([scen_out[s]["rubric_mean"] for s in e["scenarios"] if s in scen_out]),
                      "scenarios": sorted(e["scenarios"]), "failures": e["failures"]}
    for s in scen_out.values():
        rm = s["rubric_mean"]
        s["badness"] = round(len(s["failed"]) + (2 * (5 - rm) if rm is not None else 0), 3)
    worst = [k for k in sorted(scen_out, key=lambda k: -scen_out[k]["badness"]) if scen_out[k]["badness"] > 0][:10]
    return {
        "meta": meta,
        "overall": {"asserts_passed": all_pass, "asserts_total": all_total,
                    "assert_rate": round(all_pass / all_total, 3) if all_total else None,
                    "rubric_mean": _mean([s["rubric_mean"] for s in scen_out.values()]),
                    "scenarios_all_pass": sum(1 for s in scen_out.values() if not s["failed"]),
                    "n_scenarios": len(scen_out)},
        "dimensions": dims, "requirements": req_out, "scenarios": scen_out,
        "worst": [{"id": k, "badness": scen_out[k]["badness"], "rubric_mean": scen_out[k]["rubric_mean"],
                   "failed": scen_out[k]["failed"], "low_scores": scen_out[k]["low_scores"],
                   "judge_summary": scen_out[k]["judge_summary"]} for k in worst],
    }


def _req_key(q: str):
    head = q.rstrip("abcdefghijklmnopqrstuvwxyz")
    num = "".join(ch for ch in head if ch.isdigit())
    return (q[0] != "R", q[0], int(num) if num else 999, q)


def _one(s: str, n: int = 300) -> str:
    s = " / ".join(x.strip() for x in (s or "").splitlines() if x.strip())
    return s[:n] + ("..." if len(s) > n else "")


def _f(x, nd=2):
    return "-" if x is None else (f"{x:.{nd}f}" if isinstance(x, float) else str(x))


def markdown(summ: dict) -> str:
    m, o = summ["meta"], summ["overall"]
    L = [f"# SOP agent benchmark: {m.get('mode')} / {m.get('model')}", "",
         f"- tree: `{m.get('tree')}`{' @ ' + m['tree_rev'] if m.get('tree_rev') else ''}",
         f"- run: {m.get('started')} -> {m.get('finished')}, today={m.get('today')}, judge={m.get('judge_model')}",
         f"- scenarios: {o['n_scenarios']} ({o['scenarios_all_pass']} pass every assertion)",
         f"- machine assertions: **{o['asserts_passed']}/{o['asserts_total']} ({_f((o['assert_rate'] or 0) * 100, 1)}%)**",
         f"- rubric mean: **{_f(o['rubric_mean'])}**", ""]
    if m.get("agent_usage") or m.get("judge_usage"):
        L += [f"- agent usage: {m.get('agent_usage')}", f"- judge usage: {m.get('judge_usage')}", ""]
    L += ["## Rubric by dimension", "", "| dimension | mean | n |", "|---|---|---|"]
    L += [f"| {d} | {_f(v['mean'])} | {v['n']} |" for d, v in summ["dimensions"].items()]
    L += ["", "## Machine assertions by requirement", "", "| req | pass | rate | rubric | requirement |", "|---|---|---|---|---|"]
    for q, r in summ["requirements"].items():
        L.append(f"| {q} | {r['passed']}/{r['total']} | {_f((r['rate'] or 0) * 100 if r['rate'] is not None else None, 0)}% "
                 f"| {_f(r['rubric_mean'])} | {r['desc']} |")
    L += ["", "## Scenarios", "", "| scenario | asserts | nat | emp | help | grnd | sop | email | mean | final |",
          "|---|---|---|---|---|---|---|---|---|---|"]
    for k, s in summ["scenarios"].items():
        r = s["rubric"]
        L.append(f"| {k} | {s['asserts_passed']}/{s['asserts_total']} | " + " | ".join(
            _f(r[d], 0) if r[d] is not None else "-" for d in DIMS) + f" | {_f(s['rubric_mean'])} | {s['final_phase']} |")
    L += ["", "## Worst 10 scenarios", ""]
    for w in summ["worst"]:
        L.append(f"### {w['id']} (badness {w['badness']}, rubric {_f(w['rubric_mean'])})")
        if w["judge_summary"]:
            L.append(f"> {w['judge_summary']}")
        for f in w["failed"]:
            L.append(f"- FAIL `{f['key']}` {f['desc']}: {_one(f['detail'])}")
        for d, s in w["low_scores"].items():
            q = "; ".join(f"\"{e}\"" for e in s["evidence"][:2])
            L.append(f"- {d}={s['score']}: {s['rationale']} {q}")
        L.append("")
    fails = [(q, f) for q, r in summ["requirements"].items() for f in r["failures"]]
    if fails:
        L += ["## All assertion failures", ""] + [f"- **{q}** {_one(f, 400)}" for q, f in fails]
    return "\n".join(L) + "\n"

"""Aggregate the finished humanizer A/B into results/summary.json and results/examples.json."""
import json, math, statistics, collections, shutil, sys
from pathlib import Path
H = Path(__file__).parent; W = H / "work"; R = H / "results"; R.mkdir(exist_ok=True)
L = lambda f: json.load(open(W / f, encoding="utf-8"))
ck, jd, hz, base, turns = L("checked.json"), L("judged.json"), L("humanized.json"), L("baseline.json"), L("turns.json")
rows, cur = ck["rows"], ck["current_voice"]

def wilson(k, n, z=1.96):
    if n == 0: return [0, 0]
    p = k / n; d = 1 + z*z/n; c = (p + z*z/(2*n)) / d; h = z*math.sqrt(p*(1-p)/n + z*z/(4*n*n)) / d
    return [round(max(0, c-h), 4), round(min(1, c+h), 4)]
def mean_ci(xs):
    m = statistics.mean(xs); s = statistics.stdev(xs) / math.sqrt(len(xs)); return [round(m, 2), round(m-1.96*s, 2), round(m+1.96*s, 2)]
def pct(xs, q):
    xs = sorted(xs); i = (len(xs)-1)*q; lo = math.floor(i); hi = math.ceil(i); return round(xs[lo] + (xs[hi]-xs[lo])*(i-lo), 2)

n = len(rows); g_ok = sum(r["guard_ok"] for r in rows); cur_g_rej = sum(c["guard_rejected"] for c in cur)
FACT = ("dropped: money", "dropped: claim id", "dropped: date", "dropped: number", "dropped: masked email", "dropped: claim term", "new: number")
guard_fact = lambda ps: [p for p in ps if p.startswith(("money", "date", "case"))]
def fact_ok(extra, gp): return not any(p.startswith(FACT) for p in extra) and not guard_fact(gp)
hz_fact = sum(fact_ok(r["extra_problems"], r["guard_problems"]) for r in rows)
cur_fact = sum(fact_ok(c["extra_problems"], []) for c in cur)

def by_type(problem_lists):
    c, ex = collections.Counter(), {}
    for pid, ps, txt, dr in problem_lists:
        for p in ps:
            head, _, rest = p.partition(":")
            w = rest.split()
            k = head if head not in ("dropped", "new") or not w else head + ": " + (" ".join(w[:2]) if w[0] in ("claim", "masked") else w[0])
            c[k] += 1
            ex.setdefault(k, [])
            if len(ex[k]) < 3: ex[k].append({"id": pid, "problem": p, "draft": dr, "text": txt})
    return {k: {"count": v, "examples": ex[k]} for k, v in c.most_common()}
hz_extra = by_type([(r["id"], r["extra_problems"], r["humanizer"], r["draft"]) for r in rows])
hz_guard = by_type([(r["id"], ["guard " + p for p in r["guard_problems"]], r["humanizer"], r["draft"]) for r in rows])
tmap = {t["id"]: t for t in turns}
cur_extra = by_type([(c["id"], c["extra_problems"], next(b["spoken"] for b in base if b["id"] == c["id"]), tmap[c["id"]]["draft"]) for c in cur])
cur_guard = by_type([(b["id"], ["guard " + p for p in b["guard_problems"]], b["raw_rewrite"], tmap[b["id"]]["draft"]) for b in base])

wins = sum(j["winner"] == "humanizer" for j in jd); ties = sum(j["winner"] == "tie" for j in jd)
per_turn = collections.defaultdict(list)
for j in jd: per_turn[j["id"]].append(j["winner"])
turn_hz = sum(sum(w == "humanizer" for w in ws) > len(ws)/2 for ws in per_turn.values())
nat_h = [j["naturalness_humanizer"] for j in jd]; nat_c = [j["naturalness_current"] for j in jd]

probe = [p["latency_s"] for p in hz["meta"]["latency_probe"]]
toks = sum(p["new_tokens"] for p in hz["meta"]["latency_probe"]); tps = toks / sum(probe)
all_tok = [s["new_tokens"] for it in hz["items"] for s in it["samples"]]
med_tok = statistics.median(all_tok)

summary = {
  "model": {"repo": "jialinyyzz/humanizer", "revision": hz["meta"]["revision"], "fingerprint": hz["meta"]["fingerprint"],
            "fingerprint_expected": "cc51d66b4c593fbe", "gpu": hz["meta"]["gpu"], "load_s": hz["meta"]["load_s"],
            "samples_per_turn": hz["meta"]["n_samples"], "hit_cap": sum(s.get("hit_cap", False) for it in hz["items"] for s in it["samples"])},
  "turns": len(hz["items"]), "humanizer_samples": n,
  "guard_pass": {"humanizer": [g_ok, n, round(g_ok/n, 4), wilson(g_ok, n)],
                 "current_voice_raw_rewrite": [len(cur)-cur_g_rej, len(cur), round((len(cur)-cur_g_rej)/len(cur), 4), wilson(len(cur)-cur_g_rej, len(cur))],
                 "note": "current voice = live Opus rewrite through frozen Responder.speak(); a guard rejection makes the agent speak the draft"},
  "guard_rejections_by_type": {"humanizer": hz_guard, "current_voice": cur_guard},
  "extra_check_failures": {"humanizer_samples_failing": sum(bool(r["extra_problems"]) for r in rows),
                           "current_voice_spoken_failing": sum(bool(c["extra_problems"]) for c in cur),
                           "humanizer_by_type": hz_extra, "current_voice_by_type": cur_extra},
  "passed_everything": {"humanizer_samples": [sum(r["passed"] for r in rows), n], "turns_with_a_passing_sample": [len({r["id"] for r in rows if r["passed"]}), len(hz["items"])]},
  "fact_preservation": {"definition": "no dropped money/claim id/date/number/masked email/claim-document term, no invented number, no guard money/date/case mismatch",
                        "humanizer": [hz_fact, n, round(hz_fact/n, 4), wilson(hz_fact, n)],
                        "current_voice_spoken": [cur_fact, len(cur), round(cur_fact/len(cur), 4), wilson(cur_fact, len(cur))]},
  "judge": {"judge_model": "sonnet (subscription), blind, randomized A/B", "pairs": len(jd), "humanizer_wins": wins, "ties": ties,
            "humanizer_win_rate": round(wins/len(jd), 4), "win_rate_95ci_wilson": wilson(wins, len(jd)),
            "turn_level": {"turns": len(per_turn), "humanizer_majority": turn_hz, "95ci_wilson": wilson(turn_hz, len(per_turn))},
            "position_A_won": sum(j["raw_winner"] == "A" for j in jd),
            "naturalness_mean_ci": {"humanizer": mean_ci(nat_h), "current_voice": mean_ci(nat_c)},
            "naturalness_hist_humanizer": dict(sorted(collections.Counter(nat_h).items())),
            "naturalness_hist_current": dict(sorted(collections.Counter(nat_c).items()))},
  "latency_L40S": {"setting": "HF transformers bf16, one prompt, 2 sequences, sequential probe of 12 turns",
                   "p50_s": pct(probe, .5), "p95_s": pct(probe, .95), "max_s": max(probe), "tokens_per_s": round(tps, 1),
                   "median_new_tokens_all_samples": med_tok},
  "gpu_spend": {"wall_s": {"attempt1_crashloop": 210, "smoke": 50, "full": 643}, "billed_usd": 0.83, "ledger_usd_after": 56.73, "cap_usd": 380},
}
# Always-on estimate: 12B bf16 ~24 GB weights; L40S ~864 GB/s -> ~28 ms/token decode floor (~35 tok/s single stream).
floor_tps = 864 / 24
summary["hosted_estimate"] = {
  "always_on_cost_usd_month_per_L40S": round(2.0 * 730),
  "transformers_as_measured": {"p50_s": pct(probe, .5), "p95_s": pct(probe, .95)},
  "vllm_or_tgi_estimate": {"decode_floor_tok_s": round(floor_tps), "assumed_tok_s": 30,
                           "p50_s": round(med_tok/30 + 0.15, 1), "p95_s": round(pct(all_tok, .95)/30 + 0.15, 1)},
  "note": "added serially after the draft on every spoken reply; batching helps throughput, not per-reply latency",
}
json.dump(summary, open(R / "summary.json", "w", encoding="utf-8"), indent=1, ensure_ascii=False)
for f in ("turns.json", "baseline.json", "humanized.json", "checked.json", "judged.json"): shutil.copy(W / f, R / f)
shutil.copy(H / "gpu_run.log", R / "gpu_run.log"); shutil.copy(H / "judge.log", R / "judge.log")
jmap = {(j["id"], j["sample"]): j for j in jd}
best3 = next(r for r in rows if r["passed"] and jmap.get((r["id"], r["sample"]), {}).get("naturalness_humanizer") == 3)
def first(pred):
    r = next(x for x in rows if pred(x)); return r["id"], r["sample"]
P = lambda x: " ".join(x["extra_problems"] + x["guard_problems"])
picks = [(("t000", 0), "typical passing output: lowercase note fragments"),
         (first(lambda x: "slang" in P(x)), "slang"),
         (first(lambda x: "claim existence" in P(x)), "guard: pre-verification claim confirmation"),
         (first(lambda x: "3/18/2026" in x["humanizer"] and "path report" in x["humanizer"]), "'path report' and a 3/18/2026 date the guard cannot parse"),
         (first(lambda x: "(Den)" in x["humanizer"]), "claim list mangled: '(Den)', title case"),
         (first(lambda x: "new: channel" in P(x)), "new contact channel"),
         (first(lambda x: "dropped: question" in P(x)), "dropped question"),
         ((best3["id"], best3["sample"]), "one of the humanizer's best passing outputs (judge naturalness 3)")]
picks = [(t, s_, w) for (t, s_), w in picks]
ex = []
for tid, smp, why in picks:
    r = next(x for x in rows if x["id"] == tid and x["sample"] == smp); j = jmap.get((tid, smp), {})
    ex.append({"id": tid, "sample": smp, "category": r["category"], "why": why, "draft": r["draft"], "current_voice": r["current_voice"],
               "humanizer": r["humanizer"], "humanizer_passed": r["passed"], "guard_problems": r["guard_problems"], "extra_problems": r["extra_problems"],
               "judge": {k: j.get(k) for k in ("winner", "naturalness_humanizer", "naturalness_current", "issue_humanizer")} if j else None})
json.dump(ex, open(R / "examples.json", "w", encoding="utf-8"), indent=1, ensure_ascii=False)
for k in ("guard_rejections_by_type", "extra_check_failures"):
    v = summary[k]; print(k, {a: ({t: x["count"] for t, x in b.items()} if isinstance(b, dict) else b) for a, b in v.items()})
for e in ex: print(e["id"], e["sample"], e["humanizer_passed"], e["judge"] and e["judge"]["winner"], "|", e["humanizer"][:160].replace(chr(10), " / "))

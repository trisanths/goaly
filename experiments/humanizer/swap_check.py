"""Position-bias swap test: re-judge 15 pairs with A/B reversed from the original run."""
import json, os, sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import judge as J  # sets up sys.path for app.*
from app import llm as llm_mod

turns = {t["id"]: t for t in json.loads((HERE / "work/turns.json").read_text(encoding="utf-8"))}
judged = json.loads((HERE / "work/judged.json").read_text(encoding="utf-8"))
# Hardest 15: smallest naturalness gap, then highest humanizer score; one per (id) where possible.
cand = sorted(judged, key=lambda o: (o["naturalness_current"] - o["naturalness_humanizer"], -o["naturalness_humanizer"]))
picked, seen = [], set()
for o in cand:
    if o["id"] in seen: continue
    seen.add(o["id"]); picked.append(o)
    if len(picked) == 15: break

def one(o):
    new_hz = "B" if o["hz_position"] == "A" else "A"
    a, b = (o["humanizer"], o["current_voice"]) if new_hz == "A" else (o["current_voice"], o["humanizer"])
    llm = llm_mod.make(model="claude-sonnet-5-5", effort="medium")
    v = llm.json(J.SYSTEM, J.prompt(turns[o["id"]], a, b), J.Verdict) or llm.json(J.SYSTEM, J.prompt(turns[o["id"]], a, b), J.Verdict)
    if v is None:
        return {"id": o["id"], "sample": o["sample"], "error": "judge failed"}
    cur = "B" if new_hz == "A" else "A"
    nat = {"A": v.naturalness_a, "B": v.naturalness_b}
    return {"id": o["id"], "sample": o["sample"], "orig_hz_pos": o["hz_position"], "swap_hz_pos": new_hz,
            "orig_winner": o["winner"], "swap_winner": "tie" if v.winner == "tie" else ("humanizer" if v.winner == new_hz else "current"),
            "orig_nat": [o["naturalness_humanizer"], o["naturalness_current"]], "swap_nat": [nat[new_hz], nat[cur]],
            "swap_raw": v.winner, "reason": v.reason}

with ThreadPoolExecutor(int(os.environ.get("SOP_SUB_WORKERS", "4"))) as ex:
    res = list(ex.map(one, picked))
(HERE / "results/swap_test.json").write_text(json.dumps(res, indent=1, ensure_ascii=False), encoding="utf-8")
ok = [r for r in res if "swap_winner" in r]
print(f"swapped {len(ok)}/{len(res)}; same winner {sum(r['swap_winner']==r['orig_winner'] for r in ok)}; "
      f"humanizer wins after swap {sum(r['swap_winner']=='humanizer' for r in ok)}; ties {sum(r['swap_winner']=='tie' for r in ok)}; "
      f"raw A wins {sum(r['swap_raw']=='A' for r in ok)}")
for r in ok:
    print(r["id"], r["sample"], r["orig_hz_pos"], "->", r["swap_hz_pos"], r["orig_winner"], "->", r["swap_winner"], "nat(h,c)", r["orig_nat"], "->", r["swap_nat"])

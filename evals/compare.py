"""Side-by-side deltas between two benchmark runs.

    python compare.py <run_a> <run_b> [--out compare.md]

Each argument is a run directory (with summary.json) or a summary.json path. Deltas are
b - a: positive means b is better. Only scenarios present in both runs are compared
scenario-by-scenario; the per-dimension and per-requirement tables use each run's totals.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

sys.dont_write_bytecode = True
DIMS = ["naturalness", "empathy", "helpfulness", "groundedness", "sop_compliance", "email_quality"]


def load(p: str) -> dict:
    path = Path(p)
    if path.is_dir():
        path = path / "summary.json"
    return json.loads(path.read_text(encoding="utf-8"))


def _f(x, nd=2, signed=False):
    if x is None:
        return "-"
    return f"{x:+.{nd}f}" if signed else f"{x:.{nd}f}"


def _d(a, b):
    return None if a is None or b is None else b - a


def compare(a: dict, b: dict, na: str, nb: str) -> str:
    L = [f"# Benchmark comparison", "",
         f"- A: `{na}` ({a['meta'].get('mode')}/{a['meta'].get('model')}, tree {a['meta'].get('tree')} {a['meta'].get('tree_rev') or ''}, {a['meta'].get('started')})",
         f"- B: `{nb}` ({b['meta'].get('mode')}/{b['meta'].get('model')}, tree {b['meta'].get('tree')} {b['meta'].get('tree_rev') or ''}, {b['meta'].get('started')})",
         "- delta = B - A (positive is better)", ""]
    oa, ob = a["overall"], b["overall"]
    L += ["## Overall", "", "| metric | A | B | delta |", "|---|---|---|---|",
          f"| assertion pass rate | {_f(oa['assert_rate'], 3)} | {_f(ob['assert_rate'], 3)} | {_f(_d(oa['assert_rate'], ob['assert_rate']), 3, True)} |",
          f"| assertions passed | {oa['asserts_passed']}/{oa['asserts_total']} | {ob['asserts_passed']}/{ob['asserts_total']} | |",
          f"| scenarios passing all | {oa['scenarios_all_pass']}/{oa['n_scenarios']} | {ob['scenarios_all_pass']}/{ob['n_scenarios']} | |",
          f"| rubric mean | {_f(oa['rubric_mean'])} | {_f(ob['rubric_mean'])} | {_f(_d(oa['rubric_mean'], ob['rubric_mean']), 2, True)} |", ""]
    L += ["## Rubric by dimension", "", "| dimension | A | B | delta |", "|---|---|---|---|"]
    for d in DIMS:
        x, y = a["dimensions"].get(d, {}).get("mean"), b["dimensions"].get(d, {}).get("mean")
        L.append(f"| {d} | {_f(x)} | {_f(y)} | {_f(_d(x, y), 2, True)} |")
    L += ["", "## Requirements (machine assertions)", "", "| req | A | B | delta rate | delta rubric |", "|---|---|---|---|---|"]
    reqs = list(dict.fromkeys(list(a["requirements"]) + list(b["requirements"])))
    for q in reqs:
        ra, rb = a["requirements"].get(q, {}), b["requirements"].get(q, {})
        L.append(f"| {q} | {ra.get('passed', '-')}/{ra.get('total', '-')} | {rb.get('passed', '-')}/{rb.get('total', '-')} "
                 f"| {_f(_d(ra.get('rate'), rb.get('rate')), 2, True)} | {_f(_d(ra.get('rubric_mean'), rb.get('rubric_mean')), 2, True)} |")
    common = [s for s in a["scenarios"] if s in b["scenarios"]]
    rows = []
    for s in common:
        sa, sb = a["scenarios"][s], b["scenarios"][s]
        rows.append((s, sa, sb, _d(sa["rubric_mean"], sb["rubric_mean"]), sb["asserts_passed"] - sa["asserts_passed"]))
    rows.sort(key=lambda r: ((r[3] or 0) + r[4]))
    L += ["", "## Scenarios (worst regressions first)", "",
          "| scenario | asserts A | asserts B | rubric A | rubric B | delta | " + " | ".join(f"d {d[:4]}" for d in DIMS) + " |",
          "|---|---|---|---|---|---|" + "---|" * len(DIMS)]
    for s, sa, sb, dr, _ in rows:
        dd = [_f(_d(sa["rubric"].get(d), sb["rubric"].get(d)), 0, True) for d in DIMS]
        L.append(f"| {s} | {sa['asserts_passed']}/{sa['asserts_total']} | {sb['asserts_passed']}/{sb['asserts_total']} "
                 f"| {_f(sa['rubric_mean'])} | {_f(sb['rubric_mean'])} | {_f(dr, 2, True)} | " + " | ".join(dd) + " |")
    flips_bad, flips_good = [], []
    for s in common:
        ra, rb = a["scenarios"][s].get("assert_results", {}), b["scenarios"][s].get("assert_results", {})
        for k in ra:
            if k in rb and ra[k] != rb[k]:
                (flips_good if rb[k] else flips_bad).append(f"{s} {k}")
    det_b = {(s, f["key"]): f for s in b["scenarios"] for f in b["scenarios"][s]["failed"]}
    L += ["", f"## Assertions that regressed (pass in A, fail in B): {len(flips_bad)}", ""]
    for x in flips_bad:
        s, k = x.split(" ", 1)
        f = det_b.get((s, k), {})
        L.append(f"- {x}: {f.get('desc', '')}: {f.get('detail', '')[:200]}")
    L += ["", f"## Assertions that improved (fail in A, pass in B): {len(flips_good)}", ""] + [f"- {x}" for x in flips_good]
    only_a = [s for s in a["scenarios"] if s not in b["scenarios"]]
    only_b = [s for s in b["scenarios"] if s not in a["scenarios"]]
    if only_a or only_b:
        L += ["", f"Only in A: {only_a or '-'}; only in B: {only_b or '-'}"]
    return "\n".join(L) + "\n"


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("a")
    ap.add_argument("b")
    ap.add_argument("--out", default="")
    args = ap.parse_args(argv)
    md = compare(load(args.a), load(args.b), args.a, args.b)
    if args.out:
        Path(args.out).write_text(md, encoding="utf-8")
    sys.stdout.reconfigure(encoding="utf-8")
    print(md)


if __name__ == "__main__":
    main()

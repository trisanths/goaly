# Quality benchmark (evals/)

Scripted multi-turn caller scenarios, machine SOP assertions, and a rubric judge.

| file | role |
|---|---|
| `scenarios.json` | 61 scenarios. Each has an id, requirement ids, caller turns (optionally conditional), a consent scenario, a fixture party and assertions. The requirement ids (R1-R29, B1-B5, B-ex) follow the audit matrix. |
| `checks.py` | Generic SOP checks run on every scenario, plus the per-scenario assertion types. Generic checks: no claim detail before verification, claim phases only when verified, no on-file PII read back, no cross-account IDs, email only to the address on file and at most once, no false "deadline passed", no template seams, no identical consecutive replies. |
| `judge.py` | A claude-sonnet-5-5 rubric judge called through `claude -p --json-schema`, the same path as `app.llm.SubscriptionLLM`. It scores naturalness, empathy, helpfulness, groundedness, sop_compliance and email_quality from 1 to 5. Any score of 3 or lower needs a verbatim quote, and the judge is retried once if a quote is missing. It sees the fixture facts for the caller's account. |
| `run_bench.py` | Runs the scenarios, evaluates and judges them, and writes `transcripts/*.json`, `summary.json`, `summary.md` and `run.log`. |
| `report.py` | Builds the summary: pass rate per requirement, mean rubric per dimension and per scenario, the worst 10 scenarios with quotes. |
| `compare.py` | Deltas from A to B by dimension, requirement and scenario, plus the assertions that flipped. |

## Running it

```bash
T=$(powershell.exe -NoProfile -Command "[Environment]::GetEnvironmentVariable('CLAUDE_CODE_OAUTH_TOKEN','User')" | tr -d '\r\n')
export CLAUDE_CODE_OAUTH_TOKEN="$T" SOP_BACKEND=subscription PYTHONIOENCODING=utf-8
PY=<repo>/.venv/Scripts/python.exe
$PY run_bench.py --tree <tree> --mode model --model claude-opus-5-5 --out runs/model_A --workers 4
$PY run_bench.py --tree <tree> --mode rules --out runs/rules_A --no-judge
$PY run_bench.py --tree <tree> --mode model --out runs/model_A --only E0,A0   # rerun some; summary covers all saved
$PY run_bench.py --tree <tree> --out runs/model_A --from-transcripts --rejudge  # re-evaluate and re-judge only
$PY compare.py runs/model_A runs/model_B --out runs/A_vs_B.md
```

How the run behaves:
- The tree is imported read-only: bytecode writing is off, and `--out` may not sit inside `--tree`.
- `SOP_TODAY` is pinned from `scenarios.json` (2026-03-10), so every fixture deadline is still open.
- Turn numbers in assertions are 1-based script positions. A conditional turn (`{"text", "if": {"verified"|"phase"|"email_sent"|"reply_re"}}`) is skipped when its condition is false.
- Rules mode has no agent model, but transcripts are still judged unless you pass `--no-judge`.

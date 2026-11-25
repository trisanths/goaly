# Experiments

Code for experiments described in [DESIGN.md](../DESIGN.md) and [docs/PROJECT_REPORT.md](../docs/PROJECT_REPORT.md) that are not part of the agent itself.

## `humanizer/`: an open-weights "humanizer" as an extra voice stage (rejected)

Tested whether [jialinyyzz/humanizer](https://huggingface.co/jialinyyzz/humanizer) (a Gemma-4 12B rewriter, Apache-2.0, pinned revision `2e57b65`) makes the agent sound more human without weakening the guard.

| File | Role |
|---|---|
| `modal_humanizer.py` | Modal app `sop-humanizer`: downloads the safetensors at the pinned revision to a volume and serves batched rewrites on an L40S, with the model card's exact prompt (fingerprint-checked) and sampling |
| `ab.py` | Samples real agent turns from graded transcripts, gets the current voice's rewrite, and replays every candidate through the agent's own `Responder.speak()` and guard, plus stricter checks (facts preserved, no new numbers, names or channels, English only, no slang, never claims to be human) |
| `checks.py` | The stricter deterministic checks |
| `judge.py`, `swap_check.py` | Blind pairwise judge (random order per pair) and a position-swap check for judge bias |
| `report.py` | Summary tables |
| `results/` | `checked.json`, `judged.json` and `examples.json` from the run |

Result on 120 turns, 2 humanizer samples each:

| | Current voice | Humanizer |
|---|---|---|
| Blind pairwise wins | 191 / 191 | 0 / 191 |
| Naturalness (1 to 5) | 4.24 | 1.82 |
| Facts preserved | 97.5% | 92.1% |
| Guard rejections | 8% | 5% |
| Failed the stricter checks | 8% | 16% |

The guard caught every unsafe humanizer output, so nothing unsafe would have been spoken. The model was rejected because it writes like casual notes ("i opened the healthcare claim…", "wanna", "path report") rather than a professional service rep. GPU cost was $0.83.

Environment: `SOP_AB_TREE` (agent tree to replay, default this repo) and `SOP_AB_TRANSCRIPTS` (transcripts folder, default `evals/results`). Live calls use `SOP_BACKEND=subscription`; Modal needs your own workspace.

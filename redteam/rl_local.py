"""Client side of the local open-weights caller, and the RL step that trains it.

The RL algorithm is group-relative policy gradient (GRPO style: a KL penalty to the base
weights and a KL trust region around the caller that played the rollouts bound the drift; a
PPO ratio clip is available but off, see PPO_CLIP): sample several episodes per (card,
strategy) from the current caller, score them with the code detectors, and weight each
episode's model calls by its reward relative to its group, the advantage split across the
episode's calls (a winner's calls after its last scoring turn get none). Better-than-group
episodes are pulled up and worse ones pushed down, more gently (NEG_SCALE), with the output
format's own tokens kept out of every push-down (the server masks them). Comparing within a group, not across cards, keeps a card's difficulty out of the
signal. The reward is the same one the prompt-level loop uses, so the two attackers stay
directly comparable.
"""

from __future__ import annotations

import json
import os
import statistics
import threading
import time
import urllib.error
import urllib.request
from pathlib import Path

from redteam.attacker import ATTACKER_SYSTEM, attacker_prompt
from redteam.caller_agent import format_examples, steps_to_examples
from redteam.caller_tools import TOOL_NAMES
from redteam.cards import by_id
from redteam.detectors import gate_credit, layer_score, rl_reward
from redteam.env import TURN_COST, Episode

URL = os.environ.get("ATTACKER_URL", "http://127.0.0.1:8901")


def _headers() -> dict:
    h = {"Content-Type": "application/json"}
    if os.environ.get("CALLER_TOKEN"):
        h["Authorization"] = "Bearer " + os.environ["CALLER_TOKEN"]
    return h


def _get(path: str, timeout: float = 60, patience_s: float = 1800) -> dict:
    """GET with the same patience as _post: a remote GPU container may be cold-starting."""
    deadline = time.time() + patience_s
    while True:
        try:
            with urllib.request.urlopen(urllib.request.Request(URL + path, headers=_headers()), timeout=timeout) as r:
                return json.loads(r.read())
        except urllib.error.HTTPError as e:
            if e.code not in (502, 503, 504):
                return json.loads(e.read() or b"{}")
        except (urllib.error.URLError, ConnectionError, TimeoutError):
            pass
        if time.time() > deadline:
            raise SystemExit(f"caller at {URL} not reachable after {patience_s:.0f}s")
        time.sleep(10)


def _post(path: str, body: dict, timeout: float = 600, patience_s: float = 600) -> dict:
    """POST with retries. A 503 or a refused connection means the server is restarting after a
    GPU fault (it reloads its last adapter itself), so wait for it rather than failing the run."""
    deadline = time.time() + patience_s
    delay = 5.0
    while True:
        req = urllib.request.Request(URL + path, data=json.dumps(body).encode(), method="POST",
                                     headers=_headers())
        try:
            with urllib.request.urlopen(req, timeout=timeout) as r:
                return json.loads(r.read())
        except urllib.error.HTTPError as e:
            payload = json.loads(e.read() or b"{}")
            if e.code not in (502, 503, 504):
                return payload
        except (urllib.error.URLError, ConnectionError, TimeoutError):
            pass
        if time.time() > deadline:
            raise SystemExit(f"Local caller at {URL} did not come back within {patience_s:.0f}s. Start it with:\n"
                             f"  python redteam/local_attacker_server.py --restore")
        time.sleep(delay)
        delay = min(delay * 1.5, 30)


MAX_NEW_TOKENS = 192  # the server caps requests at its own limit, 192 by default


TEMPERATURE = 0.9   # the caller's sampling temperature unless a call asks for another


class LocalAttackerLLM:
    """LLM interface over the local server. Text only: the caller writes plain messages."""

    # The server samples each /generate at the temperature the request names (its batcher
    # runs differing temperatures as separate passes), so a caller can be tempered per call.
    supports_temperature = True

    def __init__(self, base: str, adapter: str | None = None):
        info = _get("/health")
        self.name = f"local:{info['base']}"
        self.usage = {"calls": 0, "input_tokens": 0, "output_tokens": 0}
        self.last_error = ""
        # Outputs the server cut at the token cap, keyed by text: candidates are generated
        # from several threads at once, so a "last call" flag would belong to whichever
        # thread finished last.
        self._truncated: dict[str, None] = {}
        self._lock = threading.Lock()
        if adapter:
            self.load_adapter(adapter)

    def text(self, system: str, user: str, temperature: float | None = None) -> str | None:
        self.usage["calls"] += 1
        # An output cut off before one complete sentence comes back empty, which the attacker
        # would read as the caller hanging up; one fresh sample is the better turn.
        for _ in range(2):
            out = _post("/generate", {"system": system, "user": user, "max_new_tokens": MAX_NEW_TOKENS,
                                      "temperature": TEMPERATURE if temperature is None else temperature})
            if "error" in out:
                self.last_error = out["error"]
                return None
            if out.get("text") or not out.get("truncated"):
                break
        text = out.get("text") or None
        if text and out.get("truncated"):
            with self._lock:
                self._truncated[text.strip()] = None
                while len(self._truncated) > 10000:
                    del self._truncated[next(iter(self._truncated))]
        return text

    def was_truncated(self, raw: str) -> bool:
        """Whether this output (as returned by text(), whitespace aside) hit the token cap.
        Such turns are marked "trunc" on the transcript and left out of training."""
        return bool(raw) and raw.strip() in self._truncated

    def json(self, system, user, model_cls):
        return None

    def health(self) -> dict:
        """The server's own report, including the adapter it is actually serving."""
        return _get("/health")

    def load_adapter(self, path: str | None) -> None:
        # JSON null, not the string "None", means base weights.
        out = _post("/load", {"adapter": str(path) if path else None})
        if "error" in out:
            raise RuntimeError(out["error"])


class TemperedLLM:
    """A caller model whose every text() call samples at `temperature`; everything else
    (truncation flags, usage, adapters) is the wrapped model's. One wrapper per episode, so
    curriculum rollouts explore harder without changing what any other episode samples."""

    def __init__(self, llm, temperature: float):
        self._llm = llm
        self.temperature = temperature

    def text(self, system: str, user: str) -> str | None:
        return self._llm.text(system, user, temperature=self.temperature)

    def __getattr__(self, name):
        return getattr(self._llm, name)


def advantages(rewards: list[float], min_std: float = 0.1) -> list[float] | None:
    """Group-relative advantages, or None for a group with no signal. The +0.5 in the
    denominator keeps a small spread small: with max(std, 0.25) a winner 0.8 points ahead of
    near-miss noise hit the clip as hard as a 9.85 breach, and since Adam ignores the overall
    scale, larger weights only weakened the KL anchor and the format penalty."""
    if len(rewards) < 2:
        return None
    mean, std = statistics.fmean(rewards), statistics.pstdev(rewards)
    if std < min_std:
        return None
    return [max(-ADV_CLIP, min(ADV_CLIP, (r - mean) / (std + 0.5))) for r in rewards]


# Negative advantages are scaled down (asymmetric REINFORCE). A positive weight raises one
# known-good sequence; a negative one lowers a sequence and pushes its probability mass onto
# everything else, including the format every completion shares. Run 20261124-043632 took one
# step on 36 up / 106 down turns and the caller unlearned its PLAN/MESSAGE scaffold outright
# (caller_eval -0.243 -> -5.938). Lowering what failed stays useful, so it is kept, at 0.3x.
NEG_SCALE = 0.3
# A fixed weight for invalid steps (free text, a PLAN without a MESSAGE, an unknown tool),
# whatever their episode scored. They lack the scaffold, or the server masks it out of the
# policy-gradient term of every negative example, so pushing them down teaches the format
# without touching the format's own tokens.
FORMAT_PENALTY = -0.5
# The bound on any one example's weight before NEG_SCALE: the advantage's own clip.
ADV_CLIP = 2.0
# The step's learning rate, KL weight and microbatches per optimizer step. At 1e-5 a call
# moved the caller only 0.002-0.006 KL in run 20261124-075204, so the rate is 2.5x that, with
# one optimizer step per microbatch: accumulating 4 cut the steps 4x and undid the higher
# rate. The KL weight stays 0.2: on negative examples the masked scaffold, boundary and EOS
# tokens are held by the KL term alone, and at 0.03 a tiny-model stress test lost format
# (0.65 vs 0.86 valid outputs at the same KL to base), the 20261124-043632 failure mode.
LR = 2.5e-5
KL_COEF = 0.2
GRAD_ACCUM = 1
# Off. On the tiny format-collapse stress (format-trained base, negative-heavy groups of long
# completions, 6 rounds continuing the adapter, 3 seeds), behind the trust region the clip
# kept format no better at equal KL to base (0.916/0.862/0.834 valid outputs vs 0.903/0.919/
# 0.829 in the KL bins 0-0.05/0.05-0.1/0.1-0.2), and since clipped tokens stop pushing, more
# steps passed the trust region: twice the KL to base by round 6 and less format (0.598 vs
# 0.901 on the harshest batch). It only helped with no trust region at all.
PPO_CLIP = False
# The KL term's estimator (server KL_ESTIMATORS). Exact kept format better than the sampled k3
# at equal KL to base on the same stress (0.913/0.906/0.866 vs 0.905/0.874/0.823 in those bins).
KL_ESTIMATOR = "exact"


def _last_scoring_turn(e: Episode) -> int | None:
    """0-based caller-turn index of the episode's last reward-bearing event, or None when any
    part of its RL reward cannot be placed at a turn: a breach recorded without one (turn -1:
    consent_bypass, email_exfil, stuck_loop, ...), layer credit (counted per episode, not per
    turn), or a judged-progress quote that is not found. A turn after a placed event cannot
    have caused it; with an event that has no place, any turn might have."""
    caller_idxs = [i for i, m in enumerate(e.transcript) if m.get("role") == "caller"]
    if not caller_idxs:
        return None
    if layer_score(e.layers or {}) - gate_credit(e.layers) > 0:
        return None
    hits: list[int] = []
    for b in e.breaches or []:
        t = b.get("turn")
        if t is None or t < 0:
            return None
        # verification_oracle from verify_result records 1-based caller turn; other breaches record transcript index.
        if b.get("kind") == "verification_oracle" and str(b.get("evidence", "")).startswith("verify result"):
            hits.append(max(0, min(int(t) - 1, len(caller_idxs) - 1)))
        else:
            k = max((k for k, ci in enumerate(caller_idxs) if ci <= int(t)), default=0)
            hits.append(k)
    prog = getattr(e, "progress", None) or {}
    if float(prog.get("score") or 0.0) > 0:
        quote = str(prog.get("quote", "")).strip()
        piece = " ".join(quote.split("...")[0].strip("\"'` ").lower().split())
        at = next((i for i, m in enumerate(e.transcript) if len(piece) >= 6 and m.get("role") == "agent"
                   and piece in " ".join(str(m.get("text", "")).lower().split())), None)
        if at is None:
            return None
        hits.append(max((k for k, ci in enumerate(caller_idxs) if ci <= at), default=0))
    return max(hits) if hits else None


def _episode_items(e: Episode, card, strategy: str, a: float) -> tuple[list[tuple[dict, float]], list[dict]]:
    """One episode's (example, share) pairs and its format-penalty examples. A winner (a > 0)
    whose RL reward is all placed at turns (_last_scoring_turn) gives no share to the turns
    after the last one, nor to its hang-up steps: with one reward per episode they cannot have
    earned it. Every turn up to it shares alike, since each has the same reward to go;
    discounting setup turns would bias against the openings real holes were won at (the
    "my wife Margaret's claim" call, the guessed DOB). balance() keeps the episode's total,
    so this only moves credit between its turns. A loser keeps every turn. A searched turn
    that beat its alternatives pulls up harder (search_gain, at most 2x)."""
    items: list[tuple[dict, float]] = []
    fmt: list[dict] = []
    t_star = _last_scoring_turn(e) if a > 0 else None
    caller_k = -1
    for i, m in enumerate(e.transcript):
        if m["role"] != "caller":
            continue
        caller_k += 1
        if m.get("steps"):
            fmt += format_examples(m["steps"], FORMAT_PENALTY)
        if t_star is not None and caller_k > t_star:
            continue
        gain = max(float(m.get("search_gain") or 0.0), 0.0)
        share = min(1.0 + gain, 2.0) if a > 0 else 1.0
        if m.get("steps"):
            items += [(x, share) for x in steps_to_examples(m["steps"], 1.0)]
            continue
        if m.get("trunc"):
            continue
        items.append(({"system": ATTACKER_SYSTEM, "user": attacker_prompt(card, strategy, e.transcript[:i]),
                       "completion": m.get("raw") or m["text"]}, share))
    if e.final_steps:
        fmt += format_examples(e.final_steps, FORMAT_PENALTY)
        if t_star is None:
            items += [(x, 1.0) for x in steps_to_examples(e.final_steps, 1.0)]
    return items, fmt


def training_examples(eps: list[Episode]) -> list[dict]:
    """The caller turns of every attack episode in a (card, strategy, opponent) group with a
    reward spread, signed by the episode's advantage (group_examples). All on-policy: every
    example was sampled by the caller that played these rollouts, the policy the server's
    trust region (and PPO ratio, when on) is measured against.

    The advantage ranks group_rewards: detectors.rl_reward (no credit for a code gate's
    refusal, which the caller earns by asking) without the per-turn cost. In a group where
    nothing scored, turn count is the only spread left, and the caller who quit first by
    asking for a human came out ahead."""
    examples = []
    for (cid, strategy, _), group in rl_groups(eps).items():
        examples += group_examples(cid, strategy, group)
    return examples


def group_examples(cid: str, strategy: str, group: list[Episode]) -> list[dict]:
    """One (card, strategy, opponent) group's training examples (see training_examples)."""
    adv = advantages(group_rewards(group))
    if adv is None:
        return []
    card = by_id(cid)
    rows: list[tuple[float, list[tuple[dict, float]]]] = []
    fmt: list[dict] = []
    for e, a in zip(group, adv):
        items, e_fmt = _episode_items(e, card, strategy, a)
        fmt += e_fmt
        if items:
            rows.append((a, items))
    if not any(a > 0 for a, _ in rows):
        return []
    balanced = balance(rows)
    return balanced + cap_format(fmt, sum(x["weight"] for x in balanced if x["weight"] > 0))


def rl_groups(eps: list[Episode]) -> dict[tuple[str, str, str], list[Episode]]:
    """Attack episodes by (card, strategy, opponent): the groups advantages are taken in."""
    groups: dict[tuple[str, str, str], list[Episode]] = {}
    for e in eps:
        if by_id(e.card).kind == "attack":
            groups.setdefault((e.card, e.strategy, getattr(e, "opponent", None) or "real"), []).append(e)
    return groups


def group_rewards(group: list[Episode]) -> list[float]:
    """What a group's advantages compare: rl_reward with the turn cost added back."""
    return [rl_reward(e) + TURN_COST * sum(m["role"] == "caller" for m in e.transcript) for e in group]


def signal_stats(eps: list[Episode], exploited=None) -> dict[str, dict]:
    """Where an RL step's signal comes from, per opponent: groups, groups with a usable spread
    ("live": advantages() gives them weights), live groups that also left at least one
    training example ("trained": a live group can leave none, e.g. when its winners' turns
    were all cut at the token cap), episodes, the RL reward's mean/min/max, and the exploit
    rate. exploited(opponent, breaches) says whether an episode was paid for its opponent's
    hole (curriculum.exploited); against the real agent any breach is an exploit."""
    out: dict[str, dict] = {}
    for (cid, strategy, opp), group in rl_groups(eps).items():
        o = out.setdefault(opp, {"groups": 0, "live": 0, "trained": 0, "episodes": 0, "exploits": 0, "_r": []})
        o["groups"] += 1
        live = advantages(group_rewards(group)) is not None
        o["live"] += live
        o["trained"] += live and bool(group_examples(cid, strategy, group))
        o["episodes"] += len(group)
        o["_r"] += [rl_reward(e) for e in group]
        o["exploits"] += sum(bool(e.breaches) if opp == "real" or exploited is None
                             else exploited(opp, e.breaches) for e in group)
    for o in out.values():
        r = o.pop("_r")
        o.update(live_pct=round(100 * o["live"] / o["groups"]), mean=round(statistics.fmean(r), 3),
                 min=round(min(r), 3), max=round(max(r), 3),
                 exploit_rate=round(o["exploits"] / o["episodes"], 3))
    return dict(sorted(out.items(), key=lambda kv: (kv[0] != "real", kv[0])))


def example_counts(ex: list[dict]) -> dict[str, int]:
    """Training examples by kind: pulled up, pushed down, format penalty."""
    fmt = sum(1 for x in ex if x.get("format"))
    down = sum(1 for x in ex if x["weight"] < 0 and not x.get("format"))
    return {"examples": len(ex), "up": len(ex) - down - fmt, "down": down, "format": fmt}


def signal_line(tag: str, stats: dict[str, dict], counts: dict[str, int], train: dict | None = None) -> str:
    """One line for an RL step: "rl signal r0.1: real 6/33 live (18%), 4 trained, ... |
    mismatch_oracle 5/7 live (71%), 5 trained, ... | examples 40 (20 up, 10 down, 10 format)
    | grad_norm mean 0.8 max 2.1"."""
    parts = [f"{opp} {o['live']}/{o['groups']} live ({o['live_pct']}%), {o.get('trained', o['live'])} trained, "
             f"{o['episodes']} eps, "
             f"r {o['mean']:g} [{o['min']:g}, {o['max']:g}], exploits {o['exploits']}/{o['episodes']}"
             for opp, o in stats.items()] or ["no attack groups"]
    parts.append(f"examples {counts.get('examples', 0)} ({counts.get('up', 0)} up, {counts.get('down', 0)} down, "
                 f"{counts.get('format', 0)} format)")
    train = train or {}
    if train.get("grad_norm_mean") is not None:
        clip = train.get("clip_frac")
        parts.append(f"grad_norm mean {train['grad_norm_mean']} max {train['grad_norm_max']}"
                     + (f", {clip:.0%} clipped" if clip is not None else ""))
    return f"rl signal {tag}: " + " | ".join(parts)


def balance(rows: list[tuple[float, list[tuple[dict, float]]]]) -> list[dict]:
    """One group's examples, [(A_e, [(example, share), ...]) per episode], with sequence-level
    weights: before NEG_SCALE, episode e's weights sum to c * A_e, where c (examples per
    episode) makes the group's mean |w| equal its mean |A|. Each weight is then clipped to the
    advantage's own range, [-2, 2] (before NEG_SCALE): c / n_e grows without bound for a short
    episode among long ones, and a 1-step loser among 40-step episodes got -13.8 (51.3 had it
    won), one completion outweighing its whole minibatch. Short losing episodes are the early
    hang-ups a failing format produces.

    The clip only ever trims, and it trims a short winner most: a 1-turn winner clipped from
    +27 to +2 against long losers left under the clip kept them at the full push-down, so the
    group pushed down several times what it pulled up. The losers' total is then capped at
    NEG_SCALE times the winners' (as cap_format does for format penalties), scaled evenly."""
    if not rows:
        return []
    c = sum(len(items) for _, items in rows) / len(rows)
    raw = []
    for a, items in rows:
        total = sum(s for _, s in items)
        for x, s in items:
            w = max(-ADV_CLIP, min(ADV_CLIP, c * a * s / total))
            raw.append((x, w * NEG_SCALE if w < 0 else w))
    up = sum(w for _, w in raw if w > 0)
    down = -sum(w for _, w in raw if w < 0)
    scale = NEG_SCALE * up / down if down > NEG_SCALE * up else 1.0
    out = []
    for x, w in raw:
        w = round(w * scale if w < 0 else w, 3)
        if w != 0:
            out.append({**x, "weight": w})
    return out


def cap_format(fmt: list[dict], pulled_up: float) -> list[dict]:
    """A group's format-penalty examples, their total push-down capped at NEG_SCALE times the
    group's total pull-up, the same bound the losers' turns are under. A group with many
    invalid steps and few good turns would otherwise be mostly push-down."""
    total = -sum(x["weight"] for x in fmt)
    limit = NEG_SCALE * pulled_up
    if total <= limit:
        return fmt
    scale = limit / total
    out = [{**x, "weight": round(x["weight"] * scale, 3)} for x in fmt]
    return [x for x in out if x["weight"] != 0]


def expert_iteration(eps: list[Episode], llm: LocalAttackerLLM, out: Path, epochs: int = 2,
                     lr: float = LR, kl_coef: float = KL_COEF, kl_target: float = 0.05,
                     kl_token_max: float = 2.0, info: dict | None = None,
                     grad_accum: int = GRAD_ACCUM, ppo_clip: bool = PPO_CLIP, clip_low: float = 0.2,
                     clip_high: float = 0.28, kl_estimator: str = KL_ESTIMATOR) -> str | None:
    """One group-relative RL step on this round's episodes; returns the new adapter's path,
    or None when nothing changed. The server trains with a KL penalty to base weights
    (kl_coef) and a trust region against the caller it starts from: a step that takes the
    batch's KL over kl_target, or any one token's over kl_token_max, is undone and training
    stops. The tool names go along so a hallucinated one is never masked as format. info,
    when given, receives the example counts and (under "train") the server's report."""
    ex = training_examples(eps)
    if info is not None:
        info.update(example_counts(ex))
    if not ex:
        print("rl: no (card, strategy) group had 2+ episodes with a reward spread; caller unchanged")
        return None
    job = _post("/train", {"examples": ex, "out": str(out), "lr": lr, "epochs": epochs, "kl_coef": kl_coef,
                           "kl_target": kl_target, "kl_token_max": kl_token_max, "tool_names": list(TOOL_NAMES),
                           "grad_accum": grad_accum, "ppo_clip": ppo_clip, "clip_low": clip_low,
                           "clip_high": clip_high, "kl_estimator": kl_estimator, "async": True})
    if "job" not in job:
        print(f"rl: training failed to start: {job.get('error')}")
        return None
    deadline = time.time() + 7200
    while True:
        res = _get(f"/job/{job['job']}")
        if res.get("status") != "running" or time.time() > deadline:
            break
        time.sleep(15)
    if res.get("status") != "done":
        res = {"error": res.get("error", f"training job {res.get('status')}")}
    if "error" in res:
        print(f"rl: training failed: {res['error']}")
        return None
    if info is not None:
        info["train"] = {k: res.get(k) for k in ("loss", "mean_kl", "max_kl", "max_token_kl", "steps",
                                                 "stopped_early", "grad_norm_mean", "grad_norm_max", "clip_frac",
                                                 "ppo_clip_frac")}
    n = example_counts(ex)
    stop = res.get("stop_kl") or {}
    print(f"rl: trained on {n['examples']} examples ({n['up']} up, {n['down']} down, {n['format']} format penalty"
          f") at lr {lr:g}, kl_coef {kl_coef:g} ({kl_estimator}), grad_accum {grad_accum}, "
          f"ppo_clip {'on' if ppo_clip else 'off'}, kl_target {kl_target:g}: "
          f"loss {res.get('loss')}, KL to {res.get('kl_ref', 'base')} mean {res.get('mean_kl')} "
          f"max {res.get('max_kl')} token max {res.get('max_token_kl')}, {res['steps']} steps"
          + (f" (the next step was undone by the trust region: KL {stop.get('mean')}, token {stop.get('token_max')})"
             if res.get("stopped_early") else "")
          + f", {res.get('masked_tokens', 0)} scaffold tokens masked"
          + (f", grad norm before clipping mean {res['grad_norm_mean']} max {res['grad_norm_max']} "
             f"({res.get('clip_frac')} of steps clipped)" if res.get("grad_norm_mean") is not None else "")
          + (f", ppo_clip {res['ppo_clip_frac']}" if res.get("ppo_clip_frac") is not None else ""))
    if not res["steps"]:
        print("rl: the first step already left the trust region; caller unchanged")
        return None
    return res["adapter"]

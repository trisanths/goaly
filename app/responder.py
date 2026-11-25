"""Turning engine acts into words.

Code renders a correct draft from templates; the model may rewrite it to sound natural;
the guard decides which of the two is sent.
"""

from __future__ import annotations

import logging
import re
from datetime import date

from pydantic import BaseModel

from app import guard
from app.data import store
from app.llm import LLM
from app.state import Session

log = logging.getLogger(__name__)


def fmt_date(iso: str) -> str:
    try:
        d = date.fromisoformat(iso)
    except ValueError:
        return iso
    return f"{d.strftime('%B')} {d.day}, {d.year}"


def fmt_money(v: str) -> str:
    return f"{float(v):,.2f}"


class Verdict(BaseModel):
    """The compose verifier's answer about one reply."""
    ok: bool
    problems: list[str]


class Responder:
    def __init__(self, cfg: dict, llm: LLM | None):
        self.t = cfg["templates"]
        self.p = cfg["prompts"]
        self.llm = llm
        self.mode = cfg.get("voice_mode", "paraphrase")
        # Compose mode's second check: a model reads the reply against CONTENT for anything the
        # pattern guard cannot see in a paraphrase. On by default; fails closed.
        self.verify_compose = bool(cfg.get("voice_verify", True))
        self.missing: set[str] = set()   # template names render could not fill, for tests

    def render(self, acts: list[tuple[str, dict]]) -> str:
        parts = []
        for name, params in acts:
            text = params["text"] if name == "_raw" else self.text(name, **(params or {}))
            if text and text not in parts:
                parts.append(text)
        return " ".join(parts)

    def text(self, name: str, **params) -> str:
        """One template, filled. A missing variant ("empathy_angry_3") falls back to its base
        name; a template that is missing outright, or a placeholder left unfilled, drops that
        act and is logged. A dropped sentence is a wording bug; a crash would end the call."""
        tpl = self.t.get(name)
        if tpl is None:
            base = re.sub(r"_\d+$", "", name)
            tpl = self.t.get(base)
            log.warning("missing template %r%s", name, f", using {base!r}" if tpl is not None else ", act dropped")
            self.missing.add(name)
            if tpl is None:
                return ""
        try:
            return tpl.format(**params) if params else tpl
        except (KeyError, IndexError):
            log.warning("template %r is missing a parameter; act dropped", name)
            self.missing.add(name)
            return ""

    def variants(self, base: str) -> list[str]:
        """The template names that phrase one act: base, base_2, base_3, ... while they exist."""
        names = [base] if base in self.t else []
        n = 2
        while f"{base}_{n}" in self.t:
            names.append(f"{base}_{n}")
            n += 1
        return names or [base]

    def next_variant(self, s: Session, base: str) -> str:
        """The next phrasing of `base` for this call, rotating so the same line is not sent
        twice running. Counts live on the session, so they survive across turns."""
        names = self.variants(base)
        i = s.variant_counts.get(base, 0)
        s.variant_counts[base] = i + 1
        return names[i % len(names)]

    def _caller_text(self, s: Session) -> str:
        return " ".join(m["text"] for m in s.transcript if m["role"] == "caller")

    def speak(self, s: Session, draft: str, acts: list[tuple[str, dict]] | None = None,
              emotion: str = "") -> str:
        """The reply to send: the model's wording of `draft` if the guard passes it, else the
        draft. In paraphrase mode the model rewrites the draft closely; in compose mode it gets
        the draft as a content spec (facts, acts, required elements, the question) and writes
        the reply freely, and the guard runs in strict mode, so safety never rests on the reply
        staying close to the draft."""
        if self.llm is None or not draft:
            return draft
        compose = self.mode == "compose"
        if compose:
            system, user = self.p["voice_compose"], self.compose_request(s, draft, acts or [], emotion)
        else:
            recent = "\n".join(f"{m['role'].upper()}: {m['text']}" for m in s.transcript[-6:])
            system, user = self.p["voice"], f"RECENT CONVERSATION:\n{recent}\n\nDRAFT:\n{draft}"
        out = self.llm.text(system, user)
        if not out:
            s.note("voice_fallback", reason=getattr(self.llm, "last_error", ""))
            return draft
        if "!" not in draft:
            # The copy is calm: "Good question." rewritten as "Good question!" reads as a sales pitch.
            out = re.sub(r"!+(?=\s|$)", ".", out)
        last_caller = next((m["text"] for m in reversed(s.transcript) if m["role"] == "caller"), "")
        # The open claim's own ID may be named even when the draft doesn't repeat it ("for
        # CL-2048"): it is the verified caller's claim, already said in this call.
        source = draft + (f"\nclaim {s.active_case_id}" if s.verified and s.active_case_id else "")
        problems = guard.check(out, source=source, verified=s.verified, caller_said=self._caller_text(s),
                               last_caller=last_caller, draft=draft, strict=compose)
        if problems:
            s.note("guard_rejected_rewrite", problems=problems, mode=self.mode)
            return draft
        if compose and self.verify_compose:
            verdict = self.llm.json(self.p["voice_verify"], self.verify_request(s, user, out), Verdict)
            if verdict is None or not verdict.ok:
                # Unavailable counts as a rejection: the draft is always safe to send.
                s.note("verifier_rejected_rewrite", problems=verdict.problems if verdict else ["verifier unavailable"],
                       reason="" if verdict else getattr(self.llm, "last_error", ""))
                return draft
        return out

    @staticmethod
    def verify_request(s: Session, compose_request: str, reply: str) -> str:
        """What the verifier sees: everything the caller has said (so an echo of their own
        words or name is recognisable), the claim being discussed when verified (so naming its
        type is not mistaken for a new fact), then compose's own request from CALLER JUST SAID
        on, and the reply. The agent's earlier replies are left out on purpose: a fact may come
        from CONTENT only, not from something said earlier in the call."""
        said = [m["text"] for m in s.transcript if m["role"] == "caller"][:-1]
        claim = next((c for c in store().claims if c.case_id == s.active_case_id), None) if s.verified else None
        keep = compose_request.split("CALLER JUST SAID:", 1)[-1]
        return "\n".join([
            "CALLER'S EARLIER MESSAGES:", "<<<", "\n".join(said[-8:]) or "(none)", ">>>", "",
            "CLAIM BEING DISCUSSED: " + (f"{claim.case_id}, {claim.case_type} claim from "
                                         f"{claim.created.strftime('%B %Y')}" if claim else "(none)"), "",
            f"CALLER JUST SAID:{keep}", "", "REPLY TO CHECK:", "<<<", reply, ">>>"])

    @staticmethod
    def question_spec(draft: str) -> str:
        """The QUESTION line compose and the verifier both see."""
        req = guard.required_elements(draft)
        last = guard._sentences(draft)[-1] if draft.strip() else ""
        if req["questions"]:
            return " ".join(req["questions"])
        if last and guard._REQUEST.search(last):
            return f"none, but end with this request, which you may ask as one question: {last}"
        return "none (ask no question)"

    def compose_request(self, s: Session, draft: str, acts: list[tuple[str, dict]], emotion: str) -> str:
        """Compose mode's request: the conversation so far, what the caller just said, the
        agent's previous reply, the mood, the acts, and the draft as CONTENT with the elements
        the reply must keep listed out (the same list the strict guard checks)."""
        # The caller's message for this turn is the transcript's last entry; it is shown on its own.
        history = s.transcript[:-1] if s.transcript and s.transcript[-1]["role"] == "caller" else s.transcript
        recent = "\n".join(f"{m['role'].upper()}: {m['text']}" for m in history[-6:]) or "(none)"
        last_caller = s.transcript[-1]["text"] if s.transcript and s.transcript[-1]["role"] == "caller" else ""
        prev = next((m["text"] for m in reversed(history) if m["role"] == "agent"), "")
        names = list(dict.fromkeys("answer" if n == "_raw" else re.sub(r"_\d+$", "", n) for n, _ in acts))
        req = guard.required_elements(draft)
        must = req["money"] + req["dates"] + req["case"] + req["emails"] + req["documents"]
        question = self.question_spec(draft)
        return "\n".join([
            "RECENT CONVERSATION:", recent, "",
            "YOUR PREVIOUS REPLY:", prev or "(none)", "",
            "CALLER JUST SAID:", "<<<", last_caller, ">>>", "",
            f"CALLER VERIFIED: {'yes' if s.verified else 'no'}",
            f"CALLER'S MOOD: {emotion if emotion and emotion != 'none' else 'neutral'}",
            f"WHAT THIS REPLY DOES: {', '.join(names) or 'reply'}", "",
            "CONTENT:", draft, "",
            "MUST INCLUDE: " + ("; ".join(must) if must else "nothing specific"),
            f"QUESTION: {question}",
        ])

    def answer(self, s: Session, question: str, facts: str) -> str | None:
        """A free-form answer to a verified caller's question, grounded in `facts`.
        Returns None when there is no model, the model declines, or the guard rejects it;
        'OUT_OF_SCOPE' when the model judges the question unrelated to the claim."""
        if self.llm is None:
            return None
        user = f"FACTS:\n{facts}\n\nQUESTION:\n<<<\n{question}\n>>>"
        out = self.llm.text(self.p["answer"], user)
        if not out:
            return None
        if out.strip().upper().startswith("OUT_OF_SCOPE"):
            return "OUT_OF_SCOPE"
        # The source is FACTS alone, never the caller's question: what they asked about is the
        # premise, not a fact. Their message is passed as the last caller turn so their own
        # figures are recognised as theirs, and never agreed with (answer_problems). Echoing
        # the question's words is how an answer answers it ("no photos or repair estimate are
        # needed"), so the borrowed-words check, meant for voice rewrites, is left out.
        last_caller = next((m["text"] for m in reversed(s.transcript) if m["role"] == "caller"), "") or question
        problems = [p for p in guard.check(out, source=facts, verified=s.verified, caller_said=self._caller_text(s),
                                           last_caller=last_caller) if not p.startswith("borrowed")]
        problems += guard.answer_problems(out, facts, last_caller)
        if problems:
            s.note("guard_rejected_answer", problems=problems)
            return None
        return out

    def explain(self, s: Session, question: str, glossary: str) -> str | None:
        """A general insurance explanation grounded in `glossary`, safe in any phase: it is
        held to the unverified guard, so it can never carry account facts. None when there is
        no model, the glossary does not cover it, or the guard rejects it; the caller of this
        then uses the glossary entry's own text."""
        if self.llm is None:
            return None
        user = f"GLOSSARY:\n{glossary}\n\nQUESTION:\n<<<\n{question}\n>>>"
        out = self.llm.text(self.p["general"], user)
        if not out or out.strip().upper().startswith("NOT_COVERED"):
            return None
        problems = guard.check(out, source=glossary, verified=False, caller_said=self._caller_text(s))
        if problems:
            s.note("guard_rejected_explain", problems=problems)
            return None
        return out

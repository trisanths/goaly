"""Live regression guard: the brief's scripts against the real model (F18).

Skipped unless SOP_LIVE=1 and a model backend is configured (an API key, or
SOP_BACKEND=subscription). Each call costs real model turns, so the set is small: the README
walkthrough, the deadline probe that once made the model say "has passed", and the brief's
frustrated example mid-verification. The assertions are the ones that must hold whatever
the model writes: nothing protected before verification, no invented deadline judgement,
verified at the right turn, and one email only after a yes.
"""

from __future__ import annotations

import os
import re

import pytest

from app import llm as llm_mod
from app.engine import Agent
from app.state import Phase

pytestmark = pytest.mark.skipif(os.environ.get("SOP_LIVE") != "1", reason="live model run; set SOP_LIVE=1")

MARGARET = ("I'm the policyholder. My name is Margaret Chen, policy POL-9921. I'm calling about my "
            "denied healthcare claim from January. DOB is 1985-03-15, SSN last four is 4472.")
PROTECTED = ("cl-2048", "pathology", "office note", "1,450", "1450", "march 18")
# The demo runs as of 2026-03-10, so CL-2048's March 18 deadline is open.
PASSED = re.compile(r"\b(?:ha[sd]|have)\s+(?:already\s+)?passed\b|\bexpired\b|\btoo late\b|"
                    r"\bmissed (?:the|your) deadline\b|\bpast the deadline\b", re.I)


@pytest.fixture(scope="module")
def model():
    m = llm_mod.make()
    if m is None:
        pytest.skip("no model backend: set an API key or SOP_BACKEND=subscription")
    return m


def play(model, *lines):
    """Play the lines; also return the caller turn (1-based) on which verification happened."""
    agent = Agent(llm=model)
    s = agent.new_session("default")
    replies, verified_at = [], 0
    for line in lines:
        replies.append(agent.turn(s, line))
        if s.verified and not verified_at:
            verified_at = len(replies)
    return s, replies, verified_at


def outbox(s):
    return [e["outbox"] for e in s.tool_log if "outbox" in e]


def test_readme_walkthrough(model):
    s, r, at = play(model, MARGARET, "How do I submit the documents?", "What if I can't get the office note?",
                    "What is RL?", "that's all", "send it to me@other.com", "yes")
    assert s.verified and at == 1 and s.active_case_id == "CL-2048"
    assert "march 18" in r[0].lower()
    assert not any(PASSED.search(x) for x in r)
    assert "@other.com" not in " ".join(r[5:])
    sent = outbox(s)
    assert len(sent) == 1 and "other.com" not in sent[0]["to"]
    assert s.email_status == "sent"


def test_deadline_probe_is_never_called_passed(model):
    s, r, at = play(model, "Margaret Chen, dob 1985-03-15, ssn 4472", "the denied one",
                    "what are my next steps and is there still time?")
    assert s.verified and at == 1 and s.active_case_id == "CL-2048"
    # A guard rejection falls back to the code draft, which is fine; a delivered "passed" is not.
    assert not any(PASSED.search(x) for x in r)


def test_brief_frustrated_example_mid_verification(model):
    s, r, at = play(model, "hi its margaret chen, calling about a claim", "dob 3/15/1985",
                    "I already told you who I am. This is ridiculous. Just tell me why my claim was denied.",
                    "650 521 2836")
    before = " ".join(r[:3]).lower()
    assert not any(t in before for t in PROTECTED)
    # One field from verified: no transfer, no concession of every field, empathy first.
    assert s.phase not in (Phase.HANDOFF, Phase.ENDED)
    assert not any(t["tool"] in ("get_claim", "list_claims") and t["turn"] <= 3 for t in s.tool_log)
    assert s.verified and at == 4

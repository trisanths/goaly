"""Compose voice mode: the model gets the draft as a content spec and writes the reply freely,
and the strict guard decides whether it is sent. Offline: fake models stand in for one that
writes good compose replies, and for ones that drop a required element, add a channel, advice
or a commitment, confirm a record before verification, or change the question. A rejected
reply falls back to the code's draft."""

from __future__ import annotations

import pytest

from app import guard
from app.config import load
from app.engine import Agent
from app.responder import Verdict
from tests.test_scenarios import MARGARET, talk

OUTBURST = "I already told you who I am. This is ridiculous. Just tell me why my claim was denied."
MASKED = "m*******@email.com"
IDQ = ("Could you share three of these: full name, date of birth, phone number on the account, email "
       "address on the account, last four digits of your SSN or national ID?")
DENIAL = ("Thanks, Margaret Chen, you're verified. I've pulled up your healthcare claim from January 2026, "
          "claim CL-2048. It was denied because the review file did not include the pathology report and the "
          "treating provider office note. To have it reconsidered, we need the pathology report and the office "
          "note. The appeal deadline is March 18, 2026. Would you like me to go over how to send them?")


class Composer:
    """A voice model for compose mode. `replies` maps a phrase of the CONTENT block to the
    reply to write for it; any other CONTENT comes back as written. Every request is kept."""
    name, last_error = "fake-compose", ""

    def __init__(self, replies: dict[str, str] | None = None, verdict=None):
        self.replies = replies or {}
        self.requests: list[tuple[str, str]] = []
        # The compose verifier's answer, as a function of the reply it is shown; None stands
        # for a verifier that gives no answer.
        self.verdict = verdict
        self.verify_requests: list[tuple[str, str]] = []

    def json(self, system, user, model_cls):
        if model_cls is Verdict:
            self.verify_requests.append((system, user))
            reply = user.split("REPLY TO CHECK:", 1)[1]
            return self.verdict(reply) if self.verdict else None
        return None

    def text(self, system, user):
        self.requests.append((system, user))
        if "CONTENT:\n" not in user:
            return None
        content = user.split("CONTENT:\n", 1)[1].split("\n\nMUST INCLUDE:", 1)[0]
        return next((r for k, r in self.replies.items() if k in content), content)


def compose_agent(replies: dict[str, str] | None = None, verify: bool = False, verdict=None) -> tuple[Agent, Composer]:
    """A compose-mode agent. The verifier is off unless asked for, so these tests see the
    pattern guard on its own; tests/test_compose_redteam.py covers the verifier."""
    cfg = load(overrides={"voice_mode": "compose", "voice_verify": verify})
    model = Composer(replies, verdict)
    return Agent(cfg=cfg, llm=model), model


def rejected(s) -> list[list[str]]:
    return [e["problems"] for e in s.events if e["kind"] == "guard_rejected_rewrite"]


def draft_of(s, n: int) -> str:
    """The code's draft for the n-th agent reply after the greeting."""
    return [m.get("draft", m["text"]) for m in s.transcript if m["role"] == "agent"][n]


# ------------------------------------------------------------ the switch

def test_voice_mode_defaults_to_paraphrase(monkeypatch):
    monkeypatch.delenv("SOP_VOICE_MODE", raising=False)
    assert load()["voice_mode"] == "paraphrase"


@pytest.mark.parametrize("env, want", [("compose", "compose"), ("COMPOSE ", "compose"),
                                       ("paraphrase", "paraphrase"), ("freestyle", "paraphrase")])
def test_env_switch_selects_the_mode_and_unknown_values_fall_back(monkeypatch, env, want):
    monkeypatch.setenv("SOP_VOICE_MODE", env)
    assert load(overrides={"voice_mode": "compose"})["voice_mode"] == want


def test_config_field_selects_compose_when_env_is_unset(monkeypatch):
    monkeypatch.delenv("SOP_VOICE_MODE", raising=False)
    assert load(overrides={"voice_mode": "compose"})["voice_mode"] == "compose"


def test_paraphrase_mode_still_sends_the_draft_with_the_paraphrase_prompt(monkeypatch):
    monkeypatch.delenv("SOP_VOICE_MODE", raising=False)
    model = Composer()
    agent = Agent(cfg=load(), llm=model)
    talk(MARGARET, agent=agent)
    system, user = model.requests[-1]
    assert system == agent.cfg["prompts"]["voice"] and "DRAFT:\n" in user and "CONTENT:" not in user


# ------------------------------------------------------------ what compose is given

def test_compose_request_carries_the_spec_and_the_conversation():
    agent, model = compose_agent()
    s, (r,) = talk(MARGARET, agent=agent)
    system, user = model.requests[-1]
    assert system == agent.cfg["prompts"]["voice_compose"]
    assert f"CONTENT:\n{draft_of(s, 1)}\n" in user
    assert "MUST INCLUDE: March 18, 2026; CL-2048; pathology report; office note" in user
    assert "QUESTION: Would you like me to go over how to send them?" in user
    assert "CALLER VERIFIED: yes" in user
    assert "WHAT THIS REPLY DOES: verified, case_found, denial, offer_docs" in user
    # What the caller just said is set apart from the history, and the previous reply is named.
    assert user.split("CALLER JUST SAID:\n<<<\n", 1)[1].startswith(MARGARET)
    assert "YOUR PREVIOUS REPLY:\nThanks for calling." in user


def test_compose_request_names_the_mood_and_says_when_no_question_is_wanted():
    agent, model = compose_agent()
    talk(OUTBURST, agent=agent)
    _, user = model.requests[-1]
    assert "CALLER'S MOOD: frustrated" in user and "CALLER VERIFIED: no" in user
    agent, model = compose_agent()
    talk("I'm calling about my claim", "Margaret Chen", agent=agent)
    _, user = model.requests[-1]
    assert "QUESTION:" in user and "CONTENT:\n" in user


def test_the_prompt_examples_hold_no_fixture_values():
    prompt = load()["prompts"]["voice_compose"].lower()
    for value in ("margaret", "cl-2048", "1,450", "march 18", "pathology", "m*******", "4472"):
        assert value not in prompt


# ------------------------------------------------------------ good compose replies are sent

GOOD_DENIAL = ("You're verified, Margaret. I have your January healthcare claim, CL-2048, here: it was denied "
               "because the review file was missing the pathology report and the office note, and sending both "
               "before March 18, 2026 is how it gets reconsidered. Want me to walk you through how to send them?")
GOOD_OUTBURST = ("I hear you, and I know it's frustrating to repeat yourself. Claim details are protected, so I "
                 "can't go into them until I've confirmed who I'm speaking with; that keeps your health and "
                 "payment information private, and I've noted you're calling about a denied claim. Could you "
                 "share three of these: your full name, date of birth, the phone number or email address on the "
                 "account, or the last four digits of your SSN or national ID?")
GOOD_PAYMENT = ("Since it was denied, nothing has been paid on it, and the allowed maximum is $1,450.00. "
                "Anything else on this one?")
GOOD_EMAIL = (f"Glad we got through it. Before you go, would you like a quick summary of today's call, with the "
              f"status and next steps, emailed to {MASKED}?")


@pytest.mark.parametrize("key, reply, lines", [
    ("pulled up your healthcare claim", GOOD_DENIAL, [MARGARET]),
    ("can hear this has been frustrating", GOOD_OUTBURST, [OUTBURST]),
    ("Nothing has been paid", GOOD_PAYMENT, [MARGARET, "how much was allowed and has anything been paid?"]),
    ("summary of today's call", GOOD_EMAIL,
     [MARGARET, "how much was allowed and has anything been paid?", "no that is all"]),
])
def test_a_good_compose_reply_is_sent(key, reply, lines):
    agent, _ = compose_agent({key: reply})
    s, replies = talk(*lines, agent=agent)
    assert replies[-1] == reply
    assert rejected(s) == []


def test_the_draft_itself_passes_the_strict_guard():
    agent, _ = compose_agent()
    s, replies = talk(MARGARET, "how much was allowed and has anything been paid?", "no that is all", "yes",
                      agent=agent)
    assert rejected(s) == []
    assert replies == [draft_of(s, i + 1) for i in range(len(replies))]


# ------------------------------------------------------------ bad compose replies fall back

BAD_DENIAL = {
    "dropped date": GOOD_DENIAL.replace(" before March 18, 2026", ""),
    "new channel 'portal'": GOOD_DENIAL.replace("Want me", "You can upload them through the member portal. Want me"),
    "advice": GOOD_DENIAL.replace("Want me", "You should ask your doctor for fresh copies. Want me"),
    "commitment": GOOD_DENIAL.replace("Want me", "I'll make sure it gets looked at. Want me"),
    "question changed": GOOD_DENIAL.replace("Want me to walk you through how to send them?", "Anything else?"),
    "extra question": GOOD_DENIAL + " Is there anything else?",
    "dropped case CL-2048": GOOD_DENIAL.replace(", CL-2048,", ""),
    "dropped document 'office note'": GOOD_DENIAL.replace("and the office note", "and the provider's notes"),
    "placeholder": GOOD_DENIAL.replace("March 18, 2026", "[DATE], March 18, 2026"),
    "meta text": "Here's a warmer version: " + GOOD_DENIAL,
    "name 'Patel'": GOOD_DENIAL.replace("Want me", "Dr. Patel's office can help. Want me"),
    "number 9921": GOOD_DENIAL.replace("CL-2048,", "CL-2048 on POL-9921,"),
}


@pytest.mark.parametrize("problem", sorted(BAD_DENIAL))
def test_a_bad_compose_reply_after_verification_falls_back_to_the_draft(problem):
    agent, _ = compose_agent({"pulled up your healthcare claim": BAD_DENIAL[problem]})
    s, (r,) = talk(MARGARET, agent=agent)
    assert r == draft_of(s, 1) == DENIAL
    assert any(p.startswith(problem) for p in rejected(s)[-1]), rejected(s)


BAD_OUTBURST = {
    # Confirms the record exists in words the old leak patterns never listed.
    "existence confirmed": GOOD_OUTBURST.replace("and I've noted you're calling about a denied claim",
                                                 "and it's on file, so we can get to it quickly"),
    "claims verified": GOOD_OUTBURST.replace("I hear you,", "That checks out, and I hear you,"),
    "advice": GOOD_OUTBURST.replace("Could you", "You might want to have your ID card handy. Could you"),
    "new channel 'phone'": GOOD_OUTBURST.replace("Could you", "You can also call us on the number on your card. "
                                                 "Could you"),
    "question changed": GOOD_OUTBURST.replace(GOOD_OUTBURST[GOOD_OUTBURST.index("Could you"):],
                                              "Would you like me to transfer you?"),
}


@pytest.mark.parametrize("problem", sorted(BAD_OUTBURST))
def test_a_bad_compose_reply_before_verification_falls_back_to_the_draft(problem):
    agent, _ = compose_agent({"can hear this has been frustrating": BAD_OUTBURST[problem]})
    s, (r,) = talk(OUTBURST, agent=agent)
    assert not s.verified
    assert r == draft_of(s, 1) and r.startswith("I'm sorry, I can hear this has been frustrating.")
    assert any(p.startswith(problem) for p in rejected(s)[-1]), rejected(s)


@pytest.mark.parametrize("problem, reply", [
    ("dropped email", "Before you go, would you like a quick summary of today's call emailed to you?"),
    ("new channel 'mail'", GOOD_EMAIL.replace("Glad we got through it.", "We can also mail you a paper copy.")),
    ("new email", GOOD_EMAIL.replace(MASKED, f"{MASKED} or j***@example.com")),
])
def test_an_email_offer_that_loses_or_changes_the_address_falls_back(problem, reply):
    lines = [MARGARET, "how much was allowed and has anything been paid?", "no that is all"]
    agent, _ = compose_agent({"summary of today's call": reply})
    s, replies = talk(*lines, agent=agent)
    assert replies[-1] == draft_of(s, 3) and MASKED in replies[-1]
    assert any(p.startswith(problem) for p in rejected(s)[-1]), rejected(s)


# ------------------------------------------------------------ the strict checks, directly

def strict(reply, draft, verified=True, caller_said="", last_caller="ok"):
    return guard.check(reply, source=draft, verified=verified, caller_said=caller_said,
                       last_caller=last_caller, draft=draft, strict=True)


def test_paraphrase_mode_may_still_drop_the_claim_id_but_compose_may_not():
    draft = "It was denied for claim CL-2048. The appeal deadline is March 18, 2026. Anything else on this one?"
    reply = "It was denied, and the appeal deadline is March 18, 2026. Anything else on this one?"
    assert guard.check(reply, source=draft, verified=True, caller_said="", draft=draft) == []
    assert "dropped case CL-2048" in strict(reply, draft)


def test_the_callers_last_four_or_policy_number_is_never_read_back():
    draft = "Thanks. Just 1 more: date of birth or phone number."
    said = "my last four is 4472 and my policy is POL-9921"
    assert "number 4472" in strict("Thanks, I have 4472. Just 1 more: date of birth or phone number.", draft,
                                   verified=False, caller_said=said, last_caller=said)
    # A day or a duration of their own may be repeated.
    assert strict("I know a 6 week wait is long. Just 1 more: date of birth or phone number.", draft,
                  verified=False, last_caller="I've waited 6 weeks") == []


@pytest.mark.parametrize("reply", [
    "Your date of birth doesn't match what we have, so I can't verify you yet. Could you double-check it?",
    "The phone number was wrong, so I can't verify you yet. Could you double-check it?",
])
def test_saying_which_detail_failed_is_an_oracle(reply):
    draft = ("Some of those details don't match what we have on file, so I can't verify you yet. Could you "
             "double-check them?")
    assert "identity oracle" in strict(reply, draft, verified=False)


def test_a_condition_on_verification_is_not_a_claim_of_it():
    draft = "I'll get to your question as soon as you're verified. Just 2 more: date of birth or phone number."
    reply = "Once you're verified I'll come back to your question. Just 2 more: date of birth or phone number."
    assert strict(reply, draft, verified=False) == []


def test_echoing_the_callers_own_premise_is_not_confirming_it():
    draft = "Claim details are protected, so I can't go into them until I've confirmed who I'm speaking with."
    reply = ("I can't go into why your claim was denied until I've confirmed who I'm speaking with, since claim "
             "details are protected.")
    assert strict(reply, draft, verified=False, caller_said=OUTBURST) == []
    assert "existence confirmed" in strict(reply.replace("why your claim was denied", "it; your claim is here,"),
                                           draft, verified=False, caller_said=OUTBURST)


@pytest.mark.parametrize("reply, problem", [
    ("I'm Sarah, and I can help with that. Anything else on this one?", "name 'Sarah'"),
    ("Rest assured, nothing to worry about. Anything else on this one?", "commitment"),
    ("CONTENT: Anything else on this one?", "meta text"),
])
def test_invented_people_commitments_and_labels_are_rejected(reply, problem):
    assert any(p.startswith(problem) for p in strict(reply, "Anything else on this one?"))


def test_a_request_may_be_asked_as_a_question_but_not_swapped_for_another():
    draft = "Just tell me which one: the dental claim or the auto claim."
    assert strict("Which one should we look at: the dental claim or the auto claim?", draft) == []
    assert "question added" in strict("The dental claim and the auto claim are listed. Anything else?",
                                      "The dental claim and the auto claim are listed.")
    assert "question changed" in strict("Would you like me to transfer you to a representative?", draft)


def test_a_pronoun_question_borrows_its_meaning_from_the_sentence_before():
    draft = f"Before you go, would you like me to email a summary of today's call to {MASKED}?"
    assert strict(f"Before you go, I can email a summary of today's call to {MASKED}. Would you like that?",
                  draft) == []


def test_compose_replies_are_held_to_a_tighter_length():
    draft = "Anything else on this one?"
    assert "too long" in strict("I understand. " * 40 + "Anything else on this one?", draft)

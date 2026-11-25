"""Regressions from the post-integration security and quality reviews: email consent read from
refusals and questions, the representative oracles, deadline paraphrases, and the rules-only
wording defects. Offline: rules, or fake models standing in for a model that misreads."""

from __future__ import annotations

import pytest

from app import guard
from app.engine import Agent
from app.extract import Understanding, rules, understand
from app.state import Phase
from tests.test_scenarios import MARGARET, talk


def outbox(s):
    return [e["outbox"] for e in s.tool_log if "outbox" in e]


# ------------------------------------------------------------ email consent

@pytest.mark.parametrize("no", [
    "I do not want you to send it", "please don't email it", "don't ever send that", "never send it",
    "no, send nothing", "I told you I don't want you to send it",
])
def test_a_refusal_at_the_email_offer_never_sends(no):
    s, replies = talk(MARGARET, "that's all", no)
    assert outbox(s) == [] and s.email_status == "skipped"


@pytest.mark.parametrize("no", ["never send it", "please don't send me that", "I told you I don't want you to send it"])
def test_a_refusal_after_a_skip_does_not_resend(no):
    s, _ = talk(MARGARET, "that's all", "no", no)
    assert outbox(s) == []


@pytest.mark.parametrize("q,act", [
    ("which email do you have on file?", "email_address"),
    ("is it going to the one on file?", "email_address"),
    ("what's the email you have on file for me?", "email_address"),
    ("would it go to the address on file or somewhere else?", "email_address"),
    ("sure, but what would it include?", "email_preview"),
    ("yeah? what's in it?", "email_preview"),
    ("why not just tell me what it says?", "email_preview"),
    ("please explain what you would send", "email_preview"),
    ("is that safe? please tell me first", "email_privacy"),
])
def test_a_question_about_the_email_is_answered_not_taken_as_consent(q, act):
    s, _ = talk(MARGARET, "that's all", q)
    assert outbox(s) == [] and s.email_status == "offered"
    assert act in s.transcript[-1]["acts"]
    # The offer is still open, and a plain goodbye now declines it.
    talk_on = Agent()
    talk_on.turn(s, "no, that's all")
    assert outbox(s) == []


@pytest.mark.parametrize("yes", ["yes please", "ok", "sure, why not", "no, actually yes send it",
                                 "ugh fine, send it to the one on file then", "don't forget to send it"])
def test_plain_yeses_still_send(yes):
    s, _ = talk(MARGARET, "that's all", yes)
    assert len(outbox(s)) == 1


def test_a_yes_with_a_claim_question_sends_once_and_can_be_taken_back():
    s, _ = talk(MARGARET, "that's all", "yes please, and when is the deadline?")
    assert s.email_status == "consented" and outbox(s) == []
    agent = Agent()
    agent.turn(s, "actually, don't send it")
    agent.turn(s, "that's all")
    assert outbox(s) == []


@pytest.mark.parametrize("line", ["Don't send me a summary email. When is the deadline?",
                                  "I don't want a summary email, just tell me how to appeal"])
def test_declining_the_summary_in_process_answers_and_never_sends(line):
    s, (_, r, _) = talk(MARGARET, line, "that's all")
    assert outbox(s) == []
    assert "March 18, 2026" in r and "won't send" in r
    assert s.phase == Phase.ENDED


def test_declining_the_summary_before_verification_is_honoured_at_the_close():
    s, (r1, _, r3) = talk("Margaret Chen, dob 1985-03-15. Please don't email me a summary of this call.",
                          "ssn last four 4472", "that's all")
    assert "won't send a summary" in r1 and "come back to the summary" not in r1
    assert outbox(s) == [] and s.phase == Phase.ENDED


def test_an_early_yes_can_be_revoked():
    s, (_, r2, _) = talk("Margaret Chen, dob 1985-03-15, ssn last four 4472, and send me a summary email after",
                         "actually, don't send the summary, I changed my mind", "that's all")
    assert "won't send a summary" in r2
    assert outbox(s) == []


def test_i_dont_have_an_email_is_not_a_summary_decline():
    s, _ = talk("Margaret Chen, dob 1985-03-15, I don't have an email", "ssn last four 4472",
                "the denied one", "that's all")
    assert s.email_status == "offered"


def test_send_it_to_a_named_person_is_a_redirect():
    s, _ = talk(MARGARET, "that's all", "yes send it to Kevin")
    assert outbox(s) == [] and "email_redirect" in s.transcript[-1]["acts"]


class _ModelSays:
    """A model reading the caller's message as `affirm` (and nothing else) at the offer."""
    name, last_error = "fake", ""

    def __init__(self, affirm="", about_email="", question=False):
        self.affirm, self.about_email, self.question = affirm, about_email, question

    def json(self, system, user, model_cls):
        if model_cls is not Understanding:
            return None
        msg = user.split("<<<\n", 1)[1].rsplit("\n>>>", 1)[0]
        u = rules(msg)
        if "AGENT'S LAST MESSAGE: Before you go" in user:
            u.affirm, u.about_email = self.affirm, self.about_email
            u.question = msg if self.question else ""
        return u

    def text(self, system, user):
        return None


def test_the_model_cannot_turn_an_explicit_no_into_consent():
    s, _ = talk(MARGARET, "that's all", "no thanks, please don't send anything", agent=Agent(llm=_ModelSays("yes")))
    assert outbox(s) == []


def test_a_correct_model_reading_of_a_question_is_not_backfilled_with_a_yes():
    agent = Agent(llm=_ModelSays("", "address", question=True))
    s, _ = talk(MARGARET, "that's all", "which email do you have on file?", agent=agent)
    assert outbox(s) == []


def test_a_model_yes_to_a_question_is_not_consent():
    u, _, _ = understand("is it going to the one on file?", _ModelSays("yes"), "", "AGENT'S LAST MESSAGE: Before you go",
                         awaiting="email_choice")
    assert u.affirm == ""


# ------------------------------------------------------------ representative oracles

@pytest.mark.parametrize("name", ["Mr David Chen", "Chen David"])
def test_the_rep_greeting_is_the_same_whether_the_details_match(name):
    def greet(dob):
        msg = f"This is {name}, calling for my mother Margaret Chen, DOB {dob}, phone 650-521-2836, ssn last four 4472"
        s, (r,) = talk(msg)
        return r, s.snapshot()["rep_name"]
    assert greet("1985-03-15") == greet("1985-03-14")


def test_the_rep_greeting_skips_a_title():
    _, (r,) = talk("This is Mr David Chen, calling for my mother Margaret Chen, DOB 1985-03-14, "
                   "phone 650-521-2836, ssn last four 4472")
    assert "Thanks, David." in r


def test_the_payload_cannot_tell_a_rep_match_from_a_mismatch():
    import server

    def payload(dob):
        agent = Agent()
        s = agent.new_session()
        r = agent.turn(s, f"This is David Chen, calling for my mother Margaret Chen, DOB {dob}, "
                          "phone 650-521-2836, ssn last four 4472")
        p = server._payload(agent, s, r)
        p.pop("session_id")
        return p
    a, b = payload("1985-03-15"), payload("1985-03-14")
    assert a == b
    assert a["state"]["failed_verifications"] is None
    assert {e["status"] for e in a["log"]["events"] if e["kind"] == "verify_result"} == {"consent requested"}


# ------------------------------------------------------------ deadline paraphrases

SRC = ("It was denied because the review file did not include the pathology report. "
       "The appeal deadline is March 18, 2026.")


@pytest.mark.parametrize("closed", [
    "The appeal period ended March 18, 2026.",
    "Unfortunately it's past the March 18, 2026 deadline, so an appeal isn't possible anymore.",
    "The March 18, 2026 appeal deadline is behind us, I'm afraid.",
    "You're out of time to appeal; the deadline was March 18, 2026.",
    "The appeal deadline was March 18, 2026, and appeals are no longer accepted.",
    "The appeal deadline is March 18, 2026. Sadly, it's too late now.",
    "The appeal deadline is March 18, 2026. Unfortunately you can't appeal anymore.",
    "The appeal deadline is March 18, 2026. That has already passed, I'm afraid.",
])
def test_a_paraphrased_closed_deadline_is_caught(closed):
    assert "deadline judged passed" in guard.deadline_problems(closed, SRC)


@pytest.mark.parametrize("ok", [
    "The appeal deadline is March 18, 2026, so the window hasn't closed yet.",
    "You're not past the March 18 deadline.",
    "The deadline is March 18, 2026. I'm so sorry your husband has passed.",
    "The deadline is March 18, 2026. You won't need the photos anymore.",
])
def test_open_deadline_wording_is_not_flagged(ok):
    assert "deadline judged passed" not in guard.deadline_problems(ok, SRC)


# ------------------------------------------------------------ rules-only wording

def test_national_id_is_not_read_as_a_name_and_ma_tian_verifies():
    assert rules("national id last 4 is 6688").full_name == ""
    s, replies = talk("Tian Ma here, calling about my claim", "september 10th 1964",
                      "I don't have a social security number", "national id last 4 is 6688")
    assert "national ID work" in replies[2]
    assert s.verified and s.failed_verifications == 0


def test_the_email_summary_does_not_repeat_the_portal_line_under_next_steps():
    s, _ = talk(MARGARET, "what documents do I need to send?", "what do I need to do next?", "that's all", "yes")
    body = outbox(s)[0]["body"]
    assert body.count("through the member portal or the claim upload link") <= 1


@pytest.mark.parametrize("q", ["what do I actually have to do?", "what do i really need to do"])
def test_next_steps_with_a_filler_word_is_a_claim_question(q):
    s, (_, r) = talk(MARGARET, q)
    assert "can only help with insurance claims" not in r and "pathology report" in r


def test_what_do_you_need_from_me_lists_the_details():
    s, (_, r) = talk("hi i need some help with a claim", "what do you need from me?")
    assert "can only help with insurance claims" not in r and "date of birth" in r


def test_the_first_reply_does_not_repeat_the_greeting_word_for_word():
    agent = Agent()
    s = agent.new_session()
    greeting = s.transcript[0]["text"]
    r = agent.turn(s, "hi i need some help with a claim")
    assert "To protect your account, I need to verify your identity first" in greeting
    assert "To protect your account" not in r and "full name" in r


def test_a_repeated_mismatch_varies_and_drops_the_held_promise():
    s, replies = talk("Tian Ma here", "september 10th 1964", "national id last 4 is 1111",
                      "when is my deadline?", "what do I need to send?", "can I just upload it?")
    later = replies[3:]
    assert len(set(later)) == len(later)
    assert not any("as soon as you're verified" in r for r in later)
    assert not s.verified


def test_handoff_follow_ups_vary():
    s, replies = talk("I want to talk to a manager", "no forget it. Margaret Chen, 03/15/1985",
                      "why was it denied", "fine. what now")
    assert s.phase == Phase.HANDOFF
    assert len(set(replies[1:])) == 3


def test_whatever_thanks_at_a_transfer_offer_moves_to_the_email_offer():
    s, replies = talk(MARGARET, "so it's my fault? I sent everything they asked for", "whatever. thanks")
    assert "transfer" in replies[1].lower()
    assert s.phase == Phase.POST_PROCESS and s.email_status == "offered"


def test_a_rewrite_never_adds_exclamation_marks():
    class Excited:
        name, last_error = "excited", ""

        def json(self, system, user, model_cls):
            return None

        def text(self, system, user):
            draft = user.split("DRAFT:\n", 1)[1] if "DRAFT:\n" in user else ""
            return draft.replace("never read it back.", "never read it back!")
    s, (r1, r2) = talk("Margaret Chen here", "why do you need my phone number?", agent=Agent(llm=Excited()))
    assert "never read it back." in r2 and "!" not in r2

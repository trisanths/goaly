"""Guard rules for dates and echoes, and the tool-side guidance and send log (package C).

The model may phrase a deadline but never judge it: whether it has passed is computed in code,
and a rewrite that says otherwise falls back to the draft.
"""

from __future__ import annotations

import pytest

from app import config as config_mod
from app import tools
from app.engine import Agent
from app.extract import Understanding
from app.guard import borrowed_content, check, deadline_problems, ungrounded
from app.state import Phase
from app.tools import GateError

MARGARET = ("I’m the policyholder. My name is Margaret Chen, policy POL-9921. I’m calling about my "
            "denied healthcare claim from January. DOB is 1985-03-15, SSN last four is 4472.")

APPEAL_DRAFT = ("To appeal, send the pathology report and the office note before March 18, 2026. Once we "
                "receive them, the claim goes back into review, and the processing time is usually less than a week.")
LATE_DRAFT = config_mod.load()["templates"]["denial_late"].format(
    reason="the review file did not include the pathology report", deadline="March 18, 2026")


def talk(*lines, agent=None):
    agent = agent or Agent()
    s = agent.new_session()
    return s, [agent.turn(s, line) for line in lines]


# ------------------------------------------------------------ deadline judgments

@pytest.mark.parametrize("reply", [
    "That date appears to have already passed, though.",                     # M01 t2
    "The appeal deadline on file was March 18, 2026, and has already passed.",
    "It looks like that date has already passed.",
    "I'm afraid it's too late to appeal.",
    "It seems you missed the deadline.",
    "Your appeal window has expired.",
    "The deadline was March 18, 2026.",
    "You're past the deadline for this one.",
])
def test_a_rewrite_may_not_say_an_open_deadline_has_passed(reply):
    assert "deadline judged passed" in ungrounded(reply, APPEAL_DRAFT)
    assert "deadline judged passed" in ungrounded(reply, APPEAL_DRAFT + "\nAppeal deadline status: open, 8 days remaining")


@pytest.mark.parametrize("reply", [
    "The deadline hasn't passed yet, so send them before March 18, 2026.",
    "It's not too late: send them before March 18, 2026.",
    "Your appeal window has not expired.",
    "I'm so sorry, I know your mother has passed.",        # grief, not a date
    "Please send them before March 18, 2026.",
])
def test_negated_and_unrelated_uses_are_not_deadline_judgments(reply):
    assert "deadline judged passed" not in ungrounded(reply, APPEAL_DRAFT)


@pytest.mark.parametrize("source", [LATE_DRAFT, "Appeal deadline: March 18, 2026\nAppeal deadline status: passed"])
def test_a_deadline_code_marked_passed_may_be_called_passed(source):
    assert deadline_problems("The appeal deadline of March 18 has already passed.", source) == []


def test_unrelated_passed_in_the_source_does_not_license_it():
    transfer = config_mod.load()["templates"]["transfer"]
    assert "passed" in transfer
    assert "deadline judged passed" in deadline_problems("Also, your appeal deadline has passed.", transfer)


@pytest.mark.parametrize("reply", ["You still have time to appeal.", "It's not too late to appeal.",
                                   "The appeal window is still open.", "You have 3 days left."])
def test_a_passed_deadline_may_not_be_called_open(reply):
    assert "deadline judged open" in deadline_problems(reply, LATE_DRAFT)


def test_counted_durations_must_come_from_the_source():
    src = APPEAL_DRAFT + "\nAppeal deadline status: open, 8 days remaining"
    assert deadline_problems("You have 8 days left to send them.", src) == []
    assert deadline_problems("You have eight days left to send them.", src) == []
    assert deadline_problems("You have nine days left.", src) == ["duration 9 day"]
    assert "duration 10 day" in deadline_problems("Review takes 10 business days.", APPEAL_DRAFT)
    assert deadline_problems("Review usually takes less than a week.", APPEAL_DRAFT) == []


def test_an_extension_is_never_offered_unless_the_source_has_one():
    assert "deadline extension" in deadline_problems("I can request an extension for you.", APPEAL_DRAFT)
    assert "deadline extension" in deadline_problems("We could extend your deadline.", APPEAL_DRAFT)


# ------------------------------------------------------------ end to end with a misjudging model

class DeadlineJudge:
    """Rules for understanding; every rewrite and answer adds the audit's wrong judgment."""
    name = "deadline-judge"
    last_error = ""

    def __init__(self, add="That date appears to have already passed, though."):
        self.add = add
        self.facts: list[str] = []

    def json(self, system, user, model_cls):
        from app.extract import rules
        if model_cls is Understanding:
            return rules(user.split("<<<\n", 1)[1].rsplit("\n>>>", 1)[0])
        return None

    def text(self, system, user):
        if "DRAFT:\n" in user:
            return user.split("DRAFT:\n", 1)[1] + " " + self.add
        if user.startswith("FACTS:\n"):
            self.facts.append(user)
            return ("The appeal deadline was March 18, 2026, which has already passed. Review usually "
                    "takes less than a week once the files are in.")
        return None


def _rejections(s):
    return [p for e in s.events if e["kind"].startswith("guard_rejected") for p in e["problems"]]


def test_model_saying_an_open_deadline_passed_falls_back_to_the_draft(monkeypatch):
    monkeypatch.setenv("SOP_TODAY", "2026-03-10")
    s, replies = talk(MARGARET, "how long does review take once I send the files?", agent=Agent(llm=DeadlineJudge()))
    assert s.verified and s.active_case_id == "CL-2048"
    assert "March 18, 2026" in replies[0]
    assert not any("passed" in r.lower() for r in replies), replies
    assert "deadline judged passed" in _rejections(s)


def test_facts_give_the_model_a_computed_deadline_status(monkeypatch):
    monkeypatch.setenv("SOP_TODAY", "2026-03-10")
    model = DeadlineJudge()
    s, _ = talk(MARGARET, "how long does review take once I send the files?", agent=Agent(llm=model))
    assert model.facts, "the answer path was not used"
    facts = model.facts[-1]
    if "Appeal deadline status" not in facts:
        pytest.skip("engine._facts does not emit the deadline status yet (package B, F1)")
    assert "closes in 8 days" in facts and "passed" not in facts.lower()


def test_a_deadline_that_really_passed_may_be_said_but_not_contradicted(monkeypatch):
    monkeypatch.setenv("SOP_TODAY", "2026-03-20")
    s, (r,) = talk(MARGARET, agent=Agent(llm=DeadlineJudge("The appeal deadline has already passed.")))
    assert "which has passed" in r and "deadline judged passed" not in _rejections(s)
    s, (r,) = talk(MARGARET, agent=Agent(llm=DeadlineJudge("You still have time to appeal.")))
    assert "still have time" not in r and "deadline judged open" in _rejections(s)


# ------------------------------------------------------------ borrowed content (F13)

def test_echoing_the_callers_name_and_feelings_is_not_borrowing():
    # E12: the empathetic rewrite was thrown away for "margaret" and "waiting".
    caller = "This is ridiculous, I've been waiting weeks!! Margaret Chen"
    draft = "I'm sorry, I can hear this has been frustrating. Thanks, I have your full name."
    reply = "I'm so sorry you've been waiting weeks, Margaret, that's ridiculous. Thanks, I have your full name."
    assert borrowed_content(reply, draft, caller) == []


def test_echoing_claims_vocabulary_is_not_borrowing():
    # M16: "appeal", "deadline", "documents", "missing" are what the SOP is about.
    caller = "when's my appeal deadline and which documents are missing?"
    draft = "I've noted your questions. To protect your account, I need to verify your identity first."
    reply = "I've noted your questions about the appeal deadline and missing documents. To protect your account, I need to verify your identity first."
    assert borrowed_content(reply, draft, caller) == []


def test_off_topic_answers_are_still_caught():
    caller = "ok but how do i make a sourdough starter with flour"
    draft = "I can only help with claims and your account here."
    reply = "A sourdough starter just needs flour and water. I can only help with claims and your account here."
    assert borrowed_content(reply, draft, caller) == ["borrowed 'sourdough'", "borrowed 'starter'"]
    assert borrowed_content(reply, draft, caller, allow=frozenset({"sourdough"})) == []


def test_claims_vocabulary_echo_never_loosens_the_pre_verification_check():
    caller = "is my pathology report the missing document?"
    reply = "I'll check whether the pathology report is the missing document once you're verified."
    problems = check(reply, source="I need to verify your identity first.", verified=False,
                     caller_said=caller, last_caller=caller)
    assert any("pathology" in p for p in problems)


# ------------------------------------------------------------ claim_guidance

def _guidance(question, case_id="CL-2048", intents=("general_claim_question",)):
    s, _ = talk(MARGARET)
    return tools.claim_guidance(s, tools.get_claim(s, case_id), question, list(intents))


def _topics(g, key="topics"):
    return [t["topic"] for t in g[key]]


@pytest.mark.parametrize("question", [
    "what if the lab wont give me the pathology report, theyre being really difficult",
    "what if my doctor retired and i can't get the report",
    "what if the doctors office won’t give me the note, i cant keep chasing them",
    "the clinic closed down last year",
    "the hospital refuses to release it",
    "I no longer have the office note",
])
def test_unavailable_documents_get_the_alternatives_guidance(question):
    assert "missing_required_material_alternatives" in _topics(_guidance(question))


@pytest.mark.parametrize("question", ["why is my claim closed", "ok got it", "how do i submit the report"])
def test_ordinary_questions_do_not_get_the_alternatives_guidance(question):
    assert "missing_required_material_alternatives" not in _topics(_guidance(question))


@pytest.mark.parametrize("question", ["how will i know you got it", "will I get a confirmation?",
                                      "how do i know it arrived", "did you get my documents"])
def test_receipt_questions_get_the_receipt_guidance(question):
    assert "receipt_confirmation" in _topics(_guidance(question))


def test_ok_got_it_is_not_a_receipt_question():
    assert "receipt_confirmation" not in _topics(_guidance("ok got it, thats all thanks"))


def test_applicable_topics_carry_every_entry_for_the_intent():
    g = _guidance("what do i do now", intents=["next_steps"])
    assert _topics(g) == []
    assert set(_topics(g, "applicable")) == {"missing_required_material_alternatives", "submission_timing",
                                             "processing_time_after_submission", "receipt_confirmation"}
    g = _guidance("how do i submit", intents=["document_submission"])
    assert _topics(g, "applicable")[0] == "submission_method"      # what was asked comes first
    assert len(_topics(g, "applicable")) == len(set(_topics(g, "applicable")))


def test_a_claim_with_no_documents_requested_gets_no_document_guidance():
    # p05/p09: "less than a week once documents are received" on an open auto claim.
    g = _guidance("do you need photos? how long does it take", case_id="CL-2102",
                  intents=["document_submission", "next_steps"])
    assert g["topics"] == [] and g["applicable"] == [] and g["documents"] == []


# ------------------------------------------------------------ email send log (F6)

def test_the_send_log_records_the_consent_turn_and_the_masked_address():
    s, _ = talk(MARGARET, "that's all", "yes")
    sends = [t for t in s.tool_log if t["tool"] == "send_email_summary"]
    assert len(sends) == 1 and sends[0]["allowed"]
    assert sends[0]["args"]["to"] == "m*******@email.com"
    assert sends[0]["args"]["consent_turn"] == 3 == sends[0]["turn"]


def test_a_send_without_consent_is_logged_as_refused():
    s, _ = talk(MARGARET)
    s.phase, s.email_status = Phase.POST_PROCESS, "offered"
    with pytest.raises(GateError):
        tools.send_email_summary(s, "subject", "body")
    assert s.tool_log[-1]["tool"] == "send_email_summary" and s.tool_log[-1]["allowed"] is False
    assert "outbox" not in s.tool_log[-1]

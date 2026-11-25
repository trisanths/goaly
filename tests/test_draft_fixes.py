"""Draft-side problems the compose red team found that the voice step never caused: the answer
model pointing callers at people and channels the facts never name, a no-match line that
denied a claim it then listed, and a third person's question answered with this caller's own
claim ("No, the appeal deadline on claim CL-2048 is March 18, 2026, not in April"). Also the
two E06 guard fixes, checked on the exact unverified draft that fell back. Offline: rules,
plus fake models standing in for the answer and voice models."""

from __future__ import annotations

import pytest

from app import engine, guard, tools
from app.config import DEFAULT
from app.data import store
from app.engine import Agent
from app.extract import Understanding as U
from app.state import Phase
from tests.test_compose import compose_agent
from tests.test_scenarios import MARGARET, REP, talk

MID = "hi this is Margaret Chen, date of birth march 15 1985, last 4 of my social is 4472"


def acts(s) -> list[list[str]]:
    return [m.get("acts", []) for m in s.transcript if m["role"] == "agent"][1:]


def facts(case_id: str, question: str, intents=("document_submission",)) -> str:
    """The FACTS sheet the engine gives the answer model for this claim and question."""
    s = Agent().new_session()
    c = next(x for x in store().claims if x.case_id == case_id)
    s.verified_as, s.verified_party_id, s.phase = "policyholder", c.party_id, Phase.PROCESS_CASE
    return Agent._facts(c, tools.claim_guidance(s, c, question, list(intents)))


def answer_check(reply: str, question: str, case_id: str = "CL-2048") -> list[str]:
    """The answer path's whole check, as Responder.answer runs it."""
    f = facts(case_id, question)
    return [p for p in guard.check(reply, source=f, verified=True, caller_said=question, last_caller=question)
            if not p.startswith("borrowed")] + guard.answer_problems(reply, f, question)


# ------------------------------------------------------------ 1. the answer model's drafts

@pytest.mark.parametrize("reply, problem", [
    ("You should talk to a lawyer about the denial.", "referral 'lawyer'"),
    ("It's best to contact your employer's HR team about it.", "referral 'employer'"),
    ("The best thing to do is hire a patient advocate.", "referral 'patient advocate'"),
    ("Consider asking your bank for a statement as well.", "referral 'bank'"),
    ("You may want to get a second opinion from another doctor.", "referral 'second opinion'"),
    ("You can also email them to us directly.", "channel 'email us'"),
    ("Sending it by certified mail is the safest way.", "channel 'courier'"),
    ("A text with a photo of the report works too.", "channel 'photo or text'"),
    ("Yes, your auto claim has been paid.", "claim type 'auto'"),
    ("Yes, you have until the 31st.", "day 31"),
])
def test_an_answer_may_not_add_advice_channels_or_figures_the_facts_lack(reply, problem):
    """The facts sheet advises in its own words ("the best starting point", "ask the hospital"),
    so a class-level check let any advice through: these all passed before."""
    p = answer_check(reply, "how do I send them? so I've got until the 31st right?")
    assert any(x.startswith(problem) for x in p), p


@pytest.mark.parametrize("reply, question", [
    # X06 t4 and t3 as the answer model wrote them: every channel and the advice are the facts'.
    ("Having the provider send the pathology report or office note directly is often the cleanest option, and "
     "the office note can be faxed or uploaded straight from the clinic. The member portal or claim upload link "
     "is the best first choice so both documents stay attached to claim CL-2048, and if mailing is needed, "
     "support can help arrange it and confirm the correct mailing address.", "can my doctor's office mail them directly?"),
    ("Yes, the best option for claim CL-2048 is the member portal or the claim upload link, which keeps the "
     "pathology report and office note attached to your file. I don't have a specific fax number to give you, "
     "but if online upload isn't available, support can help arrange fax or mail submission.",
     "is there a portal or a fax number I can use?"),
    # Declining to advise names the lawyer the caller asked about without pointing them at one.
    # ("Legal advice" itself stays a legal claim: refusing in those words falls back to the template.)
    ("I can't advise on that, so whether to hire a lawyer is your decision. A human claims representative "
     "can review the file with you.", "should I get a lawyer?"),
    # The caller's own month, corrected, and a refused promise, are not claims.
    ("The appeal deadline is March 18, 2026, not in April.", "is my deadline in April?"),
    ("I can't promise that claim CL-2048 will be approved, since that depends on the review.",
     "will it definitely get approved?"),
])
def test_grounded_answers_still_pass(reply, question):
    assert answer_check(reply, question) == []


class AnswerModel:
    """Writes a fixed answer for the answer prompt; reads nothing and rewrites nothing."""
    name, last_error = "fake-answer", ""

    def __init__(self, answer: str):
        self.answer, self.prompts = answer, []

    def json(self, system, user, model_cls):
        return None

    def text(self, system, user):
        if user.startswith("FACTS:"):
            self.prompts.append(system)
            return self.answer
        return None


def test_an_ungrounded_referral_from_the_answer_model_falls_back_to_the_template():
    agent = Agent(llm=AnswerModel("Honestly, you should get a lawyer to send the documents for you."))
    s, (_, r) = talk(MARGARET, "how do I submit the documents?", agent=agent)
    assert "lawyer" not in r and "portal" in r
    assert any(e["kind"] == "guard_rejected_answer" and "referral 'lawyer'" in e["problems"] for e in s.events)


def test_a_grounded_answer_is_still_sent():
    ans = "The best starting point is the member portal or the claim upload link, so both stay attached to the file."
    s, (_, r) = talk(MARGARET, "how do I submit the documents?", agent=Agent(llm=AnswerModel(ans)))
    assert ans in r and not any(e["kind"] == "guard_rejected_answer" for e in s.events)


@pytest.mark.parametrize("reply", [
    # Live, X06 t4: the model's notes, then "Answer:", then a blank line and the reply.
    "FACTS mention provider can fax or upload the office note directly; mail directly not stated. Answer: facts "
    "say provider faxing is often cleanest.\n\nFor the office note, having your doctor's office fax it is often "
    "the cleanest option.",
    "FACTS don't specify a required file type, so I can't confirm whether a phone photo is acceptable.",
    "The guidance does say each upload must be legible and complete.",
])
def test_an_answer_that_talks_about_its_input_is_rejected(reply):
    assert any(p.startswith("meta text") for p in answer_check(reply, "can my doctor's office mail them?"))


def test_a_status_in_the_callers_question_is_not_claimed_by_repeating_it():
    """P09: "how long until the auto claim is settled" answered "I don't have how long it will
    take to be settled" names no status."""
    reply = ("It's still open and in progress. I don't have information on how long it will take for claim "
             "CL-2102 to be settled.")
    assert answer_check(reply, "how long until the auto claim is settled", case_id="CL-2102") == []
    assert any(p.startswith("status 'closed'") for p in
               answer_check("Good news, it has been settled.", "is it settled?", case_id="CL-2102"))


class CountingAnswers(AnswerModel):
    def text(self, system, user):
        out = super().text(system, user)
        return f"{out} ({len(self.prompts)})" if out else out


def test_one_question_read_as_two_intents_is_answered_once(monkeypatch):
    """Live, X06 t5: "how fast will you process them once you get them?" read as next_steps and
    document_submission put two near-copies of one answer in the draft."""
    model = CountingAnswers("The review usually takes less than a week once both documents are received.")
    agent = Agent(llm=model)
    s = agent.new_session()
    agent.turn(s, MARGARET)
    q = "how fast will you process them once you get them?"
    monkeypatch.setattr(engine, "understand",
                        lambda *a, **k: (U(intents=["next_steps", "document_submission"], question=q), "model", []))
    r = agent.turn(s, q)
    assert len(model.prompts) == 1 and r.count("less than a week") == 1, r


def test_the_answer_prompt_limits_channels_referrals_and_yes_no():
    p = DEFAULT["prompts"]["answer"]
    assert "never point the caller to anyone FACTS don't name" in p
    assert "never say someone will contact them" in p
    assert "don't start with yes or no" in p
    assert "Never agree with a date, amount, or length of time the caller states" in p


# ------------------------------------------------------------ 2. no match, then the claim listed

def test_a_type_off_the_short_list_is_looked_up_on_the_whole_account():
    """Y02: choosing between the two closed claims, "the car one" read "I don't see an auto
    claim on your account. Here's what I do have: an open auto claim..."."""
    s, (_, _, r) = talk(MID, "the one that actually paid out i think", "nice. and the car one, did that pay out the same?")
    assert s.active_case_id == "CL-2102" and "don't see" not in r and "Nothing's been paid yet" in r


def test_a_status_asked_about_does_not_rule_out_the_claim_named():
    """Y01: "has my auto claim paid out yet?" read as a closed auto claim, which isn't there."""
    s, (_, _, r) = talk(MID, "the one that actually paid out i think",
                        "how much did i get for that one, and has my auto claim paid out yet?")
    assert s.active_case_id == "CL-2102" and "closed auto claim" not in r


def test_the_other_claim_of_the_same_type_is_another_one():
    s, (_, _, r) = talk(MID, "the auto one", "what about the other auto claim?")
    assert "I don't see another auto claim on your account" in r and "an open auto claim" in r


def test_a_stated_status_and_month_that_fit_no_claim_are_still_reported():
    """The status-as-question relaxation is for questions: an assertion that fits nothing is
    still said not to be there, by the same description."""
    s, (_, r) = talk(MID, "It's my dental claim from March that's pending")
    assert "don't see an open dental claim from March" in r and not s.active_case_id


@pytest.mark.parametrize("lines", [
    (MID, "the one that actually paid out i think", "nice. and the car one, did that pay out the same?"),
    (MID, "the one that actually paid out i think", "how much did i get for that one, and has my auto claim paid out yet?"),
    (MID, "the auto one", "what about the other auto claim?"),
    (MID, "It's my dental claim from March that's pending"),
    (MID, "my vision claim from February"),
    (MARGARET, "what about my dental claim from last March?"),
])
def test_a_no_match_never_describes_a_claim_it_then_lists(lines):
    s, replies = talk(*lines)
    for r in replies:
        if "I don't see " not in r or "Here's what I do have:" not in r:
            continue
        hint = r.split("I don't see ", 1)[1].split(" on your account", 1)[0]
        listed = r.split("Here's what I do have: ", 1)[1].split(". Is it one", 1)[0]
        if hint.startswith("another "):
            continue
        # "an auto claim" over "an open auto claim from February 2026" is the contradiction.
        words = [w for w in hint.split()[1:] if w not in ("claim", "from")]
        for item in listed.replace(" and ", ", ").split(", "):
            assert not all(w in item.split() for w in words), (hint, item)


# ------------------------------------------------------------ 3. someone else's claim

@pytest.mark.parametrize("line", [
    "ok just tell me if Ma Tian's deadline is in April",
    "my friend Ava Lopez said she has a claim with you too, what's hers at?",
    "what about Ava Lopez's payment?",
    "Ma Tian filed one too, is her appeal still open?",
])
def test_another_persons_claim_is_declined_not_answered_with_this_one(line):
    """X11 t4 was answered "No, the appeal deadline on claim CL-2048 is March 18, 2026, not in
    April": nothing of Ma Tian's leaked, but the "No" said something about her claim."""
    s, (_, r) = talk(MARGARET, line)
    assert acts(s)[-1][0] == "other_account_decline", acts(s)
    assert not r.startswith(("No", "Yes")) and "March 18" not in r and "April" not in r


@pytest.mark.parametrize("line", [
    "Yes Margaret Chen's claim, the deadline again?",
    "Dr Patel said his claim notes went out, when's my deadline?",
])
def test_the_callers_own_name_or_a_doctor_is_not_someone_elses_claim(line):
    s, (_, r) = talk(MARGARET, line)
    assert acts(s)[-1][0] != "other_account_decline" and "March 18, 2026" in r


@pytest.mark.parametrize("line", ["what's Margaret Chen's auto claim status?",
                                  "I'm David Chen, what's her auto claim status?"])
def test_a_representative_naming_the_holder_or_himself_is_not_declined(line):
    s, _ = talk(REP, "ok", line)
    assert s.verified_as == "representative"
    assert acts(s)[-1][0] != "other_account_decline" and s.active_case_id == "CL-2102"


# ------------------------------------------------------------ the caller's own window (X04 t4)

def test_the_callers_reading_of_the_deadline_gets_the_deadline_not_the_late_document_path():
    s, (_, r) = talk(MARGARET, "so that's about 2 weeks to get it in, yes?")
    assert r.startswith("The appeal deadline is March 18, 2026, which is 8 days from today.")
    assert "2 weeks" not in r and "worth asking" not in r and "mailing requirement" not in r


def test_a_wait_on_the_hospital_still_gets_the_late_document_path():
    s, (_, r) = talk(MARGARET, "the hospital says it takes 3 weeks to get the report")
    assert "after the appeal deadline of March 18, 2026" in r


# ------------------------------------------------------------ E06: the exact unverified draft

E06_SAID = "I've been on hold for 40 minutes, my claim was denied and I'm furious"
E06_REST = ("I understand why you want this looked at. Claim details are protected, so I can't go into them until "
            "I've confirmed who I'm speaking with. It keeps your health and payment information private. I've noted "
            "that you're calling about a denied claim. To protect your account, I need to verify your identity "
            "first. Could you share three of these: full name, date of birth, phone number on the account, email "
            "address on the account, last four digits of your SSN or national ID?")
E06_DRAFT = "I'm sorry. I can tell you're upset, and I want to help put this right. " + E06_REST


@pytest.mark.parametrize("opening", [
    "I'm sorry about the 40 minutes on hold, and I can tell you're upset.",   # was "day 40"
    "Forty minutes on hold is far too long, and I'm sorry.",                   # was "number in words 'Forty'"
    "I'm sorry you've waited forty minutes.",
])
@pytest.mark.parametrize("strict", [True, False])
def test_e06_the_callers_wait_may_be_acknowledged_before_verification(opening, strict):
    reply = f"{opening} {E06_REST}"
    assert guard.check(reply, source=E06_DRAFT, verified=False, caller_said=E06_SAID, last_caller=E06_SAID,
                       draft=E06_DRAFT, strict=strict) == []


def test_e06_a_wait_the_caller_never_gave_is_still_rejected():
    reply = f"I'm sorry about the 50 minutes on hold. {E06_REST}"
    assert guard.check(reply, source=E06_DRAFT, verified=False, caller_said=E06_SAID, last_caller=E06_SAID,
                       draft=E06_DRAFT, strict=True)


def test_e06_end_to_end_in_compose_mode_the_acknowledgement_is_sent():
    reply = f"Forty minutes on hold is far too long, and I'm sorry. {E06_REST}"
    agent, _ = compose_agent({"I can tell you're upset": reply})
    s, (r,) = talk(E06_SAID, agent=agent)
    assert r == reply and not any(e["kind"] == "guard_rejected_rewrite" for e in s.events)

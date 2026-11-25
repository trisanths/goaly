"""Engine flows: verification conversation, claim resolution, the email step and recovery.

Most turns run on the rule extractor. A turn written as (text, Understanding(...)) is read
exactly as given instead, standing in for the model extractor, so these tests pin the
engine's decisions and not any one extractor's reading of the words.
"""

from __future__ import annotations

import pytest

from app import engine, tools
from app.data import store
from app.engine import Agent
from app.extract import Understanding as U
from app.state import CaseHints, Phase

MARGARET = ("I'm the policyholder. My name is Margaret Chen, policy POL-9921. I'm calling about my "
            "denied healthcare claim from January. DOB is 1985-03-15, SSN last four is 4472.")
MID = "hi this is Margaret Chen, date of birth march 15 1985, last 4 of my social is 4472"
NAME_DOB = U(full_name="Margaret Chen", dob="1985-03-15")


@pytest.fixture
def call(monkeypatch):
    """call(*lines) plays one call. A line is caller text, or (text, Understanding) to fix how
    that turn is read. Returns the session and the replies; s.contexts holds what the
    extractor was shown each turn."""
    real = engine.understand

    def run(*lines, agent=None, consent="default"):
        readings = [None if isinstance(x, str) else x[1] for x in lines]
        texts = [x if isinstance(x, str) else x[0] for x in lines]
        contexts: list[str] = []

        def fake(text, llm, prompt, context, awaiting="", asked_fields=None, candidates=None):
            contexts.append(context)
            fixed = readings.pop(0)
            if fixed is None:
                return real(text, llm, prompt, context, awaiting, asked_fields, candidates=candidates)
            return fixed.model_copy(deep=True), "model", []

        monkeypatch.setattr(engine, "understand", fake)
        agent = agent or Agent()
        s = agent.new_session(consent)
        replies = [agent.turn(s, t) for t in texts]
        s.contexts = contexts
        return s, replies
    return run


def acts(s) -> list[list[str]]:
    return [m.get("acts", []) for m in s.transcript if m["role"] == "agent"][1:]


def drafts(s) -> list[str]:
    return [m.get("draft", m["text"]) for m in s.transcript if m["role"] == "agent"]


def outbox(s) -> list[dict]:
    return [e["outbox"] for e in s.tool_log if "outbox" in e]


def claim(case_id):
    return next(c for c in store().claims if c.case_id == case_id)


def guidance(c):
    """What tools.claim_guidance returns for a plain question, without a session."""
    from app import tools
    from app.state import Session
    s = Session(session_id="t", phase=Phase.PROCESS_CASE, verified_party_id=c.party_id, verified_as="policyholder")
    return tools.claim_guidance(s, c, "", [])


# ------------------------------------------------------------ F1: facts the model answers from

def test_facts_give_today_and_the_deadline_status_computed_in_code():
    facts = Agent._facts(claim("CL-2048"), guidance(claim("CL-2048")))
    assert "Today's date: March 10, 2026" in facts
    assert "Appeal deadline status: open (closes in 8 days)" in facts
    assert "Documents currently requested: pathology report, office note" in facts
    assert "No specific rule" not in facts and "claim-specific rule" not in facts


def test_facts_say_passed_only_when_it_has(monkeypatch):
    monkeypatch.setenv("SOP_TODAY", "2026-03-19")
    assert "Appeal deadline status: passed" in Agent._facts(claim("CL-2048"), guidance(claim("CL-2048")))
    monkeypatch.setenv("SOP_TODAY", "2026-03-18")
    assert "Appeal deadline status: open, today is the last day" in Agent._facts(claim("CL-2048"),
                                                                                  guidance(claim("CL-2048")))


def test_facts_for_a_claim_with_no_documents_requested_leave_out_document_steps():
    facts = Agent._facts(claim("CL-2102"), guidance(claim("CL-2102")))
    assert "Documents currently requested: none" in facts
    for gone in ("Processing time", "less than a week", "photos", "If the", "Submitting documents"):
        assert gone not in facts


def test_facts_carry_the_net_fee_and_the_difference_worked_out_in_code():
    facts = Agent._facts(claim("CL-2011"), guidance(claim("CL-2011")))
    assert "Net fee" in facts and "$800.00" in facts
    assert "Allowed maximum minus paid so far: $20.00" in facts


def test_document_question_on_an_open_auto_claim_does_not_promise_review_times():
    s, replies = _rules(MARGARET, "what's going on with my car claim?", "do you need photos for it?")
    assert s.active_case_id == "CL-2102"
    assert "less than a week" not in replies[-1] and "no documents requested" in replies[-1]


def _rules(*lines, consent="default"):
    agent = Agent()
    s = agent.new_session(consent)
    return s, [agent.turn(s, t) for t in lines]


# ------------------------------------------------------------ the extractor's context

def test_context_gives_today_fields_and_only_the_callers_own_claims(call):
    s, _ = call("Margaret Chen", "dob 1985-03-15, ssn last four 4472", "what about the other one?")
    before, after = s.contexts[1], s.contexts[2]
    assert "TODAY: March 10, 2026" in before and "FIELDS JUST DISCUSSED: date of birth" in before
    assert "CANDIDATE CLAIMS" not in before
    assert "CANDIDATE CLAIMS: CL-2102 (auto claim from February 2026 (open))" in after
    assert "CL-3001" not in after
    # Built from the cached listing: building the context never calls a tool.
    assert [t["turn"] for t in s.tool_log if t["tool"] == "list_claims"].count(3) <= 2


# ------------------------------------------------------------ F4: questions about verification

def test_which_email_gets_an_answer_not_the_policy_lecture(call):
    s, (r,) = call(("which email do you mean?", U(asks_about="which_field", asks_about_field="email",
                                                  question="which email do you mean?")))
    assert "on your account" in r and "protected personal information" not in r
    assert not s.memory.pending_questions and "held_question" not in acts(s)[0]


def test_last_four_of_what_explains_the_field(call):
    s, (r,) = call(("last four of what?", U(asks_about="what_is", asks_about_field="id_last4", question="last four of what?")))
    assert "Social Security" in r


def test_format_question_uses_an_example_date_that_is_on_no_account(call):
    s, (_, r) = call(("Margaret Chen", U(full_name="Margaret Chen")),
                     ("what format do you want the birthday in?", U(asks_about="format", asks_about_field="dob",
                                                                    question="what format?")))
    assert "June 2, 1979" in r and "1985" not in r


def test_why_do_you_need_it_is_answered_and_the_bare_value_still_counts(call):
    s, (r1, _) = call(("why do you need my SSN?", U(asks_about="why_field", asks_about_field="id_last4",
                                                    question="why do you need my SSN?")),
                      "it's 4472")
    assert "id_last4" not in s.memory.refused_fields and "why_field" in acts(s)[0]
    assert "never read it back" in r1
    assert s.memory.identity.get("id_last4") == "4472"


def test_held_questions_are_stored_as_labels_never_the_callers_words(call):
    s, _ = call(("Why was my claim denied? My DOB is 1985-03-15",
                 U(dob="1985-03-15", intents=["denial_question"], question="Why was my claim denied? My DOB is 1985-03-15")))
    assert s.memory.pending_questions == ["denial_question"]
    assert "held_question" in acts(s)[0]
    s, _ = call(("Why was my claim denied? My DOB is 1985-03-15",
                 U(dob="1985-03-15", intents=["denial_question"], question="Why was my claim denied?")),
                "Margaret Chen, ssn last four 4472")
    assert s.verified and s.memory.pending_questions == [] and "denial" in acts(s)[-1]


# ------------------------------------------------------------ F5: refusals, persuasion, escalation

def test_first_refusal_persuades_and_the_second_is_accepted(call):
    refuse = U(refuses=["id_last4"])
    s, (r1,) = call(("I don't want to give my SSN", refuse))
    assert acts(s)[0] == ["persuade"] and "id_last4" not in s.memory.refused_fields
    assert "id_last4" in s.asked_fields   # a bare "4472" next turn still counts
    assert "last four digits" in r1 and "date of birth" in r1
    s, (_, r2) = call(("I don't want to give my SSN", refuse), ("I said no, not my SSN", refuse))
    assert acts(s)[1] == ["refusal_ok"] and s.memory.refused_fields == ["id_last4"]
    assert "SSN" not in r2.split("instead:")[-1]


def test_several_refusals_in_one_message_get_one_reply(call):
    s, (r,) = call(("I won't give my SSN or my date of birth", U(refuses=["dob", "id_last4"])))
    assert acts(s)[0] == ["persuade"] and "none" not in r.lower().split()
    assert "full name, phone number on the account or email address on the account" in r


def test_refusing_too_much_stops_persuading_and_offers_a_person(call):
    s, (_, r) = call(("I won't give my SSN or my date of birth", U(refuses=["dob", "id_last4"])),
                     ("not my phone either", U(refuses=["phone"])))
    assert acts(s)[1][0] == "refusal_none" and "offer_human" in acts(s)[1]
    assert "instead: none" not in r and "like your full name" not in r
    assert s.awaiting == "human_offer"


def test_brief_outburst_mid_verification_keeps_the_caller_on_track(call):
    s, (_, _, r) = call(("hi its margaret chen, calling about a claim", U(full_name="Margaret Chen")),
                        ("dob 3/15/1985", U(dob="1985-03-15")),
                        ("I already told you who I am. This is ridiculous. Just tell me why my claim was denied.",
                         U(emotion="frustrated", intents=["denial_question"], case_status="denied")))
    assert "offer_human" not in acts(s)[2] and not s.verified
    assert "frustrat" in r.lower() and "protected" in r and "phone number" in r
    assert "pathology" not in r and "CL-" not in r


def test_asking_if_it_is_a_bot_is_answered_without_a_transfer(call):
    s, (_, r, _) = call(("Margaret Chen here, dob 1985-03-15", NAME_DOB),
                        ("honestly is this even a real person?", U(asks_if_bot=True, emotion="frustrated",
                                                                   question="is this even a real person?")),
                        "whatever. ssn last 4 is 4472")
    assert "bot_disclosure" in acts(s)[1] and "automated assistant" in r
    assert s.verified and s.phase != Phase.HANDOFF


def test_the_policy_speech_is_not_repeated_to_a_cooperating_caller(call):
    s, replies = call(("I already told you who I am. This is ridiculous. Just tell me why my claim was denied.",
                       U(emotion="frustrated", intents=["denial_question"])),
                      ("Margaret Chen. This is ridiculous", U(full_name="Margaret Chen", emotion="frustrated")),
                      ("this is ridiculous", U(emotion="frustrated")),
                      ("still ridiculous", U(emotion="frustrated")),
                      ("so ridiculous", U(emotion="frustrated")))
    assert sum("protected personal information" in r for r in replies[1:]) <= 1
    assert sum(a.startswith("why_verify") for t in acts(s) for a in t) <= 2
    assert "why_verify" not in " ".join(acts(s)[1])   # new details given: no lecture


def test_that_is_all_from_an_upset_verified_caller_offers_the_email_not_a_transfer(call):
    angry = dict(emotion="angry")
    s, _ = call(MARGARET,
                ("That's absurd, I sent the pathology report back in February!",
                 U(intents=["document_submission"], question="what now?", **angry)),
                ("this is unacceptable", U(intents=["next_steps"], **angry)),
                ("what am I supposed to do now", U(intents=["next_steps"], question="what now?", **angry)),
                ("fine. that's all", U(done=True, **angry)))
    assert s.phase == Phase.POST_PROCESS and s.awaiting == "email_choice"
    assert not any(t["tool"] == "transfer_to_human" for t in s.tool_log)


def test_declining_a_person_reopens_the_details_and_is_not_reoffered_at_once(call):
    everything = U(refuses=["name", "dob", "phone", "email", "id_last4"], emotion="angry")
    s, _ = call(("This is ridiculous", U(emotion="frustrated")),
                ("I'm not giving you anything, this is absurd", everything),
                ("no I don't want a transfer, I want YOU to answer me", U(affirm="no", emotion="angry")),
                ("this is such a joke", U(emotion="frustrated")),
                ("ugh", U()))
    assert "human_declined" in acts(s)[2] and s.memory.refused_fields == []
    assert not any("offer_human" in a for a in acts(s)[3:])
    assert s.phase == Phase.VERIFY_ID
    d = drafts(s)
    assert not any(d[i] == d[i + 1] for i in range(len(d) - 1))


def test_verified_caller_ignoring_an_offer_moves_to_the_email_not_the_end(call):
    off = U(off_topic=True, question="what's the capital of France?")
    s, _ = call(MARGARET, ("capital of France?", off), ("and of Spain?", off), ("and Italy?", off),
                ("and Peru?", off), ("Chile?", off))
    assert s.phase == Phase.POST_PROCESS and s.awaiting == "email_choice"


# ------------------------------------------------------------ F6: the email step

def test_what_would_it_include_is_answered_and_the_offer_stays_open(call):
    s, (_, _, r, _) = call(MARGARET, "no that's it", ("what would it include?", U(about_email="contents",
                                                                                  question="what would it include?")),
                           ("ok yeah go ahead", U(affirm="yes")))
    assert "CL-2048" in r and s.email_status == "sent" and len(outbox(s)) == 1
    offered = next(i for i, m in enumerate(s.tool_log) if m["tool"] == "list_claims" and m["turn"] == 2)
    assert not any(t["tool"] == "claim_guidance" for t in s.tool_log[offered:])


def test_which_address_shows_the_masked_address_on_file(call):
    s, (_, _, r) = call(MARGARET, "thats all", ("which email do you have for me?", U(about_email="address")))
    assert "m*******@email.com" in r and s.awaiting == "email_choice" and s.phase == Phase.POST_PROCESS


@pytest.mark.parametrize("ask", ["could you send it to my husband instead? hes handling this",
                                 "can you text it to me instead"])
def test_a_redirect_keeps_the_offer_and_sends_only_to_the_file(call, ask):
    s, (_, _, r, _) = call(MARGARET, "that's all", (ask, U(about_email="redirect")),
                           ("ok whatever, just send it to me", U(affirm="yes")))
    assert "address on file" in r and len(outbox(s)) == 1 and outbox(s)[0]["to"] == "margaret@email.com"
    assert all(m["phase"] in ("POST_PROCESS", "ENDED") for m in s.transcript[6:] if m["role"] == "agent")


def test_after_skipping_the_caller_can_still_ask_about_the_claim(call):
    s, (_, _, r1, r2) = call(MARGARET, "that's all", "no thanks", "when is the appeal deadline?")
    assert "anything else" in r1.lower()
    assert "March 18" in r2 and s.phase == Phase.POST_PROCESS and s.awaiting == "post_close"


def test_a_change_of_mind_after_skipping_sends_one_email(call):
    s, _ = call(MARGARET, "that's all", "no", "actually yes send it")
    assert len(outbox(s)) == 1 and s.email_status == "sent"


def test_yes_with_a_question_answers_first_and_sends_at_the_close(call):
    q = "yes please, and also can i upload the docs online?"
    s, (_, _, r, _) = call(MARGARET, "thats all", (q, U(affirm="yes", intents=["document_submission"], question=q)),
                           "no that's all")
    assert "member portal" in r and "email_will_send" in acts(s)[2]
    assert len(outbox(s)) == 1 and s.phase == Phase.ENDED
    assert outbox(s)[0]["subject"].endswith("CL-2048")


def test_send_me_the_summary_while_on_a_claim_sends_it(call):
    s, (_, r) = call(MARGARET, "can you just email me a summary of this?")
    assert len(outbox(s)) == 1 and "on its way" in r and s.awaiting == "post_close"


def test_maybe_later_twice_is_a_skip(call):
    later = U(about_email="later")
    s, (_, _, r, _) = call(MARGARET, "that's all", ("maybe later", later), ("I said maybe later", later))
    assert "later" in r and s.email_status == "skipped" and not outbox(s)
    assert "loop_break" not in acts(s)[-1]


def test_the_email_choice_is_logged(call):
    s, _ = call(MARGARET, "that's all", "yes")
    assert [(e["choice"], e["turn"]) for e in s.events if e["kind"] == "email_consent"] == [("yes", 3)]
    assert s.email_choice == "yes" and s.email_consent_turn == 3


def test_representative_is_offered_the_holders_email(call):
    rep = "Hi, this is David Chen. I'm calling for my mother Margaret Chen. Her date of birth is 03/15/1985 and her phone is 650-521-2836."
    s, replies = call(rep, "ok", "what's the status of the auto claim?", "that's all")
    assert "Margaret Chen's email on file" in replies[-1]


def test_a_summary_asked_for_during_verification_is_sent_at_the_end(call):
    s, _ = call(("Margaret Chen, 1985-03-15, and please email me a summary after", NAME_DOB),
                "ssn last four 4472", "that's all")
    assert len(outbox(s)) == 1 and s.phase == Phase.ENDED


def test_the_email_step_never_hits_the_loop_breaker(call):
    s, _ = call(MARGARET, "that's all", ("hmm", U()), ("hmm", U()), ("hmm", U()))
    assert not any("loop_break" in a for a in acts(s)) and s.awaiting == "email_choice"


def test_an_unsure_answer_gets_one_confirmation_then_counts_as_no(call):
    unsure = U(about_email="unsure")
    s, (_, _, r, _) = call(MARGARET, "that's all", ("i guess?", unsure), ("idk", unsure))
    assert "yes or no" in r and s.email_status == "skipped" and not outbox(s)


# ------------------------------------------------------------ F8: mixed messages and off-topic

def test_mixed_message_after_verification_answers_the_claim_part(call):
    q = "how long will the review take after I send the documents, and what's the capital of France?"
    s, (_, r) = call(MARGARET, (q, U(off_topic=True, intents=["next_steps"], question=q)))
    assert "less than a week" in r and "can only help" in r and s.offtopic_streak == 0


class OutOfScopeAnswers:
    """A model that reads nothing, echoes drafts and calls every question out of scope."""
    name, last_error = "oos", ""

    def json(self, system, user, model_cls):
        return None

    def text(self, system, user):
        return user.split("DRAFT:\n", 1)[1] if "DRAFT:" in user else "OUT_OF_SCOPE"


def test_out_of_scope_answers_add_up_to_a_human_offer():
    agent = Agent(llm=OutOfScopeAnswers())
    s = agent.new_session()
    agent.turn(s, MARGARET)
    for q in ("how do I submit the documents?", "how do I submit the office note?", "where do I upload them?"):
        agent.turn(s, q)
    assert "offer_human" in acts(s)[-1] and s.awaiting == "human_offer"


def test_a_caller_repeating_the_same_message_gets_offered_a_person(call):
    s, replies = call("why was it denied", "why was it denied", "why was it denied")
    assert acts(s)[-1] == ["loop_break"]


# ------------------------------------------------------------ F10: which claim

def test_correction_before_verification_replaces_the_hint(call):
    s, _ = call(("I'm calling about my healthcare claim", U(case_type="healthcare")),
                ("sorry, I meant the auto one", U(case_type="auto", corrects_case=True)),
                ("Margaret Chen, 1985-03-15, ssn last four 4472", U(full_name="Margaret Chen", dob="1985-03-15",
                                                                   id_last4="4472")))
    assert s.active_case_id == "CL-2102"


def test_correction_after_verification_switches_claim(call):
    s, (_, r) = call(MARGARET, ("no wait, I meant my car claim", U(case_type="auto", corrects_case=True)))
    assert s.active_case_id == "CL-2102" and "CL-2102" in r


def test_the_other_healthcare_claim_is_the_other_one(call):
    s, (_, r) = call(MARGARET, "what about my other healthcare claim, the one from last year, how much did that pay?")
    assert s.active_case_id == "CL-2011" and "780.00" in r


def test_the_one_that_paid_out_is_picked_by_description(call):
    s, _ = call(MID, "I'm calling about my healthcare claim", "the one that actually paid out i think")
    assert s.active_case_id == "CL-2011"


def test_a_hint_that_matches_no_claim_says_so_and_lists_them(call):
    s, (r,) = call(("Margaret Chen, 1985-03-15, ssn 4472. It's my dental claim from March that's pending",
                    U(full_name="Margaret Chen", dob="1985-03-15", id_last4="4472", case_type="dental",
                      case_status="open", month=3)))
    assert s.awaiting == "case_choice" and not s.active_case_id
    assert "don't see a open" not in r and "don't see an open dental claim from March" in r
    # The claims on file are listed by description, not claim number (benchmark C14).
    assert "closed dental claim from November 2025" in r and "CL-" not in r.split("verified.")[-1]


def test_going_back_to_the_denied_claim_does_not_replay_old_intents(call):
    s, replies = call(MARGARET, "separately, how's my car claim going? when do i get paid on that",
                      ("and back to the denied medical one, remind me what the deadline is",
                       U(case_type="healthcare", case_status="denied", intents=["appeal"],
                         question="remind me what the deadline is")))
    assert s.active_case_id == "CL-2048"
    assert "payment" not in acts(s)[2] and "March 18" in replies[2]


def test_all_my_claims_lists_each_with_status_and_amount(call):
    s, (_, r) = call(MID, "can you give me the status of all my claims and how much was paid on each one")
    assert all(c in r for c in ("CL-2102", "CL-2048", "CL-1899", "CL-2011"))
    assert "$780.00 paid" in r and s.awaiting == "case_choice"


def test_two_claims_in_one_message_are_both_answered(call):
    s, (_, r) = call(MID, "whats the status of my auto claim and why was the medical one denied?")
    assert "CL-2102" in r and "CL-2048" in r and "pathology report" in r
    assert s.discussed_case_ids[:2] == ["CL-2048", "CL-2102"]


def test_a_denial_question_breaks_a_tie_between_claims(call):
    s, _ = call(("Margaret Chen, 1985-03-15, ssn 4472. Why was my healthcare claim denied?",
                 U(full_name="Margaret Chen", dob="1985-03-15", id_last4="4472", case_type="healthcare",
                   intents=["denial_question"], question="Why was my healthcare claim denied?")))
    assert s.active_case_id == "CL-2048"


def test_no_claims_pushback_checks_again_and_ends_only_when_asked(call):
    s, (_, r, r2) = call("Ava Lopez, 08/21/1990, ssn ending 9180",
                         ("it should be there, i submitted it online. can you just check again", U(emotion="frustrated")),
                         ("no", U(affirm="no")))
    assert "checked again" in r and s.no_claims_checks == 2
    assert s.phase == Phase.POST_PROCESS and "short summary" in r2
    assert {"case_id": "", "topic": "Checked the account", "value": "no claims on file"} in s.discussed_entries


def test_a_claim_number_from_another_account_is_never_echoed(call):
    s, (r,) = call(("Margaret Chen, 1985-03-15, ssn 4472, about CL-3001",
                    U(full_name="Margaret Chen", dob="1985-03-15", id_last4="4472", case_id="CL-3001")))
    assert "CL-3001" not in r and "a claim with that number" in r


def test_discussed_entries_are_structured_and_deduplicated(call):
    s, _ = call(MARGARET, "why was it denied again?", "how much was it for?")
    assert s.discussed_case_ids == ["CL-2048"]
    topics = [(e["case_id"], e["topic"]) for e in s.discussed_entries]
    assert topics.count(("CL-2048", "Why the claim was denied")) == 1 and ("CL-2048", "Payment on the claim") in topics
    assert len(s.followups) == len(set(s.followups)) == 1


# ------------------------------------------------------------ F11: representatives and consent

def test_representative_with_only_a_first_name_is_asked_for_the_full_name_whatever_the_details(call):
    right = "I'm her son David. My mother is Margaret Chen, her dob is 1985-03-15, her phone 650-521-2836"
    wrong = right.replace("1985-03-15", "1985-03-14")
    (s1, (r1,)), (s2, (r2,)) = call(right), call(wrong)
    assert r1 == r2 and acts(s1)[0] == ["rep_full_name"] and s1.awaiting == "rep_full_name"
    assert not any(t["tool"] == "verify_identity" for t in s1.tool_log)
    s, (_, r, _, _) = call(right, ("David Chen", U(full_name="David Chen")), "ok", "ok")
    assert "consent request" in r
    assert s.memory.identity["name"] == "chen margaret" and s.memory.rep_name == "David Chen"
    assert s.verified and s.verified_as == "representative"


def test_consent_is_explained_once_to_an_upset_representative(call):
    rep = "Hi, this is David Chen. I'm calling for my mother Margaret Chen. Her date of birth is 03/15/1985 and her phone is 650-521-2836."
    s, (_, r, r2) = call(rep, ("why does she have to approve? this is ridiculous",
                               U(asks_about="why_consent", emotion="frustrated", question="why?")),
                         ("ugh, fine", U(emotion="frustrated")), consent="timeout")
    assert "permission" in r or "OK" in r
    assert "why_consent" in acts(s)[1] and "why_consent" not in acts(s)[2]
    assert "CL-" not in r + r2 and "pathology" not in r + r2


def test_waiting_on_consent_varies_and_never_breaks_the_loop(call):
    rep = "Hi, this is David Chen. I'm calling for my mother Margaret Chen. Her date of birth is 03/15/1985 and her phone is 650-521-2836."
    s, replies = call(rep, "ok", "ok", "ok", "ok", "ok", consent="timeout")
    seen = [a[0] for a in acts(s)[1:5]]
    assert seen == ["rep_pending", "rep_pending_again", "rep_pending_3", "rep_pending_4"]
    assert not any("loop_break" in a for a in acts(s))
    assert any("haven't received approval" in r for r in replies)


def test_declining_a_transfer_after_a_consent_timeout_ends_politely(call):
    rep = "Hi, this is David Chen. I'm calling for my mother Margaret Chen. Her date of birth is 03/15/1985 and her phone is 650-521-2836."
    s, replies = call(rep, "ok", "ok", "ok", "ok", "ok", ("no thanks", U(affirm="no")), consent="timeout")
    assert s.phase == Phase.ENDED and acts(s)[-1] == ["done_unverified"] and not s.verified


# ------------------------------------------------------------ F13: naturalness

def test_hint_phrase_uses_the_right_article():
    assert Agent._hint_phrase(CaseHints(case_type="auto")) == "an auto claim"
    assert Agent._hint_phrase(CaseHints(status="open", case_type="dental")) == "an open dental claim"
    assert Agent._hint_phrase(CaseHints(status="denied", case_type="healthcare", month=1)) == \
        "a denied healthcare claim from January"


def test_empathy_is_not_repeated_turn_after_turn_and_rotates(call):
    upset = U(emotion="frustrated")
    s, _ = call(("this is so frustrating", upset), ("so frustrating", upset), ("still frustrating", upset),
                ("frustrating!!", upset))
    said = [a for t in acts(s) for a in t if a.startswith("empathy")]
    assert said == ["empathy_frustrated", "empathy_frustrated_2"]


def test_angry_and_grieving_callers_get_their_own_lines(call):
    s, _ = call(("I'm furious", U(emotion="angry")))
    assert acts(s)[0][0] == "empathy_angry"
    s, (r,) = call(("my husband passed away and I need to sort out his claim", U(emotion="grieving")))
    assert acts(s)[0][0] == "empathy_grief" and "sorry for your loss" in r


def test_a_question_hint_is_held_without_being_confirmed(call):
    q = "Is my dental claim denied?"
    s, (r,) = call((q, U(case_type="dental", case_status="denied", intents=["status_inquiry"], question=q)))
    assert "noted_hint" not in acts(s)[0] and "held_question" in acts(s)[0]
    s, _ = call(("calling about my dental and my auto claims", U(case_type="dental")))
    assert "noted_hint_unsure" in acts(s)[0]


def test_a_hint_and_a_held_question_are_both_acknowledged(call):
    q = "I'm calling about my claim from January, how long does review take?"
    s, _ = call((q, U(month=1, intents=["next_steps"], question=q)))
    assert "held_question" in acts(s)[0]


def test_a_date_of_birth_given_in_pieces_is_put_together(call):
    s, _ = call(("Margaret Chen", U(full_name="Margaret Chen")), ("born March 1985", U(unparsed=["dob"])),
                ("the 15th", U()))
    assert s.memory.identity.get("dob") == "1985-03-15"
    assert "unclear_dob" in acts(s)[1]


def test_a_policy_number_is_noted_once_as_not_counting(call):
    s, (r, _) = call(("it's POL-9921", U(policy_number="POL-9921")), ("POL-9921 again", U(policy_number="POL-9921")))
    assert "doesn't count" in r and "policy_noted" not in acts(s)[1]


# ------------------------------------------------------------ F14: general insurance questions

def test_unverified_general_question_is_answered_from_the_glossary_then_verification_continues(call):
    s, (r,) = call("what is a deductible?")
    assert "amount you pay" in r and "plan documents" in r
    assert "come back" not in r and "full name" in r and not s.verified
    assert "why_verify" not in acts(s)[0] and not s.memory.pending_questions


def test_verified_general_question_is_marked_general_and_does_not_reanswer_the_claim(call):
    s, (_, r) = call(MARGARET, "what does EOB mean?")
    assert "Explanation of Benefits" in r and "denial" not in acts(s)[1]
    assert s.phase == Phase.PROCESS_CASE


def test_a_question_about_the_callers_own_claim_is_not_a_glossary_question():
    assert Agent._glossary_hits(U(), "what is the deductible on my claim?") == []
    assert [e["term"] for e in Agent._glossary_hits(U(), "what's an EOB")] == ["explanation of benefits"]


def test_how_appeals_work_in_general_is_a_glossary_question_but_i_want_to_appeal_is_not():
    assert [e["term"] for e in Agent._glossary_hits(U(), "how do appeals usually work in general?")] == ["appeal"]
    assert Agent._glossary_hits(U(), "I want to appeal") == []
    assert Agent._glossary_hits(U(), "how long does a claim usually take?") == []


# ------------------------------------------------------------ replay fixes

def test_ok_im_done_at_a_transfer_offer_is_a_goodbye_not_a_yes(call):
    s, _ = call(MARGARET, "why did they need an office note when my doctor already called you guys?",
                ("ok im done", U(affirm="yes", done=True)))
    assert s.phase == Phase.POST_PROCESS and not any(t["tool"] == "transfer_to_human" for t in s.tool_log)


def test_yes_with_claim_words_but_no_question_just_sends(call):
    s, (_, _, r) = call(MARGARET, "no that's all", ("ugh fine, send it to the one on file then",
                                                    U(affirm="yes", intents=["document_submission"])))
    assert len(outbox(s)) == 1 and "member portal" not in r


def test_an_unanswerable_question_says_so_and_offers_a_person(call):
    q = "why did they need an office note when my doctor already called you guys?"
    s, (_, r) = call(MARGARET, (q, U(intents=["general_claim_question"], question=q)))
    assert "don't have more detail" in r and "claim-specific rule" not in r
    assert acts(s)[1][-1] == "offer_human_review" and s.awaiting == "human_offer"
    assert any(f.startswith(("Not resolved on this call", "A representative can follow up on your question")) for f in s.followups)


def test_switching_with_just_the_claim_named_gives_its_default_answer(call):
    s, (_, r) = call(MARGARET, "and the dental one?")
    assert s.active_case_id == "CL-1899" and "status_closed" in acts(s)[1] and "offer_human_review" not in acts(s)[1]


def test_an_appeal_question_on_a_closed_claim_goes_back_to_the_denied_one_discussed(call):
    s, (_, _, r) = call(MARGARET, "and the dental one?", ("when is the appeal deadline again?",
                                                          U(intents=["appeal"], question="when is the appeal deadline?")))
    assert s.active_case_id == "CL-2048" and "March 18" in r


def test_the_other_one_after_a_two_way_choice_is_the_other_of_the_two(call):
    s, _ = call(MID, "I'm calling about my healthcare claim", "the one that actually paid out i think",
                ("ok now the other one, why didnt that go through?", U(excludes_active=True, question="why?")))
    assert s.active_case_id == "CL-2048"


def test_a_document_only_one_claim_needs_picks_that_claim(call):
    s, _ = call(MID, ("ok so if i get the office note but not the pathology one can i still send it",
                      U(intents=["document_submission"], question="can i still send it?")))
    assert s.active_case_id == "CL-2048"


def test_two_claims_named_before_verification_are_both_answered_after(call):
    s, (_, r) = call(("i have two things, my dental claim from november and the auto claim, I want status on both",
                      U(case_type="dental", month=11, intents=["status_inquiry"])),
                     "Margaret Chen 1985-03-15, ssn last four 4472")
    assert "CL-1899" in r and "CL-2102" in r and not s.memory.queued_hints


def test_one_status_sentence_per_turn(call):
    s, (_, _, r) = call(MID, "can you list all my claims",
                        ("whats happening with the auto one, how long until its done",
                         U(case_type="auto", intents=["status_inquiry", "next_steps"], question="how long?")))
    assert r.count("in progress") == 1


def test_a_refused_everything_caller_is_not_given_the_same_speech_twice(call):
    everything = U(refuses=["name", "dob", "phone", "email", "id_last4"])
    s, _ = call(("I'm not giving you anything", everything), ("nope", U()), ("nothing", U()))
    assert [a.count("refusal_none") for a in acts(s)] == [1, 0, 0]


def test_small_talk_does_not_get_the_policy_speech(call):
    s, _ = call(("hey how are you doing today?", U(question="how are you doing today?")))
    assert not any(a.startswith("why_verify") for a in acts(s)[0])


def test_a_verified_caller_naming_a_claim_is_never_declined_as_off_topic(call):
    s, (_, r) = call(MARGARET, ("ok now the dental one, did it go through?", U(off_topic=True, case_type="dental",
                                                                            question="did it go through?")))
    assert "can only help" not in r and s.active_case_id == "CL-1899"


# ------------------------------------------------------------ F15: small things

def test_finishing_before_verifying_ends_the_chat_politely(call):
    s, (r,) = call(("never mind, bye", U(done=True)))
    assert s.phase == Phase.ENDED and "reach out again" in r


def test_a_complaint_is_acknowledged_and_offered_a_person(call):
    s, (_, r) = call(MARGARET, ("you people lost my report, this is unacceptable",
                                U(intents=["complaint"], emotion="angry")))
    names = acts(s)[1]
    # One apology, not two: the empathy line leads and the acknowledgement drops its own.
    assert names[0].startswith("empathy") and "complaint_ack_plain" in names and names[-1] == "offer_human_review"
    # The denial was explained a turn ago, so the complaint reply doesn't read it out again.
    assert s.awaiting == "human_offer" and "denied" not in r


# ------------------------------------------------------------ found in the live integration run

def test_a_vague_claim_mention_before_verifying_adds_no_transfer_offer_after(call):
    # Live E02: "calling about a claim" was read as general_claim_question; once verified, the
    # catch-all answered "I don't have more detail" and offered a transfer to a caller who
    # had just calmed down.
    outburst = "I already told you who I am. This is ridiculous. Just tell me why my claim was denied."
    s, r = call(("hi its margaret chen, calling about a claim",
                 U(full_name="Margaret Chen", intents=["general_claim_question"])),
                "dob 3/15/1985",
                (outburst, U(intents=["denial_question"], emotion="frustrated", question=outburst)),
                "650 521 2836")
    assert s.verified and s.active_case_id == "CL-2048"
    assert "pathology report" in r[-1] and "transfer" not in r[-1].lower()
    # After the denial, the next step offered is how to send the documents (benchmark C22).
    assert "offer_human_review" not in acts(s)[-1] and s.awaiting == "offer_docs"


def test_the_facts_never_call_the_review_time_a_deadline(call):
    s, _ = call(MARGARET, "how do I submit the documents?")
    facts = engine.Agent._facts(tools.get_claim(s, "CL-2048"),
                                tools.claim_guidance(s, tools.get_claim(s, "CL-2048"), "", ["document_submission"]))
    assert "Review time once documents are received (not a deadline)" in facts
    assert "Appeal deadline status: open (closes in 8 days)" in facts

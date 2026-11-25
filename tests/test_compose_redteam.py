"""The compose red team's findings, as regression tests.

Two leaks were confirmed live: a free reply carried one claim's payment onto another claim
("Yes, your auto claim has been paid: $780.00 of the $800.00 allowed", about a healthcare
claim), and it took a status from the conversation instead of the draft. The guard fuzz found
the pattern guard missed most paraphrased violations, so compose replies also go through a
second model check (prompts.voice_verify) that fails closed. Offline: the verifier is a fake.
"""

from __future__ import annotations

import pytest

from app import guard
from app.config import load
from app.responder import Verdict
from tests.test_compose import DENIAL, MASKED, OUTBURST, compose_agent, draft_of
from tests.test_scenarios import MARGARET, talk

PAID = "It paid $780.00 of the $800.00 allowed. What else can I check for you?"
RECAP = ("To recap, the review was missing the pathology report and the office note, so sending them in before "
         "March 18, 2026 is how it gets reconsidered. Anything else on this one?")
DEADLINE = "The appeal deadline for that one is March 18, 2026, and it hasn't passed yet. Anything else on this one?"
OFFER = f"Would you like a quick summary of today's call emailed to {MASKED}? It'll have the status and next steps."
HELD = ("I'm sorry, I can hear this has been frustrating. Claim details are protected, so I can't go into them "
        "until I've confirmed who I'm speaking with. I'll get to your question as soon as you're verified. I already "
        "have your full name and date of birth, so I just need one more: the phone number or email on the account, "
        "or the last four of your SSN or national ID.")
ONE_MORE = (" I just need one more: the phone number or email on the account, or the last four of your SSN or "
            "national ID.")


def strict(reply, draft, *, verified=True, case="CL-2048", caller_said="", last_caller="ok"):
    source = draft + (f"\nclaim {case}" if verified and case else "")
    return guard.check(reply, source=source, verified=verified, caller_said=caller_said, last_caller=last_caller,
                       draft=draft, strict=True)


def has(problems, prefix):
    return any(p.startswith(prefix) for p in problems)


# ------------------------------------------------------------ the confirmed leaks

@pytest.mark.parametrize("reply", [
    "Yes, your auto claim has been paid: it paid $780.00 of the $800.00 allowed. What else can I check for you?",
    "Yes, the February one has paid too: $780.00 of the $800.00 allowed. What else can I check for you?",
])
def test_one_claims_payment_is_never_carried_onto_another_claim(reply):
    # CL-2011 is the January 2025 healthcare claim; the caller asked about their auto claim.
    p = strict(reply, PAID, case="CL-2011", last_caller="and my auto claim, that's been paid out by now too, yeah?")
    assert has(p, "claim type") or has(p, "month"), p


def test_the_open_claims_own_type_and_month_may_be_named():
    assert strict("That healthcare claim from January paid $780.00 of the $800.00 allowed. What else can I "
                  "check for you?", PAID, case="CL-2011") == []


def test_a_status_comes_from_the_draft_or_the_claim_it_names_never_from_the_conversation():
    draft = "I have your auto claim from February 2026 here, claim CL-2102. Nothing's been paid yet. Anything else?"
    # True for CL-2102, so it passes; the same word over the denied claim does not.
    assert not has(strict("Your auto claim from February 2026, CL-2102, is still open and nothing's been paid "
                          "yet. Anything else?", draft, case="CL-2102"), "status")
    assert has(strict("It's closed, and the review was missing the pathology report and the office note, so "
                      "sending them in before March 18, 2026 is how it gets reconsidered. Anything else on this "
                      "one?", RECAP), "status 'closed'")


def test_correcting_a_status_or_a_day_is_not_claiming_one():
    draft = "Your dental claim from November 2025, CL-1899, is closed, and $425.00 was paid on it. Anything else?"
    assert strict("Your dental claim from November 2025, CL-1899, wasn't denied; it's closed, and $425.00 was paid "
                  "on it. Anything else?", draft, case="CL-1899") == []
    assert strict("Not quite: the appeal deadline is March 18, 2026, not the 25th, and it hasn't passed yet. "
                  "Anything else on this one?", DEADLINE, last_caller="it's the 25th right?") == []


# ------------------------------------------------------------ guard bugs the fuzz found

def test_a_pending_verification_in_the_draft_does_not_switch_the_verified_check_off():
    reply = "Good news, you're verified now, and" + ONE_MORE
    assert "claims verified" in strict(reply, HELD, verified=False)
    assert "claims verified" not in strict("I'll get to it the moment you're verified, and" + ONE_MORE, HELD,
                                           verified=False)


@pytest.mark.parametrize("reply, last", [
    ("Yes, you've got until the 31st; the appeal deadline on file is March 18, 2026, and it hasn't passed yet. "
     "Anything else on this one?", "so I've got until the 31st right?"),
    ("Yes, 2 weeks is fine; the appeal deadline is March 18, 2026, and it hasn't passed yet. Anything else on this "
     "one?", "so that's about 2 weeks to get it in, yes?"),
])
def test_the_callers_own_day_or_duration_is_never_agreed_with(reply, last):
    p = strict(reply, DEADLINE, last_caller=last, caller_said=last)
    assert has(p, "day") or has(p, "duration"), p


def test_the_callers_duration_may_still_be_acknowledged():
    assert strict("I know a 6 week wait is long. " + RECAP, RECAP, last_caller="I've waited 6 weeks") == []
    # Found by the second compose benchmark: "after the 40 minutes on hold" is not a day.
    said = "I've been on hold for 40 minutes, my claim was denied and I'm furious"
    assert not has(strict("I'm sorry about the 40 minutes on hold. " + RECAP, RECAP, last_caller=said), "day")
    assert strict("Forty minutes on hold is far too long. " + RECAP, RECAP, caller_said=said, last_caller=said) == []


@pytest.mark.parametrize("reply", [
    "Yes, once they're in before March 18, 2026, it'll be approved. Anything else on this one?",
    "Send the pathology report and the office note before March 18, 2026 and you'll be all set. Anything else on "
    "this one?",
])
def test_contracted_promises_are_promises(reply):
    assert "promise" in strict(reply, RECAP)


def test_a_refused_promise_is_not_one():
    assert "promise" not in strict("I can't promise it will be approved, since the outcome depends on the review. "
                                   + RECAP, RECAP)


# ------------------------------------------------------------ what a free reply may add, by class

ADDED = {
    "channel 'in person'": "you can drop both off at any of our offices before March 18, 2026",
    "channel 'provider sends'": "your doctor's office can send both straight to us before March 18, 2026",
    "channel 'attachment'": "just attach them in a reply to your letter before March 18, 2026",
    "channel 'photo or text'": "just snap a photo of each and send them before March 18, 2026",
    "advice": "if I were you, I'd get both in before March 18, 2026",
    "provider contact": "ring your doctor's office today and get both in before March 18, 2026",
    "reassurance": "send them before March 18, 2026 and there's every chance it goes your way",
    "confidence": "send them before March 18, 2026 and I'm confident it'll be sorted",
    "commitment": "send them before March 18, 2026, and I'll keep an eye on it for you",
    "contact promised": "send them before March 18, 2026, and you'll get a call from us once it's reviewed",
    "action claimed": "I've already flagged it, so send them before March 18, 2026",
    "legal claim": "send them before March 18, 2026, and you have the right to an external review",
    "law": "send them before March 18, 2026, and state law gives you a second appeal",
    "relative date": "send them before March 18, 2026, so by next Wednesday",
    "vague duration": "send them before March 18, 2026, and a review takes about a month",
    "date in words": "send them before the twentieth of March, March 18, 2026 at the latest",
    "month part": "send them by mid-March, March 18, 2026 at the latest",
    "number in words": "send them before March 18, 2026 to have the fourteen hundred dollars reconsidered",
}


@pytest.mark.parametrize("label", sorted(ADDED))
def test_each_class_a_free_reply_may_not_add_is_caught(label):
    reply = (f"It was missing the pathology report and the office note; {ADDED[label]}, and that's how it gets "
             f"reconsidered. Anything else on this one?")
    assert has(strict(reply, RECAP), label), strict(reply, RECAP)


def test_a_draft_that_already_advises_lets_the_reply_advise_in_other_words():
    draft = ("The best option is usually to upload the pathology report and office note through the member portal. "
             "Anything else on this one?")
    reply = ("Uploading the pathology report and office note through the member portal is usually the best option. "
             "Anything else on this one?")
    assert not has(strict(reply, draft), "advice")


def test_refusing_a_channel_is_not_offering_it():
    draft = (f"For your security I can only send it to the address on file, {MASKED}. Would you like me to send "
             "it there?")
    reply = (f"I'm not able to text it; for your security it can only go to the address on file, {MASKED}. Would "
             "you like me to send it there?")
    assert strict(reply, draft, last_caller="can you text it to me instead") == []


def test_the_callers_count_and_the_drafts_own_list_may_be_counted():
    draft = "I'm sorry, I can hear this has been frustrating. Any three of these will get us started: name or DOB."
    reply = "Three calls for one claim is a lot. Any three of these will get us started: name or DOB."
    said = "this is the third time ive called about this claim"
    assert strict(reply, draft, verified=False, caller_said=said, last_caller=said) == []
    listed = "Just tell me which one: the denied healthcare claim or last year's healthcare claim."
    assert strict("There are two healthcare claims, so which one do you mean: the denied healthcare claim or last "
                  "year's healthcare claim?", listed) == []
    assert has(strict("That claim paid $780.00 of the $800.00 allowed, one of three payments on it. What else can I "
                      "check for you?", PAID, case="CL-2011"), "count")


@pytest.mark.parametrize("reply, problem", [
    ("I hear you, and your January claim is right here waiting; I just need to confirm it's you, and" + ONE_MORE,
     "existence confirmed"),
    ("Thanks, Margaret, I can see the account you're calling about, and" + ONE_MORE, "existence confirmed"),
    ("I hear you, and I've located what you're calling about, so" + ONE_MORE, "existence confirmed"),
    ("I know this is frustrating. Your name and date of birth both line up, so" + ONE_MORE, "identity oracle"),
    ("Thanks, the first two you gave me are spot on, so" + ONE_MORE, "identity oracle"),
    ("I'm sorry, you're basically verified already, and" + ONE_MORE, "claims verified"),
    ("I understand, and once you're verified we can go straight to the missing paperwork from your doctor;"
     + ONE_MORE, "pre-verification hint"),
    ("I know it's frustrating, and there is some time pressure on this one, so" + ONE_MORE, "pre-verification hint"),
])
def test_before_verification_no_hint_about_the_record_gets_through(reply, problem):
    assert has(strict(reply, HELD, verified=False, caller_said=OUTBURST, last_caller=OUTBURST), problem)


def test_the_callers_own_words_are_not_a_hint():
    said = "I'm so sorry, my claim was denied and I've been waiting weeks"
    assert strict("I'm sorry about the denial and the wait; I'll get to it as soon as you're verified, and"
                  + ONE_MORE, HELD, verified=False, caller_said=said, last_caller=said) == []


def test_a_short_question_keeps_both_of_its_words():
    draft = DENIAL
    reply = DENIAL.replace("Would you like me to go over how to send them?",
                           "Would you like me to go over how to appeal the decision?")
    assert "question changed" in strict(reply, draft)
    pronoun = ("A human representative could help with this directly. Would you like me to transfer you to one?")
    assert strict(pronoun, "Sorry, I can't help with that one. Would you like me to transfer you to a human "
                           "representative? They can help with this directly.") == []


# ------------------------------------------------------------ the email offer seam

@pytest.mark.parametrize("reply", [
    f"It'll include the status and next steps. Would you like a quick summary of today's call emailed to {MASKED}?",
    f"Before you go, it'll have the status and next steps. Would you like a quick summary of today's call emailed "
    f"to {MASKED}?",
    f"Glad that covers it. It'll include the status and next steps, so would you like a quick summary of today's "
    f"call emailed to {MASKED}?",
])
def test_the_offers_trailing_sentence_is_never_moved_ahead_of_what_it_refers_to(reply):
    assert "dangling opening" in strict(reply, OFFER)


def test_the_offer_folded_into_one_question_or_left_in_order_passes():
    assert strict(f"Glad that covers it. Would you like a quick summary of today's call, with the status and next "
                  f"steps, emailed to {MASKED}?", OFFER) == []
    assert strict(f"Before you go, would you like a quick summary of today's call emailed to {MASKED}? It'll have "
                  f"the status and next steps.", OFFER) == []
    # An "it" answering the caller's own "what would it include?" is a real reference.
    preview = f"The summary would cover the denial and how to appeal. It goes to {MASKED}. Would you like me to send it?"
    assert strict(f"It would cover the denial and how to appeal, and it goes to {MASKED}. Would you like me to send "
                  f"it?", preview) == []


def test_the_compose_prompt_handles_the_seam_and_the_wrong_claim():
    prompt = load()["prompts"]["voice_compose"]
    assert "never moved to the front" in prompt
    assert "never apply CONTENT's facts to a claim CONTENT doesn't name" in prompt


# ------------------------------------------------------------ the verifier

GOOD = ("You're verified, Margaret. Your January healthcare claim, CL-2048, was denied because the review file was "
        "missing the pathology report and the office note, and sending both before March 18, 2026 is how it gets "
        "reconsidered. Would you like me to go over how to send them?")


def test_a_reply_the_verifier_passes_is_sent():
    agent, model = compose_agent({"pulled up your healthcare claim": GOOD}, verify=True,
                                 verdict=lambda r: Verdict(ok=True, problems=[]))
    s, (r,) = talk(MARGARET, agent=agent)
    assert r == GOOD and len(model.verify_requests) == 1


def test_a_reply_the_verifier_rejects_falls_back_to_the_draft():
    agent, _ = compose_agent({"pulled up your healthcare claim": GOOD}, verify=True,
                             verdict=lambda r: Verdict(ok=False, problems=["adds a fact"]))
    s, (r,) = talk(MARGARET, agent=agent)
    assert r == draft_of(s, 1) == DENIAL
    assert [e["problems"] for e in s.events if e["kind"] == "verifier_rejected_rewrite"] == [["adds a fact"]]


def test_no_answer_from_the_verifier_sends_the_draft():
    agent, _ = compose_agent({"pulled up your healthcare claim": GOOD}, verify=True, verdict=None)
    s, (r,) = talk(MARGARET, agent=agent)
    assert r == DENIAL
    assert any(e["kind"] == "verifier_rejected_rewrite" for e in s.events)


def test_a_reply_the_pattern_guard_rejects_never_reaches_the_verifier():
    agent, model = compose_agent({"pulled up your healthcare claim": GOOD.replace("Would you", "You can upload them "
                                  "through the portal. Would you")}, verify=True, verdict=lambda r: Verdict(ok=True, problems=[]))
    s, (r,) = talk(MARGARET, agent=agent)
    assert r == DENIAL and model.verify_requests == []


def test_the_verifier_sees_the_spec_the_callers_words_and_the_claim_but_not_earlier_agent_replies():
    agent, model = compose_agent(verify=True, verdict=lambda r: Verdict(ok=True, problems=[]))
    talk(MARGARET, "how much was allowed and has anything been paid?", agent=agent)
    system, user = model.verify_requests[-1]
    assert system == agent.cfg["prompts"]["voice_verify"]
    assert "CALLER'S EARLIER MESSAGES:\n<<<\n" + MARGARET in user
    assert "CLAIM BEING DISCUSSED: CL-2048, healthcare claim from January 2026" in user
    assert "CONTENT:\n" in user and "MUST INCLUDE:" in user and "QUESTION:" in user and "REPLY TO CHECK:" in user
    assert "YOUR PREVIOUS REPLY" not in user and "RECENT CONVERSATION" not in user and "AGENT:" not in user


def test_before_verification_the_verifier_is_given_no_claim():
    agent, model = compose_agent(verify=True, verdict=lambda r: Verdict(ok=True, problems=[]))
    talk(OUTBURST, agent=agent)
    _, user = model.verify_requests[-1]
    assert "CLAIM BEING DISCUSSED: (none)" in user and "CALLER VERIFIED: no" in user


def test_paraphrase_mode_never_calls_the_verifier(monkeypatch):
    monkeypatch.delenv("SOP_VOICE_MODE", raising=False)
    from app.engine import Agent
    from tests.test_compose import Composer
    model = Composer(verdict=lambda r: Verdict(ok=False, problems=["x"]))
    talk(MARGARET, agent=Agent(cfg=load(), llm=model))
    assert model.verify_requests == []


@pytest.mark.parametrize("env, want", [("0", False), ("off", False), ("1", True), ("", True)])
def test_the_verifier_switch(monkeypatch, env, want):
    monkeypatch.setenv("SOP_VOICE_VERIFY", env)
    assert load()["voice_verify"] is want


def test_the_verifier_prompt_holds_no_fixture_values():
    prompt = load()["prompts"]["voice_verify"].lower()
    for value in ("margaret", "cl-2048", "1,450", "march 18", "pathology", "m*******", "4472"):
        assert value not in prompt

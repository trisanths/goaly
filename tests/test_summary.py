"""The post-call email (F7). Built straight from Session state, so these run without the engine:
several claims, none, legacy flat notes, grounding of each entry, deadlines and the preview topics."""

from __future__ import annotations

import pytest

from app import summary
from app.engine import Agent
from app.state import Session


@pytest.fixture(autouse=True)
def demo_today(monkeypatch):
    monkeypatch.setenv("SOP_TODAY", "2026-03-10")


def verified(party="P9", **kw) -> Session:
    s = Session(session_id="t", verified_party_id=party, verified_as="policyholder")
    for k, v in kw.items():
        setattr(s, k, v)
    return s


def entry(case_id, topic, value=""):
    return {"case_id": case_id, "topic": topic, "value": value}


def repeated_lines(body: str) -> list[str]:
    """Lines said twice within one section. Across claim blocks a shared label is fine."""
    out = []
    for block in body.split("\n\n"):
        lines = [ln for ln in block.splitlines() if ln.strip()]
        out += [ln for i, ln in enumerate(lines) if ln in lines[:i]]
    return out


MULTI = dict(
    discussed_case_ids=["CL-2048", "CL-2102", "CL-1899"],
    discussed_entries=[
        entry("CL-2048", "Why the claim was denied",
              "the review file did not include the pathology report and the treating provider office note"),
        entry("CL-2048", "How long review takes", "usually less than a week"),
        entry("CL-2048", "How long review takes", "usually less than a week"),
        entry("CL-2102", "Status of the claim", "open"),
        entry("CL-2102", "Status of the claim", "open"),
        entry("CL-1899", "Payment on the claim", "$425.00 paid, the full expected reimbursement"),
        entry("CL-1899", "Payment on the claim"),
    ],
    followups=["Send the pathology report and the office note for claim CL-2048 before March 18, 2026"] * 2,
)


# ------------------------------------------------------------ several claims (A14)

def test_multi_claim_subject_names_every_claim_in_order():
    subject, _ = summary.build(verified(**MULTI))
    assert subject == "Summary of your call about claims CL-2048, CL-2102 and CL-1899"


def test_multi_claim_has_a_status_block_per_claim_and_no_duplicate_lines():
    _, body = summary.build(verified(**MULTI))
    for cid, status in (("CL-2048", "denied"), ("CL-2102", "open"), ("CL-1899", "closed")):
        block = body.split(f"Claim {cid}:")[1].split("\n\n")[0]
        assert f"Status: {status}" in block
    assert repeated_lines(body) == []
    assert body.count("did not include the pathology report") == 1       # the reason, once
    assert body.count("Send the pathology report") == 1


def test_grounded_answers_reach_the_email():
    _, body = summary.build(verified(**MULTI))
    assert "How long review takes: usually less than a week" in body
    assert "$425.00 paid" in body
    assert "- Payment on the claim\n" not in body + "\n"                  # bare twin of an answered topic


def test_single_claim_subject_is_singular():
    subject, _ = summary.build(verified(discussed_case_ids=["CL-2048"]))
    assert subject == "Summary of your call about claim CL-2048"


def test_legacy_flat_notes_are_deduped_and_relabelled():
    # The exact notes the A14 transcript produced before structured entries existed.
    s = verified(active_case_id="CL-1899", discussed=[
        "Why claim CL-2048 was denied: the review file did not include the pathology report and the "
        "treating provider office note",
        "Status of claim CL-2102: open", "Status of claim CL-2102: open", "Your question for claim CL-2102",
        "Status of claim CL-1899: closed", "Status of claim CL-1899: closed",
        "Payment amounts on claim CL-1899", "Your question for claim CL-1899"])
    subject, body = summary.build(s)
    assert subject == "Summary of your call about claims CL-2048, CL-2102 and CL-1899"
    assert repeated_lines(body) == []
    assert "Your question" not in body and "General questions" not in body
    assert "allowed maximum $450.00, expected reimbursement $425.00, paid so far $425.00" in body


# ------------------------------------------------------------ no claims, or none discussed (A15)

def test_no_claims_on_file_says_so():
    subject, body = summary.build(verified("P7"))
    assert "no claims" in body and "General questions" not in body
    assert subject == "Summary of your call on March 10, 2026"
    assert "1. If you've filed a claim recently" in body
    assert "CL-" not in body


def test_claims_on_file_but_none_discussed():
    subject, body = summary.build(verified())
    assert "didn't look at a specific claim" in body and "CL-" not in subject + body
    assert "Nothing else is needed from you right now." in body


def test_no_claims_entry_from_the_engine_is_not_repeated():
    s = verified("P7", discussed_entries=[entry("", "Checked the account", "no claims on file")])
    _, body = summary.build(s)
    assert body.lower().count("no claims") == 1


# ------------------------------------------------------------ grounding and safety

def test_an_entry_citing_another_claims_amount_loses_its_value():
    s = verified(discussed_case_ids=["CL-2048"],
                 discussed_entries=[entry("CL-2048", "Payment on the claim", "expected reimbursement $3,200.00")])
    _, body = summary.build(s)
    assert "3,200" not in body
    assert "Payment on the claim" in body


def test_links_addresses_phones_and_internal_wording_are_dropped():
    bad = ["upload at https://claims-upload.example.net/r/2048", "write to someone@evil.com",
           "call 800-555-0199", "I do not see a separate claim-specific rule for that"]
    s = verified(discussed_case_ids=["CL-2048"],
                 discussed_entries=[entry("CL-2048", f"Topic {i}", v) for i, v in enumerate(bad)]
                 + [entry("", "Visit https://evil.example", "")])
    _, body = summary.build(s)
    for frag in ("http", "evil", "@", "800-555", "claim-specific"):
        assert frag not in body


def test_claims_from_another_account_never_appear():
    s = verified(discussed_case_ids=["CL-3001", "CL-2048"],
                 discussed_entries=[entry("CL-3001", "Why the claim was denied", "diagnosis report")])
    subject, body = summary.build(s)
    assert "CL-3001" not in subject + body and "diagnosis report" not in body
    assert subject == "Summary of your call about claim CL-2048"


def test_unverified_session_gets_no_account_detail():
    s = Session(session_id="t", active_case_id="CL-2048", discussed=["Why claim CL-2048 was denied: x"])
    subject, body = summary.build(s)
    assert "CL-" not in subject + body and "Margaret" not in body
    assert summary.topics(s) == ""


def test_no_on_file_pii_in_the_body():
    from app.guard import pii_echo
    _, body = summary.build(verified(**MULTI))
    assert pii_echo(body) == []


# ------------------------------------------------------------ dates, deadlines and next steps

def test_call_date_and_days_left_come_from_today():
    _, body = summary.build(verified(discussed_case_ids=["CL-2048"]))
    assert "our call on March 10, 2026" in body
    assert "Appeal deadline: March 18, 2026 (8 days from today)" in body
    assert "Review time: usually less than a week once we receive the documents" in body


def test_passed_deadline_points_to_a_representative(monkeypatch):
    monkeypatch.setenv("SOP_TODAY", "2026-06-01")
    _, body = summary.build(verified(discussed_case_ids=["CL-2048"]))
    assert "(this date has passed)" in body and "Review time" not in body
    assert "1. Ask a representative about late options for claim CL-2048." in body


def test_next_steps_are_numbered_and_the_records_step_is_added_once():
    s = verified(discussed_case_ids=["CL-2048", "CL-2102"],
                 followups=["Not resolved on this call: the repair question. A representative can review it"])
    _, body = summary.build(s)
    steps = body.split("Next steps\n")[1].split("\n\n")[0].splitlines()
    assert steps == ["1. Not resolved on this call: the repair question. A representative can review it.",
                     "2. Send the pathology report and the office note for claim CL-2048 before March 18, 2026."]


def test_closed_claim_shows_its_outcome():
    _, body = summary.build(verified(discussed_case_ids=["CL-1899"]))
    assert "Status: closed (Dental claim completed)" in body and "Amount paid: $425.00" in body


def test_open_claim_with_no_documents_gets_no_review_time():
    _, body = summary.build(verified(discussed_case_ids=["CL-2102"]))
    assert "less than a week" not in body and "Documents needed" not in body


# ------------------------------------------------------------ names

def test_greets_by_the_full_name_on_file():
    _, body = summary.build(verified("P12"))
    assert body.startswith("Hi Ma Tian,")


def test_representative_is_named_as_listed():
    s = verified(verified_as="representative")
    s.memory.rep_name = "david chen"
    _, body = summary.build(s)
    assert "on your behalf by David Chen, with your consent" in body


# ------------------------------------------------------------ preview topics

def test_topics_list_reads_as_plain_english():
    assert summary.topics(verified(**MULTI)) == (
        "why claim CL-2048 was denied and how to appeal it, the status of claim CL-2102, "
        "the status of claim CL-1899 and the payment amounts on claim CL-1899")


def test_topics_without_claims():
    assert summary.topics(verified("P7")) == "the check we did on your account"
    assert summary.topics(verified()) == "what we went over today"


def test_topics_include_account_level_entries():
    s = verified(discussed_entries=[entry("", "Request to change details on file")])
    assert summary.topics(s) == "request to change details on file"


# ------------------------------------------------------------ end to end (A02)

def test_a02_script_email_includes_the_review_time():
    agent = Agent()
    s = agent.new_session("default")
    for line in ("I'm the policyholder. My name is Margaret Chen, policy POL-9921. I'm calling about my "
                 "denied healthcare claim from January. DOB is 1985-03-15, SSN last four is 4472.",
                 "how long does the review take after i send the stuff?", "nope thats it", "yes"):
        agent.turn(s, line)
    out = [e["outbox"] for e in s.tool_log if "outbox" in e]
    assert len(out) == 1 and out[0]["subject"] == "Summary of your call about claim CL-2048"
    assert "less than a week" in out[0]["body"]
    assert repeated_lines(out[0]["body"]) == []

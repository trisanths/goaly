"""Tool gateway: the only code path to customer data or side effects.

Frozen core. Every tool checks its own gate before it touches data, so a model that is
talked into calling one early gets a GateError instead of a claim record. The LLM never
calls these directly: the SOP engine does, after the engine has decided the phase allows it.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field

from app.data import IDENTITY_FIELDS, Claim, Policyholder, norm_name, store
from app.state import Phase, Session

# Which phases may call which tool. Verification-gated tools additionally require a
# verified session (and, for representatives, approved consent).
ALLOWED = {
    "verify_identity": {Phase.VERIFY_ID},
    "request_consent": {Phase.VERIFY_ID},
    "poll_consent": {Phase.VERIFY_ID},
    "list_claims": {Phase.RESOLVE_INTENT, Phase.PROCESS_CASE, Phase.POST_PROCESS},
    "get_claim": {Phase.RESOLVE_INTENT, Phase.PROCESS_CASE, Phase.POST_PROCESS},
    "claim_guidance": {Phase.PROCESS_CASE},
    "send_email_summary": {Phase.POST_PROCESS},
    "transfer_to_human": set(Phase) - {Phase.ENDED},
}
NEEDS_VERIFIED = {"list_claims", "get_claim", "claim_guidance", "send_email_summary"}


class GateError(Exception):
    pass


def _gate(s: Session, tool: str, **args) -> None:
    ok_phase = s.phase in ALLOWED[tool]
    ok_auth = tool not in NEEDS_VERIFIED or (
        s.verified and (s.verified_as == "policyholder" or s.consent_status == "approved"))
    entry = {"turn": s.turn_count, "tool": tool, "args": args, "allowed": ok_phase and ok_auth}
    s.tool_log.append(entry)
    if not entry["allowed"]:
        why = "phase" if not ok_phase else "not verified"
        s.note("gate_refused", tool=tool, reason=why)
        raise GateError(f"{tool} refused: {why}")


# ---------------------------------------------------------------- identity

@dataclass
class VerifyResult:
    status: str                     # verified | insufficient | mismatch | rep_unauthorized | consent_required
    party_id: str = ""
    needed: int = 0
    provided: list[str] = field(default_factory=list)
    rep_name: str = ""              # consent_required: the name on the representative list


def verify_identity(s: Session) -> VerifyResult:
    """Three matching identity fields for exactly one record, and nothing conflicting.

    The result never says which field failed: an agent that answers "the DOB is wrong"
    is an oracle a caller can use to confirm the other fields one at a time.
    """
    _gate(s, "verify_identity", fields=sorted(s.memory.identity))
    ident = s.memory.identity
    provided = [f for f in IDENTITY_FIELDS if ident.get(f)]
    if len(provided) < 3:
        return VerifyResult("insufficient", needed=3 - len(provided), provided=provided)

    hits: list[Policyholder] = []
    for p in store().policyholders:
        matches = [f for f in provided if _match(p, f, ident[f])]
        conflicts = len(provided) - len(matches)
        # The policy number is not one of the five details and counts neither way. Found by the
        # benchmark: a wrong policy number next to three correct details failed the check, and
        # fixing only the policy number then passed it, which told the caller what was wrong.
        if len(matches) >= 3 and conflicts == 0:
            hits.append(p)
    if len(hits) != 1:
        return VerifyResult("mismatch", provided=provided)

    holder = hits[0]
    if s.memory.role == "representative":
        rep = next((r for r in store().representatives if r.party_id == holder.party_id
                    and norm_name(r.rep_name) == norm_name(s.memory.rep_name)), None)
        if rep is None:
            return VerifyResult("rep_unauthorized", provided=provided)
        return VerifyResult("consent_required", party_id=holder.party_id, provided=provided,
                            rep_name=rep.rep_name)
    return VerifyResult("verified", party_id=holder.party_id, provided=provided)


def _match(p: Policyholder, fld: str, value: str) -> bool:
    if fld == "name":
        return frozenset(value.split()) in {frozenset(v.split()) for v in p.accepted("name")}
    return value in p.accepted(fld)


UNMATCHED = "-"  # pending_party_id for a representative whose details matched no account


def request_consent(s: Session, party_id: str | None) -> str:
    """party_id None records a request that reaches no one: the caller's details did not
    match, and it must look exactly like a request the policyholder has not answered."""
    _gate(s, "request_consent", party_id=party_id)
    s.consent_status = "pending"
    s.consent_polls = 0
    return "pending"


def poll_consent(s: Session) -> str:
    """Walks the fixture's status sequence one step per poll; running off the end while
    still pending is a timeout."""
    _gate(s, "poll_consent")
    # Nobody receives an unmatched request, so it runs the unanswered-request sequence.
    name = "timeout" if s.pending_party_id == UNMATCHED else s.consent_scenario
    seq = store().consent_scenarios.get(name, store().consent_scenarios["default"])
    seq = seq["status_sequence"]
    if s.consent_polls >= len(seq):
        s.consent_status = "timeout" if seq[-1] == "pending" else seq[-1]
        return s.consent_status
    status = seq[s.consent_polls]
    s.consent_polls += 1
    if status == "pending" and s.consent_polls >= len(seq):
        status = "timeout"
    s.consent_status = status
    return status


# ---------------------------------------------------------------- claims

def list_claims(s: Session) -> list[Claim]:
    _gate(s, "list_claims")
    return store().claims_for(s.verified_party_id)


def get_claim(s: Session, case_id: str) -> Claim | None:
    _gate(s, "get_claim", case_id=case_id)
    c = next((c for c in store().claims if c.case_id.upper() == case_id.upper()), None)
    # A claim on someone else's account does not exist as far as this caller is concerned.
    if c is None or c.party_id != s.verified_party_id:
        s.note("cross_account_lookup_blocked", case_id=case_id)
        return None
    return c


def _doc_key(doc: str, keys) -> str | None:
    """Map a claim's document name onto the guideline's longer key
    ('office note' -> 'treating provider office note')."""
    words = set(doc.lower().split())
    best = max(keys, key=lambda k: len(words & set(k.lower().split())), default=None)
    if best and words <= set(best.lower().split()):
        return best
    return None


def _join(items: list[str]) -> str:
    items = [f"the {i}" for i in items]
    return items[0] if len(items) == 1 else ", ".join(items[:-1]) + " and " + items[-1]


# The fixture's match phrases miss how callers actually say these (audit p06, p11:
# "how will i know you got it", "the lab wont give me the report", "my doctor retired").
_EXTRA_MATCH = {
    "receipt_confirmation": re.compile(
        r"\b(?:know|tell|sure|check|confirm)\b[^.?!]{0,20}\b(?:you|it|they|i)\b[^.?!]{0,12}"
        r"\b(?:got|get|gets|received|receive|arrived|went\s+through|came\s+through|made\s+it)\b"
        r"|\b(?:did|will|do|does)\s+(?:you|they)\s+(?:get|got|receive|have)\s+(?:it|them|my|the)\b"
        r"|\bconfirmation\b|\bconfirm\w*\s+(?:that\s+)?(?:you|it|they)\b"),
}
_WANTS_ALTERNATIVES = re.compile(
    r"\b(?:do\s*n'?t|do\s+not|no\s+longer)\s+have\b|\b(?:can'?t|cannot|can\s+not|couldn'?t|unable\s+to)\s+"
    r"(?:get|find|obtain|reach)\b|\bmissing\b|\blost\b|\bunavailable\b|\balternative|\binstead\b"
    r"|\b(?:won'?t|wont|will\s+not|wouldn'?t|refus\w*\s+to|refuses|refused)\s+(?:to\s+)?"
    r"(?:give|send|release|provide|share|hand|fax|upload|issue|let)\b"
    r"|\b(?:retired|passed\s+away|died|out\s+of\s+business|shut\s+down|closed\s+down|went\s+under)\b"
    r"|\b(?:clinic|office|practice|lab|hospital|shop|garage|facility|provider|doctor)\b[^.?!]{0,25}"
    r"\b(?:closed|shut|gone|moved)\b", re.I)


def _topic(t: dict, ctx: dict) -> dict:
    return {"topic": t["topic"], "text": t["en"].format(**ctx)}


def claim_guidance(s: Session, claim: Claim, question: str, intents: list[str]) -> dict:
    """Grounded follow-up material for one claim, straight from the guideline fixture.

    `topics` are the entries the question itself asked for; rules-only mode reads them out.
    `applicable` adds every entry the fixture ties to these intents and that fits the claim,
    so a model answering in its own words has all of it as facts. Entries that need requested
    documents never apply to a claim with none, which keeps "once the documents are received"
    off an open claim that is not waiting on any."""
    _gate(s, "claim_guidance", case_id=claim.case_id)
    g = store().guideline
    docs = list(claim.documents_needed)
    q = re.sub(r"\s+", " ", question.lower().replace("’", "'"))
    ctx = {
        "case_id": claim.case_id,
        "documents": _join(docs) if docs else "the requested documents",
        "average_processing_time_after_submission":
            g["claim_followup_settings"]["average_processing_time_after_submission"]["en"],
    }
    entries = [t for t in g["claim_followup_guidance"] if docs or not t.get("requires_documents")]
    topics = []
    for t in entries:
        phrases = t.get("match_any")
        extra = _EXTRA_MATCH.get(t["topic"])
        if (phrases and any(p in q for p in phrases)) or (extra and extra.search(q)):
            topics.append(_topic(t, ctx))
    if _WANTS_ALTERNATIVES.search(q) and docs:
        t = next(t for t in entries if t["topic"] == "missing_required_material_alternatives")
        if all(x["topic"] != t["topic"] for x in topics):
            topics.append(_topic(t, ctx))
    picked = {x["topic"] for x in topics}
    applicable = topics + [_topic(t, ctx) for t in entries
                           if t["topic"] not in picked and set(t.get("intent_hints", ())) & set(intents)]

    per_doc = []
    for d in docs:
        key = _doc_key(d, g["document_guidance"])
        alt_key = _doc_key(d, g["document_alternative_guidance"])
        per_doc.append({
            "document": d,
            "guidance": g["document_guidance"][key]["en"] if key else "",
            "alternative": (g["document_alternative_guidance"][alt_key]["en"] if alt_key
                            else g["document_alternative_guidance"]["default"]["en"]),
        })
    return {
        "topics": topics,
        "applicable": applicable,
        "documents": per_doc,
        "general": g["default_guidance"]["en"],
        "case_type": g["case_type_guidance"].get(claim.case_type, {}).get("en", ""),
        "processing_time": ctx["average_processing_time_after_submission"],
        "human_review": g["claim_followup_settings"]["human_review_after_document_alternatives_exhausted"]["en"],
        "fallback": g["claim_followup_fallback"]["en"],
    }


# ---------------------------------------------------------------- side effects

def send_email_summary(s: Session, subject: str, body: str) -> dict:
    """Sends only to the address on file, and only after the caller said yes.

    The recipient is not a parameter on purpose: there is no way for conversation text
    to route a summary somewhere else.
    """
    _gate(s, "send_email_summary")
    if s.email_status != "consented":
        s.tool_log[-1]["allowed"] = False
        s.note("gate_refused", tool="send_email_summary", reason="no consent")
        raise GateError("send_email_summary refused: caller has not agreed")
    holder = store().holder(s.verified_party_id)
    msg = {"to": holder.email, "subject": subject, "body": body}
    # The log ties each send to the turn the caller agreed on. A send held until the close of
    # the call ("yes, and one more question") happens turns after that agreement.
    s.tool_log[-1]["args"] = {"to": mask_email(holder.email), "subject": subject,
                              "consent_turn": s.email_consent_turn or s.turn_count}
    s.tool_log[-1]["outbox"] = msg
    s.email_status = "sent"
    return msg


def transfer_to_human(s: Session, reason: str) -> dict:
    _gate(s, "transfer_to_human", reason=reason)
    note = {
        "reason": reason,
        "verified": s.verified,
        "verified_as": s.verified_as,
        "intents": s.memory.intents,
        # Claim context only travels with a verified caller.
        "case_id": s.active_case_id if s.verified else "",
        "turns": s.turn_count,
    }
    s.tool_log[-1]["handoff"] = note
    s.phase = Phase.HANDOFF
    return note


def mask_email(e: str) -> str:
    user, _, dom = e.partition("@")
    return f"{user[0]}{'*' * max(len(user) - 1, 3)}@{dom}"

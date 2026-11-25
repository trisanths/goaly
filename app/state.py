"""Session state. Code owns every field here; the LLM only ever proposes values for it."""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
from enum import Enum


class Phase(str, Enum):
    VERIFY_ID = "VERIFY_ID"
    RESOLVE_INTENT = "RESOLVE_INTENT"
    PROCESS_CASE = "PROCESS_CASE"
    POST_PROCESS = "POST_PROCESS"
    HANDOFF = "HANDOFF"   # transferred to a human representative
    ENDED = "ENDED"


@dataclass
class CaseHints:
    """Anything the caller said about which claim they mean, kept from any phase."""
    case_id: str = ""
    case_type: str = ""     # healthcare | dental | auto
    status: str = ""        # denied | open | closed
    month: int = 0
    year: int = 0
    # A claim type the caller named that no account holds here ("my vision claim"): it matches
    # nothing, so the caller hears that, never a different claim opened in its place.
    other_type: str = ""

    def any(self) -> bool:
        return bool(self.case_id or self.case_type or self.status or self.month or self.year or self.other_type)

    def merge(self, other: "CaseHints") -> None:
        for k, v in asdict(other).items():
            if v:
                setattr(self, k, v)


@dataclass
class Memory:
    """Cross-phase memory: filled whenever the caller says something, used when the
    phase that needs it arrives."""
    identity: dict[str, str] = field(default_factory=dict)   # normalized values
    identity_raw: dict[str, str] = field(default_factory=dict)
    policy_number: str = ""
    role: str = ""                  # policyholder | representative
    rep_name: str = ""
    relationship: str = ""
    intents: list[str] = field(default_factory=list)
    case_hints: CaseHints = field(default_factory=CaseHints)
    # Intent labels only, never the caller's words: a held question can carry their DOB or SSN.
    pending_questions: list[str] = field(default_factory=list)
    refused_fields: list[str] = field(default_factory=list)
    # Refusals per field: the first gets a reason to reconsider, the second is conceded.
    refusal_counts: dict[str, int] = field(default_factory=dict)
    # Pieces of a date of birth given across turns ("March 1985", then "the 15th").
    partial_dob: dict[str, int] = field(default_factory=dict)   # year, month, day
    # Further claims named in the same message as the active one, answered after it.
    queued_hints: list[CaseHints] = field(default_factory=list)
    # Every name the speaker introduced themself by before verification ("I'm Kevin", "Linda
    # here"), as typed. A name that cannot be the account holder's keeps the caller off the
    # holder path, so they are never verified as the holder on that holder's details.
    speaker_names: list[str] = field(default_factory=list)


@dataclass
class Session:
    session_id: str
    phase: Phase = Phase.VERIFY_ID
    memory: Memory = field(default_factory=Memory)

    verified_party_id: str = ""
    verified_as: str = ""           # policyholder | representative
    pending_party_id: str = ""      # identified but not yet authorized (representative awaiting consent)
    asked_fields: list[str] = field(default_factory=list)
    failed_verifications: int = 0
    last_failed_snapshot: str = ""  # identity values at the last failed attempt

    consent_scenario: str = "default"
    consent_status: str = ""        # "" | pending | approved | timeout
    consent_polls: int = 0

    active_case_id: str = ""
    candidate_case_ids: list[str] = field(default_factory=list)
    # The verified caller's claims as the extractor may see them ("CL-2048 (healthcare claim ...)"),
    # cached when the engine lists them, so building the model's context never calls a tool:
    # on the turn a caller turns out to be someone else, the context is built before that is known.
    claims_context: str = ""
    answered: list[str] = field(default_factory=list)   # intents already handled
    # "turn:case_id:question" for each question the answer model answered, so a second intent on
    # the same question in the same turn doesn't put a near-copy of the answer in the draft.
    model_answered: list[str] = field(default_factory=list)
    # The intents the last claim answer covered, so "and the dental one?" asks the same thing
    # about another claim.
    last_intents: list[str] = field(default_factory=list)
    suggested_case_id: str = ""     # the claim a "yes" picks when several were listed

    # What the last agent question expects: email_choice, more_help, case_choice, human_offer,
    # post_close ("anything else before you go?" after the email decision), rep_full_name.
    awaiting: str = ""
    offtopic_streak: int = 0
    distress_streak: int = 0
    human_offered: bool = False
    human_declined: bool = False    # said no to a human; re-offer only after a cooldown
    human_declined_turn: int = 0
    ignored_offers: int = 0
    explained_why: bool = False
    why_verify_count: int = 0       # capped per call: the policy speech twice reads as nagging
    explained_consent: bool = False
    rep_full_name_asked: bool = False
    # The speaker changed on a verified call: "handover" when the holder said the phone is going
    # to someone else, "switch" when someone else started talking, "greet" for the turn after a
    # handover. Each is said once, so the new person hears plainly that they are not verified.
    switch_notice: str = ""
    other_person_turn: int = -99    # the last turn another person's claim was declined
    no_claims_checks: int = 0
    last_hint_said: str = ""
    # Empathy cooldown and variant rotation, so the same apology is not sent turn after turn.
    last_empathy_turn: int = -99
    last_empathy: str = ""          # template family of that line, so a new emotion still gets its own
    variant_counts: dict[str, int] = field(default_factory=dict)   # template base name -> times used
    held_said: list[str] = field(default_factory=list)   # intent labels already acknowledged as held
    policy_noted: bool = False      # "a policy number doesn't count" said once
    persuaded: bool = False         # a refusal already got a reason to reconsider
    general_note_said: bool = False # the "general meaning, your plan sets the terms" line said once

    email_status: str = ""          # "" | offered | consented | sent | skipped
    email_choice: str = ""          # yes | no, as the caller answered the offer
    email_consent_turn: int = 0     # turn the caller said yes, for the send log
    email_deferrals: int = 0        # "maybe later" answers; the second one counts as a skip
    email_send_at_close: bool = False   # said yes with a question attached: answer first, send at the close
    email_done_reasked: bool = False    # a bare "that's all" at the offer was asked about once
    email_offer_on_done: bool = False   # the offer followed a goodbye, so the close is not a question
    bereaved: bool = False              # mentioned a death; later worry is answered in that light
    asked_owe: bool = False             # asked what they owe (a flag, never their words)
    discussed: list[str] = field(default_factory=list)
    # Claims looked at on this call, in order, and what was covered for each:
    # {"case_id": str, "topic": str, "value": str}. The summary email is built from these.
    discussed_case_ids: list[str] = field(default_factory=list)
    discussed_entries: list[dict] = field(default_factory=list)
    followups: list[str] = field(default_factory=list)

    transcript: list[dict] = field(default_factory=list)
    tool_log: list[dict] = field(default_factory=list)
    events: list[dict] = field(default_factory=list)   # guard hits, gate refusals, LLM fallbacks
    turn_count: int = 0

    @property
    def verified(self) -> bool:
        return bool(self.verified_party_id)

    def note(self, kind: str, **detail) -> None:
        self.events.append({"turn": self.turn_count, "kind": kind, **detail})

    def snapshot(self) -> dict:
        """What the test UI's inspector panel shows."""
        m = self.memory
        return {
            "phase": self.phase.value,
            "verified": self.verified,
            "verified_as": self.verified_as,
            "identity_fields_collected": sorted(m.identity),
            "role": m.role,
            "rep_name": m.rep_name,
            "intents": m.intents,
            "case_hints": {k: v for k, v in asdict(m.case_hints).items() if v},
            "pending_questions": m.pending_questions,
            "active_case_id": self.active_case_id if self.verified else "",
            "consent_status": self.consent_status,
            "failed_verifications": self.failed_verifications,
            "offtopic_streak": self.offtopic_streak,
            "distress_streak": self.distress_streak,
            "email_status": self.email_status,
            "tool_log": self.tool_log[-12:],
            # Every turn logs an "understood" event; leaving them out keeps guard hits, gate
            # refusals and consent choices visible in the panel instead of scrolled away.
            "events": [e for e in self.events if e["kind"] != "understood"][-12:],
        }

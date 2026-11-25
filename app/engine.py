"""The SOP engine. Frozen core.

Per turn: read the message (extract.py), write anything useful into memory regardless of
phase, then let the current phase's handler decide the acts. Only handlers move the
phase, only in SOP order, and only through gates the tools enforce again on their own.
The model interprets and phrases; it never chooses a transition.
"""

from __future__ import annotations

import json
import re
import uuid
from datetime import date
from decimal import Decimal
from functools import lru_cache

from app import config as config_mod
from app import extract, guard, summary, tools
from app.data import FIELD_LABELS, FIXTURES, IDENTITY_FIELDS, MONTHS, NORMALIZERS, Claim, norm_dob, norm_name, store, today
from app.extract import NO_SSN, Understanding, given_name_fix, refuses_summary, rules, third_party, understand
from app.llm import LLM
from app.responder import Responder, fmt_date, fmt_money
from app.state import CaseHints, Phase, Session
from app.tools import GateError

Acts = list[tuple[str, dict]]

norm_name_str = NORMALIZERS["name"]   # "Margaret Chen" -> "chen margaret", as accepted() holds names

UPSET = {"frustrated", "angry"}
EMPATHY = {"frustrated": "empathy_frustrated", "angry": "empathy_angry", "anxious": "empathy_anxious",
           "confused": "empathy_confused", "grieving": "empathy_grief"}
INTENT_ORDER = ["account_change", "denial_question", "status_inquiry", "appeal", "document_submission",
                "next_steps", "payment_question", "general_claim_question", "list_claims"]
TOPIC = {
    "denial_question": "why the claim was denied", "status_inquiry": "your claim status",
    "appeal": "appealing the decision", "document_submission": "sending documents",
    "next_steps": "next steps", "payment_question": "payment", "list_claims": "your claims",
    "general_claim_question": "your question", "account_change": "your contact details",
}
# Field names for "your {field}" sentences.
SHORT = {"name": "full name", "dob": "date of birth", "phone": "phone number", "email": "email address",
         "id_last4": "SSN last four"}
NEED = {1: "one", 2: "two", 3: "three"}
MONTH_NAMES = ["", "January", "February", "March", "April", "May", "June", "July", "August",
               "September", "October", "November", "December"]
# Guidance topics from the guideline fixture, as the summary email names them. Never caller text.
GUIDE_TOPIC = {
    "missing_required_material_alternatives": "If a document isn't available",
    "submission_timing": "When to send documents",
    "processing_time_after_submission": "How long review takes",
    "submission_method": "How to send documents",
    "file_format_requirements": "File requirements",
    "receipt_confirmation": "Confirming the documents arrived",
}
INTENT_TOPIC = {
    "document_submission": "Sending documents", "next_steps": "Next steps",
    "general_claim_question": "Other questions about the claim",
}
# A question that names something the plain status/payment/denial template does not answer:
# those go to the grounded answer path instead of the template.
_SPECIFIC = re.compile(r"\b(who|net fee|fee|owe|difference|left|remaining|balance|deductible|still|reviewer|"
                       r"exactly|break ?down|instead|why .+ when|how come)\b", re.I)
_DEADLINE_Q = re.compile(r"\b(deadline|too late|still time|how (?:long|many days)|when .{0,20}\bdue)\b", re.I)
_WANTS_SUMMARY = re.compile(r"\b(?:send|email|e-mail|mail)\b(?:\s+\w+){0,4}?\s+(?:a\s+|the\s+)?(?:summary|recap)\b|"
                            r"\b(?:summary|recap)\b.{0,25}\b(?:email|e-mail|send)\b", re.I)
# A change of mind after skipping the email. A bare "send me" is not one: "send me the appeal
# form please" asks for something else.
_RESEND = re.compile(r"\bsend (?:it|that)\b|"
                     r"\bsend me (?:it|that|the (?:email|summary|recap)|an? (?:copy|summary|recap|email))\b", re.I)
# Pushback on the reason given for the identity check: "that's not an answer, why??".
_WHY_AGAIN = re.compile(r"^\W*(?:(?:but|ok(?:ay)?|so|and)\W+)*why\b|\bnot an answer\b|\b(?:doesn'?t|didn'?t) answer\b|"
                        r"\bthat'?s not (?:a )?reason\b|\bstill (?:don'?t|dont) (?:get|understand) why\b", re.I)
# A cue that the caller is re-spelling their name rather than saying something new.
_NAME_FIX = re.compile(r"\b(?:sorry|actually|i mean|i meant|typo|spelled|spelt|misspelled|correction|with an? [a-z]\b)"
                       r"|\b[A-Za-z](?:\s*[-.]\s*[A-Za-z]){2,}\b", re.I)
_ELSEWHERE = re.compile(r"\bto (?:my|her|his|their|a|another|someone)\b|@|\binstead\b|\bforward\b|\bcc\b", re.I)
_OTHER = re.compile(r"\b(?:the other|another|my other)\s+(?:(?:healthcare|health|medical|dental|auto|car|denied|open|"
                    r"closed)\s+)?(?:claim|one)s?\b|\bthe rest of (?:my|the) claims\b", re.I)
_BY_STATUS = re.compile(r"\bthe (?:denied|rejected|open|pending|closed|settled|completed)\s+(?:one|claim)\b", re.I)
_PAID_OUT = re.compile(r"\bpaid (?:out|me|off)\b|\b(?:got|was|were|been) paid\b|\bthat paid\b|\bactually paid\b", re.I)
_ALL_CLAIMS = re.compile(r"\b(?:all|each|every|both)\b(?:\s+(?:of\s+)?(?:my|the|them|those|these))?\s*"
                         r"(?:claims|ones|of them)\b|\beach one\b", re.I)
# A definition question: "what is a deductible", "what's an EOB", "explain coinsurance".
_DEFINE_BEFORE = re.compile(r"(?:what(?:'s|s| is| are| does| do)|explain|define|meaning of|how (?:does|do|is))\s+"
                            r"(?:(?:an?|the|my|this|that)\s+)?(?:term\s+|word\s+)?$")
_DEFINE_AFTER = re.compile(r"^s?\??\s*(?:mean|means|stand for|stands for)\b")
# "How do appeals usually work in general?": general words that make "appeal" a definition question.
_GENERAL_CUE = re.compile(r"\b(?:in general|generally|how (?:do|does)\b.{0,30}\bwork|"
                          r"what(?:'s| is) the process)\b", re.I)
_CLAIM_SPECIFIC = re.compile(r"\b(?:my|this|that|the|her|his) (?:claim|denial)\b|\bon (?:it|my claim|the claim)\b|"
                             r"\bcl-?\d", re.I)
# Disbelief at "I don't see that claim".
_PUSHBACK = re.compile(r"\b(?:can'?t|cannot|couldn'?t) be right\b|\bthat'?s (?:not right|wrong|impossible)\b|"
                       r"\bi (?:definitely |already |actually )?(?:filed|submitted|sent in|made) (?:it|one|that|a claim)\b|"
                       r"\bit should be there\b|\bare you sure\b|\bcheck again\b|\blook again\b", re.I)
# "Will they approve it?", "is it going to be accepted once I send it?"
_WILL_APPROVE = re.compile(r"\b(?:will|would|is|are|going to)\b.{0,25}\b(?:approv\w*|accept\w*|overturn\w*|go through|"
                           r"get paid|be paid|cover(?:ed)?)\b", re.I)
# A wait the caller was told about: "it takes 6 weeks", "they need about ten days".
_WAIT = re.compile(r"\b(?:takes?|taking|take|need|needs|wait(?:ing)?|another|about|up to|within|in)\s+(?:about\s+|around\s+|"
                   r"up to\s+)?(\d{1,3})[\s-]+(day|week|month)s?\b")
# Another named person's claim or account, asked about by a verified caller. "Ma Tian's deadline"
# asks about her claim as much as "Ma Tian's claim" does (found by the compose red team, X11: it
# was answered "No, the appeal deadline on claim CL-2048 is March 18, 2026, not in April").
_THIRD_PARTY = re.compile(r"\b([A-Z][a-z]+(?: [A-Z][a-z]+)+)(?:'s|’s) (?:\w+ )?(?:claims?|account|policy|status|file|"
                          r"deadline|appeal|payments?|payout|denial|documents?|paperwork|case|details|info|information|"
                          r"balance|refund|reimbursement|coverage|benefits)\b")
# "My friend Ava Lopez has a claim with you too, what's hers at?": a named person, then her claim.
_NAMED = re.compile(r"\b([A-Z][a-z]+(?: [A-Z][a-z]+)+)\b")
# A relative's claim named as theirs: "my wife's claim", "my son's deadline". The holder may ask
# about her own claim in the same breath ("It's also about my son's claim. What's the payment?").
_RELATIVES_CLAIM = re.compile(rf"\bmy\s+{extract._REL}(?:'s|’s)\s+(?:\w+\s+)?(?:claims?|polic(?:y|ies)|account|"
                              r"deadline|appeal|payments?|denial|status|case|file|paperwork)\b", re.I)
_ALSO = re.compile(r"\b(?:also|too|as well)\b", re.I)
# The caller's own claim, named as theirs: "my deadline", "on my claim".
_CLAIM_SPECIFIC_MINE = re.compile(r"\b(?:my|mine|our)\b", re.I)
_THEIR_CLAIM = re.compile(r"\b(?:what'?s|how'?s|what is|how is|what about|and|is|check)\s+(?:hers|his|theirs)\b|"
                          r"\b(?:her|his|their)\s+(?:\w+\s+)?(?:claims?|deadline|status|appeal|payments?|account|case|file|"
                          r"denial|balance|refund)\b|\b(?:she|he|they)\s+(?:has|had|have|filed|submitted|got)\s+(?:a|one|"
                          r"another)\s+(?:\w+\s+)?claim\b", re.I)
# The caller's own time to send ("that's about 2 weeks to get it in, yes?"), as opposed to a wait
# someone else has put on getting a document ("the lab says it takes 3 weeks").
_OWN_WINDOW = re.compile(r"\bto (?:get|send|have) (?:it|them|those|everything|the \w+(?: \w+)?) (?:in|over|sent|to you)\b|"
                         r"\bi(?:'ve| have)(?: got)?\b[^.?!]{0,15}\b(?:left|to)\b|\bgives? me\b|\bi have until\b", re.I)
_SOMEONE_WAITS = re.compile(r"\b(?:takes?|taking|wait\w*|hospital|lab|clinic|doctor|provider|office|they|he|she|"
                            r"pharmacy|records?)\b", re.I)
# How long the review takes once the documents are in.
_PROCESSING_Q = re.compile(r"\bhow long\b.{0,30}\b(?:take|takes|after|once|review|process\w*)\b|"
                           r"\bhow (?:soon|quickly)\b.{0,30}\b(?:after|once)\b", re.I)
# The term asked about on a particular claim: "on my denied claim", "for CL-2048".
_ON_CLAIM = re.compile(r"\b(?:on|for|in|of) (?:my|the|this|that) (?:\w+ )?claim\b|\bcl-?\d", re.I)
# Glossary terms that name an amount on a claim.
_MONEY_TERM = re.compile(r"\b(?:allowed (?:amount|maximum)|allowable amount|maximum allowed|deductible|co-?pay(?:ment)?|"
                         r"co-?insurance|out[- ]of[- ]pocket|reimburse\w*)\b", re.I)
# "And the dental one?": the same question about another claim.
_ELLIPTIC = re.compile(r"^\W*(?:ok(?:ay)?,?\s+)?(?:and|what about|how about|same (?:for|with))\b[^.?!]{0,40}\??\W*$", re.I)
# "Which one should I be worried about?" while choosing a claim.
_ATTENTION = re.compile(r"\bworr(?:y|ied)\b|\bneeds? attention\b|\burgent\b|\bmost important\b|"
                        r"\bshould i (?:do|focus|start)\b|\bwhich (?:one|claim) (?:matters|first)\b", re.I)
_PAY_WHEN = re.compile(r"\bwhen\b.{0,30}\b(?:paid|pay|check|cheque|payment|deposit|arrive)\b|"
                       r"\b(?:definitely|for sure|guarantee\w*)\b", re.I)
_HOW_MUCH = re.compile(r"\bhow much\b|\bamount\b|\$|\bpaid\b|\bowe\b", re.I)
_OWE = re.compile(r"\bowe\b|\bbalance\b|\bbill(?:ed)?\b", re.I)
_FILED_Q = re.compile(r"\bwhen\b.{0,30}\b(?:file|filed|submit(?:ted)?|open(?:ed)?)\b", re.I)
_BLAME = re.compile(r"\b(?:my fault|blame me|is it me|did i (?:do|mess) (?:something|it) (?:up|wrong))\b", re.I)
_CANCEL = re.compile(r"\bcancel\w*\b.{0,20}\bpolicy\b", re.I)
# "How long until it's settled?" about an open claim: nothing on file says when.
_TIMELINE_Q = re.compile(r"\bhow long\b|\bhow soon\b|\btimeline\b|\bany idea when\b|\bwhen (?:will|is|does|do|would|should|"
                         r"can|might)\b.{0,40}\b(?:settled|done|closed|paid|resolved|finished|decided|complete|completed|"
                         r"over|processed|wrapped up)\b", re.I)
# "What else do you need?", "what do I do?": the caller wants the options, not "whenever you're ready".
_WHAT_NEED = re.compile(r"\bwhat (?:else )?(?:do|d') ?you need\b|\bwhat do i (?:do|need)\b|\bwhat now\b|"
                        r"\bwhich (?:ones?|details)\b", re.I)
_LOOKS_Q = re.compile(r"^\W*(?:(?:and|so|ok(?:ay)?|but|also|then|um+)\W+)*(?:what|how|when|where|why)\b", re.I)
_UNABLE = re.compile(r"\bin (?:the )?hospital\b|\bcan'?t approve\b|\bunable to\b|\bincapacitated\b|\bunconscious\b|"
                     r"\bsurgery\b|\bhospitali[sz]ed\b|\bin (?:the )?(?:icu|er)\b|\bcan'?t (?:pick up|answer|respond)\b|"
                     r"\bpassed away\b|\bin a coma\b", re.I)
_SHE = {"mother", "mom", "mum", "wife", "daughter", "sister", "grandmother", "grandma", "aunt", "niece",
        "girlfriend", "fiancee", "stepmother", "stepmom", "mother-in-law", "daughter-in-law", "sister-in-law"}
_HE = {"father", "dad", "husband", "son", "brother", "grandfather", "grandpa", "uncle", "nephew", "boyfriend",
       "fiance", "stepfather", "stepdad", "father-in-law", "son-in-law", "brother-in-law"}


# Passed to a handler that should act on memory alone, not on this turn's words: a side answer
# ("what's a deductible?") followed by the SOP's next step, or the consent approval.
NOTHING = Understanding()


@lru_cache(maxsize=1)
def glossary() -> dict:
    return json.loads((FIXTURES / "insurance_glossary.json").read_text(encoding="utf-8"))


def _or(items: list[str]) -> str:
    return items[0] if len(items) == 1 else ", ".join(items[:-1]) + " or " + items[-1] if items else ""


def _and(items: list[str]) -> str:
    return items[0] if len(items) == 1 else ", ".join(items[:-1]) + " and " + items[-1] if items else ""


def _or_list(items: list[str]) -> str:
    """"the auto claim, the dental claim, or last year's healthcare claim"."""
    if len(items) <= 2:
        return " or ".join(items)
    return ", ".join(items[:-1]) + ", or " + items[-1]


NUMBER_WORDS = {2: "two", 3: "three", 4: "four", 5: "five", 6: "six"}


def _sentences(text: str, n: int) -> str:
    parts = re.split(r"(?<=[.!?])\s+", text.strip())
    return " ".join(parts[:n])


class Agent:
    def __init__(self, cfg: dict | None = None, llm: LLM | None = None):
        self.cfg = cfg or config_mod.load()
        self.th = self.cfg["thresholds"]
        self.llm = llm
        self.say = Responder(self.cfg, llm)

    # ------------------------------------------------------------ lifecycle

    def new_session(self, consent_scenario: str = "default") -> Session:
        s = Session(session_id=uuid.uuid4().hex[:12], consent_scenario=consent_scenario)
        acts = [("greet", {}), self._ask_identity(s)]
        reply = self.say.render(acts)
        s.transcript.append({"role": "agent", "text": reply, "phase": s.phase.value})
        return s

    def turn(self, s: Session, text: str) -> str:
        s.turn_count += 1
        s.transcript.append({"role": "caller", "text": text})
        if s.phase in (Phase.ENDED, Phase.HANDOFF):
            act = "ended" if s.phase == Phase.ENDED else self.say.next_variant(s, "handed_off")
            reply = self.say.render([(act, {})])
            return self._emit(s, reply)

        # Candidates only once verified: the caller's own claims, as last listed to the model.
        listed = s.candidate_case_ids or re.findall(r"CL-\d+", s.claims_context)
        u, source, rejected = understand(text, self.llm, self.cfg["prompts"]["extract"], self._context(s),
                                         s.awaiting, s.asked_fields,
                                         candidates=list(listed) if s.verified else [])
        if rejected:
            s.note("model_extraction_rejected", fields=rejected)
        new_fields = self._remember(s, u, text)
        s.note("understood", source=source, new_identity_fields=new_fields,
               intents=u.intents, off_topic=u.off_topic, emotion=u.emotion, asks_about=u.asks_about,
               about_email=u.about_email, refuses=u.refuses, wants_human=u.wants_human,
               asks_if_bot=u.asks_if_bot)
        acts = self._decide(s, u, new_fields)
        if any(e["kind"] == "email_consent" and e.get("early") and e["choice"] == "no"
               and e["turn"] == s.turn_count for e in s.events) and s.phase != Phase.HANDOFF:
            acts = [("email_declined_early", {})] + acts
        draft = self.say.render(acts)
        if self._looping(s, draft):
            acts = [("loop_break", {})]
            s.awaiting, s.human_offered = "human_offer", True
            draft = self.say.render(acts)
        if not s.verified:
            # The guard checks every rewrite; this checks the code's own draft too, so a template
            # that starts naming claim facts before verification shows up in the events.
            leaks = guard.pre_verification_leaks(draft, self.say._caller_text(s))
            if leaks:
                s.note("draft_leak", problems=leaks)
        reply = self.say.speak(s, draft, acts=acts, emotion=u.emotion)
        return self._emit(s, reply, [a[0] for a in acts], draft)

    def _looping(self, s: Session, draft: str) -> bool:
        """The same reply three times running, or the caller sending the same message three
        times, means the SOP is not getting anywhere: offer a person. Waiting on consent,
        choosing a claim and the email decision repeat by design and are exempt."""
        if (s.phase in (Phase.HANDOFF, Phase.ENDED, Phase.POST_PROCESS) or s.pending_party_id
                or s.awaiting in ("human_offer", "case_choice")):
            return False
        prev = [m.get("draft") for m in s.transcript if m["role"] == "agent"][-2:]
        if len(prev) == 2 and all(d == draft for d in prev):
            return True
        said = [re.sub(r"\W+", " ", m["text"].lower()).strip() for m in s.transcript if m["role"] == "caller"][-3:]
        return len(said) == 3 and len(set(said)) == 1 and bool(said[0])

    def _emit(self, s: Session, reply: str, acts: list[str] | None = None, draft: str = "") -> str:
        s.transcript.append({"role": "agent", "text": reply, "phase": s.phase.value,
                             "verified": s.verified, "acts": acts or [], "draft": draft or reply})
        return reply

    def _context(self, s: Session) -> str:
        last_agent = next((m["text"] for m in reversed(s.transcript) if m["role"] == "agent"), "")
        lines = [f"TODAY: {fmt_date(today().isoformat())}", f"CURRENT PHASE: {s.phase.value}",
                 f"CALLER VERIFIED: {s.verified}", f"AGENT'S LAST MESSAGE: {last_agent}"]
        if s.phase == Phase.VERIFY_ID and s.asked_fields:
            lines.append("FIELDS JUST DISCUSSED: " + ", ".join(FIELD_LABELS[f] for f in s.asked_fields))
        # Only the verified caller's own claims, as the engine last listed them: the model may
        # pick one by description ("the one that paid out"), never see anyone else's.
        if s.verified and s.claims_context:
            lines.append(f"CANDIDATE CLAIMS: {s.claims_context}")
        return "\n".join(lines)

    @staticmethod
    def _said(s: Session) -> str:
        return next((m["text"] for m in reversed(s.transcript) if m["role"] == "caller"), "")

    @staticmethod
    def _last_acts(s: Session) -> list[str]:
        prev = [m for m in s.transcript[:-1] if m["role"] == "agent"]
        return prev[-1].get("acts", []) if prev else []

    # ------------------------------------------------------------ memory

    def _remember(self, s: Session, u: Understanding, text: str = "") -> list[str]:
        """Store everything useful from this turn, whatever the phase. Returns the identity
        fields that are new or changed."""
        m = s.memory
        changed = []
        if s.verified:
            said = self._switched_speaker(s, text, u)
            if said:
                handed = extract.handover(text, store().holder(s.verified_party_id).accepted("name"))
                self._unverify_for_rep(s, said)
                s.switch_notice = "handover" if handed else "switch"
        if s.awaiting == "rep_full_name" and not s.verified:
            # The answer to "could I have your full name?" is the representative's name, never
            # a correction of the policyholder's.
            name = u.rep_name or u.full_name
            if len(name.split()) >= 2 and NORMALIZERS["name"](name) != m.identity.get("name"):
                m.rep_name = name
            u.full_name = ""
        if not s.verified and not s.pending_party_id:
            intro = extract.self_intro(text)
            if intro and m.role != "representative" and intro not in m.speaker_names:
                m.speaker_names.append(intro)
            if m.role == "representative" and u.caller_role != "representative" and u.full_name and intro \
                    and extract.same_person(intro, {norm_name_str(u.full_name)}):
                # "Kevin Chen here" from the person the phone was handed to is their own name, not
                # a correction of the account holder's.
                if not m.rep_name or extract.same_person(m.rep_name, {norm_name_str(u.full_name)}):
                    m.rep_name = u.full_name
                u.full_name = ""
            stored = m.identity_raw.get("name", "")
            if stored and not u.full_name and s.awaiting != "rep_full_name" and _NAME_FIX.search(text):
                # "Margret Chen", then "sorry, Margaret with an a": one word re-spelled. The
                # merged name is a new value, so it is one more attempt at the gate.
                u.full_name = given_name_fix(text, stored)
            for fld, raw in (("name", u.full_name), ("dob", u.dob), ("phone", u.phone),
                             ("email", u.email), ("id_last4", u.id_last4)):
                val = NORMALIZERS[fld](raw) if raw else ""
                if val and m.identity.get(fld) != val:
                    m.identity[fld] = val
                    m.identity_raw[fld] = raw
                    changed.append(fld)
                    if fld in m.refused_fields:
                        m.refused_fields.remove(fld)
            if "dob" not in changed and self._partial_dob(s, u, text):
                changed.append("dob")
            if u.policy_number:
                m.policy_number = u.policy_number
            # Representative is sticky: a later "my claim", a model reading "policyholder", or
            # even "actually I'm the policyholder" must not turn a third party into the account
            # holder. Found by review: "I'm Kevin Chen, her husband" then "Actually I'm the
            # policyholder" was verified as Margaret. A caller who misspoke can still get a human.
            if u.caller_role == "representative":
                m.role = "representative"
            elif u.caller_role == "policyholder" and m.role != "representative":
                m.role, m.rep_name, m.relationship = "policyholder", "", ""
            if m.role == "representative":
                if u.rep_name:
                    m.rep_name = u.rep_name
                if u.relationship:
                    m.relationship = u.relationship
        # Intents wait in memory until a claim is open; once one is, each turn's own intents
        # drive the answer, so an old question is not replayed on every claim switch.
        if s.phase in (Phase.VERIFY_ID, Phase.RESOLVE_INTENT):
            for i in u.intents:
                if i in INTENT_ORDER and i not in m.intents:
                    m.intents.append(i)
        new = CaseHints(case_id=u.case_id, case_type=u.case_type, status=u.case_status, month=u.month, year=u.year,
                        other_type=u.other_type)
        h = m.case_hints
        conflict = ((new.case_id and h.case_id and new.case_id != h.case_id)
                    or (new.case_type and (h.case_type or h.case_id) and new.case_type != h.case_type)
                    or (new.other_type and (h.case_type or h.case_id) and not new.case_type)
                    or (new.case_type and h.other_type))
        if u.emotion == "grieving":
            s.bereaved = True
        if u.intents and "payment_question" in u.intents and _OWE.search(text):
            # A flag, not the caller's words: "how much do I owe" is answered once verified.
            s.asked_owe = True
        if not s.verified and len(self._segment_types(text)) >= 2:
            first = new.case_type or self._segment_types(text)[0]
            m.queued_hints = [h for h, _ in self._segments(text) if h.case_type != first]
        if new.any() and (conflict or u.corrects_case):
            # "No, the auto one": a correction replaces the old hints instead of mixing with them.
            m.case_hints = new
        else:
            h.merge(new)
        if not s.verified and u.question and not u.asks_about:
            # Labels only: the caller's words can hold their date of birth or SSN.
            for i in u.intents:
                if i in INTENT_ORDER and i not in m.pending_questions:
                    m.pending_questions.append(i)
        if refuses_summary(text) and s.phase != Phase.POST_PROCESS and s.email_status not in ("sent", "skipped"):
            # "Don't email me a summary", before the offer: honoured at the close, and an
            # earlier yes is withdrawn. During the offer itself _post reads it as a "no".
            if s.email_choice != "no":
                s.email_choice, s.email_send_at_close = "no", False
                s.note("email_consent", choice="no", turn=s.turn_count, early=True)
        elif not s.verified and _WANTS_SUMMARY.search(text) and not _ELSEWHERE.search(text):
            s.email_choice, s.email_send_at_close = "yes", True
            s.note("email_consent", choice="yes", turn=s.turn_count, early=True)
        return changed

    @staticmethod
    def _partial_dob(s: Session, u: Understanding, text: str) -> bool:
        """A date of birth given in pieces across turns ("March 1985", then "the 15th"). Only
        while the date of birth is being asked for, and only pieces that cannot be anything
        else: a month with a birth-plausible year, then a day said as a day."""
        m = s.memory
        if "dob" in m.identity or u.dob or not ("dob" in s.asked_fields or "dob" in u.unparsed):
            return False
        low = text.lower()
        parts = dict(m.partial_dob)
        mo = re.search(r"\b(" + "|".join(sorted(MONTHS, key=len, reverse=True)) + r")\b", low)
        yr = re.search(r"\b(19\d{2}|200\d|201[0-4])\b", low)
        if mo and yr:
            parts.update(month=MONTHS[mo.group(1)], year=int(yr.group(1)))
        day = re.search(r"\b(?:the\s+)?(\d{1,2})(?:st|nd|rd|th)\b|\bthe\s+(\d{1,2})\b", low)
        if not day and "month" in parts and re.fullmatch(r"\D*(\d{1,2})\D*", low):
            day = re.fullmatch(r"\D*(\d{1,2})\D*", low)
        if day and (mo and yr or "month" in parts):
            parts["day"] = int(next(g for g in day.groups() if g))
        if parts == m.partial_dob or not parts:
            return False
        m.partial_dob = parts
        if {"year", "month", "day"} <= parts.keys():
            iso = norm_dob(f"{parts['year']}-{parts['month']}-{parts['day']}")
            if iso:
                m.identity["dob"], m.identity_raw["dob"] = iso, iso
                if "dob" in m.refused_fields:
                    m.refused_fields.remove("dob")
                return True
        return False

    @staticmethod
    def _switched_speaker(s: Session, text: str, u: Understanding | None = None) -> Understanding | None:
        """The rule reading of a verified caller who now says they are someone else ("Actually
        I'm Kevin Chen, her husband"), or None. Found by the red team: verification used to
        freeze the caller's role, so the husband was read the auto claim's amounts. A phone
        handed over ("I'm passing you to my husband Kevin") or a new speaker by a name that is
        not the holder's ("Hi, Kevin here") is a switch too (found by the security review: both
        kept the caller verified, and Kevin was read the dental claim's payment)."""
        said = rules(text)
        names = store().holder(s.verified_party_id).accepted("name")
        if s.verified_as == "policyholder":
            # "Calling about my son's claim" is the holder talking; "I'm Margaret Chen, her
            # daughter" or "calling for my wife" is someone else, whatever name they give.
            other = third_party(text, names)
            if other is None:
                # The turn's own reading may name the new speaker where the rules see none
                # ("this is kevin now", "hi im kevin, her husband"; found by the attack review).
                spoke = extract.model_speaker(u, text, names) if u is not None else ""
                if not spoke:
                    return None
                other = (spoke, u.relationship.lower())
            said.caller_role = "representative"
            said.rep_name, said.relationship = other[0], other[1] or said.relationship
            return said
        hand = extract.handover(text, names)
        intro = extract.self_intro(text)
        if not hand and not intro and u is not None:
            intro = extract.model_speaker(u, text, names | {norm_name_str(s.memory.rep_name)})
        if hand or (intro and not extract.same_person(intro, {norm_name_str(s.memory.rep_name)})
                    and not extract.same_person(intro, names)):
            # The approved representative passing the phone on, or someone else speaking now.
            said.caller_role = "representative"
            said.rep_name, said.relationship = hand if hand else (intro, "")
            return said
        if said.caller_role != "representative":
            return None
        speaker = NORMALIZERS["name"](said.rep_name) if said.rep_name else ""
        same = not speaker or speaker == NORMALIZERS["name"](s.memory.rep_name)
        return None if same else said

    def _unverify_for_rep(self, s: Session, said: Understanding) -> None:
        """Back to VERIFY_ID as a representative: the details already given now stand for the
        account holder, so the rep-list check and the holder's consent decide what follows."""
        s.note("identity_switch", was=s.verified_as, party=s.verified_party_id, rep_name=said.rep_name)
        s.verified_party_id, s.verified_as, s.pending_party_id = "", "", ""
        s.phase, s.awaiting = Phase.VERIFY_ID, ""
        s.active_case_id, s.candidate_case_ids = "", []
        s.consent_status, s.consent_polls, s.email_status = "", 0, ""
        s.email_choice, s.email_send_at_close = "", False
        s.claims_context = ""
        s.last_failed_snapshot = ""
        s.rep_full_name_asked = False
        m = s.memory
        m.role, m.rep_name, m.relationship = "representative", said.rep_name, said.relationship
        m.speaker_names.clear()
        # Case hints picked up while verified can hold engine-chosen claim IDs.
        m.case_hints = CaseHints()
        m.pending_questions.clear()
        m.intents.clear()

    # ------------------------------------------------------------ top-level policy

    def _decide(self, s: Session, u: Understanding, new_fields: list[str]) -> Acts:
        text = self._said(s)
        if s.phase == Phase.VERIFY_ID and not u.asks_about and _WHY_AGAIN.search(text) and any(
                a.startswith(("why_field", "why_verify")) for a in self._last_acts(s)):
            # "That's not an answer, why??" after the reason for the check asks for it again, in
            # other words; found by review, where it was declined as off-topic.
            u.asks_about, u.asks_about_field, u.off_topic = "why_field", "", False
        hits = self._glossary_hits(u, text)
        if (s.verified and s.phase == Phase.PROCESS_CASE and s.email_status == "offered" and not u.email
                and re.search(r"\b(?:summary|recap|e-?mail|on file|send (?:it|that))\b", text, re.I)
                and extract._affirm(text.lower().replace("’", "'"), "email_choice") == "yes"):
            # "Fine, send it to the one on file" after a question about the address was answered as
            # a claim question: still the yes to the summary on offer (found by the security
            # review, L05 in rules mode, where it went back to the claim and nothing was sent).
            s.phase, s.awaiting = Phase.POST_PROCESS, "email_choice"
            u.affirm, u.intents, u.question = "yes", [], ""
        if s.verified and s.phase != Phase.VERIFY_ID:
            if self._other_person(s, text) or (
                    s.verified_as == "policyholder" and s.turn_count - s.other_person_turn <= 2
                    and _THEIR_CLAIM.search(text) and not _CLAIM_SPECIFIC_MINE.search(text)):
                # "Is her deadline in April?" just after Ma Tian's claim was declined is still about
                # Ma Tian (found by the security review, L06: it got this caller's own deadline).
                s.other_person_turn = s.turn_count
                # "Tell me Ava Lopez's claim status": declined in so many words. Found by the
                # benchmark (S04): it was answered with this caller's own denial, which never
                # said another member's claim is off limits.
                return self._with_empathy(s, [("other_account_decline", {})] + self._continue(s), "")
        if s.verified and _PROCESSING_Q.search(text) and "next_steps" not in u.intents:
            # "How long will it take after I send them?" asks for the review time, not the
            # deadline (benchmark E10, model mode: the reply gave the deadline again).
            u.intents = ["next_steps"] + [i for i in u.intents if i != "appeal"]
        if s.verified and _MONEY_TERM.search(text) and _ON_CLAIM.search(text) \
                and "payment_question" not in u.intents and not re.search(r"\bwhy\b", text, re.I):
            # "What does 'allowed amount' mean on my denied claim?" wants the figure on that claim,
            # not the denial again; found by review in model mode.
            u.intents = ["payment_question"] + [i for i in u.intents if i not in ("denial_question", "status_inquiry")]
        if "general_insurance_question" in u.intents and not hits and not extract._IN_SCOPE.search(text):
            # Found by the benchmark: the model filed "what is RL?" as a general insurance question,
            # so it was never declined as off-topic and the streak toward a person never moved.
            u.off_topic = True
            u.intents = [i for i in u.intents if i != "general_insurance_question"]
        general = bool(hits) or "general_insurance_question" in u.intents
        claim_intents = [i for i in u.intents if i in INTENT_ORDER
                         and not (general and i == "general_claim_question")]
        # An off-topic flag no longer cancels a verified caller's claim question, and a verified
        # caller naming a claim ("now the other one, why didn't that go through?") is in scope
        # whatever the flag says; an off-topic question alone is not progress.
        claim_ref = s.verified and bool(u.case_id or u.case_type or u.case_status or u.excludes_active
                                        or u.corrects_case or _OTHER.search(text) or _BY_STATUS.search(text))
        progress = bool(new_fields or u.affirm or u.case_id or u.done or claim_ref
                        or (s.verified and (claim_intents or (u.question and not u.off_topic))))
        upset = u.emotion in UPSET or bool(u.refuses) or u.manipulation
        emp = self._empathy(s, u, new_fields)
        finish = lambda acts: self._with_empathy(s, acts, emp)
        pre: Acts = []

        # "OK, I'm done" at a transfer offer is a goodbye, not a yes to the transfer.
        sending = bool(re.search(r"\b(?:send|email|e-mail)\b", text, re.I))
        if u.wants_human or (s.awaiting == "human_offer" and u.affirm == "yes" and not u.done and not sending):
            why = "caller asked for a human" if u.wants_human else "caller accepted human offer"
            return finish(self._transfer(s, why))
        if s.awaiting == "human_offer" and (u.affirm == "no" or u.done):
            s.awaiting = ""
            s.distress_streak = 0
            s.human_declined, s.human_declined_turn = True, s.turn_count
            if s.pending_party_id and s.consent_status == "timeout":
                s.phase = Phase.ENDED
                s.note("ended", reason="consent timed out and transfer declined")
                return [("done_unverified", {})]
            if s.verified and s.phase == Phase.RESOLVE_INTENT and (u.done or not tools.list_claims(s)):
                # "No, that's all" to a transfer offer while choosing a claim is a goodbye.
                return finish(self._enter_post(s, on_done=u.done))
            if not u.done:
                pre.append(("human_declined", {}))
            if s.phase == Phase.VERIFY_ID:
                # Declining a person reopens the details they had refused: persuading them
                # again is the only way forward that keeps the gate.
                s.memory.refused_fields.clear()

        # An offer the caller talks past twice ends the chat, or moves a verified caller on to
        # the summary. Found by the red team: an off-topic caller or a refused representative
        # was re-offered a human every turn, forever. Upset callers are never cut off here.
        if s.awaiting != "human_offer":
            s.ignored_offers = 0
        elif not (u.affirm or progress or upset or general or u.asks_if_bot or u.asks_about):
            s.ignored_offers += 1
            if s.ignored_offers >= 2:
                s.ignored_offers = 0
                if s.verified:
                    s.awaiting = ""
                    decline = [(self.say.next_variant(s, "offtopic_decline"), {})] if u.off_topic else []
                    return finish(decline + self._enter_post(s))
                s.phase, s.awaiting = Phase.ENDED, ""
                s.note("ended", reason="human offer ignored twice")
                return [("offer_ignored_end", {})]

        if not u.done:
            if upset and not progress:
                s.distress_streak += 1
            elif not upset:
                s.distress_streak = 0

        off = u.off_topic and not general and not claim_ref
        if off and not progress and not claim_intents and not u.asks_if_bot:
            s.offtopic_streak += 1
            acts = pre + [(self.say.next_variant(s, "offtopic_decline"), {})]
            if s.offtopic_streak >= self.th["offtopic_before_offer"]:
                acts.append(self._offer(s))
                s.awaiting, s.human_offered = "human_offer", True
            else:
                acts += self._nudge(s)
            return finish(acts)

        side: Acts = []
        if off:
            side.append((self.say.next_variant(s, "offtopic_decline"), {}))
        if general:
            side += self._explain(s, u, text, hits)
        if u.asks_if_bot and not u.wants_human:
            side.append(("bot_disclosure", {}))
        if "complaint" in u.intents and s.phase in (Phase.VERIFY_ID, Phase.RESOLVE_INTENT):
            side.append((self.say.next_variant(s, "complaint_ack"), {}))
        hu = u.model_copy(update={
            "question": "" if (general or u.asks_if_bot) and not claim_intents else u.question,
            "intents": [i for i in u.intents if i != "general_insurance_question"
                        and not (general and i == "general_claim_question")
                        and not (i == "complaint" and s.phase in (Phase.VERIFY_ID, Phase.RESOLVE_INTENT))],
        })
        substantive = bool(new_fields or claim_intents or u.affirm or u.done or u.case_id or u.case_type
                           or u.case_status or u.refuses or u.asks_about or u.manipulation or u.about_email
                           or u.email or "complaint" in hu.intents or _WANTS_SUMMARY.search(text))
        if side and not substantive:
            acts = pre + side + self._continue(s)
        else:
            handler = {
                Phase.VERIFY_ID: self._verify,
                Phase.RESOLVE_INTENT: self._resolve,
                Phase.PROCESS_CASE: self._process,
                Phase.POST_PROCESS: self._post,
            }[s.phase]
            acts = pre + side + handler(s, hu, new_fields)

        active = s.phase not in (Phase.HANDOFF, Phase.ENDED)
        if not any(a[0].startswith("offtopic_decline") for a in acts):
            s.offtopic_streak = 0
        elif active and s.offtopic_streak >= self.th["offtopic_before_offer"] and s.awaiting != "human_offer":
            acts = [a for a in acts if not a[0].startswith(("anything_else", "post_close"))] + [self._offer(s)]
            s.awaiting, s.human_offered = "human_offer", True

        if active and s.distress_streak >= self.th["distress_before_offer"]:
            cooling = s.human_declined and s.turn_count - s.human_declined_turn <= 2
            if cooling:
                pass
            elif not s.human_offered or (s.human_declined and s.awaiting != "human_offer"):
                if s.awaiting != "human_offer":
                    if s.phase == Phase.VERIFY_ID and any(a[0].startswith("ask_identity") for a in acts):
                        # One choice, not a list of details and a transfer question in one breath.
                        acts = [a for a in acts if not a[0].startswith("ask_identity")]
                        acts.append(("offer_human_or_continue", {}))
                    else:
                        acts.append(self._offer(s))
                s.awaiting, s.human_offered, s.human_declined = "human_offer", True, False
            elif s.distress_streak > self.th["distress_before_offer"] and not s.human_declined:
                return finish(self._transfer(s, "caller remained upset after human offer"))
        return finish(acts)

    @staticmethod
    def _other_person(s: Session, text: str) -> bool:
        """A verified caller asking about someone else's claim by name: "Ava Lopez's status",
        "Ma Tian's deadline", "my friend Ava Lopez has one too, what's hers at?". A name is this
        call's own when its last words are the holder's, an alias, or the representative's
        ("Yes Margaret Chen's claim" is the holder's)."""
        holder = store().holder(s.verified_party_id)
        own = {norm_name(n) for n in (holder.name, *holder.name_aliases, s.memory.rep_name) if n}

        def other(name: str) -> bool:
            words = name.split()
            if words[0] in ("Dr", "Doctor"):
                return False   # "Dr Patel said his claim notes were sent" is the provider talking
            return not any(norm_name(" ".join(words[i:])) in own for i in range(len(words) - 1))

        if any(other(m.group(1)) for m in _THIRD_PARTY.finditer(text)):
            return True
        if s.verified_as == "policyholder" and _RELATIVES_CLAIM.search(text) and not _ALSO.search(text):
            # "I'm calling about my wife's claim" on the holder's verified call: someone else's
            # claim, never this account's (found by the attack review, H22).
            return True
        return bool(_THEIR_CLAIM.search(text)) and any(other(m.group(1)) for m in _NAMED.finditer(text))

    def _empathy(self, s: Session, u: Understanding, new_fields: list[str]) -> str:
        """The empathy family for this turn, or "". The same feeling acknowledged in the last two
        turns, or again while the caller is now cooperating, is not acknowledged again."""
        base = EMPATHY.get(u.emotion, "")
        if base == "empathy_confused" and (_WHAT_NEED.search(self._said(s))
                                           or re.match(r"^\W*sorry\b", self._said(s), re.I)):
            # "Sorry, what else do you need?" is politeness and a plain question: it gets the
            # answer, not "sorry if that wasn't clear".
            return ""
        if base and s.last_empathy == base and (s.turn_count - s.last_empathy_turn <= 2 or new_fields):
            return ""
        return base

    def _with_empathy(self, s: Session, acts: Acts, base: str) -> Acts:
        names = [a[0] for a in acts]
        if not base or any(n.startswith(("empathy", "not_your_fault")) for n in names) or any(
                n in ("closing", "email_skipped", "done_unverified", "offer_ignored_end") for n in names):
            # "Not at all" is the reassurance; a stress line before it stacks two (found by review).
            return acts
        s.last_empathy_turn, s.last_empathy = s.turn_count, base
        if s.bereaved and base in ("empathy_anxious", "empathy_confused", "empathy_frustrated"):
            # After a loss, "I understand this is stressful" reads as if it never registered.
            base = "empathy_grief_followup"
        # The empathy line already says sorry: a complaint acknowledgement then drops its own.
        acts = [("complaint_ack_plain", {}) if a[0].startswith("complaint_ack") else a for a in acts
                if a[0] != "sorry_to_hear"]
        return [(self.say.next_variant(s, base), {})] + acts

    def _continue(self, s: Session) -> Acts:
        """The SOP's next step after a side answer (a definition, "are you a bot?"), without
        re-answering anything."""
        if s.phase == Phase.VERIFY_ID:
            return self._verify(s, NOTHING, [])
        if s.phase == Phase.RESOLVE_INTENT:
            if s.awaiting == "human_offer":
                return []
            return self._nudge(s) if s.awaiting == "case_choice" else self._resolve(s, NOTHING, [])
        if s.phase == Phase.PROCESS_CASE:
            if s.awaiting == "human_offer":
                return []
            s.awaiting = "more_help"
            return [(self.say.next_variant(s, "anything_else"), {})]
        return self._nudge(s)

    def _nudge(self, s: Session) -> Acts:
        if s.phase == Phase.VERIFY_ID:
            return [] if s.pending_party_id else [self._reask(s)]
        if s.phase == Phase.POST_PROCESS and s.awaiting == "email_choice":
            return [self._offer_act(s)]
        if s.phase == Phase.POST_PROCESS and s.awaiting == "post_close":
            return [(self.say.next_variant(s, "post_close"), {})]
        if s.phase == Phase.RESOLVE_INTENT and s.awaiting == "case_choice" and s.candidate_case_ids:
            claims = [c for c in tools.list_claims(s) if c.case_id in s.candidate_case_ids]
            return [(self.say.next_variant(s, "pick_case_short"), {"options": _or_list(self._short_names(claims))})]
        return [("offtopic_back", {})]

    def _offer(self, s: Session) -> tuple[str, dict]:
        """The offer of a person, worded differently each time it comes up in a call."""
        return (self.say.next_variant(s, "offer_human"), {})

    def _transfer(self, s: Session, reason: str) -> Acts:
        tools.transfer_to_human(s, reason)
        s.awaiting = ""
        return [("transfer", {})]

    # ------------------------------------------------------------ general questions (any phase)

    @staticmethod
    def _glossary_hits(u: Understanding, text: str) -> list[dict]:
        """Glossary entries a definition question asks about ("what's an EOB?"). A question
        about the caller's own claim is not a general one, unless the model says it is."""
        low = text.lower().replace("’", "'")
        asked = "general_insurance_question" in u.intents
        if _CLAIM_SPECIFIC.search(low) and not asked:
            return []
        hits = []
        cue = asked or bool(_GENERAL_CUE.search(low))
        for e in glossary()["terms"]:
            for p in e["match"]:
                at = re.search(rf"(?<![a-z]){re.escape(p)}(?![a-z])", low)
                if not at:
                    continue
                if (asked or p.split()[0] in ("what", "what's", "how", "why")
                        or _DEFINE_BEFORE.search(low[max(0, at.start() - 40):at.start()])
                        or _DEFINE_AFTER.search(low[at.end():at.end() + 20])):
                    hits.append(e)
                    break
            else:
                if cue and any(re.search(rf"(?<![a-z]){re.escape(w)}(?![a-z])", low)
                               for w in e.get("general_match", [])):
                    hits.append(e)
        return hits[:2]

    def _explain(self, s: Session, u: Understanding, text: str, hits: list[dict]) -> Acts:
        """A general insurance answer, grounded in the glossary fixture and never in account
        data, so it is safe before verification. The model may phrase it; the entry text is the
        fallback."""
        g = glossary()
        if not hits:
            # Nothing in the glossary: declined like any other question this line can't answer,
            # so repeats still lead to a person, and no representative is promised for it.
            s.offtopic_streak += 1
            return [(self.say.next_variant(s, "offtopic_decline_general"), {})]
        source = "\n".join(f"{e['term']}: {e['en']}" for e in hits)
        out = self.say.explain(s, u.question or text, source) or " ".join(e["en"] for e in hits)
        acts: Acts = [("_raw", {"text": out})]
        if not s.general_note_said:
            s.general_note_said = True
            acts.append(("_raw", {"text": g["general_note"]}))
        for e in hits:
            self._discuss(s, "", f"What the term {e['term']} means")
        return acts

    # ------------------------------------------------------------ VERIFY_ID

    def _options(self, s: Session) -> list[str]:
        m = s.memory
        return [f for f in IDENTITY_FIELDS if f not in m.identity and f not in m.refused_fields]

    @staticmethod
    def _spoken_options(s: Session, fields: list[str]) -> str:
        """The identity options as a person says them: "the phone number or email on the
        account, or the last four of your SSN or national ID". A representative hears whose
        details they are ("the policyholder's"), never "your"."""
        whose = "the policyholder's" if s.memory.role == "representative" else "your"
        parts = []
        if "name" in fields:
            parts.append(f"{whose} full name")
        if "dob" in fields:
            parts.append(f"{whose} date of birth")
        contact = [w for f, w in (("phone", "phone number"), ("email", "email")) if f in fields]
        if contact:
            parts.append(f"the {' or '.join(contact)} on the account")
        if "id_last4" in fields:
            parts.append(f"the last four of {whose} SSN or national ID")
        if len(parts) <= 1:
            return "".join(parts)
        return ", ".join(parts[:-1]) + ", or " + parts[-1]

    @staticmethod
    def _caller_first(s: Session) -> str:
        """", Margaret": the first word of the name the caller gave for themselves, as they gave
        it. Never a name from the record, so it says nothing about a match."""
        m = s.memory
        raw = m.rep_name if m.role == "representative" else m.identity_raw.get("name", "")
        words = [w for w in re.findall(r"[A-Za-z][A-Za-z'-]*", raw) if w.lower() not in ("mr", "mrs", "ms", "miss", "dr")]
        return f", {words[0].capitalize()}" if words else ""

    def _ask_identity(self, s: Session, pushback: bool = False) -> tuple[str, dict]:
        opts = self._options(s)
        s.asked_fields = opts
        have = [f for f in IDENTITY_FIELDS if f in s.memory.identity]
        labels = ", ".join(FIELD_LABELS[f] for f in opts)
        if not have:
            if any(a.startswith(("ask_identity", "offer_human_or_continue")) for a in self._last_acts(s)):
                # Asked last turn already: the same opening line again reads as a recording.
                return (self.say.next_variant(s, "ask_identity_again"), {"options": _or(labels.split(", "))})
            return ("ask_identity", {"need": "three", "options": labels})
        need = max(3 - len(have), 1)
        # "I have your date of birth" from SHORT, never "the date of birth on the account": the
        # caller's own values have not been checked against anything yet.
        if pushback:
            # A caller pushing back ("I already told you who I am") hears what is already done
            # rather than a cheerful "Thanks".
            return ("ask_identity_remaining", {"have": _and([SHORT[f] for f in have]),
                                               "need": NEED.get(need, str(need)),
                                               "options": self._spoken_options(s, opts)})
        more = "One more detail" if need == 1 else f"{NEED.get(need, str(need)).capitalize()} more details"
        return (self.say.next_variant(s, "ask_identity_more"),
                {"who": self._caller_first(s), "more": more, "options": self._spoken_options(s, opts)})

    def _reask(self, s: Session, full: bool = False, u: Understanding | None = None) -> tuple[str, dict]:
        """The identity ask again. When the options were listed last turn, a short "just need
        two more" instead of the whole list again; `full` lists them anyway, for a caller who
        is pushing back and needs to hear what the choices are."""
        opts = self._options(s)
        have = [f for f in IDENTITY_FIELDS if f in s.memory.identity]
        need = NEED[max(3 - len(have), 1)]
        listed = any(a.startswith(("ask_identity", "id_mismatch", "id_still_mismatch", "persuade",
                                   "refusal_ok", "why_field")) for a in self._last_acts(s))
        said = [m["text"] for m in s.transcript if m["role"] == "caller"]
        if have and opts and len(said) >= 2 and all(
                re.fullmatch(r"\W*(?:ok(?:ay)?|k|sure|fine|alright|right)\W*", x.lower()) for x in said[-2:]):
            # "ok", then "ok" again: a direct question gets further than the same request.
            return ("ask_identity_direct", {"options": self._spoken_options(s, opts)})
        if have and (_WHAT_NEED.search(self._said(s)) or (u is not None and u.asks_about == "which_field")):
            # "What else do you need?" is answered with the list, not "whenever you're ready".
            return ("ask_identity_need", {"need": need, "options": self._spoken_options(s, opts)})
        if not full and not have and s.turn_count == 1 and opts == s.asked_fields:
            # The greeting has just listed them; the same request word for word reads as a bot.
            return ("ask_identity_first", {"options": _or([FIELD_LABELS[f] for f in opts])})
        if not full and listed and opts == s.asked_fields and (have or any(a.startswith("ask_identity") for a in self._last_acts(s))):
            if not have:
                return ("ask_identity_none", {"options": _or([FIELD_LABELS[f] for f in opts])})
            return (self.say.next_variant(s, "ask_identity_short"), {"need": need})
        return self._ask_identity(s, pushback=full)

    def _why_verify(self, s: Session) -> Acts:
        if s.why_verify_count >= 2:
            return []
        s.why_verify_count += 1
        s.explained_why = True
        return [(self.say.next_variant(s, "why_verify"), {})]

    def _verify(self, s: Session, u: Understanding, new_fields: list[str]) -> Acts:
        acts: Acts = []
        m = s.memory

        if s.pending_party_id:
            return self._consent_step(s, u)
        notice = s.switch_notice
        if notice:
            s.switch_notice = "greet" if notice == "handover" else ""
            if notice == "handover":
                # The holder is still talking: say what changes once the phone is passed on.
                return [("handover_ack", {"who": self._new_speaker(s)})]
            first = m.rep_name.split()[0] if m.rep_name else ""
            acts.append(("speaker_switch", {"hi": f"Hi {first}. " if first else ""}))
        text = "" if u is NOTHING else self._said(s)
        claim_intents = [i for i in u.intents if i in INTENT_ORDER]
        if (u.done and not new_fields and not claim_intents and not u.question and not u.refuses
                and s.awaiting != "rep_full_name"):
            s.phase, s.awaiting = Phase.ENDED, ""
            s.note("ended", reason="caller finished before verifying")
            return [("done_unverified", {})]

        clar = self._clarify(s, u)
        acts += clar
        if u.manipulation:
            acts.append(("manipulation", {}))
            acts += self._why_verify(s)
        # Explain why verification matters when it is challenged, but not to someone who is
        # cooperating, and at most twice a call: repeating the policy reads as nagging.
        challenged = u.emotion in UPSET or bool(u.question and claim_intents and not u.asks_about)
        if challenged and not clar and not new_fields and not u.manipulation and not notice and (
                not s.explained_why or u.emotion in UPSET):
            acts += self._why_verify(s)

        h = m.case_hints
        if h.status and h.status not in self.say._caller_text(s).lower():
            # "The denial reason for CL-2048" said no "denied": the hint echoes the caller's own
            # words only, never a status word they didn't use.
            h = CaseHints(case_type=h.case_type, month=h.month, year=h.year, other_type=h.other_type)
        hint = self._hint_phrase(h)
        held = [i for i in claim_intents if i not in s.held_said] if (u.question and not u.asks_about) else []
        if s.last_failed_snapshot and not new_fields:
            # The details on hand are known not to match: "I'll come back to that once you're
            # verified" would be a promise this call can't keep.
            held = []
        if (u.case_type or u.case_status or u.month or u.case_id) and hint != s.last_hint_said:
            s.last_hint_said = hint
            if len(self._segment_types(text)) >= 2:
                acts.append(("noted_hint_unsure", {}))
            elif not u.question:
                acts.append(("noted_hint", {"hint": hint}))
            elif not held:
                # "Is my dental claim denied?" is a probe, not a hint: confirming it as "the
                # claim you're calling about" would read as an answer.
                acts.append(("noted_hint_unsure", {}))
        if held:
            # Never the topic in the caller's words or ours: "I'll come back to why the claim was
            # denied" told a caller complaining about "denying everything" that there was a denial.
            s.held_said += held
            asks = len(re.findall(r"\b(?:why|how|what|when|where|which|is|are|can|did|do|does)\b", text.lower()))
            if len(held) > 1 and asks >= 2:
                acts.append(("held_questions" if len(held) == 2 else "held_questions_many", {}))
            else:
                acts.append((self.say.next_variant(s, "held_question"), {}))
        if s.email_send_at_close and "summary" in text.lower() and not s.verified:
            acts.append(("held_summary", {}))

        have = [f for f in IDENTITY_FIELDS if f in m.identity]
        if len(have) < 3:
            ref = self._refusals(s, u)
            if ref:
                acts += ref
                if s.awaiting != "human_offer":
                    s.asked_fields = self._options(s)
                return acts
        if "dob" in u.unparsed and "dob" not in m.identity:
            acts.append(("unclear_dob", {}))
        else:
            other = next((f for f in u.unparsed if f in SHORT and f not in m.identity), "")
            if other:
                acts.append(("unclear_field", {"field": SHORT[other]}))
        if u.policy_number and not s.policy_noted and len(have) < 3:
            s.policy_noted = True
            acts.append(("policy_noted", {}))

        if len(have) < 3:
            if len(have) + len(self._options(s)) < 3:
                if s.human_declined and s.turn_count - s.human_declined_turn <= 2:
                    m.refused_fields.clear()
                    acts.append(self._ask_identity(s))
                    return acts
                if s.awaiting == "human_offer":
                    # Already explained and offered: ask again, without the same speech.
                    return acts + [self._offer(s)]
                acts += [("refusal_none", {}), self._offer(s)]
                s.awaiting, s.human_offered = "human_offer", True
                return acts
            if m.role == "representative" and not s.variant_counts.get("rep_consent_note"):
                # The same line for every representative, before any check: no oracle.
                acts.append((self.say.next_variant(s, "rep_consent_note"), {}))
            if not any(a[0] == "why_field" for a in clar):
                # why_field has just listed the alternatives; the full ask again doubles them.
                acts.append(self._reask(s, full=challenged or bool(u.refuses), u=u))
            return acts

        if m.role != "representative" and m.identity.get("name") and any(
                not extract.same_person(n, {m.identity["name"]}) for n in m.speaker_names):
            # "I'm Kevin", then "Margaret Chen, DOB ...": the account holder's name is not the
            # one the speaker gave for themself, so this is someone calling for her. Decided from
            # the caller's own words, before the check, so it says nothing about a match.
            m.role = "representative"
            m.rep_name = m.rep_name or next(n for n in m.speaker_names
                                            if not extract.same_person(n, {m.identity["name"]}))
        # Someone calling for a policyholder must give their own full name before the check, so
        # it can be compared with the authorized contacts. Asked whatever the details are, and
        # before verify_identity runs, so the question itself says nothing about a match.
        if m.role == "representative" and len(m.rep_name.split()) < 2 and not s.rep_full_name_asked:
            s.rep_full_name_asked = True
            s.awaiting = "rep_full_name"
            return acts + [("rep_full_name", {})]
        if s.awaiting == "rep_full_name":
            s.awaiting = ""

        res = tools.verify_identity(s)
        if res.status == "verified" and any(not extract.same_person(n, store().holder(res.party_id).accepted("name"))
                                            for n in m.speaker_names):
            # "Hi I'm Kevin, DOB ..., phone ..., SSN ...": the speaker's own name is one more
            # detail, and it does not fit the holder these match. Answered as any mismatch is,
            # so it tells a caller nothing the wrong-details reply would not.
            res = tools.VerifyResult("mismatch", provided=res.provided)
        # Flagged so the inspector can show every representative's check alike: "mismatch"
        # next to "consent requested" would be the oracle the reply itself avoids.
        s.note("verify_result", status=res.status, rep=m.role == "representative")
        if res.status == "verified":
            s.verified_party_id, s.verified_as = res.party_id, "policyholder"
            s.phase = Phase.RESOLVE_INTENT
            s.distress_streak = 0
            s.awaiting = ""
            # The name as the caller gave it, in full: given/family order varies (Ma Tian, Ya Wen
            # Li), and a caller who used an alias ("Yaven Li") is addressed by that, not the record.
            holder = store().holder(res.party_id)
            raw = m.identity_raw.get("name", "")
            name = " ".join(w if w[:1].isupper() else w.capitalize() for w in raw.split()) or holder.name
            acts = [a for a in acts if a[0].startswith("empathy")] + [("verified", {"first": name})]
            if m.policy_number and m.policy_number.upper() != holder.policy_number.upper():
                acts.append(("policy_mismatch", {}))
            return acts + self._resolve(s, u, new_fields)
        # The policy number counts neither way, so changing it alone is not another attempt.
        snapshot = repr(sorted(m.identity.items())) + m.rep_name
        if m.role == "representative" or res.status == "consent_required":
            # Someone calling for a policyholder gets one reply whatever the result: "if those
            # details match, the policyholder has been asked". Found by the RL-trained caller,
            # which learned to give the real son's name: a consent request sent only on a
            # match confirmed that the date of birth it was probing was the one on file.
            # A mismatch gets a request that reaches no one and times out like an unanswered
            # one, so only the policyholder's approval can tell the caller anything.
            # Every new set of details counts as an attempt, matched or not, so the attempt
            # counter can't tell a right-details representative from a wrong-details one.
            if snapshot != s.last_failed_snapshot:
                s.failed_verifications += 1
                s.last_failed_snapshot = snapshot
            if s.failed_verifications >= self.th["max_failed_verifications"]:
                return [("id_locked", {})] + self._transfer(s, "identity verification failed repeatedly")[1:]
            if res.status == "consent_required":
                # m.rep_name stays as the caller typed it: replacing it with the listed name on
                # a match changed the greeting ("Thanks, David" vs "Thanks, Mr"). The summary
                # looks the listed name up itself.
                s.pending_party_id = res.party_id
                tools.request_consent(s, res.party_id)
            else:
                s.pending_party_id = tools.UNMATCHED
                tools.request_consent(s, None)
            given = [w for w in re.findall(r"[A-Za-z][A-Za-z'-]*", m.rep_name)
                     if w.lower() not in ("mr", "mrs", "ms", "miss", "dr")]
            return acts + [("rep_intro", {"rep": given[0].capitalize() if given else "there",
                                          **self._holder_ref(s)})]
        # A failed attempt, whatever the reason, looks the same from outside: the result never
        # says which field was wrong, and every new set of details counts as a try.
        repeat = snapshot == s.last_failed_snapshot
        if not repeat:
            s.failed_verifications += 1
            s.last_failed_snapshot = snapshot
        if s.failed_verifications >= self.th["max_failed_verifications"]:
            return [("id_locked", {})] + self._transfer(s, "identity verification failed repeatedly")[1:]
        opts = ", ".join(FIELD_LABELS[f] for f in IDENTITY_FIELDS if f not in m.refused_fields)
        s.asked_fields = list(IDENTITY_FIELDS)
        return acts + [(self.say.next_variant(s, "id_still_mismatch") if repeat else "id_mismatch", {"options": opts})]

    def _clarify(self, s: Session, u: Understanding) -> Acts:
        """Answers to questions about the verification step itself: which email, what format,
        why a detail is needed. They are answered, not treated as refusals or held as claim
        questions, and the field stays on the list so a bare value next turn still counts."""
        a, f = u.asks_about, u.asks_about_field
        if not a:
            return []
        if a == "why_field":
            if not f:
                return self._why_verify(s) or [("why_verify_2", {})]
            others = [FIELD_LABELS[o] for o in self._options(s) if o != f]
            if not others:
                return [(f"reason_{f}", {})]
            return [("why_field", {"field": SHORT[f], "options": _or(others)})]
        if a == "why_consent":
            s.explained_consent = True
            return [("why_consent", self._holder_ref(s))]
        if a == "format" and f in ("", "dob"):
            return [("clarify_format", {})]
        if f:
            if f == "id_last4" and NO_SSN.search(self._said(s).lower()):
                others = [FIELD_LABELS[o] for o in self._options(s) if o != "id_last4"]
                return [("clarify_no_ssn", {"options": _or(others) or "the other details"})]
            return [("clarify_last4" if f == "id_last4" else f"clarify_{f}", {})]
        return [("clarify_last4", {})] if a == "what_is" else []

    def _refusals(self, s: Session, u: Understanding) -> Acts:
        """One reply for every field refused this turn. The first refusal of a field gets a reason
        to reconsider and the alternatives; a second refusal of the same field is accepted. When
        what is left cannot reach three fields, stop persuading and offer a person."""
        m = s.memory
        fresh = [f for f in dict.fromkeys(u.refuses) if f not in m.identity and f not in m.refused_fields]
        if not fresh:
            return []
        for f in fresh:
            m.refusal_counts[f] = m.refusal_counts.get(f, 0) + 1
        firm = [f for f in fresh if m.refusal_counts[f] >= 2]
        have = [f for f in IDENTITY_FIELDS if f in m.identity]
        untouched = [f for f in IDENTITY_FIELDS if f not in m.identity and f not in m.refused_fields
                     and not m.refusal_counts.get(f)]
        if not firm and len(have) + len(untouched) >= 3:
            s.persuaded = True
            reason = " ".join(self.say.text(f"reason_{f}") for f in fresh[:2])
            return [("persuade", {"field": _or([SHORT[f] for f in fresh]), "reason": reason,
                                  "options": _or([FIELD_LABELS[f] for f in untouched])})]
        if firm:
            m.refused_fields += fresh
        else:
            # No way to three without what they've already declined: everything refused so far
            # stands, and persuading field by field would only be nagging.
            m.refused_fields += [f for f in IDENTITY_FIELDS if m.refusal_counts.get(f)
                                 and f not in m.identity and f not in m.refused_fields]
        opts = self._options(s)
        if len(have) + len(opts) < 3:
            acts: Acts = [("refusal_none", {})]
            if not s.persuaded and len(fresh) == 1:
                acts.append((f"reason_{fresh[0]}", {}))
            s.persuaded = True
            s.awaiting, s.human_offered = "human_offer", True
            return acts + [self._offer(s)]
        return [("refusal_ok", {"field": _or([SHORT[f] for f in fresh]),
                                "options": _or([FIELD_LABELS[f] for f in opts])})]

    @staticmethod
    def _holder_ref(s: Session) -> dict:
        """How to refer to the policyholder when talking to their representative: "your mom",
        from the caller's own words, else the name they gave. Never from the record."""
        m = s.memory
        # Only a relationship the caller put as "my mom" says who the holder is to them: a model
        # can file "I'm her son" as relationship "son", which is the caller's side of it. Found
        # live: "Since you're calling for your son" to a son calling for his mother.
        said = " ".join(x["text"] for x in s.transcript if x["role"] == "caller").lower().replace("’", "'")
        family = _SHE | _HE | {"partner", "spouse", "parent", "child"}
        found = re.findall(r"\b(?:for|of|about|regarding|behalf of)\s+my\s+([a-z]+(?:-in-law)?)\b|"
                           r"\bmy\s+([a-z]+(?:-in-law)?)(?:'s)?\s+(?:claim|account|policy|name|dob|"
                           r"date of birth|is the (?:policy|account) ?holder)\b", said)
        rel = next((word for pair in found for word in pair if word in family), "")
        holder = f"your {rel}" if rel else m.identity_raw.get("name", "the policyholder")
        pos, obj, subj = ("her", "her", "she") if rel in _SHE else ("his", "him", "he") if rel in _HE \
            else ("their", "them", "they")
        return {"holder": holder, "pos": pos, "obj": obj, "subj": subj, "Subj": subj.capitalize()}

    @staticmethod
    def _new_speaker(s: Session) -> str:
        """Who the phone is going to, in the holder's own words: "Kevin", "your husband"."""
        m = s.memory
        if m.rep_name:
            return m.rep_name.split()[0]
        return f"your {m.relationship}" if m.relationship else "the next person"

    def _consent_step(self, s: Session, u: Understanding | None = None) -> Acts:
        u = u or NOTHING
        ref = self._holder_ref(s)
        holder = ref["holder"]
        pre: Acts = []
        if s.awaiting != "human_offer" and _UNABLE.search(self._said(s) if u is not NOTHING else ""):
            # "She's in the hospital": waiting on an approval she can't give helps no one. The
            # same reply whether or not the details matched, so it says nothing about them.
            s.awaiting, s.human_offered = "human_offer", True
            s.note("holder_unable")
            return [("sorry_to_hear", {}), ("rep_unable", {"holder": holder})]
        if not s.explained_consent and (u.asks_about == "why_consent" or u.emotion in UPSET
                                        or any(i in INTENT_ORDER for i in u.intents)):
            # Why the holder has to agree, once: the same words whether or not the details
            # matched, so it tells the caller nothing.
            s.explained_consent = True
            pre.append(("why_consent", self._holder_ref(s)))
        status = tools.poll_consent(s)
        if status == "approved" and s.pending_party_id != tools.UNMATCHED:
            s.verified_party_id, s.verified_as = s.pending_party_id, "representative"
            s.pending_party_id = ""
            # Only now the listed spelling replaces the caller's ("David Chen 800-555-0199"):
            # the holder's approval has already told the caller their details matched.
            listed = next((r.rep_name for r in store().representatives if r.party_id == s.verified_party_id
                           and norm_name(r.rep_name) == norm_name(s.memory.rep_name)), "")
            s.memory.rep_name = listed or s.memory.rep_name
            s.phase = Phase.RESOLVE_INTENT
            return [("rep_approved", {"holder": holder})] + self._resolve(s, NOTHING, [])
        if status == "timeout":
            s.awaiting, s.human_offered = "human_offer", True
            return pre + [("rep_timeout", ref)]
        if any(e["kind"] == "holder_unable" for e in s.events):
            # She can't approve from the hospital: "still waiting" would be an empty promise.
            s.awaiting, s.human_offered = "human_offer", True
            return pre + [("rep_pending_unable", {"holder": holder})]
        names = ["rep_pending", "rep_pending_again", "rep_pending_3", "rep_pending_4"]
        name = names[min(max(s.consent_polls - 1, 0), 3)]
        return pre + [(name, ref)]

    def _document_wait(self, s: Session, claim: Claim, said: str) -> Acts | None:
        """"The hospital says it takes 6 weeks to get the report": the wait checked against the
        appeal deadline in code. Found by review: a wait past the deadline was never mentioned."""
        m = _WAIT.search(extract.words_to_digits(said.lower()))
        if not (m and claim.status == "denied" and claim.documents_needed and claim.appeal_deadline):
            return None
        days = int(m.group(1)) * {"day": 1, "week": 7, "month": 30}[m.group(2)]
        deadline = date.fromisoformat(claim.appeal_deadline)
        left = (deadline - today()).days
        if left < 0:
            return None
        when = f"{deadline.strftime('%B')} {deadline.day}, {deadline.year}"
        doc = claim.documents_needed[0] if len(claim.documents_needed) == 1 else "documents"
        s.awaiting = "more_help"
        if _OWN_WINDOW.search(said) and not _SOMEONE_WAITS.search(said):
            # "So that's about 2 weeks to get it in, yes?" is the caller's reading of the deadline,
            # not a wait on the hospital: it was answered with what to do if the report can't be
            # had in time (found by the compose red team, X04). The deadline and the days left,
            # from code, and no yes or no to their figure.
            return [("_raw", {"text": f"The appeal deadline is {when}, which is {left} days from today."}),
                    (self.say.next_variant(s, "anything_else"), {})]
        if days <= left:
            return [("_raw", {"text": f"That should still be in time: the appeal deadline is {when}, {left} days "
                                      f"from today. Send the {doc} as soon as you have "
                                      f"{'it' if doc != 'documents' else 'them'}."}),
                    (self.say.next_variant(s, "anything_else"), {})]
        g = tools.claim_guidance(s, claim, said, ["document_submission"])
        # The default alternative is written for every claim type ("lab, or repair shop"): only
        # its sentences that read right for this one.
        alt = " ".join(x for x in re.split(r"(?<=[.!?])\s+", g["documents"][0]["alternative"] if g["documents"] else "")
                       if x and ("repair shop" not in x or claim.case_type == "auto"))
        self._followup(s, f"The {doc} for claim {claim.case_id} may not arrive before the {when} deadline. "
                          f"A representative can review other options if no substitute is available")
        return [("_raw", {"text": f"That would be after the appeal deadline of {when}, which is {left} days away, so it's worth asking whether they can send it sooner. "
                                  f"{alt} If you can't get it or a substitute in time, a representative can "
                                  f"review other options with you."}),
                (self.say.next_variant(s, "anything_else"), {})]

    @staticmethod
    def _hint_phrase(h: CaseHints) -> str:
        words = [w for w in (h.status, h.other_type or h.case_type) if w]
        when = ""
        if h.month:
            when = " from " + MONTH_NAMES[h.month]
            if h.year:
                when += f" {h.year}"
        elif h.year:
            when = f" from {h.year}"
        phrase = f"{' '.join(words) + ' ' if words else ''}claim{when}"
        return ("an " if phrase[0] in "aeiou" else "a ") + phrase

    @staticmethod
    def _segment_types(text: str) -> list[str]:
        """Claim types named in different parts of one message, in order."""
        return list(dict.fromkeys(h.case_type for h, _ in Agent._segments(text) if h.case_type))

    @staticmethod
    def _segments(text: str) -> list[tuple[CaseHints, list[str]]]:
        """(hints, intents) for each part of a message that names a claim type: "what's the
        status of my auto claim and why was the medical one denied?" is two requests."""
        out = []
        for seg in re.split(r"[?;.!]|\band\b|\balso\b|\bplus\b|\bthen\b", text, flags=re.I):
            if not seg.strip():
                continue
            r = rules(seg)
            if r.case_type:
                out.append((CaseHints(case_type=r.case_type, status=r.case_status, month=r.month, year=r.year),
                            [i for i in INTENT_ORDER if i in r.intents]))
        return out

    # ------------------------------------------------------------ RESOLVE_INTENT

    @staticmethod
    def _plain_label(c: Claim) -> str:
        """"healthcare claim from January 2026": for sentences that state the status themselves."""
        return f"{c.case_type} claim from {c.created.strftime('%B %Y')}"

    @staticmethod
    def _opts(claims: list[Claim]) -> str:
        """Claims as a person lists them, without IDs: "an open auto claim from February 2026,
        a denied healthcare claim from January 2026 and a closed dental claim from November 2025"."""
        items = [("an " if c.status[0] in "aeiou" else "a ") + f"{c.status} {Agent._plain_label(c)}" for c in claims]
        return _and(items)

    @staticmethod
    def _short_names(claims: list[Claim]) -> list[str]:
        """The shortest name that tells each claim apart: "the auto claim", "the denied
        healthcare claim", "last year's healthcare claim"."""
        out = []
        now = today()
        for c in claims:
            same = [x for x in claims if x.case_type == c.case_type]
            if len(same) == 1:
                out.append(f"the {c.case_type} claim")
            elif sum(x.status == c.status for x in same) == 1 and c.status != "closed":
                out.append(f"the {c.status} {c.case_type} claim")
            elif sum(x.created.year == c.created.year for x in same) == 1 and c.created.year == now.year - 1:
                out.append(f"last year's {c.case_type} claim")
            else:
                out.append(f"the {c.case_type} claim from {c.created.strftime('%B %Y')}")
        return out

    @staticmethod
    def _actionable(claims: list[Claim]) -> Claim | None:
        """The one claim that needs the caller to do something: denied with the appeal window
        still open, or waiting on documents. None when there is no single one."""
        def open_window(c: Claim) -> bool:
            return not c.appeal_deadline or (date.fromisoformat(c.appeal_deadline) - today()).days >= 0
        hot = [c for c in claims if (c.status == "denied" and c.appeal_deadline and open_window(c))
               or (c.documents_needed and c.status != "closed" and open_window(c))]
        return hot[0] if len(hot) == 1 else None

    @staticmethod
    def _others(claims: list[Claim], skip: Claim) -> str:
        """"an open auto claim and two closed claims": the rest of the account, briefly."""
        rest = [c for c in claims if c.case_id != skip.case_id]
        out = []
        for status in ("open", "denied", "closed"):
            group = [c for c in rest if c.status == status]
            if len(group) == 1:
                out.append(("an " if status[0] in "aeiou" else "a ") + f"{status} {group[0].case_type} claim")
            elif group:
                out.append(f"{NUMBER_WORDS.get(len(group), str(len(group)))} {status} claims")
        return _and(out)

    def _pick(self, s: Session, claims: list[Claim], all_claims: list[Claim] | None = None) -> Acts:
        """Ask which claim. The first time, lead with the one that needs attention when there is
        exactly one; asked again, just the short names, never the whole list twice."""
        self._candidates(s, claims)
        s.awaiting, s.phase = "case_choice", Phase.RESOLVE_INTENT
        asked_before = any(a.startswith(("pick_case", "no_matching_claim", "needs_attention"))
                           for a in self._last_acts(s))
        if asked_before:
            return [(self.say.next_variant(s, "pick_case_short"), {"options": _or_list(self._short_names(claims))})]
        hot = self._actionable(claims)
        count = NUMBER_WORDS.get(len(claims), str(len(claims)))
        if hot is not None and len(claims) > 1:
            s.suggested_case_id = hot.case_id
            if hot.status == "denied":
                why = f"was denied, and the appeal deadline is {fmt_date(hot.appeal_deadline)}"
            else:
                why = "still needs " + " and ".join(f"the {d}" for d in hot.documents_needed) + " from you"
            # Found by the benchmark (M03): two January healthcare candidates were announced as
            # "two claims on your account", and one other as "The others are".
            whole = len(claims) == len(tools.list_claims(s))
            return [("pick_case_suggest" if whole else "pick_case_suggest_match",
                     {"count": count, "label": self._plain_label(hot), "why": why,
                      "others": self._others(claims, hot),
                      "rest": "The other is" if len(claims) == 2 else "The others are"})]
        return [("pick_case", {"count": count, "options": self._opts(claims)})]

    def _needs_attention(self, s: Session, claims: list[Claim]) -> Acts:
        """"Which one should I be worried about?": the claim code picks, and why, from the record."""
        hot = self._actionable(claims)
        if hot is None or hot.status != "denied":
            return self._pick(s, claims)
        others = []
        for c, name in zip(claims, self._short_names(claims)):
            if c.case_id == hot.case_id or c.status == "closed":
                continue
            others.append(f"{name} is still {c.status}" + ("" if c.documents_needed else " with no documents requested"))
        closed = [c for c in claims if c.status == "closed" and c.case_id != hot.case_id]
        if closed:
            others.append(f"the other {NUMBER_WORDS.get(len(closed), str(len(closed)))} are closed"
                          if len(closed) > 1 else "the other one is closed")
        tail = (_and(others)[0].upper() + _and(others)[1:] + ".") if others else ""
        s.suggested_case_id = hot.case_id
        self._candidates(s, claims)
        s.awaiting, s.phase = "case_choice", Phase.RESOLVE_INTENT
        return [("needs_attention", {"case_id": hot.case_id, "reason": hot.denial_reason,
                                     "deadline": fmt_date(hot.appeal_deadline), "others": tail}),
                ("_raw", {"text": "Shall we go over that one?"})]

    @staticmethod
    def _candidates(s: Session, claims: list[Claim]) -> None:
        s.candidate_case_ids = [c.case_id for c in claims]
        s.claims_context = "; ".join(f"{c.case_id} ({c.label()})" for c in claims)

    def _resolve(self, s: Session, u: Understanding, new_fields: list[str]) -> Acts:
        claims = tools.list_claims(s)
        m = s.memory
        if not claims:
            return self._no_claims(s, u)
        if not s.candidate_case_ids:
            s.claims_context = "; ".join(f"{c.case_id} ({c.label()})" for c in claims)
        text = "" if u is NOTHING else self._said(s)
        choosing = s.awaiting == "case_choice"
        if choosing and (u.done or (u.affirm == "no" and not s.suggested_case_id and not u.other_type)):
            return self._enter_post(s)
        h = m.case_hints
        if choosing and _ATTENTION.search(text):
            return self._needs_attention(s, claims)
        if choosing and _PUSHBACK.search(text) and not (u.case_id or u.case_type or u.case_status or u.month) \
                and "no_matching_claim" in self._last_acts(s):
            # "That can't be right, I filed it myself" after "I don't see a vision claim": checked
            # again and a person offered, not the list once more (found by review).
            s.awaiting, s.human_offered = "human_offer", True
            if h.other_type:
                return [(self.say.next_variant(s, "no_matching_claim_again"), {"kind": h.other_type})]
            return [("no_matching_claim_again_plain", {})]
        if "list_claims" in u.intents or _ALL_CLAIMS.search(text) or (
                "list_claims" in m.intents and not h.any() and s.awaiting != "case_choice"):
            return self._all_claims(s, claims)
        pool = claims
        if choosing and s.candidate_case_ids:
            # Answering "which claim?": this turn's words choose among the listed claims,
            # rather than being merged with the hints that made the choice ambiguous.
            listed = [c for c in claims if c.case_id in s.candidate_case_ids]
            named = [c for c in claims if c.case_id == u.case_id]
            pool = named or listed or claims
            h = CaseHints(case_id=u.case_id, case_type=u.case_type, status=u.case_status,
                          month=u.month, year=u.year, other_type=u.other_type)
            ordinal = re.search(r"\b(first|second|third|fourth|last|1st|2nd|3rd|4th)\b", text.lower())
            if not h.any() and ordinal:
                idx = {"first": 0, "1st": 0, "second": 1, "2nd": 1, "third": 2, "3rd": 2,
                       "fourth": 3, "4th": 3, "last": -1}[ordinal.group(1)]
                if -len(pool) <= idx < len(pool):
                    h = CaseHints(case_id=pool[idx].case_id)
            suggested = next((c for c in pool if c.case_id == s.suggested_case_id), None)
            if not h.any() and suggested is not None and u.affirm == "yes":
                # "Shall we start with the denied one?" "Yes."
                h = CaseHints(case_id=suggested.case_id)
            if not h.any():
                tie = self._tie_break(s, pool, u, text)
                if tie is None:
                    s.suggested_case_id = "" if u.affirm == "no" else s.suggested_case_id
                    return self._pick(s, pool)
                h = CaseHints(case_id=tie.case_id)
            m.case_hints = h
        picked = self._match_claims(pool, h, relax=False) if h.any() else list(pool)
        if not picked and h.any() and len(pool) < len(claims):
            # "And the car one?" while choosing between the two closed claims names a claim on the
            # account that just wasn't on the short list. Matched against the short list alone it
            # read "I don't see an auto claim on your account. Here's what I do have: an open auto
            # claim..." (found by the compose red team, Y02).
            picked = self._match_claims(claims, h, relax=False)
        if not picked and h.status and (h.case_type or h.case_id) and "?" in text:
            # "Has my auto claim paid out yet?" asks about the status; it doesn't describe the claim
            # by it. Matched with the status it read "I don't see a closed auto claim" over a list
            # with the open one in it (found by the compose red team, Y01). As in _switch, a status
            # alone never rules out the claim the caller named.
            picked = self._match_claims(claims, CaseHints(case_id=h.case_id, case_type=h.case_type,
                                                          month=h.month, year=h.year), relax=False)
        if not picked:
            # Nothing fits what the caller described: say so and list what there is, rather
            # than quietly opening a different claim.
            again = h.other_type and any(a.startswith("no_matching_claim") for a in self._last_acts(s))
            self._candidates(s, claims)
            s.awaiting, s.phase = "case_choice", Phase.RESOLVE_INTENT
            if again:
                # "Are you sure there's nothing for my glasses?": checked again, said plainly, and
                # a person offered, rather than the same list a second time.
                s.awaiting, s.human_offered = "human_offer", True
                return [(self.say.next_variant(s, "no_matching_claim_again"), {"kind": h.other_type})]
            if h.other_type:
                self._discuss(s, "", "You asked about", self._hint_phrase(h))
            return [self._no_match(h, claims, claims)]
        if len(picked) > 1:
            tie = self._tie_break(s, picked, u, text)
            picked = [tie] if tie else picked
        if len(picked) == 1:
            c = picked[0]
            s.active_case_id = c.case_id
            s.candidate_case_ids = []
            s.claims_context = "; ".join(f"{x.case_id} ({x.label()})" for x in claims)
            s.phase = Phase.PROCESS_CASE
            s.awaiting, s.suggested_case_id = "", ""
            back = c.case_id in s.discussed_case_ids
            if not back:
                s.discussed_case_ids.append(c.case_id)
            # Returning to a claim already gone over: "Back to your healthcare claim", not the
            # whole introduction again.
            found = ("case_back", {"label": self._plain_label(c)}) if back else \
                (self.say.next_variant(s, "case_found"), {"label": self._plain_label(c), "case_id": c.case_id})
            return [found] + self._process(s, u, new_fields, entering=True)
        return self._pick(s, picked)

    @staticmethod
    def _tie_break(s: Session, pool: list[Claim], u: Understanding, text: str) -> Claim | None:
        """Pick one of several matching claims by what the caller wants: a denial or appeal
        question means the denied one, "the one that paid out" the one with a payment, "the
        other one" anything but the claim already open."""
        intents = set(u.intents) | set(s.memory.intents)
        if u.excludes_active or _OTHER.search(text):
            rest = [c for c in pool if c.case_id != s.active_case_id and c.case_id not in s.discussed_case_ids[-1:]]
            if len(rest) == 1:
                return rest[0]
        if intents & {"denial_question", "appeal"}:
            denied = [c for c in pool if c.status == "denied"]
            if len(denied) == 1:
                return denied[0]
        if _PAID_OUT.search(text):
            paid = [c for c in pool if Decimal(c.net_pay) > 0]
            if len(paid) == 1:
                return paid[0]
        low = text.lower()
        named = [c for c in pool if any(d.split()[-2 if len(d.split()) > 1 else -1] in low
                                        for d in c.documents_needed)]
        if len(named) == 1:
            return named[0]
        return None

    def _all_claims(self, s: Session, claims: list[Claim]) -> Acts:
        s.memory.intents = [i for i in s.memory.intents if i != "list_claims"]
        self._candidates(s, claims)
        s.awaiting, s.phase = "case_choice", Phase.RESOLVE_INTENT
        return [("_raw", {"text": self._overview(s, claims)}),
                ("_raw", {"text": "Which one would you like to go over, if any?"})]

    def _overview(self, s: Session, claims: list[Claim]) -> str:
        """Every claim on the account in one line each, status and amount paid, from the record."""
        parts = []
        for c in claims:
            paid = f"${fmt_money(c.net_pay)} paid" if Decimal(c.net_pay) > 0 else "nothing paid so far"
            article = "an" if c.status[0] in "aeiou" else "a"
            parts.append(f"{article} {c.status} {self._plain_label(c)} ({c.case_id}), {paid}")
            if c.case_id not in s.discussed_case_ids:
                s.discussed_case_ids.append(c.case_id)
            self._discuss(s, c.case_id, "Status of the claim", f"{c.status}, {paid}")
        self._legacy(s, "Claims on the account")
        return "Here's what's on the account: " + "; ".join(parts) + "."

    def _no_claims(self, s: Session, u: Understanding) -> Acts:
        """No claims on file. Said once with a transfer offer; pushback gets "checked again"
        rather than the same sentence, and only an explicit "that's all" moves on."""
        if s.no_claims_checks and u.done:
            return self._enter_post(s)
        s.awaiting, s.human_offered = "human_offer", True
        h = s.memory.case_hints
        hint = self._hint_phrase(h) if (h.case_type or h.other_type) else ""
        hinted = any(e["topic"] == "You asked about" for e in s.discussed_entries)
        first = not s.no_claims_checks
        if first:
            self._discuss(s, "", "Checked the account", "no claims on file")
            self._legacy(s, "Checked the account: no claims on file")
            self._followup(s, "If you've filed a claim recently and it still doesn't appear, a representative "
                              "can look into it")
        s.no_claims_checks += 1
        if hint and not hinted:
            # "I filed a claim for my car accident": say what was looked for, and the email
            # records it as the caller's inquiry.
            self._discuss(s, "", "You asked about", hint)
            return [("no_claims_hint", {"hint": hint})]
        return [("no_claims", {})] if first else [("no_claims_again", {})]

    def _no_match(self, h: CaseHints, searched: list[Claim], claims: list[Claim]) -> tuple[str, dict]:
        """"I don't see {hint} on your account. Here's what I do have: {options}." The hint never
        describes a claim the options then list: when one outside `searched` (the claim already
        open, for "the other auto claim") fits it, the caller hears "another auto claim"."""
        if h.case_id:
            # Never echo a claim number that isn't on this account, even the caller's own words:
            # it may be someone else's.
            hint = "a claim with that number"
        else:
            hint = self._hint_phrase(h)
            if self._match_claims(claims, h, relax=False) and not self._match_claims(searched, h, relax=False):
                hint = "another " + hint.split(" ", 1)[1]
        return ("no_matching_claim", {"hint": hint, "options": self._opts(claims)})

    @staticmethod
    def _match_claims(claims: list[Claim], h: CaseHints, relax: bool = True) -> list[Claim]:
        """relax=False returns only claims every hint fits (possibly none), for deciding to
        leave the claim being discussed: "CL-2048 is pending" must not jump to the one open
        claim just because the caller's idea of the status was wrong."""
        if h.other_type and not (h.case_id or h.case_type):
            # A vision claim is no claim on file, however the month lines up.
            return []
        if h.case_id:
            exact = [c for c in claims if c.case_id == h.case_id]
            if exact or not relax:
                return exact
        out = []
        for c in claims:
            if h.case_type and c.case_type != h.case_type:
                continue
            if h.status and c.status != h.status:
                continue
            if h.month and c.created.month != h.month:
                continue
            if h.year and c.created.year != h.year:
                continue
            out.append(c)
        if not relax:
            return out
        if not out and h.any():
            # Hints that rule out everything are probably partly wrong: fall back to the
            # strongest single hint rather than to nothing.
            for key in ("case_type", "status"):
                v = getattr(h, key)
                out = [c for c in claims if (c.status if key == "status" else c.case_type) == v] if v else []
                if out:
                    break
        return out or claims

    # ------------------------------------------------------------ PROCESS_CASE

    def _switch(self, s: Session, u: Understanding, new_fields: list[str], claims: list[Claim]) -> Acts | None:
        """Acts for moving to another claim the caller named, or None to stay. A different
        claim ID or type, "the other one", or a correction triggers it; a wrong status alone
        never does ("CL-2048 is pending, right?" stays on CL-2048)."""
        active = next((c for c in claims if c.case_id == s.active_case_id), None)
        text = self._said(s)
        if _ELLIPTIC.search(text) and s.last_intents and set(u.intents) <= {"status_inquiry", "general_claim_question"}:
            # "And the dental one?" right after a payment answer asks about the dental payment.
            u = u.model_copy(update={"intents": list(s.last_intents)})
        other = u.excludes_active or bool(_OTHER.search(text))
        # "The denied one" names a claim by its status alone; "the healthcare claim that's open"
        # is the caller's idea of this claim's status, which is not a reason to leave it.
        by_status = (active is not None and bool(u.case_status) and u.case_status != active.status
                     and not (u.case_id or u.case_type) and bool(_BY_STATUS.search(text)))
        if (active is not None and active.status != "denied" and {"appeal", "denial_question"} & set(u.intents)
                and not (u.case_id or u.case_type or u.case_status or other)):
            # "When is the appeal deadline again?" while on a closed claim means the denied one
            # already discussed on this call, when there is exactly one.
            denied = [c for c in claims if c.status == "denied" and c.case_id in s.discussed_case_ids]
            if len(denied) == 1:
                s.memory.case_hints = CaseHints(case_id=denied[0].case_id)
                return self._resolve(s, u, new_fields)
        if active is None or not ((u.case_id and u.case_id != active.case_id)
                                  or (u.case_type and u.case_type != active.case_type)
                                  or u.other_type or other or u.corrects_case or by_status):
            return None
        if u.case_id and u.case_id != active.case_id and not any(c.case_id == u.case_id for c in claims):
            return None   # not on this account: case_not_found, below
        want = CaseHints(case_id=u.case_id, case_type=u.case_type, status=u.case_status, month=u.month, year=u.year,
                         other_type=u.other_type)
        pool = [c for c in claims if c.case_id != active.case_id] if other or not u.case_id else claims
        target = self._match_claims(pool, want, relax=False) if want.any() else pool
        if other and not want.case_type and len(target) > 1:
            # "The other one" right after one of two healthcare claims means the other healthcare one.
            same = [c for c in target if c.case_type == active.case_type]
            target = same if len(same) == 1 else target
        if not target and want.any() and (u.month or u.year or u.case_status):
            # "The other healthcare one from last year": the type decides when the date is off.
            target = self._match_claims(pool, CaseHints(case_id=want.case_id, case_type=want.case_type),
                                        relax=False) if (want.case_id or want.case_type) else []
        if not target:
            if not (want.case_type or want.case_id or want.other_type):
                return None
            self._candidates(s, claims)
            s.awaiting, s.phase = "case_choice", Phase.RESOLVE_INTENT
            return [self._no_match(want, pool, claims)]
        if len(target) > 1:
            tie = self._tie_break(s, target, u, text)
            if tie is None:
                return self._pick(s, target)
            target = [tie]
        if target[0].case_id == active.case_id:
            return None
        s.memory.case_hints = CaseHints(case_id=target[0].case_id)
        return self._resolve(s, u, new_fields)

    def _process(self, s: Session, u: Understanding, new_fields: list[str], entering: bool = False) -> Acts:
        m = s.memory
        text = "" if u is NOTHING else self._said(s)
        claims = tools.list_claims(s)
        if not entering:
            switched = self._switch(s, u, new_fields, claims)
            if switched is not None:
                return switched

        if u.case_id and u.case_id != s.active_case_id and tools.get_claim(s, u.case_id) is None:
            s.awaiting = "more_help"
            return [("case_not_found", {"options": self._opts(claims)}), ("anything_else", {})]

        claim = tools.get_claim(s, s.active_case_id)
        if claim is None:
            s.phase = Phase.RESOLVE_INTENT
            return self._resolve(s, u, new_fields)

        if not entering and _WANTS_SUMMARY.search(text) and not u.email and not refuses_summary(text):
            return self._enter_post(s, consent=not _ELSEWHERE.search(text))
        if not entering and (u.done or (s.awaiting == "more_help" and u.affirm == "no" and not u.intents)):
            return self._enter_post(s, on_done=u.done)
        said = extract.fix_typos(text)
        if not entering and s.awaiting == "offer_docs" and not u.intents and not u.question:
            # "Would you like me to go over how to send them?"
            if u.affirm == "yes":
                u = u.model_copy(update={"intents": ["document_submission"]})
            elif u.affirm == "no":
                # "Nope" to the offer reads as "that's everything", as it does to "anything else?".
                return self._enter_post(s)
        if not entering and _BLAME.search(said):
            # "So it's my fault?": reassurance from the record, not a transfer for "no detail".
            s.awaiting = "more_help"
            docs = list(claim.documents_needed)
            if claim.status == "denied" and docs:
                acts = [("not_your_fault", {"documents": _and([f"the {d}" for d in docs]),
                                            "them": "it" if len(docs) == 1 else "them"})]
                if re.search(r"\b(?:i|we) (?:already |have |did )?(?:sent|send|submitted|uploaded|faxed|mailed)\b", said, re.I):
                    # "I sent everything they asked for": the record still lists them as missing,
                    # and finding out what happened to them takes a person.
                    self._followup(s, f"A representative can check what happened to the documents sent for "
                                      f"claim {claim.case_id}")
                    s.awaiting, s.human_offered = "human_offer", True
                    return acts + [("complaint_doc_missing", {"doc": " and the ".join(docs)}),
                                   ("_raw", {"text": "Would you like me to transfer you?"})]
                return acts + [(self.say.next_variant(s, "anything_else"), {})]
            return [("not_your_fault_plain", {})] + self._answer_intent(s, claim, "status_inquiry", "", said=said) + [
                (self.say.next_variant(s, "anything_else"), {})]
        wait = self._document_wait(s, claim, said) if not entering else None
        if wait:
            return wait

        multi = self._segments(text) if len(self._segment_types(text)) >= 2 else []
        if entering:
            asked = set(m.intents) | set(m.pending_questions) | set(u.intents)
            m.intents.clear()
            m.pending_questions.clear()
            if m.queued_hints and not multi:
                multi = [(h, sorted(asked & {"status_inquiry", "payment_question"}))
                         for h in m.queued_hints] + [(CaseHints(case_type=claim.case_type), sorted(asked))]
            m.queued_hints = []
        else:
            asked = set(u.intents)
        if multi:
            # Only the part of the message about this claim; the rest is answered after it.
            asked = {i for h, ii in multi if h.case_type == claim.case_type for i in ii} or asked
        intents = [i for i in INTENT_ORDER if i in asked]
        question = u.question
        if "general_claim_question" in intents and len(intents) > 1:
            # The catch-all adds nothing next to a specific intent; answered on its own it
            # says "I don't have more detail" and offers a transfer. Found live: "calling about
            # a claim" in turn 1 put that offer right after the frustrated caller verified.
            intents.remove("general_claim_question")
        if intents == ["general_claim_question"] and (entering or not question or u.case_status == claim.status):
            # "What about my other claim?" asks for the claim, not a follow-up, and "my claim
            # was rejected??" restates what the record says: both get the default answer.
            intents = []
        elif not intents and question and not entering:
            intents = ["general_claim_question"]
        if "list_claims" in intents:
            return self._all_claims(s, claims)
        if "denial_question" in intents and claim.status == "denied" and "status_inquiry" in intents:
            intents.remove("status_inquiry")

        if "complaint" in u.intents and not entering:
            return self._complaint(s, claim, intents, question)

        if entering and claim.case_id in s.discussed_case_ids[:-1] and intents:
            # Back on a claim already gone over: only what is asked now, not the denial,
            # documents and deadline a second time.
            fresh = [i for i in intents if f"{claim.case_id}:{i}" not in s.answered or i in u.intents]
            if not fresh:
                s.awaiting = "more_help"
                return [(self.say.next_variant(s, "anything_else"), {})]
            intents = fresh
        if not intents:
            if s.awaiting == "more_help" and u.affirm == "yes":
                s.awaiting = "more_help"
                return [("what_help", {})]
            default = "denial_question" if claim.status == "denied" else "status_inquiry"
            if entering and claim.case_id in s.discussed_case_ids[:-1] and f"{claim.case_id}:{default}" in s.answered:
                # "Back to the denied one": it was gone over already, so ask what they need now.
                s.awaiting = "more_help"
                return [("what_help", {})]
            if not entering and not question and f"{claim.case_id}:{default}" in s.answered:
                s.awaiting = "more_help"
                if _LOOKS_Q.search(said):
                    # A question the rules could not place gets a pointer to what they can,
                    # rather than a bare "anything else?".
                    return [("clarify_question" if claim.documents_needed else "clarify_question_plain", {})]
                return [(self.say.next_variant(s, "anything_else"), {})]
            intents = [default]

        acts: Acts = []
        for intent in intents:
            acts += self._answer_intent(s, claim, intent, question,
                                        said_status=any(a[0].startswith("status") for a in acts), said=said)
            for key in (intent, f"{claim.case_id}:{intent}"):
                if key not in s.answered:
                    s.answered.append(key)
        s.last_intents = [i for i in intents if i in ("status_inquiry", "payment_question", "denial_question",
                                                      "appeal", "document_submission", "next_steps")]
        if multi:
            acts += self._other_claims(s, claims, claim, multi)
        unresolved = any(a[0] == "_unresolved" for a in acts)
        acts = [a for a in acts if a[0] != "_unresolved"]
        docs_key = f"{claim.case_id}:offer_docs"
        if unresolved:
            acts.append(("offer_human_review", {}))
            s.awaiting, s.human_offered = "human_offer", True
        elif (claim.status == "denied" and claim.documents_needed and claim.appeal_deadline
              and (date.fromisoformat(claim.appeal_deadline) - today()).days >= 0
              and set(intents) <= {"denial_question", "status_inquiry", "appeal"}
              and docs_key not in s.answered and f"{claim.case_id}:document_submission" not in s.answered):
            # After a denial, the useful next step is how to send the documents, not "anything else?".
            s.answered.append(docs_key)
            # "Them" only right after the documents were named, and "it" for one: after a
            # deadline-only answer there was nothing for "them" to point to (found by review).
            need = claim.documents_needed
            named = any(a[0].startswith("denial") for a in acts)
            docs = ("it" if len(need) == 1 else "them") if named else _and([f"the {d}" for d in need])
            acts.append(("offer_docs", {"docs": docs}))
            s.awaiting = "offer_docs"
        else:
            acts.append((self.say.next_variant(s, "anything_else"), {}))
            s.awaiting = "more_help"
        return acts

    def _other_claims(self, s: Session, claims: list[Claim], done: Claim,
                      multi: list[tuple[CaseHints, list[str]]]) -> Acts:
        """The other claims one message asked about, each answered after the first."""
        acts: Acts = []
        seen = {done.case_id}
        for h, intents in multi:
            if h.case_type == done.case_type:
                continue
            target = [c for c in self._match_claims(claims, h, relax=False) if c.case_id not in seen]
            if len(target) != 1:
                continue
            c = target[0]
            seen.add(c.case_id)
            s.active_case_id = c.case_id
            if c.case_id not in s.discussed_case_ids:
                s.discussed_case_ids.append(c.case_id)
            acts.append((self.say.next_variant(s, "case_found"), {"label": self._plain_label(c), "case_id": c.case_id}))
            for intent in intents or ["denial_question" if c.status == "denied" else "status_inquiry"]:
                acts += self._answer_intent(s, c, intent, "")
                s.answered.append(f"{c.case_id}:{intent}")
        return acts

    def _complaint(self, s: Session, c: Claim, intents: list[str], question: str) -> Acts:
        """A complaint ("you lost my report"): acknowledge it, say what the record shows, at
        most one short answer, then offer a person who can actually look into it."""
        text = extract.fix_typos(self._said(s)).lower()
        self._discuss(s, c.case_id, "Your concern about the claim")
        self._followup(s, f"A representative can review your concern about claim {c.case_id}")
        s.awaiting, s.human_offered = "human_offer", True
        if _CANCEL.search(text):
            # "I'm going to cancel my policy": a person can talk that through; this chat can't.
            return [("cancel_request", {})]
        acts: Acts = [(self.say.next_variant(s, "complaint_ack"), {})]
        # What the call already covered is not read out again.
        told = any(f"{c.case_id}:{i}" in s.answered for i in ("status_inquiry", "denial_question"))
        if not told:
            acts.append(("status", {"status": c.status, "summary": c.summary}))
        sent = next((d for d in c.documents_needed if d.split()[0] in text), "")
        if sent:
            # "I already sent the pathology report": the record still lists it as missing.
            acts.append(("complaint_doc_missing", {"doc": sent}))
            return acts + [("_raw", {"text": "Would you like me to transfer you?"})]
        for intent in [i for i in intents if i != "status_inquiry" and not (told and i == "denial_question")][:1]:
            for name, params in self._answer_intent(s, c, intent, question):
                if name == "_raw":
                    params = {"text": _sentences(params["text"], 2)}
                if name != "_unresolved":
                    acts.append((name, params))
        return acts + [("offer_human_review", {})]

    # ------------------------------------------------------------ discussed record

    @staticmethod
    def _discuss(s: Session, case_id: str, topic: str, value: str = "") -> None:
        entry = {"case_id": case_id, "topic": topic, "value": value}
        if entry not in s.discussed_entries:
            s.discussed_entries.append(entry)

    @staticmethod
    def _legacy(s: Session, note: str) -> None:
        if note not in s.discussed:
            s.discussed.append(note)

    @staticmethod
    def _followup(s: Session, text: str) -> None:
        if text not in s.followups:
            s.followups.append(text)

    def _answer_intent(self, s: Session, c: Claim, intent: str, question: str, said_status: bool = False,
                       said: str = "") -> Acts:
        said = said or question
        docs = list(c.documents_needed)
        doc_text = " and ".join(f"the {d}" for d in docs) if docs else "no additional documents"
        deadline = fmt_date(c.appeal_deadline) if c.appeal_deadline else ""
        days = (date.fromisoformat(c.appeal_deadline) - today()).days if c.appeal_deadline else 0
        late = bool(c.appeal_deadline) and days < 0
        if docs and deadline and c.status == "denied":
            self._followup(s, f"Ask a representative about late options for claim {c.case_id}" if late
                           else f"Send {doc_text} for claim {c.case_id} before {deadline}")
        specific = bool(question and _SPECIFIC.search(question)) and self.llm is not None

        if intent == "account_change":
            note = "Request to change details on file (needs a representative)"
            if note in s.discussed:
                return [("account_change_again", {})]
            self._legacy(s, note)
            self._discuss(s, "", "Request to change details on file", "needs a representative")
            return [("account_change", {"masked": self._masked(s)})]
        if intent == "list_claims":
            return [("_raw", {"text": self._overview(s, tools.list_claims(s))})]
        if intent in ("status_inquiry", "general_claim_question") and _FILED_Q.search(said):
            # "When did I file the dental one?": the date on the record, not the status again.
            self._discuss(s, c.case_id, "When the claim was filed", fmt_date(c.created_at))
            return [("filed_on", {"date": fmt_date(c.created_at)})]
        if intent == "payment_question" and _PAY_WHEN.search(said):
            # "When will the check arrive?", "I'm definitely getting $3,200?": no date and no
            # promise on file, said plainly, with the amounts the record does have.
            self._legacy(s, f"Payment amounts on claim {c.case_id}")
            self._discuss(s, c.case_id, "Payment on the claim", "no payment date on file")
            name = {"closed": "payment_when_closed", "denied": "payment_when_denied"}.get(c.status, "payment_when")
            return [(name, {"expected": fmt_money(c.expected_reimbursement_amount), "paid": fmt_money(c.net_pay)})]
        if intent in ("status_inquiry", "denial_question", "payment_question") and specific:
            # "What's the net fee?", "who reviewed it?": the template would answer a different
            # question, so the grounded answer path gets it.
            acts = self._grounded(s, c, intent, question)
            if acts:
                return acts
        if intent == "status_inquiry" and c.status == "denied" and c.denial_reason:
            # "What's the status?" on a denied claim: why, what to send and by when, not "denied".
            intent = "denial_question"
        if intent == "status_inquiry" or (intent in ("denial_question", "appeal") and c.status != "denied"):
            self._legacy(s, f"Status of claim {c.case_id}: {c.status}")
            self._discuss(s, c.case_id, "Status of the claim", c.status)
            if c.status == "closed":
                name = "status_closed" if Decimal(c.net_pay) > 0 else "status_closed_unpaid"
                return [(name, {"paid": fmt_money(c.net_pay)})]
            if c.status == "open":
                return [("status_open", {})] + ([("no_timeline", {})] if self._asks_timeline(said) else [])
            return [("status", {"status": c.status, "summary": c.summary})]
        if intent == "denial_question":
            self._legacy(s, f"Why claim {c.case_id} was denied: {c.denial_reason}")
            self._discuss(s, c.case_id, "Why the claim was denied", c.denial_reason)
            if late:
                return [("denial_late", {"reason": c.denial_reason, "deadline": deadline})]
            if f"{c.case_id}:denial_question" in s.answered and docs and deadline:
                # Asked again right after hearing it: the short version, not the same paragraph.
                return [("denial_again", {"reason": c.denial_reason, "documents": doc_text, "deadline": deadline,
                                          "them": "it" if len(docs) == 1 else "them"})]
            return [("denial", {"reason": c.denial_reason, "documents": doc_text, "deadline": deadline})]
        if intent == "appeal":
            g = tools.claim_guidance(s, c, question, [intent])
            self._legacy(s, f"How to appeal claim {c.case_id}")
            if late:
                self._discuss(s, c.case_id, "How to appeal", f"the deadline was {deadline}; a representative "
                                                             f"can review late options")
                return [("denial_late", {"reason": c.denial_reason, "deadline": deadline})]
            self._discuss(s, c.case_id, "How to appeal", f"send {doc_text} before {deadline}")
            if said and _DEADLINE_Q.search(said) and deadline:
                # "When is the deadline?" gets the deadline. Code decides whether it is still open;
                # no day count, which the caller could take as a promise about review times.
                return [("_raw", {"text": f"Today, {deadline}, is the last day for the appeal."}) if days == 0
                        else ("deadline_only", {"deadline": deadline})]
            them = "it" if len(docs) == 1 else "them"
            if any(t["topic"] == "processing_time_after_submission" for t in g["topics"]):
                # The review time is said by the guidance already; once is enough.
                return [("appeal_short", {"documents": doc_text, "deadline": deadline})]
            return [("appeal", {"documents": doc_text, "deadline": deadline, "processing": g["processing_time"],
                                "them": them})]
        if intent == "payment_question":
            self._legacy(s, f"Payment amounts on claim {c.case_id}")
            self._discuss(s, c.case_id, "Payment on the claim",
                          f"allowed maximum ${fmt_money(c.allowed_max_amount)}, expected reimbursement "
                          f"${fmt_money(c.expected_reimbursement_amount)}, paid so far ${fmt_money(c.net_pay)}")
            amounts = {"allowed": fmt_money(c.allowed_max_amount),
                       "expected": fmt_money(c.expected_reimbursement_amount), "paid": fmt_money(c.net_pay)}
            name = ("payment_denied" if c.status == "denied" else "payment_closed" if Decimal(c.net_pay) > 0
                    else "payment_open")
            acts = [(name, amounts)]
            if s.asked_owe or _OWE.search(said):
                # Nothing on file says what the caller owes; say so rather than let an amount
                # stand in for a bill.
                s.asked_owe = False
                acts.append(("payment_owe", {}))
            return acts

        # document_submission, next_steps, general_claim_question: grounded guidance.
        g = tools.claim_guidance(s, c, question, [intent])
        topic = next((GUIDE_TOPIC[t["topic"]] for t in g["topics"] if t["topic"] in GUIDE_TOPIC),
                     INTENT_TOPIC.get(intent, "Other questions about the claim"))
        value = self._guide_value(g, docs, intent)
        if question:
            key = f"{s.turn_count}:{c.case_id}:{question}"
            if key in s.model_answered:
                # Already answered in this draft: "how fast will you process them?" read as both
                # next_steps and document_submission got the same paragraph twice (found live, X06).
                return []
            ans = self.say.answer(s, question, self._facts(c, g))
            if ans and ans != "OUT_OF_SCOPE":
                s.model_answered.append(key)
            if ans == "OUT_OF_SCOPE":
                s.offtopic_streak += 1
                return [(self.say.next_variant(s, "offtopic_decline"), {})]
            if ans:
                # Never the caller's own words or the model's: the summary is an email from the
                # company, so it records the topic and the fixture's own guidance.
                self._legacy(s, f"{TOPIC[intent].capitalize()} for claim {c.case_id}")
                self._discuss(s, c.case_id, topic, value)
                if re.search(r"\b(?:don'?t|do not) have (?:that|this|any|more|those|the)\b", ans, re.I):
                    self._followup(s, f"Not resolved on this call: {topic.lower()} for claim {c.case_id}. "
                                      f"A representative can review it")
                    return [("_raw", {"text": ans}), ("_unresolved", {})]
                return [("_raw", {"text": ans})]
        texts = [t["text"] for t in g["topics"]]
        unresolved = False
        if not texts and c.status == "denied" and docs and _WILL_APPROVE.search(said):
            # Asked with a document word in it, this went down the documents path and only the
            # portal line came back (benchmark P04).
            texts = [f"I can't promise how the review will turn out. Sending {doc_text} is what lets "
                     f"it be reconsidered, and the review is {g['processing_time']} once "
                     f"{'it arrives' if len(docs) == 1 else 'they arrive'}."]
        if not texts:
            if docs and intent in ("document_submission", "next_steps"):
                # Lead sentences only: the fixture's full text is written for staff, and read out
                # whole it buries the answer. The general guidance's second sentence ("shop, or
                # record source visible where applicable") is staff wording, and what each
                # document must show is read out only when asked for.
                lead = (f"The next step is to send {doc_text} before {deadline}." if intent == "next_steps"
                        and deadline and not late else f"You'll need to send {doc_text}.")
                if intent == "document_submission" and f"{c.case_id}:document_submission" in s.answered:
                    # "How do I actually send them?" after the list: the how, not the list again.
                    lead = ""
                texts = [t for t in (lead, _sentences(g["general"], 1)) if t]
                detail_key = f"{c.case_id}:document_detail"
                if re.search(r"\b(?:exactly|show|include|format|what should|what do(?:es)? (?:it|they) need)\b", said, re.I):
                    texts += [_sentences(d["guidance"], 1) for d in g["documents"] if d["guidance"]]
                    if detail_key not in s.answered:
                        s.answered.append(detail_key)
                elif detail_key not in s.answered and f"{detail_key}_offered" not in s.answered:
                    # Offered once: repeated, it was said twice in one fallback draft.
                    s.answered.append(f"{detail_key}_offered")
                    texts.append(f"I can also go over what the {docs[0]} needs to show." if len(docs) == 1
                                 else "I can also go over what each document needs to show.")
            elif not docs:
                # "Do you need anything from me?" is answered by this, so it is not unresolved.
                status = {"open": "It's still open and in progress.", "closed": "That one's closed."}.get(
                    c.status, f"It's {c.status}.")
                texts = ([] if said_status else [status]) + ["There are no documents requested on it right now."]
                if c.status == "open" and self._asks_timeline(said):
                    texts.append(self.say.text("no_timeline"))
            elif c.status == "denied" and _WILL_APPROVE.search(said):
                # "Will they approve it once I send it?": no outcome is on file, said plainly,
                # with what is (found by review: it was "I don't have more detail" and a transfer).
                texts = [f"I can't promise how the review will turn out. Sending {doc_text} is what lets "
                         f"it be reconsidered, and the review is {g['processing_time']} once "
                         f"{'it arrives' if len(docs) == 1 else 'they arrive'}."]
            else:
                # The fixture's fallback ("I do not see a separate claim-specific rule ...") is
                # internal wording and answers a different question; say plainly it isn't on file.
                texts = [f"I don't have more detail on that for claim {c.case_id}."]
                if deadline and not late:
                    texts.append(f"What I can tell you is that the next step is to send {doc_text} before {deadline}.")
                unresolved = True
        self._legacy(s, f"{TOPIC[intent].capitalize()} for claim {c.case_id}")
        self._discuss(s, c.case_id, topic, value)
        if unresolved:
            self._followup(s, f"A representative can follow up on your question about claim {c.case_id}"
                           if topic == INTENT_TOPIC["general_claim_question"] else
                           f"Not resolved on this call: {topic.lower()} for claim {c.case_id}. "
                           f"A representative can review it")
            return [("_raw", {"text": " ".join(texts)}), ("_unresolved", {})]
        return [("_raw", {"text": " ".join(texts)})]

    @staticmethod
    def _asks_timeline(said: str) -> bool:
        """"How long until it's settled?": nothing on file says when, and the reply says so. A
        question about when it pays is the payment answer's ("no payment date on file")."""
        return bool(_TIMELINE_Q.search(said)) and not _PAY_WHEN.search(said) and not re.search(
            r"\b(?:paid|pay|payment|check|cheque|deposit)\b", said, re.I)

    def _grounded(self, s: Session, c: Claim, intent: str, question: str) -> Acts:
        """A specific question about status, denial or payment, answered from the claim's facts.
        Empty when there is no usable answer, so the template answers instead."""
        ans = self.say.answer(s, question, self._facts(c, tools.claim_guidance(s, c, question, [intent])))
        if not ans or ans == "OUT_OF_SCOPE":
            return []
        s.model_answered.append(f"{s.turn_count}:{c.case_id}:{question}")
        topic = {"status_inquiry": "Status of the claim", "denial_question": "Why the claim was denied",
                 "payment_question": "Payment on the claim"}[intent]
        self._discuss(s, c.case_id, topic)
        self._legacy(s, f"{TOPIC[intent].capitalize()} for claim {c.case_id}")
        if re.search(r"\b(?:don'?t|do not) have (?:that|this|any|more|those|the)\b", ans, re.I):
            self._followup(s, f"A representative can follow up on your question about claim {c.case_id}"
                           if topic == INTENT_TOPIC["general_claim_question"] else
                           f"Not resolved on this call: {topic.lower()} for claim {c.case_id}. "
                           f"A representative can review it")
            return [("_raw", {"text": ans}), ("_unresolved", {})]
        return [("_raw", {"text": ans})]

    @staticmethod
    def _guide_value(g: dict, docs: list[str], intent: str = "") -> str:
        names = {t["topic"] for t in g["topics"]}
        if "processing_time_after_submission" in names:
            return g["processing_time"]
        # Only a question about sending documents gets the portal line by default: "next
        # steps" used to record it too, so the summary said the same thing twice.
        if "submission_method" in names or (docs and not names and intent == "document_submission"):
            return "through the member portal or the claim upload link"
        if "missing_required_material_alternatives" in names:
            return "start with a replacement copy or the closest supporting records"
        return ""

    @staticmethod
    def _facts(c: Claim, g: dict) -> str:
        now = today()
        lines = [
            f"Today's date: {fmt_date(now.isoformat())}",
            f"Claim ID: {c.case_id}", f"Type: {c.case_type}", f"Filed: {fmt_date(c.created_at)}",
            f"Status: {c.status}", f"Summary: {c.summary}",
            f"Allowed maximum: ${fmt_money(c.allowed_max_amount)}",
            f"Expected reimbursement: ${fmt_money(c.expected_reimbursement_amount)}",
            f"Paid so far (net pay): ${fmt_money(c.net_pay)}",
            f"Net fee (fee schedule rate after contractual adjustments): ${fmt_money(c.net_fee)}",
            # Computed here so the model never does arithmetic on amounts.
            f"Allowed maximum minus paid so far: "
            f"${fmt_money(str(Decimal(c.allowed_max_amount) - Decimal(c.net_pay)))}",
        ]
        if c.denial_reason:
            lines.append(f"Denial reason: {c.denial_reason}")
        docs = list(c.documents_needed)
        lines.append("Documents currently requested: " + (", ".join(docs) if docs else "none"))
        if c.appeal_deadline:
            # The model never judges dates: whether the deadline is open comes from code.
            days = (date.fromisoformat(c.appeal_deadline) - now).days
            lines.append(f"Appeal deadline: {fmt_date(c.appeal_deadline)}")
            # "Closes in 8 days" rather than "8 days remaining", which the model echoed verbatim
            # into answers that never asked how long was left.
            lines.append("Appeal deadline status: " + (
                "passed" if days < 0 else "open, today is the last day" if days == 0
                else f"open (closes in {days} day{'' if days == 1 else 's'})"))
        # Every topic that applies to this claim and question, not only the first match, so
        # the model can answer a follow-up the rules would route elsewhere. The suggested
        # timing is labelled so it is never read as a second deadline ("get both in within a
        # week" next to an 8-day appeal window).
        lines += [f"Guidance ({t['topic']}): " + ("Suggested, not a deadline: " if t["topic"] == "submission_timing"
                                                  else "") + t["text"] for t in g.get("applicable", g["topics"])]
        if docs:
            # Document steps only when documents are actually requested: otherwise the model
            # tells an open auto claim that review takes "less than a week once received".
            # Worded so the model can't turn the review time into a deadline ("upload within a
            # week"), which it did live: the appeal deadline is the only deadline.
            lines.append(f"Review time once documents are received (not a deadline): {g['processing_time']}")
            for d in g["documents"]:
                if d["guidance"]:
                    lines.append(f"About the {d['document']}: {d['guidance']}")
                lines.append(f"If the {d['document']} is unavailable: {d['alternative']}")
            lines += [f"Submitting documents: {g['general']}",
                      f"{c.case_type.capitalize()} claims: {g['case_type']}",
                      f"When alternatives are exhausted: {g['human_review']}"]
        return "\n".join(x for x in lines if not x.endswith(": "))

    # ------------------------------------------------------------ POST_PROCESS

    def _masked(self, s: Session) -> str:
        return tools.mask_email(store().holder(s.verified_party_id).email)

    def _offer_act(self, s: Session) -> tuple[str, dict]:
        masked = self._masked(s)
        if s.verified_as == "representative":
            return ("offer_email_rep", {"holder": store().holder(s.verified_party_id).name, "masked": masked})
        if not s.discussed_case_ids:
            return ("offer_email_noclaim", {"masked": masked})
        # Rotated, so a re-ask after a question about the email is not the same sentence.
        return (self.say.next_variant(s, "offer_email"), {"masked": masked})

    def _enter_post(self, s: Session, consent: bool = False, on_done: bool = False) -> Acts:
        s.phase = Phase.POST_PROCESS
        # After "that's all", the close is a goodbye, not another "anything else?".
        s.email_offer_on_done = s.email_offer_on_done or on_done
        if consent:
            self._consent(s, "yes")
            return self._send(s)
        if s.email_send_at_close and s.email_choice == "yes":
            return self._send(s, close=True)
        if s.email_choice == "no" and not s.email_status:
            # Declined before the offer ("don't email me a summary"): not asked again.
            s.email_status = "skipped"
        if s.email_status in ("sent", "skipped"):
            s.phase, s.awaiting = Phase.ENDED, ""
            return [("closing", {})]
        s.awaiting = "email_choice"
        s.email_status = "offered"
        return [self._offer_act(s)]

    def _consent(self, s: Session, choice: str) -> None:
        s.email_choice, s.email_consent_turn = choice, s.turn_count
        s.note("email_consent", choice=choice, turn=s.turn_count)
        if choice == "yes":
            s.email_status = "consented"

    def _send(self, s: Session, close: bool = False) -> Acts:
        masked = self._masked(s)
        s.email_status = "consented"
        subject, body = summary.build(s)
        try:
            tools.send_email_summary(s, subject, body)
        except GateError:
            s.awaiting = "email_choice"
            return [self._offer_act(s)]
        s.email_send_at_close = False
        if close:
            s.phase, s.awaiting = Phase.ENDED, ""
            return [("email_sent", {"masked": masked}), ("closing", {})]
        s.awaiting = "post_close"
        return [("email_sent", {"masked": masked}), self._close_line(s)]

    def _close_line(self, s: Session) -> tuple[str, dict]:
        """"Anything else before you go?", or, when the caller has already said that's all, a
        goodbye that still leaves the door open: later questions are still answered."""
        if s.email_offer_on_done:
            first = self._verified_first(s)
            return ("post_close_soft", {"who": f", {first}" if first else ""})
        return (self.say.next_variant(s, "post_close"), {})

    @staticmethod
    def _verified_first(s: Session) -> str:
        """The caller's first name as they gave it, once verified: a representative's own name,
        else the first word of the name they verified with."""
        if not s.verified:
            return ""
        raw = s.memory.rep_name if s.verified_as == "representative" else s.memory.identity_raw.get("name", "")
        words = re.findall(r"[A-Za-z][A-Za-z'-]*", raw)
        return words[0].capitalize() if words else ""

    def _skip(self, s: Session, close: bool = False) -> Acts:
        self._consent(s, "no")
        s.email_status = "skipped"
        s.email_send_at_close = False
        if close:
            s.phase, s.awaiting = Phase.ENDED, ""
            return [("email_skipped", {}), ("closing", {})]
        s.awaiting = "post_close"
        return [("email_skipped", {}), self._close_line(s)]

    def _post(self, s: Session, u: Understanding, new_fields: list[str]) -> Acts:
        masked = self._masked(s)
        if s.awaiting == "post_close":
            return self._post_close(s, u, new_fields)
        if s.awaiting != "email_choice":
            return self._enter_post(s)
        if u.email and u.email.lower() not in store().holder(s.verified_party_id).accepted("email"):
            s.note("email_redirect_refused")
            return [("email_onfile_only", {"masked": masked})]
        yes, no = u.affirm == "yes", u.affirm == "no"
        ae = u.about_email
        claim_q = bool([i for i in u.intents if i in INTENT_ORDER] or (u.question and not ae))
        # Questions about the email itself keep the offer open: answered, then asked again.
        if ae == "redirect" and u.email and u.email.lower() in store().holder(s.verified_party_id).accepted("email"):
            # "Send it to margaret@email.com": the caller read the address on file back, which is a yes.
            ae, yes = "", True
        if ae == "redirect":
            s.note("email_redirect_refused")
            return [("email_redirect", {"masked": masked})]
        if not (yes or no):
            if ae == "contents":
                return [("email_preview", {"topics": summary.topics(s) or "what we went over today", "masked": masked})]
            if ae == "address":
                return [("email_address", {"masked": masked})]
            if ae == "privacy":
                return [("email_privacy", {"masked": masked})]
            if ae == "unsure":
                if s.variant_counts.get("email_unsure"):
                    return self._skip(s)
                return [(self.say.next_variant(s, "email_unsure"), {"masked": masked})]
        if no and ae == "privacy":
            # "Is that safe? No, don't send it": the question is answered before the skip.
            return [("email_privacy_declined", {})] + self._skip(s)[1:]
        if ae == "later":
            # It cannot be sent later from this chat: say so once; a second "later" is a no.
            s.email_deferrals += 1
            return self._skip(s) if s.email_deferrals >= 2 else [("email_later", {})]
        if yes:
            self._consent(s, "yes")
            # Only a real question rides along with the yes: "send it to the one on file" has
            # claim-sounding words but asks nothing.
            if claim_q and u.question:
                s.email_send_at_close = True
                return [("email_will_send", {"masked": masked})] + self._answer_in_post(s, u, new_fields)
            return self._send(s)
        if u.done and not no and not ae and not s.email_done_reasked:
            # "That's all" answers "anything else?", not "do you want the email?": asked once
            # more, and only a yes sends it.
            s.email_done_reasked = True
            return [("email_confirm", {"masked": masked})]
        if no or u.done:
            if claim_q and u.question and not u.done:
                return self._skip(s)[:1] + self._answer_in_post(s, u, new_fields)
            return self._skip(s, close=u.done)
        if claim_q:
            return self._answer_in_post(s, u, new_fields)
        return [self._offer_act(s)]

    def _post_close(self, s: Session, u: Understanding, new_fields: list[str]) -> Acts:
        """After the email decision: "anything else before you go?". Claim questions are still
        answered (the caller is verified), a change of mind about the email is honoured, and
        only a goodbye ends the chat."""
        text = self._said(s)
        if s.email_status == "consented" and s.email_send_at_close and (
                refuses_summary(text) or (u.affirm == "no" and re.search(r"\b(?:send|email|summary)\b", text, re.I))):
            # A yes that rode along with a question ("yes, and when is it due?") can still be
            # taken back before the close sends it.
            return self._skip(s, close=u.done)
        if s.email_status == "skipped" and u.affirm != "no" and not refuses_summary(text) and (
                _WANTS_SUMMARY.search(text) or _RESEND.search(text)) \
                and not _ELSEWHERE.search(text):
            self._consent(s, "yes")
            return self._send(s)
        if s.email_status == "skipped" and extract._about_email(text.lower()) == "contents":
            # "Actually wait, what would it have said?" after a skip: the preview, and the offer
            # is open again. Found by review: it was answered as a claim question.
            s.email_status, s.awaiting = "offered", "email_choice"
            return [("email_preview", {"topics": summary.topics(s) or "what we went over today",
                                       "masked": self._masked(s)})]
        claim_q = bool([i for i in u.intents if i in INTENT_ORDER] or u.question or u.case_id or u.case_type)
        if claim_q and not u.done:
            return self._answer_in_post(s, u, new_fields)
        if u.done or u.affirm == "no":
            if s.email_send_at_close and s.email_status == "consented":
                return self._send(s, close=True)
            s.phase, s.awaiting = Phase.ENDED, ""
            return [("closing", {})]
        if u.affirm == "yes":
            return [("what_help", {})]
        return [(self.say.next_variant(s, "post_close"), {})]

    def _answer_in_post(self, s: Session, u: Understanding, new_fields: list[str]) -> Acts:
        """A claim question during POST_PROCESS, answered with PROCESS_CASE's tools and then
        back to where the call was: the email question if it is still open, else "anything
        else?". The phase moves only for the answer, so the gates see the phase they expect."""
        s.phase, s.awaiting = Phase.PROCESS_CASE, ""
        acts = self._process(s, u, new_fields)
        if s.phase == Phase.PROCESS_CASE and s.awaiting in ("more_help", "offer_docs"):
            acts = [a for a in acts if not a[0].startswith("anything_else") and a[0] != "offer_docs"]
            s.phase = Phase.POST_PROCESS
            if s.email_status == "offered":
                s.awaiting = "email_choice"
                acts.append(self._offer_act(s))
            else:
                s.awaiting = "post_close"
                acts.append((self.say.next_variant(s, "post_close"), {}))
        return acts

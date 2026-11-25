"""The post-call email, built from the session record rather than from model text, so
the summary can only contain what the call actually established.

Every claim fact comes from the claim record. The engine's discussed entries add what was
covered on top; each one is checked against the record of the claim it names, so an entry
that drifted (another claim's amount, a link, an address) loses its value rather than
reaching the customer's inbox.
"""

from __future__ import annotations

import re
from datetime import date

from app.data import Claim, norm_name, store, today
from app.guard import pii_echo, ungrounded
from app.responder import fmt_date, fmt_money
from app.state import Session

_CASE_ID = re.compile(r"\bCL-\d{3,6}\b")
# Never in a company email: links, addresses, phone numbers, or internal wording that only
# makes sense to the agent ("claim-specific rule" is the fallback guidance's own phrasing).
_UNSAFE = re.compile(r"https?://|www\.|\S@\S|\(?\b\d{3}\)?[\s.-]?\d{3}[\s.-]\d{4}\b|claim-specific rule|"
                     r"\bFACTS\b")


def _join(items: list[str]) -> str:
    return items[0] if len(items) == 1 else ", ".join(items[:-1]) + " and " + items[-1]


def _clip(text: str, limit: int = 320) -> str:
    """Long values are cut at a sentence end, so a bullet never runs to a paragraph."""
    if len(text) <= limit:
        return text
    cut = text[:limit]
    end = max(cut.rfind(". "), cut.rfind("? "))
    return cut[:end + 1] if end > 40 else cut.rsplit(" ", 1)[0] + "..."


def _source(claims: list[Claim]) -> str:
    """What an entry may cite: the IDs, dates and amounts on these claims, nothing else."""
    parts = []
    for c in claims:
        parts += [c.case_id, c.created_at, c.appeal_deadline]
        parts += [f"${fmt_money(v)}" for v in (c.allowed_max_amount, c.expected_reimbursement_amount,
                                                c.net_pay, c.net_fee)]
    return " ".join(p for p in parts if p)


def _safe(text: str, source: str) -> bool:
    return not (_UNSAFE.search(text) or ungrounded(text, source) or pii_echo(text))


def _flat(text: str) -> str:
    return re.sub(r"\s+", " ", str(text or "")).strip().rstrip(".")


def _legacy(line: str) -> tuple[str, str, str]:
    """The engine's older flat notes ("Why claim CL-2048 was denied: ...") as entries."""
    found = _CASE_ID.search(line)
    head, _, value = line.partition(": ")
    topic = re.sub(r"\s+(?:for|of|on)\s+claim CL-\d+", "", head)
    topic = _CASE_ID.sub("", re.sub(r"\bclaim (CL-\d+)", "the claim", topic)).strip()
    if topic.lower() == "your question":
        topic = "Other questions about the claim"
    return (found.group(0) if found else "", topic, value)


def _entries(s: Session) -> list[tuple[str, str, str]]:
    raw = [(e.get("case_id", ""), e.get("topic", ""), e.get("value", "")) for e in s.discussed_entries]
    if not raw:
        raw = [_legacy(d) for d in s.discussed]
    out: dict[tuple[str, str, str], None] = {}
    for cid, topic, value in raw:
        key = (_flat(cid).upper(), _flat(topic), _flat(value))
        if key[1] == "Other questions about the claim" and not key[2]:
            # A bare "- Other questions about the claim" tells the reader nothing.
            continue
        if key[1] or key[2]:
            out.setdefault(key, None)
    # A topic noted once with its answer and once bare shows only the answered line.
    answered = {(c, t.lower()) for c, t, v in out if v}
    return [(c, t, v) for c, t, v in out if v or (c, t.lower()) not in answered]


def _deadline(c: Claim, now: date) -> tuple[str, bool]:
    days = (date.fromisoformat(c.appeal_deadline) - now).days
    when = ("this date has passed" if days < 0 else "that's today" if days == 0
            else "that's tomorrow" if days == 1 else f"{days} days from today")
    return f"{fmt_date(c.appeal_deadline)} ({when})", days < 0


def _docs(c: Claim) -> str:
    return " and ".join(f"the {d}" for d in c.documents_needed)


def _claim_block(c: Claim, covered: list[tuple[str, str]], now: date) -> tuple[list[str], str]:
    """The status block for one claim, plus the next step its record implies (or "")."""
    lines = [f"Claim {c.case_id}: {c.case_type} claim filed {fmt_date(c.created_at)}"]
    step = ""
    if c.status == "denied":
        lines.append("Status: denied")
        if c.denial_reason:
            lines.append(f"Reason: {c.denial_reason}")
    else:
        lines.append(f"Status: {c.status} ({c.summary})")
    if c.status == "closed" and float(c.net_pay) > 0:
        lines.append(f"Amount paid: ${fmt_money(c.net_pay)}")
    if c.status == "denied" and c.documents_needed:
        lines.append(f"Documents needed: {_docs(c)}")
    if c.status == "denied" and c.appeal_deadline:
        text, late = _deadline(c, now)
        lines.append(f"Appeal deadline: {text}")
        step = (f"Ask a representative about late options for claim {c.case_id}" if late
                else f"Send {_docs(c)} for claim {c.case_id} before {fmt_date(c.appeal_deadline)}"
                if c.documents_needed else "")
        if c.documents_needed and not late:
            processing = store().guideline["claim_followup_settings"][
                "average_processing_time_after_submission"]["en"]
            lines.append(f"Review time: {processing} once we receive the documents")
    # The block already states these, so an entry repeating them would read twice.
    known = {_flat(x).lower() for x in (c.status, c.summary, c.denial_reason) if x}
    bullets = []
    used: set[str] = set()
    for topic, value in covered:
        low = topic.lower()
        if value.lower() in known or (not value and (low.startswith("status") or "denied" in low
                                                     or low == "next steps")):
            continue
        if value and value.lower() in used:
            # The same guidance under a second heading would read as a copy-paste slip.
            continue
        used.add(value.lower())
        if not value and "payment" in low:
            value = (f"allowed maximum ${fmt_money(c.allowed_max_amount)}, expected reimbursement "
                     f"${fmt_money(c.expected_reimbursement_amount)}, paid so far ${fmt_money(c.net_pay)}")
        bullets.append(f"- {topic}: {value}" if topic and value else f"- {topic or value}")
    if bullets:
        lines += ["What we covered:"] + bullets
    return lines, step


def _discussed_claims(s: Session, entries: list[tuple[str, str, str]]) -> list[Claim]:
    """Claims named on this call, in the order they came up, limited to the verified account."""
    own = {c.case_id: c for c in store().claims_for(s.verified_party_id)}
    ids = list(s.discussed_case_ids) + [c for c, _, _ in entries if c]
    ids += [m for f in s.followups for m in _CASE_ID.findall(f)]
    if not ids and s.active_case_id:
        ids = [s.active_case_id]
    return [own[i] for i in dict.fromkeys(i.upper() for i in ids) if i in own]


def topics(s: Session) -> str:
    """A plain-English list of what the email would cover, for the preview line before sending."""
    if not s.verified:
        return ""
    entries = _entries(s)
    claims = _discussed_claims(s, entries)
    out = []
    for c in claims:
        if c.status == "denied":
            appeal = bool(c.documents_needed and c.appeal_deadline) and not _deadline(c, today())[1]
            out.append(f"why claim {c.case_id} was denied" + (" and how to appeal it" if appeal else ""))
        else:
            out.append(f"the status of claim {c.case_id}")
        if any(cid == c.case_id and "payment" in t.lower() for cid, t, _ in entries):
            out.append(f"the payment amounts on claim {c.case_id}")
    out += [t[0].lower() + t[1:] for cid, t, _ in entries if not cid and t and "no claim" not in t.lower()]
    if not out:
        return "the check we did on your account" if not store().claims_for(s.verified_party_id) \
            else "what we went over today"
    return _join(list(dict.fromkeys(out)))


def build(s: Session) -> tuple[str, str]:
    holder = store().holder(s.verified_party_id) if s.verified else None
    if holder is None:
        # Never sent (the tool refuses an unverified caller), but if it ever were, it says nothing.
        return "Summary of your call", ("Hi there,\n\nThanks for contacting claims support. We weren't able to "
                                        "verify your identity on this call, so there are no account or claim "
                                        "details to share here.\n\nClaims Support")
    now = today()
    on_file = store().claims_for(holder.party_id)
    entries = _entries(s)
    claims = _discussed_claims(s, entries)

    if not claims:
        subject = f"Summary of your call on {fmt_date(now.isoformat())}"
    else:
        ids = [c.case_id for c in claims]
        subject = f"Summary of your call about claim{'s' if len(ids) > 1 else ''} {_join(ids)}"

    # The full name on file, as the chat uses it: given and family order varies (Ma Tian).
    lines = [f"Hi {holder.name},", "",
             f"Thanks for calling claims support. Here's a summary of our call on {fmt_date(now.isoformat())}.", ""]
    if s.verified_as == "representative":
        # The name as listed on the account, never as the caller typed it.
        rep = next((r.rep_name for r in store().representatives if r.party_id == s.verified_party_id
                    and norm_name(r.rep_name) == norm_name(s.memory.rep_name)), "your authorized representative")
        lines += [f"This call was made on your behalf by {rep}, with your consent.", ""]

    steps = []
    if not on_file:
        lines += ["We checked your account and there are no claims on file right now. If you filed one "
                  "recently, it may not show up yet.", ""]
    elif not claims:
        lines += ["We didn't look at a specific claim on this call.", ""]
    for c in claims:
        src = _source([c])
        covered = []
        for cid, topic, value in entries:
            if cid != c.case_id or not _safe(topic, src):
                continue
            covered.append((topic, _clip(value) if value and _safe(value, src) else ""))
        block, step = _claim_block(c, [x for x in covered if x[0] or x[1]], now)
        lines += block + [""]
        if step:
            steps.append(step)

    account_src = _source(on_file)
    general = []
    for cid, topic, value in entries:
        text = f"{topic}: {value}" if topic and value else topic or value
        if cid or "no claim" in text.lower() or not _safe(text, account_src):
            continue
        general.append(f"- {_clip(text)}")
    if general:
        lines += ["Also discussed"] + general + [""]

    # The engine's follow-ups first, then any step a claim record implies that they don't
    # already cover; a claim's step counts as covered once a follow-up names that claim.
    followups = [_flat(f) for f in s.followups if _flat(f) and _safe(f, account_src)]
    named = {i for f in followups for i in _CASE_ID.findall(f)}
    followups += [st for st in steps if not set(_CASE_ID.findall(st)) & named]
    followups = list(dict.fromkeys(followups))
    if not followups and not on_file:
        followups = ["If you've filed a claim recently and it still doesn't appear, contact us and a "
                     "representative can look into it"]
    lines.append("Next steps")
    if followups:
        lines += [f"{n}. {f}" + ("" if f[-1] in "?!" else ".") for n, f in enumerate(followups, 1)]
    else:
        lines.append("Nothing else is needed from you right now.")

    lines += ["", "If anything here looks wrong, reply to this email or call us.", "", "Claims Support"]
    return subject, "\n".join(lines)

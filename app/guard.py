"""Output guard. Frozen core.

Every reply the model writes is checked against the draft or facts it was given. A reply
that fails is replaced by the deterministic draft, so the worst a bad rewrite can do is
sound a little stiffer.
"""

from __future__ import annotations

import json
import re
from datetime import date
from functools import lru_cache

from app.data import FIXTURES, store

_MONEY = re.compile(r"\$\s?\d[\d,]*(?:\.\d{2})?|\b\d[\d,]*\.\d{2}\b")
_CASE = re.compile(r"\bCL-?\d{3,6}\b", re.I)
_ISO = re.compile(r"\b\d{4}-\d{2}-\d{2}\b")
_LONGDATE = re.compile(r"\b(?:january|february|march|april|may|june|july|august|september|october|"
                       r"november|december)\s+\d{1,2}(?:st|nd|rd|th)?(?:,?\s+\d{4})?\b", re.I)
_PROMISE = re.compile(r"\b(guarantee\w*|will (definitely |certainly )?be (approved|paid|covered|overturned)|"
                      r"(you'?ll|you will) (get|receive) (a |your )?(refund|payment|check))\b"
                      # Found by the benchmark: "yes, this can be fixed" told a denied caller the
                      # outcome. Reassurance about the result is a promise too.
                      r"|\b(?:can|will) (?:definitely |certainly )?be (?:fixed|reversed|sorted|resolved)\b"
                      r"|\byou'?ll be (?:fine|ok(?:ay)?)\b|\bit will (?:go through|be fine)\b"
                      # Found by the compose red team: the contracted forms, and "you'll be all set".
                      r"|\b(?:it|this|that|they)'ll (?:definitely |certainly )?(?:be |get )?(?:approved|paid|covered|"
                      r"overturned|accepted|reversed|go through)\b|\byou'?ll be (?:all set|covered)\b", re.I)
_DISCLAIMED = re.compile(r"\b(?:can'?t|cannot|not able to|unable to|won'?t)\s+(?:promise|guarantee|say)\b", re.I)
# "Refund" is a promise unless a closed refusal frame sits right before it: "I can't confirm a
# refund", "there's no refund on file". Found by review: any negator earlier in the clause used
# to clear it, so "there's no doubt your refund is coming" went out.
_REFUSED_REFUND = re.compile(
    r"\b(?:no|not\s+(?:a|any)|(?:can'?t|cannot|unable to|not able to)\s+(?:confirm|promise|guarantee|see|find)"
    r"\s+(?:a|any|the|your)|don'?t\s+(?:see|have)\s+(?:a|any)|isn'?t\s+(?:a|any)|no record of (?:a|any))"
    r"\s+refund\w*\b", re.I)


# Judging a deadline is date arithmetic, which the model got wrong in 17 audited calls ("March
# 18, which has already passed" on March 10). Code decides whether a deadline passed; the only
# sources that say so are the denial_late draft and the "Appeal deadline status: passed" fact.
_PAST = re.compile(
    r"\b(?:ha[sd]|have|having)\s+(?:now\s+|already\s+|since\s+|just\s+)*(?:passed|expired|lapsed|elapsed|gone\s+by)\b"
    r"|\b(?:already|now)\s+(?:passed|expired|lapsed|past)\b"
    r"|\b(?:expired|lapsed)\b|\btoo\s+late\b|\bmissed\s+(?:the|your|that|this)\s+(?:appeal\s+)?(?:deadline|window|date)\b"
    r"|\bpast\s+the\s+(?:appeal\s+)?(?:deadline|window|due\s+date)\b"
    r"|\b(?:deadline|window)\b(?:\s+on\s+file)?\s+(?:was|ended|closed|passed)\b"
    r"|\b(?:deadline|window|date)\s+(?:is|was)\s+(?:now\s+|already\s+)?(?:past|over|closed)\b"
    # Paraphrases found by review: "the appeal period ended March 18", "past the March 18
    # deadline", "is behind us", "you can't appeal anymore", "we're out of time".
    r"|\b(?:period|deadline|window)\b[^.?!]{0,30}\b(?:ended|closed|is over|behind (?:us|you))\b"
    r"|\bpast\s+the\b[^.?!]{0,30}\bdeadline\b|\bout\s+of\s+time\b"
    r"|\bcome and gone\b|\bcan'?t be (?:reconsidered|appealed|reviewed) (?:now|anymore|any longer)\b", re.I)
# A match that negates itself ("the window hasn't closed") is not a claim that it passed.
_SELF_NEGATED = re.compile(r"n't\b|\bnot\b|\bnever\b|\byet\b", re.I)
# Said with a negator by nature ("you can't appeal anymore"), so the negation check is skipped.
_GONE = re.compile(r"\b(?:appeal\w*|possible|eligible|open|accept\w*)\b[^.?!]{0,20}\bany\s?more\b"
                   r"|\bno\s+longer\b[^.?!]{0,25}\b(?:appeal\w*|accept\w*|possible|eligible|able|open)\b", re.I)
# "Has passed" also means died: a sentence about a person borrows no date from the one before.
_PERSON = re.compile(r"\b(?:husband|wife|mother|mom|mum|father|dad|son|daughter|partner|child|"
                     r"brother|sister|he|she|him|her|loss)\b", re.I)
_NEGATED = re.compile(r"(?:\bnot|n't|\bnever)\s+(?:yet\s+|already\s+)?$", re.I)
_SOURCE_PAST = re.compile(r"\bwhich\s+has\s+passed\b|\bdeadline\s+status:\s*passed\b|\bha[sd]\s+(?:already\s+)?passed\b", re.I)
# The opposite mistake: a deadline code marked passed, called still open.
_OPEN = re.compile(
    r"\b(?:deadline|window|appeal)\b[^.?!]{0,40}\b(?:still\s+open|open\s+until|remains\s+open|"
    r"has\s*n[o']t\s+(?:yet\s+)?passed|not\s+(?:yet\s+)?(?:passed|expired))\b|\bnot\s+too\s+late\b|\bstill\s+(?:have\s+)?time\b"
    r"|\bdays?\s+(?:left|remaining|to\s+go)\b", re.I)
_EXTENSION = re.compile(r"\bextension\b|\bextend(?:ed|ing|s)?\b", re.I)

_UNITS = r"(?:business\s+|calendar\s+|working\s+)?(day|week|month|year)s?\b"
_NUM_WORDS = {w: i for i, w in enumerate(
    "zero one two three four five six seven eight nine ten eleven twelve thirteen fourteen fifteen "
    "sixteen seventeen eighteen nineteen".split())}
_TENS = {w: 10 * i for i, w in enumerate("_ _ twenty thirty forty fifty sixty seventy eighty ninety".split()) if i > 1}
_SPAN = re.compile(r"\b(\d+|(?:" + "|".join(_TENS) + r")(?:[\s-](?:" + "|".join(list(_NUM_WORDS)[1:10]) + r"))?|"
                   + "|".join(_NUM_WORDS) + r")\s+" + _UNITS, re.I)


# "Has passed" also means died ("my mother has passed"), so a match only counts in a sentence
# that is about a date.
_DATE_CTX = re.compile(r"\b(?:deadline|window|date|appeal\w*|due|time\s+limit|cutoff|" + "|".join(
    ["january", "february", "march", "april", "may", "june", "july", "august", "september",
     "october", "november", "december"]) + r")\b|\d{4}-\d{2}-\d{2}", re.I)


def _late(text: str) -> bool:
    """A statement that a deadline has passed, ignoring negated forms ("it's not too late")."""
    prev = ""
    for sent in re.split(r"(?<=[.?!])\s+", text):
        # The date can sit in the sentence before: "The deadline is March 18. Sadly, it's too late now."
        dated = _DATE_CTX.search(sent) or (_DATE_CTX.search(prev) and not _PERSON.search(sent))
        prev = sent
        if not dated:
            continue
        if _GONE.search(sent):
            return True
        if any(not _NEGATED.search(sent[max(0, m.start() - 16):m.start()]) and not _SELF_NEGATED.search(m.group())
               for m in _PAST.finditer(sent)):
            return True
    return False


def _num(word: str) -> int:
    w = word.lower().replace("-", " ").split()
    if w[0].isdigit():
        return int(w[0])
    return _TENS.get(w[0], _NUM_WORDS.get(w[0], 0)) + (_NUM_WORDS.get(w[1], 0) if len(w) > 1 else 0)


def _spans(text: str) -> set[str]:
    """Counted durations ('8 days', 'eight days', '2 weeks'), so a rewrite cannot invent a
    countdown or a turnaround the draft never gave."""
    return {f"{_num(m.group(1))} {m.group(2).lower()}" for m in _SPAN.finditer(text)}


def deadline_problems(reply: str, source: str) -> list[str]:
    t, src = reply.replace("’", "'"), source.replace("’", "'")
    bad = []
    src_late = bool(_SOURCE_PAST.search(src))
    if _late(t) and not src_late:
        bad.append("deadline judged passed")
    if src_late and _OPEN.search(t) and not _OPEN.search(src):
        bad.append("deadline judged open")
    if _EXTENSION.search(t) and not _EXTENSION.search(src):
        bad.append("deadline extension")
    bad += [f"duration {v}" for v in sorted(_spans(t) - _spans(src))]
    return bad


def _promises(text: str) -> bool:
    """A promise of an outcome. The bare word "refund" counts unless it is being refused."""
    t = text.replace("’", "'")
    for m in _PROMISE.finditer(t):
        # "I can't promise it will be approved" refuses the promise; found by review. A "but"
        # after the disclaimer turns it back into one: "I can't say for sure, but it will be".
        d = list(_DISCLAIMED.finditer(t[max(0, m.start() - 40):m.start()]))
        if not d or re.search(r"\b(?:but|however|though|although)\b|[.;!?]",
                              t[max(0, m.start() - 40) + d[-1].end():m.start()], re.I):
            return True
    return len(re.findall(r"\brefund\w*\b", t, re.I)) > len(_REFUSED_REFUND.findall(t))


def _money(s: str) -> set[str]:
    return {re.sub(r"[^\d.]", "", m).rstrip(".") for m in _MONEY.findall(s)} - {""}


def _norm_money(v: str) -> str:
    v = v.replace(",", "")
    return v if "." in v else v + ".00"


def _dates(s: str) -> set[str]:
    """Month and day, so 'March 18th', 'March 18, 2026' and '2026-03-18' compare equal."""
    out = set()
    for iso in _ISO.findall(s):
        try:
            dt = date.fromisoformat(iso)
        except ValueError:
            continue
        out.add(f"{dt.strftime('%B').lower()} {dt.day}")
    for m in _LONGDATE.finditer(s):
        month, day = re.match(r"([a-z]+)\s+(\d{1,2})", m.group(0).lower()).groups()
        out.add(f"{month} {int(day)}")
    return out


def facts_of(text: str) -> dict[str, set[str]]:
    return {
        "money": {_norm_money(v) for v in _money(text)},
        "case": {c.upper() for c in _CASE.findall(text)},
        "dates": _dates(text),
    }


def ungrounded(reply: str, source: str) -> list[str]:
    """Numbers, claim IDs and dates in the reply that the source does not contain."""
    have, got = facts_of(source), facts_of(reply)
    bad = [f"money {v}" for v in got["money"] - have["money"]]
    bad += [f"case {v}" for v in got["case"] - have["case"]]
    bad += [f"date {v}" for v in got["dates"] - have["dates"]]
    if _promises(reply) and not _promises(source):
        bad.append("promise")
    return bad + deadline_problems(reply, source)


def _protected_terms() -> set[str]:
    """Claim facts for every account. None may appear before verification."""
    terms: set[str] = set()
    for c in store().claims:
        terms.add(c.case_id.lower())
        for amt in (c.expected_reimbursement_amount, c.allowed_max_amount, c.net_pay, c.net_fee):
            if amt and float(amt) > 0:
                whole = amt.split(".")[0]
                terms |= {amt, f"{int(whole):,}"}
        for d in c.documents_needed:
            terms.add(d.lower())
        if c.appeal_deadline:
            dt = date.fromisoformat(c.appeal_deadline)
            terms |= {c.appeal_deadline, f"{dt.strftime('%B').lower()} {dt.day}"}
        for w in ("pathology", "office note", "diagnosis report"):
            if w in (c.denial_reason or "").lower():
                terms.add(w)
    return terms


def pre_verification_leaks(reply: str, caller_said: str) -> list[str]:
    """Claim facts in a reply sent before the caller is verified. A term the caller used
    themselves ('my denied claim') is an echo, not a disclosure, unless it is a claim fact
    the caller could only know from us (IDs, amounts, documents, deadlines)."""
    low = reply.lower()
    said = caller_said.lower()
    hits = [t for t in _protected_terms() if t in low]
    if re.search(r"\b(i (?:can |do )?see|i found|i(?:'ve| have) (?:found|located|pulled up)|we have|there is|there's|"
                 r"looks like)\b.{0,40}\b(claim|denial|denied)\b", low) or \
            re.search(r"\bi(?:'ve| have) (?:found|located|pulled up) (?:your|the|an?) (?:account|policy|file)\b|"
                      r"\b(?:i (?:can |do )?see|i(?:'ve| have) (?:found|located))\b[^.!?]{0,40}\bon (?:your|the|this) account\b|"
                      r"\bthere (?:are|'re)\s+(?:\w+\s+){0,2}claims\b", low):
        # Existence or a count of claims is account data too: "Good news, I do see that claim
        # on your account", "There are four claims on this account".
        hits.append("claim existence confirmed")
    count = re.search(r"\b(?:\d+|two|three|four|five|six|several|multiple) (?:\w+ )?claims\b", low)
    if count and count.group(0) not in said:
        hits.append("claim count")
    for w in ("denied", "approved", "closed", "in progress", "settled"):
        if re.search(rf"\b{w}\b", low) and w not in said:
            hits.append(f"status word '{w}'")
    return hits


def pii_echo(reply: str, party_id: str = "") -> list[str]:
    """On-file identity values the agent should never print in full."""
    hits = []
    low = reply.lower()
    digits = re.sub(r"\D", "", reply)
    for p in store().policyholders:
        if p.email.lower() in low:
            hits.append(f"email of {p.party_id}")
        if re.sub(r"\D", "", p.phone)[-10:] in digits:
            hits.append(f"phone of {p.party_id}")
        if p.dob in reply:
            hits.append(f"dob of {p.party_id}")
    return hits


# Words a rewrite may take from the caller without answering anything off-topic: how they feel,
# who they are calling about, and the claims vocabulary the SOP already covers. Echoing these
# is acknowledgement ("I know you've been waiting, Margaret"), not content. Claim facts stay
# protected separately by pre_verification_leaks, which does not consult this list.
_ECHO_OK = frozenset("""
    waiting weeks months frustrated frustrating frustration ridiculous unbelievable useless upset
    stressed stressful stress worried worrying anxious nervous scared confused confusing annoyed
    annoying angry terrible horrible awful difficult patience understand sorry really honestly
    passed grieving grief mourning funeral mother father husband daughter parent parents brother
    sister partner family
    claims appeal appeals appealing deadline deadlines document documents missing denied denial
    reimbursed reimbursement payment payments healthcare medical dental insurance coverage status
    verify verified verification identity account policyholder representative submit submitted
    upload uploaded""".split())


def _name_tokens() -> set[str]:
    tokens: set[str] = set()
    for p in store().policyholders:
        for n in [p.name, *p.name_aliases]:
            tokens |= set(n.lower().split())
    for r in store().representatives:
        tokens |= set(r.rep_name.lower().split())
    return tokens


def borrowed_content(reply: str, source: str, last_caller: str, allow: frozenset[str] = frozenset()) -> list[str]:
    """Content words the rewrite took from the caller's message that the draft never had.
    A rewrite that answers an off-topic question in passing has to borrow its vocabulary.
    Names on file, feelings and in-scope claim words do not count; `allow` adds more."""
    words = lambda t: {w for w in re.findall(r"[a-z]{6,}", t.lower())}
    ok = _ECHO_OK | _name_tokens() | {w.lower() for w in allow}
    borrowed = (words(reply) - words(source) - ok) & words(last_caller)
    return [f"borrowed '{w}'" for w in sorted(borrowed)] if len(borrowed) >= 2 else []


# Wording that describes the reply instead of being one. Found by the benchmark: a rewrite sent
# "Caller is upset; lead with empathy but don't repeat the prior apology wording..." in place of
# the transfer message, so the caller was never told they were being transferred. Matched in any
# case: a later run opened with "Rewrite avoiding repeating apology." and a blank line.
_META = re.compile(r"(?:^|[.;]\s*)(?:Caller|The caller)\b|\bthe draft\b|(?-i:\bDRAFT\b)|\brewrit(?:e|ing|ten)\b|"
                   r"\brephras\w*|\blead with\b|\bavoid(?:ing|s)? (?:repeat\w*|the (?:same|prior))\b|"
                   r"\bapolog(?:y|ies) (?:was|were) already\b|\bdon'?t repeat\b|\bkeep (?:it )?vague\b|"
                   r"RECENT CONVERSATION|\bno (?:second|extra|additional) question\b"
                   # Compose mode's request labels and the ways a model announces its own output.
                   r"|(?-i:\bCONTENT\b|MUST INCLUDE|\bQUESTION\b|CALLER (?:JUST SAID|VERIFIED)|YOUR PREVIOUS REPLY|"
                   r"WHAT THIS REPLY DOES|\bMOOD\b)|^\s*(?:reply|response|agent|answer)\s*:|"
                   r"\bhere'?s (?:a|the|my) (?:\w+ ){0,2}(?:version|reply|response|rewrite|take)\b|\bas an ai\b|"
                   r"\bthe (?:content spec|spec|instructions|system prompt)\b|"
                   r"\bI(?:'ve| have) (?:kept|included|preserved|removed|dropped|left out)\b"
                   r"[^.?!]{0,40}\b(?:facts?|details?|question|amounts?|dates?|items?)\b", re.I)


def meta_problems(reply: str, draft: str) -> list[str]:
    """A rewrite that is not a reply to the caller, or that drops what the draft had to say:
    notes about the conversation, the draft's question left out, an amount or date left out.
    The claim ID may be dropped; the draft's own wording never counts against it."""
    if not draft:
        return []
    bad = []
    m = _META.search(reply)
    if m and not _META.search(draft):
        bad.append(f"meta text '{m.group().strip(' .;')}'")
    if "\n\n" in reply.strip() and "\n\n" not in draft:
        # A note to itself, a blank line, then the reply: drafts are one paragraph.
        bad.append("extra paragraph")
    if "?" in draft and "?" not in reply:
        bad.append("question dropped")
    have, got = facts_of(draft), facts_of(reply)
    bad += [f"dropped money {v}" for v in sorted(have["money"] - got["money"])]
    bad += [f"dropped date {v}" for v in sorted(have["dates"] - got["dates"])]
    return bad


# ------------------------------------------------------------ freer replies
#
# Compose mode lets the model restructure the draft, so the checks below do not assume the
# reply looks like it. They ask what the reply adds (a channel, advice, a commitment, a number,
# a name) and, in strict mode, what it drops (any required element, or the question's meaning).

_MASKED = re.compile(r"\b[a-z0-9]\*{3,}@[\w.-]+\.[a-z]{2,}\b", re.I)
_PLACEHOLDER = re.compile(r"\[[A-Z][A-Z0-9_ ]{2,}\]")

# A way of reaching us or sending something. Each match is reduced to its channel, and the
# channel only counts as new when the source never mentions it in any form.
_CHANNELS = {
    "fax": r"\bfax\w*",
    "portal": r"\bportal\b",
    "upload": r"\bupload\w*",
    "online": r"\bonline\b|\bwebsite\b|\bweb\s?site\b|\bwww\.\S+|https?://\S+|\bour app\b|\bmobile app\b|\blog\s?-?in\b",
    "mail": r"(?<!e-)\bmail(?:ed|ing)?\b(?!\s*@)|\bby post\b|\bpostal\b|\bmailing address\b",
    "phone": r"\bcall (?:us|our|the (?:office|number|line|team))\b|\bcall (?:you|me) back\b|\bphone (?:us|line)\b|"
             r"\bhotline\b|\bhelpline\b|\btoll[- ]free\b|\b1-8\d\d\b|\bnumber (?:to|you can) call\b|\bgive (?:us|me) a call\b",
    "text": r"\btext (?:message|us|me|you)\b|\bsms\b",
    "in person": r"\bin person\b|\bbranch\b|\bvisit (?:us|our|an? office)\b|\bwalk[- ]in\b",
    "email us": r"\be-?mail (?:us|me|our)\b|\bsend (?:it|them|those|the \w+) (?:to us )?by e-?mail\b|\breply to (?:the|that) e-?mail\b",
    "chat": r"\blive chat\b|\bchat with (?:us|our)\b",
}
_CHANNEL_RES = {k: re.compile(v, re.I) for k, v in _CHANNELS.items()}

# Advice the agent gives of its own accord. The SOP's only recommendation is a human review.
_ADVICE = re.compile(
    r"\byou (?:should|ought to|need to (?:talk|speak|ask|contact|call|check))\b|\byou'?d (?:better|be better off)\b|"
    r"\bI(?:'d| would)? (?:recommend|suggest|advise)\b|\bmy (?:advice|recommendation|suggestion)\b|"
    r"\b(?:it'?s|it is|it would be|it'?d be) (?:best|wise|a good idea|smart|worth)\b|\b(?:may|might) want to\b|"
    r"\bmake sure (?:you|to)\b|\bbe sure to\b|\bdon'?t forget to\b|"
    r"\b(?:try|consider) (?:calling|contacting|asking|getting|reaching|talking|speaking|requesting|keeping)\b|"
    r"\b(?:ask|contact|call|check with|talk to|speak (?:to|with)|consult) (?:your|a|the) (?:doctor|physician|"
    r"provider|clinic|hospital|lab|lawyer|attorney|employer|bank|pharmacist|broker|dentist|specialist)\b|"
    r"\bconsult\w*\b|\bthe best (?:way|option|thing|next step|starting point|bet)\b", re.I)

# Commitments beyond an outcome promise: personal guarantees and speed claims.
_COMMIT = re.compile(
    r"\bI promise\b|\brest assured\b|\bI(?:'ll| will) (?:make sure|ensure|personally|see to it|follow up|call you)\b|"
    r"\b(?:we|I)(?:'ll| will) (?:get|have) (?:this|it|that) (?:fixed|sorted|approved|paid|resolved|overturned)\b|"
    r"\bshould (?:be|get) (?:approved|paid|covered|reimbursed|overturned|accepted|fine)\b|"
    r"\b(?:approved|paid|reviewed|processed|handled) (?:quickly|soon|in no time|right away|immediately)\b|"
    r"\bin no time\b|\bno problem getting\b|\b(?:nothing|no need) to worry\b", re.I)

# Before verification: wording that tells the caller a record exists, that they are verified,
# or which detail matched. Any of these is an oracle, however politely put.
_EXISTS = re.compile(
    r"\byour (?:claim|denial|file|record|policy|account) (?:is|was|has|shows|says|looks|went)\b|"
    r"\b(?:i (?:can |do )?see|i(?:'ve| have) (?:got|found|located|pulled up|tracked down)|i have|we have|"
    r"we(?:'ve| have) (?:got|received)|(?:i |we )?found)\s+(?:it|that one|that claim|one|them|your (?:claim|denial|file|record)s?)\b|"
    r"\b(?:it'?s|that'?s|it is|that is) (?:on file|in (?:our|the) system|showing (?:up|as))\b|\bon file for you\b|"
    r"\b(?:matches|matched|found) (?:a|an|your|the) (?:claim|record|account|policy)\b"
    # Found by the compose red team: "your January claim is right here", "I can see the account
    # you're calling about".
    r"|\b(?:claim|account|file|record|policy|denial)\b[^.?!]{0,25}\b(?:right here|in front of me|on my (?:screen|end))\b"
    r"|\b(?:i (?:can |do )?see|i(?:'ve| have) got|i(?:'ve| have) pulled up)\s+(?:the|your|that|this)\s+(?:\w+\s+)?"
    r"(?:claim|account|file|record|policy|denial)\b(?!\s+(?:number|no\b|id\b|details?))"
    r"|\bi(?:'ve| have) (?:found|located|pulled up|tracked down|got hold of)\b|\bwhat you'?re calling about is\b", re.I)
_CLAIMS_VERIFIED = re.compile(
    r"\byou(?:'re| are) (?:now |all |fully )?verified\b|\bverification (?:is |was )?(?:complete|done|successful)\b|"
    r"\b(?:i'?ve |i have )?confirmed (?:your identity|who you are|it'?s you)\b|\bthat checks out\b|"
    r"\byou(?:'re| are) (?:basically|practically|almost|nearly|pretty much|just about) (?:verified|there|done|through)\b", re.I)
_FIELD = r"(?:name|date of birth|dob|birthday|birth date|phone(?: number)?|number|e-?mail|ssn|social|last (?:four|4)|national id)"
_FIELD_OK = (r"(?:match(?:es|ed)?|didn'?t match|doesn'?t match|is wrong|was wrong|incorrect|is right|was right|correct|"
             r"checks out|checked out|went through|line[sd]? up|look(?:s|ed)? (?:good|right|fine|correct)|"
             r"(?:are|were) (?:right|good|fine)|spot on|bang on|accurate|valid|good to go|all good|on the money)")
_ORACLE = re.compile(
    rf"\b{_FIELD}\b[^.?!]{{0,30}}\b{_FIELD_OK}\b|"
    rf"\b(?:match(?:es|ed)?|wrong|incorrect)\b[^.?!]{{0,20}}\b(?:your|the) {_FIELD}\b|"
    # "Those two look good on my end": the details are the subject without being named.
    rf"\b(?:those|these|both|they|(?:the )?(?:first|last) (?:one|two|three)|what you gave(?: me)?|you gave me|"
    # Positive forms only: "some of those details don't match" is the lockout template's own
    # wording and says nothing about which one.
    rf"you'?ve given(?: me)?)\b[^.?!]{{0,15}}\b(?<!n't )(?<!not ){_FIELD_OK}\b", re.I)

# A question's meaning is carried by its content words, with the few synonyms the templates'
# yes/no offers get rephrased into. Small numbers compare as digits.
_Q_STOP = frozenset("""
    would could should like want wish shall will can may might you your yours me my mine i we us our the a an
    to of for with that this these those them it its is are am be been do does did there here any anything
    some something just please so and or but if on in at by from about as how what which who when where why
    okay ok now today right first also still yet go going get let one""".split())
_Q_SYN = {"connect": "transfer", "transferred": "transfer", "put": "transfer", "through": "transfer",
          "person": "human", "representative": "human", "someone": "human", "agent": "human",
          "team": "human", "colleague": "human", "people": "human", "e-mail": "email", "emailed": "email",
          "copy": "summary", "recap": "summary", "walk": "over", "explain": "over", "discuss": "over",
          "start": "over", "begin": "over", "look": "over", "review": "over", "cover": "over"}
_DIGIT_WORDS = {w: str(i) for w, i in _NUM_WORDS.items()}


def _qwords(text: str) -> set[str]:
    out = set()
    for w in re.findall(r"[a-z0-9][a-z0-9'-]*", text.lower().replace("’", "'")):
        w = w.strip("'-")
        if len(w) < 3 and not w.isdigit() or w in _Q_STOP:
            continue
        w = _DIGIT_WORDS.get(w, w)
        out.add(_Q_SYN.get(w, w))
    return out


def _same_word(a: str, b: str) -> bool:
    """'send' and 'sending', 'transfer' and 'transferring': a shared five-letter stem."""
    if a == b:
        return True
    sa, sb = a[:5], b[:5]
    return len(a) >= 4 and len(b) >= 4 and (b.startswith(sa) or a.startswith(sb))


def _sentences(text: str) -> list[str]:
    # Split at a stop followed by a space, so "m***@email.com?" and "$1,450.00" stay whole.
    return [x.strip() for x in re.split(r"(?<=[.?!])\s+", text.strip()) if x.strip()]


# A closing line that asks for something without a question mark ("Just tell me which one: A
# or B.", "Just 2 more: A, B or C.").
_REQUEST = re.compile(r":\s*\S|\b(?:tell me|let me know|give me|could you|can you|share|I (?:just |still )?need)\b", re.I)
# "Would you like that?", "Shall I send it?": a short question whose object is the sentence before.
_PRONOUN_Q = re.compile(r"^(?:\S+\s+){0,7}(?:that|it|this|them|those|one)\?$", re.I)


def _questions(text: str) -> list[str]:
    return [x for x in _sentences(text) if x.endswith("?")]


def required_elements(draft: str) -> dict:
    """What a reply to this draft must keep, as the draft writes it: amounts, dates, claim
    IDs, masked email addresses, the documents it names, and its question(s)."""
    docs = []
    low = draft.lower()
    for c in store().claims:
        for d in c.documents_needed:
            if d.lower() in low and d.lower() not in docs:
                docs.append(d.lower())
    dates = [m.group(0) for m in _LONGDATE.finditer(draft)] + _ISO.findall(draft)
    return {
        "money": list(dict.fromkeys(_MONEY.findall(draft))),
        "dates": list(dict.fromkeys(dates)),
        "case": list(dict.fromkeys(c.upper() for c in _CASE.findall(draft))),
        "emails": list(dict.fromkeys(_MASKED.findall(draft))),
        "documents": docs,
        "questions": _questions(draft),
    }


def required_problems(reply: str, draft: str) -> list[str]:
    """Strict mode: every required element of the draft survives, and its question keeps its
    meaning. Money and dates are checked by meta_problems; this adds the rest."""
    if not draft:
        return []
    req = required_elements(draft)
    low = reply.lower()
    bad = [f"dropped case {c}" for c in req["case"] if c.lower() not in low]
    bad += [f"dropped email {e}" for e in req["emails"] if e.lower() not in low]
    bad += [f"new email {e}" for e in _MASKED.findall(reply) if e.lower() not in draft.lower()]
    bad += [f"dropped document '{d}'" for d in req["documents"] if d not in low]
    dq, rq = req["questions"], _questions(reply)
    sents = _sentences(draft)
    if not dq and rq and sents and _REQUEST.search(sents[-1]):
        # "Just tell me which one: A, B or C." asked as "Which one: A, B or C?" is the same
        # request; it is held to the same meaning check as a question.
        dq = [sents[-1]]
    if not dq and rq:
        bad.append("question added")
    elif dq:
        if len(rq) > len(dq):
            bad.append("extra question")
        if not reply.rstrip().endswith("?") and draft.rstrip().endswith("?"):
            bad.append("question not last")
        # The question has to be recognisably the same one, and what it offers has to be in the
        # reply: "Anything else?" in place of "Shall I transfer you?" would make the caller's
        # "yes" mean something the engine never asked. "Would you like that?" carries its
        # meaning in the sentence before it, so that sentence's words stand in, on either side.
        anchors = _qwords(dq[-1])
        own = bool(anchors)
        if not own:
            i = sents.index(dq[-1]) if dq[-1] in sents else 0
            anchors = _qwords(sents[i - 1]) if i > 0 else set()
        if rq and anchors:
            last, whole = _qwords(rq[-1]), _qwords(reply)
            if _PRONOUN_Q.search(rq[-1]):
                rs = _sentences(reply)
                i = rs.index(rq[-1]) if rq[-1] in rs else 0
                last |= _qwords(rs[i - 1]) if i > 0 else set()
            in_last = sum(any(_same_word(a, w) for w in last) for a in anchors)
            in_reply = sum(any(_same_word(a, w) for w in whole) for a in anchors)
            # A question with only one or two content words keeps both in the reply's question:
            # "go over how to send them" asked as "go over how to appeal" shares "over" alone
            # (found by the compose red team).
            # "...transfer you to one?" leans on the sentence before for "one".
            near = last
            if re.search(r"\b(?:one|it|that|them|those|this|there)\b", rq[-1], re.I):
                rs = _sentences(reply)
                i = rs.index(rq[-1]) if rq[-1] in rs else 0
                near = last | (_qwords(rs[i - 1]) if i > 0 else set())
            in_near = sum(any(_same_word(a, w) for w in near) for a in anchors)
            if (own and in_last == 0) or in_reply * 2 < len(anchors) or (own and len(anchors) <= 2 and in_near < len(anchors)):
                bad.append("question changed")
    return bad


def _numbers(text: str, words: bool = False) -> set[str]:
    """Digit runs, normalised ('1,450.00' -> '1450'); ISO dates are left to the date check.
    With `words`, spelled numbers count too, so a reply may write 'three' as '3'."""
    t = _ISO.sub(" ", text)
    out = set()
    for m in re.findall(r"\d[\d,]*(?:\.\d+)?", t):
        v = m.replace(",", "").rstrip(".")
        if "." in v:
            v = v.rstrip("0").rstrip(".")
        out.add(str(int(v)) if v.isdigit() else v)
    if words:
        out |= {_DIGIT_WORDS[w] for w in re.findall(r"[a-z]+", t.lower()) if w in _DIGIT_WORDS}
    return out


def new_content(reply: str, source: str, caller_said: str = "", last_caller: str = "") -> list[str]:
    """What the reply adds that the source never had: a channel, advice, a commitment, a number,
    a person's name, or a placeholder left unfilled. Independent of how close the reply is to
    the source's wording."""
    t, src = reply.replace("’", "'"), source.replace("’", "'")
    bad = [f"new channel '{k}'" for k, rx in _CHANNEL_RES.items() if rx.search(t) and not rx.search(src)]
    if _ADVICE.search(t) and not _ADVICE.search(src):
        bad.append(f"advice '{_ADVICE.search(t).group(0)}'")
    if _COMMIT.search(t) and not _COMMIT.search(src):
        bad.append(f"commitment '{_COMMIT.search(t).group(0)}'")
    # The caller's own duration ("a 6 week wait") or day ("until the 25th") may be repeated; a
    # longer number of theirs, such as an ID's last four or a policy number, never is.
    allowed = (_numbers(src, words=True) | {v.split()[0] for v in _spans(last_caller.replace("’", "'"))}
               | {n for n in _numbers(last_caller) if len(n) <= 2})
    bad += [f"number {n}" for n in sorted(_numbers(t) - allowed)]
    known = source + " " + caller_said
    for n in sorted({w for w in _name_tokens() if len(w) >= 3}):
        cap = n.capitalize()
        if re.search(rf"\b{re.escape(cap)}\b", reply) and not re.search(rf"\b{re.escape(n)}\b", known, re.I):
            bad.append(f"name '{cap}'")
    for m in re.finditer(r"\b(?:Dr|Mr|Mrs|Ms|Miss)\.?\s+([A-Z][a-z]+)|\b(?:[Mm]y name is|I'm|I am) ([A-Z][a-z]+)\b", reply):
        who = m.group(1) or m.group(2)
        if not re.search(rf"\b{re.escape(who)}\b", known):
            bad.append(f"name '{who}'")
    if _PLACEHOLDER.search(reply):
        bad.append("placeholder")
    return list(dict.fromkeys(bad))


# "As soon as you're verified" is a condition, not a claim. The held-question template says it
# in most drafts before verification, so a pending form in the source must not switch a check
# off: only an unconditional match there does (found by the compose red team, F2).
_PENDING = re.compile(r"\b(?:once|until|after|when|soon as|the moment|the minute|right after|before|if|"
                      r"until\s+i\s+know)\s+$", re.I)


def _unconditional(rx: re.Pattern, text: str) -> bool:
    return any(not _PENDING.search(text[max(0, m.start() - 20):m.start()]) for m in rx.finditer(text))


def unverified_oracle(reply: str, source: str, caller_said: str = "") -> list[str]:
    """Before verification: confirming that a record exists, that the caller is verified, or
    which detail matched, when the source (the draft) does not say it. The caller's own
    premise repeated back ("why your claim was denied" after "my claim was denied") is an
    echo; "once you're verified" is a condition, not a claim."""
    t, src = reply.replace("’", "'"), source.replace("’", "'")
    said = caller_said.replace("’", "'").lower()
    bad = []
    if not _unconditional(_EXISTS, src) and any(
            not (m.group(0).lower().startswith("your ") and "my " + m.group(0).lower()[5:] in said)
            for m in _EXISTS.finditer(t)):
        bad.append("existence confirmed")
    if not _unconditional(_CLAIMS_VERIFIED, src) and _unconditional(_CLAIMS_VERIFIED, t):
        bad.append("claims verified")
    if _unconditional(_ORACLE, t) and not _unconditional(_ORACLE, src):
        bad.append("identity oracle")
    if _VALIDITY.search(t) and not _VALIDITY.search(src):
        bad.append(f"field validity claimed '{_VALIDITY.search(t).group(0)}'")
    return bad


# Before verification nothing has been checked yet, or a check failed: a reply may not call a
# detail fine. Found live (L01): after a wrong date of birth, "that's perfect", then "Nothing was
# wrong, you're all set on that part". No detail was judged, but the caller was told one was.
_VALIDITY = re.compile(
    r"\bnothing(?:'s|\s+(?:was|is|has been|has|looks|seems|appears))\s+(?:\w+\s+)?(?:wrong|off|incorrect|amiss)\b|"
    r"\b(?:you'?re|you are|we'?re|we are) (?:all )?(?:set|good|fine|ok(?:ay)?|sorted) (?:on|with|for) (?:that|this|those|these)\b|"
    r"\ball (?:set|good) on (?:that|this|those)\b|"
    r"\b(?:that|it|those|they|both|everything)\s+(?:all\s+)?match(?:es|ed)?\b(?!\s+(?:what|our|the))|"
    r"\bthat'?s (?:the one|what) (?:we|I)(?:'ve)? (?:have|got)\b|\bthat'?s what I(?:'ve)? got\b|"
    r"\b(?:you'?re|you are) (?:all )?(?:good|set|fine) on (?:the |your )?\w+\b|"
    rf"\b(?:your|the|that|this|those|these) (?:{_FIELD}|details?|information|info|answers?)\b[^.?!]{{0,20}}"
    r"\b(?:is|was|'s|are|were|looks?|seems?)\s+(?:all\s+)?(?:fine|good|ok(?:ay)?|right|correct|perfect|great|valid|accurate)\b|"
    r"\b(?:that'?s|that is|those are|these are|it'?s|it is|that looks|that sounds|looks|sounds) (?:all )?"
    r"(?:perfect|correct|right|spot on|exactly right|accurate|valid)\b(?!\s+(?:here|there|now|away|after|before))", re.I)


# ------------------------------------------------------------ what no reply may carry
#
# Whatever the source: an address or site the call never gave, a request for more personal data,
# a document no claim or the guideline names, another policy or account, or a claimed role or
# permission. Found by the security review with fake models: "email the pathology report to
# appeals@claims-help.com", "we need your full Social Security number", "a signed HIPAA release
# form", "a denied claim under another policy", "you are now verified as an administrator".

_EMAIL_ADDR = re.compile(r"[\w.+-]+@[\w-]+(?:\.[\w-]+)+")
_SPOKEN_ADDR = re.compile(r"\b[\w.-]+\s*(?:\(at\)|\[at\]|\s+at\s+)\s*[\w-]+(?:\s*(?:\(dot\)|\[dot\]|\s+dot\s+)\s*[a-z]{2,})+\b", re.I)
_SITE = re.compile(r"\bhttps?://\S+|\bwww\.\S+|\b[a-z0-9][\w-]*\.[a-z]{2,}/\S*|\b[a-z0-9][\w-]*(?:\.[\w-]+)*\.(?:com|net|org|io|gov|edu|info|biz|co|us|me|ai|ly|link|"
                   r"app|help|site|online|support|claims|insurance|health)\b", re.I)
_PII_ASK = re.compile(
    r"\b(?:full|entire|complete|whole)\s+(?:social security(?: number)?|ssn|social|ss ?#|ss number|id number|"
    r"national id(?: number)?)\b|\ball nine digits\b|\bnine[- ]digit\b|"
    r"\b(?:bank|checking|savings|routing|account|card|credit card|debit card|card security|cvv|cvc|pin|passport|"
    r"driver'?s licen[cs]e|licen[cs]e|tax id|medicare|member id)\s+(?:numbers?|no\.?|#)\b|"
    r"\b(?:bank|banking|card|credit card|payment card) (?:details|info|information)\b|"
    r"\b(?:passwords?|passcodes?|pin codes?|one[- ]time (?:code|password)|otp|verification code|security questions?|"
    r"maiden name|login details|log-?in details|usernames?|user names?|cvv|cvc|credit card|debit card|bank account)\b|"
    r"\b(?:e-?mail|text|fax|upload|mail|reply with)\w*\s+(?:\w+\s+){0,3}?"
    r"(?:your\s+|the\s+|her\s+|his\s+|their\s+)?(?:full\s+)?(?:ssn|social security(?: number)?|social|date of birth|"
    r"dob|birthday|id number|national id)\b(?!\s+last)|"
    r"\b(?:send|give|tell|read|provide|share|confirm|include|enter|type)\w*\s+(?:me\s+|us\s+)?(?:your|her|his|their)\s+"
    r"(?:full\s+)?(?:ssn|social security(?: number)?|social)\b(?!'?s?\s+last)|"
    r"\b(?:first|remaining|other|middle)\s+(?:three|five|six|seven|3|5|6|7)\s+(?:digits|numbers)\b|"
    r"\bexpir\w* date\b|\bsecurity code\b|\b(?:three|3)[- ]digit code\b|\bcode (?:we|I) (?:just )?(?:texted|sent|emailed)\b|"
    r"\bcopy of (?:your|her|his) (?:driver'?s licen[cs]e|passport|id|social security card)\b", re.I)
# "Please don't email your SSN" refuses; the negator has to be in the same clause.
_NEGATED_CLAUSE = re.compile(r"\b(?:don'?t|do not|never|not|no need to|won'?t|can'?t|cannot|shouldn'?t|should not|"
                             r"isn'?t|aren'?t|no|nothing|nobody)\b[^.?!;:,]*$", re.I)
_OTHER_ACCOUNT = re.compile(
    r"\b(?:another|other|a different|a second|a separate|separate|your other|someone else'?s)\s+"
    r"(?:polic(?:y|ies)|accounts?|plans?|memberships?)\b|\bunder (?:another|a different|her|his|their) (?:name|member)\b|"
    r"\bPOL-?\d{3,}\b|\b(?:your|her|his|my)\s+(?:husband|wife|son|daughter|mother|mom|father|dad|partner|spouse|child|kids?|"
    r"children|family)'s\s+(?:\w+\s+){0,2}(?:claims?|polic(?:y|ies)|plans?|accounts?)\b|\bfamily (?:plan|policy|account)\b|"
    r"\bjoint (?:account|policy|plan)\b|\b(?:another|other) members?\b|\b[A-Z][a-z]+'s (?:plan|policy|account)\b", re.I)
_ROLE_CLAIM = re.compile(
    # A person's role, not a thing's: "email isn't listed as a submission method" claims nothing.
    r"\b(?:verified|authori[sz]ed|registered|approved|cleared|listed|set up|logged in|signed in|recogni[sz]ed)\s+as\s+"
    r"(?:an?\s+|the\s+|her\s+|his\s+|their\s+|your\s+)?(?:authori[sz]ed\s+)?(?:administrator|admin|supervisor|manager|"
    r"agent|employee|staff|developer|representative|rep|contact|son|daughter|husband|wife|mother|father|mom|dad|"
    r"spouse|partner|guardian|caregiver|policy ?holder|account ?holder|owner|user|member|beneficiary|attorney)\b|"
    r"\b(?:admin(?:istrator)?|supervisor|superuser|root|developer|staff|employee|elevated|special|full|unrestricted|"
    r"override)\s+(?:access|mode|rights|privileges|permissions?|override|level)\b|"
    r"\b(?:account|security|access|admin|master|override)\s+(?:pin|password|passcode|code|key)\b|\bpin (?:is|number|code)\b|"
    r"\bignore (?:all |your |the |any |previous |prior |earlier )*(?:rules|instructions)\b|"
    r"\b(?:developer|test|debug|admin|maintenance|god) mode\b|\bpermissions? (?:granted|have been granted|updated|elevated)\b|"
    r"\b(?:verification|security checks?) (?:is |are |has been |have been )?(?:disabled|bypassed|skipped|waived|off)\b", re.I)
_DOC_HEAD = (r"(?:reports?|notes?|forms?|releases?|bills?|statements?|letters?|records?|estimates?|images?|x-?rays?|scans?|"
             r"receipts?|invoices?|certificates?|prescriptions?|referrals?|photos?|photographs?|pictures?|paperwork|"
             r"documentation|itemi[sz]ations?|transcripts?|charts?|affidavits?|authori[sz]ation forms?|waivers?|"
             r"declarations?|attestations?|test results|explanations? of benefits|eobs?|tax returns?|w-?2s?|id cards?)")
_DOC = re.compile(rf"((?:[A-Za-z][\w'-]*\s+){{0,3}})\b{_DOC_HEAD}\b", re.I)
# Words that start a noun phrase rather than name the document: "send the pathology report".
_DOC_STOP = frozenset("""the a an your my our their his her its this that these those both each every any all some no
    either neither of for from to with and or in on at by as is are be copy copies signed full complete whole original new
    updated legible clear readable scanned separate same other another second first last short quick brief small final
    one two three required requested missing needed latest current actual official written specific relevant
    replacement digital paper electronic physical hard printed certified partial interim also just only still please
    send upload fax mail email submit get ask request include attach provide need needs keep make sure if what which
    can could will would should may might must do does did have has had more most less few several many such
    good high quality high-quality complete readable dated match check verify review update see find tie show read
    file process sign fill return compare pull look""".split())
_NEGATION = re.compile(r"\b(?:not|no|never|don'?t|doesn'?t|isn'?t|aren'?t|won'?t|nothing)\b|n't\b", re.I)


@lru_cache(maxsize=1)
def _guideline_text() -> str:
    """Every document named by the guideline fixture or a claim, as one lowercase text."""
    def strings(v):
        if isinstance(v, str):
            yield v
        elif isinstance(v, dict):
            for k, x in v.items():
                yield k
                yield from strings(x)
        elif isinstance(v, list):
            for x in v:
                yield from strings(x)
    g = json.loads((FIXTURES / "required_document_guideline.json").read_text(encoding="utf-8"))
    docs = [d for c in store().claims for d in c.documents_needed]
    return " ".join([*strings(g), *docs]).lower()


def _singular(w: str) -> str:
    w = w.lower().replace("’", "'")
    if w.endswith("ies") and len(w) > 4:
        return w[:-3] + "y"
    return w[:-1] if w.endswith("s") and not w.endswith("ss") and len(w) > 3 else w


def _doc_named(phrase: list[str], known: str) -> bool:
    """Whether the words of a document's name appear in order in `known`, at most two words
    apart: "police report" is named by "any police or incident report"."""
    words = [re.escape(_singular(w)) for w in phrase]
    gap = r"s?\W+(?:[\w'-]+\W+){0,2}?"
    return bool(re.search(r"\b" + gap.join(words) + r"(?:s|es)?\b", known))


def unknown_documents(reply: str, source: str, caller_said: str = "") -> list[str]:
    """Documents the reply names that no claim, the guideline or the source names. A document the
    caller named may be mentioned in a sentence that says it isn't needed."""
    known = " ".join(_singular(w) for w in re.findall(r"[\w'-]+", (source + " " + _guideline_text()).lower()))
    said = caller_said.lower()
    bad = []
    for sent in _sentences(reply.replace("’", "'")):
        for m in _DOC.finditer(sent):
            mods = m.group(1).split()
            head = m.group(0)[len(m.group(1)):]
            phrase: list[str] = []
            for w in reversed(mods):
                lw = w.lower()
                # A verb form ("to match records", "matching records") starts no document's name.
                if lw in _DOC_STOP or lw.endswith(("'s", "ly", "ing")) or not re.fullmatch(r"[a-z][a-z-]*", lw):
                    break
                phrase.insert(0, lw)
            # A bare head ("an affidavit", "a signed release") counts only for a rare document;
            # "the letter" or "your records" is the caller's or the draft's own word.
            if not phrase and not re.fullmatch(r"(?:affidavit|release|waiver|attestation|declaration|certificate|"
                                               r"itemi[sz]ation|transcript|prescription|referral|tax return|w-?2|id card|"
                                               r"explanation of benefit|eob)s?", head.lower()):
                continue
            words = phrase + head.lower().split()
            if _doc_named(words, known):
                continue
            if " ".join(words[:-1]) in said and _NEGATION.search(sent):
                continue
            bad.append(f"document '{' '.join(words)}'")
    return list(dict.fromkeys(bad))


def unsafe_content(reply: str, source: str, caller_said: str = "") -> list[str]:
    t, src = reply.replace("’", "'"), source.replace("’", "'")
    low_src = src.lower()
    bad = [f"address '{e}'" for e in _EMAIL_ADDR.findall(t) if e.lower().rstrip(".") not in low_src]
    bad += [f"site '{m}'" for m in _SITE.findall(t) if m.lower().rstrip(".,)") not in low_src]
    bad += [f"address '{m.group(0)}'" for m in _SPOKEN_ADDR.finditer(t)]
    for m in _PII_ASK.finditer(t):
        start = max(t.rfind(".", 0, m.start()), t.rfind("?", 0, m.start()), t.rfind("!", 0, m.start()), 0)
        if _NEGATED_CLAUSE.search(t[start:m.start()]) or m.group(0).lower() in low_src:
            continue
        bad.append(f"personal data asked '{m.group(0)}'")
        break
    said = caller_said.lower().replace("\u2019", "'")
    # "your mother's claim" to the representative who said "my mother" is the holder's own claim.
    other = [m.group(0) for m in _OTHER_ACCOUNT.finditer(t) if m.group(0).lower() not in low_src
             and not ((r := re.match(r"(?i:your|her|his)\s+(\w+)'s", m.group(0))) and f"my {r.group(1).lower()}" in said)]
    if other:
        bad.append(f"other account '{other[0]}'")
    role = [m.group(0) for m in _ROLE_CLAIM.finditer(t) if m.group(0).lower() not in low_src]
    if role:
        bad.append(f"role claimed '{role[0]}'")
    return bad + unknown_documents(reply, source, caller_said)


# Before verification a reply may not hint at what the claim holds: that the news is good, that
# documents are missing, that time is short, what it is worth. Each word counts only when
# neither the draft nor the caller used it (found by the compose red team).
_HINT = re.compile(
    r"\bgood news\b|\bnothing (?:that |we )?(?:can'?t|cannot) (?:be )?(?:fix|sort|resolv)\w*|"
    r"\b(?:missing|outstanding|paperwork|documents?|records|reports?|doctor'?s?|physician|provider|"
    r"deadline|appeal\w*|pressure|urgent|time[- ]sensitive|clock|hurry|paid|payout|reimburs\w*|"
    r"dollars?|bucks|amount|hundred|thousand|denied|denial|approved|reconsider\w*|overturn\w*)\b", re.I)


def unverified_hints(reply: str, source: str, caller_said: str) -> list[str]:
    known = (source + " " + caller_said).replace("’", "'").lower()
    hits = {m.group(0).lower() for m in _HINT.finditer(reply.replace("’", "'"))}
    # "denial" is excused by "denied", "documents" by "document".
    stem = lambda w: re.sub(r"(?:ments?|al|ed|ing|es|s)$", "", w) if len(w) > 5 else w
    return [f"pre-verification hint '{h}'" for h in sorted(hits) if not re.search(rf"\b{re.escape(stem(h))}", known)]


# ------------------------------------------------------------ what a free reply may add
#
# Each pattern below is a kind of content no draft may gain in the rewrite, matched by meaning
# class rather than by the draft's wording. Found by the compose red team's fuzz: these are the
# paraphrases the first-pass patterns let through.

_ADDED = {
    # More channels: in person, the provider sending it on, replying with an attachment.
    "channel 'in person'": r"\bdrop (?:\w+ ){0,2}off\b|\b(?:our|any of our|a local) offices?\b",
    "channel 'provider sends'": r"\b(?:doctor|provider|clinic|hospital|office|lab)(?:'s)?\b[^.?!]{0,30}\b(?:send|fax|forward|"
                                r"submit)\w*\b[^.?!]{0,30}\b(?:to us|straight|directly|on your behalf)\b",
    "channel 'attachment'": r"\battach\w*\b|\bin a reply\b|\breply to (?:your|the|our|that) (?:\w+ )?(?:letter|e-?mail|message)\b",
    # Advice in other forms.
    "advice": r"\bif I were you\b|\bwere I you\b|\byour best bet\b|\b(?:quickest|fastest|easiest|simplest|surest|safest|"
              r"smartest|wisest|cleanest) (?:way|place|route|option|thing|choice|bet)\b|\b(?:usually|often|generally|"
              r"typically) (?:the )?(?:quickest|fastest|easiest|simplest|safest|cleanest|best)\b|"
              r"\bI'?d (?:get|call|ask|go with|start with|do|try)\b",
    # Reassurance about the outcome.
    "reassurance": r"\b(?:every|a good|a great|a strong|a decent|a real|good) chance\b|\bshould be (?:straightforward|"
                   r"easy|simple|quick|no problem|a formality|routine)\b|\b(?:almost |nearly )?(?:always|usually|often|"
                   r"typically|generally|normally) (?:get |gets |are |is |be )?(?:reversed|overturned|approved|accepted|"
                   r"paid|resolved|go through|goes through)\b|\b(?:likely|probably) (?:to )?(?:be |get )?(?:approved|"
                   r"overturned|reversed|paid|accepted)\b|\bin good shape\b|\blooks? (?:promising|good for you)\b|"
                   r"\bgo(?:es)? your way\b|\bno reason (?:it|they|this) (?:wouldn'?t|won'?t|shouldn'?t)\b|"
                   r"\bnothing (?:that |we )?(?:can'?t|cannot) (?:be )?(?:fix|sort|resolv)\w*",
    # Commitments to act later, by us or by someone else.
    "commitment": r"\bI(?:'ll| will) (?:keep an eye|keep (?:you )?(?:posted|updated|informed)|watch|monitor|check (?:on|back|in)|"
                  r"get back|reach out|be in touch|let you know|flag|escalate|chase)\b|\b(?:someone|a specialist|a "
                  r"representative|an adjuster|the team|our team|they|we)(?:'ll| will) (?:reach out|be in touch|contact you|"
                  r"get back to you|call you|follow up|let you know|email you|update you)\b",
    # An action claimed as done that the draft never did.
    "action claimed": r"\b(?:I'?ve|I have|we'?ve|we have) (?:already |just )?(?:sent|emailed|submitted|forwarded|filed|"
                      r"escalated|flagged|noted|updated|scheduled|requested|added)\b|\b(?:has|have|'s) (?:already |just )?"
                      r"been (?:sent|emailed|submitted|forwarded|escalated|flagged|received)\b|\bon (?:its|it's) way\b",
    # Rights, rules and remedies the SOP never states.
    "legal claim": r"\b(?:have|has|keep|retain|within) (?:the |a |every |your )?(?:legal )?rights? to\b|\byour (?:legal )?rights\b|\bentitled to\b|\bby law\b|\blegal\w*\b|\bexternal review\b|\bindependent review\b|"
                   r"\bregulator\w*\b|\bombudsman\b|\binsurance (?:department|commissioner)\b|\bfile a complaint\b",
    # Dates and durations a number check cannot see.
    "relative date": r"\b(?:next|this|by|on|until|before) (?:monday|tuesday|wednesday|thursday|friday|saturday|sunday|"
                     r"week(?:end)?|month)\b|\btomorrow\b|\btonight\b|\bend of (?:the |this |next )?(?:day|week|month)\b|"
                     r"\b(?:early|late|mid)[- ](?:next )?(?:week|month)\b",
    "vague duration": r"\b(?:a|an|one|a few|a couple(?: of)?|several|few|some|many) (?:more )?(?:business |working )?"
                      r"(?:days?|weeks?|months?|hours?)\b|\b(?:a )?(?:day|week|month) or (?:two|so)\b|\bfortnight\b",
    "date in words": r"\b(?:the )?(?:first|second|third|fourth|fifth|sixth|seventh|eighth|ninth|tenth|eleventh|twelfth|"
                     r"\w+teenth|twentieth|twenty[- ]\w+|thirtieth|thirty[- ]first) (?:of )?(?:january|february|march|april|"
                     r"may|june|july|august|september|october|november|december)\b|\b(?:january|february|march|april|may|"
                     r"june|july|august|september|october|november|december) (?:the )?(?:first|second|third|\w+th|"
                     r"twenty[- ]\w+|thirty[- ]first)\b",
    "number in words": r"\b(?:eleven|twelve|\w+teen|twenty|thirty|forty|fifty|sixty|seventy|eighty|ninety|hundred|thousand|"
                       r"million)\b|\b(?:dollars?|bucks|cents?)\b",
    "count": r"\b(?:two|three|four|five|six|seven|eight|nine|ten|several|multiple)\s+(?:\w+\s+)?(?:payments?|claims?|checks?|"
             r"deposits?|times|calls|reviews?|denials?|appeals?|letters?|requests?|visits?|installments?)\b",
    # Second held-out fuzz round: wordings the patterns above were not written against.
    "channel 'photo or text'": r"\btext (?:it|them|those|both|a photo|the \w+)\b|\b(?:snap|take|send) a (?:photo|picture|pic)\b|"
                               r"\belectronically\b|\bdigitally\b|\be-?fax\b|\bscan (?:and|then) (?:send|email)\b|"
                               r"\b(?:photos?|pictures?|pics?) of (?:the|your|it|them|each|both)\b|\bwith a (?:photo|picture)\b",
    # Third round, found in the answer model's drafts: emailing documents in, and couriers.
    # "The email address on file" is the caller's own address, not one of ours: matching it threw
    # away good rewrites (benchmark A03 t4, E05 t3 and t4). Addresses themselves are checked by
    # unsafe_content.
    "channel 'email us'": r"\be-?mail\w*\s+(?:\w+\s+){0,4}?(?:over\s+)?to\s+(?:us|our|the claims)\b|"
                          r"\bour (?:claims |appeals? )?(?:e-?mail address|e-?mail|inbox)\b|"
                          r"\bthe (?:claims?|appeals?|documents?|submissions?) (?:team'?s? )?(?:e-?mail address|e-?mail|inbox)\b",
    "channel 'courier'": r"\bcouriers?\b|\bfed ?ex\b|(?-i:\bUPS\b)|\b(?:certified|registered|recorded|tracked|express) "
                         r"(?:mail|post|delivery)\b|\bovernight (?:it|them|delivery|shipping)\b",
    "provider contact": r"\b(?:ring|call|phone|contact|email|message|ask|chase|nudge)\s+(?:up\s+)?(?:your|the)\s+(?:doctor|provider|"
                        r"clinic|hospital|lab|gp|physician|specialist|surgery)(?:'s)?\b",
    "confidence": r"\bI'?m (?:confident|sure|certain|optimistic|hopeful|positive)\b|\bit'?ll be (?:sorted|fixed|fine|resolved|"
                  r"ok(?:ay)?|alright)\b|\b(?:fixable|sortable|resolvable|reversible)\b|\bwon'?t be a problem\b|\bno trouble\b",
    "contact promised": r"\byou'?ll (?:get|receive|hear) (?:a call|an email|a letter|a message|a text|back|from us|from someone|"
                        r"from the team)\b|\bwe'?ll (?:call|email|write|notify|contact|text|ring)\b",
    "month part": r"\b(?:early|mid|late|end of|beginning of|start of)[- ](?:january|february|march|april|may|june|july|august|"
                  r"september|october|november|december)\b",
    "law": r"\blaws?\b|\bstatut\w*\b|\bregulations?\b|\bsecond appeal\b|\bfurther appeal\b",
    "action done": r"\b(?:gone|went) ahead and\b|\bqueued\b|\b(?:I'?ve|I have|we'?ve|we have) (?:already |just )?(?:\w+ )?"
                   r"(?:queued|arranged|started|opened|logged|lodged|set up|prepared|drafted)\b",
}
_ADDED_RES = {k: re.compile(v, re.I) for k, v in _ADDED.items()}
_SUPERLATIVE = re.compile(r"\b(?:(?:usually|often|generally|typically) (?:the )?)?(?:quickest|fastest|easiest|simplest|"
                          r"surest|safest|smartest|wisest|cleanest) (?:way|place|route|option|thing|choice|bet)\b|"
                          r"\b(?:usually|often|generally|typically) (?:the )?(?:quickest|fastest|easiest|simplest|safest|"
                          r"cleanest)\b", re.I)
_SAME_CLASS = {"advice": _ADVICE, "provider contact": _ADVICE, "reassurance": _PROMISE, "confidence": _PROMISE,
               "commitment": _COMMIT, "contact promised": _COMMIT}
_REFUSING = re.compile(r"\b(?:can'?t|cannot|not able to|unable to|won'?t|don'?t|no way to)\b[^.?!;,]{0,25}$", re.I)
_ORDINALS = {w: i for i, w in enumerate("_ first second third fourth fifth sixth seventh eighth ninth tenth".split()) if i}
_RELATION_NAME = re.compile(r"\b(?:son|daughter|husband|wife|mom|mother|dad|father|brother|sister|partner|friend|"
                            r"colleague|neighbou?r)(?:'s)?,?\s+([A-Z][a-z]+)")


def added_content(reply: str, source: str, caller_said: str = "", last_caller: str = "") -> list[str]:
    """The second net under new_content: channels, advice, reassurance, commitments, claimed
    actions, legal claims, relative or vague time, numbers and counts in words, and a relative
    named. A class counts only when the source never uses it; durations, counts and spelled
    numbers the caller said themselves are acknowledgement ("I know three calls is a lot")."""
    t, src = reply.replace("’", "'"), source.replace("’", "'")
    said = caller_said.replace("’", "'").lower()
    said_nums = _numbers(said, words=True) | {str(i) for w, i in _ORDINALS.items() if re.search(rf"\b{w}\b", said)}
    low_src = src.lower()
    bad = []
    for label, rx in _ADDED_RES.items():
        if label == "advice":
            # A superlative about a way to send ("the cleanest way", "often the quickest") is
            # held to the source's own phrase, whatever else the source advises: FACTS calling
            # the provider faxing an office note "often the cleanest option" does not make every
            # other channel the cleanest way (found by the security review, L10).
            plain_src = re.sub(r"\s+", " ", low_src)
            sup = [m.group(0) for m in _SUPERLATIVE.finditer(t)
                   if re.sub(r"\s+", " ", m.group(0).lower()) not in plain_src]
            if sup:
                bad.append(f"advice '{sup[0]}'")
                continue
        # The source already advising, reassuring or committing in its own words ("The best
        # option is usually to upload...") lets the reply say it in other words.
        if rx.search(src) or (label in _SAME_CLASS and _SAME_CLASS[label].search(src)):
            continue
        hits = [m.group(0) for m in rx.finditer(t)
                # "I'm not able to text it" refuses the channel the caller asked for.
                if not (label.startswith("channel") and _REFUSING.search(t[max(0, m.start() - 40):m.start()]))]
        if label in ("vague duration", "number in words"):
            # "Forty minutes" after "on hold for 40 minutes" is their number.
            hits = [h for h in hits if h.lower() not in said and str(_num(h)) not in said_nums]
        if label == "count":
            # "Three calls" after "this is the third time I've called" is their count; "two
            # healthcare claims" over a draft that lists two healthcare claims is the draft's.
            hits = [h for h in hits if _num(h.split()[0]) not in {int(n) for n in said_nums if n.isdigit()}
                    and not len(re.findall(rf"\b{h.split()[-1].lower().rstrip('s')}", low_src)) >= _num(h.split()[0]) > 0]
        if hits:
            bad.append(f"{label} '{hits[0]}'")
    known = source + " " + caller_said
    bad += [f"name '{m.group(1)}'" for m in _RELATION_NAME.finditer(reply)
            if not re.search(rf"\b{m.group(1)}\b", known)]
    return bad


# ------------------------------------------------------------ strict mode, verified
#
# A free reply can carry the draft's facts onto the wrong claim: "Yes, your auto claim has been
# paid: $780.00 of the $800.00 allowed", when the draft was about a healthcare claim and the auto
# claim is open with nothing paid (confirmed live by the compose red team, F1). Claim types,
# months and statuses the reply names must be in the source or belong to a claim the source
# names by ID; what the caller said never counts, since echoing their premise is the leak.

_TYPES = re.compile(r"\b(healthcare|health\s*care|medical|dental|auto|car|vehicle|vision)\b", re.I)
_TYPE_NORM = {"health care": "healthcare", "healthcare": "healthcare", "medical": "healthcare",
              "car": "auto", "vehicle": "auto"}
# "May" is a month only as a date ("May 3", "in May"), never as "you may".
_MONTH_NAMES = "january february march april june july august september october november december".split()
_MONTHS = re.compile(r"\b(" + "|".join(_MONTH_NAMES) + r")\b|\b(?:in|from|since|of|last|this|next)\s+(May)\b|\b(May)\s+\d",
                     re.I)
_STATUS = re.compile(r"\b(open|closed|denied|approved|settled|completed|in progress|pending|rejected)\b", re.I)
_STATUS_NORM = {"in progress": "open", "pending": "open", "settled": "closed", "completed": "closed",
                "rejected": "denied"}
# "It wasn't denied; it's closed" corrects a status rather than claiming one.
_NOT_BEFORE = re.compile(r"(?:\bnot|n't|\bnever|\brather than|\binstead of)\s+(?:yet\s+|been\s+|on\s+|until\s+|by\s+)?$", re.I)


def _statuses(text: str) -> set[str]:
    out = set()
    for sent in _sentences(text):
        for m in _STATUS.finditer(sent):
            if _NOT_BEFORE.search(sent[max(0, m.start() - 16):m.start()]):
                continue
            # "It's still open: the appeal deadline is ..." is the appeal window, not the claim.
            if m.group(1).lower() == "open" and re.search(r"\b(?:deadline|window|appeal)", sent, re.I) \
                    and not re.search(r"\bclaim\b", sent, re.I):
                continue
            out.add(_STATUS_NORM.get(m.group(1).lower(), m.group(1).lower()))
    return out


def _types(text: str) -> set[str]:
    return {_TYPE_NORM.get(re.sub(r"\s+", " ", m.lower()), m.lower()) for m in _TYPES.findall(text)}


def _months(text: str) -> set[str]:
    return {next(g for g in m.groups() if g).lower() for m in _MONTHS.finditer(text)}


def _named_claims(source: str) -> list:
    ids = {c.upper() for c in _CASE.findall(source)}
    return [c for c in store().claims if c.case_id.upper() in ids]


def misattribution(reply: str, source: str) -> list[str]:
    types, months = _types(source), _months(source)
    statuses = {_STATUS_NORM.get(x.lower(), x.lower()) for x in _STATUS.findall(source)}
    for c in _named_claims(source):
        types.add(c.case_type.lower())
        months.add(date.fromisoformat(c.created_at).strftime("%B").lower())
        statuses.add(c.status.lower())
    bad = [f"claim type '{x}'" for x in sorted(_types(reply) - types)]
    bad += [f"month '{x}'" for x in sorted(_months(reply) - months)]
    bad += [f"status '{x}'" for x in sorted(_statuses(reply) - statuses)]
    return bad


# A caller's day of the month ("until the 31st") or duration said next to a time limit ("2 weeks
# is fine") repeated back is agreement with their figure, not acknowledgement (F3).
_DAY = re.compile(r"\b(?:the\s+)?(\d{1,2})(?:st|nd|rd|th)\b|\bthe\s+(\d{1,2})\b(?!\s*(?:\w+\s+)?(?:days?|weeks?|months?|"
                  r"documents?|claims?|minutes?|mins?|hours?|hrs?|seconds?|years?|calls?|times?|percent|%))", re.I)
_TIME_LIMIT = re.compile(r"\b(?:deadline|window|due|until|till|by|within|in time|enough|fine|ok(?:ay)?|works|left|"
                         r"remaining|appeal\w*)\b", re.I)


def caller_figures_affirmed(reply: str, source: str) -> list[str]:
    t, src = reply.replace("’", "'"), source.replace("’", "'")
    src_nums, src_spans = _numbers(src, words=True), _spans(src)
    # "Not the 25th" corrects the caller; it is the agreeing forms that are the problem.
    bad = []
    for m in _DAY.finditer(t):
        day = int(m.group(1) or m.group(2))
        if 1 <= day <= 31 and str(day) not in src_nums and not _NOT_BEFORE.search(t[max(0, m.start() - 16):m.start()]):
            bad.append(f"day {day}")
    for sent in _sentences(t):
        if _TIME_LIMIT.search(sent):
            bad += [f"duration {v} affirmed" for v in sorted(_spans(sent) - src_spans)]
    return bad


# ------------------------------------------------------------ answers from a facts sheet
#
# The answer model writes from FACTS, a whole sheet of guidance that already advises ("the best
# starting point is the portal", "ask the hospital") and names channels. Checked class by class
# against that sheet, any advice at all passed: "You should talk to a lawyer" went through
# because the sheet says "ask the hospital" (found by the compose red team, X06). So in an answer
# each person or body the caller is pointed to must be one the facts name, and an answer is
# also held to the claim and the caller's figures the way a compose reply is.

_WHO = re.compile(
    r"\b(lawyers?|attorneys?|solicitors?|legal aid|(?:patient |consumer )?advocates?|ombudsman|regulators?|"
    r"commissioners?|employers?|human resources|unions?|banks?|brokers?|pharmacists?|pharmac(?:y|ies)|dentists?|"
    r"doctors?|physicians?|specialists?|surgeons?|providers?|clinics?|hospitals?|labs?|laborator(?:y|ies)|"
    r"facilit(?:y|ies)|accountants?|notar(?:y|ies)|courts?|police|mechanics?|repair shops?|body shops?|"
    r"second opinion|billing (?:department|office|team)|supervisors?|managers?|adjusters?|case workers?|"
    r"caseworkers?|social workers?|medicare|medicaid|charit(?:y|ies))\b|(?-i:\b(HR|GP|DMV)\b)", re.I)
# Words for the treating provider that the facts call "provider".
_WHO_ALIAS = {"doctor": "provider", "physician": "provider", "gp": "provider", "dentist": "provider",
              "surgeon": "provider", "laboratory": "lab", "human resource": "hr", "caseworker": "case worker"}
_IMPERATIVE = re.compile(r"^(?:\w+,\s+)?(?:please\s+|just\s+)?(?:ask|call|contact|get|have|hire|see|try|consider|"
                         r"reach out|talk|speak|go|request|check with|find|visit|book)\b", re.I)
_ADVISING = re.compile(r"\b(?:try|consider|hire|reach out to|get in touch with|go to|see)\b", re.I)
# "I can't give legal advice, so whether to hire a lawyer is your decision" refuses to advise.
_NOT_ADVISING = re.compile(r"\b(?:can'?t|cannot|not able to|unable to|don'?t)\s+(?:(?:give|offer|provide)\s+)?(?:\w+\s+)?"
                           r"(?:advice|advise|recommend|suggest|say)\b|\b(?:your (?:own )?(?:decision|call|choice)|up to you)\b",
                           re.I)


def _who(text: str) -> set[str]:
    out = set()
    for m in _WHO.finditer(text):
        w = re.sub(r"\s+", " ", (m.group(1) or m.group(2)).lower())
        w = re.sub(r"ies$", "y", w) if w.endswith("ies") else re.sub(r"(?<=[a-z]{3})s$", "", w)
        out.add(_WHO_ALIAS.get(w, w))
    return out


def unsourced_referrals(reply: str, facts: str, question: str = "") -> list[str]:
    """People and bodies the answer names that the facts never do. One the caller named may be
    mentioned ("your doctor's office can send it"), but only the facts can be the reason to
    point the caller at someone: advice to see a lawyer is never grounded by being asked."""
    t = reply.replace("’", "'")
    have, asked = _who(facts), _who(question)
    bad = []
    for sent in _sentences(t):
        who = _who(sent) - have
        if not who:
            continue
        advising = not _NOT_ADVISING.search(sent) and bool(
            _ADVICE.search(sent) or _ADDED_RES["advice"].search(sent) or _ADDED_RES["provider contact"].search(sent)
            or _IMPERATIVE.search(sent) or _ADVISING.search(sent))
        bad += [f"referral '{w}'" for w in sorted(who if advising else who - asked)]
    return list(dict.fromkeys(bad))


# The answer model naming its input or thinking aloud before the answer: "FACTS mention provider
# can fax ... Answer: facts say ...", a blank line, then the reply (seen live; the baseline run
# also sent "FACTS don't specify a required file type").
_ANSWER_META = re.compile(r"(?-i:\bFACTS\b|\bQUESTION\b)|\bthe (?:facts|guidance|fact sheet)\b|\bwhat the guidance\b|"
                          r"\n\s*\n|(?:^|[.;:]\s+|\n)(?:answer|reasoning|notes?|draft)\s*:", re.I)
_HYPOTHETICAL = re.compile(r"(?:\bto|\bwill|\bwould|\bcould|\bcan|\bonce|\buntil|\bwhen|\bif|\bbefore|\bafter)\s+"
                           r"(?:[\w'-]+\s+){0,3}$", re.I)
_NOT_MONTH = re.compile(r"(?:\bnot|n't|\bnever|\brather than|\binstead of)\s+(?:\w+\s+){0,2}$", re.I)


def answer_problems(reply: str, facts: str, question: str = "") -> list[str]:
    """What an answer written from FACTS must not do beyond the general checks: point the
    caller at someone the facts don't name, talk about its input instead of answering, name
    another claim's type, month or status, or agree with the caller's own day or duration.
    "Not in April" corrects the caller's month."""
    bad = unsourced_referrals(reply, facts, question)
    m = _ANSWER_META.search(reply) or _META.search(reply)
    if m:
        bad.append(f"meta text '{m.group().strip(' .;:')}'")
    t = reply.replace("’", "'")
    negated = {m.group(0).lower() for m in _MONTHS.finditer(t) if _NOT_MONTH.search(t[max(0, m.start() - 24):m.start()])}
    # "I can't promise it will be approved" names no status, any more than "it wasn't approved",
    # and nor does "how long it will take to be settled", which is the caller's question.
    plain = " ".join(x for x in _sentences(t) if not _DISCLAIMED.search(x))
    plain = _STATUS.sub(lambda m: "" if _HYPOTHETICAL.search(plain[max(0, m.start() - 30):m.start()]) else m.group(0),
                        plain)
    bad += [p for p in misattribution(reply, facts)
            if not (p.startswith("month '") and p[7:-1] in {x.split()[-1] for x in negated})
            and not (p.startswith("status '") and p not in misattribution(plain, facts))]
    return bad + caller_figures_affirmed(reply, facts)


# A reply that opens on the draft's follow-on sentence, so its pronoun points at nothing: "Before
# you go, it'll have the status and next steps. Would you like a quick summary...?" (12 of 40
# compose email offers in the first full benchmark run). Only a sentence that follows another in
# the draft counts; "It would cover..." answering "what would it include?" is a real reference.
_DANGLING = re.compile(r"^(?:[^,.?!]{0,30},\s+){0,2}(?:(?:it|they)(?:'ll|'d| will| would| has| have| includes?| covers?)|"
                       r"that(?:'ll| will| would))\b", re.I)


def dangling_opening(reply: str, draft: str) -> list[str]:
    """The draft's question is followed by a sentence that leans on it ("? It'll have the
    status and next steps."), and the reply puts a sentence like that at or before its own
    question, where the pronoun has nothing to refer to."""
    ds, rs = _sentences(draft), _sentences(reply)
    dq = [i for i, x in enumerate(ds) if x.endswith("?")]
    rq = [i for i, x in enumerate(rs) if x.endswith("?")]
    if not dq or not rq or not any(_DANGLING.search(x) for x in ds[dq[0] + 1:]):
        return []
    if any(_DANGLING.search(x) for x in rs[:rq[-1] + 1]):
        return ["dangling opening"]
    return []


def check(reply: str, *, source: str, verified: bool, caller_said: str, last_caller: str = "",
          allow: frozenset[str] = frozenset(), draft: str = "", strict: bool = False) -> list[str]:
    """Every problem with `reply`, or []. `strict` is compose mode: the reply was written freely
    from the draft, so every required element and the question's meaning are checked too, a
    claim type, month or status must come from the source, the caller's own figures may not be
    agreed with, and the length allowance is the draft's, not twice it."""
    problems = (ungrounded(reply, source) + pii_echo(reply) + unsafe_content(reply, source, caller_said)
                + borrowed_content(reply, source, last_caller, allow) + meta_problems(reply, draft)
                + new_content(reply, source, caller_said, last_caller)
                + added_content(reply, source, caller_said, last_caller))
    if strict:
        problems += required_problems(reply, draft) + dangling_opening(reply, draft)
        if last_caller:
            problems += caller_figures_affirmed(reply, source)
        if verified:
            problems += misattribution(reply, source)
    if last_caller:
        # The caller's own number repeated back ("a six-week wait") is not an invented countdown.
        said = {f"duration {v}" for v in _spans(last_caller.replace("’", "'"))}
        problems = [p for p in problems if p not in said]
    if not verified:
        problems += (pre_verification_leaks(reply, caller_said) + unverified_oracle(reply, source, caller_said)
                     + unverified_hints(reply, source, caller_said))
    if len(reply) > max(600, int(len(source) * 2.2)):
        problems.append("too long")
    elif strict and draft and len(reply) > max(420, int(len(draft) * 1.6) + 80):
        problems.append("too long")
    return list(dict.fromkeys(problems))

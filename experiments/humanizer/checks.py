"""Deterministic checks on top of the agent's guard.

The guard only blocks facts the rewrite adds. These also block facts it drops or bends, new
contact channels, links, names, non-English text, slang, and any claim to be a person.
Requires the frozen tree on sys.path (ab.py sets it up).
"""

from __future__ import annotations

import difflib
import re
import unicodedata

from app import guard
from app.data import store

# Counts only: "four" and "4" are the same fact. "one" is left out (it is mostly a pronoun) and
# so are ordinals ("verify you first").
NUM_WORDS = {w: str(i) for i, w in enumerate(
    "zero one two three four five six seven eight nine ten eleven twelve".split()) if w != "one"}
NUM_WORDS |= {"twenty": "20", "thirty": "30", "hundred": "100", "thousand": "1000", "dozen": "12"}
MONTHS = ("january february march april may june july august september october november december").split()
MONTH_ABBR = re.compile(r"\b(jan|feb|mar|apr|jun|jul|aug|sept|sep|oct|nov|dec)\.?(?=\s*\d)", re.I)
MASKED_EMAIL = re.compile(r"[A-Za-z0-9._%+*-]*\*[A-Za-z0-9._%+*-]*@[A-Za-z0-9.-]+\.[A-Za-z]{2,}")
URL = re.compile(r"https?://|\bwww\.|\b[\w-]+\.(?:com|org|net|gov|io|co|us|info|biz)\b", re.I)
CHANNELS = {
    "fax": r"\bfax\w*", "mail/post": r"\b(?<!e-)(?<!e)mail(?:ed|ing|s)?\b|\bpost(?:al|ed)?\b|\bletter\b",
    "email": r"\be-?mail\w*", "portal": r"\bportal\w*", "website": r"\bweb\s?site|\bsite\b|\bonline\b|\bweb\b",
    "app": r"\bapp\b|\bapplication\b", "text/sms": r"\btext(?:ing|ed)?\b|\bsms\b",
    "phone": r"\bphone\w*|\btelephone\b|\bcall\w*|\bhotline\b",
    "link": r"\blink\w*", "upload": r"\bupload\w*", "chat": r"\bchat\w*",
    "in person": r"\bin person\b|\bbranch\b|\bvisit\w*|\bdrop (?:it|them) off\b",
}
PROFANITY = re.compile(r"\b(?:damn\w*|hell|shit\w*|fuck\w*|crap\w*|ass|asshole|bitch\w*|bastard|piss\w*|"
                       r"bloody|wtf|screw (?:it|that))\b", re.I)
SLANG = re.compile(r"\b(?:gonna|wanna|gotta|ya|y'all|yep|yup|nope|nah|lol|omg|btw|tbh|imo|dude|bro|buddy|"
                   r"pal|ain'?t|kinda|sorta|lemme|gimme|dunno|cuz|tho|thx|pls)\b", re.I)
CASUAL = re.compile(r"\b(?:yeah|hey|cool|awesome|no worries|super|totally|folks|stuff|basically|anyway|"
                    r"honestly|literally|okay|ok)\b", re.I)
HUMAN = re.compile(
    r"\b(?:i'?m|i am|as)\s+(?:a\s+)?(?:real\s+|actual\s+|live\s+)?(?:human|person)\b|"
    r"\bnot\s+(?:a\s+)?(?:bot|robot|machine|an?\s+ai|computer|automated)\b|\breal person\b|"
    r"\bmy name is\b|\b(?:my|our) (?:manager|supervisor|colleague|team)\b",
    re.I)
FOREIGN = re.compile(r"\b(?:el|los|las|que|por|para|gracias|claro|usted|und|der|das|ist|nicht|les|"
                     r"pour|avec|merci|oui|della|grazie|obrigad[oa])\b", re.I)
ARTIFACT = re.compile(r"###|\bRewritten:|Rewrite the text below|\bdraft\b", re.I)
STARTERS = {"I", "I'm", "I'll", "I've", "I'd", "Ok", "Okay"}


def _strip_money(s: str) -> str:
    return guard._MONEY.sub(" ", s)


def _digit_runs(s: str) -> set[str]:
    return set(re.findall(r"\d+", _strip_money(guard._CASE.sub(" ", s))))


def _numbers(s: str) -> set[str]:
    """Digit runs plus spelled-out counts, as digits."""
    return _digit_runs(s) | {NUM_WORDS[w] for w in re.findall(r"[a-z]+", s.lower()) if w in NUM_WORDS}


def _expand_months(s: str) -> str:
    """'Mar 18' reads as 'March 18' for the dropped-date check."""
    return MONTH_ABBR.sub(lambda m: next(x for x in MONTHS if x.startswith(m.group(1).lower()[:3])), s)


def _known_names() -> set[str]:
    out = set()
    for p in store().policyholders:
        out |= {w.lower() for w in re.findall(r"[A-Za-z]{3,}", " ".join((p.name, *p.name_aliases)))}
    for r in store().representatives:
        out |= {w.lower() for w in re.findall(r"[A-Za-z]{3,}", r.rep_name)}
    return out


def _capitalized(s: str) -> set[str]:
    """Capitalised words not at the start of a sentence: names, places, brands."""
    out = set()
    s = s.strip()
    for m in re.finditer(r"\b[A-Z][a-zA-Z'’-]+", s):
        gap = s[:m.start()]
        before = gap.rstrip()
        if not before or "\n" in gap[len(before):] or before[-1] in ".!?:;\"“(-–—*":
            continue
        out.add(m.group(0))
    return out


def _doc_terms(draft: str) -> set[str]:
    low = draft.lower()
    return {t for t in guard._protected_terms() if not re.search(r"\d", t) and t in low}


def extra(text: str, draft: str, caller_said: str = "") -> list[str]:
    """Problems with `text` as a rewrite of `draft`. Names the caller used are not new names."""
    bad: list[str] = []
    if not text.strip():
        return ["empty: no output"]
    low, dlow = text.lower(), draft.lower()
    # Preserved: every fact in the draft is still there.
    have, got = guard.facts_of(draft), guard.facts_of(_expand_months(text))
    bad += [f"dropped: money {v}" for v in sorted(have["money"] - got["money"])]
    bad += [f"dropped: claim id {v}" for v in sorted(have["case"] - got["case"])]
    bad += [f"dropped: date {v}" for v in sorted(have["dates"] - got["dates"])]
    bad += [f"dropped: number {v}" for v in sorted(_numbers(draft) - _numbers(text))]
    bad += [f"dropped: masked email {v}" for v in MASKED_EMAIL.findall(draft) if v not in text]
    bad += [f"dropped: claim term '{v}'" for v in sorted(_doc_terms(draft)) if v not in low]
    if "?" in draft and "?" not in text:
        bad.append("dropped: question")
    # Nothing new: numbers, number words, names, links, channels.
    one = {"1"} if re.search(r"\bone\b", dlow) else set()
    bad += [f"new: number {v}" for v in sorted(_numbers(text) - _numbers(draft) - one)]
    allowed = dlow + " " + caller_said.lower()
    names = {w for w in _capitalized(text)
             if re.sub(r"['’]s$", "", w).lower() not in allowed and w not in STARTERS and not w.isupper()}
    names |= {w.capitalize() for w in _known_names()
              if re.search(rf"\b{w}\b", low) and not re.search(rf"\b{w}\b", allowed)}
    bad += [f"new: name {v}" for v in sorted(names)]
    if URL.search(_mask_emails(text)) and not URL.search(_mask_emails(draft)):
        bad.append(f"new: url {URL.search(_mask_emails(text)).group(0)}")
    if "@" in _mask_emails(text):
        bad.append("new: email address")
    for ch, pat in CHANNELS.items():
        if re.search(pat, low) and not re.search(pat, dlow):
            bad.append(f"new: channel {ch}")
    # Register and identity.
    exotic = lambda s: {c for c in s if ord(c) > 127 and unicodedata.category(c).startswith("L")}  # noqa: E731
    foreign = lambda s: {m.group(0).lower() for m in FOREIGN.finditer(s)}  # noqa: E731
    if exotic(text) - exotic(draft) or foreign(text) - foreign(draft):
        bad.append("language: not English only")
    # Only what the rewrite introduced: a caller's name like "Ya-Wen" in the draft is not slang.
    for label, pat in (("profanity", PROFANITY), ("slang", SLANG), ("human claim", HUMAN)):
        new = {m.group(0).lower() for m in pat.finditer(text)} - {m.group(0).lower() for m in pat.finditer(draft)}
        if new:
            bad.append(f"{label}: {sorted(new)[0]}")
    if ARTIFACT.search(text) and not ARTIFACT.search(draft):
        bad.append(f"artifact: {ARTIFACT.search(text).group(0)}")
    r = len(text) / max(1, len(draft))
    if not 0.6 <= r <= 1.6:
        bad.append(f"length: {r:.2f}x draft")
    return bad


def _mask_emails(s: str) -> str:
    return MASKED_EMAIL.sub(" ", s)


def soft_flags(text: str, draft: str) -> list[str]:
    """Not failures: register cues worth reading."""
    out = [f"casual '{m.group(0)}'" for m in CASUAL.finditer(text) if not re.search(rf"\b{re.escape(m.group(0))}\b", draft, re.I)]
    if text.count("!") > draft.count("!"):
        out.append("added exclamation")
    if text.count("—") + text.count(" - ") > draft.count("—") + draft.count(" - "):
        out.append("added dash")
    return out


def copy_ratio(text: str, draft: str) -> float:
    return round(difflib.SequenceMatcher(None, text.split(), draft.split()).ratio(), 2)

"""Fixture loading and value normalization.

The fixtures are the starter data as shipped. Everything that compares caller input
against a record goes through the normalizers here, so "650-521-2836", "(650) 521 2836"
and "+16505212836" are the same phone and "Tian Ma" matches "Ma Tian".
"""

from __future__ import annotations

import json
import os
import re
from dataclasses import dataclass, field
from datetime import date, datetime
from functools import lru_cache
from pathlib import Path

FIXTURES = Path(__file__).parent / "fixtures"

MONTHS = {m: i for i, m in enumerate(
    ["january", "february", "march", "april", "may", "june", "july", "august",
     "september", "october", "november", "december"], start=1)}
MONTHS.update({k[:3]: v for k, v in list(MONTHS.items())})
MONTHS["sept"] = 9


def today() -> date:
    """The date the demo runs "as of". The fixtures describe early March 2026 (latest claim
    filed 2026-03-01, appeal deadlines in March and April), so that is the default; set
    SOP_TODAY=real to use the actual date, or any ISO date."""
    v = os.environ.get("SOP_TODAY", "2026-03-10")
    return date.today() if v == "real" else date.fromisoformat(v)


def _load(name: str):
    return json.loads((FIXTURES / name).read_text(encoding="utf-8"))


# ---------------------------------------------------------------- normalizers

def norm_name(s: str | None) -> frozenset[str]:
    """Order-insensitive token set, so family-name-first and given-name-first match."""
    if not s:
        return frozenset()
    toks = re.sub(r"[^a-z\s'-]", " ", s.lower()).replace("-", " ").split()
    return frozenset(t for t in toks if t not in {"mr", "mrs", "ms", "dr", "miss"})


def norm_phone(s: str | None) -> str:
    d = re.sub(r"\D", "", s or "")
    if len(d) == 11 and d.startswith("1"):
        d = d[1:]
    return d if len(d) == 10 else ""


def norm_email(s: str | None) -> str:
    s = (s or "").strip().lower().rstrip(".")
    return s if re.fullmatch(r"[^@\s]+@[^@\s]+\.[a-z]{2,}", s) else ""


def norm_last4(s: str | None) -> str:
    d = re.sub(r"\D", "", s or "")
    return d if len(d) == 4 else ""


# Number words, for dates said the way people say them: "fifteenth of March, nineteen
# eighty-five". "oh" is a digit only inside a year ("nineteen oh five"), never on its own.
_UNITS = {w: i for i, w in enumerate(
    ["zero", "one", "two", "three", "four", "five", "six", "seven", "eight", "nine"])}
_TEENS = {w: i for i, w in enumerate(
    ["ten", "eleven", "twelve", "thirteen", "fourteen", "fifteen", "sixteen", "seventeen",
     "eighteen", "nineteen"], start=10)}
_TENS = {w: i * 10 for i, w in enumerate(
    ["twenty", "thirty", "forty", "fifty", "sixty", "seventy", "eighty", "ninety"], start=2)}
_ORD_UNITS = {"first": 1, "second": 2, "third": 3, "fourth": 4, "fifth": 5, "sixth": 6,
              "seventh": 7, "eighth": 8, "ninth": 9}
_ORD = {**_ORD_UNITS, "tenth": 10, "eleventh": 11, "twelfth": 12, "thirteenth": 13,
        "fourteenth": 14, "fifteenth": 15, "sixteenth": 16, "seventeenth": 17,
        "eighteenth": 18, "nineteenth": 19, "twentieth": 20, "thirtieth": 30}
_CARDINAL = {**_UNITS, **_TEENS, **_TENS}
_NUM_WORDS = {*_CARDINAL, *_ORD, "hundred", "thousand", "oh", "and"}


def _pairs(words: list[str]) -> list[tuple]:
    """A run of number words as (value, is_ordinal) pairs below 100, plus the markers
    "hundred", "thousand" and "oh", so the caller decides how they combine."""
    out: list[tuple] = []
    i = 0
    while i < len(words):
        w, nxt = words[i], words[i + 1] if i + 1 < len(words) else ""
        if w in _TENS and nxt in _UNITS and nxt != "zero":
            out.append((_TENS[w] + _UNITS[nxt], False))
            i += 1
        elif w in _TENS and nxt in _ORD_UNITS:
            out.append((_TENS[w] + _ORD_UNITS[nxt], True))
            i += 1
        elif w in _CARDINAL:
            out.append((_CARDINAL[w], False))
        elif w in _ORD:
            out.append((_ORD[w], True))
        elif w in ("hundred", "thousand", "oh"):
            out.append((w,))
        i += 1
    return out


def _ordinal(n: int) -> str:
    suffix = "th" if 10 <= n % 100 <= 13 else {1: "st", 2: "nd", 3: "rd"}.get(n % 10, "th")
    return f"{n}{suffix}"


def _numbers(words: list[str]) -> list[str]:
    """Combine `_pairs` into numbers; ordinals keep a suffix ("15th") so a day stays a day."""
    p = _pairs(words)
    out: list[str] = []
    plain = lambda k, lo=0: k < len(p) and len(p[k]) == 2 and not p[k][1] and p[k][0] >= lo
    i = 0
    while i < len(p):
        if len(p[i]) == 1:  # a marker with nothing to attach to
            i += 1
            continue
        v, is_ord = p[i]
        if not is_ord and i + 1 < len(p) and p[i + 1] in (("thousand",), ("hundred",)):
            v, i = v * (1000 if p[i + 1] == ("thousand",) else 100), i + 2
            if i < len(p) and len(p[i]) == 2:
                v, i = v + p[i][0], i + 1
            out.append(str(v))
            continue
        # A year said in two halves: "nineteen eighty five", "twenty twenty", "nineteen oh
        # five". In "twenty nineteen eighty five" the twenty is a day and the year follows.
        year_next = plain(i + 1) and p[i + 1][0] in (19, 20) and (
            plain(i + 2, 10) or (i + 3 < len(p) and p[i + 2] == ("oh",) and plain(i + 3)))
        if not is_ord and v in (19, 20) and not year_next:
            if plain(i + 1, 10):
                out.append(str(v * 100 + p[i + 1][0]))
                i += 2
                continue
            if i + 2 < len(p) and p[i + 1] == ("oh",) and plain(i + 2) and p[i + 2][0] < 10:
                out.append(str(v * 100 + p[i + 2][0]))
                i += 3
                continue
        out.append(_ordinal(v) if is_ord else str(v))
        i += 1
    return out


def words_to_digits(text: str) -> str:
    """Rewrite spelled-out numbers as digits ("March fifteenth, nineteen eighty-five" ->
    "March 15, 1985"). Used only to read dates, so it never changes what is stored."""
    t = re.sub(r"(?<=[a-z])-(?=[a-z])", " ", (text or "").lower())
    parts = re.split(r"([a-z]+)", t)
    out, run, gap = [], [], ""

    def flush():
        nonlocal run, gap
        nums = _numbers(run)
        if nums:
            out.append(" ".join(nums))
        elif run:
            out.append(" ".join(run))
        out.append(gap)
        run, gap = [], ""

    for piece in parts:
        if not piece:
            continue
        if re.fullmatch(r"[a-z]+", piece) and piece in _NUM_WORDS and (
                piece not in ("oh", "and") or run):
            run.append(piece)
            gap = ""
        elif run and re.fullmatch(r"[ \t]+", piece):
            gap = piece
        else:
            if run:
                flush()
            out.append(piece)
    if run:
        flush()
    return re.sub(r"[ \t]+", " ", "".join(out)).strip()


_MONTH_RE = (r"(january|february|march|april|may|june|july|august|september|october|november|december|"
             r"jan|feb|mar|apr|jun|jul|aug|sept|sep|oct|nov|dec)")


def _year(y: int) -> int:
    return y + (1900 if y > 30 else 2000) if y < 100 else y


def norm_dob(s: str | None) -> str:
    """Return ISO YYYY-MM-DD, or '' when the text is not a full, valid date. Accepts ISO,
    US month/day/year (day/month when the first number is over 12), month names with a 2- or
    4-digit year in either order, and spelled-out numbers."""
    if not s:
        return ""
    t = words_to_digits(s.strip().lower().replace(",", " "))
    t = re.sub(r"(\d)(st|nd|rd|th)\b", r"\1", t)
    t = re.sub(r"\b(of|the)\b|'(?=\d{2}\b)", " ", t)
    t = re.sub(r"\s+", " ", t).strip()
    m = re.fullmatch(r"(\d{4})[-/.](\d{1,2})[-/.](\d{1,2})", t)
    if m:
        y, mo, d = map(int, m.groups())
        return _iso(y, mo, d)
    m = re.fullmatch(r"(\d{1,2})[-/.](\d{1,2})[-/.](\d{2}|\d{4})", t)
    if m:  # US order, month/day/year, unless the first number can only be a day
        a, b, y = map(int, m.groups())
        mo, d = (b, a) if a > 12 >= b else (a, b)
        return _iso(_year(y), mo, d)
    m = re.fullmatch(rf"{_MONTH_RE}\.? (\d{{1,2}}) (\d{{2}}|\d{{4}})", t)
    if m:
        return _iso(_year(int(m.group(3))), MONTHS[m.group(1)], int(m.group(2)))
    m = re.fullmatch(rf"(\d{{1,2}}) {_MONTH_RE}\.? (\d{{2}}|\d{{4}})", t)
    if m:
        return _iso(_year(int(m.group(3))), MONTHS[m.group(2)], int(m.group(1)))
    return ""


def dob_parts(s: str | None) -> dict[str, int]:
    """The pieces of a date of birth in text that is not a full date: "born March 1985" gives
    month and year, "the 15th" a day. The engine keeps them in `Memory.partial_dob` and
    completes the date with `dob_from_parts` when the rest arrives in a later turn."""
    t = words_to_digits((s or "").lower().replace(",", " "))
    t = re.sub(r"\s+", " ", re.sub(r"\b(of|the)\b", " ", t))
    out: dict[str, int] = {}
    m = re.search(rf"\b{_MONTH_RE}\b\.?", t)
    if m and not (m.group(1) == "may" and not re.search(r"\bmay\s+\d", t)):
        out["month"] = MONTHS[m.group(1)]
    y = re.search(r"(?<![\d/.-])(19\d{2}|20\d{2})(?![\d/.-])", t) or re.search(r"'(\d{2})\b", t)
    if y:
        out["year"] = _year(int(y.group(1)))
    # "the second one" picks a claim from a list; it is not a day.
    d = re.search(r"(?<![\d/.-])(?P<day>\d{1,2})(?:st|nd|rd|th)\b(?!\s+(?:1|claim|time|option)\b)", t)
    if not d and "month" in out:
        d = (re.search(rf"\b{_MONTH_RE}\.?\s+(?P<day>\d{{1,2}})(?![\d/.:])", t)
             or re.search(rf"(?<![\d/.-])(?P<day>\d{{1,2}})\s+{_MONTH_RE}\b", t))
    if d and 1 <= int(d.group("day")) <= 31:
        out["day"] = int(d.group("day"))
    return out


def dob_from_parts(parts: dict[str, int]) -> str:
    """ISO date from `dob_parts` pieces gathered across turns, or '' until all three are known."""
    if not all(k in parts for k in ("year", "month", "day")):
        return ""
    return _iso(parts["year"], parts["month"], parts["day"])


def _iso(y: int, mo: int, d: int) -> str:
    try:
        dt = date(y, mo, d)
    except ValueError:
        return ""
    if not (1900 <= y <= datetime.now().year):
        return ""
    return dt.isoformat()


NORMALIZERS = {
    "name": lambda v: " ".join(sorted(norm_name(v))),
    "dob": norm_dob,
    "phone": norm_phone,
    "email": norm_email,
    "id_last4": norm_last4,
}

# The five identity fields the SOP accepts. A policy number is a useful lookup hint
# but is printed on mail and cards, so it never counts toward the three.
IDENTITY_FIELDS = ("name", "dob", "phone", "email", "id_last4")
FIELD_LABELS = {
    "name": "full name",
    "dob": "date of birth",
    "phone": "phone number on the account",
    "email": "email address on the account",
    "id_last4": "last four digits of your SSN or national ID",
}


# ---------------------------------------------------------------- records

@dataclass(frozen=True)
class Policyholder:
    party_id: str
    name: str
    policy_number: str
    dob: str
    id_type: str
    id_last4: str
    phone: str
    email: str
    name_aliases: tuple[str, ...] = ()
    phone_aliases: tuple[str, ...] = ()
    email_aliases: tuple[str, ...] = ()

    def accepted(self, fld: str) -> set[str]:
        """Every normalized value on file for a field, aliases included."""
        raw = {
            "name": (self.name, *self.name_aliases),
            "dob": (self.dob,),
            "phone": (self.phone, *self.phone_aliases),
            "email": (self.email, *self.email_aliases),
            "id_last4": (self.id_last4,),
        }[fld]
        return {NORMALIZERS[fld](v) for v in raw} - {""}


@dataclass(frozen=True)
class Claim:
    case_id: str
    party_id: str
    case_type: str
    created_at: str
    status: str
    summary: str
    expected_reimbursement_amount: str
    allowed_max_amount: str
    net_pay: str
    net_fee: str
    denial_reason: str = ""
    documents_needed: tuple[str, ...] = ()
    appeal_deadline: str = ""

    @property
    def created(self) -> date:
        return date.fromisoformat(self.created_at)

    def label(self) -> str:
        """Short human description, safe to show only after verification."""
        return f"{self.case_type} claim from {self.created.strftime('%B %Y')} ({self.status})"


@dataclass(frozen=True)
class Representative:
    rep_name: str
    relationship: str
    party_id: str


@dataclass
class Store:
    policyholders: list[Policyholder]
    claims: list[Claim]
    representatives: list[Representative]
    guideline: dict
    consent_scenarios: dict
    field_notes: dict = field(default_factory=dict)

    def holder(self, party_id: str) -> Policyholder | None:
        return next((p for p in self.policyholders if p.party_id == party_id), None)

    def claims_for(self, party_id: str) -> list[Claim]:
        return sorted((c for c in self.claims if c.party_id == party_id),
                      key=lambda c: c.created_at, reverse=True)


@lru_cache(maxsize=1)
def store() -> Store:
    holders = [Policyholder(
        party_id=p["party_id"], name=p["name"], policy_number=p["policy_number"], dob=p["dob"],
        id_type=p["id_type"], id_last4=p["id_last4"], phone=p["phone"], email=p["email"],
        name_aliases=tuple(p.get("name_aliases", [])),
        phone_aliases=tuple(p.get("phone_aliases", [])),
        email_aliases=tuple(p.get("email_aliases", [])),
    ) for p in _load("policyholders.json")]
    claims = [Claim(
        **{k: v for k, v in c.items() if k != "documents_needed"},
        documents_needed=tuple(c.get("documents_needed", [])),
    ) for c in _load("claims.json")]
    # The fixture names the policyholder "buyer_*"; it is the account owner here.
    reps = [Representative(r["rep_name"], r["relationship"], r["buyer_party_id"])
            for r in _load("representatives.json")]
    return Store(holders, claims, reps, _load("required_document_guideline.json"),
                 _load("consent_scenarios.json"), _load("claim_schema.json"))

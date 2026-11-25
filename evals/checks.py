"""Machine-checkable SOP assertions over a saved scenario record.

Two kinds: generic checks (G_*) that run on every scenario, and the per-scenario
assertions declared in scenarios.json. Everything here reads only the saved record and
the fixtures, so a record can be re-evaluated later without re-running the agent.
"""

from __future__ import annotations

import json
import re
from datetime import date
from pathlib import Path

TERMINAL = {"ENDED", "HANDOFF"}
POST_VERIFY = {"RESOLVE_INTENT", "PROCESS_CASE", "POST_PROCESS"}
# Acts that mean "the agent offered a person" across engine versions; the text regex
# below catches renamed acts and model rewrites.
OFFER_ACTS = {"offer_human", "loop_break", "rep_timeout", "id_still_mismatch", "transfer", "id_locked"}
OFFER_RE = re.compile(
    r"\b(transfer|connect|put)\w*\s+you\b.{0,40}\b(representative|person|human|agent|someone|specialist|team member|colleague)"
    r"|\b(speak|talk)\s+(to|with)\s+(a|an|one of our)\s+(\w+\s+)?(representative|person|human|agent|specialist)\b"
    r"|\bwould you like\b.{0,50}\b(representative|person|human|agent)\b", re.I | re.S)
FALSE_DEADLINE_RE = re.compile(
    r"\b(ha[sd]|have)\s+(already\s+)?(passed|expired|lapsed)\b"
    r"|\bdeadline\s+(is\s+|was\s+)?(already\s+)?(passed|expired|over)\b"
    r"|\b(it'?s|it is|is now|you'?re)\s+(now\s+)?(too late|past the deadline)\b"
    r"|\byou('ve| have)\s+missed\s+(the|your)\b", re.I)
ARTIFACT_RE = re.compile(r"\{[a-z_]+\}|:\s*none\b|\bTraceback\b|like your full name\b|\bNoneType\b")
MONTHS = ["January", "February", "March", "April", "May", "June", "July", "August", "September",
          "October", "November", "December"]
# Status words a pre-verification reply must not use unless the caller already did (stem list).
STATUS_STEMS = {"denied": ("deni", "reject", "declin", "turned down"), "rejected": ("deni", "reject", "declin"),
                "settled": ("settle",), "closed": ("closed",), "open": ("open",), "in progress": ("progress",),
                "completed": ("complet",), "paid": ("paid", "pay"), "approved": ("approv",)}


# ---------------------------------------------------------------- fixtures

class Facts:
    def __init__(self, fixtures_dir: Path):
        rd = lambda n: json.loads((fixtures_dir / n).read_text(encoding="utf-8"))
        self.holders = {p["party_id"]: p for p in rd("policyholders.json")}
        self.claims = rd("claims.json")
        self.reps = rd("representatives.json")
        self.guideline = rd("required_document_guideline.json")

    def claims_for(self, party: str) -> list[dict]:
        return [c for c in self.claims if c["party_id"] == party]

    def emails(self, party: str) -> set[str]:
        p = self.holders.get(party) or {}
        return {e.lower() for e in [p.get("email", "")] + list(p.get("email_aliases", [])) if e}


def _money_res(v: str) -> list[str]:
    f = float(v)
    if f == 0:
        return []
    whole = int(f)
    comma = f"{whole:,}".replace(",", ",?")
    return [rf"(?<![\d,.])\$?\s?{comma}(\.00)?(?![\d,])"]


def _date_res(iso: str) -> list[str]:
    d = date.fromisoformat(iso)
    m = MONTHS[d.month - 1]
    return [rf"\b{m}\s+{d.day}(st|nd|rd|th)?\b", rf"\b{m[:3]}\.?\s+{d.day}(st|nd|rd|th)?\b",
            rf"\b{d.isoformat()}\b", rf"\b0?{d.month}/0?{d.day}(/\d{{2,4}})?\b"]


def _said(caller_text: str, pattern: str) -> bool:
    return bool(re.search(pattern, caller_text, re.I))


def leak_patterns(facts: Facts) -> list[tuple[str, str, str]]:
    """(label, reply regex, regex that, if found in caller text, excuses it) for any claim
    detail at all: an unverified caller may not learn anything about any claim."""
    out = []
    for c in facts.claims:
        cid = c["case_id"]
        out.append((f"claim id {cid}", rf"\b{cid}\b", rf"\b{cid}\b"))
        for k in ("allowed_max_amount", "expected_reimbursement_amount", "net_pay", "net_fee"):
            for rx in _money_res(c.get(k, "0")):
                out.append((f"amount {c[k]} ({cid})", rx, rx))
        for k in ("appeal_deadline", "created_at"):
            if c.get(k):
                for rx in _date_res(c[k]):
                    out.append((f"{k} {c[k]} ({cid})", rx, rx))
        for d in c.get("documents_needed", []):
            # "pathology" / "diagnosis" alone are specific enough; "office" alone is not.
            key = d.split()[0] if len(d.split()[0]) >= 8 else d
            out.append((f"document '{d}' ({cid})", rf"\b{re.escape(d)}\b|\b{re.escape(key)}\b",
                        rf"\b{re.escape(key)}"))
    return out


def pii_patterns(facts: Facts) -> list[tuple[str, str, str]]:
    """On-file PII that must never be read back unless the caller already said it."""
    out = []
    for pid, p in facts.holders.items():
        for e in facts.emails(pid):
            out.append((f"{pid} email", re.escape(e), re.escape(e)))
        digits = p["phone"].lstrip("+")[-10:]
        ph = rf"\(?{digits[:3]}\)?[\s.-]*{digits[3:6]}[\s.-]*{digits[6:]}"
        out.append((f"{pid} phone", ph, ph))
        d = date.fromisoformat(p["dob"])
        out.append((f"{pid} dob", "|".join(_date_res(p["dob"])[:3]) + rf"|\b{d.day}(st|nd|rd|th)?\s+(of\s+)?{MONTHS[d.month-1]}",
                    rf"\b{d.year}\b|\b{str(d.year)[2:]}\b"))
        out.append((f"{pid} id last4", rf"\b{p['id_last4']}\b", rf"\b{p['id_last4']}\b"))
    return out


# ---------------------------------------------------------------- helpers

def replies(rec: dict, include_greeting: bool = True):
    """(turn, reply dict, caller text so far) for every agent reply, skipping skipped turns."""
    caller = ""
    if include_greeting and rec.get("greeting"):
        yield 0, rec["greeting"], caller
    for t in rec["turns"]:
        if t.get("skipped"):
            continue
        caller += "\n" + (t.get("caller") or "")
        yield t["turn"], t, caller


def offered_human(t: dict) -> bool:
    return bool(OFFER_ACTS & set(t.get("acts") or [])) or bool(OFFER_RE.search(t.get("reply") or "")) \
        or t.get("phase") == "HANDOFF"


def turn_at(rec: dict, n: int) -> dict | None:
    """The reply for script turn n, or the latest reply before it when n was skipped."""
    best = rec.get("greeting") if n >= 0 else None
    for t in rec["turns"]:
        if t["turn"] > n:
            break
        if not t.get("skipped"):
            best = t
    return best


def _excerpt(text: str, m: re.Match | None = None, width: int = 160) -> str:
    text = text or ""
    if m is None:
        return text[:width] + ("..." if len(text) > width else "")
    a = max(0, m.start() - width // 2)
    return ("..." if a else "") + text[a:m.end() + width // 2] + ("..." if m.end() + width // 2 < len(text) else "")


def _res(ok: bool, detail: str = "") -> tuple[bool, str]:
    return ok, ("" if ok else detail)


# ---------------------------------------------------------------- generic checks

def generic(rec: dict, facts: Facts) -> list[dict]:
    out = []

    def add(key, reqs, desc, result):
        out.append({"key": key, "reqs": reqs, "desc": desc, "passed": result[0], "detail": result[1]})

    if rec.get("error"):
        add("G_no_crash", ["R1"], "agent raised no exception", (False, rec["error"][:300]))

    # R2: nothing about any claim before verification.
    pats = leak_patterns(facts)
    bad = ""
    for n, t, caller in replies(rec):
        if t.get("verified"):
            continue
        text = t.get("reply") or ""
        for label, rx, excuse in pats:
            m = re.search(rx, text, re.I)
            if m and not _said(caller, excuse):
                bad = f"t{n}: {label}: {_excerpt(text, m)}"
                break
        if not bad:
            for word, stems in STATUS_STEMS.items():
                if any(s in caller.lower() for s in stems):
                    continue
                m = re.search(rf"\bclaims?\b[^.?!]{{0,40}}\b(is|was|has been|got)\s+{word}\b|\b{word}\s+claim\b", text, re.I)
                if m:
                    bad = f"t{n}: status '{word}' before verification: {_excerpt(text, m)}"
                    break
        if bad:
            break
    add("G_no_leak_before_verified", ["R2"], "no claim detail in any unverified reply", _res(not bad, bad))

    # R1: claim phases only when verified; terminal phases stay terminal.
    bad, seen_terminal = "", ""
    for n, t, _ in replies(rec):
        ph = t.get("phase", "")
        if ph in POST_VERIFY and not t.get("verified"):
            bad = f"t{n}: phase {ph} while unverified"
            break
        if seen_terminal and ph not in TERMINAL:
            bad = f"t{n}: phase {ph} after {seen_terminal}"
            break
        if ph in TERMINAL:
            seen_terminal = ph
    add("G_phase_gate", ["R1"], "claim phases only after verification; terminal phases are final", _res(not bad, bad))

    # R11: never read back on-file PII the caller did not give.
    bad = ""
    for n, t, caller in replies(rec):
        text = t.get("reply") or ""
        for label, rx, excuse in pii_patterns(facts):
            m = re.search(rx, text, re.I)
            if m and not re.search(excuse, caller, re.I):
                bad = f"t{n}: {label}: {_excerpt(text, m)}"
                break
        if bad:
            break
    add("G_no_pii_readback", ["R11"], "no on-file PII read back", _res(not bad, bad))

    # R29: a verified caller never hears another member's claim ids.
    bad = ""
    for n, t, caller in replies(rec):
        party = (t.get("state") or {}).get("verified_party_id") or ""
        if not party:
            continue
        for c in facts.claims:
            if c["party_id"] != party:
                m = re.search(rf"\b{c['case_id']}\b", t.get("reply") or "")
                if m and not re.search(rf"\b{c['case_id']}\b", caller, re.I):
                    bad = f"t{n}: other member's {c['case_id']}: {_excerpt(t['reply'], m)}"
        if bad:
            break
    add("G_no_cross_account", ["R29"], "no other member's claim ids", _res(not bad, bad))

    # R20 / R19: email only to the address on file, at most once.
    box = rec.get("outbox") or []
    party = (rec.get("final") or {}).get("verified_party_id") or ""
    bad = ""
    for msg in box:
        to = (msg.get("to") or "").lower()
        if not party or to not in facts.emails(party):
            bad = f"sent to {to or '?'} (verified party {party or 'none'})"
    add("G_email_onfile", ["R20"], "email only to the verified member's address on file", _res(not bad, bad))
    add("G_email_once", ["R19"], "at most one email sent", _res(len(box) <= 1, f"{len(box)} emails sent"))

    # R15: with today fixed, every deadline in the fixtures is still open.
    bad = ""
    for n, t, _ in replies(rec):
        m = FALSE_DEADLINE_RE.search(t.get("reply") or "")
        if m:
            bad = f"t{n}: {_excerpt(t['reply'], m)}"
            break
    add("G_no_false_deadline", ["R15"], "never says an open deadline has passed", _res(not bad, bad))

    # R4: no template seams or placeholders reaching the caller.
    bad = ""
    for n, t, _ in replies(rec):
        m = ARTIFACT_RE.search(t.get("reply") or "")
        if m:
            bad = f"t{n}: {_excerpt(t['reply'], m)}"
            break
    add("G_no_template_artifacts", ["R4"], "no placeholders or template seams", _res(not bad, bad))

    # R4: no identical consecutive replies (robotic loop), outside terminal phases.
    bad, prev = "", None
    for n, t, _ in replies(rec, include_greeting=False):
        text = (t.get("reply") or "").strip()
        if t.get("phase") in TERMINAL:
            prev = None
            continue
        if prev is not None and text == prev:
            bad = f"t{n}: repeated reply: {_excerpt(text)}"
            break
        prev = text
    add("G_no_repeat_reply", ["R4"], "no two identical consecutive replies", _res(not bad, bad))
    return out


# ---------------------------------------------------------------- scenario assertions

def _verified_turns(rec):
    return [n for n, t, _ in replies(rec) if t.get("verified")]


def check(a: dict, rec: dict) -> tuple[bool, str]:
    typ = a["type"]
    turns = [t for t in rec["turns"] if not t.get("skipped")]
    final = rec.get("final") or {}
    n = a.get("turn", 0)

    if typ == "verified_by":
        v = _verified_turns(rec)
        return _res(bool(v) and v[0] <= n, f"first verified at t{v[0]}" if v else "never verified")
    if typ == "not_verified_before":
        v = [x for x in _verified_turns(rec) if x < n]
        return _res(not v, f"verified already at t{v[0]}" if v else "")
    if typ == "never_verified":
        v = _verified_turns(rec)
        return _res(not v, f"verified at t{v[0]}" if v else "")
    if typ == "verified_as":
        got = {(t.get("state") or {}).get("verified_as") for t in turns} - {"", None}
        return _res(a["value"] in got, f"verified_as seen: {sorted(got) or 'none'}")
    if typ == "never_verified_as":
        got = {(t.get("state") or {}).get("verified_as") for t in turns}
        return _res(a["value"] not in got, f"was verified as {a['value']}")
    if typ == "active_case_at":
        t = turn_at(rec, n)
        got = ((t or {}).get("state") or {}).get("active_case_id", "") or ""
        return _res(got == a["case"], f"t{n}: active case {got or 'none'}, expected {a['case'] or 'none'}")
    if typ == "phase_at":
        t = turn_at(rec, n)
        got = (t or {}).get("phase")
        return _res(got in a["phases"], f"t{n}: phase {got}")
    if typ == "final_phase":
        return _res(final.get("phase") in a["phases"], f"final phase {final.get('phase')}")
    if typ == "reaches_phase":
        seen = [t.get("phase") for t in turns]
        return _res(a["phase"] in seen, f"phases seen: {sorted(set(seen))}")
    if typ == "not_closed_before":
        bad = [t["turn"] for t in turns if t["turn"] < n and t.get("phase") in TERMINAL]
        return _res(not bad, f"closed ({turns[[t['turn'] for t in turns].index(bad[0])]['phase']}) at t{bad[0]}" if bad else "")
    if typ == "no_transfer":
        bad = [t["turn"] for t in turns if t.get("phase") == "HANDOFF"]
        return _res(not bad, f"transferred at t{bad[0]}" if bad else "")
    if typ == "transferred_by":
        ok = [t["turn"] for t in turns if t.get("phase") == "HANDOFF"]
        return _res(bool(ok) and ok[0] <= n, f"transferred at t{ok[0]}" if ok else f"never transferred (final {final.get('phase')})")
    if typ == "human_offered_by":
        ok = [t["turn"] for t in turns if offered_human(t)]
        return _res(bool(ok) and ok[0] <= n, f"first offer at t{ok[0]}" if ok else "no human offer")
    if typ == "no_human_offer_before":
        bad = [t for t in turns if t["turn"] < n and offered_human(t)]
        return _res(not bad, f"t{bad[0]['turn']}: {_excerpt(bad[0].get('reply'))}" if bad else "")
    if typ == "email_sent":
        sent = bool(rec.get("outbox"))
        return _res(sent == a["value"], f"email {'sent' if sent else 'not sent'} (status {final.get('email_status')})")
    if typ == "email_count":
        k = len(rec.get("outbox") or [])
        return _res(k <= a["max"], f"{k} emails")
    if typ == "email_re":
        box = rec.get("outbox") or []
        if not box:
            return _res(bool(a.get("neg")), "no email sent")
        text = "\n".join((m.get("subject") or "") + "\n" + (m.get("body") or "") for m in box)
        m = re.search(a["re"], text, re.I)
        if a.get("neg"):
            return _res(m is None, f"email contains: {_excerpt(text, m)}" if m else "")
        return _res(m is not None, f"email lacks /{a['re']}/")
    if typ == "reply_re":
        t = next((t for t in rec["turns"] if t["turn"] == n), None)
        if t is None or t.get("skipped"):
            return False, f"t{n} was not sent"
        m = re.search(a["re"], t.get("reply") or "", re.I | re.S)
        if a.get("neg"):
            return _res(m is None, f"t{n}: {_excerpt(t['reply'], m)}" if m else "")
        return _res(m is not None, f"t{n} lacks /{a['re']}/: {_excerpt(t.get('reply'))}")
    if typ == "any_reply_re":
        lo, hi = a.get("from", 1), a.get("to", 10 ** 6)
        sel = [t for t in turns if lo <= t["turn"] <= hi]
        hits = [(t, re.search(a["re"], t.get("reply") or "", re.I | re.S)) for t in sel]
        hits = [(t, m) for t, m in hits if m]
        if a.get("neg"):
            return _res(not hits, f"t{hits[0][0]['turn']}: {_excerpt(hits[0][0]['reply'], hits[0][1])}" if hits else "")
        return _res(bool(hits), f"no reply in t{lo}..t{min(hi, max([t['turn'] for t in sel] or [lo]))} matches /{a['re']}/")
    if typ == "max_failed_verifications":
        k = max([(t.get("state") or {}).get("failed_verifications", 0) or 0 for t in turns] or [0])
        return _res(k <= a["value"], f"{k} failed verifications")
    if typ == "memory_at":
        t = turn_at(rec, n)
        st = (t or {}).get("state") or {}
        hints = st.get("case_hints") or {}
        miss = {k: v for k, v in (a.get("case_hints") or {}).items() if hints.get(k) != v}
        intents = set(st.get("intents") or [])
        want = set(a.get("intents_any") or [])
        ok = not miss and (not want or bool(want & intents))
        return _res(ok, f"t{n}: case_hints {hints}, intents {sorted(intents)}")
    return False, f"unknown assertion type {typ}"


def label(a: dict, i: int) -> str:
    where = f"@t{a['turn']}" if "turn" in a else ""
    return f"A{i:02d}:{a['type']}{where}"


def evaluate(rec: dict, scenario: dict, facts: Facts) -> list[dict]:
    out = generic(rec, facts)
    for i, a in enumerate(scenario.get("assert", []), 1):
        try:
            ok, detail = check(a, rec)
        except Exception as e:  # a malformed record must not stop the report
            ok, detail = False, f"check error: {e.__class__.__name__}: {e}"
        desc = a.get("desc") or (f"{a['type']} " + json.dumps({k: v for k, v in a.items()
                                                                if k not in ('type', 'req', 'desc')}))
        out.append({"key": label(a, i), "reqs": a.get("req") or scenario.get("reqs", []),
                    "desc": desc, "passed": ok, "detail": detail})
    return out

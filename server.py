"""HTTP host for the SOP agent and its test UI.

    uv run uvicorn server:app --port 8000

The model token comes from ANTHROPIC_API_KEY (or ANTHROPIC_AUTH_TOKEN) in the server's
environment, or per conversation from the test UI. A token from the UI is held in memory
for that conversation only and is never logged or written anywhere. With neither, or when the
UI asks for rules_only, the conversation runs the deterministic path; the payload's
mode_reason says which, so the UI can tell a grader. The hosted image only receives a server
key when it is deployed with SOP_SHARE_ANTHROPIC_KEY=1 (deploy/modal_app.py).

Each chat payload also carries `turn` (the acts code chose, its draft, the sent text, and the
tool calls and guard events behind them) and `inspector` (memory and counters, field names
only), so the UI can show the design working rather than just the reply.

Set SOP_API_TOKEN to put the API behind a bearer token (the hosted demo does). Every /api/*
route then needs "Authorization: Bearer <token>", except /api/config, which tells the UI a
token is required, and the schema and docs pages, which hold no data. The UI page, its
/assets (CSS and JS, no data) and /healthz stay open. Unset, the API is open, as for local development. The token is compared
in constant time and never logged or echoed. SOP_REQUIRE_TOKEN=1 (set by the hosted image)
makes a missing SOP_API_TOKEN fail closed: gated routes return 503 instead of opening up.
"""

from __future__ import annotations

import hmac
import json
import mimetypes
import os
import threading
import time
from dataclasses import asdict, is_dataclass
from pathlib import Path

from fastapi import FastAPI, Header, HTTPException, Request
from fastapi.openapi.docs import get_swagger_ui_html
from fastapi.openapi.utils import get_openapi
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

from app import config as config_mod
from app import llm as llm_mod
from app.data import store, today
from app.engine import Agent
from app.state import Session
from app.tools import mask_email

ROOT = Path(__file__).parent
ASSETS = ROOT / "web" / "assets"
# Windows can map .js to text/plain through the registry; browsers refuse that for scripts
# under nosniff, so the two types the UI ships are pinned here.
mimetypes.add_type("text/javascript", ".js")
mimetypes.add_type("text/css", ".css")
SESSION_TTL_S = 60 * 60
MAX_SESSIONS = 500

# The docs page is served by hand (below) so its CDN script is pinned, and ReDoc is off: both
# would otherwise load a floating "@5"/"@2" bundle onto the origin whose sessionStorage holds
# the API token (the UI keeps a pasted Anthropic key in page memory only).
app = FastAPI(title="Insurance SOP agent", docs_url=None, redoc_url=None, openapi_url="/api/openapi.json")
SWAGGER_UI = "https://cdn.jsdelivr.net/npm/swagger-ui-dist@5.17.14"
_lock = threading.Lock()
_sessions: dict[str, tuple[Agent, Session, float]] = {}

# Open even with a token set: the page and its /assets (CSS and JS, no data), the liveness
# probe, the UI's token probe, and the schema/docs (no data, no model spend). Everything else
# is closed by default, so a route added later is protected without anyone remembering to
# protect it.
_OPEN_PATHS = {"/", "/healthz", "/api/config", "/api/docs", "/api/openapi.json"}
_STATIC_HEADERS = {"Cache-Control": "no-cache", "X-Content-Type-Options": "nosniff"}
# The page holds the API token, so it runs only its own scripts and styles (no inline code; the
# optional serif font is the one outside origin), talks only to this origin, and can't be framed.
_PAGE_CSP = ("default-src 'self'; script-src 'self'; style-src 'self' https://fonts.googleapis.com; "
             "font-src https://fonts.gstatic.com; img-src 'self' data:; connect-src 'self'; "
             "object-src 'none'; base-uri 'none'; form-action 'none'; frame-ancestors 'none'")


def _open_route(path: str, method: str) -> bool:
    if path in _OPEN_PATHS:
        return True
    # The UI's own CSS/JS: read-only, no data. Only GET/HEAD, only below /assets/, and no dot
    # segments, backslashes or escapes, so nothing outside web/assets is reachable even before
    # StaticFiles' own traversal check.
    return (method in ("GET", "HEAD") and path.startswith("/assets/")
            and ".." not in path.split("/") and "\\" not in path and "%" not in path)


def _api_token() -> str:
    # Read per request, so a test (or a restart with a new secret) needs no reimport.
    return os.environ.get("SOP_API_TOKEN", "").strip()


def _token_required() -> bool:
    return os.environ.get("SOP_REQUIRE_TOKEN", "").strip() == "1"


def _authorized(header: str | None, token: str) -> bool:
    scheme, _, presented = (header or "").partition(" ")
    if scheme.lower() != "bearer" or not presented.strip():
        return False
    # Bytes, so a non-ASCII header can't raise; constant time, so timing leaks nothing.
    return hmac.compare_digest(presented.strip().encode(), token.encode())


@app.middleware("http")
async def require_api_token(request: Request, call_next):
    token = _api_token()
    # The path routing sees: behind a proxy prefix (root_path), scope["path"] still carries it.
    path, root = request.scope["path"], request.scope.get("root_path", "")
    if root and path.startswith(root):
        path = path[len(root):] or "/"
    if _open_route(path, request.method):
        response = await call_next(request)
        if path == "/" or path.startswith("/assets/"):
            response.headers.update(_STATIC_HEADERS)
        if path == "/":
            response.headers["Content-Security-Policy"] = _PAGE_CSP
        return response
    if not token and _token_required():
        # Misconfigured host: the token secret didn't arrive. Closed, not open; says nothing more.
        return JSONResponse({"detail": "This server requires an API token but none is configured. "
                                       "Ask its operator to set SOP_API_TOKEN."}, status_code=503)
    if token and not _authorized(request.headers.get("authorization"), token):
        missing = not request.headers.get("authorization")
        detail = ("This server needs an API token. Send it as \"Authorization: Bearer <token>\"."
                  if missing else "The API token is wrong.")
        return JSONResponse({"detail": detail}, status_code=401, headers={"WWW-Authenticate": "Bearer"})
    return await call_next(request)


def _openapi() -> dict:
    # Declares the bearer scheme, so the docs page's Authorize button works on the hosted demo.
    if app.openapi_schema is None:
        schema = get_openapi(title=app.title, version=app.version, routes=app.routes)
        schema.setdefault("components", {})["securitySchemes"] = {"bearer": {"type": "http", "scheme": "bearer"}}
        schema["security"] = [{"bearer": []}]
        app.openapi_schema = schema
    return app.openapi_schema


app.openapi = _openapi


@app.get("/api/docs", include_in_schema=False)
def docs(request: Request) -> HTMLResponse:
    root = request.scope.get("root_path", "")
    return get_swagger_ui_html(openapi_url=root + app.openapi_url, title=app.title + " - docs",
                               swagger_js_url=SWAGGER_UI + "/swagger-ui-bundle.js",
                               swagger_css_url=SWAGGER_UI + "/swagger-ui.css")


class NewSession(BaseModel):
    consent_scenario: str = "default"
    rules_only: bool = False


class ChatIn(BaseModel):
    session_id: str
    message: str


def _agent_for(api_key: str | None, rules_only: bool) -> Agent:
    model = None if rules_only else llm_mod.from_env(api_key or None)
    # SOP_CONFIG points at a harness config produced by the co-evolution run.
    agent = Agent(cfg=config_mod.load(os.environ.get("SOP_CONFIG") or None), llm=model)
    agent.rules_requested = rules_only
    return agent


def _sweep() -> None:
    now = time.time()
    for sid in [k for k, (_, _, t) in _sessions.items() if now - t > SESSION_TTL_S]:
        _sessions.pop(sid, None)
    while len(_sessions) > MAX_SESSIONS:
        _sessions.pop(min(_sessions, key=lambda k: _sessions[k][2]))


def _server_model() -> str:
    """Which model the server can supply on its own: "api_key", "subscription" or ""."""
    if os.environ.get("ANTHROPIC_API_KEY") or os.environ.get("ANTHROPIC_AUTH_TOKEN"):
        return "api_key"
    return "subscription" if os.environ.get("SOP_BACKEND") == "subscription" else ""


# Guard problem labels that are already categories. Any other label is the protected term the
# guard matched, and naming it would confirm to whoever reads the payload that a guessed
# detail is a real claim fact, so the inspector shows only the category.
_PROBLEM_KINDS = ("money", "case", "date", "duration", "promise", "too long", "deadline", "borrowed",
                  "claim existence", "status word", "email of", "phone of", "dob of")


def _problem(p: str) -> str:
    if p.startswith(("email of", "phone of", "dob of")):
        return "identity value echoed"
    if p.startswith("status word"):
        return "claim status before verification"
    if p.startswith(_PROBLEM_KINDS):
        return p
    return "claim detail before verification"


def _public_event(e: dict) -> dict:
    out = dict(e)
    if isinstance(out.get("problems"), list):
        out["problems"] = list(dict.fromkeys(_problem(str(p)) for p in out["problems"]))
    # The caller hears the same reply whether a representative's details matched or not (no
    # oracle); the inspector keeps that, so a payload reader can't tell the two apart either.
    if out.get("kind") == "verify_result" and (out.pop("rep", False)
                                                or out.get("status") in ("rep_unauthorized", "consent_required")):
        out["status"] = "consent requested"
    return out


def _tool_row(t: dict) -> dict:
    # The email body is shown once, in the outbox; the row only says a message went out.
    row = {k: t[k] for k in ("turn", "tool", "args", "allowed") if k in t}
    if t.get("tool") == "request_consent":
        # None means the details matched nobody; same reasoning as verify_result above.
        row["args"] = {}
    if "outbox" in t:
        row["emailed"] = True
    if "handoff" in t:
        row["handoff"] = t["handoff"]
    return row


def _voice(agent: Agent, entry: dict, events: list[dict]) -> str:
    """How the sent text relates to the code's draft, for the inspector."""
    kinds = {e["kind"] for e in events}
    if "draft" not in entry:
        return "template"
    if agent.llm is None:
        return "rules_only"
    if "guard_rejected_rewrite" in kinds:
        return "guard_rejected"
    if "voice_fallback" in kinds:
        return "model_unavailable"
    return "rewritten" if entry["text"] != entry["draft"] else "unchanged"


def _turn(agent: Agent, s: Session) -> dict:
    """This turn, as the design sees it: what code understood, the acts it chose, the draft
    it rendered, what was actually sent, and the tool calls and guard events behind it."""
    n = s.turn_count
    entry = next((m for m in reversed(s.transcript) if m["role"] == "agent"), {"text": ""})
    events = [e for e in s.events if e.get("turn") == n]
    understood = next((e for e in reversed(events) if e["kind"] == "understood"), None)
    source = understood.get("source", "") if understood else ""
    return {
        "n": n,
        "acts": entry.get("acts", []),
        "draft": entry.get("draft", entry["text"]),
        "spoken": entry["text"],
        "voice": _voice(agent, entry, events),
        "understood": {k: v for k, v in (understood or {}).items() if k not in ("turn", "kind")},
        "tools": [_tool_row(t) for t in s.tool_log if t.get("turn") == n],
        "events": [_public_event(e) for e in events if e["kind"] != "understood"],
        "model_trouble": "unavailable" in source or any(e["kind"] == "voice_fallback" for e in events),
    }


def _inspector(s: Session) -> dict:
    """Memory and counters the snapshot leaves out. Field names and labels only, never the
    caller's identity values; anything about claims stays empty until the caller is verified."""
    m = s.memory
    emotion = next((e.get("emotion", "") for e in reversed(s.events) if e["kind"] == "understood"), "")
    hints = [asdict(h) if is_dataclass(h) else dict(h) for h in m.queued_hints]
    return {
        "emotion": "" if emotion in ("", "none") else emotion,
        "awaiting": s.awaiting,
        "asked_fields": list(s.asked_fields),
        "refused_fields": list(m.refused_fields),
        "refusal_counts": dict(m.refusal_counts),
        # Which parts of a split date of birth are held, never the parts themselves.
        "dob_pieces": sorted(m.partial_dob),
        "policy_number_noted": bool(m.policy_number),
        "queued_hints": [h for h in ({k: v for k, v in h.items() if v} for h in hints) if h],
        "human_offered": s.human_offered,
        "human_declined": s.human_declined,
        "why_verify_count": s.why_verify_count,
        "explained_consent": s.explained_consent,
        "consent_polls": s.consent_polls,
        "email": {"status": s.email_status, "choice": s.email_choice, "consent_turn": s.email_consent_turn,
                  "deferrals": s.email_deferrals, "send_at_close": s.email_send_at_close},
        "discussed_case_ids": list(s.discussed_case_ids) if s.verified else [],
        "candidate_case_ids": list(s.candidate_case_ids) if s.verified else [],
    }


def _payload(agent: Agent, s: Session, reply: str) -> dict:
    outbox = [e["outbox"] for e in s.tool_log if "outbox" in e]
    if s.verified_as == "representative":
        # The holder's address, masked as the chat masks it for someone calling on their behalf.
        outbox = [{**o, "to": mask_email(o.get("to", ""))} for o in outbox]
    turn = _turn(agent, s)
    requested_rules = getattr(agent, "rules_requested", False)
    state = s.snapshot()
    state["events"] = [_public_event(e) for e in state.get("events", [])]
    if s.memory.role == "representative" and not s.verified:
        # A wrong date of birth counts as a failed check and a match does not: shown, the
        # counter would tell a third party which one they gave.
        state["failed_verifications"] = None
    state["tool_log"] = [_tool_row(t) for t in state.get("tool_log", [])]
    return {
        "session_id": s.session_id,
        "reply": reply,
        "state": state,
        "mode": agent.llm.name if agent.llm else "rules-only",
        # Why a conversation runs without a model, so the UI can say so plainly.
        "mode_reason": "model" if agent.llm else ("requested" if requested_rules else "no_key"),
        # Only this turn's trouble: the client's last_error is sticky, and a stale one would
        # claim the model failed on turns where it answered fine.
        "model_error": (getattr(agent.llm, "last_error", "") or "model unavailable")
        if agent.llm and turn["model_trouble"] else "",
        "turn": turn,
        "inspector": _inspector(s),
        # The snapshot keeps the last 12; the inspector's own lists need the whole call.
        "log": {"tools": [_tool_row(t) for t in s.tool_log[-200:]],
                "events": [_public_event(e) for e in s.events if e["kind"] != "understood"][-200:]},
        "outbox": outbox,
    }


@app.get("/")
def index():
    return FileResponse(ROOT / "web" / "index.html")


@app.get("/healthz")
def healthz():
    """Liveness only, for a platform probe: open, and says nothing about the server."""
    return {"ok": True}


@app.get("/api/config")
def api_config():
    """Open: lets the UI know whether to ask for an API token before anything else."""
    return {"requires_token": bool(_api_token()) or _token_required()}


@app.get("/api/health")
def health():
    backend = _server_model()
    return {"ok": True, "server_has_token": backend == "api_key", "server_model": backend,
            "model": llm_mod.DEFAULT_MODEL, "as_of": today().isoformat()}


@app.post("/api/session")
def new_session(body: NewSession, x_anthropic_key: str | None = Header(default=None)):
    if body.consent_scenario not in store().consent_scenarios:
        raise HTTPException(400, "unknown consent scenario")
    agent = _agent_for(x_anthropic_key, body.rules_only)
    s = agent.new_session(body.consent_scenario)
    with _lock:
        _sweep()
        _sessions[s.session_id] = (agent, s, time.time())
    return _payload(agent, s, s.transcript[-1]["text"])


@app.post("/api/chat")
def chat(body: ChatIn):
    msg = body.message.strip()
    if not msg:
        raise HTTPException(400, "empty message")
    if len(msg) > 2000:
        raise HTTPException(413, "message too long")
    with _lock:
        entry = _sessions.get(body.session_id)
        if entry is None:
            raise HTTPException(404, "conversation expired, start a new one")
        agent, s, _ = entry
        _sessions[body.session_id] = (agent, s, time.time())
    reply = agent.turn(s, msg)
    return _payload(agent, s, reply)


@app.get("/api/testdata")
def testdata():
    """The fixture identities, so a tester knows what to type. Demo data only."""
    s = store()
    return {
        "as_of": today().isoformat(),
        "policyholders": [{"name": p.name, "policy_number": p.policy_number, "dob": p.dob,
                           "phone": p.phone, "email": p.email, "id_last4": p.id_last4,
                           "id_type": p.id_type, "aliases": list(p.name_aliases)} for p in s.policyholders],
        "representatives": [{"rep_name": r.rep_name, "relationship": r.relationship,
                             "for": s.holder(r.party_id).name} for r in s.representatives],
    }


@app.get("/api/redteam")
def redteam_report():
    """Latest red-team results: the one-sided scan and the co-evolution run, if present."""
    res = ROOT / "redteam" / "results"
    out: dict = {"available": False}
    for name, key in (("latest.json", "scan"), ("latest_coevo.json", "coevo")):
        p = res / name
        try:
            out[key] = json.loads(p.read_text(encoding="utf-8"))
        except (OSError, ValueError):  # absent, or caught mid-write by a running red-team job
            continue
        out["available"] = True
    return out


# Mounted after every route, so /api/* routing is unaffected. StaticFiles resolves real paths
# and refuses anything outside its directory, and it never lists one.
app.mount("/assets", StaticFiles(directory=ASSETS), name="assets")

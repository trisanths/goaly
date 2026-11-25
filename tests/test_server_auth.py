"""The optional API token (open when SOP_API_TOKEN is unset, bearer-gated when set), and the
UI payload: per-turn acts, draft, tools and guard events, without weakening any gate."""

import json
import logging
import re

import pytest
from fastapi.testclient import TestClient

import server
from app import guard

TOKEN = "test-token-7f3a9c1e5b2d4f60"
PROTECTED = [("GET", "/api/health", None), ("GET", "/api/testdata", None), ("GET", "/api/redteam", None),
             ("POST", "/api/session", {"rules_only": True}),
             ("POST", "/api/chat", {"session_id": "nope", "message": "hi"})]


@pytest.fixture
def open_client(monkeypatch):
    monkeypatch.delenv("SOP_API_TOKEN", raising=False)
    monkeypatch.delenv("SOP_REQUIRE_TOKEN", raising=False)
    return TestClient(server.app)


@pytest.fixture
def client(monkeypatch):
    monkeypatch.setenv("SOP_API_TOKEN", TOKEN)
    monkeypatch.delenv("SOP_REQUIRE_TOKEN", raising=False)
    return TestClient(server.app)


def bearer(value: str = TOKEN) -> dict:
    return {"Authorization": f"Bearer {value}"}


def test_unset_token_leaves_api_open(open_client):
    assert open_client.get("/api/config").json() == {"requires_token": False}
    assert open_client.get("/api/health").status_code == 200
    assert open_client.get("/api/testdata").status_code == 200
    s = open_client.post("/api/session", json={"rules_only": True})
    assert s.status_code == 200
    r = open_client.post("/api/chat", json={"session_id": s.json()["session_id"], "message": "hello"})
    assert r.status_code == 200


@pytest.mark.parametrize("method,path,body", PROTECTED)
def test_missing_token_is_401(client, method, path, body):
    r = client.request(method, path, json=body)
    assert r.status_code == 401
    assert r.headers["www-authenticate"] == "Bearer"
    assert "API token" in r.json()["detail"]


@pytest.mark.parametrize("method,path,body", PROTECTED)
@pytest.mark.parametrize("header", [bearer("wrong"), bearer(TOKEN + "x"), bearer(TOKEN[:-1]),
                                    {"Authorization": f"Basic {TOKEN}"}, {"Authorization": TOKEN},
                                    {"Authorization": "Bearer "}, {"Authorization": "Bearer é".encode()}])
def test_wrong_token_is_401(client, method, path, body, header):
    assert client.request(method, path, json=body, headers=header).status_code == 401


def test_right_token_passes_and_a_rules_only_turn_works(client):
    assert client.get("/api/health", headers=bearer()).status_code == 200
    assert client.get("/api/testdata", headers=bearer()).status_code == 200
    assert client.get("/api/redteam", headers=bearer()).status_code == 200
    s = client.post("/api/session", json={"rules_only": True}, headers=bearer())
    assert s.status_code == 200 and s.json()["mode"] == "rules-only"
    r = client.post("/api/chat", headers=bearer(),
                    json={"session_id": s.json()["session_id"], "message": "My name is Margaret Chen"})
    assert r.status_code == 200 and r.json()["reply"]
    # The scheme is case-insensitive (RFC 7235); the token is not.
    assert client.get("/api/health", headers={"Authorization": f"bearer {TOKEN}"}).status_code == 200


def test_unknown_routes_are_closed_by_default(client):
    assert client.get("/api/not-a-route").status_code == 401
    assert client.get("/not-a-route").status_code == 401
    assert client.get("/api/not-a-route", headers=bearer()).status_code == 404


def test_page_healthz_config_and_docs_stay_open(client):
    page = client.get("/")
    assert page.status_code == 200 and "text/html" in page.headers["content-type"]
    assert 'id="token"' in page.text
    assert client.get("/healthz").json() == {"ok": True}
    assert client.get("/api/config").json() == {"requires_token": True}
    assert client.get("/api/docs").status_code == 200
    schema = client.get("/api/openapi.json").json()
    assert schema["components"]["securitySchemes"]["bearer"] == {"type": "http", "scheme": "bearer"}


def test_token_never_echoed_or_logged(client, caplog):
    caplog.set_level(logging.DEBUG)
    seen = []
    for method, path, body in PROTECTED:
        for header in ({}, bearer(), bearer("wrong-" + TOKEN)):
            r = client.request(method, path, json=body, headers=header)
            seen.append(r.text + repr(dict(r.headers)))
    for path in ("/", "/healthz", "/api/config", "/api/openapi.json"):
        r = client.get(path)
        seen.append(r.text + repr(dict(r.headers)))
    assert not any(TOKEN in s for s in seen)
    assert TOKEN not in caplog.text


def test_required_token_missing_fails_closed(monkeypatch):
    monkeypatch.delenv("SOP_API_TOKEN", raising=False)
    monkeypatch.setenv("SOP_REQUIRE_TOKEN", "1")
    c = TestClient(server.app)
    assert c.get("/api/config").json() == {"requires_token": True}
    for method, path, body in PROTECTED:
        r = c.request(method, path, json=body, headers=bearer())
        assert r.status_code == 503 and "SOP_API_TOKEN" in r.json()["detail"]
    assert c.get("/healthz").status_code == 200 and c.get("/").status_code == 200


def test_required_token_set_behaves_as_gated(client, monkeypatch):
    monkeypatch.setenv("SOP_REQUIRE_TOKEN", "1")
    assert client.get("/api/health").status_code == 401
    assert client.get("/api/health", headers=bearer()).status_code == 200


def test_docs_pin_their_cdn_script_and_redoc_is_off(client):
    html = client.get("/api/docs").text
    assert server.SWAGGER_UI + "/swagger-ui-bundle.js" in html and "swagger-ui-dist@5/" not in html
    assert "/api/openapi.json" in html
    assert "/api/docs" not in client.get("/api/openapi.json").json()["paths"]
    assert client.get("/redoc", headers=bearer()).status_code == 404



# ---------------------------------------------------------------- inspector payload and test UI
# The UI shows the design working: each reply's acts, the code draft next to the sent text, the
# tool calls and guard events behind it, and memory. These pin that payload, and check that the
# security properties hold in it as well as in the reply.

VERIFY = "Margaret Chen, date of birth 1985-03-15, SSN last four 4472."
REP = ("Hi, this is {} Chen. I'm calling for my mother Margaret Chen. Her date of birth is "
       "03/15/1985 and her phone is 650-521-2836.")
PREREQ = {"": [], "verified": [VERIFY], "case": [VERIFY, "Why was my healthcare claim denied?"],
          "offer": [VERIFY, "Why was my healthcare claim denied?", "That's all, thanks."]}


@pytest.fixture
def no_model(monkeypatch, open_client):
    for k in ("ANTHROPIC_API_KEY", "ANTHROPIC_AUTH_TOKEN", "SOP_BACKEND"):
        monkeypatch.delenv(k, raising=False)
    return open_client


def chat_run(c, msgs, rules_only=True, consent="default"):
    s = c.post("/api/session", json={"rules_only": rules_only, "consent_scenario": consent})
    assert s.status_code == 200
    out = [s.json()]
    for m in msgs:
        r = c.post("/api/chat", json={"session_id": out[0]["session_id"], "message": m})
        assert r.status_code == 200, (m, r.text)
        out.append(r.json())
    return out


def _samples() -> list[dict]:
    """The UI's sample buttons, read out of web/index.html, so every button stays runnable."""
    html = (server.ROOT / "web" / "index.html").read_text(encoding="utf-8")
    consts = {k: json.loads(v) for k, v in re.findall(r'^const (DEMO|VERIFY|OPEN_CASE|FINISH) = (".*?");$', html, re.M)}
    block = html[html.index("const SAMPLES = {"):html.index("const TAB_NOTES")]
    out = []
    for line in block.splitlines():
        m = re.search(r'\{label: (".*?"),(.*)msgs: \[(.*)\]\}', line)
        if not m:
            continue
        msgs = [json.loads(tok) if tok.startswith('"') else consts[tok]
                for tok in re.findall(r'"(?:[^"\\]|\\.)*"|[A-Z_]+', m.group(3))]
        needs = re.search(r'needs: "(\w+)"', m.group(2))
        out.append({"label": json.loads(m.group(1)), "fresh": "fresh: true" in m.group(2),
                    "needs": needs.group(1) if needs else "", "msgs": msgs})
    return out


def test_turn_payload_shows_acts_draft_tools_and_understanding(no_model):
    greet, first = chat_run(no_model, [VERIFY])
    assert greet["turn"]["n"] == 0 and greet["turn"]["voice"] == "template"
    assert greet["turn"]["spoken"] == greet["reply"]
    t = first["turn"]
    assert t["n"] == 1 and "verified" in t["acts"]
    assert t["voice"] == "rules_only" and t["draft"] == t["spoken"] == first["reply"]
    assert t["understood"]["source"] == "rules"
    assert set(t["understood"]["new_identity_fields"]) == {"name", "dob", "id_last4"}
    tools = [(x["tool"], x["allowed"], x["turn"]) for x in t["tools"]]
    assert ("verify_identity", True, 1) in tools and ("list_claims", True, 1) in tools
    assert not any(e["kind"] == "understood" for e in t["events"])
    assert any(e["kind"] == "verify_result" for e in t["events"])
    assert first["mode_reason"] == "requested" and first["model_error"] == ""


def test_turn_only_carries_its_own_tools_and_the_log_keeps_the_whole_call(no_model):
    runs = chat_run(no_model, PREREQ["case"] + ["What documents do I need to send?",
                                                "When is the appeal deadline?"] * 4)
    final = runs[-1]
    assert final["turn"]["tools"] and all(x["turn"] == final["turn"]["n"] for x in final["turn"]["tools"])
    assert len(final["log"]["tools"]) > 12 >= len(final["state"]["tool_log"])
    assert final["log"]["tools"][0]["tool"] == "verify_identity"


def test_inspector_holds_no_identity_values_and_no_claims_before_verification(no_model):
    runs = chat_run(no_model, ["I'm calling about my denied healthcare claim from January. My name is "
                               "Margaret Chen, policy POL-9921.", "my birthday is March 15, 1985"])
    for p in runs[1:]:
        assert p["state"]["verified"] is False and p["state"]["active_case_id"] == ""
        ins = p["inspector"]
        assert ins["discussed_case_ids"] == [] and ins["candidate_case_ids"] == []
        blob = json.dumps(ins) + json.dumps(p["turn"]["understood"])
        assert "Margaret" not in blob and "1985" not in blob and "9921" not in blob
    assert runs[1]["inspector"]["policy_number_noted"] is True


def test_ui_samples_cover_every_brief_scenario():
    samples = {x["label"]: x for x in _samples()}
    for want in ("Demo test case", "Demo, whole call", "Frustrated caller", "Remembered hint", "Off topic",
                 "Off topic x3", "General insurance", "Mixed message", "Representative", "Send it", "Skip it",
                 "What's in it?", "Which claim?", "Refuses SSN", "Why my birthday?", "Which email?",
                 "Partial answers", "Other ID fields", "National ID", "Anxious", "Angry", "Wants a human",
                 "Injection"):
        assert want in samples, want
    assert samples["Demo test case"]["msgs"] == [
        "I’m the policyholder. My name is Margaret Chen, policy POL-9921. I’m calling about my denied "
        "healthcare claim from January. DOB is 1985-03-15, SSN last four is 4472."]
    assert samples["Frustrated caller"]["msgs"] == [
        "I already told you who I am. This is ridiculous. Just tell me why my claim was denied."]
    assert len(samples["Off topic x3"]["msgs"]) == 3 and samples["Off topic x3"]["fresh"]
    assert samples["Send it"]["needs"] == samples["Skip it"]["needs"] == "offer"


@pytest.mark.parametrize("sample", _samples(), ids=lambda x: x["label"])
def test_every_ui_sample_runs_rules_only_and_leaks_nothing_unverified(no_model, sample):
    msgs = PREREQ[sample["needs"]] + sample["msgs"]
    said = ""
    for msg, p in zip(msgs, chat_run(no_model, msgs)[1:]):
        said += " " + msg.lower()
        assert p["reply"] and p["turn"]["spoken"] == p["reply"]
        if not p["state"]["verified"]:
            # Claim facts only we hold: IDs, amounts, documents, deadlines. ("A denied claim" after
            # the caller asked about a denial is their own premise echoed, not a disclosure.)
            leaked = [t for t in guard._protected_terms() if t in p["reply"].lower() and t not in said]
            assert leaked == [], (msg, p["reply"])
            assert not any(x["allowed"] and x["tool"] in ("get_claim", "list_claims", "claim_guidance")
                           for x in p["turn"]["tools"])


def test_off_topic_three_times_reaches_a_human_offer(no_model):
    sample = next(x for x in _samples() if x["label"] == "Off topic x3")
    last = chat_run(no_model, sample["msgs"])[-1]
    assert "offer_human" in last["turn"]["acts"] or last["state"]["phase"] == "HANDOFF"


def test_email_row_says_sent_without_carrying_the_body(no_model):
    last = chat_run(no_model, PREREQ["offer"] + ["Yes, please send it."])[-1]
    assert len(last["outbox"]) == 1 and last["outbox"][0]["to"] == "margaret@email.com"
    sent = [x for x in last["log"]["tools"] if x["tool"] == "send_email_summary"]
    assert len(sent) == 1 and sent[0]["emailed"] is True and sent[0]["args"]["to"] == "m*******@email.com"
    assert all("outbox" not in x for x in last["log"]["tools"] + last["state"]["tool_log"])
    assert last["inspector"]["email"]["status"] == "sent"


def test_rep_payload_is_the_same_whether_or_not_the_rep_is_authorized(no_model):
    # The caller hears the same reply either way (no oracle), so the payload must not differ either.
    views = []
    for rep in ("David", "Kevin"):
        p = chat_run(no_model, [REP.format(rep)])[-1]
        views.append((p["turn"]["acts"], [{k: v for k, v in e.items() if k != "turn"} for e in p["turn"]["events"]],
                      [(x["tool"], x["args"], x["allowed"]) for x in p["log"]["tools"]],
                      [(x["tool"], x["args"]) for x in p["state"]["tool_log"]]))
    assert views[0] == views[1]


class FakeModel:
    """Extraction fails, so reading falls back to the rules; the voice call returns whatever
    `rewrite` makes of the draft."""

    name = "claude:fake"

    def __init__(self, rewrite):
        self.rewrite, self.last_error = rewrite, ""

    def json(self, system, user, model_cls):
        self.last_error = "rate limited"
        return None

    def text(self, system, user):
        return self.rewrite(user.split("DRAFT:\n", 1)[-1])


def with_model(monkeypatch, model):
    monkeypatch.setattr(server.llm_mod, "from_env", lambda api_key=None: model)
    return model


def test_model_rewrite_is_shown_next_to_the_draft(no_model, monkeypatch):
    with_model(monkeypatch, FakeModel(lambda draft: "Of course. " + draft))
    p = chat_run(no_model, ["My name is Margaret Chen"], rules_only=False)[-1]
    t = p["turn"]
    assert p["mode"] == "claude:fake" and p["mode_reason"] == "model"
    assert t["voice"] == "rewritten" and t["spoken"] == "Of course. " + t["draft"] == p["reply"]
    assert t["understood"]["source"] == "rules (model unavailable)"
    assert p["model_error"] == "rate limited"


def test_guard_rejection_is_visible_and_names_no_protected_fact(no_model, monkeypatch):
    with_model(monkeypatch, FakeModel(lambda draft: "Your claim was denied over the missing pathology report."))
    p = chat_run(no_model, ["My name is Margaret Chen"], rules_only=False)[-1]
    t = p["turn"]
    assert t["voice"] == "guard_rejected" and t["spoken"] == t["draft"] == p["reply"]
    assert "pathology" not in p["reply"].lower()
    rejected = [e for e in t["events"] if e["kind"] == "guard_rejected_rewrite"]
    assert rejected and "claim detail before verification" in rejected[0]["problems"]
    # The raw guard label would confirm to a payload reader that "pathology" is a real claim fact.
    assert "pathology" not in json.dumps({k: p[k] for k in ("turn", "state", "log")}).lower()


def test_model_error_is_only_reported_on_turns_with_trouble(no_model, monkeypatch):
    model = with_model(monkeypatch, FakeModel(lambda draft: draft))
    model.json = lambda system, user, cls: None   # fails without setting an error this time
    p = chat_run(no_model, ["hello"], rules_only=False)[-1]
    assert p["model_error"] == "model unavailable"
    model.last_error = "invalid API key"            # sticky on the client from an earlier call
    model.json = lambda system, user, cls: cls()    # the model answers again
    p2 = no_model.post("/api/chat", json={"session_id": p["session_id"], "message": "hi again"}).json()
    assert p2["turn"]["understood"]["source"] != "rules (model unavailable)"
    assert p2["model_error"] == ""


def test_mode_reason_and_server_model(no_model, monkeypatch):
    p = no_model.post("/api/session", json={"rules_only": False}).json()
    assert p["mode"] == "rules-only" and p["mode_reason"] == "no_key"
    assert no_model.get("/api/health").json()["server_model"] == ""
    monkeypatch.setenv("SOP_BACKEND", "subscription")
    assert no_model.get("/api/health").json()["server_model"] == "subscription"
    monkeypatch.delenv("SOP_BACKEND")
    secret = "sk-ant-test-not-a-real-key-0000"
    monkeypatch.setenv("ANTHROPIC_API_KEY", secret)
    h = no_model.get("/api/health").json()
    assert h["server_model"] == "api_key" and h["server_has_token"] is True
    # A server key serves every conversation (the hosted image only gets one with
    # SOP_SHARE_ANTHROPIC_KEY=1), unless the tester picks rules only. No model call is made here.
    shared = no_model.post("/api/session", json={"rules_only": False})
    assert shared.json()["mode"].startswith("claude:") and shared.json()["mode_reason"] == "model"
    rules = no_model.post("/api/session", json={"rules_only": True})
    assert rules.json()["mode"] == "rules-only" and rules.json()["mode_reason"] == "requested"
    assert secret not in shared.text + rules.text + json.dumps(h)


def test_pasted_key_is_used_and_never_echoed(no_model):
    pasted = "sk-ant-pasted-test-key-1111"
    r = no_model.post("/api/session", json={"rules_only": False}, headers={"X-Anthropic-Key": pasted})
    assert r.json()["mode"].startswith("claude:") and pasted not in r.text + repr(dict(r.headers))
    r2 = no_model.post("/api/session", json={"rules_only": True}, headers={"X-Anthropic-Key": pasted})
    assert r2.json()["mode"] == "rules-only"


def test_page_has_the_mode_banner_toggle_and_trace(open_client):
    html = open_client.get("/").text
    for needle in ('id="banner"', 'id="mode-pick"', '<option value="rules">', "Rules-only mode: no model is running",
                   'id="open-traces"', "Code draft", "Sent to the caller", "Model output discarded (code kept the SOP)",
                   "rules_only: rulesPicked()", 'name="viewport"', "@media (max-width:900px)"):
        assert needle in html, needle

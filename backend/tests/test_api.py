"""Endpoint tests for the FastAPI app (TestClient, temp SQLite, offline)."""

import sqlite3

import httpx
import pytest
import respx
from fastapi.testclient import TestClient

from app import router as router_mod
from app import weather_service as ws
from app.main import app
from app.sms_formatter import GSM7_ALLOWED


@pytest.fixture
def client(tmp_path, monkeypatch):
    monkeypatch.setenv("ZEROBAR_DB", str(tmp_path / "test.db"))
    for var in ("GROQ_API_KEY", "OPENAI_API_KEY",
                "TRACCAR_GATEWAY_URL", "TRACCAR_GATEWAY_TOKEN"):
        monkeypatch.delenv(var, raising=False)
    return TestClient(app)


def post(client, **body):
    return client.post("/api/sms/incoming", json=body)


# --- health ------------------------------------------------------------------

def test_health(client):
    r = client.get("/api/health")
    assert r.status_code == 200
    assert r.json()["status"] == "ok"
    assert r.json()["llm_configured"] is False


# --- ingress: simulator payload ---------------------------------------------

def test_simulator_help_route(client):
    r = post(client, sender="+6281234567890", message="HELP", source="simulator")
    assert r.status_code == 200
    body = r.json()
    assert "WEATHER" in body["reply"]
    t = body["telemetry"]
    assert t["route"] == "help"
    assert t["used_llm"] is False
    assert t["char_count"] == len(body["reply"])
    assert t["segments"] in (1, 2)
    assert t["payload_bytes"] == len(body["reply"].encode("ascii"))
    assert t["bandwidth_saved_bytes"] == 2_400_000 - t["payload_bytes"]


def test_source_is_optional(client):
    assert post(client, sender="123", message="bantuan").status_code == 200


def test_rag_route_without_key_uses_fallback(client):
    r = post(client, sender="1", message="how do I treat a burn?")
    body = r.json()
    assert body["telemetry"]["route"] == "rag"
    assert body["telemetry"]["used_llm"] is False
    assert "20 minutes" in body["reply"]


def test_reply_is_always_sms_safe(client):
    r = post(client, sender="1", message="gempa \U0001f525 **tolong** ")
    reply = r.json()["reply"]
    assert len(reply) <= 300
    assert all(ch in GSM7_ALLOWED for ch in reply)


def test_weather_route_bypasses_llm(client, monkeypatch):
    monkeypatch.setattr(
        router_mod.weather_service, "get_weather",
        lambda city, lang="en", client=None: f"{city}: 30C clear.")
    body = post(client, sender="1", message="cuaca Jakarta").json()
    assert body["telemetry"]["route"] == "weather"
    assert body["telemetry"]["used_llm"] is False
    assert body["reply"] == "Jakarta: 30C clear."


@respx.mock
def test_alert_route_reads_bmkg_xml(client):
    respx.get(ws.BMKG_QUAKE_URL).mock(return_value=httpx.Response(200, content=(
        b"<Infogempa><gempa><Magnitude>5.2</Magnitude><Wilayah>Banten</Wilayah>"
        b"<Jam>10:00 WIB</Jam><Potensi>Tidak berpotensi tsunami</Potensi>"
        b"</gempa></Infogempa>")))
    body = post(client, sender="1", message="PERINGATAN").json()
    assert body["telemetry"]["route"] == "alert"
    assert "Banten" in body["reply"]


# --- ingress: Android SMS Gateway webhook ------------------------------------

def test_android_gateway_webhook_payload(client):
    r = client.post("/api/sms/incoming", json={
        "deviceId": "dev1", "event": "sms:received", "id": "evt1",
        "payload": {"messageId": "m1", "message": "HELP",
                    "phoneNumber": "+6281200000000",
                    "receivedAt": "2026-11-26T10:00:00Z"}})
    assert r.status_code == 200
    assert r.json()["telemetry"]["route"] == "help"
    logged = client.get("/api/logs").json()[0]
    assert logged["source"] == "android_gateway"


def test_android_payload_with_sender_key(client):
    r = client.post("/api/sms/incoming", json={
        "event": "sms:received",
        "payload": {"message": "BANTUAN", "sender": "6505551212"}})
    assert r.status_code == 200


def test_flat_from_body_payload(client):
    r = client.post("/api/sms/incoming", json={"from": "555", "body": "help"})
    assert r.status_code == 200


# --- validation ----------------------------------------------------------------

@pytest.mark.parametrize("payload", [
    {},
    {"sender": "1"},
    {"message": "HELP"},
    {"sender": "1", "message": "   "},
    {"sender": "", "message": "HELP"},
    {"sender": "1", "message": "x" * 1001},
    {"event": "sms:received", "payload": {"message": "HELP"}},
])
def test_invalid_payload_is_422(client, payload):
    assert client.post("/api/sms/incoming", json=payload).status_code == 422


def test_non_json_body_is_422(client):
    r = client.post("/api/sms/incoming", content=b"not json",
                    headers={"content-type": "application/json"})
    assert r.status_code == 422


# --- logging -------------------------------------------------------------------

def test_every_transaction_is_logged(client, tmp_path):
    post(client, sender="+6281234567890", message="HELP")
    post(client, sender="+6281234567890", message="how to treat a burn")
    rows = sqlite3.connect(tmp_path / "test.db").execute(
        "SELECT route_type, latency_ms, char_count, segment_count, byte_size "
        "FROM message_log ORDER BY id").fetchall()
    assert [r[0] for r in rows] == ["help", "rag"]
    for _, latency, chars, segs, size in rows:
        assert latency >= 0 and chars > 0 and segs >= 1 and size >= chars


def test_logs_newest_first_capped_at_50_and_sender_masked(client):
    for i in range(55):
        post(client, sender="+6281234567890", message=f"help {i}")
    logs = client.get("/api/logs").json()
    assert len(logs) == 50
    assert logs[0]["id"] > logs[-1]["id"]
    assert logs[0]["sender"].endswith("890")
    assert "628123" not in logs[0]["sender"]
    assert set(logs[0]) >= {"route_type", "latency_ms", "char_count",
                            "segment_count", "byte_size"}


def test_invalid_requests_are_not_logged(client):
    client.post("/api/sms/incoming", json={"sender": "1"})
    assert client.get("/api/logs").json() == []


# --- CORS ----------------------------------------------------------------------

@pytest.mark.parametrize("origin, allowed", [
    ("http://localhost:5173", True),
    ("https://zerobar-demo.vercel.app", True),
    ("https://evil.example.com", False),
])
def test_cors(client, origin, allowed):
    r = client.options("/api/sms/incoming", headers={
        "Origin": origin, "Access-Control-Request-Method": "POST"})
    got = r.headers.get("access-control-allow-origin")
    assert (got == origin) is allowed


# --- end-to-end constraint audit -------------------------------------------------

from hypothesis import HealthCheck, given, settings
from hypothesis import strategies as st


@settings(max_examples=60, deadline=None,
          suppress_health_check=[HealthCheck.function_scoped_fixture])
@given(message=st.text(min_size=1, max_size=1000).filter(lambda s: s.strip()))
def test_any_inbound_gives_gsm7_reply_within_300(client, monkeypatch, message):
    # Upstream feeds echo junk back, to prove the formatter guards every route.
    monkeypatch.setattr(router_mod.weather_service, "get_weather",
                        lambda city, lang="en", client=None: city * 50 + " \U0001f600")
    monkeypatch.setattr(router_mod.weather_service, "get_alerts",
                        lambda lang="en", client=None: "**ALERT** \u2014 " * 60)
    r = post(client, sender="1", message=message)
    assert r.status_code == 200
    reply = r.json()["reply"]
    assert len(reply) <= 300
    assert all(ch in GSM7_ALLOWED for ch in reply)


@respx.mock
@pytest.mark.parametrize("message", ["HELP", "BANTUAN", "  help  "])
def test_keyword_routes_never_call_llm_even_with_key(client, monkeypatch, message):
    monkeypatch.setenv("GROQ_API_KEY", "test-key")
    llm = respx.post("https://api.groq.com/openai/v1/chat/completions").mock(
        return_value=httpx.Response(200, json={"choices": [{"message": {"content": "x"}}]}))
    body = post(client, sender="1", message=message).json()
    assert llm.call_count == 0
    assert body["telemetry"]["used_llm"] is False


# --- !zb prefix end to end ---------------------------------------------------------

def test_zb_prefix_through_the_api(client):
    body = post(client, sender="1", message="!zb HELP").json()
    assert body["telemetry"]["route"] == "help"
    assert body["telemetry"]["used_llm"] is False


@respx.mock
def test_zb_weather_falls_back_to_wttr_through_the_api(client, monkeypatch):
    monkeypatch.setattr(ws.time, "sleep", lambda _s: None)
    respx.get(ws.GEOCODE_URL).mock(return_value=httpx.Response(503))
    respx.get(url__startswith="https://wttr.in/").mock(
        return_value=httpx.Response(200, json={
            "current_condition": [{"temp_C": "30", "windspeedKmph": "9",
                                   "weatherDesc": [{"value": "Sunny"}]}],
            "weather": [{"mintempC": "24", "maxtempC": "32",
                         "hourly": [{"chanceofrain": "20"}]}]}))
    body = post(client, sender="1", message="!zb WEATHER Jakarta").json()
    assert body["telemetry"]["route"] == "weather"
    assert body["reply"] == (
        "Jakarta: 30C, sunny. Low 24C High 32C. Rain 20%. Wind 9 km/h.")

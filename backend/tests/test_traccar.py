"""Tests for outbound SMS dispatch through Traccar SMS Gateway (mocked HTTP)."""

import json
import logging

import httpx
import pytest
import respx
from fastapi.testclient import TestClient

from app.main import app

TRACCAR = "http://192.168.1.15:8082"
PHONE = "+6281234567890"

ANDROID_HELP = {
    "event": "sms:received",
    "payload": {"message": "HELP", "phoneNumber": PHONE},
}


@pytest.fixture
def client(tmp_path, monkeypatch):
    monkeypatch.setenv("ZEROBAR_DB", str(tmp_path / "test.db"))
    for var in ("GROQ_API_KEY", "OPENAI_API_KEY",
                "TRACCAR_GATEWAY_URL", "TRACCAR_GATEWAY_TOKEN"):
        monkeypatch.delenv(var, raising=False)
    return TestClient(app)


@pytest.fixture
def traccar_on(monkeypatch):
    monkeypatch.setenv("TRACCAR_GATEWAY_URL", TRACCAR)
    monkeypatch.setenv("TRACCAR_GATEWAY_TOKEN", "secret-token")


@respx.mock
def test_android_sms_is_dispatched_to_traccar(client, traccar_on):
    route = respx.post(TRACCAR).mock(return_value=httpx.Response(200))
    r = client.post("/api/sms/incoming", json=ANDROID_HELP)
    assert r.status_code == 200
    assert route.call_count == 1
    sent = route.calls[0].request
    assert sent.headers["authorization"] == "secret-token"
    assert json.loads(sent.content) == {"to": PHONE, "message": r.json()["reply"]}


@respx.mock
def test_flat_gateway_source_is_dispatched(client, traccar_on):
    route = respx.post(TRACCAR).mock(return_value=httpx.Response(200))
    client.post("/api/sms/incoming",
                json={"sender": PHONE, "message": "BANTUAN", "source": "traccar"})
    assert route.call_count == 1


@respx.mock
def test_simulator_is_never_dispatched(client, traccar_on):
    route = respx.post(TRACCAR).mock(return_value=httpx.Response(200))
    r = client.post("/api/sms/incoming",
                    json={"sender": PHONE, "message": "HELP", "source": "simulator"})
    assert r.status_code == 200
    assert route.call_count == 0


@respx.mock
def test_no_dispatch_when_url_not_set(client):
    route = respx.post(TRACCAR).mock(return_value=httpx.Response(200))
    assert client.post("/api/sms/incoming", json=ANDROID_HELP).status_code == 200
    assert route.call_count == 0


@respx.mock
def test_no_auth_header_when_token_empty(client, monkeypatch):
    monkeypatch.setenv("TRACCAR_GATEWAY_URL", TRACCAR)
    route = respx.post(TRACCAR).mock(return_value=httpx.Response(200))
    client.post("/api/sms/incoming", json=ANDROID_HELP)
    assert "authorization" not in route.calls[0].request.headers


@respx.mock
def test_network_error_does_not_break_response(client, traccar_on, caplog):
    respx.post(TRACCAR).mock(side_effect=httpx.ConnectError("no route"))
    with caplog.at_level(logging.WARNING, logger="zerobar.traccar"):
        r = client.post("/api/sms/incoming", json=ANDROID_HELP)
    assert r.status_code == 200
    assert "WEATHER" in r.json()["reply"]
    assert "ConnectError" in caplog.text
    assert "secret-token" not in caplog.text
    assert PHONE not in caplog.text


@respx.mock
def test_http_error_does_not_break_response(client, traccar_on, caplog):
    respx.post(TRACCAR).mock(return_value=httpx.Response(401))
    with caplog.at_level(logging.WARNING, logger="zerobar.traccar"):
        r = client.post("/api/sms/incoming", json=ANDROID_HELP)
    assert r.status_code == 200
    assert "HTTP 401" in caplog.text


@respx.mock
def test_transaction_is_logged_even_if_dispatch_fails(client, traccar_on):
    respx.post(TRACCAR).mock(side_effect=httpx.ReadTimeout("slow"))
    client.post("/api/sms/incoming", json=ANDROID_HELP)
    logs = client.get("/api/logs").json()
    assert len(logs) == 1 and logs[0]["source"] == "android_gateway"

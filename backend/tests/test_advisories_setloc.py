"""Extreme-temperature and flood advisories, the 300-char cap with alerts on,
and `!zb SETLOC` + argument-less `!zb WEATHER`. Offline (respx + temp SQLite).
"""

import httpx
import pytest
import respx
from fastapi.testclient import TestClient

from app import router
from app import weather_service as ws
from app.location_store import LocationStore, clean_city, hash_sender
from app.main import app
from app.router import Route
from app.sms_formatter import GSM7_ALLOWED, MAX_CHARS, format_sms_reply

HEAT = ws.HEAT_ADVISORY
COLD = ws.COLD_ADVISORY
FLOOD = ws.FLOOD_ADVISORY


def _forecast(temp=28.0, feels=29.0, code=2, precip=None, codes=None):
    body = {
        "current": {"temperature_2m": temp, "apparent_temperature": feels,
                    "weather_code": code, "wind_speed_10m": 10.0},
        "daily": {"temperature_2m_max": [temp + 3], "temperature_2m_min": [temp - 4],
                  "precipitation_probability_max": [40]},
    }
    if precip is not None or codes is not None:
        body["hourly"] = {"precipitation": precip or [0.0] * 6,
                          "weather_code": codes or [2] * 6}
    return body


def _mock(name="Jakarta", **kw):
    respx.get(ws.GEOCODE_URL).mock(return_value=httpx.Response(200, json={
        "results": [{"name": name, "country_code": "ID",
                     "latitude": -6.2, "longitude": 106.8}]}))
    return respx.get(ws.FORECAST_URL).mock(
        return_value=httpx.Response(200, json=_forecast(**kw)))


def _is_gsm7(text):
    return all(ch in GSM7_ALLOWED for ch in text)


# --- advisory text is GSM-7 safe ---------------------------------------------

@pytest.mark.parametrize("text", [
    HEAT, COLD, FLOOD,
    ws.HEAT_ADVISORY_SHORT, ws.COLD_ADVISORY_SHORT, ws.FLOOD_ADVISORY_SHORT,
])
def test_advisory_strings_survive_sanitizer_unchanged(text):
    assert _is_gsm7(text)
    assert format_sms_reply(text)["message"] == text


# --- extreme heat -------------------------------------------------------------

@pytest.mark.parametrize("temp, feels", [(30.0, 33.0), (32.0, 30.0), (36.5, 41.2)])
def test_heat_advisory_thresholds(temp, feels):
    assert ws.temperature_advisory(temp, feels)[0] == HEAT


@respx.mock
def test_heat_advisory_appended_to_weather_reply():
    _mock(temp=34.0, feels=38.0)
    text = ws.get_weather("Jakarta")
    assert text.startswith("Jakarta: 34.0C, partly cloudy.")
    assert text.endswith(HEAT)
    assert COLD not in text


@respx.mock
def test_forecast_requests_feels_like_and_hourly_rain():
    route = _mock()
    ws.get_weather("Jakarta")
    params = route.calls.last.request.url.params
    assert "apparent_temperature" in params["current"]
    assert "temperature_2m" in params["current"]
    assert params["hourly"] == "precipitation,weather_code"
    assert params["forecast_hours"] == "6"


# --- cold alert ---------------------------------------------------------------

@pytest.mark.parametrize("temp, feels", [(14.0, 10.0), (12.0, 13.0), (-3.0, -9.0)])
def test_cold_advisory_thresholds(temp, feels):
    assert ws.temperature_advisory(temp, feels)[0] == COLD


@respx.mock
def test_cold_advisory_appended_to_weather_reply():
    _mock(name="Oslo", temp=2.0, feels=-3.0, code=3)
    text = ws.get_weather("Oslo")
    assert text.startswith("Oslo: 2.0C, overcast.")
    assert text.endswith(COLD)


@pytest.mark.parametrize("temp, feels", [(25.0, 26.0), (31.9, 32.9), (12.1, 10.1)])
def test_mild_weather_has_no_temperature_advisory(temp, feels):
    assert ws.temperature_advisory(temp, feels) is None


def test_missing_feels_like_uses_air_temperature():
    assert ws.temperature_advisory(33.0, None)[0] == HEAT
    assert ws.temperature_advisory(None, None) is None
    assert ws.temperature_advisory("bad", "data") is None


@respx.mock
def test_normal_reply_has_no_advisory_text():
    _mock(temp=27.0, feels=29.0)
    assert "(!)" not in ws.get_weather("Jakarta")


# --- flood / heavy rain -------------------------------------------------------

def test_flood_risk_on_one_heavy_hour():
    assert ws.flood_risk({"precipitation": [0, 2, 15.0, 1, 0, 0],
                          "weather_code": [2] * 6})


def test_flood_risk_on_sustained_heavy_codes():
    assert ws.flood_risk({"precipitation": [4, 5, 6, 3, 2, 1],
                          "weather_code": [63, 65, 82, 61, 3, 3]})


@pytest.mark.parametrize("code", sorted(ws.HEAVY_RAIN_CODES))
def test_each_heavy_code_counts(code):
    assert ws.flood_risk({"precipitation": [0] * 6,
                          "weather_code": [code, code, 2, 2, 2, 2]})


def test_no_flood_risk_for_light_rain_or_single_storm_hour():
    assert not ws.flood_risk({"precipitation": [1, 3, 14.9, 2, 0, 0],
                              "weather_code": [61, 63, 95, 61, 3, 3]})


def test_flood_window_ignores_hours_after_six():
    hourly = {"precipitation": [0] * 6 + [40.0], "weather_code": [2] * 7}
    assert not ws.flood_risk(hourly)


@pytest.mark.parametrize("hourly", [None, {}, {"precipitation": "x"},
                                    {"precipitation": [None, "?"], "weather_code": [None]}])
def test_flood_risk_tolerates_bad_data(hourly):
    assert ws.flood_risk(hourly) is False


@respx.mock
def test_flood_advisory_appended_to_weather_reply():
    _mock(temp=26.0, feels=28.0, code=65,
          precip=[8.0, 18.5, 22.0, 6.0, 2.0, 1.0], codes=[65, 82, 95, 63, 61, 3])
    text = ws.get_weather("Jakarta")
    assert text.startswith("Jakarta: 26.0C, heavy rain.")
    assert text.endswith(FLOOD)


# --- 300-char GSM-7 cap with alerts active -------------------------------------

@respx.mock
def test_heat_plus_flood_fits_in_300_without_truncation():
    _mock(temp=35.0, feels=40.0, code=95,
          precip=[20.0] * 6, codes=[95] * 6)
    raw = ws.get_weather("Jakarta")
    assert HEAT in raw and FLOOD in raw
    out = format_sms_reply(raw)
    assert out["message"] == raw            # nothing cut by the formatter
    assert out["char_count"] <= MAX_CHARS
    assert out["segment_count"] <= 2
    assert _is_gsm7(out["message"])
    assert "..." not in out["message"]


def test_long_base_keeps_forecast_and_uses_short_advisories():
    base = ws.format_weather("Llanfairpwllgwyngyllgogerychwyrndrobwllllantysiliogogogoch"
                             " Village Centre North", 35.0, "thunderstorm w/ hail",
                             low=28.0, high=39.0, rain=95, wind=48.0)
    # Pad so the full heat advisory no longer fits but the short one does.
    base = (base + " Note." * 40)[:240]
    assert len(base) + 1 + len(HEAT) > MAX_CHARS
    text = ws.compose_with_advisories(
        base, [(HEAT, ws.HEAT_ADVISORY_SHORT), (FLOOD, ws.FLOOD_ADVISORY_SHORT)])
    assert text.startswith(base)            # forecast never cut
    assert len(text) <= MAX_CHARS
    assert ws.HEAT_ADVISORY_SHORT in text and HEAT not in text


def test_replies_survive_formatter_unchanged():
    for msg in (router.NO_DEFAULT_CITY, router.SETLOC_USAGE, router.SETLOC_UNAVAILABLE,
                "Default city set: Jakarta. Send WEATHER for its forecast."):
        assert format_sms_reply(msg)["message"] == msg


def test_advisory_dropped_when_even_short_form_does_not_fit():
    base = "x" * 290
    text = ws.compose_with_advisories(base, [(HEAT, ws.HEAT_ADVISORY_SHORT)])
    assert text == base


@pytest.mark.parametrize("temp, feels, precip, codes", [
    (40.0, 47.0, [30.0] * 6, [99] * 6),
    (-20.0, -31.0, [16.0] * 6, [82] * 6),
])
@respx.mock
def test_any_alert_combo_stays_gsm7_and_under_cap(temp, feels, precip, codes):
    _mock(name="Kota Administrasi Jakarta Pusat", temp=temp, feels=feels,
          code=codes[0], precip=precip, codes=codes)
    raw = ws.get_weather("Jakarta Pusat")
    out = format_sms_reply(raw)
    assert out["char_count"] <= MAX_CHARS
    assert _is_gsm7(out["message"])
    assert out["message"].startswith("Kota Administrasi Jakarta Pusat: ")
    assert "(!)" in out["message"]


# --- location store -----------------------------------------------------------

def test_sender_hash_hides_number_and_normalizes(monkeypatch):
    monkeypatch.delenv("ZEROBAR_HASH_SALT", raising=False)
    h = hash_sender("+62 896-1234-5678")
    assert h == hash_sender("6289612345678")
    assert "896" not in h and len(h) == 64
    monkeypatch.setenv("ZEROBAR_HASH_SALT", "pepper")
    assert hash_sender("6289612345678") != h


def test_store_never_saves_raw_number(tmp_path):
    db = tmp_path / "loc.db"
    store = LocationStore(str(db))
    store.set("+6289612345678", "Jakarta")
    assert store.get("+6289612345678") == "Jakarta"
    assert b"6289612345678" not in db.read_bytes()


def test_store_overwrites_and_isolates_senders(tmp_path):
    store = LocationStore(str(tmp_path / "loc.db"))
    store.set("+111", "Jakarta")
    store.set("+111", "Bandung")
    store.set("+222", "Medan")
    assert store.get("+111") == "Bandung"
    assert store.get("+222") == "Medan"
    assert store.get("+333") is None


@pytest.mark.parametrize("raw, clean", [
    ("  new   york ", "new york"),
    ("Jakarta!!", "Jakarta"),
    ("<script>", "script"),
    ("", ""),
    ("x" * 80, "x" * 50),
])
def test_clean_city(raw, clean):
    assert clean_city(raw) == clean


# --- router: SETLOC + argument-less WEATHER ------------------------------------

@pytest.fixture
def store(tmp_path):
    return LocationStore(str(tmp_path / "loc.db"))


@pytest.fixture
def fake_weather(monkeypatch):
    seen = []

    def fake(city, lang="en", client=None):
        seen.append(city)
        return f"[{city}]"

    monkeypatch.setattr(router.weather_service, "get_weather", fake)
    return seen


@pytest.mark.parametrize("message", ["!zb SETLOC Jakarta", "setloc Jakarta",
                                     "  !ZB  SetLoc   Jakarta "])
def test_setloc_classifies(message):
    d = router.classify(message)
    assert d.route is Route.SETLOC
    assert d.argument == "Jakarta"


def test_setloc_then_bare_weather_uses_saved_city(store, fake_weather):
    route, text = router.route_message("!zb SETLOC Surabaya", sender="+62811",
                                       location_store=store)
    assert route is Route.SETLOC
    assert text == "Default city set: Surabaya. Send WEATHER for its forecast."
    route, text = router.route_message("!zb WEATHER", sender="+62811",
                                       location_store=store)
    assert (route, text) == (Route.WEATHER, "[Surabaya]")
    assert fake_weather == ["Surabaya"]


def test_bare_weather_without_saved_city_gives_hint(store, fake_weather):
    route, text = router.route_message("!zb WEATHER", sender="+62811",
                                       location_store=store)
    assert route is Route.WEATHER
    assert text == router.NO_DEFAULT_CITY
    assert "SETLOC" in text
    assert fake_weather == []               # no network call


def test_explicit_city_still_wins_over_saved_city(store, fake_weather):
    router.route_message("SETLOC Surabaya", sender="+62811", location_store=store)
    assert router.route_message("!zb WEATHER Jakarta", sender="+62811",
                                location_store=store) == (Route.WEATHER, "[Jakarta]")


def test_saved_city_is_per_sender(store, fake_weather):
    router.route_message("SETLOC Surabaya", sender="+111", location_store=store)
    _, text = router.route_message("WEATHER", sender="+222", location_store=store)
    assert text == router.NO_DEFAULT_CITY


def test_setloc_without_city_shows_usage(store):
    assert router.route_message("!zb SETLOC", sender="+1", location_store=store) == (
        Route.SETLOC, router.SETLOC_USAGE)
    assert router.route_message("SETLOC ???", sender="+1", location_store=store) == (
        Route.SETLOC, router.SETLOC_USAGE)


def test_setloc_without_store_is_graceful():
    route, text = router.route_message("SETLOC Jakarta")
    assert (route, text) == (Route.SETLOC, router.SETLOC_UNAVAILABLE)


def test_bare_weather_without_store_keeps_old_usage(monkeypatch):
    # Old behavior: no sender/store -> weather_service gets '' -> usage reply.
    assert router.route_message("WEATHER") == (Route.WEATHER, ws.USAGE)


def test_broken_store_falls_back_to_hint(fake_weather):
    class Broken:
        def get(self, sender):
            raise RuntimeError("db locked")

    _, text = router.route_message("WEATHER", sender="+1", location_store=Broken())
    assert text == router.NO_DEFAULT_CITY


def test_setloc_never_calls_rag(store):
    called = []
    router.route_message("SETLOC Jakarta", sender="+1", location_store=store,
                         rag_answer=lambda q: called.append(q) or "x")
    assert called == []


@pytest.mark.parametrize("msg", [router.NO_DEFAULT_CITY, router.SETLOC_USAGE,
                                 router.SETLOC_UNAVAILABLE])
def test_setloc_replies_are_gsm7(msg):
    assert _is_gsm7(msg) and len(msg) <= MAX_CHARS


# --- end to end through the API -------------------------------------------------

@pytest.fixture
def client(tmp_path, monkeypatch):
    monkeypatch.setenv("ZEROBAR_DB", str(tmp_path / "api.db"))
    for var in ("GROQ_API_KEY", "OPENAI_API_KEY",
                "TRACCAR_GATEWAY_URL", "TRACCAR_GATEWAY_TOKEN"):
        monkeypatch.delenv(var, raising=False)
    return TestClient(app)


@respx.mock
def test_api_setloc_then_bare_weather(client):
    _mock(name="Jakarta", temp=34.0, feels=39.0)
    body = {"sender": "+6289612345678", "source": "simulator"}
    r = client.post("/api/sms/incoming", json={**body, "message": "!zb SETLOC Jakarta"})
    assert r.json()["telemetry"]["route"] == "setloc"
    assert "Jakarta" in r.json()["reply"]

    r = client.post("/api/sms/incoming", json={**body, "message": "!zb WEATHER"})
    reply = r.json()["reply"]
    assert r.json()["telemetry"]["route"] == "weather"
    assert reply.startswith("Jakarta: 34.0C")
    assert reply.endswith(HEAT)
    assert r.json()["telemetry"]["char_count"] <= MAX_CHARS


def test_api_bare_weather_hint_for_new_sender(client):
    r = client.post("/api/sms/incoming", json={
        "sender": "+6280000000001", "source": "simulator", "message": "WEATHER"})
    assert r.json()["reply"] == router.NO_DEFAULT_CITY

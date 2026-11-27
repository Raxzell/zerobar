"""Tests for weather_service with mocked HTTP (offline, deterministic).

Covers geocoding, forecast formatting, city-not-found, and graceful failure
on upstream errors (requirements 3.1, 3.3, 3.4).
"""

import logging

import httpx
import pytest
import respx

from app import weather_service as ws


@respx.mock
def test_get_weather_formats_forecast_en():
    respx.get(ws.GEOCODE_URL).mock(
        return_value=httpx.Response(200, json={
            "results": [{
                "name": "Jakarta", "country_code": "ID",
                "latitude": -6.21, "longitude": 106.85,
            }]
        })
    )
    respx.get(ws.FORECAST_URL).mock(
        return_value=httpx.Response(200, json={
            "current": {
                "temperature_2m": 31.0, "weather_code": 2,
                "wind_speed_10m": 12.0,
            },
            "daily": {
                "temperature_2m_max": [33.0], "temperature_2m_min": [25.0],
                "precipitation_probability_max": [40],
            },
        })
    )
    text = ws.get_weather("Jakarta", lang="en")
    assert "Jakarta" in text
    assert "31" in text
    assert "partly cloudy" in text
    assert "40%" in text


@respx.mock
def test_cuaca_keyword_still_gets_english_reply():
    respx.get(ws.GEOCODE_URL).mock(
        return_value=httpx.Response(200, json={
            "results": [{
                "name": "Bandung", "country_code": "ID",
                "latitude": -6.9, "longitude": 107.6,
            }]
        })
    )
    respx.get(ws.FORECAST_URL).mock(
        return_value=httpx.Response(200, json={
            "current": {"temperature_2m": 24.0, "weather_code": 61,
                        "wind_speed_10m": 8.0},
            "daily": {"temperature_2m_max": [27.0],
                      "temperature_2m_min": [19.0],
                      "precipitation_probability_max": [70]},
        })
    )
    text = ws.get_weather("Bandung", lang="id")
    assert text == ("Bandung: 24.0C, light rain. Low 19.0C High 27.0C. "
                    "Rain 70%. Wind 8.0 km/h.")


@respx.mock
def test_get_weather_city_not_found():
    respx.get(ws.GEOCODE_URL).mock(
        return_value=httpx.Response(200, json={"results": []})
    )
    text = ws.get_weather("Zzxnowhere", lang="en")
    assert "not found" in text.lower()


@respx.mock
def test_get_weather_upstream_failure_is_graceful():
    respx.get(ws.GEOCODE_URL).mock(
        return_value=httpx.Response(200, json={
            "results": [{"name": "Oslo", "country_code": "NO",
                         "latitude": 59.9, "longitude": 10.75}]
        })
    )
    respx.get(ws.FORECAST_URL).mock(return_value=httpx.Response(500))
    respx.get(url__startswith="https://wttr.in/").mock(
        return_value=httpx.Response(503))
    text = ws.get_weather("Oslo", lang="en")
    assert text == "Weather data unavailable right now."


def test_get_weather_empty_city_returns_usage():
    assert ws.get_weather("", lang="en") == "Usage: WEATHER <city>"
    assert ws.get_weather("", lang="id") == "Usage: WEATHER <city>"


@respx.mock
def test_geocode_network_error_returns_none():
    respx.get(ws.GEOCODE_URL).mock(side_effect=httpx.ConnectError("boom"))
    assert ws.geocode_city("Jakarta") is None


@respx.mock
def test_get_alerts_formats_quake():
    respx.get(ws.BMKG_QUAKE_URL).mock(
        return_value=httpx.Response(200, content=(
            b"<Infogempa><gempa><Magnitude>5.2</Magnitude>"
            b"<Wilayah>Banten</Wilayah><Jam>10:00 WIB</Jam>"
            b"<Potensi>Tidak berpotensi tsunami</Potensi></gempa></Infogempa>"
        ))
    )
    text = ws.get_alerts(lang="id")
    assert text == "Quake M5.2, Banten. No tsunami threat. (10:00 WIB)"


@respx.mock
def test_get_alerts_translates_real_bmkg_fields():
    respx.get(ws.BMKG_QUAKE_URL).mock(return_value=httpx.Response(200, content=(
        b"<Infogempa><gempa><Jam>14:05:12 WIB</Jam><Magnitude>5.6</Magnitude>"
        b"<Kedalaman>10 km</Kedalaman><Wilayah>25 km BaratDaya KAB-LEBAK-BANTEN</Wilayah>"
        b"<Potensi>Gempa ini dirasakan untuk diteruskan pada masyarakat</Potensi>"
        b"</gempa></Infogempa>")))
    assert ws.get_alerts() == (
        "Quake M5.6, depth 10 km, 25 km SW of KAB-LEBAK-BANTEN. "
        "Felt by residents. (14:05:12 WIB)")


@respx.mock
def test_get_alerts_tsunami_warning_in_english():
    respx.get(ws.BMKG_QUAKE_URL).mock(return_value=httpx.Response(200, content=(
        b"<Infogempa><gempa><Magnitude>7.1</Magnitude>"
        b"<Wilayah>120 km Tenggara MALUKU</Wilayah>"
        b"<Potensi>Berpotensi tsunami</Potensi></gempa></Infogempa>")))
    text = ws.get_alerts()
    assert text == "Quake M7.1, 120 km SE of MALUKU. Tsunami possible."


@respx.mock
def test_get_alerts_unknown_potential_is_dropped():
    respx.get(ws.BMKG_QUAKE_URL).mock(return_value=httpx.Response(200, content=(
        b"<Infogempa><gempa><Magnitude>4.0</Magnitude><Wilayah>Laut Banda</Wilayah>"
        b"<Potensi>Keterangan lain</Potensi></gempa></Infogempa>")))
    assert ws.get_alerts() == "Quake M4.0, Laut Banda."


@respx.mock
def test_get_alerts_empty_feed():
    respx.get(ws.BMKG_QUAKE_URL).mock(
        return_value=httpx.Response(200, content=b"<Infogempa></Infogempa>"))
    assert ws.get_alerts() == "No active earthquake alerts."


@respx.mock
def test_user_agent_header_is_sent():
    geo = respx.get(ws.GEOCODE_URL).mock(return_value=httpx.Response(200, json={
        "results": [{"name": "Oslo", "latitude": 59.9, "longitude": 10.7}]}))
    fc = respx.get(ws.FORECAST_URL).mock(return_value=httpx.Response(200, json={
        "current": {}, "daily": {}}))
    bmkg = respx.get(ws.BMKG_QUAKE_URL).mock(
        return_value=httpx.Response(200, content=b"<Infogempa></Infogempa>"))
    ws.get_weather("Oslo")
    ws.get_alerts()
    for route in (geo, fc, bmkg):
        assert route.calls[0].request.headers["user-agent"] == (
            "Mozilla/5.0 (compatible; ZeroBar/1.0)")


@respx.mock
def test_get_alerts_bad_xml_is_graceful():
    respx.get(ws.BMKG_QUAKE_URL).mock(
        return_value=httpx.Response(200, content=b"<not-xml")
    )
    assert "unavailable" in ws.get_alerts(lang="en").lower()


@respx.mock
def test_get_alerts_timeout_is_graceful():
    respx.get(ws.BMKG_QUAKE_URL).mock(side_effect=httpx.ReadTimeout("slow"))
    assert "unavailable" in ws.get_alerts(lang="en").lower()


@respx.mock
def test_get_alerts_failure_is_graceful():
    respx.get(ws.BMKG_QUAKE_URL).mock(return_value=httpx.Response(503))
    text = ws.get_alerts(lang="en")
    assert "unavailable" in text.lower()


# --- timeout and retry -----------------------------------------------------------

GEO_OK = httpx.Response(200, json={"results": [
    {"name": "Jakarta", "country_code": "ID", "latitude": -6.2, "longitude": 106.8}]})
FC_OK = httpx.Response(200, json={
    "current": {"temperature_2m": 30.0, "weather_code": 0, "wind_speed_10m": 5.0},
    "daily": {}})


@pytest.fixture
def no_sleep(monkeypatch):
    calls = []
    monkeypatch.setattr(ws.time, "sleep", calls.append)
    return calls


def test_timeout_is_ten_seconds():
    assert ws._TIMEOUT.read == 10.0 and ws._TIMEOUT.connect == 10.0


@respx.mock
@pytest.mark.parametrize("error", [httpx.ReadTimeout("slow"), httpx.ConnectError("down")])
def test_geocode_retries_once_then_succeeds(no_sleep, error):
    route = respx.get(ws.GEOCODE_URL).mock(side_effect=[error, GEO_OK])
    place = ws.geocode_city("Jakarta")
    assert place is not None and place.name == "Jakarta"
    assert route.call_count == 2
    assert no_sleep == [0.3]


@respx.mock
def test_forecast_retries_once_then_succeeds(no_sleep):
    respx.get(ws.GEOCODE_URL).mock(return_value=GEO_OK)
    fc = respx.get(ws.FORECAST_URL).mock(
        side_effect=[httpx.ConnectTimeout("slow"), FC_OK])
    assert "30.0C" in ws.get_weather("Jakarta")
    assert fc.call_count == 2


@respx.mock
def test_gives_up_after_one_retry(no_sleep):
    route = respx.get(ws.GEOCODE_URL).mock(side_effect=httpx.ConnectError("down"))
    respx.get(url__startswith="https://wttr.in/").mock(
        side_effect=httpx.ConnectError("down"))
    assert ws.get_weather("Jakarta") == "Weather data unavailable right now."
    assert route.call_count == 2


@respx.mock
@pytest.mark.parametrize("status", [429, 500, 502, 503])
def test_429_and_5xx_are_retried_once(no_sleep, status):
    route = respx.get(ws.GEOCODE_URL).mock(
        side_effect=[httpx.Response(status), GEO_OK])
    assert ws.geocode_city("Jakarta").name == "Jakarta"
    assert route.call_count == 2
    assert no_sleep == [0.3]


@respx.mock
@pytest.mark.parametrize("status", [400, 403, 404])
def test_other_http_errors_are_not_retried(no_sleep, status):
    route = respx.get(ws.GEOCODE_URL).mock(return_value=httpx.Response(status))
    assert ws.geocode_city("Jakarta") is None
    assert route.call_count == 1
    assert no_sleep == []


# --- logging -----------------------------------------------------------------------

@respx.mock
def test_status_code_is_logged(no_sleep, caplog):
    respx.get(ws.GEOCODE_URL).mock(return_value=httpx.Response(503, text="busy"))
    respx.get(url__startswith="https://wttr.in/").mock(
        return_value=httpx.Response(503))
    with caplog.at_level(logging.WARNING, logger="zerobar.weather"):
        ws.get_weather("Jakarta")
    assert "Open-Meteo geocoding failed: HTTP 503" in caplog.text
    assert "wttr.in fallback failed: HTTP 503" in caplog.text


@respx.mock
def test_exception_details_are_logged(no_sleep, caplog):
    respx.get(ws.GEOCODE_URL).mock(return_value=GEO_OK)
    respx.get(ws.FORECAST_URL).mock(side_effect=httpx.ReadTimeout("read timed out"))
    respx.get(url__startswith="https://wttr.in/").mock(
        return_value=httpx.Response(500))
    with caplog.at_level(logging.WARNING, logger="zerobar.weather"):
        ws.get_weather("Jakarta")
    assert "Open-Meteo forecast failed: ReadTimeout: read timed out" in caplog.text


# --- wttr.in fallback ----------------------------------------------------------------

WTTR_JAKARTA = {
    "current_condition": [{
        "temp_C": "31", "windspeedKmph": "13",
        "weatherDesc": [{"value": "Partly cloudy"}],
    }],
    "weather": [{
        "mintempC": "25", "maxtempC": "33",
        "hourly": [{"chanceofrain": "10"}, {"chanceofrain": "65"},
                   {"chanceofrain": "40"}],
    }],
}


def mock_wttr_ok():
    return respx.get(url__startswith="https://wttr.in/").mock(
        return_value=httpx.Response(200, json=WTTR_JAKARTA))


@respx.mock
def test_wttr_fallback_when_geocoding_is_down(no_sleep):
    wttr_ok = mock_wttr_ok()
    respx.get(ws.GEOCODE_URL).mock(return_value=httpx.Response(503))
    assert ws.get_weather("jakarta") == (
        "Jakarta: 31C, partly cloudy. Low 25C High 33C. Rain 65%. Wind 13 km/h.")
    sent = wttr_ok.calls[0].request
    assert sent.url.path == "/jakarta"
    assert sent.url.params["format"] == "j1"


@respx.mock
def test_wttr_fallback_when_forecast_is_down(no_sleep):
    wttr_ok = mock_wttr_ok()
    respx.get(ws.GEOCODE_URL).mock(return_value=GEO_OK)
    respx.get(ws.FORECAST_URL).mock(side_effect=httpx.ConnectError("down"))
    assert ws.get_weather("Jakarta").startswith("Jakarta: 31C, partly cloudy.")


@respx.mock
def test_wttr_fallback_on_network_error(no_sleep):
    wttr_ok = mock_wttr_ok()
    respx.get(ws.GEOCODE_URL).mock(side_effect=httpx.ConnectTimeout("slow"))
    assert "Rain 65%" in ws.get_weather("Jakarta")


def test_wttr_not_used_when_open_meteo_works(respx_mock):
    wttr = respx_mock.get(url__startswith="https://wttr.in/").mock(
        return_value=httpx.Response(200, json=WTTR_JAKARTA))
    respx_mock.get(ws.GEOCODE_URL).mock(return_value=GEO_OK)
    respx_mock.get(ws.FORECAST_URL).mock(return_value=FC_OK)
    ws.get_weather("Jakarta")
    assert wttr.call_count == 0


def test_wttr_not_used_for_unknown_city(respx_mock):
    wttr = respx_mock.get(url__startswith="https://wttr.in/").mock(
        return_value=httpx.Response(200, json=WTTR_JAKARTA))
    respx_mock.get(ws.GEOCODE_URL).mock(
        return_value=httpx.Response(200, json={"results": []}))
    assert "not found" in ws.get_weather("Zzxnowhere").lower()
    assert wttr.call_count == 0


@respx.mock
def test_wttr_city_is_url_encoded(no_sleep):
    wttr_ok = mock_wttr_ok()
    respx.get(ws.GEOCODE_URL).mock(return_value=httpx.Response(500))
    ws.get_weather("New York/../admin")
    raw = wttr_ok.calls[0].request.url.raw_path
    assert raw.startswith(b"/New%20York%2F..%2Fadmin")
    assert wttr_ok.calls[0].request.url.host == "wttr.in"


@respx.mock
def test_wttr_bad_json_gives_unavailable(no_sleep):
    respx.get(ws.GEOCODE_URL).mock(return_value=httpx.Response(500))
    respx.get(url__startswith="https://wttr.in/").mock(
        return_value=httpx.Response(200, json={"oops": True}))
    assert ws.get_weather("Jakarta") == "Weather data unavailable right now."


@respx.mock
def test_wttr_missing_fields_are_left_out(no_sleep):
    respx.get(ws.GEOCODE_URL).mock(return_value=httpx.Response(500))
    respx.get(url__startswith="https://wttr.in/").mock(
        return_value=httpx.Response(200, json={"current_condition": [{
            "temp_C": "18", "weatherDesc": [{"value": "Light rain"}]}]}))
    assert ws.get_weather("Oslo") == "Oslo: 18C, light rain."


@respx.mock
def test_wttr_reply_is_gsm7_and_short(no_sleep):
    wttr_ok = mock_wttr_ok()
    from app.sms_formatter import GSM7_ALLOWED, format_sms_reply
    respx.get(ws.GEOCODE_URL).mock(return_value=httpx.Response(500))
    out = format_sms_reply(ws.get_weather("Jakarta"))
    assert out["char_count"] <= 300
    assert all(ch in GSM7_ALLOWED for ch in out["message"])

"""Tests for weather_service with mocked HTTP (offline, deterministic).

Covers geocoding, forecast formatting, city-not-found, and graceful failure
on upstream errors (requirements 3.1, 3.3, 3.4).
"""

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
def test_get_weather_indonesian_labels():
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
    assert "Angin" in text
    assert "Peluang hujan 70%" in text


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
    text = ws.get_weather("Oslo", lang="en")
    assert "unavailable" in text.lower()


def test_get_weather_empty_city_returns_usage():
    assert "WEATHER" in ws.get_weather("", lang="en")
    assert "CUACA" in ws.get_weather("", lang="id")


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
    assert "5.2" in text and "Banten" in text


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

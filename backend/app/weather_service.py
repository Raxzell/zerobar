"""Weather and hazard data for ZeroBar deterministic keyword routes.

Sources:
- Open-Meteo Geocoding API  -> resolve a city name to lat/lon.
- Open-Meteo Forecast API   -> current conditions + today's outlook.
- BMKG                      -> Indonesian earthquake / warning feed.

All network calls are wrapped so an upstream failure yields a short ASCII
message instead of raising. The caller (router) passes the result straight to
the SMS formatter, so plain text is returned here (the formatter still
sanitizes and truncates).
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

import httpx
from defusedxml import ElementTree as DefusedET
from defusedxml.common import DefusedXmlException

GEOCODE_URL = "https://geocoding-api.open-meteo.com/v1/search"
FORECAST_URL = "https://api.open-meteo.com/v1/forecast"
BMKG_QUAKE_URL = "https://data.bmkg.go.id/DataMKG/TEWS/autogempa.xml"

_TIMEOUT = httpx.Timeout(8.0, connect=4.0)

# WMO weather interpretation codes -> short ASCII label.
_WMO_CODES = {
    0: "clear", 1: "mainly clear", 2: "partly cloudy", 3: "overcast",
    45: "fog", 48: "rime fog",
    51: "light drizzle", 53: "drizzle", 55: "heavy drizzle",
    56: "freezing drizzle", 57: "freezing drizzle",
    61: "light rain", 63: "rain", 65: "heavy rain",
    66: "freezing rain", 67: "freezing rain",
    71: "light snow", 73: "snow", 75: "heavy snow", 77: "snow grains",
    80: "light showers", 81: "showers", 82: "violent showers",
    85: "snow showers", 86: "snow showers",
    95: "thunderstorm", 96: "thunderstorm w/ hail", 99: "thunderstorm w/ hail",
}


@dataclass
class GeoPlace:
    name: str
    country: str
    latitude: float
    longitude: float


def _describe_code(code: int | None) -> str:
    if code is None:
        return "n/a"
    return _WMO_CODES.get(int(code), "n/a")


def geocode_city(city: str, client: httpx.Client | None = None) -> GeoPlace | None:
    """Resolve a city name to a place. Returns None if not found or on error."""
    city = (city or "").strip()
    if not city:
        return None
    owns = client is None
    client = client or httpx.Client(timeout=_TIMEOUT)
    try:
        resp = client.get(
            GEOCODE_URL,
            params={"name": city, "count": 1, "language": "en", "format": "json"},
        )
        resp.raise_for_status()
        data: dict[str, Any] = resp.json()
        results = data.get("results") or []
        if not results:
            return None
        top = results[0]
        return GeoPlace(
            name=top.get("name", city),
            country=top.get("country_code", "") or top.get("country", ""),
            latitude=float(top["latitude"]),
            longitude=float(top["longitude"]),
        )
    except (httpx.HTTPError, KeyError, ValueError, TypeError):
        return None
    finally:
        if owns:
            client.close()


def fetch_forecast(place: GeoPlace, client: httpx.Client | None = None) -> dict | None:
    """Fetch current + today forecast for a place. None on error."""
    owns = client is None
    client = client or httpx.Client(timeout=_TIMEOUT)
    try:
        resp = client.get(
            FORECAST_URL,
            params={
                "latitude": place.latitude,
                "longitude": place.longitude,
                "current": "temperature_2m,weather_code,wind_speed_10m",
                "daily": "temperature_2m_max,temperature_2m_min,"
                         "precipitation_probability_max",
                "timezone": "auto",
                "forecast_days": 1,
            },
        )
        resp.raise_for_status()
        return resp.json()
    except (httpx.HTTPError, ValueError, TypeError):
        return None
    finally:
        if owns:
            client.close()


def get_weather(city: str, lang: str = "en",
                client: httpx.Client | None = None) -> str:
    """Return a short plain-text forecast line for a city.

    lang 'id' produces Indonesian labels (for the CUACA command); otherwise
    English (for WEATHER). On any failure returns a short ASCII message.
    """
    if not (city or "").strip():
        return ("Usage: CUACA <kota>" if lang == "id"
                else "Usage: WEATHER <city>")

    owns = client is None
    client = client or httpx.Client(timeout=_TIMEOUT)
    try:
        place = geocode_city(city, client=client)
        if place is None:
            return (f"Kota '{city}' tidak ditemukan." if lang == "id"
                    else f"City '{city}' not found.")

        data = fetch_forecast(place, client=client)
        if data is None:
            return ("Data cuaca tidak tersedia saat ini." if lang == "id"
                    else "Weather data unavailable right now.")

        cur = data.get("current", {}) or {}
        daily = data.get("daily", {}) or {}
        temp = cur.get("temperature_2m")
        code = cur.get("weather_code")
        wind = cur.get("wind_speed_10m")

        def _first(seq):
            return seq[0] if isinstance(seq, list) and seq else None

        tmax = _first(daily.get("temperature_2m_max"))
        tmin = _first(daily.get("temperature_2m_min"))
        pop = _first(daily.get("precipitation_probability_max"))

        label = _describe_code(code)
        name = place.name

        if lang == "id":
            parts = [f"{name}: {temp}C" if temp is not None else f"{name}:"]
            parts.append(f"{label}.")
            if tmin is not None and tmax is not None:
                parts.append(f"Min {tmin}C Max {tmax}C.")
            if pop is not None:
                parts.append(f"Peluang hujan {pop}%.")
            if wind is not None:
                parts.append(f"Angin {wind} km/j.")
            return " ".join(parts)

        parts = [f"{name}: {temp}C" if temp is not None else f"{name}:"]
        parts.append(f"{label}.")
        if tmin is not None and tmax is not None:
            parts.append(f"Low {tmin}C High {tmax}C.")
        if pop is not None:
            parts.append(f"Rain {pop}%.")
        if wind is not None:
            parts.append(f"Wind {wind} km/h.")
        return " ".join(parts)
    finally:
        if owns:
            client.close()


def get_alerts(lang: str = "en", client: httpx.Client | None = None) -> str:
    """Return the latest BMKG earthquake/warning as short plain text.

    On any failure returns a short ASCII message rather than raising.
    """
    owns = client is None
    client = client or httpx.Client(timeout=_TIMEOUT)
    try:
        resp = client.get(BMKG_QUAKE_URL)
        resp.raise_for_status()
        root = DefusedET.fromstring(resp.content)
        node = root.find("gempa")
        if node is None:
            return ("Tidak ada peringatan aktif." if lang == "id"
                    else "No active alerts.")

        def _t(tag: str, default: str = "") -> str:
            return (node.findtext(tag) or default).strip()

        mag = _t("Magnitude", "?")
        region = _t("Wilayah", "?")
        when = _t("Jam")
        potensi = _t("Potensi")
        if lang == "id":
            msg = f"Gempa M{mag} {region}. {potensi}."
        else:
            msg = f"Quake M{mag} near {region}. {potensi}."
        if when:
            msg += f" ({when})"
        return msg
    except (httpx.HTTPError, ValueError, TypeError, KeyError,
            DefusedET.ParseError, DefusedXmlException):
        return ("Data peringatan tidak tersedia." if lang == "id"
                else "Alert data unavailable.")
    finally:
        if owns:
            client.close()

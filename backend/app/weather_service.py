"""Weather and hazard data for ZeroBar deterministic keyword routes.

Sources:
- Open-Meteo Geocoding API  -> resolve a city name to lat/lon.
- Open-Meteo Forecast API   -> current conditions + today's outlook.
- BMKG                      -> Indonesian earthquake feed (autogempa.xml).

All replies are short English plain text. Every network call is wrapped so an
upstream failure yields a short ASCII message instead of raising. The router
passes the result to the SMS formatter, which still sanitizes and truncates.

The ``lang`` parameters are kept for backward compatibility with the
Indonesian keywords (CUACA, PERINGATAN); output is English either way.
"""

from __future__ import annotations

import re
import time
from dataclasses import dataclass
from typing import Any

import httpx
from defusedxml import ElementTree as DefusedET
from defusedxml.common import DefusedXmlException

GEOCODE_URL = "https://geocoding-api.open-meteo.com/v1/search"
FORECAST_URL = "https://api.open-meteo.com/v1/forecast"
BMKG_QUAKE_URL = "https://data.bmkg.go.id/DataMKG/TEWS/autogempa.xml"

USER_AGENT = "ZeroBar-SMS-Gateway/1.0"
_HEADERS = {"User-Agent": USER_AGENT}

_TIMEOUT = httpx.Timeout(10.0)

# One retry after a short pause, for slow cold-start networks on cloud hosts.
_RETRY_BACKOFF_S = 0.3
_RETRYABLE = (httpx.TimeoutException, httpx.ConnectError)

USAGE = "Usage: WEATHER <city>"
NO_ALERTS = "No active earthquake alerts."
ALERTS_UNAVAILABLE = "Alert data unavailable right now."
WEATHER_UNAVAILABLE = "Weather data unavailable right now."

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

# BMKG compass words -> English abbreviations. Compound words come first so
# "BaratDaya" is not split into "Barat" + "Daya".
_BMKG_DIRECTIONS = (
    ("baratdaya", "SW"), ("baratlaut", "NW"), ("timurlaut", "NE"),
    ("tenggara", "SE"), ("barat", "W"), ("timur", "E"),
    ("utara", "N"), ("selatan", "S"),
)


@dataclass
class GeoPlace:
    name: str
    country: str
    latitude: float
    longitude: float


def _new_client() -> httpx.Client:
    return httpx.Client(timeout=_TIMEOUT, headers=_HEADERS)


def _get_with_retry(client: httpx.Client, url: str, **kwargs: Any) -> httpx.Response:
    """GET with a single retry on timeout or connect errors.

    The User-Agent is set per request too, so injected clients send it.
    """
    kwargs.setdefault("headers", _HEADERS)
    try:
        return client.get(url, **kwargs)
    except _RETRYABLE:
        time.sleep(_RETRY_BACKOFF_S)
        return client.get(url, **kwargs)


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
    client = client or _new_client()
    try:
        resp = _get_with_retry(
            client,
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
    client = client or _new_client()
    try:
        resp = _get_with_retry(
            client,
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
    """Return a short English forecast line for a city.

    Example: "Jakarta: 31.0C, partly cloudy. Low 25.0C High 33.0C. Rain 40%.
    Wind 12.0 km/h." On any failure returns a short ASCII message.
    """
    del lang  # Output is English for every keyword.
    city = (city or "").strip()
    if not city:
        return USAGE

    owns = client is None
    client = client or _new_client()
    try:
        place = geocode_city(city, client=client)
        if place is None:
            return f"City '{city}' not found. Try: WEATHER Jakarta"

        data = fetch_forecast(place, client=client)
        if data is None:
            return WEATHER_UNAVAILABLE

        cur = data.get("current", {}) or {}
        daily = data.get("daily", {}) or {}

        def _first(seq):
            return seq[0] if isinstance(seq, list) and seq else None

        temp = cur.get("temperature_2m")
        wind = cur.get("wind_speed_10m")
        tmax = _first(daily.get("temperature_2m_max"))
        tmin = _first(daily.get("temperature_2m_min"))
        pop = _first(daily.get("precipitation_probability_max"))

        head = f"{place.name}: {temp}C," if temp is not None else f"{place.name}:"
        parts = [head, f"{_describe_code(cur.get('weather_code'))}."]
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


def _english_region(region: str) -> str:
    """'25 km BaratDaya KAB-LEBAK' -> '25 km SW of KAB-LEBAK'."""
    text = region.strip()
    for word, abbr in _BMKG_DIRECTIONS:
        pattern = re.compile(rf"\b{word}\b\s*", re.IGNORECASE)
        if pattern.search(text):
            text = pattern.sub(f"{abbr} of ", text, count=1)
            break
    return re.sub(r"\s+", " ", text).strip()


def _english_potential(potensi: str) -> str:
    """Translate BMKG's 'Potensi' field. Unknown phrases are dropped."""
    p = potensi.lower()
    if "tidak berpotensi tsunami" in p:
        return "No tsunami threat."
    if "berpotensi tsunami" in p:
        return "Tsunami possible."
    if "dirasakan" in p:
        return "Felt by residents."
    return ""


def get_alerts(lang: str = "en", client: httpx.Client | None = None) -> str:
    """Return the latest BMKG earthquake as short English text.

    Example: "Quake M5.2, depth 10 km, 25 km SW of KAB-LEBAK. No tsunami
    threat. (10:00 WIB)". On any failure returns a short ASCII message.
    """
    del lang  # Output is English for every keyword.
    owns = client is None
    client = client or _new_client()
    try:
        resp = client.get(BMKG_QUAKE_URL, headers=_HEADERS)
        resp.raise_for_status()
        root = DefusedET.fromstring(resp.content)
        node = root.find("gempa")
        if node is None:
            return NO_ALERTS

        def _t(tag: str) -> str:
            return (node.findtext(tag) or "").strip()

        mag = _t("Magnitude") or "?"
        depth = _t("Kedalaman")
        region = _english_region(_t("Wilayah")) or "unknown area"
        potential = _english_potential(_t("Potensi"))
        when = _t("Jam")

        msg = f"Quake M{mag}"
        if depth:
            msg += f", depth {depth}"
        msg += f", {region}."
        if potential:
            msg += f" {potential}"
        if when:
            msg += f" ({when})"
        return msg
    except (httpx.HTTPError, ValueError, TypeError, KeyError,
            DefusedET.ParseError, DefusedXmlException):
        return ALERTS_UNAVAILABLE
    finally:
        if owns:
            client.close()

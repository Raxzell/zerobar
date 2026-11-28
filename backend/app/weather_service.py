"""Weather and hazard data for ZeroBar deterministic keyword routes.

Sources:
- Open-Meteo Geocoding API  -> resolve a city name to lat/lon.
- Open-Meteo Forecast API   -> current conditions + today's outlook.
- wttr.in (format=j1)       -> fallback when Open-Meteo fails or is non-200.
- BMKG                      -> Indonesian earthquake feed (autogempa.xml).

All replies are short English plain text. Every network call is wrapped so an
upstream failure yields a short ASCII message instead of raising. The router
passes the result to the SMS formatter, which still sanitizes and truncates.
Upstream failures are logged with logger.warning so they show in Render logs.

The ``lang`` parameters are kept for backward compatibility with the
Indonesian keywords (CUACA, PERINGATAN); output is English either way.
"""

from __future__ import annotations

import logging
import re
import string
import time
from dataclasses import dataclass
from typing import Any
from urllib.parse import quote

import httpx
from defusedxml import ElementTree as DefusedET
from defusedxml.common import DefusedXmlException

GEOCODE_URL = "https://geocoding-api.open-meteo.com/v1/search"
FORECAST_URL = "https://api.open-meteo.com/v1/forecast"
WTTR_URL = "https://wttr.in/{city}"
BMKG_QUAKE_URL = "https://data.bmkg.go.id/DataMKG/TEWS/autogempa.xml"

USER_AGENT = "Mozilla/5.0 (compatible; ZeroBar/1.0)"
_HEADERS = {"User-Agent": USER_AGENT}

_TIMEOUT = httpx.Timeout(10.0)

# One retry after a short pause, for slow or busy upstreams on cloud hosts.
_RETRY_BACKOFF_S = 0.3
_RETRYABLE = (httpx.TimeoutException, httpx.ConnectError)

USAGE = "Usage: WEATHER <city>"
NO_ALERTS = "No active earthquake alerts."
ALERTS_UNAVAILABLE = "Alert data unavailable right now."
WEATHER_UNAVAILABLE = "Weather data unavailable right now."

logger = logging.getLogger("zerobar.weather")

# --- Safety advisories --------------------------------------------------------
# "(!)" instead of "[!]": square brackets are GSM-7 escape chars, which the SMS
# formatter strips (product constraint 2). Parentheses are plain GSM-7.
HEAT_ADVISORY = ("(!) Extreme Heat: Stay hydrated, drink plenty of water & "
                 "avoid direct sun.")
COLD_ADVISORY = ("(!) Cold Alert: Wear warm layers & limit prolonged outdoor "
                 "exposure.")
FLOOD_ADVISORY = ("(!) Flood/Heavy Rain Risk: Avoid low-lying areas & monitor "
                  "water levels.")
# Short forms, used only when the full advisory would push the SMS over 300.
HEAT_ADVISORY_SHORT = "(!) Extreme Heat: drink water, avoid sun."
COLD_ADVISORY_SHORT = "(!) Cold Alert: dress warm, limit time outside."
FLOOD_ADVISORY_SHORT = "(!) Flood Risk: avoid low areas."

HEAT_FEELS_C = 33.0
HEAT_TEMP_C = 32.0
COLD_FEELS_C = 10.0
COLD_TEMP_C = 12.0

HEAVY_RAIN_MM_H = 15.0
HEAVY_RAIN_CODES = frozenset({65, 82, 95, 96, 99})
# Two or more hours with a heavy-rain code in the window = sustained.
HEAVY_CODE_HOURS = 2
FLOOD_WINDOW_HOURS = 6

# Hard SMS cap, same as sms_formatter.MAX_CHARS (kept local to avoid a cycle).
SMS_LIMIT = 300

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


class OpenMeteoError(Exception):
    """Open-Meteo could not answer (network error or non-200)."""


def _new_client() -> httpx.Client:
    return httpx.Client(timeout=_TIMEOUT, headers=_HEADERS)


def _should_retry_status(code: int) -> bool:
    return code == 429 or 500 <= code <= 599


def _get_with_retry(client: httpx.Client, url: str, **kwargs: Any) -> httpx.Response:
    """GET with a single retry on timeouts, connect errors, 429 and 5xx.

    Returns the last response; the caller decides what a non-200 means.
    The User-Agent is set per request too, so injected clients send it.
    """
    kwargs.setdefault("headers", _HEADERS)
    try:
        resp = client.get(url, **kwargs)
    except _RETRYABLE as exc:
        logger.warning("GET %s failed (%s: %s), retrying once",
                       url, type(exc).__name__, exc)
    else:
        if not _should_retry_status(resp.status_code):
            return resp
        logger.warning("GET %s returned HTTP %s, retrying once",
                       url, resp.status_code)
    time.sleep(_RETRY_BACKOFF_S)
    return client.get(url, **kwargs)


def _describe_code(code: int | None) -> str:
    if code is None:
        return "n/a"
    return _WMO_CODES.get(int(code), "n/a")


def _open_meteo_get(client: httpx.Client, stage: str, url: str,
                    params: dict[str, Any]) -> Any:
    """GET + JSON decode for Open-Meteo. Raises OpenMeteoError on failure."""
    try:
        resp = _get_with_retry(client, url, params=params)
    except httpx.HTTPError as exc:
        logger.warning("Open-Meteo %s failed: %s: %s",
                       stage, type(exc).__name__, exc)
        raise OpenMeteoError(stage) from exc
    if resp.status_code != 200:
        logger.warning("Open-Meteo %s failed: HTTP %s: %s",
                       stage, resp.status_code, resp.text[:200])
        raise OpenMeteoError(stage)
    try:
        return resp.json()
    except ValueError as exc:
        logger.warning("Open-Meteo %s returned bad JSON: %s", stage, exc)
        raise OpenMeteoError(stage) from exc


def _geocode(city: str, client: httpx.Client) -> GeoPlace | None:
    """Return the place, or None if Open-Meteo found no match.

    Raises OpenMeteoError when Open-Meteo itself fails.
    """
    data = _open_meteo_get(
        client, "geocoding", GEOCODE_URL,
        {"name": city, "count": 1, "language": "en", "format": "json"},
    )
    results = (data.get("results") or []) if isinstance(data, dict) else []
    if not results:
        return None
    top = results[0]
    try:
        return GeoPlace(
            name=top.get("name", city),
            country=top.get("country_code", "") or top.get("country", ""),
            latitude=float(top["latitude"]),
            longitude=float(top["longitude"]),
        )
    except (KeyError, ValueError, TypeError) as exc:
        logger.warning("Open-Meteo geocoding returned a bad result: %s", exc)
        raise OpenMeteoError("geocoding") from exc


def _forecast(place: GeoPlace, client: httpx.Client) -> dict:
    """Return the forecast JSON. Raises OpenMeteoError on failure."""
    data = _open_meteo_get(
        client, "forecast", FORECAST_URL,
        {
            "latitude": place.latitude,
            "longitude": place.longitude,
            "current": "temperature_2m,apparent_temperature,weather_code,"
                       "wind_speed_10m",
            "hourly": "precipitation,weather_code",
            "daily": "temperature_2m_max,temperature_2m_min,"
                     "precipitation_probability_max",
            "timezone": "auto",
            "forecast_days": 1,
            # Hourly series starts at the current hour.
            "forecast_hours": FLOOD_WINDOW_HOURS,
        },
    )
    if not isinstance(data, dict):
        logger.warning("Open-Meteo forecast returned non-object JSON")
        raise OpenMeteoError("forecast")
    return data


def geocode_city(city: str, client: httpx.Client | None = None) -> GeoPlace | None:
    """Resolve a city name to a place. Returns None if not found or on error."""
    city = (city or "").strip()
    if not city:
        return None
    owns = client is None
    client = client or _new_client()
    try:
        return _geocode(city, client)
    except OpenMeteoError:
        return None
    finally:
        if owns:
            client.close()


def fetch_forecast(place: GeoPlace, client: httpx.Client | None = None) -> dict | None:
    """Fetch current + today forecast for a place. None on error."""
    owns = client is None
    client = client or _new_client()
    try:
        return _forecast(place, client)
    except OpenMeteoError:
        return None
    finally:
        if owns:
            client.close()


def format_weather(name: str, temp: Any, condition: str, low: Any = None,
                   high: Any = None, rain: Any = None, wind: Any = None) -> str:
    """Build the one-line reply shared by Open-Meteo and wttr.in:

    "{City}: {temp}C, {condition}. Low {min}C High {max}C. Rain {rain}%.
    Wind {wind} km/h." Missing values are left out.
    """
    head = f"{name}: {temp}C," if temp not in (None, "") else f"{name}:"
    parts = [head, f"{condition or 'n/a'}."]
    if low not in (None, "") and high not in (None, ""):
        parts.append(f"Low {low}C High {high}C.")
    if rain not in (None, ""):
        parts.append(f"Rain {rain}%.")
    if wind not in (None, ""):
        parts.append(f"Wind {wind} km/h.")
    return " ".join(parts)


def _num(value: Any) -> float | None:
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def temperature_advisory(temp: Any, feels: Any) -> tuple[str, str] | None:
    """(full, short) heat or cold advisory, or None for normal temperatures.

    Heat: feels-like >= 33C or air >= 32C. Cold: feels-like <= 10C or air <= 12C.
    Heat wins if both somehow match.
    """
    t, f = _num(temp), _num(feels)
    if (f is not None and f >= HEAT_FEELS_C) or (t is not None and t >= HEAT_TEMP_C):
        return HEAT_ADVISORY, HEAT_ADVISORY_SHORT
    if (f is not None and f <= COLD_FEELS_C) or (t is not None and t <= COLD_TEMP_C):
        return COLD_ADVISORY, COLD_ADVISORY_SHORT
    return None


def flood_risk(hourly: Any, hours: int = FLOOD_WINDOW_HOURS) -> bool:
    """True if the next ``hours`` hours show heavy rain.

    Heavy = any hour with precipitation >= 15 mm/h, or at least 2 hours with a
    heavy-rain WMO code (65, 82, 95, 96, 99).
    """
    if not isinstance(hourly, dict):
        return False
    precip = hourly.get("precipitation") or []
    codes = hourly.get("weather_code") or []
    if not isinstance(precip, list) or not isinstance(codes, list):
        return False
    if any((v := _num(p)) is not None and v >= HEAVY_RAIN_MM_H
           for p in precip[:hours]):
        return True
    heavy = sum(1 for c in codes[:hours]
                if (v := _num(c)) is not None and int(v) in HEAVY_RAIN_CODES)
    return heavy >= HEAVY_CODE_HOURS


def compose_with_advisories(base: str, advisories: list[tuple[str, str]],
                            limit: int = SMS_LIMIT) -> str:
    """Append advisories to the forecast line without ever cutting it.

    Each advisory goes in full if it fits under ``limit``, else in its short
    form, else it is left out. The forecast line itself is never shortened here.
    """
    text = base
    for full, short in advisories:
        for candidate in (full, short):
            joined = f"{text} {candidate}"
            if len(joined) <= limit:
                text = joined
                break
    return text


def _open_meteo_reply(place: GeoPlace, data: dict) -> str:
    cur = data.get("current", {}) or {}
    daily = data.get("daily", {}) or {}

    def _first(seq):
        return seq[0] if isinstance(seq, list) and seq else None

    base = format_weather(
        place.name,
        cur.get("temperature_2m"),
        _describe_code(cur.get("weather_code")),
        low=_first(daily.get("temperature_2m_min")),
        high=_first(daily.get("temperature_2m_max")),
        rain=_first(daily.get("precipitation_probability_max")),
        wind=cur.get("wind_speed_10m"),
    )
    advisories: list[tuple[str, str]] = []
    temp_adv = temperature_advisory(cur.get("temperature_2m"),
                                    cur.get("apparent_temperature"))
    if temp_adv:
        advisories.append(temp_adv)
    if flood_risk(data.get("hourly")):
        advisories.append((FLOOD_ADVISORY, FLOOD_ADVISORY_SHORT))
    return compose_with_advisories(base, advisories)


def _wttr_reply(city: str, client: httpx.Client) -> str | None:
    """Fallback forecast from wttr.in (no key). None on any failure."""
    url = WTTR_URL.format(city=quote(city, safe=""))
    try:
        resp = client.get(url, params={"format": "j1"}, headers=_HEADERS,
                          timeout=_TIMEOUT)
    except httpx.HTTPError as exc:
        logger.warning("wttr.in fallback failed: %s: %s", type(exc).__name__, exc)
        return None
    if resp.status_code != 200:
        logger.warning("wttr.in fallback failed: HTTP %s", resp.status_code)
        return None
    try:
        data = resp.json()
        cur = data["current_condition"][0]
        today = (data.get("weather") or [{}])[0]
        hourly = today.get("hourly") or []
        rains = [int(h["chanceofrain"]) for h in hourly
                 if str(h.get("chanceofrain", "")).isdigit()]
        condition = (cur.get("weatherDesc") or [{}])[0].get("value", "")
        return format_weather(
            string.capwords(city),
            cur.get("temp_C"),
            condition.strip().lower(),
            low=today.get("mintempC"),
            high=today.get("maxtempC"),
            rain=max(rains) if rains else None,
            wind=cur.get("windspeedKmph"),
        )
    except (ValueError, KeyError, IndexError, TypeError, AttributeError) as exc:
        logger.warning("wttr.in fallback returned bad data: %s: %s",
                       type(exc).__name__, exc)
        return None


def get_weather(city: str, lang: str = "en",
                client: httpx.Client | None = None) -> str:
    """Return a short English forecast line for a city.

    Open-Meteo first; if it fails or is non-200, wttr.in. If Open-Meteo works
    but has no such city, reply "not found" without the fallback.
    """
    del lang  # Output is English for every keyword.
    city = (city or "").strip()
    if not city:
        return USAGE

    owns = client is None
    client = client or _new_client()
    try:
        try:
            place = _geocode(city, client)
            if place is None:
                return f"City '{city}' not found. Try: WEATHER Jakarta"
            return _open_meteo_reply(place, _forecast(place, client))
        except OpenMeteoError:
            logger.warning("Open-Meteo unavailable, falling back to wttr.in")
        return _wttr_reply(city, client) or WEATHER_UNAVAILABLE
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
            DefusedET.ParseError, DefusedXmlException) as exc:
        logger.warning("BMKG alert feed failed: %s: %s", type(exc).__name__, exc)
        return ALERTS_UNAVAILABLE
    finally:
        if owns:
            client.close()

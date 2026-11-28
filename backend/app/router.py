"""Deterministic keyword router for ZeroBar.

The first token of an inbound message decides the route. Keyword routes are
handled WITHOUT any LLM call (product constraint 4). Anything else is routed to
the grounded RAG engine. Matching is case-insensitive and tolerant of leading
and trailing whitespace.
"""

from __future__ import annotations

import logging
import re
from dataclasses import dataclass
from enum import Enum
from typing import Callable

from . import weather_service
from .location_store import clean_city

logger = logging.getLogger("zerobar.router")

# Help / command list text (static, no LLM, ASCII only).
HELP_TEXT = (
    "Send: WEATHER <city>, ALERT, or any emergency question. "
    "Hotlines: 112/911."
)
# Kept as aliases so older imports still work. Every reply is English.
HELP_TEXT_EN = HELP_TEXT
HELP_TEXT_ID = HELP_TEXT


# No angle brackets: the SMS formatter strips '>' as Markdown.
SETLOC_USAGE = "Send SETLOC and a city, e.g. SETLOC Jakarta"
NO_DEFAULT_CITY = (
    "No default city yet. Send SETLOC Jakarta once, or WEATHER Jakarta."
)
SETLOC_UNAVAILABLE = "Could not save your city now. Send WEATHER Jakarta instead."


class Route(str, Enum):
    WEATHER = "weather"
    ALERT = "alert"
    HELP = "help"
    SETLOC = "setloc"
    RAG = "rag"


# Keyword -> (route, language). Keys are compared upper-cased.
_KEYWORDS: dict[str, tuple[Route, str]] = {
    "WEATHER": (Route.WEATHER, "en"),
    "CUACA": (Route.WEATHER, "id"),
    "ALERT": (Route.ALERT, "en"),
    "PERINGATAN": (Route.ALERT, "id"),
    "HELP": (Route.HELP, "en"),
    "BANTUAN": (Route.HELP, "id"),
    "SETLOC": (Route.SETLOC, "en"),
}


@dataclass
class RouteDecision:
    route: Route
    lang: str
    argument: str  # text after the first token (e.g. the city name)


_ZB_PREFIX = re.compile(r"^!zb(?:\s+|$)", re.IGNORECASE)


def strip_prefix(message: str) -> str:
    """Drop an optional leading '!zb' trigger (any case), then trim.

    '!zb WEATHER Jakarta' -> 'WEATHER Jakarta'. '!zbx' is left alone.
    """
    text = (message or "").strip()
    return _ZB_PREFIX.sub("", text, count=1).strip()


def classify(message: str) -> RouteDecision:
    """Decide the route for a message from its first token.

    An optional leading '!zb' prefix is ignored. Never calls an LLM or the
    network; pure string logic.
    """
    text = strip_prefix(message)
    if not text:
        return RouteDecision(Route.RAG, "en", "")

    parts = text.split(None, 1)
    first = parts[0]
    argument = parts[1].strip() if len(parts) > 1 else ""

    hit = _KEYWORDS.get(first.upper())
    if hit is None:
        return RouteDecision(Route.RAG, "en", text)

    route, lang = hit
    return RouteDecision(route=route, lang=lang, argument=argument)


def is_keyword_route(message: str) -> bool:
    """True when the message maps to a deterministic (no-LLM) keyword route."""
    return classify(message).route is not Route.RAG


def _saved_city(store, sender: str | None) -> str | None:
    if store is None or not sender:
        return None
    try:
        return store.get(sender)
    except Exception as exc:  # a broken store must not break WEATHER
        logger.warning("Saved-location lookup failed: %s", type(exc).__name__)
        return None


def route_message(
    message: str,
    rag_answer: Callable[[str], str] | None = None,
    weather_client=None,
    sender: str | None = None,
    location_store=None,
) -> tuple[Route, str]:
    """Route a message and produce the raw (pre-format) reply text.

    Keyword routes resolve here with no LLM. The RAG route is delegated to the
    injected ``rag_answer`` callable so this module does not depend on the RAG
    engine (kept out of scope for this step). Returns (route, raw_text).

    ``sender`` and ``location_store`` enable SETLOC and argument-less WEATHER.
    Without them, WEATHER with no city keeps its old usage reply.
    """
    decision = classify(message)

    if decision.route is Route.WEATHER:
        city = decision.argument
        if not city and location_store is not None and sender:
            city = _saved_city(location_store, sender) or ""
            if not city:
                return Route.WEATHER, NO_DEFAULT_CITY
        text = weather_service.get_weather(
            city, lang=decision.lang, client=weather_client
        )
        return Route.WEATHER, text

    if decision.route is Route.SETLOC:
        city = clean_city(decision.argument)
        if not city:
            return Route.SETLOC, SETLOC_USAGE
        if location_store is None or not sender:
            return Route.SETLOC, SETLOC_UNAVAILABLE
        try:
            location_store.set(sender, city)
        except Exception as exc:
            logger.warning("Saving location failed: %s", type(exc).__name__)
            return Route.SETLOC, SETLOC_UNAVAILABLE
        return Route.SETLOC, (
            f"Default city set: {city}. Send WEATHER for its forecast."
        )

    if decision.route is Route.ALERT:
        text = weather_service.get_alerts(
            lang=decision.lang, client=weather_client
        )
        return Route.ALERT, text

    if decision.route is Route.HELP:
        return Route.HELP, HELP_TEXT

    # RAG route.
    if rag_answer is not None:
        return Route.RAG, rag_answer(decision.argument)
    return Route.RAG, "Ask a question, or send HELP for commands."

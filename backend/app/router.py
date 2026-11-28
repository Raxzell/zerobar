"""Deterministic keyword router for ZeroBar.

The first token of an inbound message decides the route. Keyword routes are
handled WITHOUT any LLM call (product constraint 4). Anything else is routed to
the grounded RAG engine. Matching is case-insensitive and tolerant of leading
and trailing whitespace.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from enum import Enum
from typing import Callable

from . import weather_service

# Help / command list text (static, no LLM, ASCII only).
HELP_TEXT = (
    "Send: WEATHER <city>, ALERT, or any emergency question. "
    "Hotlines: 112/911."
)
# Kept as aliases so older imports still work. Every reply is English.
HELP_TEXT_EN = HELP_TEXT
HELP_TEXT_ID = HELP_TEXT


class Route(str, Enum):
    WEATHER = "weather"
    ALERT = "alert"
    HELP = "help"
    RAG = "rag"


# Keyword -> (route, language). Keys are compared upper-cased.
_KEYWORDS: dict[str, tuple[Route, str]] = {
    "WEATHER": (Route.WEATHER, "en"),
    "CUACA": (Route.WEATHER, "id"),
    "ALERT": (Route.ALERT, "en"),
    "PERINGATAN": (Route.ALERT, "id"),
    "HELP": (Route.HELP, "en"),
    "BANTUAN": (Route.HELP, "id"),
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


def route_message(
    message: str,
    rag_answer: Callable[[str], str] | None = None,
    weather_client=None,
) -> tuple[Route, str]:
    """Route a message and produce the raw (pre-format) reply text.

    Keyword routes resolve here with no LLM. The RAG route is delegated to the
    injected ``rag_answer`` callable so this module does not depend on the RAG
    engine (kept out of scope for this step). Returns (route, raw_text).
    """
    decision = classify(message)

    if decision.route is Route.WEATHER:
        text = weather_service.get_weather(
            decision.argument, lang=decision.lang, client=weather_client
        )
        return Route.WEATHER, text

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

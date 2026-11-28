"""Unit tests for the deterministic keyword router.

Covers: keyword routing, case-insensitivity, whitespace tolerance, and the
no-LLM guarantee on keyword routes (requirements 2.1-2.4, 4.1).
"""

import pytest

from app import router
from app.router import Route


# --- first-token classification --------------------------------------------

@pytest.mark.parametrize(
    "message, expected_route, expected_lang",
    [
        ("WEATHER Jakarta", Route.WEATHER, "en"),
        ("CUACA Bandung", Route.WEATHER, "id"),
        ("ALERT", Route.ALERT, "en"),
        ("PERINGATAN", Route.ALERT, "id"),
        ("HELP", Route.HELP, "en"),
        ("BANTUAN", Route.HELP, "id"),
        ("How do I treat a burn?", Route.RAG, "en"),
        ("", Route.RAG, "en"),
    ],
)
def test_classify_routes(message, expected_route, expected_lang):
    decision = router.classify(message)
    assert decision.route is expected_route
    assert decision.lang == expected_lang


def test_classify_is_case_insensitive():
    for variant in ["weather Jakarta", "Weather Jakarta", "WeAtHeR Jakarta"]:
        assert router.classify(variant).route is Route.WEATHER


def test_classify_tolerates_surrounding_whitespace():
    decision = router.classify("   cuaca   Surabaya  ")
    assert decision.route is Route.WEATHER
    assert decision.lang == "id"
    assert decision.argument == "Surabaya"


def test_classify_extracts_argument():
    decision = router.classify("WEATHER New York")
    assert decision.argument == "New York"


def test_weather_without_argument_has_empty_arg():
    decision = router.classify("WEATHER")
    assert decision.route is Route.WEATHER
    assert decision.argument == ""


def test_first_token_decides_route():
    # A keyword appearing later must NOT trigger a keyword route.
    decision = router.classify("tell me about the WEATHER please")
    assert decision.route is Route.RAG


# --- keyword-route detection -------------------------------------------------

@pytest.mark.parametrize(
    "message, is_keyword",
    [
        ("WEATHER Jakarta", True),
        ("cuaca bali", True),
        ("ALERT", True),
        ("peringatan", True),
        ("HELP", True),
        ("bantuan", True),
        ("what should I do in a flood", False),
        ("", False),
    ],
)
def test_is_keyword_route(message, is_keyword):
    assert router.is_keyword_route(message) is is_keyword


# --- no-LLM guarantee on keyword routes -------------------------------------

def test_help_route_uses_no_llm_and_returns_static_text():
    sentinel_called = {"hit": False}

    def rag(_q):
        sentinel_called["hit"] = True
        return "LLM ANSWER"

    route, text = router.route_message("HELP", rag_answer=rag)
    assert route is Route.HELP
    assert sentinel_called["hit"] is False
    assert "WEATHER" in text


def test_help_text_is_the_english_guide():
    route, text = router.route_message("HELP")
    assert route is Route.HELP
    assert text == (
        "Send: WEATHER <city>, ALERT, or any emergency question. "
        "Hotlines: 112/911."
    )


@pytest.mark.parametrize("message", ["BANTUAN", "bantuan", "  Bantuan  "])
def test_bantuan_still_routes_to_english_help(message):
    route, text = router.route_message(message)
    assert route is Route.HELP
    assert text == router.route_message("HELP")[1]
    assert "CUACA" not in text


def test_weather_route_never_calls_rag(monkeypatch):
    called = {"rag": False}

    def rag(_q):
        called["rag"] = True
        return "SHOULD NOT HAPPEN"

    # Stub the network call so the test is offline and fast.
    monkeypatch.setattr(
        router.weather_service, "get_weather",
        lambda city, lang="en", client=None: f"[stub {lang}] {city}",
    )
    route, text = router.route_message("CUACA Medan", rag_answer=rag)
    assert route is Route.WEATHER
    assert called["rag"] is False
    assert "Medan" in text


def test_alert_route_never_calls_rag(monkeypatch):
    called = {"rag": False}

    monkeypatch.setattr(
        router.weather_service, "get_alerts",
        lambda lang="en", client=None: "[stub alert]",
    )
    route, text = router.route_message(
        "ALERT", rag_answer=lambda _q: called.__setitem__("rag", True)
    )
    assert route is Route.ALERT
    assert called["rag"] is False


def test_rag_route_delegates_to_callable():
    route, text = router.route_message(
        "how to stop bleeding", rag_answer=lambda q: f"ANSWER: {q}"
    )
    assert route is Route.RAG
    assert text == "ANSWER: how to stop bleeding"


def test_rag_route_without_callable_returns_hint():
    route, text = router.route_message("random question")
    assert route is Route.RAG
    assert "HELP" in text


# --- optional !zb prefix ------------------------------------------------------

@pytest.mark.parametrize(
    "message, route, argument",
    [
        ("!zb WEATHER Jakarta", Route.WEATHER, "Jakarta"),
        ("!ZB weather New York", Route.WEATHER, "New York"),
        ("  !Zb   ALERT  ", Route.ALERT, ""),
        ("!zb HELP", Route.HELP, ""),
        ("!zb cuaca Bandung", Route.WEATHER, "Bandung"),
        ("!zb how to treat a burn", Route.RAG, "how to treat a burn"),
    ],
)
def test_zb_prefix_is_stripped(message, route, argument):
    decision = router.classify(message)
    assert decision.route is route
    assert decision.argument == argument


def test_zb_alone_is_empty_rag():
    assert router.classify("!zb").route is Route.RAG
    assert router.classify("!zb").argument == ""


def test_zb_must_be_its_own_word():
    # '!zbHELP' or '!zbx' is not the prefix, so nothing is stripped.
    assert router.classify("!zbHELP").route is Route.RAG
    assert router.strip_prefix("!zbx HELP") == "!zbx HELP"


def test_zb_only_stripped_at_start():
    assert router.strip_prefix("HELP !zb") == "HELP !zb"
    assert router.classify("tell me !zb WEATHER").route is Route.RAG


def test_zb_prefix_help_uses_no_llm():
    called = {"rag": False}
    route, text = router.route_message(
        "!ZB help", rag_answer=lambda q: called.__setitem__("rag", True))
    assert route is Route.HELP
    assert called["rag"] is False
    assert text.startswith("Send: WEATHER <city>")


def test_zb_prefix_weather_passes_city(monkeypatch):
    monkeypatch.setattr(
        router.weather_service, "get_weather",
        lambda city, lang="en", client=None: f"[{city}]")
    assert router.route_message("!zb WEATHER Jakarta") == (Route.WEATHER, "[Jakarta]")


def test_zb_prefix_rag_gets_clean_question():
    seen = []
    router.route_message("!zb earthquake indoors", rag_answer=lambda q: seen.append(q) or "ok")
    assert seen == ["earthquake indoors"]

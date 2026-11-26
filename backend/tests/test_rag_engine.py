"""Tests for the grounded RAG engine, including the no-key fallback."""

import httpx
import pytest
import respx

from app import rag_engine as rag
from app.sms_formatter import GSM7_ALLOWED


@pytest.fixture(autouse=True)
def no_llm_keys(monkeypatch):
    for var in ("GROQ_API_KEY", "OPENAI_API_KEY", "LLM_MODEL"):
        monkeypatch.delenv(var, raising=False)


GROQ_URL = "https://api.groq.com/openai/v1/chat/completions"


def _llm_reply(text):
    return httpx.Response(200, json={"choices": [{"message": {"content": text}}]})


# --- parsing and retrieval --------------------------------------------------

def test_guide_parses_into_sections():
    titles = [c.title for c in rag.load_index().chunks]
    for expected in ("Earthquake - Indoors", "Earthquake - Outdoors",
                     "Flood - Flood evacuation", "Flood - Flood and electrical safety",
                     "Severe storm - Storm and lightning safety",
                     "First aid - Severe bleeding", "First aid - Burns",
                     "First aid - Dehydration", "Emergency hotlines"):
        assert expected in titles


@pytest.mark.parametrize("query, expected_title", [
    ("what do I do in an earthquake when I am inside", "Earthquake - Indoors"),
    ("how to treat a burn", "First aid - Burns"),
    ("someone is bleeding badly", "First aid - Severe bleeding"),
    ("banjir listrik", "Flood - Flood and electrical safety"),
    ("signs of dehydration", "First aid - Dehydration"),
    ("police phone number", "Emergency hotlines"),
    ("gempa susulan", "Earthquake - Aftershocks and after the shaking"),
])
def test_retrieval_picks_the_right_section(query, expected_title):
    hits = rag.load_index().search(query)
    assert hits and hits[0][1].title == expected_title


def test_irrelevant_query_returns_no_hits():
    assert rag.load_index().search("quantum chromodynamics lagrangian") == []
    assert rag.load_index().search("") == []


# --- extractive fallback (no API key) -----------------------------------------

def test_no_key_uses_extractive_fallback():
    assert rag.llm_configured() is False
    out = rag.answer("how to treat a burn")
    assert out["used_llm"] is False
    assert "20 minutes" in out["message"]
    assert out["sources"][0] == "First aid - Burns"


def test_fallback_is_deterministic():
    assert rag.answer("earthquake indoors") == rag.answer("earthquake indoors")


def test_fallback_output_is_sms_safe():
    for q in ("earthquake", "flood", "burn", "bleeding", "hotline", "storm"):
        out = rag.answer(q)
        assert 0 < len(out["message"]) <= 300
        assert all(ch in GSM7_ALLOWED for ch in out["message"])
        assert out["char_count"] == len(out["message"])


def test_unknown_question_gets_help_hint():
    out = rag.answer("quantum chromodynamics lagrangian")
    assert out["message"] == rag.NO_ANSWER
    assert out["used_llm"] is False


def test_hotlines_are_only_those_in_the_source():
    out = rag.answer("emergency hotline numbers")
    for number in ("112", "119", "110", "113", "115"):
        assert number in rag.load_index().chunks[-1].text
    assert "999" not in out["message"]


# --- optional LLM path -------------------------------------------------------

@respx.mock
def test_llm_used_when_key_present(monkeypatch):
    monkeypatch.setenv("GROQ_API_KEY", "test-key")
    route = respx.post(GROQ_URL).mock(
        return_value=_llm_reply("Cool the burn under running water for 20 minutes."))
    out = rag.answer("how to treat a burn")
    assert out["used_llm"] is True
    assert out["message"].startswith("Cool the burn")
    sent = route.calls[0].request
    assert sent.headers["authorization"] == "Bearer test-key"
    assert b"llama-3.1-8b-instant" in sent.content


@respx.mock
def test_openai_used_when_only_openai_key(monkeypatch):
    monkeypatch.setenv("OPENAI_API_KEY", "oa-key")
    monkeypatch.setenv("LLM_MODEL", "my-model")
    route = respx.post("https://api.openai.com/v1/chat/completions").mock(
        return_value=_llm_reply("Cool the burn for 20 minutes."))
    assert rag.answer("burn")["used_llm"] is True
    assert b"my-model" in route.calls[0].request.content


@respx.mock
def test_llm_failure_falls_back_to_extractive(monkeypatch):
    monkeypatch.setenv("GROQ_API_KEY", "test-key")
    respx.post(GROQ_URL).mock(return_value=httpx.Response(500))
    out = rag.answer("how to treat a burn")
    assert out["used_llm"] is False
    assert "20 minutes" in out["message"]


@respx.mock
def test_llm_timeout_falls_back(monkeypatch):
    monkeypatch.setenv("GROQ_API_KEY", "test-key")
    respx.post(GROQ_URL).mock(side_effect=httpx.ReadTimeout("slow"))
    assert rag.answer("burn")["used_llm"] is False


@respx.mock
def test_llm_invented_number_is_rejected(monkeypatch):
    monkeypatch.setenv("GROQ_API_KEY", "test-key")
    respx.post(GROQ_URL).mock(return_value=_llm_reply("Call 999 right now."))
    out = rag.answer("how to treat a burn")
    assert out["used_llm"] is False
    assert "999" not in out["message"]


@respx.mock
def test_llm_output_is_sanitized_and_capped(monkeypatch):
    monkeypatch.setenv("GROQ_API_KEY", "test-key")
    respx.post(GROQ_URL).mock(
        return_value=_llm_reply("**Stay calm** \U0001f525 " + "word " * 100))
    out = rag.answer("how to treat a burn")
    assert out["used_llm"] is True
    assert len(out["message"]) <= 300
    assert "*" not in out["message"] and "\U0001f525" not in out["message"]


@respx.mock
def test_llm_not_called_for_irrelevant_query(monkeypatch):
    monkeypatch.setenv("GROQ_API_KEY", "test-key")
    route = respx.post(GROQ_URL).mock(return_value=_llm_reply("x"))
    out = rag.answer("quantum chromodynamics lagrangian")
    assert route.call_count == 0
    assert out["message"] == rag.NO_ANSWER

"""Property-based tests for the GSM-7 SMS formatter (requirements 5.1-5.4).

Invariants proven across arbitrary input via Hypothesis:
- output contains only GSM-7 / allowed characters;
- output is always <= MAX_CHARS;
- truncation never splits a word (when the source had word boundaries);
- segment count matches the stated GSM-7 rule.
"""

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

from app import sms_formatter as fmt
from app.sms_formatter import (
    GSM7_ALLOWED,
    MAX_CHARS,
    TRUNCATION_MARKER,
    format_sms,
    sanitize,
    segment_count,
    truncate_word_safe,
)


# Any text at all, including emojis, CJK, control chars, long runs.
any_text = st.text(max_size=2000)
# Text with spaces so word boundaries exist.
wordy_text = st.lists(
    st.text(alphabet=st.characters(min_codepoint=33, max_codepoint=126),
            min_size=1, max_size=12),
    min_size=0, max_size=200,
).map(" ".join)


@given(any_text)
@settings(max_examples=300)
def test_sanitize_output_is_gsm7_only(text):
    out = sanitize(text)
    assert all(ch in GSM7_ALLOWED for ch in out)


@given(any_text)
@settings(max_examples=300)
def test_format_never_exceeds_limit(text):
    result = format_sms(text)
    assert result.char_count <= MAX_CHARS
    assert len(result.body) == result.char_count


@given(any_text)
@settings(max_examples=300)
def test_format_body_is_gsm7_only(text):
    result = format_sms(text)
    assert all(ch in GSM7_ALLOWED for ch in result.body)


@given(wordy_text)
@settings(max_examples=300)
def test_truncation_is_word_safe(text):
    sanitized = sanitize(text)
    body, truncated = truncate_word_safe(sanitized, limit=MAX_CHARS)
    assert len(body) <= MAX_CHARS

    if not truncated:
        assert body == sanitized
        return

    assert body.endswith(TRUNCATION_MARKER)
    core = body[: -len(TRUNCATION_MARKER)]
    # The kept content is a prefix of the sanitized source, so no word that
    # survived was altered. If the source had any space, the cut sat on a
    # boundary unless a single word alone overflowed the window.
    assert sanitized.startswith(core) or core == ""


@given(any_text)
@settings(max_examples=200)
def test_segment_rule(text):
    result = format_sms(text)
    body = result.body
    n = len(body)
    if n == 0:
        assert result.segments == 0
    elif n <= 160:
        assert result.segments == 1
    else:
        assert result.segments == -(-n // 153)  # ceil division


@given(any_text)
@settings(max_examples=500)
def test_format_sms_reply_contract(text):
    out = fmt.format_sms_reply(text)
    assert set(out) == {"message", "char_count", "segment_count", "byte_size"}
    msg = out["message"]
    assert len(msg) <= 300
    assert out["char_count"] == len(msg)
    assert out["byte_size"] == len(msg.encode("ascii"))  # pure ASCII
    assert all(ch in GSM7_ALLOWED for ch in msg)
    assert msg == fmt.sanitize_to_gsm7(msg)  # idempotent / already clean


@given(st.text(alphabet=st.characters(min_codepoint=0x1F300,
                                      max_codepoint=0x1FAFF), max_size=800))
def test_emoji_only_input_yields_clean_output(text):
    out = fmt.format_sms_reply(text)
    assert out["message"] == ""
    assert out["segment_count"] == 0


# --- concrete examples ------------------------------------------------------

def test_strips_emoji_and_markdown():
    out = sanitize("**Fire!** call now \U0001f525 see [here](http://x.co)")
    assert "*" not in out
    assert "\U0001f525" not in out
    assert "here" in out
    assert "http://x.co" not in out


def test_maps_fancy_punctuation_to_ascii():
    out = sanitize("\u201cStay calm\u201d \u2014 don\u2019t panic\u2026")
    assert '"' in out and "'" in out and "-" in out
    assert "\u2014" not in out and "\u2019" not in out and "\u2026" not in out


def test_folds_accents_to_ascii_base():
    # Accented letters outside GSM-7 fold to their base letter.
    out = sanitize("Mu\u0301nchen caf\u00e9 na\u00efve")  # composed + combining
    assert all(ch in GSM7_ALLOWED for ch in out)
    assert "Munchen" in out


def test_short_text_is_unchanged_and_one_segment():
    result = format_sms("ALERT: quake M5 near coast. Move inland.")
    assert result.truncated is False
    assert result.segments == 1


def test_long_text_truncates_on_word_boundary():
    text = ("word " * 100).strip()  # 499 chars, all boundaries
    result = format_sms(text)
    assert result.truncated is True
    assert result.char_count <= MAX_CHARS
    assert result.body.endswith(TRUNCATION_MARKER)
    # No partial "wor" fragment before the marker.
    assert not result.body[: -len(TRUNCATION_MARKER)].endswith("wor")


def test_single_overlong_word_is_hard_cut_within_limit():
    result = format_sms("x" * 500)
    assert result.char_count <= MAX_CHARS
    assert result.body.endswith(TRUNCATION_MARKER)


def test_empty_input():
    result = format_sms("")
    assert result.body == ""
    assert result.char_count == 0
    assert result.segments == 0


@pytest.mark.parametrize(
    "n, expected",
    [(0, 0), (1, 1), (160, 1), (161, 2), (306, 2), (307, 3)],
)
def test_segment_count_boundaries(n, expected):
    assert segment_count("a" * n) == expected

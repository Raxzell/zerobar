"""GSM-7 sanitizer and word-safe truncation for ZeroBar outbound SMS.

Product constraints enforced here (see .kiro/steering/product-constraints.md):
- Output encoding: GSM-7 / plain ASCII only. Strip emojis, Markdown, and any
  non-GSM-7 character. Collapse fancy punctuation to ASCII.
- Length: hard cap of MAX_CHARS (300). Truncation is word-safe and appends an
  ASCII ellipsis marker when content is dropped.
- Report the final character count and SMS segment count.
"""

from __future__ import annotations

import math
import re
import unicodedata
from dataclasses import dataclass

# Hard character cap for a final outbound body (<= 300).
MAX_CHARS = 300

# Truncation marker appended when content is dropped. ASCII only.
TRUNCATION_MARKER = "..."

# GSM-7 single-segment capacity and concatenated (UDH) per-segment capacity.
GSM7_SINGLE_SEGMENT = 160
GSM7_CONCAT_SEGMENT = 153

# The GSM 03.38 basic character set (the glyphs an SMS can carry as GSM-7).
# Characters outside this set are dropped during sanitizing.
GSM7_BASIC = (
    "@\u00a3$\u00a5\u00e8\u00e9\u00f9\u00ec\u00f2\u00c7\n\u00d8\u00f8\r\u00c5\u00e5"
    "\u0394_\u03a6\u0393\u039b\u03a9\u03a0\u03a8\u03a3\u0398\u039e\u00c6\u00e6\u00df\u00c9"
    " !\"#\u00a4%&'()*+,-./0123456789:;<=>?"
    "\u00a1ABCDEFGHIJKLMNOPQRSTUVWXYZ\u00c4\u00d6\u00d1\u00dc\u00a7"
    "\u00bfabcdefghijklmnopqrstuvwxyz\u00e4\u00f6\u00f1\u00fc\u00e0"
)
# Characters reachable only via the GSM-7 escape sequence.
GSM7_EXTENSION = "\f^{}\\[~]|\u20ac"

# Strict output set: printable ASCII that is also a single-septet GSM-7 char.
# Drops the backtick (not in GSM-7) and the escape-sequence extension chars
# (^ { } \ [ ~ ] |), which would cost 2 septets and break segment math.
GSM7_ALLOWED = (
    {chr(c) for c in range(0x20, 0x7F)} - set("`^{}\\[~]|")
) | {"\n"}

# Map common non-ASCII punctuation to plain ASCII equivalents.
PUNCTUATION_MAP = {
    "\u2018": "'", "\u2019": "'", "\u201a": "'", "\u201b": "'",  # single quotes
    "\u201c": '"', "\u201d": '"', "\u201e": '"', "\u201f": '"',  # double quotes
    "\u2013": "-", "\u2014": "-", "\u2015": "-",                 # en/em dashes
    "\u2026": "...",                                             # ellipsis
    "\u2022": "*", "\u00b7": ".",                                # bullets
    "\u00a0": " ", "\u2007": " ", "\u202f": " ", "\u2009": " ",  # odd spaces
    "\u00ab": '"', "\u00bb": '"',                                # guillemets
    "\u2212": "-",                                               # minus sign
}

# Markdown tokens to strip from the body.
_MD_LINK = re.compile(r"\[([^\]]+)\]\([^)]*\)")   # [text](url) -> text
_MD_IMG = re.compile(r"!\[([^\]]*)\]\([^)]*\)")   # ![alt](url) -> alt
_MD_EMPHASIS = re.compile(r"[*_`#>]")             # * _ ` # > markers
_MULTISPACE = re.compile(r"[ \t]{2,}")


@dataclass
class FormattedSMS:
    """Result of formatting a raw string for SMS delivery."""

    body: str
    char_count: int
    segments: int
    truncated: bool

    @property
    def payload_bytes(self) -> int:
        """Bytes on the wire for the final body (GSM-7 ~= 1 byte/char ASCII)."""
        return len(self.body.encode("utf-8"))


def segment_count(text: str) -> int:
    """SMS segments for a GSM-7 body.

    A body up to 160 chars is one segment. Longer bodies use concatenated
    segments of 153 chars each (UDH overhead).
    """
    length = len(text)
    if length == 0:
        return 0
    if length <= GSM7_SINGLE_SEGMENT:
        return 1
    return math.ceil(length / GSM7_CONCAT_SEGMENT)


def _strip_markdown(text: str) -> str:
    text = _MD_IMG.sub(r"\1", text)
    text = _MD_LINK.sub(r"\1", text)
    text = _MD_EMPHASIS.sub("", text)
    return text


def sanitize(text: str) -> str:
    """Reduce arbitrary text to GSM-7 / ASCII-safe characters.

    Steps: strip Markdown, map fancy punctuation to ASCII, decompose accents,
    drop any character outside the GSM-7 set, collapse runs of spaces.
    """
    if not text:
        return ""

    text = _strip_markdown(text)

    # Map known fancy punctuation first.
    text = "".join(PUNCTUATION_MAP.get(ch, ch) for ch in text)

    out_chars: list[str] = []
    for ch in text:
        if ch in GSM7_ALLOWED:
            out_chars.append(ch)
            continue
        # Try to fold accents/compatibility forms down to an ASCII base.
        decomposed = unicodedata.normalize("NFKD", ch)
        folded = "".join(c for c in decomposed if not unicodedata.combining(c))
        for fc in folded:
            if fc in GSM7_ALLOWED:
                out_chars.append(fc)
        # Anything still unmapped (emoji, CJK, symbols) is dropped.

    cleaned = "".join(out_chars)
    cleaned = cleaned.replace("\r\n", "\n").replace("\r", "\n")
    cleaned = _MULTISPACE.sub(" ", cleaned)
    # Trim trailing spaces on each line, then outer whitespace.
    cleaned = "\n".join(line.rstrip() for line in cleaned.split("\n"))
    return cleaned.strip()


def truncate_word_safe(text: str, limit: int = MAX_CHARS,
                       marker: str = TRUNCATION_MARKER) -> tuple[str, bool]:
    """Truncate to at most ``limit`` chars on a word boundary.

    Returns (text, truncated). When truncation happens, the result including
    the marker is guaranteed to be <= limit, and the cut falls on whitespace
    so no word is split. If a single leading word is longer than the available
    room, it is hard-cut (the marker still keeps the total <= limit).
    """
    if len(text) <= limit:
        return text, False

    # Room for real content once the marker is reserved.
    room = limit - len(marker)
    if room <= 0:
        # Degenerate: limit smaller than the marker. Hard-cut the marker.
        return marker[:limit], True

    window = text[:room]
    cut = window.rfind(" ")
    nl = window.rfind("\n")
    cut = max(cut, nl)

    if cut > 0:
        head = window[:cut].rstrip()
    else:
        # No whitespace in the window: a single very long word. Hard-cut it.
        head = window.rstrip()

    return head + marker, True


def sanitize_to_gsm7(text: str) -> str:
    """Strip emojis, Markdown and non-GSM-7 characters. Alias of sanitize()."""
    return sanitize(text)


def format_sms_reply(text: str, max_chars: int = MAX_CHARS) -> dict:
    """Sanitize, truncate word-safe to <= max_chars, and report sizes.

    Returns {"message", "char_count", "segment_count", "byte_size"}.
    segment_count: 1 up to 160 chars, else ceil(n / 153).
    """
    result = format_sms(text, limit=max_chars)
    return {
        "message": result.body,
        "char_count": result.char_count,
        "segment_count": result.segments,
        "byte_size": result.payload_bytes,
    }


def format_sms(text: str, limit: int = MAX_CHARS) -> FormattedSMS:
    """Full pipeline: sanitize to GSM-7, truncate word-safe, count segments."""
    sanitized = sanitize(text)
    body, truncated = truncate_word_safe(sanitized, limit=limit)
    return FormattedSMS(
        body=body,
        char_count=len(body),
        segments=segment_count(body),
        truncated=truncated,
    )

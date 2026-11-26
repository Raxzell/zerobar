"""Grounded emergency RAG for ZeroBar.

Product constraint 5: answers come ONLY from backend/data/emergency_guides.md.
- Retrieval: lightweight BM25 over the guide's sections (no external deps).
- Summary: optional LLM (Groq or OpenAI, via env keys). With no key, or if the
  LLM fails or strays outside the source, a deterministic extractive summary of
  the retrieved chunk is used instead.
- Every output passes through sms_formatter.format_sms_reply().
"""

from __future__ import annotations

import math
import os
import re
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path

import httpx

from .sms_formatter import format_sms_reply

GUIDES_PATH = Path(__file__).resolve().parent.parent / "data" / "emergency_guides.md"

NO_ANSWER = "No guide found for that. Send HELP for commands."

_TOKEN = re.compile(r"[a-z0-9]+")
_STOPWORDS = frozenset(
    "a an the and or of to in on at is are was were be do does did i you we it "
    "my me what how should can could would will for with from by as this that "
    "there their your our if when where which who not no yes please tell about "
    "need want get".split()
)

# BM25 parameters.
_K1 = 1.5
_B = 0.75

# LLM providers: (env key, base URL, default model).
_PROVIDERS = (
    ("GROQ_API_KEY", "https://api.groq.com/openai/v1", "llama-3.1-8b-instant"),
    ("OPENAI_API_KEY", "https://api.openai.com/v1", "gpt-4o-mini"),
)
_LLM_TIMEOUT = httpx.Timeout(10.0, connect=4.0)
_MAX_QUERY_CHARS = 500
_TOP_K = 3


@dataclass(frozen=True)
class Chunk:
    title: str
    keywords: str
    bullets: tuple[str, ...]

    @property
    def text(self) -> str:
        return " ".join(self.bullets)

    @property
    def search_text(self) -> str:
        # Title and keywords are searched twice so headings weigh more.
        return f"{self.title} {self.title} {self.keywords} {self.text}"


def tokenize(text: str) -> list[str]:
    tokens = []
    for tok in _TOKEN.findall(text.lower()):
        if tok in _STOPWORDS:
            continue
        if len(tok) > 3 and tok.endswith("s"):
            tok = tok[:-1]
        tokens.append(tok)
    return tokens


def parse_guides(markdown: str) -> list[Chunk]:
    """Split the guide into chunks: one per '###' section, or per '##' section
    that has no '###' children."""
    chunks: list[Chunk] = []
    h2 = ""
    title = ""
    keywords = ""
    bullets: list[str] = []

    def flush() -> None:
        nonlocal title, keywords, bullets
        if title and bullets:
            chunks.append(Chunk(title, keywords, tuple(bullets)))
        title, keywords, bullets = "", "", []

    for raw in markdown.splitlines():
        line = raw.strip()
        if line.startswith("### "):
            flush()
            title = f"{h2} - {line[4:].strip()}" if h2 else line[4:].strip()
        elif line.startswith("## "):
            flush()
            h2 = line[3:].strip()
            title = h2
        elif line.lower().startswith("keywords:"):
            keywords = line.split(":", 1)[1].strip()
        elif line.startswith("- ") and title:
            bullets.append(line[2:].strip())
    flush()
    return chunks


class BM25Index:
    def __init__(self, chunks: list[Chunk]):
        self.chunks = chunks
        self._docs = [tokenize(c.search_text) for c in chunks]
        n = len(self._docs)
        self._avg = (sum(len(d) for d in self._docs) / n) if n else 0.0
        df: dict[str, int] = {}
        for doc in self._docs:
            for term in set(doc):
                df[term] = df.get(term, 0) + 1
        self._idf = {
            t: math.log(1 + (n - f + 0.5) / (f + 0.5)) for t, f in df.items()
        }

    def search(self, query: str, k: int = _TOP_K) -> list[tuple[float, Chunk]]:
        q_terms = tokenize(query)
        if not q_terms or not self._docs:
            return []
        scored: list[tuple[float, int]] = []
        for i, doc in enumerate(self._docs):
            if not doc:
                continue
            freq: dict[str, int] = {}
            for t in doc:
                freq[t] = freq.get(t, 0) + 1
            score = 0.0
            for t in q_terms:
                f = freq.get(t)
                if not f:
                    continue
                denom = f + _K1 * (1 - _B + _B * len(doc) / self._avg)
                score += self._idf.get(t, 0.0) * f * (_K1 + 1) / denom
            if score > 0:
                scored.append((score, i))
        # Higher score first; ties broken by document order (deterministic).
        scored.sort(key=lambda s: (-s[0], s[1]))
        return [(s, self.chunks[i]) for s, i in scored[:k]]


@lru_cache(maxsize=4)
def load_index(path: str = str(GUIDES_PATH)) -> BM25Index:
    return BM25Index(parse_guides(Path(path).read_text(encoding="utf-8")))


def extractive_summary(chunk: Chunk, budget: int = 300) -> str:
    """Deterministic summary: the chunk title plus as many whole bullets as fit."""
    out = f"{chunk.title}:"
    for bullet in chunk.bullets:
        candidate = f"{out} {bullet}"
        if len(candidate) > budget and out != f"{chunk.title}:":
            break
        out = candidate
    return out


def _provider() -> tuple[str, str, str] | None:
    """Return (api_key, base_url, model) for the first configured provider."""
    override = (os.environ.get("LLM_MODEL") or "").strip()
    for env_key, base_url, default_model in _PROVIDERS:
        key = (os.environ.get(env_key) or "").strip()
        if key:
            return key, base_url, override or default_model
    return None


def llm_configured() -> bool:
    return _provider() is not None


def _numbers(text: str) -> set[str]:
    return set(re.findall(r"\d+", text))


def _llm_summary(query: str, chunks: list[Chunk],
                 client: httpx.Client | None) -> str | None:
    """Ask the LLM to answer from the retrieved context only.

    Returns None on any failure, or if the reply contains a number (such as a
    hotline) that is not in the context, so the caller falls back to the
    extractive summary.
    """
    provider = _provider()
    if provider is None:
        return None
    key, base_url, model = provider
    context = "\n\n".join(f"[{c.title}]\n{c.text}" for c in chunks)
    messages = [
        {"role": "system", "content": (
            "You are an SMS emergency assistant. Answer ONLY from the CONTEXT. "
            "If the context does not answer the question, say you do not know. "
            "Never invent phone numbers or steps. Reply in under 280 characters, "
            "plain ASCII text, no markdown, no emojis.")},
        {"role": "user", "content": (
            f"CONTEXT:\n{context}\n\nQUESTION: {query[:_MAX_QUERY_CHARS]}")},
    ]
    owns = client is None
    client = client or httpx.Client(timeout=_LLM_TIMEOUT)
    try:
        resp = client.post(
            f"{base_url}/chat/completions",
            headers={"Authorization": f"Bearer {key}"},
            json={"model": model, "messages": messages,
                  "temperature": 0, "max_tokens": 150},
        )
        resp.raise_for_status()
        reply = resp.json()["choices"][0]["message"]["content"]
    except (httpx.HTTPError, KeyError, IndexError, ValueError, TypeError):
        return None
    finally:
        if owns:
            client.close()

    if not isinstance(reply, str) or not reply.strip():
        return None
    if not _numbers(reply) <= _numbers(context):
        return None  # reply strays outside the source
    return reply


def answer(query: str, client: httpx.Client | None = None,
           index: BM25Index | None = None) -> dict:
    """Answer an emergency question from the guide.

    Returns the format_sms_reply() dict plus 'used_llm' and 'sources'.
    """
    index = index or load_index()
    hits = index.search(query or "")
    if not hits:
        out = format_sms_reply(NO_ANSWER)
        out.update(used_llm=False, sources=[])
        return out

    chunks = [c for _, c in hits]
    text = _llm_summary(query, chunks, client)
    used_llm = text is not None
    if text is None:
        text = extractive_summary(chunks[0])

    out = format_sms_reply(text)
    out.update(used_llm=used_llm, sources=[c.title for c in chunks])
    return out

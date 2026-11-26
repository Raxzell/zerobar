---
inclusion: always
---

# ZeroBar Product Constraints

These rules bind every part of ZeroBar. They are not suggestions. Treat any
violation as a bug.

## 1. Channel: SMS over cellular signaling, zero mobile data

- ZeroBar delivers all replies as plain-text SMS carried over the cellular
  signaling channel (2G/4G/5G). It never requires the recipient to have an
  active mobile-data (internet) plan.
- Framing rule: SMS rides on 2G/4G/5G cellular signaling without mobile data.
  Do NOT claim that 2G networks are still active everywhere in the world. State
  only that SMS works across 2G/4G/5G where the carrier supports it.

## 2. Output encoding: GSM-7 / ASCII only

- Every outbound message body must contain only GSM-7 / plain ASCII characters.
- Strip emojis, Markdown syntax (`*`, `_`, `#`, backticks, links), and any
  non-GSM-7 character before sending.
- Collapse fancy punctuation (curly quotes, em dashes, ellipsis) to plain ASCII
  equivalents.

## 3. Length: strict `<= 300` characters

- The final sanitized body must be `<= 300` characters. This is a hard cap.
- 300 chars maps to at most 2 concatenated SMS segments (UDH concatenation
  overhead reduces each GSM-7 segment to 153 chars; 2 x 153 = 306 >= 300).
- Truncation must be word-safe: cut on a word boundary, never mid-word, and
  append a short ASCII marker (e.g. `...`) when content is dropped.

## 4. Deterministic keywords bypass the LLM

- These keywords are intercepted by the deterministic router BEFORE any LLM is
  consulted. They must never spend LLM tokens.
  - `WEATHER <city>` / `CUACA <kota>` -> live structured forecast
    (Open-Meteo / BMKG).
  - `ALERT` / `PERINGATAN` -> active hazard / warning feed.
  - `HELP` / `BANTUAN` -> usage / command list.
- Keyword matching is case-insensitive and tolerant of leading/trailing
  whitespace. The first token decides the route.

## 5. RAG is grounded strictly in one source

- Natural-language emergency questions are answered by retrieving chunks ONLY
  from `backend/data/emergency_guides.md`.
- The RAG engine must never invent facts, hotlines, or procedures that are not
  present in that file.
- If no LLM API key is configured in `.env`, the engine falls back to a
  deterministic extractive summary of the retrieved chunks. Judges must get a
  working answer with zero setup.

## 6. Unified ingress payload

- All inbound SMS -- whether from the Android SMS Gateway webhook or the
  browser Web SMS Simulator -- arrive at a single endpoint:
  `POST /api/sms/incoming`.
- Both sources send the same JSON shape so the backend treats them identically.

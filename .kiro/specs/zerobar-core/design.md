# ZeroBar Core -- Design

## Overview

ZeroBar is a gateway that turns a plain-text SMS into an AI-assisted emergency
and weather answer, then returns a sanitized SMS reply under 300 characters. It
runs with zero mobile data on the recipient's side and zero setup friction for
judges (no LLM key required to get a working answer).

```
  Android SMS Gateway ---\
                          >-- POST /api/sms/incoming --> Router --> Formatter --> reply
  Web SMS Simulator ----/                                 |  \
                                                          |   \--> RAG engine --> emergency_guides.md
                                                          \------> Weather service --> Open-Meteo / BMKG
```

## Architecture

### Backend (FastAPI, Python)

| Module | Job |
| --- | --- |
| `app/main.py` | FastAPI app, CORS, SQLite log, `POST /api/sms/incoming` handler, telemetry assembly |
| `app/models.py` | Pydantic request/response schemas and the SQLite log row model |
| `app/router.py` | First-token keyword match; dispatch to weather, alert, help, or RAG |
| `app/weather_service.py` | Open-Meteo geocoding + forecast; BMKG XML warnings |
| `app/rag_engine.py` | Retrieve chunks from `emergency_guides.md`; LLM summary or extractive fallback |
| `app/sms_formatter.py` | GSM-7 sanitize, word-safe truncation to `<= 300`, segment count |

### Frontend (React + Vite + TypeScript + Tailwind)

| Component | Job |
| --- | --- |
| `VirtualPhone.tsx` | Retro dumbphone keypad + SMS thread; posts to the backend |
| `GatewayLogs.tsx` | Live telemetry: route, latency, chars, segments, bytes, bandwidth saved |
| `SetupModal.tsx` | Android SMS Gateway webhook config + cURL guide |

## Request flow

1. Client posts `{ "sender": "...", "message": "..." }` to
   `POST /api/sms/incoming`.
2. `main.py` validates with Pydantic, starts a latency timer, logs the inbound
   row.
3. `router.py` reads the first token:
   - `WEATHER`/`CUACA` -> `weather_service` (no LLM).
   - `ALERT`/`PERINGATAN` -> `weather_service` alert path (no LLM).
   - `HELP`/`BANTUAN` -> static command list (no LLM).
   - otherwise -> `rag_engine`.
4. The raw answer passes through `sms_formatter`: sanitize to GSM-7, truncate
   word-safe to `<= 300`, compute char count and segment count.
5. `main.py` assembles telemetry (route type, latency ms, chars, segments,
   payload bytes, bandwidth saved vs 2.4 MB), logs the reply row, and returns
   the response.

## Data contract

### Request (unified)

```json
{ "sender": "+6281234567890", "message": "CUACA Jakarta" }
```

### Response

```json
{
  "reply": "Jakarta: 31C, cerah berawan. Hujan sore 40%. Angin 12 km/j.",
  "telemetry": {
    "route": "weather",
    "latency_ms": 142,
    "char_count": 58,
    "segments": 1,
    "payload_bytes": 58,
    "bandwidth_saved_bytes": 2516524,
    "used_llm": false
  }
}
```

## Routing decision

- Case-insensitive match on the trimmed first token.
- Keyword routes never touch the LLM (requirement 2.x).
- Only the RAG path may call the LLM, and only when a key is present.

## RAG engine

- Load and chunk `backend/data/emergency_guides.md` by heading/paragraph at
  startup.
- Score chunks against the query with a simple lexical overlap (token
  frequency); return the top chunks.
- If an LLM key is set: send the top chunks + query to the LLM with a strict
  "answer only from the provided context" instruction.
- If no key: build a deterministic extractive summary from the top chunks.
- Both paths feed the formatter; both are grounded only in the source file.

## SMS formatter

- Replacement table maps curly quotes, dashes, ellipsis to ASCII.
- Drop any character outside the GSM-7 / ASCII set; strip Markdown tokens.
- Truncate on the last whitespace before the limit; append `...`.
- Segments: `1` if `len <= 160` (GSM-7 single), else `ceil(len / 153)`.

## Persistence

- SQLite file at `backend/zerobar.db`.
- One table `message_log(id, ts, sender, inbound, outbound, route, latency_ms,
  char_count, segments)`.

## Telemetry

- `bandwidth_saved_bytes = 2_400_000 - payload_bytes`, floored at 0.
- Reference constant `REFERENCE_PAGE_BYTES = 2_400_000`.

## Error handling

- Upstream data failures return a short ASCII message, never a 500 to the
  client (requirement 3.4).
- Validation failures return 422 via FastAPI/Pydantic.

## Deployment

- `render.yaml` -- backend web service (uvicorn).
- `vercel.json` -- frontend static build.

## Testing

- `tests/test_router.py` -- keyword routing, case-insensitivity, no-LLM
  guarantee on keyword routes.
- `tests/test_sms_properties.py` -- Hypothesis property tests: output is always
  GSM-7, always `<= 300` chars, never cuts mid-word.

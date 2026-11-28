# ZeroBar

**Resurrecting plain-text SMS into a zero-data AI emergency and weather intelligence gateway.**

Built for **Kiroween 2026**, category **Resurrection**.

> Live Web SMS Simulator: [zerobar-dusky.vercel.app](https://zerobar-dusky.vercel.app)
> Backend health: [zerobar-backend.onrender.com/api/health](https://zerobar-backend.onrender.com/api/health)

---

## Why "Resurrection"

When a disaster hits, mobile data is often the first thing to go: towers get
congested, data plans run out, and apps stop loading. Plain-text SMS keeps
working. It rides on the cellular signaling channel of 2G/4G/5G networks, where
the carrier supports it, and needs no mobile-data plan at all.

ZeroBar brings that old, humble channel back to life as an AI interface:

- Text `WEATHER Jakarta` and get a live forecast back as one SMS.
- Text `ALERT` and get the latest BMKG earthquake bulletin.
- Text `Earthquake indoors` and get grounded, step-by-step safety advice.

Every reply is plain GSM-7 text, at most 300 characters (2 SMS segments). A
reply costs a few hundred bytes instead of a 2.4 MB webpage.

## Architecture

```mermaid
flowchart LR
    SIM["Web SMS Simulator<br/>(React + Vite)"] -->|POST /api/sms/incoming| API
    GW["Android SMS Gateway<br/>(webhook)"] -->|POST /api/sms/incoming| API

    subgraph Backend["FastAPI backend"]
        API["Unified ingress<br/>models.py"] --> R{"Deterministic router<br/>router.py<br/>first token"}
        R -->|"WEATHER / CUACA"| WX["Open-Meteo<br/>Geocoding + Forecast"]
        R -->|"ALERT / PERINGATAN"| BMKG["BMKG autogempa.xml"]
        R -->|"HELP / BANTUAN"| HELP["Static command list"]
        R -->|"anything else"| RAG["Grounded BM25 RAG<br/>rag_engine.py"]
        RAG --> SRC[("emergency_guides.md<br/>single source")]
        RAG -->|"key set"| LLM["Groq / OpenAI<br/>(optional)"]
        RAG -->|"no key"| EXT["Extractive fallback"]
        WX --> FMT
        BMKG --> FMT
        HELP --> FMT
        LLM --> FMT
        EXT --> FMT
        FMT["GSM-7 formatter<br/>sms_formatter.py<br/>&lt;= 300 chars"] --> LOG[("SQLite log")]
    end

    FMT -->|"reply + telemetry"| SIM
    FMT -->|"reply"| GW
```

| Part | Job |
| --- | --- |
| `backend/app/models.py` | Accepts simulator JSON and Android gateway webhooks as one shape |
| `backend/app/router.py` | Keyword routes by first token. No LLM is ever called on these |
| `backend/app/weather_service.py` | Open-Meteo and BMKG, with short fallback text on any error |
| `backend/app/rag_engine.py` | BM25 search over the guide, optional LLM summary, extractive fallback |
| `backend/app/sms_formatter.py` | Strips emoji and Markdown, keeps GSM-7 ASCII, cuts on a word, max 300 |
| `backend/app/main.py` | `POST /api/sms/incoming`, `GET /api/logs`, `GET /api/health`, SQLite log, CORS |
| `frontend/` | Phone simulator on the left, live gateway telemetry on the right |

### Safety rules built into the code

- **GSM-7 ASCII only.** Every reply on every route passes through the formatter.
- **Hard cap of 300 characters**, cut on a word boundary with `...`.
- **Keywords skip the LLM.** Weather, alerts and help never spend a token.
- **No invented facts.** RAG answers come only from `backend/data/emergency_guides.md`.
  If an LLM reply contains a number (such as a hotline) that is not in the
  retrieved text, ZeroBar drops it and uses the extractive summary instead.
- **Zero setup.** With no API key, the extractive fallback still answers.

## Quickstart (about 2 minutes)

No API key is needed. Without one, ZeroBar answers emergency questions with a
deterministic extractive summary of the guide.

Requirements: Python 3.10+ and Node.js 18+.

### 1. Backend

Windows (PowerShell):

```powershell
cd backend
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\.venv\Scripts\python.exe -m uvicorn app.main:app --host 127.0.0.1 --port 8000
```

macOS / Linux:

```bash
cd backend
python3 -m venv .venv
.venv/bin/pip install -r requirements.txt
.venv/bin/uvicorn app.main:app --host 127.0.0.1 --port 8000
```

### 2. Frontend

```bash
cd frontend
npm install
npm run dev
```

Open [http://127.0.0.1:5173](http://127.0.0.1:5173) and tap a preset chip.

### 3. Or test with cURL

```bash
curl -X POST http://localhost:8000/api/sms/incoming \
  -H "Content-Type: application/json" \
  -d '{"sender":"+6281234567890","message":"BANTUAN","source":"simulator"}'
```

### Commands

| Text | Route | LLM |
| --- | --- | --- |
| `WEATHER <city>` / `CUACA <kota>` | Open-Meteo forecast (wttr.in fallback) | never |
| `WEATHER` (no city) | Forecast for your saved default city | never |
| `SETLOC <city>` | Save your default city | never |
| `ALERT` / `PERINGATAN` | BMKG latest earthquake | never |
| `HELP` / `BANTUAN` | Command list | never |
| any other text | Grounded RAG | only if a key is set |

Every command also works with an optional `!zb` prefix, any case:
`!zb WEATHER Jakarta`, `!zb SETLOC Jakarta`, `!zb ALERT`, `!zb HELP`.

### Weather advisories

Weather replies add a short advisory when the forecast calls for it. The
rules are fixed thresholds in `backend/app/weather_service.py`, so no LLM is
involved.

| Advisory | Triggers when |
| --- | --- |
| `(!) Extreme Heat` | temperature >= 32C, or feels-like >= 33C |
| `(!) Cold Alert` | temperature <= 12C, or feels-like <= 10C |
| `(!) Flood/Heavy Rain Risk` | in the next 6 hours: any hour with >= 15 mm rain, or 2+ hours with a heavy-rain weather code |

Advisories use `(!)` instead of `[!]` because square brackets are GSM-7
escape characters. If a full advisory would push the SMS past 300 characters,
ZeroBar swaps in a shorter form.

### Default city: `!zb SETLOC <city>`

Send `!zb SETLOC Jakarta` once. After that, a bare `!zb WEATHER` returns the
Jakarta forecast. The phone number is never stored: each sender is keyed by a
SHA-256 hash of the number, salted with `ZEROBAR_HASH_SALT`.

### Optional LLM

Copy `backend/.env.example` to `backend/.env` and set `GROQ_API_KEY` or
`OPENAI_API_KEY`. `LLM_MODEL` overrides the default model.

## Real phones: Android SMS Gateway

1. Deploy the backend to a public HTTPS URL (see below).
2. Install an Android SMS gateway app that forwards received SMS to a webhook.
3. Point its webhook at `https://<your-backend>/api/sms/incoming`.
4. The app sends the `reply` field back to the sender as an SMS.

ZeroBar reads the `sms:received` webhook of SMS Gateway for Android, and also
accepts flat bodies with `sender`/`from`/`phoneNumber` and `message`/`body`/`text`.
The person texting needs no data. The gateway phone needs internet to reach the
backend.

## Deploy

| Piece | Host | Config |
| --- | --- | --- |
| Backend | Render | `render.yaml` (Blueprint) |
| Frontend | Vercel | `frontend/vercel.json` (Root Directory: `frontend`) |

1. **Render:** New -> Blueprint -> pick this repo. Optional secrets:
   `GROQ_API_KEY`, `OPENAI_API_KEY`, `LLM_MODEL`, `FRONTEND_ORIGIN`.
   Also set `ZEROBAR_HASH_SALT` to a long random string. It salts the
   phone-number hashes used by `SETLOC`. Keep it fixed: changing it orphans
   every saved default city.
2. **Vercel:** import the repo, then set `VITE_API_BASE_URL` to the Render URL
   under Project Settings -> Environment Variables, and deploy.
   Any `*.vercel.app` origin is already allowed by CORS.

On Render's free plan the SQLite log lives on temporary disk and resets on
each deploy or restart.

## Built with Kiro

ZeroBar was built spec-first with Kiro.

| Kiro feature | File | What it did |
| --- | --- | --- |
| Specs | `.kiro/specs/zerobar-core/requirements.md` | EARS requirements (WHEN / IF / THE SYSTEM SHALL) |
| | `.kiro/specs/zerobar-core/design.md` | Architecture, data contract, routing rules |
| | `.kiro/specs/zerobar-core/tasks.md` | 17 tasks, each linked to the requirements it meets |
| Steering | `.kiro/steering/product-constraints.md` | Always-on rules: GSM-7, 300 chars, LLM bypass, single RAG source, framing |
| Hooks | `.kiro/hooks/test-on-save.kiro.hook` | Runs the full test suite whenever a backend `.py` file is saved |

### Tests: 224 passing unit tests

Run them:

```powershell
backend\.venv\Scripts\python.exe -m pytest backend/tests -v
```

Hypothesis property-based tests prove the core promises for any input at all,
including random Unicode, emoji and 1000-character messages:

- the reply only contains GSM-7 ASCII characters;
- the reply is never longer than 300 characters;
- truncation never splits a word;
- the segment count follows the 160 / 153 rule;
- an end-to-end test sends random text through the real API, with fake
  upstream feeds that return emoji and Markdown junk, and checks every reply.

Other tests cover keyword routing, the no-LLM guarantee (even with a key set),
BM25 retrieval, the extractive fallback, rejected invented numbers, BMKG XML
errors and timeouts, the wttr.in fallback, heat/cold/flood advisories under
the 300-char cap, `!zb SETLOC` and hashed sender storage, webhook payloads,
SQLite logging and CORS. All network calls are mocked, so the suite runs
offline.

## Project layout

```text
zerobar/
├── .kiro/            # specs, steering, hooks
├── backend/
│   ├── app/          # FastAPI app, router, weather, RAG, formatter
│   ├── data/         # emergency_guides.md (the only RAG source)
│   └── tests/        # pytest + Hypothesis
├── frontend/         # React + Vite + TypeScript + Tailwind (+ vercel.json)
├── render.yaml
└── LICENSE           # MIT
```

## License

[MIT](LICENSE)

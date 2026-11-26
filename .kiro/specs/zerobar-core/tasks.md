# ZeroBar Core -- Tasks

Each task references the requirements it satisfies. Check off as completed.

- [x] 1. Project scaffolding and steering
  - Create `.kiro/steering/product-constraints.md`, specs, hook, LICENSE,
    `.gitignore`.
  - _Requirements: all (foundation)_

- [x] 2. Backend package skeleton
  - Create `backend/app/__init__.py`, `requirements.txt`, `.env.example`.
  - _Requirements: 1.1_

- [ ] 3. Pydantic models and DB schema (`models.py`)
  - Inbound request, response, telemetry, and the SQLite log row model.
  - _Requirements: 1.1, 1.4, 1.5, 6.1_

- [x] 4. SMS formatter (`sms_formatter.py`)
  - GSM-7 sanitize, ASCII punctuation map, word-safe truncation `<= 300`,
    segment count.
  - _Requirements: 5.1, 5.2, 5.3, 5.4, 5.5_

- [x] 5. Deterministic router (`router.py`)
  - First-token match for `WEATHER`/`CUACA`, `ALERT`/`PERINGATAN`,
    `HELP`/`BANTUAN`; dispatch to RAG otherwise; no LLM on keyword routes.
  - _Requirements: 2.1, 2.2, 2.3, 2.4, 2.5, 4.1_

- [x] 6. Weather service (`weather_service.py`)
  - Open-Meteo geocoding + forecast; BMKG XML warnings; graceful failures.
  - _Requirements: 3.1, 3.2, 3.3, 3.4_

- [ ] 7. Grounded RAG engine (`rag_engine.py`)
  - Chunk + retrieve from `emergency_guides.md`; LLM summary when key present;
    extractive fallback otherwise; grounded only in source.
  - _Requirements: 4.2, 4.3, 4.4, 4.5, 4.6_

- [ ] 8. Emergency guides source (`data/emergency_guides.md`)
  - Grounded SOPs: earthquake, flood, first aid, hotlines.
  - _Requirements: 4.2, 4.3_

- [ ] 9. FastAPI app + ingress (`main.py`)
  - App, CORS, SQLite log, `POST /api/sms/incoming`, latency timer, telemetry
    assembly.
  - _Requirements: 1.1, 1.2, 1.3, 1.4, 1.5, 6.1, 6.2, 6.3_

- [x] 10. Router tests (`tests/test_router.py`)
  - Keyword routing, case-insensitivity, no-LLM guarantee.
  - _Requirements: 2.1, 2.2, 2.3, 2.4_

- [x] 11. SMS property tests (`tests/test_sms_properties.py`)
  - Hypothesis: output always GSM-7, always `<= 300`, never mid-word cut.
  - _Requirements: 5.1, 5.3, 5.4_

- [ ] 12. Frontend scaffold (Vite + React + TS + Tailwind)
  - `package.json`, `index.html`, `main.tsx`, `App.tsx`.
  - _Requirements: 7.1_

- [ ] 13. VirtualPhone component (`VirtualPhone.tsx`)
  - Retro keypad + SMS thread posting to `/api/sms/incoming`.
  - _Requirements: 7.1_

- [ ] 14. GatewayLogs component (`GatewayLogs.tsx`)
  - Live telemetry + bandwidth-savings inspector.
  - _Requirements: 6.3, 7.2_

- [ ] 15. SetupModal component (`SetupModal.tsx`)
  - Android SMS Gateway webhook + cURL guide.
  - _Requirements: 7.3_

- [ ] 16. Deployment configs
  - `render.yaml` (backend), `vercel.json` (frontend).
  - _Requirements: foundation_

- [ ] 17. README
  - Premise, architecture, run steps, judge quick-start.
  - _Requirements: foundation_

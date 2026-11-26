# ZeroBar Core -- Requirements

Kiroween 2026 Hackathon -- Resurrection category.

Requirements use the EARS format (Easy Approach to Requirements Syntax).
Keywords: **WHEN** (event), **WHILE** (state), **WHERE** (feature present),
**IF/THEN** (unwanted condition), and ubiquitous **THE SYSTEM SHALL**.

## 1. Unified SMS ingress

**User story:** As a hackathon judge, I want one endpoint for both real SMS and
the browser simulator, so that I can test ZeroBar without an Indonesian SIM.

- 1.1 THE SYSTEM SHALL expose a single endpoint `POST /api/sms/incoming` that
  accepts inbound messages.
- 1.2 WHEN a message arrives from the Android SMS Gateway webhook, THE SYSTEM
  SHALL accept the same JSON payload shape as the browser simulator.
- 1.3 WHEN a message arrives from the Web SMS Simulator, THE SYSTEM SHALL
  process it identically to a real SMS.
- 1.4 IF the payload is missing a sender or message body, THEN THE SYSTEM SHALL
  reject it with HTTP 422 and a structured error.
- 1.5 THE SYSTEM SHALL persist each inbound message and its reply to a SQLite
  log.

## 2. Deterministic keyword routing

**User story:** As a user on a low-cost channel, I want instant structured
answers for common commands, so that I do not wait on or pay for an LLM.

- 2.1 WHEN the first token of the body matches `WEATHER` or `CUACA`
  (case-insensitive), THE SYSTEM SHALL fetch live forecast data and SHALL NOT
  call an LLM.
- 2.2 WHEN the first token matches `ALERT` or `PERINGATAN`, THE SYSTEM SHALL
  return active hazard/warning data and SHALL NOT call an LLM.
- 2.3 WHEN the first token matches `HELP` or `BANTUAN`, THE SYSTEM SHALL return
  a usage/command list and SHALL NOT call an LLM.
- 2.4 THE SYSTEM SHALL treat keyword matching as case-insensitive and tolerant
  of leading and trailing whitespace.
- 2.5 IF a `WEATHER`/`CUACA` command has no city argument, THEN THE SYSTEM SHALL
  reply with a short usage hint.

## 3. Weather and alert data

**User story:** As a user, I want accurate local weather and warnings, so that
I can make safety decisions.

- 3.1 WHEN a weather command names a city, THE SYSTEM SHALL geocode it via
  Open-Meteo Geocoding and fetch the forecast via Open-Meteo Forecast.
- 3.2 WHERE BMKG data is available, THE SYSTEM SHALL include relevant
  Indonesian warning data from the BMKG XML feed.
- 3.3 IF the city cannot be geocoded, THEN THE SYSTEM SHALL reply with a short
  "city not found" message in the request's language.
- 3.4 IF an upstream data source is unreachable, THEN THE SYSTEM SHALL reply
  with a short ASCII error and SHALL NOT crash the request.

## 4. Grounded emergency RAG

**User story:** As a person in an emergency, I want trustworthy guidance, so
that I get real procedures, not invented ones.

- 4.1 WHEN a message is not a deterministic keyword, THE SYSTEM SHALL route it
  to the RAG engine.
- 4.2 THE SYSTEM SHALL retrieve answer content ONLY from
  `backend/data/emergency_guides.md`.
- 4.3 THE SYSTEM SHALL NOT return facts, hotlines, or steps absent from that
  source file.
- 4.4 WHERE an LLM API key is set in `.env`, THE SYSTEM SHALL summarize the
  retrieved chunks via the LLM.
- 4.5 WHERE no LLM API key is set, THE SYSTEM SHALL fall back to a deterministic
  extractive summary of the retrieved chunks.
- 4.6 IF no chunk is relevant, THEN THE SYSTEM SHALL reply with a short message
  pointing the user to the `HELP` command.

## 5. GSM-7 sanitizing and length

**User story:** As the SMS carrier, I need clean short text, so that messages
deliver reliably and cheaply.

- 5.1 THE SYSTEM SHALL strip emojis, Markdown, and non-GSM-7 characters from
  every outbound body.
- 5.2 THE SYSTEM SHALL map common non-ASCII punctuation to plain ASCII.
- 5.3 THE SYSTEM SHALL enforce a hard limit of `<= 300` characters on the final
  body.
- 5.4 WHEN content exceeds the limit, THE SYSTEM SHALL truncate on a word
  boundary and append a short ASCII marker.
- 5.5 THE SYSTEM SHALL report the character count and SMS segment count for each
  reply.

## 6. Telemetry

**User story:** As a judge, I want to see the gateway's efficiency, so that I
can grade the "zero-data" claim.

- 6.1 THE SYSTEM SHALL record route type, latency, character count, SMS segment
  count, and payload bytes for each reply.
- 6.2 THE SYSTEM SHALL compute bandwidth saved versus a 2.4 MB reference
  webpage.
- 6.3 THE SYSTEM SHALL expose this telemetry to the frontend inspector.

## 7. Frontend simulator

**User story:** As a judge, I want a one-click demo, so that I can test with no
hardware.

- 7.1 THE SYSTEM SHALL present a retro monochrome feature-phone simulator that
  sends to `POST /api/sms/incoming`.
- 7.2 THE SYSTEM SHALL display a live telemetry inspector beside the phone.
- 7.3 WHERE a user opens setup help, THE SYSTEM SHALL show the Android SMS
  Gateway webhook and a cURL example.

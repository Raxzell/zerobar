"""ZeroBar FastAPI app: unified SMS ingress, SQLite logging, telemetry."""

from __future__ import annotations

import logging
import os
import sqlite3
import time
from contextlib import closing
from datetime import datetime, timezone
from pathlib import Path

import httpx
from dotenv import load_dotenv
from fastapi import BackgroundTasks, FastAPI
from fastapi.middleware.cors import CORSMiddleware

from . import __version__, rag_engine
from .location_store import LocationStore
from .models import Health, IncomingSMS, LogEntry, SMSResponse, Telemetry
from .router import route_message
from .sms_formatter import format_sms_reply

BASE_DIR = Path(__file__).resolve().parent.parent
load_dotenv(BASE_DIR / ".env")

# Reference page size for the bandwidth-saved metric (2.4 MB).
REFERENCE_PAGE_BYTES = 2_400_000
LOG_LIMIT = 50

# Sources that are a simulator, not a real phone. No SMS is sent for these.
SIMULATOR_SOURCES = frozenset({"simulator", "web", "web_simulator"})

_TRACCAR_TIMEOUT = httpx.Timeout(10.0, connect=5.0)

logger = logging.getLogger("zerobar.traccar")

_SCHEMA = """
CREATE TABLE IF NOT EXISTS message_log (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    ts            TEXT    NOT NULL,
    sender        TEXT    NOT NULL,
    source        TEXT    NOT NULL,
    inbound       TEXT    NOT NULL,
    outbound      TEXT    NOT NULL,
    route_type    TEXT    NOT NULL,
    latency_ms    INTEGER NOT NULL,
    char_count    INTEGER NOT NULL,
    segment_count INTEGER NOT NULL,
    byte_size     INTEGER NOT NULL
)
"""


def db_path() -> str:
    return (os.environ.get("ZEROBAR_DB") or "").strip() or str(BASE_DIR / "zerobar.db")


def connect() -> sqlite3.Connection:
    conn = sqlite3.connect(db_path())
    conn.row_factory = sqlite3.Row
    conn.execute(_SCHEMA)
    return conn


def mask_sender(sender: str) -> str:
    """Hide all but the last 3 characters; the logs endpoint is public."""
    if len(sender) <= 3:
        return "***"
    return "*" * (len(sender) - 3) + sender[-3:]


def traccar_url() -> str:
    return (os.environ.get("TRACCAR_GATEWAY_URL") or "").strip()


def should_dispatch(source: str) -> bool:
    """Send a real SMS only for phone-gateway traffic when Traccar is set up."""
    return bool(traccar_url()) and source.strip().lower() not in SIMULATOR_SOURCES


async def dispatch_via_traccar(to: str, message: str) -> None:
    """POST the reply to Traccar SMS Gateway (org.traccar.gateway).

    Runs as a background task after the HTTP response is sent. Any failure is
    logged and swallowed, so it can never break /api/sms/incoming. The token
    and the full phone number are never written to the log.
    """
    url = traccar_url()
    if not url or not message:
        return
    headers = {"Content-Type": "application/json"}
    token = (os.environ.get("TRACCAR_GATEWAY_TOKEN") or "").strip()
    if token:
        headers["Authorization"] = token
    try:
        async with httpx.AsyncClient(timeout=_TRACCAR_TIMEOUT) as client:
            resp = await client.post(
                url, headers=headers, json={"to": to, "message": message}
            )
            resp.raise_for_status()
        logger.info("Traccar SMS sent to %s (%d chars)", mask_sender(to), len(message))
    except httpx.HTTPStatusError as exc:
        logger.warning(
            "Traccar SMS to %s failed: HTTP %s",
            mask_sender(to), exc.response.status_code,
        )
    except Exception as exc:  # network errors, bad URL, anything else
        logger.warning(
            "Traccar SMS to %s failed: %s", mask_sender(to), type(exc).__name__
        )


def _cors_origins() -> list[str]:
    raw = os.environ.get(
        "CORS_ORIGINS", "http://localhost:5173,http://127.0.0.1:5173"
    )
    origins = [o.strip() for o in raw.split(",") if o.strip()]
    extra = (os.environ.get("FRONTEND_ORIGIN") or "").strip()
    if extra:
        origins.append(extra)
    return origins


app = FastAPI(title="ZeroBar", version=__version__)
app.add_middleware(
    CORSMiddleware,
    allow_origins=_cors_origins(),
    allow_origin_regex=r"https://.*\.vercel\.app",
    allow_methods=["GET", "POST", "OPTIONS"],
    allow_headers=["*"],
)


@app.get("/api/health", response_model=Health)
def health() -> Health:
    return Health(
        status="ok", version=__version__,
        llm_configured=rag_engine.llm_configured(),
    )


@app.post("/api/sms/incoming", response_model=SMSResponse)
def incoming_sms(sms: IncomingSMS, background: BackgroundTasks) -> SMSResponse:
    started = time.perf_counter()
    used_llm = False

    def rag(question: str) -> str:
        nonlocal used_llm
        result = rag_engine.answer(question)
        used_llm = result["used_llm"]
        return result["message"]

    route, raw_reply = route_message(
        sms.message, rag_answer=rag,
        sender=sms.sender, location_store=LocationStore(db_path()),
    )
    formatted = format_sms_reply(raw_reply)
    latency_ms = int((time.perf_counter() - started) * 1000)

    with closing(connect()) as conn, conn:
        conn.execute(
            "INSERT INTO message_log (ts, sender, source, inbound, outbound, "
            "route_type, latency_ms, char_count, segment_count, byte_size) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                datetime.now(timezone.utc).isoformat(timespec="seconds"),
                sms.sender, sms.source, sms.message, formatted["message"],
                route.value, latency_ms, formatted["char_count"],
                formatted["segment_count"], formatted["byte_size"],
            ),
        )

    if should_dispatch(sms.source):
        background.add_task(dispatch_via_traccar, sms.sender, formatted["message"])

    return SMSResponse(
        reply=formatted["message"],
        telemetry=Telemetry(
            route=route.value,
            latency_ms=latency_ms,
            char_count=formatted["char_count"],
            segments=formatted["segment_count"],
            payload_bytes=formatted["byte_size"],
            bandwidth_saved_bytes=max(
                REFERENCE_PAGE_BYTES - formatted["byte_size"], 0
            ),
            used_llm=used_llm,
        ),
    )


@app.get("/api/logs", response_model=list[LogEntry])
def logs() -> list[LogEntry]:
    with closing(connect()) as conn:
        rows = conn.execute(
            "SELECT * FROM message_log ORDER BY id DESC LIMIT ?", (LOG_LIMIT,)
        ).fetchall()
    return [
        LogEntry(**{**dict(row), "sender": mask_sender(row["sender"])})
        for row in rows
    ]

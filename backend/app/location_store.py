"""Saved default city per sender, for `!zb SETLOC <city>`.

The phone number is never stored. Each sender is keyed by a SHA-256 hash of
the normalized number, salted with ZEROBAR_HASH_SALT when set. Rows live in
the same SQLite file as the message log (ZEROBAR_DB, else backend/zerobar.db).
"""

from __future__ import annotations

import hashlib
import os
import re
import sqlite3
from contextlib import closing
from datetime import datetime, timezone
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent.parent

MAX_CITY_CHARS = 50

_SCHEMA = """
CREATE TABLE IF NOT EXISTS saved_location (
    sender_hash TEXT PRIMARY KEY,
    city        TEXT NOT NULL,
    updated_at  TEXT NOT NULL
)
"""

# Letters (any script, folded later by the SMS formatter), digits, space, . ' -
_CITY_OK = re.compile(r"[^\w .'\-]", re.UNICODE)


def db_path() -> str:
    return (os.environ.get("ZEROBAR_DB") or "").strip() or str(BASE_DIR / "zerobar.db")


def hash_sender(sender: str) -> str:
    """Stable, salted hash of a phone number. '+62 896-1' and '628961' match."""
    digits = re.sub(r"\D", "", sender or "") or (sender or "").strip().lower()
    salt = os.environ.get("ZEROBAR_HASH_SALT", "")
    return hashlib.sha256(f"{salt}:{digits}".encode("utf-8")).hexdigest()


def clean_city(city: str) -> str:
    """Trim, drop odd symbols, collapse spaces, cap length. '' if nothing left."""
    text = _CITY_OK.sub("", city or "").replace("_", " ")
    text = re.sub(r"\s+", " ", text).strip(" .'-")
    return text[:MAX_CITY_CHARS].strip()


class LocationStore:
    """Tiny SQLite key-value store: sender hash -> default city."""

    def __init__(self, path: str | None = None):
        self.path = path or db_path()

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(self.path)
        conn.execute(_SCHEMA)
        return conn

    def set(self, sender: str, city: str) -> None:
        with closing(self._connect()) as conn, conn:
            conn.execute(
                "INSERT INTO saved_location (sender_hash, city, updated_at) "
                "VALUES (?, ?, ?) ON CONFLICT(sender_hash) DO UPDATE SET "
                "city = excluded.city, updated_at = excluded.updated_at",
                (hash_sender(sender), city,
                 datetime.now(timezone.utc).isoformat(timespec="seconds")),
            )

    def get(self, sender: str) -> str | None:
        with closing(self._connect()) as conn:
            row = conn.execute(
                "SELECT city FROM saved_location WHERE sender_hash = ?",
                (hash_sender(sender),),
            ).fetchone()
        return row[0] if row else None

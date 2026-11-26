"""Pydantic schemas for the ZeroBar API.

IncomingSMS accepts two inbound shapes at POST /api/sms/incoming and
normalizes them to one:
- Web Simulator:  {"sender": "...", "message": "...", "source": "simulator"}
- Android SMS Gateway webhook (capcom6/sms-gate):
  {"event": "sms:received", "payload": {"message": "...", "phoneNumber": "..."}}
  Older/other gateways may send "sender", "from", "body" or "text" instead.
"""

from __future__ import annotations

from typing import Any

from pydantic import BaseModel, Field, field_validator, model_validator

_SENDER_KEYS = ("sender", "from", "phoneNumber", "phone_number")
_MESSAGE_KEYS = ("message", "body", "text")

MAX_MESSAGE_CHARS = 1000


def _first(data: dict[str, Any], keys: tuple[str, ...]) -> Any:
    for key in keys:
        value = data.get(key)
        if value not in (None, ""):
            return value
    return None


class IncomingSMS(BaseModel):
    sender: str = Field(min_length=1, max_length=64)
    message: str = Field(min_length=1, max_length=MAX_MESSAGE_CHARS)
    source: str = Field(default="simulator", max_length=32)

    @model_validator(mode="before")
    @classmethod
    def _normalize(cls, data: Any) -> Any:
        if not isinstance(data, dict):
            return data
        flat = dict(data)
        inner = flat.pop("payload", None)
        if isinstance(inner, dict):
            flat = {**inner, **flat}
        sender = _first(flat, _SENDER_KEYS)
        message = _first(flat, _MESSAGE_KEYS)
        source = data.get("source") or (
            "android_gateway" if data.get("event") else "simulator"
        )
        return {
            "sender": str(sender) if sender is not None else None,
            "message": message,
            "source": source,
        }

    @field_validator("message")
    @classmethod
    def _not_blank(cls, value: str) -> str:
        if not value.strip():
            raise ValueError("message must not be blank")
        return value


class Telemetry(BaseModel):
    route: str
    latency_ms: int
    char_count: int
    segments: int
    payload_bytes: int
    bandwidth_saved_bytes: int
    used_llm: bool


class SMSResponse(BaseModel):
    reply: str
    telemetry: Telemetry


class LogEntry(BaseModel):
    id: int
    ts: str
    sender: str  # masked
    source: str
    inbound: str
    outbound: str
    route_type: str
    latency_ms: int
    char_count: int
    segment_count: int
    byte_size: int


class Health(BaseModel):
    status: str
    version: str
    llm_configured: bool

"""Bot-facing API: pseudonymous telemetry and voluntarily submitted leads."""

from __future__ import annotations

import re
from datetime import UTC, datetime, timedelta
from typing import Literal
from uuid import UUID

from fastapi import APIRouter, Header, Request
from fastapi.responses import JSONResponse
from pydantic import AwareDatetime, BaseModel, ConfigDict, Field, model_validator
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError

from app.forms import ContactRequest
from app.models import BotState, Event
from app.security import LoginRateLimiter, secrets_equal
from app.services import record_lead

EVENT_TYPES = {
    "start",
    "command",
    "button",
    "message_in",
    "message_out",
    "error",
    "heartbeat",
}
USER_ACTIVITY_EVENT_TYPES = {"start", "command", "button"}
USER_KEY_PATTERN = re.compile(r"^[0-9a-f]{64}$")
ERROR_TYPE_PATTERN = re.compile(r"^[A-Za-z0-9_.-]{1,80}$")
BOT_ID_REGEX = r"^[A-Za-z0-9][A-Za-z0-9_.-]{0,63}$"
RETENTION_DAYS = 30
EVENTS_PER_MINUTE = 3000
LEADS_PER_MINUTE = 60


class EventPayload(BaseModel):
    model_config = ConfigDict(extra="forbid")

    event_id: UUID
    bot_id: str = Field(pattern=BOT_ID_REGEX)
    event_type: str
    occurred_at: AwareDatetime = Field(default_factory=lambda: datetime.now(UTC))
    error_type: str | None = Field(default=None, max_length=80)
    user_key: str | None = None

    @model_validator(mode="after")
    def validate_event(self) -> EventPayload:
        if self.event_type not in EVENT_TYPES:
            raise ValueError("Unsupported event type")
        if self.event_type == "error":
            if not self.error_type or not ERROR_TYPE_PATTERN.fullmatch(self.error_type):
                raise ValueError("Errors require a short error_type category")
        elif self.error_type is not None:
            raise ValueError("error_type is only valid for error events")
        if self.event_type in USER_ACTIVITY_EVENT_TYPES:
            if not self.user_key or not USER_KEY_PATTERN.fullmatch(self.user_key):
                raise ValueError("User activity events require a 64-character HMAC key")
        elif self.user_key is not None:
            raise ValueError("user_key is only valid for user activity events")
        return self


class LeadPayload(ContactRequest):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    lead_id: UUID
    bot_id: str = Field(pattern=BOT_ID_REGEX)
    consent: Literal[True]


def _as_utc(value: datetime) -> datetime:
    if value.tzinfo is None:
        return value.replace(tzinfo=UTC)
    return value.astimezone(UTC)


def _reject(status_code: int, detail: str, **headers: str) -> JSONResponse:
    return JSONResponse(
        status_code=status_code, content={"detail": detail}, headers=headers
    )


def _bot_error(
    request: Request, bot_id: str, authorization: str | None
) -> JSONResponse | None:
    scheme, separator, token = (authorization or "").partition(" ")
    expected = request.app.state.settings.bot_tokens.get(bot_id, "")
    if (
        not separator
        or scheme.lower() != "bearer"
        or not expected
        or not secrets_equal(expected, token)
    ):
        return _reject(
            401, "Invalid bot credentials", **{"WWW-Authenticate": "Bearer"}
        )
    return None


def _advance_bot_state(db, payload: EventPayload, timestamp: datetime) -> None:
    state = db.scalar(
        select(BotState).where(BotState.bot_id == payload.bot_id).with_for_update()
    )
    if state is None:
        state = BotState(bot_id=payload.bot_id)
        db.add(state)
    field = (
        "last_heartbeat_at" if payload.event_type == "heartbeat" else "last_event_at"
    )
    current = getattr(state, field)
    if current is None or _as_utc(current) < timestamp:
        setattr(state, field, timestamp)


def _conflicts(existing: Event, payload: EventPayload, occurred_at: datetime) -> bool:
    provided = "occurred_at" in payload.model_fields_set
    if (
        existing.bot_id != payload.bot_id
        or existing.event_type != payload.event_type
        or existing.error_type != payload.error_type
        or existing.user_key != payload.user_key
    ):
        return True
    if existing.occurred_at_provided is None:
        return False
    return existing.occurred_at_provided != provided or (
        provided and _as_utc(existing.occurred_at) != occurred_at
    )


def _store_event(request: Request, payload: EventPayload, occurred_at: datetime):
    with request.app.state.session_factory() as db:
        _advance_bot_state(db, payload, min(occurred_at, datetime.now(UTC)))
        db.add(
            Event(
                event_id=str(payload.event_id),
                bot_id=payload.bot_id,
                event_type=payload.event_type,
                error_type=payload.error_type,
                user_key=payload.user_key,
                occurred_at_provided="occurred_at" in payload.model_fields_set,
                occurred_at=occurred_at,
            )
        )
        try:
            db.commit()
        except IntegrityError:
            db.rollback()
            existing = db.scalar(
                select(Event).where(Event.event_id == str(payload.event_id))
            )
            if existing is None:
                raise
            if _conflicts(existing, payload, occurred_at):
                return _reject(409, "Event ID was already used")
    return {"accepted": True}


def create_router() -> APIRouter:
    router = APIRouter(prefix="/api")
    events_limiter = LoginRateLimiter(EVENTS_PER_MINUTE, 60)
    leads_limiter = LoginRateLimiter(LEADS_PER_MINUTE, 60)

    @router.post("/events", status_code=202)
    def ingest_event(
        request: Request,
        payload: EventPayload,
        authorization: str | None = Header(default=None),
    ):
        if error := _bot_error(request, payload.bot_id, authorization):
            return error
        if retry_after := events_limiter.hit(payload.bot_id):
            return _reject(429, "Too many requests", **{"Retry-After": str(retry_after)})
        now = datetime.now(UTC)
        try:
            occurred_at = _as_utc(payload.occurred_at)
        except OverflowError:
            return _reject(422, "Invalid request")
        if occurred_at > now + timedelta(minutes=5):
            return _reject(422, "Invalid request")
        if occurred_at < now - timedelta(days=RETENTION_DAYS):
            return _reject(422, "Event is outside retention")
        return _store_event(request, payload, occurred_at)

    @router.post("/leads", status_code=202)
    def ingest_lead(
        request: Request,
        payload: LeadPayload,
        authorization: str | None = Header(default=None),
    ):
        if error := _bot_error(request, payload.bot_id, authorization):
            return error
        if retry_after := leads_limiter.hit(payload.bot_id):
            return _reject(429, "Too many requests", **{"Retry-After": str(retry_after)})
        with request.app.state.session_factory() as db:
            record_lead(
                db,
                payload,
                source=f"bot:{payload.bot_id}",
                external_id=f"{payload.bot_id}:{payload.lead_id}",
            )
        return {"accepted": True}

    return router

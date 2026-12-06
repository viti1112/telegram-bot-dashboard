from __future__ import annotations

import asyncio
import hashlib
import hmac
import logging
import re
import secrets
from contextlib import asynccontextmanager
from datetime import UTC, datetime, time, timedelta
from pathlib import Path
from uuid import UUID
from zoneinfo import ZoneInfo

from fastapi import FastAPI, Form, Header, HTTPException, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates
from pydantic import AwareDatetime, BaseModel, ConfigDict, Field, model_validator
from sqlalchemy import case, delete, func, select, text
from sqlalchemy.exc import IntegrityError, SQLAlchemyError
from sqlalchemy.orm import sessionmaker

from app.charts import comparison_bars, line_chart
from app.config import Settings
from app.analytics import build_activity_report
from app.db import create_database, ensure_schema
from app.models import BotState, Event
from app.security import (
    LoginRateLimiter,
    SESSION_TTL_SECONDS,
    create_session,
    credentials_match,
    csrf_matches,
    session_csrf_token,
    verify_session,
)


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
RETENTION_DAYS = 30
HEARTBEAT_TIMEOUT_SECONDS = 180
TEMPLATES = Jinja2Templates(directory=Path(__file__).parent / "templates")
STATIC_DIRECTORY = Path(__file__).parent / "static"
LOGGER = logging.getLogger(__name__)


class EventPayload(BaseModel):
    model_config = ConfigDict(extra="forbid")

    event_id: UUID
    bot_id: str = Field(pattern=r"^[A-Za-z0-9][A-Za-z0-9_.-]{0,63}$")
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


def _as_utc(value: datetime) -> datetime:
    if value.tzinfo is None:
        return value.replace(tzinfo=UTC)
    return value.astimezone(UTC)


def _session_is_valid(request: Request, settings: Settings) -> bool:
    return verify_session(
        request.cookies.get("dashboard_session"),
        settings.admin_username,
        settings.session_secret,
    )


def _purge_expired(db_session, now: datetime) -> None:
    db_session.execute(
        delete(Event).where(
            Event.occurred_at < now - timedelta(days=RETENTION_DAYS)
        )
    )
    db_session.commit()


def _purge_expired_safely(session_factory, now: datetime) -> bool:
    db_session = session_factory()
    try:
        _purge_expired(db_session, now)
    except SQLAlchemyError:
        LOGGER.exception("Failed to purge expired events; will retry next cycle")
        return False
    finally:
        db_session.close()
    return True


def _initialize_bot_states(session_factory, bot_ids: list[str]) -> None:
    db_session = session_factory()
    now = datetime.now(UTC)
    try:
        for bot_id in bot_ids:
            state = db_session.get(BotState, bot_id)
            if state is not None:
                if (
                    state.last_event_at is not None
                    and _as_utc(state.last_event_at) > now
                ):
                    state.last_event_at = now
                if (
                    state.last_heartbeat_at is not None
                    and _as_utc(state.last_heartbeat_at) > now
                ):
                    state.last_heartbeat_at = now
                continue
            last_event_at, last_heartbeat_at = db_session.execute(
                select(
                    func.max(
                        case(
                            (Event.event_type != "heartbeat", Event.occurred_at),
                            else_=None,
                        )
                    ),
                    func.max(
                        case(
                            (Event.event_type == "heartbeat", Event.occurred_at),
                            else_=None,
                        )
                    ),
                ).where(Event.bot_id == bot_id)
            ).one()
            if last_event_at is not None:
                last_event_at = min(_as_utc(last_event_at), now)
            if last_heartbeat_at is not None:
                last_heartbeat_at = min(_as_utc(last_heartbeat_at), now)
            db_session.add(
                BotState(
                    bot_id=bot_id,
                    last_event_at=last_event_at,
                    last_heartbeat_at=last_heartbeat_at,
                )
            )
        db_session.commit()
    finally:
        db_session.close()


def create_app(settings: Settings | None = None) -> FastAPI:
    app_settings = settings or Settings.from_env()
    engine, session_factory = create_database(app_settings.database_url)

    @asynccontextmanager
    async def lifespan(_: FastAPI):
        app_settings.validate()
        ensure_schema(engine)
        _initialize_bot_states(session_factory, sorted(app_settings.bot_tokens))
        cleanup_session = session_factory()
        try:
            _purge_expired(cleanup_session, datetime.now(UTC))
        finally:
            cleanup_session.close()

        async def cleanup_expired_events() -> None:
            while True:
                await asyncio.sleep(60 * 60)
                _purge_expired_safely(session_factory, datetime.now(UTC))

        cleanup_task = asyncio.create_task(cleanup_expired_events())
        try:
            yield
        finally:
            cleanup_task.cancel()
            try:
                await cleanup_task
            except asyncio.CancelledError:
                pass
            engine.dispose()

    app = FastAPI(
        title="Telegram Bot Dashboard",
        docs_url=None,
        redoc_url=None,
        lifespan=lifespan,
    )
    app.mount("/static", StaticFiles(directory=STATIC_DIRECTORY), name="static")
    app.state.settings = app_settings
    app.state.session_factory = session_factory
    login_rate_limiter = LoginRateLimiter()

    @app.exception_handler(RequestValidationError)
    async def redact_validation_error(
        request: Request, exc: RequestValidationError
    ) -> JSONResponse:
        return JSONResponse(status_code=422, content={"detail": "Invalid request"})

    @app.get("/healthz")
    def healthcheck() -> JSONResponse:
        db_session = session_factory()
        try:
            db_session.execute(text("SELECT 1"))
        except SQLAlchemyError:
            return JSONResponse(
                status_code=503, content={"status": "unavailable"}
            )
        finally:
            db_session.close()
        return JSONResponse(content={"status": "ok"})

    @app.get("/login", response_class=HTMLResponse)
    def login_page(request: Request) -> HTMLResponse:
        if _session_is_valid(request, app_settings):
            return RedirectResponse("/", status_code=303)
        csrf_token = secrets.token_urlsafe(32)
        response = TEMPLATES.TemplateResponse(
            request=request,
            name="login.html",
            context={"csrf_token": csrf_token, "error": False},
        )
        response.headers["Cache-Control"] = "no-store"
        response.set_cookie(
            "login_csrf",
            csrf_token,
            httponly=True,
            secure=app_settings.cookie_secure,
            samesite="strict",
            max_age=600,
        )
        return response

    @app.post("/login", response_class=HTMLResponse)
    def login(
        request: Request,
        username: str = Form(...),
        password: str = Form(...),
        csrf_token: str = Form(...),
    ) -> HTMLResponse:
        csrf_cookie = request.cookies.get("login_csrf", "")
        if not csrf_matches(csrf_cookie, csrf_token):
            return HTMLResponse("Invalid login request", status_code=400)

        credentials_valid = credentials_match(
            username,
            password,
            app_settings.admin_username,
            app_settings.admin_password,
        )
        client_host = request.client.host if request.client else "unknown"
        client_key = hmac.new(
            app_settings.session_secret.encode(),
            f"login:{client_host}".encode(),
            hashlib.sha256,
        ).hexdigest()
        retry_after = login_rate_limiter.record_result(
            client_key, credentials_valid
        )
        if retry_after:
            response = TEMPLATES.TemplateResponse(
                request=request,
                name="login.html",
                context={
                    "csrf_token": csrf_cookie,
                    "error": False,
                    "rate_limited": True,
                },
                status_code=429,
            )
            response.headers["Cache-Control"] = "no-store"
            response.headers["Retry-After"] = str(retry_after)
            return response
        if not credentials_valid:
            response = TEMPLATES.TemplateResponse(
                request=request,
                name="login.html",
                context={
                    "csrf_token": csrf_cookie,
                    "error": True,
                    "rate_limited": False,
                },
                status_code=401,
            )
            response.headers["Cache-Control"] = "no-store"
            return response

        response = RedirectResponse("/", status_code=303)
        response.headers["Cache-Control"] = "no-store"
        response.delete_cookie("login_csrf", path="/", samesite="strict")
        response.set_cookie(
            "dashboard_session",
            create_session(
                app_settings.admin_username, app_settings.session_secret
            ),
            httponly=True,
            secure=app_settings.cookie_secure,
            samesite="lax",
            max_age=SESSION_TTL_SECONDS,
            path="/",
        )
        return response

    @app.post("/logout")
    def logout(request: Request, csrf_token: str = Form(...)) -> RedirectResponse:
        session_cookie = request.cookies.get("dashboard_session", "")
        if not _session_is_valid(request, app_settings):
            return RedirectResponse("/login", status_code=303)
        expected_csrf = session_csrf_token(
            session_cookie, app_settings.session_secret
        )
        if not csrf_matches(expected_csrf, csrf_token):
            raise HTTPException(status_code=403, detail="Invalid request")

        response = RedirectResponse("/login", status_code=303)
        response.delete_cookie("dashboard_session", path="/", samesite="lax")
        return response

    @app.post("/api/events", status_code=202)
    def ingest_event(
        payload: EventPayload,
        authorization: str | None = Header(default=None),
    ) -> dict[str, bool]:
        if not authorization:
            return JSONResponse(
                status_code=401,
                content={"detail": "Invalid bot credentials"},
                headers={"WWW-Authenticate": "Bearer"},
            )
        scheme, separator, supplied_token = authorization.partition(" ")
        expected_token = app_settings.bot_tokens.get(payload.bot_id, "")
        if (
            not separator
            or scheme.lower() != "bearer"
            or not expected_token
            or not hmac.compare_digest(supplied_token, expected_token)
        ):
            return JSONResponse(
                status_code=401,
                content={"detail": "Invalid bot credentials"},
                headers={"WWW-Authenticate": "Bearer"},
            )

        occurred_at = _as_utc(payload.occurred_at)
        occurred_at_provided = "occurred_at" in payload.model_fields_set
        now = datetime.now(UTC)
        if occurred_at > now + timedelta(minutes=5):
            return JSONResponse(
                status_code=422, content={"detail": "Invalid request"}
            )
        if occurred_at < now - timedelta(days=RETENTION_DAYS):
            return JSONResponse(
                status_code=422, content={"detail": "Event is outside retention"}
            )

        db_session = session_factory()
        try:
            state_timestamp = min(occurred_at, now)
            state = db_session.scalar(
                select(BotState)
                .where(BotState.bot_id == payload.bot_id)
                .with_for_update()
            )
            if state is None:
                state = BotState(bot_id=payload.bot_id)
                db_session.add(state)
            if (
                payload.event_type != "heartbeat"
                and (
                    state.last_event_at is None
                    or _as_utc(state.last_event_at) < state_timestamp
                )
            ):
                state.last_event_at = state_timestamp
            if (
                payload.event_type == "heartbeat"
                and (
                    state.last_heartbeat_at is None
                    or _as_utc(state.last_heartbeat_at) < state_timestamp
                )
            ):
                state.last_heartbeat_at = state_timestamp
            db_session.add(
                Event(
                    event_id=str(payload.event_id),
                    bot_id=payload.bot_id,
                    event_type=payload.event_type,
                    error_type=payload.error_type,
                    user_key=payload.user_key,
                    occurred_at_provided=occurred_at_provided,
                    occurred_at=occurred_at,
                )
            )
            try:
                db_session.commit()
            except IntegrityError:
                db_session.rollback()
                existing = db_session.scalar(
                    select(Event).where(
                        Event.event_id == str(payload.event_id)
                    )
                )
                if existing is None:
                    raise
                if (
                    existing.bot_id != payload.bot_id
                    or existing.event_type != payload.event_type
                    or existing.error_type != payload.error_type
                    or existing.user_key != payload.user_key
                    or (
                        existing.occurred_at_provided is not None
                        and (
                            existing.occurred_at_provided
                            != occurred_at_provided
                            or (
                                occurred_at_provided
                                and _as_utc(existing.occurred_at) != occurred_at
                            )
                        )
                    )
                ):
                    return JSONResponse(
                        status_code=409,
                        content={"detail": "Event ID was already used"},
                    )
        finally:
            db_session.close()
        return {"accepted": True}

    @app.get("/", response_class=HTMLResponse)
    def dashboard(
        request: Request,
        days: int = 7,
        bot: str = "all",
    ) -> HTMLResponse:
        if not _session_is_valid(request, app_settings):
            return RedirectResponse("/login", status_code=303)
        if days not in {7, 30}:
            days = 7
        if bot != "all" and bot not in app_settings.bot_tokens:
            bot = "all"

        now = datetime.now(UTC)
        timezone = ZoneInfo(app_settings.display_timezone)
        local_now = now.astimezone(timezone)
        first_day = local_now.date() - timedelta(days=days - 1)
        start_local = datetime.combine(first_day, time.min, tzinfo=timezone)
        start_utc = start_local.astimezone(UTC)
        retention_floor = now - timedelta(days=RETENTION_DAYS)
        start_utc = max(start_utc, retention_floor)
        day_labels = [
            (first_day + timedelta(days=index)).strftime("%b %d")
            for index in range(days)
        ]
        date_index = {
            (first_day + timedelta(days=index)): index for index in range(days)
        }

        db_session = session_factory()
        try:
            chart_events_query = select(Event.event_type, Event.occurred_at).where(
                Event.occurred_at >= start_utc,
                Event.occurred_at <= now,
                Event.event_type != "heartbeat",
            )
            error_types_query = (
                select(Event.error_type, func.count().label("total"))
                .where(
                    Event.occurred_at >= start_utc,
                    Event.event_type == "error",
                    Event.error_type.is_not(None),
                )
                .group_by(Event.error_type)
                .order_by(func.count().desc(), Event.error_type.asc())
                .limit(5)
            )
            recent_events_query = (
                select(
                    Event.bot_id,
                    Event.event_type,
                    Event.error_type,
                    Event.occurred_at,
                )
                .where(
                    Event.occurred_at >= start_utc,
                    Event.event_type != "heartbeat",
                )
                .order_by(Event.occurred_at.desc())
                .limit(25)
            )
            if bot != "all":
                chart_events_query = chart_events_query.where(Event.bot_id == bot)
                error_types_query = error_types_query.where(Event.bot_id == bot)
                recent_events_query = recent_events_query.where(Event.bot_id == bot)

            chart_event_rows = list(db_session.execute(chart_events_query))
            starts_by_bot = dict(
                db_session.execute(
                    select(Event.bot_id, func.count())
                    .where(
                        Event.occurred_at >= start_utc,
                        Event.event_type == "start",
                    )
                    .group_by(Event.bot_id)
                ).all()
            )
            error_types = [
                (error_type, int(count))
                for error_type, count in db_session.execute(error_types_query).all()
            ]
            recent_event_rows = list(db_session.execute(recent_events_query))
            bot_states = {
                state.bot_id: state
                for state in db_session.scalars(
                    select(BotState).where(
                        BotState.bot_id.in_(app_settings.bot_tokens)
                    )
                )
            }
            activity = build_activity_report(
                db_session,
                now,
                app_settings.display_timezone,
                selected_bot=bot,
            )
        finally:
            db_session.close()

        counts = {
            event_type: [0] * days
            for event_type in ("start", "error", "message_in", "message_out")
        }
        total_activity_events = 0

        for event_type, occurred_at in chart_event_rows:
            total_activity_events += 1
            local_date = _as_utc(occurred_at).astimezone(timezone).date()
            index = date_index.get(local_date)
            if index is not None and event_type in counts:
                counts[event_type][index] += 1

        recent_events: list[dict[str, str]] = [
            {
                "bot_id": bot_id,
                "event_type": event_type,
                "error_type": error_type or "",
                "time": _as_utc(occurred_at)
                .astimezone(timezone)
                .strftime("%b %d, %H:%M:%S"),
            }
            for bot_id, event_type, error_type, occurred_at in recent_event_rows
        ]
        total_errors = sum(counts["error"])
        error_rate = (
            round(total_errors / total_activity_events * 100, 1)
            if total_activity_events
            else None
        )

        bot_cards = []
        for bot_id in sorted(app_settings.bot_tokens):
            state = bot_states.get(bot_id)
            heartbeat = _as_utc(state.last_heartbeat_at) if state and state.last_heartbeat_at else None
            status = (
                "unknown"
                if heartbeat is None
                else (
                    "online"
                    if now - heartbeat <= timedelta(seconds=HEARTBEAT_TIMEOUT_SECONDS)
                    else "offline"
                )
            )
            latest = _as_utc(state.last_event_at) if state and state.last_event_at else None
            bot_cards.append(
                {
                    "bot_id": bot_id,
                    "status": status,
                    "heartbeat": (
                        heartbeat.astimezone(timezone).strftime("%b %d, %H:%M:%S")
                        if heartbeat
                        else "No heartbeat yet"
                    ),
                    "last_event": (
                        latest.astimezone(timezone).strftime("%b %d, %H:%M:%S")
                        if latest
                        else "No events yet"
                    ),
                }
            )

        csrf_token = session_csrf_token(
            request.cookies["dashboard_session"], app_settings.session_secret
        )
        response = TEMPLATES.TemplateResponse(
            request=request,
            name="dashboard.html",
            context={
                "bot_cards": bot_cards,
                "bots": sorted(app_settings.bot_tokens),
                "selected_bot": bot,
                "selected_days": days,
                "total_starts": sum(counts["start"]),
                "total_errors": total_errors,
                "total_activity_events": total_activity_events,
                "error_rate": error_rate,
                "total_messages": sum(counts["message_in"])
                + sum(counts["message_out"]),
                "start_chart": line_chart(list(zip(day_labels, counts["start"]))),
                "error_chart": line_chart(list(zip(day_labels, counts["error"]))),
                "inbound_chart": line_chart(
                    list(zip(day_labels, counts["message_in"]))
                ),
                "outbound_chart": line_chart(
                    list(zip(day_labels, counts["message_out"]))
                ),
                "activity": activity,
                "activity_chart": line_chart(
                    [
                        (row["label"], row["rate"] or 0)
                        for row in activity["daily"]
                        if row["started"] > 0
                    ],
                    max_scale=100,
                    has_data=activity["mature_has_data"],
                ),
                "activity_bars": comparison_bars(
                    [
                        (row["bot_id"], row["rate"] or 0)
                        for row in activity["by_bot"]
                        if row["started"] > 0
                    ],
                    max_scale=100,
                ),
                "retention_d1_chart": line_chart(
                    [
                        (row["label"], row["d1"]["rate"] or 0)
                        for row in activity["retention_daily"]
                        if row["d1"]["started"] > 0
                    ],
                    max_scale=100,
                    has_data=activity["retention"]["d1"]["started"] > 0,
                ),
                "retention_d7_chart": line_chart(
                    [
                        (row["label"], row["d7"]["rate"] or 0)
                        for row in activity["retention_daily"]
                        if row["d7"]["started"] > 0
                    ],
                    max_scale=100,
                    has_data=activity["retention"]["d7"]["started"] > 0,
                ),
                "bot_bars": comparison_bars(
                    [
                        (bot_id, starts_by_bot.get(bot_id, 0))
                        for bot_id in sorted(app_settings.bot_tokens)
                    ]
                ),
                "recent_events": recent_events,
                "error_types": error_types,
                "csrf_token": csrf_token,
                "timezone": app_settings.display_timezone,
            },
        )
        response.headers["Cache-Control"] = "no-store"
        return response

    return app


app = create_app()

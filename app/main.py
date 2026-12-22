from __future__ import annotations

import asyncio
import logging
from contextlib import asynccontextmanager
from datetime import UTC, datetime, timedelta
from pathlib import Path

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles
from sqlalchemy import case, delete, func, select, text
from sqlalchemy.exc import SQLAlchemyError

from app.config import Settings
from app.db import create_database, ensure_schema
from app.middleware import BodyLimitMiddleware, security_headers
from app.models import BotState, Event
from app.routes import (
    analytics,
    auth,
    contacts,
    deals,
    ingest,
    overview,
    site,
    tasks,
    team,
)
from app.services import ensure_admin
from app.web import LoginRequired

RETENTION_DAYS = 30
STATIC_DIRECTORY = Path(__file__).parent / "static"
LOGGER = logging.getLogger(__name__)


def _as_utc(value: datetime) -> datetime:
    if value.tzinfo is None:
        return value.replace(tzinfo=UTC)
    return value.astimezone(UTC)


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


def _lifespan(settings: Settings, engine, session_factory):
    @asynccontextmanager
    async def lifespan(_: FastAPI):
        settings.validate()
        ensure_schema(engine)
        ensure_admin(session_factory, settings.admin_username, settings.admin_password)
        _initialize_bot_states(session_factory, sorted(settings.bot_tokens))
        with session_factory() as cleanup_session:
            _purge_expired(cleanup_session, datetime.now(UTC))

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

    return lifespan


def create_app(settings: Settings | None = None) -> FastAPI:
    app_settings = settings or Settings.from_env()
    engine, session_factory = create_database(app_settings.database_url)
    app = FastAPI(
        title=app_settings.site_name,
        docs_url=None,
        redoc_url=None,
        openapi_url=None,
        lifespan=_lifespan(app_settings, engine, session_factory),
    )
    app.state.settings = app_settings
    app.state.session_factory = session_factory
    app.add_middleware(BodyLimitMiddleware)

    @app.middleware("http")
    async def add_security_headers(request: Request, call_next):
        response = await call_next(request)
        headers = security_headers(request.url.path, app_settings.cookie_secure)
        response.headers.update(headers)
        return response

    @app.exception_handler(RequestValidationError)
    async def redact_validation_error(request: Request, exc: RequestValidationError):
        return JSONResponse(status_code=422, content={"detail": "Invalid request"})

    @app.exception_handler(LoginRequired)
    async def go_to_login(request: Request, exc: LoginRequired):
        return RedirectResponse("/login", status_code=303)

    @app.get("/healthz")
    def healthcheck() -> JSONResponse:
        try:
            with session_factory() as db_session:
                db_session.execute(text("SELECT 1"))
        except SQLAlchemyError:
            return JSONResponse(status_code=503, content={"status": "unavailable"})
        return JSONResponse(content={"status": "ok"})

    app.mount("/static", StaticFiles(directory=STATIC_DIRECTORY), name="static")
    for module in (auth, ingest, overview, contacts, deals, tasks, team, analytics):
        app.include_router(module.create_router())
    # Last, because it owns the /{language} catch-all paths.
    app.include_router(site.create_router())
    return app


app = create_app()

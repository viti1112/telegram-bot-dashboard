"""Shared request helpers: templates, database, session, CSRF."""

from __future__ import annotations

import hashlib
import hmac
from collections.abc import Iterator
from pathlib import Path

from fastapi import Depends, HTTPException, Request
from fastapi.responses import HTMLResponse
from fastapi.templating import Jinja2Templates
from sqlalchemy.orm import Session
from starlette.datastructures import FormData

from app.i18n import preferred_language, translator
from app.models import User
from app.security import csrf_matches, read_session, session_csrf_token

SESSION_COOKIE = "dashboard_session"
TEMPLATES = Jinja2Templates(directory=Path(__file__).parent / "templates")


class LoginRequired(Exception):
    pass


def money(cents: int, currency: str) -> str:
    return f"{cents / 100:,.2f}".replace(",", " ") + f" {currency}"


TEMPLATES.env.filters["money"] = money


def get_db(request: Request) -> Iterator[Session]:
    db = request.app.state.session_factory()
    try:
        yield db
    finally:
        db.close()


def client_key(request: Request, scope: str) -> str:
    """HMAC of the client address, so throttling never stores raw addresses."""
    host = request.client.host if request.client else "unknown"
    secret = request.app.state.settings.session_secret.encode()
    return hmac.new(secret, f"{scope}:{host}".encode(), hashlib.sha256).hexdigest()


def session_user(request: Request, db: Session) -> User | None:
    secret = request.app.state.settings.session_secret
    subject = read_session(request.cookies.get(SESSION_COOKIE), secret)
    if subject is None:
        return None
    user_id, _, version = subject.partition(".")
    if not (user_id.isdigit() and version.isdigit()):
        return None
    user = db.get(User, int(user_id))
    if user is None or not user.is_active or user.session_version != int(version):
        return None
    return user


def current_user(request: Request, db: Session = Depends(get_db)) -> User:
    user = session_user(request, db)
    if user is None:
        raise LoginRequired
    return user


def require_admin(user: User = Depends(current_user)) -> User:
    if not user.is_admin:
        raise HTTPException(status_code=403, detail="Administrators only")
    return user


async def checked_form(
    request: Request, user: User = Depends(current_user)
) -> FormData:
    """Form data of a signed-in user whose CSRF token has been verified."""
    form = await request.form()
    secret = request.app.state.settings.session_secret
    expected = session_csrf_token(request.cookies[SESSION_COOKIE], secret)
    supplied = form.get("csrf_token")
    if not isinstance(supplied, str) or not csrf_matches(expected, supplied):
        raise HTTPException(status_code=403, detail="Invalid request")
    return form


def render(
    request: Request,
    name: str,
    context: dict[str, object],
    *,
    user: User | None = None,
    status_code: int = 200,
) -> HTMLResponse:
    settings = request.app.state.settings
    language = preferred_language(request)
    session_cookie = request.cookies.get(SESSION_COOKIE, "")
    base = {
        "t": translator(language),
        "lang": language,
        "user": user,
        "site_name": settings.site_name,
    }
    if user is not None:
        base["csrf_token"] = session_csrf_token(
            session_cookie, settings.session_secret
        )
    return TEMPLATES.TemplateResponse(
        request=request,
        name=name,
        context={**base, **context},
        status_code=status_code,
    )

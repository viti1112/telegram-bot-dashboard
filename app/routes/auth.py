from __future__ import annotations

import secrets

from fastapi import APIRouter, Depends, Form, Request
from fastapi.responses import HTMLResponse, RedirectResponse
from sqlalchemy import select
from sqlalchemy.orm import Session
from starlette.datastructures import FormData

from app.forms import clean_text
from app.i18n import LANGUAGE_COOKIE, LANGUAGES
from app.models import User
from app.security import (
    SESSION_TTL_SECONDS,
    LoginRateLimiter,
    create_session,
    csrf_matches,
    hash_password,
    verify_password,
)
from app.web import (
    SESSION_COOKIE,
    checked_form,
    client_key,
    current_user,
    get_db,
    render,
    session_user,
)

LOGIN_COOKIE = "login_csrf"
# Verified when the username is unknown, so response time does not reveal it.
DUMMY_HASH = hash_password("unknown-user-placeholder")


def _login_page(
    request: Request, csrf_token: str, status_code: int = 200, **context: object
) -> HTMLResponse:
    return render(
        request,
        "app/login.html",
        {"csrf_token": csrf_token, "error": False, **context},
        status_code=status_code,
    )


def create_router() -> APIRouter:
    router = APIRouter()
    limiter = LoginRateLimiter()

    @router.get("/login")
    def login_page(request: Request, db: Session = Depends(get_db)):
        if session_user(request, db):
            return RedirectResponse("/app", status_code=303)
        token = secrets.token_urlsafe(32)
        response = _login_page(request, token)
        response.set_cookie(
            LOGIN_COOKIE,
            token,
            httponly=True,
            secure=request.app.state.settings.cookie_secure,
            samesite="strict",
            max_age=600,
        )
        return response

    @router.post("/login")
    def login(
        request: Request,
        username: str = Form(..., max_length=64),
        password: str = Form(..., max_length=200),
        csrf_token: str = Form(...),
        db: Session = Depends(get_db),
    ):
        csrf_cookie = request.cookies.get(LOGIN_COOKIE, "")
        if not csrf_matches(csrf_cookie, csrf_token):
            return HTMLResponse("Invalid login request", status_code=400)

        key = client_key(request, "login")
        retry_after = limiter.blocked_for(key)
        if not retry_after:
            user = db.scalar(
                select(User).where(User.username == clean_text(username))
            )
            stored = user.password_hash if user else DUMMY_HASH
            valid = verify_password(password, stored) and bool(
                user and user.is_active
            )
            retry_after = limiter.record_result(key, valid)
        if retry_after:
            response = _login_page(request, csrf_cookie, 429, rate_limited=True)
            response.headers["Retry-After"] = str(retry_after)
            return response
        if not valid:
            return _login_page(request, csrf_cookie, 401, error=True)

        settings = request.app.state.settings
        response = RedirectResponse("/app", status_code=303)
        response.delete_cookie(LOGIN_COOKIE, path="/", samesite="strict")
        response.set_cookie(
            SESSION_COOKIE,
            create_session(
                f"{user.id}.{user.session_version}", settings.session_secret
            ),
            httponly=True,
            secure=settings.cookie_secure,
            samesite="lax",
            max_age=SESSION_TTL_SECONDS,
            path="/",
        )
        return response

    @router.post("/logout")
    def logout(
        user: User = Depends(current_user),
        _: FormData = Depends(checked_form),
        db: Session = Depends(get_db),
    ):
        # Invalidates every issued cookie of this user, including copied ones.
        user.session_version += 1
        db.commit()
        response = RedirectResponse("/login", status_code=303)
        response.delete_cookie(SESSION_COOKIE, path="/", samesite="lax")
        return response

    @router.get("/language/{language}")
    def set_language(request: Request, language: str, next: str = "/app"):
        local = next.startswith("/") and not next.startswith("//") and "\\" not in next
        response = RedirectResponse(next if local else "/", status_code=303)
        if language in LANGUAGES:
            response.set_cookie(
                LANGUAGE_COOKIE,
                language,
                httponly=True,
                secure=request.app.state.settings.cookie_secure,
                samesite="lax",
                max_age=365 * 24 * 60 * 60,
            )
        return response

    return router

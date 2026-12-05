from __future__ import annotations

import base64
import hashlib
import hmac
import time


SESSION_TTL_SECONDS = 12 * 60 * 60


def _b64encode(value: bytes) -> str:
    return base64.urlsafe_b64encode(value).decode("ascii").rstrip("=")


def _b64decode(value: str) -> bytes:
    return base64.urlsafe_b64decode(value + "=" * (-len(value) % 4))


def create_session(username: str, secret: str, now: int | None = None) -> str:
    expires_at = (int(time.time()) if now is None else now) + SESSION_TTL_SECONDS
    payload = f"{username}:{expires_at}".encode()
    signature = hmac.new(secret.encode(), payload, hashlib.sha256).digest()
    return f"{_b64encode(payload)}.{_b64encode(signature)}"


def verify_session(
    token: str | None, expected_username: str, secret: str, now: int | None = None
) -> bool:
    if not token or "." not in token:
        return False
    try:
        payload_part, signature_part = token.split(".", 1)
        payload = _b64decode(payload_part)
        signature = _b64decode(signature_part)
        username, expires_at = payload.decode().rsplit(":", 1)
        expected_signature = hmac.new(
            secret.encode(), payload, hashlib.sha256
        ).digest()
        current_time = int(time.time()) if now is None else now
        return (
            hmac.compare_digest(signature, expected_signature)
            and hmac.compare_digest(username, expected_username)
            and current_time < int(expires_at)
        )
    except (ValueError, UnicodeDecodeError):
        return False


def session_csrf_token(session_cookie: str, secret: str) -> str:
    return _b64encode(
        hmac.new(
            secret.encode(), f"csrf:{session_cookie}".encode(), hashlib.sha256
        ).digest()
    )


def csrf_matches(expected: str, supplied: str | None) -> bool:
    return bool(supplied) and hmac.compare_digest(expected, supplied)


def credentials_match(
    username: str, password: str, expected_username: str, expected_password: str
) -> bool:
    return hmac.compare_digest(
        username.encode("utf-8"), expected_username.encode("utf-8")
    ) and hmac.compare_digest(
        password.encode("utf-8"), expected_password.encode("utf-8")
    )

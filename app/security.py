from __future__ import annotations

import base64
import hashlib
import hmac
import time

from collections import OrderedDict, deque
from math import ceil
from threading import Lock


SESSION_TTL_SECONDS = 12 * 60 * 60
LOGIN_MAX_ATTEMPTS = 5
LOGIN_WINDOW_SECONDS = 15 * 60
LOGIN_MAX_TRACKED_CLIENTS = 4096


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


class LoginRateLimiter:
    def __init__(
        self,
        max_attempts: int = LOGIN_MAX_ATTEMPTS,
        window_seconds: int = LOGIN_WINDOW_SECONDS,
        max_clients: int = LOGIN_MAX_TRACKED_CLIENTS,
    ) -> None:
        self.max_attempts = max_attempts
        self.window_seconds = window_seconds
        self.max_clients = max_clients
        self._failures: OrderedDict[str, deque[float]] = OrderedDict()
        self._lock = Lock()

    def record_result(self, client_key: str, valid: bool) -> int:
        now = time.monotonic()
        with self._lock:
            failures = self._failures.get(client_key)
            if failures is not None:
                while failures and now - failures[0] >= self.window_seconds:
                    failures.popleft()
                if not failures:
                    del self._failures[client_key]
                    failures = None

            if failures is not None and len(failures) >= self.max_attempts:
                self._failures.move_to_end(client_key)
                return max(
                    1,
                    ceil(self.window_seconds - (now - failures[0])),
                )

            if valid:
                self._failures.pop(client_key, None)
                return 0

            if failures is None:
                if len(self._failures) >= self.max_clients:
                    self._failures.popitem(last=False)
                failures = deque()
                self._failures[client_key] = failures
            failures.append(now)
            self._failures.move_to_end(client_key)
            return 0

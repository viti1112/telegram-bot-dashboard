from __future__ import annotations

import json
import os
import re
from dataclasses import dataclass
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

BOT_ID_PATTERN = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.-]{0,63}$")


@dataclass(frozen=True)
class Settings:
    database_url: str
    admin_username: str
    admin_password: str
    session_secret: str
    bot_tokens: dict[str, str]
    display_timezone: str = "UTC"
    cookie_secure: bool = True
    public_base_url: str = "http://localhost:8000"
    site_name: str = "BotCRM"
    contact_email: str = ""

    @classmethod
    def from_env(cls) -> Settings:
        raw_tokens = os.getenv("BOT_TOKENS", "")
        try:
            bot_tokens = json.loads(raw_tokens) if raw_tokens else {}
        except json.JSONDecodeError as exc:
            raise ValueError("BOT_TOKENS must be a JSON object") from exc

        if not isinstance(bot_tokens, dict) or not all(
            isinstance(key, str) and isinstance(value, str)
            for key, value in bot_tokens.items()
        ):
            raise ValueError("BOT_TOKENS must map bot IDs to token strings")

        cookie_secure = os.getenv("COOKIE_SECURE", "true").strip().lower()
        if cookie_secure not in {"true", "false"}:
            raise ValueError("COOKIE_SECURE must be true or false")

        return cls(
            database_url=os.getenv(
                "DATABASE_URL", "sqlite:///./telegram_bot_dashboard.db"
            ),
            admin_username=os.getenv("ADMIN_USERNAME", ""),
            admin_password=os.getenv("ADMIN_PASSWORD", ""),
            session_secret=os.getenv("SESSION_SECRET", ""),
            bot_tokens=bot_tokens,
            display_timezone=os.getenv("DISPLAY_TIMEZONE", "UTC"),
            cookie_secure=cookie_secure == "true",
            public_base_url=os.getenv(
                "PUBLIC_BASE_URL", "http://localhost:8000"
            ).rstrip("/"),
            site_name=os.getenv("SITE_NAME", "BotCRM").strip() or "BotCRM",
            contact_email=os.getenv("CONTACT_EMAIL", "").strip(),
        )

    def validate(self) -> None:
        if not self.database_url:
            raise ValueError("DATABASE_URL must not be empty")
        if not self.admin_username or len(self.admin_password) < 12:
            raise ValueError("Set ADMIN_USERNAME and an ADMIN_PASSWORD of 12+ characters")
        if len(self.admin_username) > 64:
            raise ValueError("ADMIN_USERNAME must be at most 64 characters")
        if len(self.session_secret) < 32:
            raise ValueError("SESSION_SECRET must contain at least 32 characters")
        if not self.bot_tokens:
            raise ValueError("BOT_TOKENS must contain at least one bot")
        for bot_id, token in self.bot_tokens.items():
            if not BOT_ID_PATTERN.fullmatch(bot_id):
                raise ValueError(f"Invalid bot ID: {bot_id!r}")
            if len(token) < 32:
                raise ValueError(f"Token for bot {bot_id!r} must contain 32+ characters")
        if not self.public_base_url.startswith(("http://", "https://")):
            raise ValueError("PUBLIC_BASE_URL must start with http:// or https://")
        try:
            ZoneInfo(self.display_timezone)
        except ZoneInfoNotFoundError as exc:
            raise ValueError("DISPLAY_TIMEZONE must be a valid IANA timezone") from exc

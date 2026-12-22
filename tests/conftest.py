from __future__ import annotations

import re

import pytest
from fastapi.testclient import TestClient

from app.config import Settings
from app.main import create_app

ADMIN_PASSWORD = "a-strong-test-password"


def make_settings(**overrides) -> Settings:
    values = {
        "database_url": "sqlite://",
        "admin_username": "admin",
        "admin_password": ADMIN_PASSWORD,
        "session_secret": "s" * 48,
        "bot_tokens": {"bot-a": "a" * 48, "bot-b": "b" * 48},
        "cookie_secure": False,
        "public_base_url": "https://crm.example.test",
    }
    return Settings(**{**values, **overrides})


@pytest.fixture
def client():
    with TestClient(create_app(make_settings())) as test_client:
        yield test_client


def csrf_from(html: str) -> str:
    return re.search(r'name="csrf_token" value="([^"]+)"', html).group(1)


def sign_in(
    client: TestClient, username: str = "admin", password: str = ADMIN_PASSWORD
) -> str:
    """Sign in and return the CSRF token used by authenticated forms."""
    page = client.get("/login")
    response = client.post(
        "/login",
        data={
            "username": username,
            "password": password,
            "csrf_token": csrf_from(page.text),
        },
        follow_redirects=False,
    )
    assert response.status_code == 303
    return csrf_from(client.get("/app").text)

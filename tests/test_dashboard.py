from __future__ import annotations

import re
import uuid
from datetime import UTC, datetime, timedelta

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.exc import SQLAlchemyError

from app.config import Settings
from app.main import _purge_expired_safely, create_app
from app.models import BotState


@pytest.fixture
def client():
    settings = Settings(
        database_url="sqlite://",
        admin_username="admin",
        admin_password="a-strong-test-password",
        session_secret="s" * 48,
        bot_tokens={"bot-a": "a" * 48, "bot-b": "b" * 48},
        cookie_secure=False,
    )
    with TestClient(create_app(settings)) as test_client:
        yield test_client


def sign_in(client: TestClient) -> None:
    page = client.get("/login")
    csrf_token = re.search(
        r'name="csrf_token" value="([^"]+)"', page.text
    ).group(1)
    response = client.post(
        "/login",
        data={
            "username": "admin",
            "password": "a-strong-test-password",
            "csrf_token": csrf_token,
        },
        follow_redirects=False,
    )
    assert response.status_code == 303


def post_event(
    client: TestClient,
    event_type: str,
    *,
    event_id: str | None = None,
    token: str = "a" * 48,
    extra: dict | None = None,
):
    payload = {
        "event_id": event_id or str(uuid.uuid4()),
        "bot_id": "bot-a",
        "event_type": event_type,
    }
    if event_type in {"start", "command", "button"}:
        payload["user_key"] = "a" * 64
    if event_type == "error":
        payload["error_type"] = "database_timeout"
    if extra:
        payload.update(extra)
    return client.post(
        "/api/events",
        json=payload,
        headers={"Authorization": f"Bearer {token}"},
    )


def test_dashboard_requires_login_and_health_is_public(client: TestClient):
    assert client.get("/healthz").json() == {"status": "ok"}
    response = client.get("/", follow_redirects=False)
    assert response.status_code == 303
    assert response.headers["location"] == "/login"


def test_ingestion_and_dashboard_aggregates_events(client: TestClient):
    start_id = str(uuid.uuid4())
    assert post_event(client, "start", event_id=start_id).status_code == 202
    assert post_event(client, "error").status_code == 202
    assert post_event(client, "message_in").status_code == 202
    assert post_event(client, "message_out").status_code == 202
    assert post_event(client, "heartbeat").status_code == 202

    # Retried event IDs are accepted but counted only once.
    assert post_event(client, "start", event_id=start_id).status_code == 202
    assert (
        post_event(client, "message_in", event_id=start_id).status_code == 409
    )

    sign_in(client)
    response = client.get("/")
    assert response.status_code == 200
    assert "Start events" in response.text
    assert "database_timeout" in response.text
    assert "status-online" in response.text
    assert "Mature activity rate" in response.text
    assert "a" * 64 not in response.text
    assert response.text.count("<polyline") == 4


def test_ingestion_rejects_bad_tokens_and_user_data(client: TestClient):
    assert post_event(client, "start", token="wrong").status_code == 401
    response = post_event(
        client,
        "start",
        extra={"user_id": 123456, "message_text": "private text"},
    )
    assert response.status_code == 422
    assert response.json() == {"detail": "Invalid request"}


def test_duplicate_event_id_rejects_changed_explicit_timestamp(client: TestClient):
    event_id = str(uuid.uuid4())
    occurred_at = datetime.now(UTC).isoformat()
    assert post_event(
        client,
        "start",
        event_id=event_id,
        extra={"occurred_at": occurred_at},
    ).status_code == 202

    retry = post_event(
        client,
        "start",
        event_id=event_id,
        extra={
            "occurred_at": (
                datetime.fromisoformat(occurred_at) + timedelta(seconds=1)
            ).isoformat()
        },
    )

    assert retry.status_code == 409


def test_future_heartbeat_does_not_advance_liveness_state(client: TestClient):
    future_time = (datetime.now(UTC) + timedelta(minutes=4)).isoformat()
    response = post_event(
        client,
        "heartbeat",
        extra={"occurred_at": future_time},
    )
    assert response.status_code == 202

    db_session = client.app.state.session_factory()
    try:
        state = db_session.get(BotState, "bot-a")
        assert state is not None
        last_heartbeat = state.last_heartbeat_at
        assert last_heartbeat is not None
        if last_heartbeat.tzinfo is None:
            last_heartbeat = last_heartbeat.replace(tzinfo=UTC)
        assert last_heartbeat <= datetime.now(UTC) + timedelta(seconds=1)
    finally:
        db_session.close()


def test_periodic_cleanup_retries_after_database_error(
    client: TestClient, monkeypatch, caplog
):
    import app.main as main_module

    original_purge = main_module._purge_expired
    attempts = 0

    def fail_once(db_session, now):
        nonlocal attempts
        attempts += 1
        if attempts == 1:
            raise SQLAlchemyError("temporary database failure")
        original_purge(db_session, now)

    monkeypatch.setattr(main_module, "_purge_expired", fail_once)

    assert not _purge_expired_safely(
        client.app.state.session_factory, datetime.now(UTC)
    )
    assert _purge_expired_safely(
        client.app.state.session_factory, datetime.now(UTC)
    )
    assert attempts == 2
    assert "will retry next cycle" in caplog.text


def test_stale_heartbeat_marks_bot_offline(client: TestClient):
    stale_time = (datetime.now(UTC) - timedelta(days=8)).isoformat()
    response = post_event(
        client,
        "heartbeat",
        extra={"occurred_at": stale_time},
    )
    assert response.status_code == 202

    sign_in(client)
    dashboard = client.get("/?days=7")
    assert "status-offline" in dashboard.text


def test_provisional_only_bot_is_not_shown_as_zero_percent_mature(client: TestClient):
    assert post_event(client, "start").status_code == 202
    sign_in(client)

    dashboard = client.get("/")

    assert "No mature start cohorts yet." in dashboard.text
    assert "0.0%</strong>" not in dashboard.text


def test_dashboard_renders_active_users_and_retention_cohorts(client: TestClient):
    start = datetime.now(UTC) - timedelta(days=10)
    assert post_event(
        client, "start", extra={"occurred_at": start.isoformat()}
    ).status_code == 202
    assert post_event(
        client,
        "command",
        extra={"occurred_at": (start + timedelta(days=1)).isoformat()},
    ).status_code == 202
    assert post_event(
        client,
        "button",
        extra={"occurred_at": (start + timedelta(days=7)).isoformat()},
    ).status_code == 202

    sign_in(client)
    dashboard = client.get("/")

    assert dashboard.status_code == 200
    assert "Active users" in dashboard.text
    assert "D1 return rate" in dashboard.text
    assert "D7 return rate" in dashboard.text
    assert "1 / 1" in dashboard.text
    assert "100.0%" in dashboard.text
    assert "a" * 64 not in dashboard.text


def test_activity_event_requires_hmac_key(client: TestClient):
    response = client.post(
        "/api/events",
        headers={"Authorization": "Bearer " + "a" * 48},
        json={
            "event_id": str(uuid.uuid4()),
            "bot_id": "bot-a",
            "event_type": "start",
        },
    )
    assert response.status_code == 422
    assert response.json() == {"detail": "Invalid request"}


def test_non_activity_event_rejects_hmac_key(client: TestClient):
    response = client.post(
        "/api/events",
        headers={"Authorization": "Bearer " + "a" * 48},
        json={
            "event_id": str(uuid.uuid4()),
            "bot_id": "bot-a",
            "event_type": "heartbeat",
            "user_key": "a" * 64,
        },
    )
    assert response.status_code == 422
    assert response.json() == {"detail": "Invalid request"}


def test_login_rejects_invalid_password(client: TestClient):
    page = client.get("/login")
    csrf_token = re.search(
        r'name="csrf_token" value="([^"]+)"', page.text
    ).group(1)
    response = client.post(
        "/login",
        data={
            "username": "admin",
            "password": "incorrect-password",
            "csrf_token": csrf_token,
        },
    )
    assert response.status_code == 401
    assert "Sign-in failed" in response.text
    assert client.get("/", follow_redirects=False).status_code == 303


def test_login_rate_limits_repeated_failures(client: TestClient):
    page = client.get("/login")
    csrf_token = re.search(
        r'name="csrf_token" value="([^"]+)"', page.text
    ).group(1)

    def attempt(password: str):
        return client.post(
            "/login",
            data={
                "username": "admin",
                "password": password,
                "csrf_token": csrf_token,
            },
            follow_redirects=False,
        )

    for _ in range(5):
        assert attempt("wrong-password").status_code == 401

    blocked = attempt("wrong-password")
    assert blocked.status_code == 429
    assert int(blocked.headers["Retry-After"]) > 0
    assert "Too many failed sign-in attempts" in blocked.text


def test_error_rate_metric_and_heartbeat_isolation(client: TestClient):
    assert post_event(client, "heartbeat").status_code == 202

    sign_in(client)
    empty_dashboard = client.get("/")
    assert empty_dashboard.status_code == 200
    assert "Error rate" in empty_dashboard.text
    assert "0 / 0 events" in empty_dashboard.text
    assert "No events yet" in empty_dashboard.text

    assert post_event(client, "start").status_code == 202
    assert post_event(client, "message_in").status_code == 202
    assert post_event(client, "message_out").status_code == 202
    assert post_event(client, "error").status_code == 202

    dashboard = client.get("/")
    assert dashboard.status_code == 200
    assert "25.0%" in dashboard.text
    assert "1 / 4 events" in dashboard.text
    assert "metric-alert" in dashboard.text

    other_bot = client.get("/?bot=bot-b")
    assert other_bot.status_code == 200
    assert "0 / 0 events" in other_bot.text


def test_error_rate_excludes_future_events_in_next_calendar_day(client, monkeypatch):
    import app.main as main_module

    report_now = datetime(2026, 12, 6, 23, 58, tzinfo=UTC)

    class FrozenDateTime(datetime):
        @classmethod
        def now(cls, tz=None):
            return report_now if tz is None else report_now.astimezone(tz)

    monkeypatch.setattr(main_module, "datetime", FrozenDateTime)

    future_error = report_now + timedelta(minutes=4)
    response = post_event(
        client,
        "error",
        extra={"occurred_at": future_error.isoformat()},
    )
    assert response.status_code == 202

    sign_in(client)
    dashboard = client.get("/")

    assert dashboard.status_code == 200
    assert "0 / 0 events" in dashboard.text
    assert "100.0%" not in dashboard.text


def test_line_chart_renders_points_for_all_days(client: TestClient):
    assert post_event(client, "start").status_code == 202
    sign_in(client)
    dashboard = client.get("/?days=7")
    assert dashboard.status_code == 200
    # 1 active chart (start_chart) with 7 daily points renders 7 circle elements.
    assert dashboard.text.count('<circle class="chart-point"') == 7

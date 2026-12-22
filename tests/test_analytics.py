from __future__ import annotations

import uuid
from datetime import UTC, datetime, timedelta

from sqlalchemy import inspect

from app.analytics import build_activity_report
from app.db import create_database, ensure_schema
from app.models import Event


def test_activity_report_deduplicates_and_respects_seven_day_window():
    engine, session_factory = create_database("sqlite://")
    ensure_schema(engine)
    session = session_factory()
    now = datetime(2026, 12, 5, 12, tzinfo=UTC)
    start_a = now - timedelta(days=20)
    start_b = now - timedelta(days=18)
    start_recent = now - timedelta(days=2)
    events = [
        Event(
            event_id=str(uuid.uuid4()),
            bot_id="bot-a",
            event_type="start",
            user_key="a" * 64,
            occurred_at=start_a,
        ),
        Event(
            event_id=str(uuid.uuid4()),
            bot_id="bot-a",
            event_type="start",
            user_key="a" * 64,
            occurred_at=start_a + timedelta(days=1),
        ),
        Event(
            event_id=str(uuid.uuid4()),
            bot_id="bot-a",
            event_type="command",
            user_key="a" * 64,
            occurred_at=start_a + timedelta(days=7),
        ),
        Event(
            event_id=str(uuid.uuid4()),
            bot_id="bot-a",
            event_type="start",
            user_key="b" * 64,
            occurred_at=start_b,
        ),
        Event(
            event_id=str(uuid.uuid4()),
            bot_id="bot-a",
            event_type="button",
            user_key="b" * 64,
            occurred_at=start_b + timedelta(days=7, seconds=1),
        ),
        Event(
            event_id=str(uuid.uuid4()),
            bot_id="bot-a",
            event_type="start",
            user_key="c" * 64,
            occurred_at=start_recent,
        ),
        Event(
            event_id=str(uuid.uuid4()),
            bot_id="bot-a",
            event_type="button",
            user_key="c" * 64,
            occurred_at=start_recent + timedelta(days=1),
        ),
        Event(
            event_id=str(uuid.uuid4()),
            bot_id="bot-b",
            event_type="start",
            user_key="a" * 64,
            occurred_at=start_a,
        ),
    ]
    session.add_all(events)
    session.commit()

    report = build_activity_report(session, now, "UTC")

    assert report["mature"]["started"] == 3
    assert report["mature"]["activated"] == 1
    assert report["mature"]["start_only"] == 2
    assert report["mature"]["rate"] == 33.3
    assert report["mature"]["command_users"] == 1
    assert report["mature"]["button_users"] == 0
    assert report["provisional"]["started"] == 1
    assert report["provisional"]["activated"] == 1
    assert report["provisional"]["rate"] == 100.0
    assert len(report["by_bot"]) == 2
    assert report["mature_has_data"] is True

    session.close()
    engine.dispose()


def test_user_key_isolation_by_bot_and_retention():
    engine, session_factory = create_database("sqlite://")
    ensure_schema(engine)
    session = session_factory()
    now = datetime(2026, 12, 5, 12, tzinfo=UTC)
    session.add_all(
        [
            Event(
                event_id=str(uuid.uuid4()),
                bot_id="bot-a",
                event_type="start",
                user_key="a" * 64,
                occurred_at=now - timedelta(days=10),
            ),
            Event(
                event_id=str(uuid.uuid4()),
                bot_id="bot-b",
                event_type="start",
                user_key="a" * 64,
                occurred_at=now - timedelta(days=10),
            ),
            Event(
                event_id=str(uuid.uuid4()),
                bot_id="bot-a",
                event_type="start",
                user_key="b" * 64,
                occurred_at=now - timedelta(days=31),
            ),
        ]
    )
    session.commit()

    report = build_activity_report(session, now, "UTC", selected_bot="bot-a")

    assert report["mature"]["started"] == 1
    assert [row["bot_id"] for row in report["by_bot"]] == ["bot-a"]

    session.close()
    engine.dispose()


def test_legacy_event_table_gets_additive_schema_migration():
    engine, _ = create_database("sqlite://")
    with engine.begin() as connection:
        connection.exec_driver_sql(
            """
            CREATE TABLE events (
                id INTEGER PRIMARY KEY,
                event_id VARCHAR(36) NOT NULL UNIQUE,
                bot_id VARCHAR(64) NOT NULL,
                event_type VARCHAR(16) NOT NULL,
                error_type VARCHAR(80),
                occurred_at TIMESTAMP NOT NULL
            )
            """
        )

    ensure_schema(engine)

    inspector = inspect(engine)
    columns = {column["name"] for column in inspector.get_columns("events")}
    indexes = {index["name"] for index in inspector.get_indexes("events")}
    assert "user_key" in columns
    assert "occurred_at_provided" in columns
    assert "ix_events_user_cohort" in indexes
    assert "ix_events_occurred_at" in indexes
    assert "bot_states" in inspector.get_table_names()
    engine.dispose()


def test_active_user_counts_and_exact_retention_windows():
    engine, session_factory = create_database("sqlite://")
    ensure_schema(engine)
    session = session_factory()
    now = datetime(2026, 12, 5, 12, tzinfo=UTC)
    start_a = now - timedelta(days=16)
    start_b = now - timedelta(days=16)
    start_c = now - timedelta(days=5)
    start_d = now - timedelta(days=1)

    def add_event(bot_id, user_key, event_type, occurred_at):
        session.add(
            Event(
                event_id=str(uuid.uuid4()),
                bot_id=bot_id,
                event_type=event_type,
                user_key=user_key,
                occurred_at=occurred_at,
            )
        )

    add_event("bot-a", "a" * 64, "start", start_a)
    add_event("bot-a", "a" * 64, "command", start_a + timedelta(days=1))
    add_event("bot-a", "a" * 64, "button", start_a + timedelta(days=7))
    add_event("bot-a", "b" * 64, "start", start_b)
    add_event("bot-a", "b" * 64, "command", start_b + timedelta(days=2))
    add_event("bot-a", "b" * 64, "button", start_b + timedelta(days=8))
    add_event("bot-a", "c" * 64, "start", start_c)
    add_event("bot-a", "c" * 64, "command", start_c + timedelta(hours=36))
    add_event("bot-a", "d" * 64, "start", start_d)
    add_event("bot-a", "d" * 64, "command", now - timedelta(hours=1))
    add_event("bot-a", "e" * 64, "command", now - timedelta(hours=2))
    add_event("bot-a", "e" * 64, "button", now - timedelta(hours=1))
    add_event("bot-b", "a" * 64, "command", now - timedelta(hours=1))
    session.commit()

    report = build_activity_report(session, now, "UTC")

    assert report["active_users"] == {"dau": 3, "wau": 4, "mau": 6}
    assert report["retention"]["d1"] == {
        "started": 3,
        "returned": 2,
        "rate": 66.7,
    }
    assert report["retention"]["d7"] == {
        "started": 2,
        "returned": 1,
        "rate": 50.0,
    }

    bot_a_report = build_activity_report(session, now, "UTC", selected_bot="bot-a")
    assert bot_a_report["active_users"] == {"dau": 2, "wau": 3, "mau": 5}
    assert bot_a_report["retention"]["d7"]["started"] == 2

    session.close()
    engine.dispose()


def test_dau_uses_configured_local_calendar_day():
    engine, session_factory = create_database("sqlite://")
    ensure_schema(engine)
    session = session_factory()
    now = datetime(2026, 12, 6, 7, 30, tzinfo=UTC)
    session.add_all(
        [
            Event(
                event_id=str(uuid.uuid4()),
                bot_id="bot-a",
                event_type="command",
                user_key="a" * 64,
                occurred_at=datetime(2026, 12, 5, 7, 59, tzinfo=UTC),
            ),
            Event(
                event_id=str(uuid.uuid4()),
                bot_id="bot-a",
                event_type="button",
                user_key="b" * 64,
                occurred_at=datetime(2026, 12, 5, 8, 0, tzinfo=UTC),
            ),
        ]
    )
    session.commit()

    report = build_activity_report(session, now, "America/Los_Angeles")

    assert report["active_users"] == {"dau": 1, "wau": 2, "mau": 2}

    session.close()
    engine.dispose()

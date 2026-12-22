from __future__ import annotations

from bisect import bisect_left
from collections import defaultdict
from datetime import UTC, datetime, timedelta
from datetime import time as datetime_time
from zoneinfo import ZoneInfo

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.models import Event

RETENTION_DAYS = 30
ACTIVITY_WINDOW = timedelta(days=7)
USER_ACTIVITY_TYPES = {"command", "button"}
RETENTION_WINDOWS = {
    "d1": (timedelta(days=1), timedelta(days=2)),
    "d7": (timedelta(days=7), timedelta(days=8)),
}


def _as_utc(value: datetime) -> datetime:
    if value.tzinfo is None:
        return value.replace(tzinfo=UTC)
    return value.astimezone(UTC)


def _empty_counts() -> dict[str, int | float | None]:
    return {
        "started": 0,
        "activated": 0,
        "start_only": 0,
        "command_users": 0,
        "button_users": 0,
        "rate": None,
    }


def _finish_counts(counts: dict[str, int | float | None]) -> None:
    started = int(counts["started"] or 0)
    activated = int(counts["activated"] or 0)
    counts["start_only"] = started - activated
    counts["rate"] = round(activated / started * 100, 1) if started else None


def _empty_retention_counts() -> dict[str, int | float | None]:
    return {"started": 0, "returned": 0, "rate": None}


def _finish_retention_counts(counts: dict[str, int | float | None]) -> None:
    started = int(counts["started"] or 0)
    returned = int(counts["returned"] or 0)
    counts["rate"] = round(returned / started * 100, 1) if started else None


def build_activity_report(
    db_session: Session,
    now: datetime,
    timezone_name: str,
    selected_bot: str = "all",
) -> dict[str, object]:
    now = _as_utc(now)
    retention_floor = now - timedelta(days=RETENTION_DAYS)
    bot_filter = selected_bot != "all"
    starters_query = (
        select(
            Event.bot_id,
            Event.user_key,
            func.min(Event.occurred_at).label("started_at"),
        )
        .where(
            Event.event_type == "start",
            Event.user_key.is_not(None),
            Event.occurred_at >= retention_floor,
            Event.occurred_at <= now,
        )
        .group_by(Event.bot_id, Event.user_key)
    )
    interactions_query = (
        select(Event.bot_id, Event.user_key, Event.occurred_at, Event.event_type)
        .where(
            Event.event_type.in_(USER_ACTIVITY_TYPES),
            Event.user_key.is_not(None),
            Event.occurred_at >= retention_floor,
            Event.occurred_at <= now,
        )
        .order_by(Event.bot_id, Event.user_key, Event.occurred_at)
    )
    if bot_filter:
        starters_query = starters_query.where(Event.bot_id == selected_bot)
        interactions_query = interactions_query.where(Event.bot_id == selected_bot)

    starters = list(db_session.execute(starters_query))
    interaction_rows = db_session.execute(interactions_query)
    interactions: dict[tuple[str, str], list[tuple[datetime, str]]] = defaultdict(list)
    for bot_id, user_key, occurred_at, event_type in interaction_rows:
        interactions[(bot_id, user_key)].append((_as_utc(occurred_at), event_type))

    timezone = ZoneInfo(timezone_name)
    first_day = retention_floor.astimezone(timezone).date()
    last_day = now.astimezone(timezone).date()
    day_count = (last_day - first_day).days + 1
    daily = {
        first_day + timedelta(days=offset): _empty_counts()
        for offset in range(day_count)
    }
    retention_daily = {
        cohort_day: {
            window_name: _empty_retention_counts()
            for window_name in RETENTION_WINDOWS
        }
        for cohort_day in daily
    }
    mature = _empty_counts()
    provisional = _empty_counts()
    retention = {
        window_name: _empty_retention_counts()
        for window_name in RETENTION_WINDOWS
    }
    per_bot: dict[
        str, dict[str, dict[str, int | float | None]]
    ] = defaultdict(lambda: {"mature": _empty_counts(), "provisional": _empty_counts()})

    local_day_start = datetime.combine(
        last_day, datetime_time.min, tzinfo=timezone
    ).astimezone(UTC)
    active_windows = {
        "dau": local_day_start,
        "wau": now - timedelta(days=7),
        "mau": retention_floor,
    }
    active_users: dict[str, set[tuple[str, str]]] = {
        window_name: set() for window_name in active_windows
    }
    for identity, user_interactions in interactions.items():
        interaction_times = [item[0] for item in user_interactions]
        for window_name, window_start in active_windows.items():
            if bisect_left(interaction_times, window_start) < len(interaction_times):
                active_users[window_name].add(identity)

    for bot_id, user_key, started_at in starters:
        started_at = _as_utc(started_at)
        is_mature = started_at + ACTIVITY_WINDOW <= now
        metric = mature if is_mature else provisional
        day_metric = daily.get(started_at.astimezone(timezone).date())
        bot_metric = per_bot[bot_id]["mature" if is_mature else "provisional"]
        metric["started"] = int(metric["started"] or 0) + 1
        bot_metric["started"] = int(bot_metric["started"] or 0) + 1
        if day_metric is not None and is_mature:
            day_metric["started"] = int(day_metric["started"] or 0) + 1

        user_interactions = interactions.get((bot_id, user_key), [])
        interaction_times = [item[0] for item in user_interactions]
        index = bisect_left(interaction_times, started_at)
        observed_until = min(started_at + ACTIVITY_WINDOW, now)
        action_types: set[str] = set()
        while (
            index < len(user_interactions)
            and user_interactions[index][0] <= observed_until
        ):
            action_types.add(user_interactions[index][1])
            index += 1

        for window_name, (
            window_start_offset,
            window_end_offset,
        ) in RETENTION_WINDOWS.items():
            window_end = started_at + window_end_offset
            if window_end > now:
                continue
            window_start = started_at + window_start_offset
            counts = retention[window_name]
            cohort_day_counts = retention_daily[
                started_at.astimezone(timezone).date()
            ][window_name]
            counts["started"] = int(counts["started"] or 0) + 1
            cohort_day_counts["started"] = (
                int(cohort_day_counts["started"] or 0) + 1
            )
            window_index = bisect_left(interaction_times, window_start)
            if (
                window_index < len(interaction_times)
                and interaction_times[window_index] < window_end
            ):
                counts["returned"] = int(counts["returned"] or 0) + 1
                cohort_day_counts["returned"] = (
                    int(cohort_day_counts["returned"] or 0) + 1
                )

        if action_types:
            metric["activated"] = int(metric["activated"] or 0) + 1
            bot_metric["activated"] = int(bot_metric["activated"] or 0) + 1
            if day_metric is not None and is_mature:
                day_metric["activated"] = int(day_metric["activated"] or 0) + 1
        if "command" in action_types:
            metric["command_users"] = int(metric["command_users"] or 0) + 1
            bot_metric["command_users"] = int(bot_metric["command_users"] or 0) + 1
        if "button" in action_types:
            metric["button_users"] = int(metric["button_users"] or 0) + 1
            bot_metric["button_users"] = int(bot_metric["button_users"] or 0) + 1

    _finish_counts(mature)
    _finish_counts(provisional)
    for counts in daily.values():
        _finish_counts(counts)
    for counts in retention.values():
        _finish_retention_counts(counts)
    for day_counts in retention_daily.values():
        for counts in day_counts.values():
            _finish_retention_counts(counts)
    for bot_counts in per_bot.values():
        for counts in bot_counts.values():
            _finish_counts(counts)

    daily_rows = [
        {
            "label": day.strftime("%b %d"),
            **counts,
        }
        for day, counts in sorted(daily.items())
    ]
    retention_daily_rows = [
        {
            "label": day.strftime("%b %d"),
            **counts,
        }
        for day, counts in sorted(retention_daily.items())
    ]
    return {
        "mature": mature,
        "provisional": provisional,
        "active_users": {
            window_name: len(users) for window_name, users in active_users.items()
        },
        "retention": retention,
        "retention_daily": retention_daily_rows,
        "daily": daily_rows,
        "by_bot": [
            {"bot_id": bot_id, **counts["mature"]}
            for bot_id, counts in sorted(per_bot.items())
        ],
        "mature_has_data": bool(mature["started"]),
    }

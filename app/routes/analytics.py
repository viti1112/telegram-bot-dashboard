from __future__ import annotations

from datetime import UTC, datetime, time, timedelta
from zoneinfo import ZoneInfo

from fastapi import APIRouter, Depends, Request
from sqlalchemy import func, select

from app.analytics import build_activity_report
from app.charts import comparison_bars, line_chart
from app.i18n import preferred_language, translator
from app.models import BotState, Event, User
from app.web import current_user, render

RETENTION_DAYS = 30
HEARTBEAT_TIMEOUT_SECONDS = 180


def _as_utc(value: datetime) -> datetime:
    if value.tzinfo is None:
        return value.replace(tzinfo=UTC)
    return value.astimezone(UTC)


def create_router() -> APIRouter:
    router = APIRouter()

    @router.get("/app/analytics")
    def analytics(
        request: Request,
        days: int = 7,
        bot: str = "all",
        user: User = Depends(current_user),
    ):
        settings = request.app.state.settings
        t = translator(preferred_language(request))
        if days not in {7, 30}:
            days = 7
        if bot != "all" and bot not in settings.bot_tokens:
            bot = "all"

        now = datetime.now(UTC)
        timezone = ZoneInfo(settings.display_timezone)
        local_now = now.astimezone(timezone)
        first_day = local_now.date() - timedelta(days=days - 1)
        start_local = datetime.combine(first_day, time.min, tzinfo=timezone)
        start_utc = start_local.astimezone(UTC)
        retention_floor = now - timedelta(days=RETENTION_DAYS)
        start_utc = max(start_utc, retention_floor)
        day_labels = [
            (first_day + timedelta(days=index)).strftime("%b %d")
            for index in range(days)
        ]
        date_index = {
            (first_day + timedelta(days=index)): index for index in range(days)
        }

        db_session = request.app.state.session_factory()
        try:
            chart_events_query = select(Event.event_type, Event.occurred_at).where(
                Event.occurred_at >= start_utc,
                Event.occurred_at <= now,
                Event.event_type != "heartbeat",
            )
            error_types_query = (
                select(Event.error_type, func.count().label("total"))
                .where(
                    Event.occurred_at >= start_utc,
                    Event.occurred_at <= now,
                    Event.event_type == "error",
                    Event.error_type.is_not(None),
                )
                .group_by(Event.error_type)
                .order_by(func.count().desc(), Event.error_type.asc())
                .limit(5)
            )
            recent_events_query = (
                select(
                    Event.bot_id,
                    Event.event_type,
                    Event.error_type,
                    Event.occurred_at,
                )
                .where(
                    Event.occurred_at >= start_utc,
                    Event.occurred_at <= now,
                    Event.event_type != "heartbeat",
                )
                .order_by(Event.occurred_at.desc())
                .limit(25)
            )
            if bot != "all":
                chart_events_query = chart_events_query.where(Event.bot_id == bot)
                error_types_query = error_types_query.where(Event.bot_id == bot)
                recent_events_query = recent_events_query.where(Event.bot_id == bot)

            chart_event_rows = list(db_session.execute(chart_events_query))
            starts_by_bot = dict(
                db_session.execute(
                    select(Event.bot_id, func.count())
                    .where(
                        Event.occurred_at >= start_utc,
                        Event.occurred_at <= now,
                        Event.event_type == "start",
                    )
                    .group_by(Event.bot_id)
                ).all()
            )
            error_types = [
                (error_type, int(count))
                for error_type, count in db_session.execute(error_types_query).all()
            ]
            recent_event_rows = list(db_session.execute(recent_events_query))
            bot_states = {
                state.bot_id: state
                for state in db_session.scalars(
                    select(BotState).where(
                        BotState.bot_id.in_(settings.bot_tokens)
                    )
                )
            }
            activity = build_activity_report(
                db_session,
                now,
                settings.display_timezone,
                selected_bot=bot,
            )
        finally:
            db_session.close()

        counts = {
            event_type: [0] * days
            for event_type in ("start", "error", "message_in", "message_out")
        }
        total_activity_events = 0

        for event_type, occurred_at in chart_event_rows:
            total_activity_events += 1
            local_date = _as_utc(occurred_at).astimezone(timezone).date()
            index = date_index.get(local_date)
            if index is not None and event_type in counts:
                counts[event_type][index] += 1

        recent_events: list[dict[str, str]] = [
            {
                "bot_id": bot_id,
                "event_type": event_type,
                "error_type": error_type or "",
                "time": _as_utc(occurred_at)
                .astimezone(timezone)
                .strftime("%b %d, %H:%M:%S"),
            }
            for bot_id, event_type, error_type, occurred_at in recent_event_rows
        ]
        total_errors = sum(counts["error"])
        error_rate = (
            round(total_errors / total_activity_events * 100, 1)
            if total_activity_events
            else None
        )

        bot_cards = []
        for bot_id in sorted(settings.bot_tokens):
            state = bot_states.get(bot_id)
            heartbeat = _as_utc(state.last_heartbeat_at) if state and state.last_heartbeat_at else None
            status = (
                "unknown"
                if heartbeat is None
                else (
                    "online"
                    if now - heartbeat <= timedelta(seconds=HEARTBEAT_TIMEOUT_SECONDS)
                    else "offline"
                )
            )
            latest = _as_utc(state.last_event_at) if state and state.last_event_at else None
            bot_cards.append(
                {
                    "bot_id": bot_id,
                    "status": status,
                    "heartbeat": (
                        heartbeat.astimezone(timezone).strftime("%b %d, %H:%M:%S")
                        if heartbeat
                        else t("b.no_heartbeat")
                    ),
                    "last_event": (
                        latest.astimezone(timezone).strftime("%b %d, %H:%M:%S")
                        if latest
                        else t("b.no_events")
                    ),
                }
            )

        return render(
            request,
            "app/analytics.html",
            {
                "bot_cards": bot_cards,
                "bots": sorted(settings.bot_tokens),
                "selected_bot": bot,
                "selected_days": days,
                "total_starts": sum(counts["start"]),
                "total_errors": total_errors,
                "total_activity_events": total_activity_events,
                "error_rate": error_rate,
                "total_messages": sum(counts["message_in"])
                + sum(counts["message_out"]),
                "start_chart": line_chart(list(zip(day_labels, counts["start"]))),
                "error_chart": line_chart(list(zip(day_labels, counts["error"]))),
                "inbound_chart": line_chart(
                    list(zip(day_labels, counts["message_in"]))
                ),
                "outbound_chart": line_chart(
                    list(zip(day_labels, counts["message_out"]))
                ),
                "activity": activity,
                "activity_chart": line_chart(
                    [
                        (row["label"], row["rate"] or 0)
                        for row in activity["daily"]
                        if row["started"] > 0
                    ],
                    max_scale=100,
                    has_data=activity["mature_has_data"],
                ),
                "activity_bars": comparison_bars(
                    [
                        (row["bot_id"], row["rate"] or 0)
                        for row in activity["by_bot"]
                        if row["started"] > 0
                    ],
                    max_scale=100,
                ),
                "retention_d1_chart": line_chart(
                    [
                        (row["label"], row["d1"]["rate"] or 0)
                        for row in activity["retention_daily"]
                        if row["d1"]["started"] > 0
                    ],
                    max_scale=100,
                    has_data=activity["retention"]["d1"]["started"] > 0,
                ),
                "retention_d7_chart": line_chart(
                    [
                        (row["label"], row["d7"]["rate"] or 0)
                        for row in activity["retention_daily"]
                        if row["d7"]["started"] > 0
                    ],
                    max_scale=100,
                    has_data=activity["retention"]["d7"]["started"] > 0,
                ),
                "bot_bars": comparison_bars(
                    [
                        (bot_id, starts_by_bot.get(bot_id, 0))
                        for bot_id in sorted(settings.bot_tokens)
                    ]
                ),
                "recent_events": recent_events,
                "error_types": error_types,
                "timezone": settings.display_timezone,
            },
            user=user,
        )

    return router

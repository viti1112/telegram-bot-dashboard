# Telegram bot dashboard — design

## Understanding

- A resume-worthy, team-accessible dashboard to monitor 1–5 Telegram bots.
- Show bot health, operational events, and aggregate `/start` activity.
- Do not store Telegram IDs, usernames, profiles, or message text.
- Existing bots currently produce logs only; they will need event instrumentation.
- Deploy the same Docker Compose setup on a VPS, home server, or personal computer.
- Best-effort availability is sufficient; dashboard interruptions must not stop bots.

## Assumptions

- Dashboard refresh and charts may update about once per minute.
- `/start` counts are event counts, not unique users; repeat starts count again.
- Display timestamps in a configurable timezone; store them in UTC.
- Detailed aggregated events are retained for 30 days.

## V1 design

### Dashboard

- Per-bot status cards: online/offline, last heartbeat, last event.
- `/start` events over time, filterable by bot and period.
- Comparison of `/start` event counts by bot.
- Errors over time, optionally grouped by error type.
- Inbound and outbound message counts over time, if bots can report them.
- Recent event feed for `/start`, errors, heartbeat, and message counters.

Do not show unique users, retention, or user-level history without changing the
privacy decision and introducing pseudonymous identifiers.

### Data flow and deployment

Run a dashboard web app, event-ingestion API, and PostgreSQL in Docker Compose.
Persist database files with a Docker volume. Each bot sends a small event payload containing a unique event UUID, its bot
identifier, event type, and timestamp; retries reuse the event UUID to avoid
double-counting. Do not send user IDs, usernames, or message content. Use a
separate secret for each bot and require administrator authentication for the
dashboard. V1 uses one shared administrator login; it does not provide
per-admin accounts or audit trails.

Bots send telemetry in the background so collection outages do not block bot
behavior. Use a bounded retry mechanism and make telemetry drops observable.
Mark a bot offline after three missed heartbeats at 60-second intervals. Keep
the Docker configuration portable across the intended hosts. Require HTTPS
when the dashboard is exposed outside a trusted local network.

### Validation

- Verify time-bucket counts and timezone display.
- Verify heartbeat staleness changes bot status.
- Verify invalid bot secrets and unauthenticated dashboard access are rejected.
- Verify data survives container restart and expired events are removed.
- Verify no user IDs, usernames, or message bodies are persisted.

## Decision log

| Decision | Alternatives | Reason |
|---|---|---|
| Store only aggregates/events, no user identifiers | Pseudonymous IDs; user-level history | Matches the privacy requirement and keeps v1 simple. |
| Count `/start` events, not unique users | Deduplicate users | Deduplication requires a persistent identifier. |
| Send bot events to an HTTP ingestion API | Parse logs; write directly to shared DB | Language-independent integration and a stable event contract. |
| Use Docker Compose with PostgreSQL | Host-specific deployment; SQLite | Portable setup and predictable concurrent writes. |
| Require a UUID event ID for ingestion | Accept at-least-once duplicate counts | Makes bounded retries idempotent without identifying users. |
| Best-effort, background telemetry | Block bot on dashboard failure | Monitoring must not disrupt bot functionality. |
| 30-day event retention and 60-second heartbeat | Longer retention; different interval | Reasonable initial defaults for the stated scale; adjustable later. |

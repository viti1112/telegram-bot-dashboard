# Telegram bot dashboard — design

## Understanding

- A resume-worthy, team-accessible dashboard to monitor 1–5 Telegram bots.
- Show bot health, operational events, and activity conversion after `/start`.
- Do not store raw Telegram IDs, usernames, profiles, or message text.
- Use per-bot HMAC pseudonyms only for aggregate user activity calculations.
- Existing bots currently produce logs only; they will need event instrumentation.
- The dashboard/API is in scope now; existing bot source code is not being integrated yet.
- Deploy the same Docker Compose setup on a VPS, home server, or personal computer.
- Best-effort availability is sufficient; dashboard interruptions must not stop bots.

## Assumptions

- Dashboard refresh and charts may update about once per minute.
- A user is counted once per bot in the selected cohort range, at their first `/start`.
- An active user sends a command or presses a callback button within seven days of `/start`.
- The main conversion rate includes only cohorts with a complete seven-day observation window.
- Display timestamps in a configurable timezone; store them in UTC.
- Pseudonymous events are retained for 30 days; this permits up to 23 days of mature cohorts
  in a 30-day report, with the latest seven days shown as provisional.
- HMAC is computed by each bot with a distinct secret; the secret is not sent to the dashboard.
- The ingestion API validates the HMAC key's format but cannot prove how the client derived it.
- Dashboard login allows five failed attempts per client in a rolling 15-minute window.

## V1 design

### Dashboard

- Per-bot status cards: online/offline, last heartbeat, last event.
- Activity funnel: unique users started, activated within seven days, and start-only.
- Activity percentage: activated users divided by users in mature `/start` cohorts.
- Daily conversion trend for mature cohorts; recent cohorts are shown separately as provisional.
- Command and button activity counts, filterable by bot.
- `/start` event counts over time, filterable by bot and period.
- Comparison of `/start` counts by bot.
- Errors over time, optionally grouped by error type.
- Inbound and outbound message counts over time, if bots can report them.
- Recent event feed for `/start`, errors, heartbeat, and message counters.

Do not show usernames or per-user histories. Activity pseudonyms are used only
to deduplicate and calculate aggregate metrics; they are not rendered in the UI.

### Data flow and deployment

Run a dashboard web app, event-ingestion API, and PostgreSQL in Docker Compose.
Persist database files with a Docker volume. Each bot sends a small event payload containing a unique event UUID, its bot
identifier, event type, timestamp, and—only for `start`, `command`, or `button`—
a 64-character HMAC-SHA-256 `user_key`. The bot computes this key from the
Telegram ID before sending the event. Retries reuse the event UUID to avoid
double-counting. Never send raw user IDs, usernames, or message content. Use a
separate API secret for each bot and require administrator authentication for
the dashboard. V1 uses one shared administrator login; it does not provide
per-admin accounts or audit trails.

For event retries, an explicit `occurred_at` value must be repeated exactly.
Events without a client-supplied timestamp remain idempotent on retry; the
database records whether the timestamp was supplied to distinguish these cases.
Future timestamps may be accepted within clock-skew tolerance but are clamped
to server time when updating bot liveness state.

Bots send telemetry in the background so collection outages do not block bot
behavior. Use a bounded retry mechanism and make telemetry drops observable.
Mark a bot offline after three missed heartbeats at 60-second intervals. Keep
the Docker configuration portable across the intended hosts. Require HTTPS
when the dashboard is exposed outside a trusted local network.
Login throttling stores only an HMAC of the client address in process memory.
Behind a reverse proxy, trust only its exact addresses for forwarded headers.
Multi-worker deployments must also enforce throttling at the proxy.

Bot health state is maintained separately from the retained event history so
the selected graph period cannot make a stale bot appear unknown. Expired
events are purged periodically; database failures are logged and retried on
the next cleanup cycle. Queries and cleanup use timestamp indexes.

### Activity cohort rules

For each bot and cohort date, count a pseudonymous user once at their first
`/start` in the selected reporting range. Count that user as activated if a
`command` or `button` event with the same per-bot key occurs within the next
seven days. The rate is activated users divided by started users. Do not include
cohorts younger than seven days in the main rate; show their observed counts
separately as provisional. With 30-day retention, a 30-day report can contain
at most 23 mature cohort dates.

The HMAC key is per bot and must remain stable while corresponding events are
retained. Rotating it starts a new pseudonymous identity history for that bot.
The API can only check that `user_key` is 64 lowercase hex characters; it
cannot verify HMAC derivation without receiving the secret or raw Telegram ID.
Use the reference client helper and test bot-side instrumentation before
production. This is pseudonymization, not anonymization.

### Active users and retention

Add DAU, WAU, and MAU using unique `(bot_id, user_key)` pairs with at least one
`command` or `button` event. DAU groups events by calendar date in the
configured display timezone. WAU and MAU use rolling 7-day and 30-day windows
ending at report time. `/start` alone does not count as activity. All-bot
totals sum per-bot counts, so the same person using multiple bots is counted
once per bot.

Add D1 and D7 retention by the user's first `/start` in the retained cohort
range. D1 activity is an event in `[start + 24 hours, start + 48 hours)`;
D7 activity is in `[start + 7 days, start + 8 days)`. A user is retained if
they have at least one command or button event in that interval. Include only
cohorts whose full interval has elapsed, and show retained-user count and
cohort size with each rate. Group cohort dates in the configured display
timezone; compare event timestamps in UTC.

Present DAU/WAU/MAU as KPI cards and D1/D7 as separate retention trends by
cohort start date. Keep the existing `/start`-to-activity conversion graph.
Do not add per-user views or new event fields; use the existing pseudonymous
events and indexes.

Do not show D30 retention while keeping 30-day event retention: there is not
enough retained history for a useful set of fully observed 30-day cohorts.
Adding D30 later requires an explicit retention-policy decision.

### Validation

- Verify time-bucket counts and timezone display.
- Verify heartbeat staleness changes bot status.
- Verify bot status is independent of the selected graph period.
- Verify invalid bot secrets and unauthenticated dashboard access are rejected.
- Verify data survives container restart and expired events are removed.
- Verify repeated `/start` events deduplicate by `user_key`.
- Verify the seven-day attribution boundary and immature cohort treatment.
- Verify keys do not link users across bots and are never rendered by the UI.
- Verify no raw user IDs, usernames, or message bodies are accepted or persisted.
- Verify failed login throttling, retryable retention cleanup, future-heartbeat
  clamping, and timestamp-sensitive event-ID idempotency.
- Verify DAU/WAU/MAU uniqueness and D1/D7 retention windows, maturity, and bot
  isolation.
- Verify runtime and development lock files install with hashes and CI scans
  runtime dependencies for known vulnerabilities.

## Decision log

| Decision | Alternatives | Reason |
|---|---|---|
| Store per-bot HMAC user keys for activity events; never store direct IDs | No user keys; raw IDs; global cross-bot key | Enables unique-user conversion while limiting identity linkage and stored data. |
| Define activity as a command or callback button within seven days of `/start` | Any message; unlimited conversion window | Measures an explicit interaction and gives cohorts a consistent observation period. |
| Show only mature cohorts in the main rate; recent cohorts are provisional | Treat incomplete cohorts as failures | Avoids understating conversion for users who have not had seven days to act. |
| Keep 30-day retention | Extend retention to 37 days | Preserves the existing privacy limit; 30-day reports show at most 23 mature cohort dates. |
| Compute HMAC on the bot before API submission | Send raw IDs for server-side hashing | Keeps raw Telegram IDs out of the dashboard API and database. |
| Send bot events to an HTTP ingestion API | Parse logs; write directly to shared DB | Language-independent integration and a stable event contract. |
| Use Docker Compose with PostgreSQL | Host-specific deployment; SQLite | Portable setup and predictable concurrent writes. |
| Require a UUID event ID for ingestion | Accept at-least-once duplicate counts | Makes bounded retries idempotent without identifying users. |
| Best-effort, background telemetry | Block bot on dashboard failure | Monitoring must not disrupt bot functionality. |
| 30-day event retention and 60-second heartbeat | Longer retention; different interval | Reasonable initial defaults for the stated scale; adjustable later. |
| Keep bot status outside expiring event rows | Recompute status from only the selected chart range | Preserves the last heartbeat and avoids period-dependent status. |
| Clamp future event times in bot state to server time | Let client clock skew extend liveness | Prevents a future-dated heartbeat from keeping a stopped bot online too long. |
| Persist whether `occurred_at` was supplied | Ignore timestamp differences on duplicate IDs; require timestamps for all events | Preserves optional timestamps and retry idempotency while detecting changed explicit payloads. |
| Apply in-process login throttling and trust only configured proxy addresses | Trust any forwarded address; rely only on a reverse proxy | Adds a baseline login defense without accepting spoofed forwarding headers. |
| Keep HMAC derivation in the bot client and document the verification boundary | Send raw IDs or HMAC secrets to the dashboard | Preserves the privacy boundary; client integration must use the shared helper. |
| Compute DAU/WAU/MAU and D1/D7 from existing `command`/`button` pseudonymous events | Add event fields or individual user histories | Adds useful usage and retention statistics without collecting more identity data. |
| Use exact D1/D7 post-start windows and require mature cohorts | Count activity in incomplete windows | Makes retention rates comparable and avoids penalizing cohorts without a full observation period. |
| Preserve 30-day retention and omit D30 | Extend pseudonymous data retention | Maintains the approved privacy limit; D30 needs a separate retention decision. |

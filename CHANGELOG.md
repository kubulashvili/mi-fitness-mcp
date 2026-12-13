# Changelog

## Unreleased

- added sleep: `sync_data` accepts `sleep`, and `query_sleep` returns each night and nap with
  bedtime, wake-up time and its time zone, minutes in bed, asleep and awake, minutes per stage,
  and the app's sleep score. Sessions come from the raw `sleep` key of
  `get_fitness_data_by_time`; the score comes from the `daily_report` rows of
  `get_aggregated_fitness_data_by_time` and is attached to the day's longest session. A failed
  score read leaves the sessions unscored rather than failing the sync. Rows marked deleted are
  skipped, and overlapping copies of one night keep the staged, longer one
- records uploaded late without `zone_name` take their time zone from `zone_offset`

## 0.1.0

- initial standalone `mi-fitness-mcp` repository
- Xiaomi auth via `userId + passToken`
- Mi Fitness cloud sync for steps, heart rate, calories, body measurements
- MCP tools for sync, summaries, heart rate, body measurements, coverage

### Backward-compatible improvement release

- preserved the `mi-fitness-mcp` CLI, its `serve`, `setup`, `doctor`, and `sync` subcommands, all
  existing MCP tool names/arguments, and `status: ok|error` response envelopes
- kept credentials in the system keyring, changed interactive token entry to a hidden prompt,
  masked account IDs, and removed tokens from diagnostics
- retained the Xiaomi RC4 drop-1024, SHA1 signature, and nonce wire protocol with golden vectors
- added robust global/EU region discovery and persisted the accepted Mi Fitness backend
- preserved existing SQLite tables and data through the versioned migration runner; added
  idempotent upserts, scoped sync watermarks, and configurable SQLite `busy_timeout`
- changed sync reporting to include per-type failures: partial success remains `ok`, while total
  failure returns `error`
- added official Xiaomi workout synchronization with rich metrics plus `query_workouts`,
  `summarize_workouts`, `get_workout_records`, and `compare_workout_periods`
- added a shared `RuntimeContext` for CLI and MCP lifecycle management, including deterministic
  adapter/client close paths
- marked legacy unused config keys as deprecated no-ops instead of removing them
- expanded CI to Python 3.11-3.13, offline HTTP tests, coverage reporting, root probe linting, and
  clean-wheel CLI smoke testing
- deferred sleep synchronization until a supported Xiaomi endpoint and payload contract are
  confirmed; sleep remains intentionally unadvertised

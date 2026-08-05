# Changelog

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

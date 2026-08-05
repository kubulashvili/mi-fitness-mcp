import sqlite3
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path

MigrationFunction = Callable[[sqlite3.Connection], None]


@dataclass(frozen=True)
class Migration:
    version: int
    apply: MigrationFunction
    destructive: bool = False


def _create_v1_schema(conn: sqlite3.Connection) -> None:
    statements = (
        """
        CREATE TABLE IF NOT EXISTS daily_activity (
            id TEXT PRIMARY KEY, provider TEXT NOT NULL, source_type TEXT NOT NULL,
            source_record_id TEXT, user_id TEXT NOT NULL, device_id TEXT,
            timezone TEXT DEFAULT 'UTC', collected_at TIMESTAMP,
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP, date TEXT NOT NULL,
            steps INTEGER NOT NULL DEFAULT 0, distance_m REAL NOT NULL DEFAULT 0,
            active_kcal REAL NOT NULL DEFAULT 0, total_kcal REAL, floors INTEGER,
            active_minutes INTEGER, UNIQUE(user_id, date, device_id)
        )
        """,
        """
        CREATE TABLE IF NOT EXISTS sleep_sessions (
            id TEXT PRIMARY KEY, provider TEXT NOT NULL, source_type TEXT NOT NULL,
            source_record_id TEXT, user_id TEXT NOT NULL, device_id TEXT,
            timezone TEXT DEFAULT 'UTC', collected_at TIMESTAMP,
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP, sleep_id TEXT NOT NULL,
            start_at TIMESTAMP NOT NULL, end_at TIMESTAMP NOT NULL,
            duration_minutes INTEGER NOT NULL, time_asleep_minutes INTEGER NOT NULL,
            time_awake_minutes INTEGER NOT NULL, sleep_score INTEGER,
            is_nap BOOLEAN DEFAULT FALSE, stages TEXT, UNIQUE(user_id, sleep_id)
        )
        """,
        """
        CREATE TABLE IF NOT EXISTS workouts (
            id TEXT PRIMARY KEY, provider TEXT NOT NULL, source_type TEXT NOT NULL,
            source_record_id TEXT, user_id TEXT NOT NULL, device_id TEXT,
            timezone TEXT DEFAULT 'UTC', collected_at TIMESTAMP,
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP, workout_id TEXT NOT NULL,
            activity_type TEXT NOT NULL, start_at TIMESTAMP NOT NULL,
            end_at TIMESTAMP NOT NULL, duration_minutes INTEGER NOT NULL,
            distance_m REAL, calories_kcal REAL, avg_heart_rate_bpm INTEGER,
            max_heart_rate_bpm INTEGER, avg_pace_sec_per_km REAL,
            max_pace_sec_per_km REAL, total_steps INTEGER,
            UNIQUE(user_id, workout_id)
        )
        """,
        """
        CREATE TABLE IF NOT EXISTS body_measurements (
            id TEXT PRIMARY KEY, provider TEXT NOT NULL, source_type TEXT NOT NULL,
            source_record_id TEXT, user_id TEXT NOT NULL, device_id TEXT,
            timezone TEXT DEFAULT 'UTC', collected_at TIMESTAMP,
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP, timestamp TIMESTAMP NOT NULL,
            weight_kg REAL NOT NULL, bmi REAL, body_fat_pct REAL,
            muscle_mass_kg REAL, water_pct REAL, bone_mass_kg REAL,
            visceral_fat_score INTEGER, basal_metabolism_kcal INTEGER,
            metabolic_age INTEGER, UNIQUE(user_id, timestamp, device_id)
        )
        """,
        """
        CREATE TABLE IF NOT EXISTS heart_rate_samples (
            id TEXT PRIMARY KEY, provider TEXT NOT NULL, source_type TEXT NOT NULL,
            source_record_id TEXT, user_id TEXT NOT NULL, device_id TEXT,
            timezone TEXT DEFAULT 'UTC', collected_at TIMESTAMP,
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP, timestamp TIMESTAMP NOT NULL,
            bpm INTEGER NOT NULL, sample_type TEXT NOT NULL,
            UNIQUE(user_id, timestamp, sample_type)
        )
        """,
        """
        CREATE TABLE IF NOT EXISTS sync_state (
            id INTEGER PRIMARY KEY AUTOINCREMENT, data_type TEXT NOT NULL UNIQUE,
            last_sync_at TIMESTAMP, last_record_timestamp TIMESTAMP,
            records_count INTEGER DEFAULT 0
        )
        """,
        "CREATE INDEX IF NOT EXISTS idx_activity_user_date ON daily_activity(user_id, date)",
        "CREATE INDEX IF NOT EXISTS idx_sleep_user_start ON sleep_sessions(user_id, start_at)",
        "CREATE INDEX IF NOT EXISTS idx_workouts_user_start ON workouts(user_id, start_at)",
        """
        CREATE INDEX IF NOT EXISTS idx_measurements_user_ts
        ON body_measurements(user_id, timestamp)
        """,
        """
        CREATE INDEX IF NOT EXISTS idx_heart_rate_user_ts
        ON heart_rate_samples(user_id, timestamp)
        """,
    )
    for statement in statements:
        conn.execute(statement)


def _scope_cloud_record_ids(conn: sqlite3.Connection) -> None:
    conn.execute(
        """
        UPDATE daily_activity
        SET id = 'mi_fitness_activity_' || user_id || '_' ||
            substr(id, length('mi_fitness_activity_') + 1)
        WHERE provider = 'mi_fitness'
          AND id LIKE 'mi_fitness_activity_%'
          AND id NOT LIKE 'mi_fitness_activity_' || user_id || '_%'
        """
    )
    conn.execute(
        """
        UPDATE body_measurements
        SET id = 'mi_fitness_weight_' || user_id || '_' ||
            substr(id, length('mi_fitness_weight_') + 1)
        WHERE provider = 'mi_fitness'
          AND id LIKE 'mi_fitness_weight_%'
          AND id NOT LIKE 'mi_fitness_weight_' || user_id || '_%'
        """
    )
    conn.execute(
        """
        UPDATE heart_rate_samples
        SET id = 'mi_fitness_hr_' || user_id || '_' ||
            substr(id, length('mi_fitness_hr_') + 1) || '_' || sample_type
        WHERE provider = 'mi_fitness'
          AND id LIKE 'mi_fitness_hr_%'
          AND id NOT LIKE 'mi_fitness_hr_' || user_id || '_%'
        """
    )


def _scope_sync_state(conn: sqlite3.Connection) -> None:
    conn.execute("ALTER TABLE sync_state RENAME TO sync_state_legacy")
    conn.execute(
        """
        CREATE TABLE sync_state (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            provider TEXT NOT NULL,
            user_id TEXT NOT NULL,
            data_type TEXT NOT NULL,
            last_sync_at TIMESTAMP,
            last_record_timestamp TIMESTAMP,
            records_count INTEGER DEFAULT 0,
            UNIQUE(provider, user_id, data_type)
        )
        """
    )
    conn.execute(
        """
        INSERT INTO sync_state (
            id, provider, user_id, data_type, last_sync_at,
            last_record_timestamp, records_count
        )
        SELECT id, 'mi_fitness', 'unknown', data_type, last_sync_at,
               last_record_timestamp, records_count
        FROM sync_state_legacy
        """
    )
    conn.execute("DROP TABLE sync_state_legacy")


def _add_record_metadata(conn: sqlite3.Connection) -> None:
    conn.execute("ALTER TABLE workouts ADD COLUMN metadata TEXT")
    conn.execute("ALTER TABLE heart_rate_samples ADD COLUMN metadata TEXT")


def _add_sync_outcome_state(conn: sqlite3.Connection) -> None:
    conn.execute("ALTER TABLE sync_state ADD COLUMN last_success_at TIMESTAMP")
    conn.execute("ALTER TABLE sync_state ADD COLUMN high_watermark TEXT")
    conn.execute("ALTER TABLE sync_state ADD COLUMN last_error TEXT")
    conn.execute(
        """
        UPDATE sync_state
        SET last_success_at = last_sync_at,
            high_watermark = last_record_timestamp
        """
    )


def _add_utc_and_local_dates(conn: sqlite3.Connection) -> None:
    conn.execute("ALTER TABLE body_measurements ADD COLUMN timestamp_utc TIMESTAMP")
    conn.execute("ALTER TABLE body_measurements ADD COLUMN local_date TEXT")
    conn.execute("ALTER TABLE heart_rate_samples ADD COLUMN timestamp_utc TIMESTAMP")
    conn.execute("ALTER TABLE heart_rate_samples ADD COLUMN local_date TEXT")


def _add_official_workout_metrics(conn: sqlite3.Connection) -> None:
    conn.execute("ALTER TABLE workouts ADD COLUMN sport_category TEXT")
    conn.execute("ALTER TABLE workouts ADD COLUMN extended_metrics TEXT")
    conn.execute("ALTER TABLE workouts ADD COLUMN raw_payload TEXT")


def _add_device_keys(conn: sqlite3.Connection) -> None:
    for table in ("daily_activity", "body_measurements"):
        conn.execute(f"ALTER TABLE {table} ADD COLUMN device_key TEXT NOT NULL DEFAULT ''")
        conn.execute(f"UPDATE {table} SET device_key = COALESCE(device_id, '')")

    conn.execute(
        """
        DELETE FROM daily_activity
        WHERE rowid IN (
            SELECT rowid
            FROM (
                SELECT rowid,
                       ROW_NUMBER() OVER (
                           PARTITION BY user_id, date, device_key
                           ORDER BY COALESCE(updated_at, created_at) DESC, rowid DESC
                       ) AS duplicate_rank
                FROM daily_activity
            )
            WHERE duplicate_rank > 1
        )
        """
    )
    conn.execute(
        """
        DELETE FROM body_measurements
        WHERE rowid IN (
            SELECT rowid
            FROM (
                SELECT rowid,
                       ROW_NUMBER() OVER (
                           PARTITION BY user_id, timestamp, device_key
                           ORDER BY COALESCE(updated_at, created_at) DESC, rowid DESC
                       ) AS duplicate_rank
                FROM body_measurements
            )
            WHERE duplicate_rank > 1
        )
        """
    )
    conn.execute(
        """
        CREATE UNIQUE INDEX idx_activity_business_key
        ON daily_activity(user_id, date, device_key)
        """
    )
    conn.execute(
        """
        CREATE UNIQUE INDEX idx_measurements_business_key
        ON body_measurements(user_id, timestamp, device_key)
        """
    )


def _add_workout_local_dates(conn: sqlite3.Connection) -> None:
    conn.execute("ALTER TABLE workouts ADD COLUMN local_date TEXT")
    conn.execute(
        """
        UPDATE workouts
        SET local_date = substr(start_at, 1, 10)
        WHERE local_date IS NULL
        """
    )
    conn.execute(
        """
        CREATE INDEX idx_workouts_user_local_date
        ON workouts(user_id, local_date)
        """
    )


MIGRATIONS: tuple[Migration, ...] = (
    Migration(1, _create_v1_schema),
    Migration(2, _scope_cloud_record_ids),
    Migration(3, _scope_sync_state, destructive=True),
    Migration(4, _add_record_metadata),
    Migration(5, _add_sync_outcome_state),
    Migration(6, _add_utc_and_local_dates),
    Migration(7, _add_official_workout_metrics),
    Migration(8, _add_device_keys, destructive=True),
    Migration(9, _add_workout_local_dates),
)
LATEST_SCHEMA_VERSION = MIGRATIONS[-1].version


def _backup_database(db_path: Path, target_version: int) -> Path:
    timestamp = datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ")
    backup_path = db_path.with_name(f"{db_path.name}.bak-v{target_version}-{timestamp}")
    with sqlite3.connect(db_path) as source, sqlite3.connect(backup_path) as backup:
        source.backup(backup)
    return backup_path


def _check_integrity(conn: sqlite3.Connection, phase: str) -> None:
    results = [str(row[0]) for row in conn.execute("PRAGMA integrity_check")]
    if results != ["ok"]:
        details = "; ".join(results) or "no result"
        raise sqlite3.DatabaseError(f"SQLite integrity check failed {phase}: {details}")


def run_migrations(
    conn: sqlite3.Connection,
    db_path: Path,
    migrations: Sequence[Migration] = MIGRATIONS,
) -> int:
    ordered_migrations = sorted(migrations, key=lambda item: item.version)
    supported_version = ordered_migrations[-1].version if ordered_migrations else 0
    conn.execute("BEGIN IMMEDIATE")
    try:
        current_version = int(conn.execute("PRAGMA user_version").fetchone()[0])
        if current_version > supported_version:
            raise RuntimeError(
                f"Database schema version {current_version} is newer than supported version "
                f"{supported_version}"
            )
        _check_integrity(conn, "before migrations")
        for migration in ordered_migrations:
            if migration.version <= current_version:
                continue
            if migration.destructive and db_path.exists() and db_path.stat().st_size:
                _backup_database(db_path, migration.version)
            migration.apply(conn)
            conn.execute(f"PRAGMA user_version = {migration.version}")
            current_version = migration.version
        _check_integrity(conn, "after migrations")
        conn.commit()
        return current_version
    except Exception:
        conn.rollback()
        raise

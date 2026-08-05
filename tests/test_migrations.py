import importlib
import sqlite3
import threading
from concurrent.futures import ThreadPoolExecutor

import pytest

from mi_fitness_mcp.storage import Database

migrations = importlib.import_module("mi_fitness_mcp.storage.migrations")


def test_current_schema_database_is_adopted_without_data_loss(tmp_path):
    db_path = tmp_path / "legacy.db"
    with sqlite3.connect(db_path) as conn:
        conn.execute(
            """
            CREATE TABLE daily_activity (
                id TEXT PRIMARY KEY, provider TEXT NOT NULL, source_type TEXT NOT NULL,
                source_record_id TEXT, user_id TEXT NOT NULL, device_id TEXT,
                timezone TEXT DEFAULT 'UTC', collected_at TIMESTAMP,
                created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP, date TEXT NOT NULL,
                steps INTEGER NOT NULL DEFAULT 0, distance_m REAL NOT NULL DEFAULT 0,
                active_kcal REAL NOT NULL DEFAULT 0, total_kcal REAL, floors INTEGER,
                active_minutes INTEGER, UNIQUE(user_id, date, device_id)
            )
            """
        )
        conn.execute(
            """
            INSERT INTO daily_activity (
                id, provider, source_type, user_id, date, steps, distance_m, active_kcal
            ) VALUES ('legacy', 'mi_fitness', 'cloud_session', 'user-1', '2025-01-01', 7, 5, 1)
            """
        )
        conn.commit()

    Database(db_path)

    with sqlite3.connect(db_path) as conn:
        assert conn.execute("PRAGMA user_version").fetchone()[0] == migrations.LATEST_SCHEMA_VERSION
        assert conn.execute("SELECT id, steps FROM daily_activity").fetchone() == ("legacy", 7)


def test_failed_migration_is_rolled_back(tmp_path):
    db_path = tmp_path / "rollback.db"
    with sqlite3.connect(db_path) as conn:
        conn.execute("CREATE TABLE marker (value TEXT)")
        conn.commit()

        def fail(connection: sqlite3.Connection) -> None:
            connection.execute("INSERT INTO marker VALUES ('not committed')")
            raise RuntimeError("boom")

        with pytest.raises(RuntimeError, match="boom"):
            migrations.run_migrations(conn, db_path, (migrations.Migration(1, fail),))

        assert conn.execute("PRAGMA user_version").fetchone()[0] == 0
        assert conn.execute("SELECT COUNT(*) FROM marker").fetchone()[0] == 0


def test_destructive_migration_creates_backup_first(tmp_path):
    db_path = tmp_path / "destructive.db"
    with sqlite3.connect(db_path) as conn:
        conn.execute("CREATE TABLE marker (value TEXT)")
        conn.execute("INSERT INTO marker VALUES ('preserved')")
        conn.commit()

        migrations.run_migrations(
            conn,
            db_path,
            (
                migrations.Migration(
                    1, lambda connection: connection.execute("DROP TABLE marker"), True
                ),
            ),
        )

    backups = list(tmp_path.glob("destructive.db.bak-v1-*"))
    assert len(backups) == 1
    with sqlite3.connect(backups[0]) as backup:
        assert backup.execute("SELECT value FROM marker").fetchone()[0] == "preserved"


def test_cloud_record_id_migration_preserves_rows_and_scopes_identity(tmp_path):
    db_path = tmp_path / "record-ids.db"
    with sqlite3.connect(db_path) as conn:
        migrations.run_migrations(conn, db_path, migrations.MIGRATIONS[:1])
        conn.execute(
            """
            INSERT INTO daily_activity (
                id, provider, source_type, user_id, date, steps, distance_m, active_kcal
            ) VALUES (?, 'mi_fitness', 'cloud_session', ?, '2025-04-01', 100, 80, 5)
            """,
            ("mi_fitness_activity_2025-04-01", "user-a"),
        )
        conn.execute(
            """
            INSERT INTO body_measurements (
                id, provider, source_type, user_id, timestamp, weight_kg
            ) VALUES (?, 'mi_fitness', 'cloud_session', ?, '2025-04-01T10:00:00', 70)
            """,
            ("mi_fitness_weight_10", "user-a"),
        )
        conn.execute(
            """
            INSERT INTO heart_rate_samples (
                id, provider, source_type, user_id, timestamp, bpm, sample_type
            ) VALUES (?, 'mi_fitness', 'cloud_session', ?, '2025-04-01T10:00:00', 60, 'passive')
            """,
            ("mi_fitness_hr_10", "user-a"),
        )
        conn.commit()

    Database(db_path)

    with sqlite3.connect(db_path) as conn:
        assert conn.execute("SELECT id, steps FROM daily_activity").fetchone() == (
            "mi_fitness_activity_user-a_2025-04-01",
            100,
        )
        assert conn.execute("SELECT id, weight_kg FROM body_measurements").fetchone() == (
            "mi_fitness_weight_user-a_10",
            70.0,
        )
        assert conn.execute("SELECT id, bpm FROM heart_rate_samples").fetchone() == (
            "mi_fitness_hr_user-a_10_passive",
            60,
        )


def test_sync_state_migration_preserves_legacy_state(tmp_path):
    db_path = tmp_path / "sync-state.db"
    with sqlite3.connect(db_path) as conn:
        migrations.run_migrations(conn, db_path, migrations.MIGRATIONS[:2])
        conn.execute(
            """
            INSERT INTO sync_state (
                data_type, last_sync_at, last_record_timestamp, records_count
            ) VALUES ('daily_activity', '2025-04-02', '2025-04-01', 8)
            """
        )
        conn.commit()

    db = Database(db_path)
    state = db.get_sync_state("daily_activity")

    assert state is not None
    assert state["provider"] == "mi_fitness"
    assert state["user_id"] == "unknown"
    assert state["last_record_timestamp"] == "2025-04-01"
    assert state["last_success_at"] == "2025-04-02"
    assert state["high_watermark"] == "2025-04-01"
    assert state["last_error"] is None
    assert state["records_count"] == 8


def test_timezone_migration_does_not_reinterpret_legacy_timestamps(tmp_path):
    db_path = tmp_path / "timezone.db"
    with sqlite3.connect(db_path) as conn:
        migrations.run_migrations(conn, db_path, migrations.MIGRATIONS[:5])
        conn.execute(
            """
            INSERT INTO body_measurements (
                id, provider, source_type, user_id, timestamp, weight_kg
            ) VALUES ('legacy-body', 'mi_fitness', 'cloud_session',
                      'user-1', '2025-04-01T07:00:00', 70)
            """
        )
        conn.commit()

    Database(db_path)

    with sqlite3.connect(db_path) as conn:
        row = conn.execute(
            """
            SELECT timestamp, timestamp_utc, local_date
            FROM body_measurements WHERE id = 'legacy-body'
            """
        ).fetchone()
    assert row == ("2025-04-01T07:00:00", None, None)


def test_workout_metrics_migration_preserves_existing_rows(tmp_path):
    db_path = tmp_path / "workouts.db"
    with sqlite3.connect(db_path) as conn:
        migrations.run_migrations(conn, db_path, migrations.MIGRATIONS[:6])
        conn.execute(
            """
            INSERT INTO workouts (
                id, provider, source_type, user_id, workout_id, activity_type,
                start_at, end_at, duration_minutes
            ) VALUES ('legacy-workout', 'mi_fitness', 'cloud_session', 'user-1',
                      'legacy-1', 'walking', '2025-04-01T10:00:00',
                      '2025-04-01T10:30:00', 30)
            """
        )
        conn.commit()

    Database(db_path)

    with sqlite3.connect(db_path) as conn:
        columns = {row[1] for row in conn.execute("PRAGMA table_info(workouts)")}
        row = conn.execute(
            "SELECT id, sport_category, extended_metrics, raw_payload FROM workouts"
        ).fetchone()
    assert {"sport_category", "extended_metrics", "raw_payload"} <= columns
    assert row == ("legacy-workout", None, None, None)


def test_device_key_migration_deduplicates_null_devices_preserving_freshest(tmp_path):
    db_path = tmp_path / "device-keys.db"
    with sqlite3.connect(db_path) as conn:
        migrations.run_migrations(conn, db_path, migrations.MIGRATIONS[:7])
        conn.executemany(
            """
            INSERT INTO daily_activity (
                id, provider, source_type, user_id, device_id, date,
                steps, distance_m, active_kcal, updated_at
            ) VALUES (?, 'mi_fitness', 'cloud_session', 'user-1', NULL,
                      '2025-04-01', ?, 80, 5, ?)
            """,
            (
                ("activity-old", 100, "2025-04-01T10:00:00"),
                ("activity-new", 200, "2025-04-01T11:00:00"),
            ),
        )
        conn.executemany(
            """
            INSERT INTO body_measurements (
                id, provider, source_type, user_id, device_id, timestamp,
                weight_kg, updated_at
            ) VALUES (?, 'mi_fitness', 'cloud_session', 'user-1', NULL,
                      '2025-04-01T07:00:00', ?, ?)
            """,
            (
                ("body-old", 70, "2025-04-01T10:00:00"),
                ("body-new", 71, "2025-04-01T11:00:00"),
            ),
        )
        conn.commit()

    Database(db_path)

    with sqlite3.connect(db_path) as conn:
        activity_rows = conn.execute(
            "SELECT id, steps, device_key FROM daily_activity"
        ).fetchall()
        body_rows = conn.execute(
            "SELECT id, weight_kg, device_key FROM body_measurements"
        ).fetchall()

    assert activity_rows == [("activity-new", 200, "")]
    assert body_rows == [("body-new", 71.0, "")]


def test_workout_local_date_migration_backfills_and_indexes_existing_rows(tmp_path):
    db_path = tmp_path / "workout-local-date.db"
    with sqlite3.connect(db_path) as conn:
        migrations.run_migrations(conn, db_path, migrations.MIGRATIONS[:8])
        conn.execute(
            """
            INSERT INTO workouts (
                id, provider, source_type, user_id, workout_id, activity_type,
                start_at, end_at, duration_minutes
            ) VALUES ('legacy-workout', 'mi_fitness', 'cloud_session', 'user-1',
                      'legacy-1', 'walking', '2025-04-01T23:30:00',
                      '2025-04-02T00:00:00', 30)
            """
        )
        conn.commit()

    Database(db_path)

    with sqlite3.connect(db_path) as conn:
        row = conn.execute(
            "SELECT id, local_date FROM workouts WHERE id = 'legacy-workout'"
        ).fetchone()
        indexes = {index[1] for index in conn.execute("PRAGMA index_list(workouts)")}

    assert row == ("legacy-workout", "2025-04-01")
    assert "idx_workouts_user_local_date" in indexes


def test_concurrent_database_opens_migrate_once_without_duplicate_columns(
    tmp_path, monkeypatch
):
    db_path = tmp_path / "concurrent.db"
    with sqlite3.connect(db_path) as conn:
        migrations.run_migrations(conn, db_path, migrations.MIGRATIONS[:8])

    barrier = threading.Barrier(2)
    original_connect = sqlite3.connect

    class SynchronizedConnection(sqlite3.Connection):
        def execute(self, sql, parameters=(), /):
            cursor = super().execute(sql, parameters)
            if sql.strip().lower() == "pragma user_version" and not self.in_transaction:
                barrier.wait(timeout=5)
            return cursor

    def synchronized_connect(*args, **kwargs):
        kwargs["factory"] = SynchronizedConnection
        return original_connect(*args, **kwargs)

    monkeypatch.setattr(sqlite3, "connect", synchronized_connect)

    with ThreadPoolExecutor(max_workers=2) as executor:
        futures = [executor.submit(Database, db_path) for _ in range(2)]
        databases = [future.result(timeout=10) for future in futures]

    assert len(databases) == 2
    with original_connect(db_path) as conn:
        assert conn.execute("PRAGMA user_version").fetchone()[0] == migrations.LATEST_SCHEMA_VERSION


def test_future_schema_version_is_rejected_clearly(tmp_path):
    db_path = tmp_path / "future.db"
    with sqlite3.connect(db_path) as conn:
        conn.execute("PRAGMA user_version = 999")

    with pytest.raises(
        RuntimeError,
        match=r"schema version 999 is newer than supported version \d+",
    ):
        Database(db_path)

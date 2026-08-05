from datetime import datetime
from typing import Any, cast

import pytest

from mi_fitness_mcp.models import (
    BodyMeasurement,
    DailyActivity,
    HeartRateSample,
    SleepSession,
    SleepStage,
    Workout,
)
from mi_fitness_mcp.services.sync_service import SyncService
from mi_fitness_mcp.storage import Database

storage = cast(Any, __import__("mi_fitness_mcp.storage", fromlist=["WriteOutcome"]))
WriteOutcome = storage.WriteOutcome


def _base_fields(record_id: str) -> dict[str, Any]:
    return {
        "id": record_id,
        "provider": "mi_fitness",
        "source_type": "cloud_session",
        "source_record_id": "source-1",
        "user_id": "user-1",
        "device_id": "device-1",
        "timezone": "UTC",
        "collected_at": datetime(2025, 4, 1, 1, 0),
    }


def _activity(steps: int = 100) -> DailyActivity:
    return DailyActivity(
        **_base_fields("activity-1"),
        date="2025-04-01",
        steps=steps,
        distance_m=80,
        active_kcal=5,
        total_kcal=200,
        floors=2,
        active_minutes=10,
    )


def test_upsert_distinguishes_insert_update_and_unchanged(tmp_path):
    db = Database(tmp_path / "outcomes.db")
    writer = cast(Any, db)
    original = _activity()

    assert writer.upsert_daily_activity(original) is WriteOutcome.INSERTED
    assert writer.upsert_daily_activity(original) is WriteOutcome.UNCHANGED
    assert writer.upsert_daily_activity(
        original.model_copy(update={"steps": 200})
    ) is WriteOutcome.UPDATED

    wrapper_record = original.model_copy(update={"id": "activity-2", "date": "2025-04-02"})
    assert db.insert_daily_activity(wrapper_record) is True
    assert db.insert_daily_activity(wrapper_record) is False


def test_daily_activity_updates_all_mutable_columns(tmp_path):
    db = Database(tmp_path / "activity.db")
    writer = cast(Any, db)
    original = _activity()
    updated = original.model_copy(
        update={
            "source_record_id": "source-2",
            "device_id": "device-2",
            "timezone": "Europe/Berlin",
            "collected_at": datetime(2025, 4, 2, 2, 0),
            "date": "2025-04-02",
            "steps": 200,
            "distance_m": 160,
            "active_kcal": 10,
            "total_kcal": 300,
            "floors": 4,
            "active_minutes": 20,
        }
    )

    writer.upsert_daily_activity(original)
    assert writer.upsert_daily_activity(updated) is WriteOutcome.UPDATED
    row = db.query_daily_activity("user-1", "2025-04-02", "2025-04-02")[0]

    assert row["source_record_id"] == "source-2"
    assert row["device_id"] == "device-2"
    assert row["timezone"] == "Europe/Berlin"
    assert row["collected_at"] == "2025-04-02T02:00:00"
    assert row["steps"] == 200
    assert row["distance_m"] == 160
    assert row["active_kcal"] == 10
    assert row["total_kcal"] == 300
    assert row["floors"] == 4
    assert row["active_minutes"] == 20


def test_daily_activity_upserts_null_device_by_business_key(tmp_path):
    db = Database(tmp_path / "activity-null-device.db")
    writer = cast(Any, db)
    original = _activity().model_copy(update={"device_id": None})
    replacement = original.model_copy(update={"id": "activity-2", "steps": 250})

    assert writer.upsert_daily_activity(original) is WriteOutcome.INSERTED
    assert writer.upsert_daily_activity(replacement) is WriteOutcome.UPDATED

    rows = db.query_daily_activity("user-1", "2025-04-01", "2025-04-01")
    assert len(rows) == 1
    assert rows[0]["steps"] == 250


def test_body_measurement_updates_all_mutable_columns(tmp_path):
    db = Database(tmp_path / "body.db")
    writer = cast(Any, db)
    original = BodyMeasurement(
        **_base_fields("body-1"),
        timestamp=datetime(2025, 4, 1, 7, 0),
        weight_kg=70,
        bmi=20,
        body_fat_pct=15,
        muscle_mass_kg=50,
        water_pct=55,
        bone_mass_kg=3,
        visceral_fat_score=5,
        basal_metabolism_kcal=1500,
        metabolic_age=30,
    )
    updated = original.model_copy(
        update={
            "source_record_id": "source-2",
            "device_id": "device-2",
            "timezone": "Asia/Tokyo",
            "collected_at": datetime(2025, 4, 2, 1, 0),
            "timestamp": datetime(2025, 4, 2, 7, 0),
            "weight_kg": 71,
            "bmi": 21,
            "body_fat_pct": 16,
            "muscle_mass_kg": 51,
            "water_pct": 56,
            "bone_mass_kg": 4,
            "visceral_fat_score": 6,
            "basal_metabolism_kcal": 1600,
            "metabolic_age": 31,
        }
    )

    writer.upsert_body_measurement(original)
    assert writer.upsert_body_measurement(updated) is WriteOutcome.UPDATED
    row = db.query_body_measurements("user-1", "2025-04-02", "2025-04-02")[0]

    for field, value in {
        "source_record_id": "source-2",
        "device_id": "device-2",
        "timezone": "Asia/Tokyo",
        "collected_at": "2025-04-02T01:00:00",
        "timestamp": "2025-04-02T07:00:00",
        "weight_kg": 71,
        "bmi": 21,
        "body_fat_pct": 16,
        "muscle_mass_kg": 51,
        "water_pct": 56,
        "bone_mass_kg": 4,
        "visceral_fat_score": 6,
        "basal_metabolism_kcal": 1600,
        "metabolic_age": 31,
    }.items():
        assert row[field] == value


def test_body_measurement_upserts_null_device_by_business_key(tmp_path):
    db = Database(tmp_path / "body-null-device.db")
    writer = cast(Any, db)
    original = BodyMeasurement(
        **_base_fields("body-1"),
        timestamp=datetime(2025, 4, 1, 7, 0),
        weight_kg=70,
    ).model_copy(update={"device_id": None})
    replacement = original.model_copy(update={"id": "body-2", "weight_kg": 71})

    assert writer.upsert_body_measurement(original) is WriteOutcome.INSERTED
    assert writer.upsert_body_measurement(replacement) is WriteOutcome.UPDATED

    rows = db.query_body_measurements("user-1", "2025-04-01", "2025-04-01")
    assert len(rows) == 1
    assert rows[0]["weight_kg"] == 71


def test_sleep_workout_and_heart_rate_update_previously_omitted_fields(tmp_path):
    db = Database(tmp_path / "sessions.db")
    writer = cast(Any, db)
    sleep = SleepSession(
        **_base_fields("sleep-1"),
        sleep_id="sleep-1",
        start_at=datetime(2025, 4, 1, 22, 0),
        end_at=datetime(2025, 4, 2, 6, 0),
        duration_minutes=480,
        time_asleep_minutes=450,
        time_awake_minutes=30,
        sleep_score=80,
        is_nap=False,
        stages=[SleepStage(stage="deep", minutes=100)],
    )
    workout = Workout(
        **_base_fields("workout-1"),
        workout_id="workout-1",
        activity_type="running",
        start_at=datetime(2025, 4, 1, 10, 0),
        end_at=datetime(2025, 4, 1, 11, 0),
        duration_minutes=60,
        distance_m=10000,
        calories_kcal=600,
        avg_heart_rate_bpm=150,
        max_heart_rate_bpm=180,
        avg_pace_sec_per_km=360,
        max_pace_sec_per_km=300,
        total_steps=10000,
    ).model_copy(update={"metadata": {"load": 100}})
    heart_rate = HeartRateSample(
        **_base_fields("heart-1"),
        timestamp=datetime(2025, 4, 1, 12, 0),
        bpm=70,
        sample_type="passive",
    ).model_copy(update={"metadata": {"source": "watch"}})

    writer.upsert_sleep_session(sleep)
    writer.upsert_workout(workout)
    writer.upsert_heart_rate_sample(heart_rate)
    assert writer.upsert_sleep_session(
        sleep.model_copy(update={"end_at": datetime(2025, 4, 2, 7, 0), "is_nap": True})
    ) is WriteOutcome.UPDATED
    assert writer.upsert_workout(
        workout.model_copy(
            update={
                "end_at": datetime(2025, 4, 1, 12, 0),
                "avg_pace_sec_per_km": 350,
                "max_pace_sec_per_km": 290,
                "total_steps": 11000,
                "metadata": {"load": 120},
            }
        )
    ) is WriteOutcome.UPDATED
    assert writer.upsert_heart_rate_sample(
        heart_rate.model_copy(
            update={"sample_type": "active", "metadata": {"source": "workout"}}
        )
    ) is WriteOutcome.UPDATED

    sleep_row = db.query_sleep_sessions("user-1", "2025-04-01", "2025-04-02")[0]
    workout_row = db.query_workouts("user-1", "2025-04-01", "2025-04-01")[0]
    heart_row = db.query_heart_rate_samples("user-1", "2025-04-01", "2025-04-01")[0]
    assert sleep_row["end_at"] == "2025-04-02T07:00:00"
    assert sleep_row["is_nap"] == 1
    assert workout_row["end_at"] == "2025-04-01T12:00:00"
    assert workout_row["avg_pace_sec_per_km"] == 350
    assert workout_row["max_pace_sec_per_km"] == 290
    assert workout_row["total_steps"] == 11000
    assert workout_row["metadata"] == '{"load": 120}'
    assert heart_row["sample_type"] == "active"
    assert heart_row["metadata"] == '{"source": "workout"}'


class _ActivityAdapter:
    def __init__(self, activity: DailyActivity):
        self.activity = activity

    def is_connected(self) -> bool:
        return True

    def get_user_id(self) -> str:
        return self.activity.user_id

    async def iter_daily_activity(self, start_date: str, end_date: str):
        yield self.activity


@pytest.mark.asyncio
async def test_sync_service_reports_exact_write_outcomes(tmp_path):
    db = Database(tmp_path / "sync-accounting.db")
    adapter = _ActivityAdapter(_activity())
    service = SyncService(cast(Any, adapter), db)

    inserted = await service.sync_data_type(
        "daily_activity", "2025-04-01", "2025-04-01"
    )
    unchanged = await service.sync_data_type(
        "daily_activity", "2025-04-01", "2025-04-01"
    )
    adapter.activity = _activity(steps=200)
    updated = await service.sync_data_type("daily_activity", "2025-04-01", "2025-04-01")

    assert (inserted["added"], inserted["updated"], inserted["skipped"]) == (1, 0, 0)
    assert (unchanged["added"], unchanged["updated"], unchanged["skipped"]) == (0, 0, 1)
    assert (updated["added"], updated["updated"], updated["skipped"]) == (0, 1, 0)

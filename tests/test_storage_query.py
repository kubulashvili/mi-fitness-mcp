from datetime import datetime
from typing import Any, cast

from mi_fitness_mcp.models import (
    BodyMeasurement,
    DailyActivity,
    HeartRateSample,
    SleepSession,
    SleepStage,
    Workout,
)
from mi_fitness_mcp.services.query_service import QueryService
from mi_fitness_mcp.storage import Database


def test_weight_series_uses_local_date_instead_of_utc_timestamp(tmp_path):
    db = Database(tmp_path / "weight-local-date.db")
    db.insert_body_measurement(
        BodyMeasurement(
            id="weight-local-day",
            provider="mi_fitness",
            source_type="cloud_session",
            source_record_id=None,
            user_id="u1",
            device_id=None,
            collected_at=None,
            timestamp=datetime(2025, 4, 2, 0, 30, 0),
            local_date="2025-04-01",
            weight_kg=80.0,
            bmi=None,
            body_fat_pct=None,
            muscle_mass_kg=None,
            water_pct=None,
            bone_mass_kg=None,
            visceral_fat_score=None,
            basal_metabolism_kcal=None,
            metabolic_age=None,
        )
    )

    series = QueryService(db, "u1").get_metric_series(
        "weight_kg", "2025-04-01", "2025-04-01", aggregation="latest"
    )

    assert series == [{"date": "2025-04-01", "value": 80.0}]


def test_storage_and_query_roundtrip(tmp_path):
    db = Database(tmp_path / "test.db")

    activity = DailyActivity(
        id="a1",
        provider="mi_fitness",
        source_type="cloud_session",
        source_record_id=None,
        user_id="u1",
        device_id=None,
        collected_at=None,
        date="2025-04-01",
        steps=1000,
        distance_m=800,
        active_kcal=50,
        total_kcal=None,
        floors=None,
        active_minutes=None,
    )
    hr = HeartRateSample(
        id="hr1",
        provider="mi_fitness",
        source_type="cloud_session",
        source_record_id=None,
        user_id="u1",
        device_id=None,
        collected_at=None,
        timestamp=datetime(2025, 4, 1, 12, 0, 0),
        local_date=None,
        bpm=70,
        sample_type="passive",
    )
    body = BodyMeasurement(
        id="w1",
        provider="mi_fitness",
        source_type="cloud_session",
        source_record_id=None,
        user_id="u1",
        device_id=None,
        collected_at=None,
        timestamp=datetime(2025, 4, 1, 7, 0, 0),
        local_date=None,
        weight_kg=101.5,
        bmi=28.0,
        body_fat_pct=None,
        muscle_mass_kg=None,
        water_pct=None,
        bone_mass_kg=None,
        visceral_fat_score=None,
        basal_metabolism_kcal=None,
        metabolic_age=None,
    )
    workout = Workout(
        id="workout-1",
        provider="mi_fitness",
        source_type="cloud_session",
        source_record_id="device-1:1743501600:outdoor_running",
        user_id="u1",
        device_id="device-1",
        collected_at=None,
        workout_id="device-1_1743501600_outdoor_running",
        local_date="2025-04-01",
        activity_type="outdoor_running",
        sport_category="running",
        start_at=datetime(2025, 4, 1, 10, 0, 0),
        end_at=datetime(2025, 4, 1, 11, 0, 0),
        duration_minutes=60,
        distance_m=10000,
        calories_kcal=650,
        avg_heart_rate_bpm=152,
        max_heart_rate_bpm=181,
        avg_pace_sec_per_km=360,
        max_pace_sec_per_km=285,
        total_steps=11200,
        extended_metrics={"train_effect": 3.8, "train_load": 132},
        raw_payload={"sid": "device-1", "value": "original"},
    )

    db.insert_daily_activity(activity)
    db.insert_heart_rate_sample(hr)
    db.insert_body_measurement(body)
    db.insert_workout(workout)

    query = QueryService(db, "u1")
    assert len(query.get_daily_summaries("2025-04-01", "2025-04-01")) == 1
    assert len(query.get_heart_rate_samples("2025-04-01", "2025-04-01")) == 1
    assert len(query.get_body_measurements("2025-04-01", "2025-04-01")) == 1
    workouts = query.get_workouts("2025-04-01", "2025-04-01")
    assert workouts[0]["sport_category"] == "running"
    assert workouts[0]["extended_metrics"]["train_load"] == 132
    assert workouts[0]["raw_payload"]["sid"] == "device-1"
    summary = query.summarize_workouts("2025-04-01", "2025-04-01")
    assert summary["totals"] == {
        "workout_count": 1,
        "duration_minutes": 60,
        "distance_m": 10000,
        "calories_kcal": 650,
    }
    assert summary["groups"]["outdoor_running"]["workout_count"] == 1
    records = query.get_workout_records("2025-04-01", "2025-04-01")
    assert records["records"]["longest_distance"]["value"] == 10000
    comparison = query.compare_workout_periods(
        "2025-03-01", "2025-03-31", "2025-04-01", "2025-04-30"
    )
    assert comparison["changes"]["workout_count"] == {"absolute": 1, "percent": None}


def test_identical_cloud_timestamps_stay_isolated_between_users(tmp_path):
    db = Database(tmp_path / "isolated.db")
    timestamp = datetime(2025, 4, 1, 7, 0, 0)

    for user_id, weight in (("user-a", 70.0), ("user-b", 80.0)):
        db.insert_body_measurement(
            BodyMeasurement(
                id=f"mi_fitness_weight_{user_id}_10",
                provider="mi_fitness",
                source_type="cloud_session",
                source_record_id=None,
                user_id=user_id,
                device_id=None,
                collected_at=None,
                timestamp=timestamp,
                local_date=None,
                weight_kg=weight,
                bmi=None,
                body_fat_pct=None,
                muscle_mass_kg=None,
                water_pct=None,
                bone_mass_kg=None,
                visceral_fat_score=None,
                basal_metabolism_kcal=None,
                metabolic_age=None,
            )
        )

    assert QueryService(db, "user-a").get_body_measurements(
        "2025-04-01", "2025-04-01"
    )[0]["weight_kg"] == 70.0
    assert QueryService(db, "user-b").get_body_measurements(
        "2025-04-01", "2025-04-01"
    )[0]["weight_kg"] == 80.0


def test_workout_queries_and_coverage_use_local_date(tmp_path):
    db = Database(tmp_path / "workout-local-date.db")
    workout = Workout(
        id="workout-near-midnight",
        provider="mi_fitness",
        source_type="cloud_session",
        source_record_id="device-1:1743564600:running",
        user_id="u1",
        device_id="device-1",
        timezone="America/New_York",
        collected_at=None,
        workout_id="device-1_1743564600_running",
        local_date="2025-04-01",
        activity_type="running",
        sport_category=None,
        start_at=datetime(2025, 4, 2, 3, 30),
        end_at=datetime(2025, 4, 2, 4, 0),
        duration_minutes=30,
        distance_m=None,
        calories_kcal=None,
        avg_heart_rate_bpm=None,
        max_heart_rate_bpm=None,
        avg_pace_sec_per_km=None,
        max_pace_sec_per_km=None,
        total_steps=None,
    )

    db.insert_workout(workout)

    assert len(db.query_workouts("u1", "2025-04-01", "2025-04-01")) == 1
    coverage = {item["data_type"]: item for item in db.get_data_coverage("u1")}
    assert coverage["workouts"] == {
        "data_type": "workouts",
        "first_date": "2025-04-01",
        "last_date": "2025-04-01",
        "days_with_data": 1,
    }


def test_weight_metric_series_reads_body_measurements_and_supports_latest(tmp_path):
    db = Database(tmp_path / "weights.db")
    for measurement_id, timestamp, weight in (
        ("w1", datetime(2025, 4, 1, 7), 80.0),
        ("w2", datetime(2025, 4, 7, 7), 79.5),
        ("w3", datetime(2025, 4, 30, 7), 78.0),
    ):
        db.insert_body_measurement(
            BodyMeasurement(
                id=measurement_id,
                provider="mi_fitness",
                source_type="cloud_session",
                source_record_id=None,
                user_id="u1",
                device_id=None,
                collected_at=None,
                timestamp=timestamp,
                local_date=None,
                weight_kg=weight,
                bmi=None,
                body_fat_pct=None,
                muscle_mass_kg=None,
                water_pct=None,
                bone_mass_kg=None,
                visceral_fat_score=None,
                basal_metabolism_kcal=None,
                metabolic_age=None,
            )
        )

    query = QueryService(db, "u1")

    assert query.get_metric_series("weight_kg", "2025-04-01", "2025-04-30") == [
        {"date": "2025-04-01", "value": 80.0},
        {"date": "2025-04-07", "value": 79.5},
        {"date": "2025-04-30", "value": 78.0},
    ]
    assert query.get_metric_series(
        "weight_kg", "2025-04-01", "2025-04-30", "week", "latest"
    ) == [
        {"date": "2025-03-31", "value": 80.0},
        {"date": "2025-04-07", "value": 79.5},
        {"date": "2025-04-28", "value": 78.0},
    ]
    assert query.get_metric_series(
        "weight_kg", "2025-04-01", "2025-04-30", "month", "latest"
    ) == [{"date": "2025-04-01", "value": 78.0}]


def test_weight_metric_series_applies_latest_at_day_granularity(tmp_path):
    db = Database(tmp_path / "daily-latest-weight.db")
    for measurement_id, device_id, timestamp, weight in (
        ("morning", "scale-1", datetime(2025, 4, 1, 7), 80.0),
        ("evening", "scale-2", datetime(2025, 4, 1, 20), 79.5),
    ):
        db.insert_body_measurement(
            BodyMeasurement(
                id=measurement_id,
                provider="mi_fitness",
                source_type="cloud_session",
                source_record_id=None,
                user_id="u1",
                device_id=device_id,
                collected_at=None,
                timestamp=timestamp,
                local_date="2025-04-01",
                weight_kg=weight,
                bmi=None,
                body_fat_pct=None,
                muscle_mass_kg=None,
                water_pct=None,
                bone_mass_kg=None,
                visceral_fat_score=None,
                basal_metabolism_kcal=None,
                metabolic_age=None,
            )
        )

    assert QueryService(db, "u1").get_metric_series(
        "weight_kg", "2025-04-01", "2025-04-01", "day", "latest"
    ) == [{"date": "2025-04-01", "value": 79.5}]


def test_sync_state_is_scoped_by_provider_user_and_data_type(tmp_path):
    db = Database(tmp_path / "sync-state.db")
    first = datetime(2025, 4, 1, 0, 0, 0)
    second = datetime(2025, 4, 2, 0, 0, 0)

    update_sync_state = cast(Any, db).update_sync_state
    get_sync_state = cast(Any, db).get_sync_state
    update_sync_state("daily_activity", first, "mi_fitness", "user-a")
    update_sync_state("daily_activity", second, "mi_fitness", "user-b")
    update_sync_state("daily_activity", second, "other", "user-a")

    assert get_sync_state("daily_activity", "mi_fitness", "user-a")[
        "last_record_timestamp"
    ] == first.isoformat()
    assert get_sync_state("daily_activity", "mi_fitness", "user-b")[
        "last_record_timestamp"
    ] == second.isoformat()
    assert get_sync_state("daily_activity", "other", "user-a")[
        "last_record_timestamp"
    ] == second.isoformat()


def test_database_applies_busy_timeout(tmp_path):
    db = Database(tmp_path / "busy-timeout.db", busy_timeout=1234)

    with db._get_connection() as connection:
        configured_timeout = connection.execute("PRAGMA busy_timeout").fetchone()[0]

    assert configured_timeout == 1234


def test_sleep_sessions_carry_their_time_zone_stages_and_nap_flag(tmp_path):
    db = Database(tmp_path / "sleep.db")
    db.upsert_sleep_session(
        SleepSession(
            id="sleep-1",
            provider="mi_fitness",
            source_type="cloud_session",
            user_id="u1",
            timezone="Europe/Tallinn",
            sleep_id="device-1_1735682400",
            start_at=datetime(2024, 12, 31, 22, 0),
            end_at=datetime(2025, 1, 1, 6, 32),
            duration_minutes=512,
            time_asleep_minutes=500,
            time_awake_minutes=12,
            sleep_score=89,
            stages=[SleepStage(stage="deep", minutes=140)],
        )
    )

    (session,) = QueryService(db, "u1").get_sleep_sessions("2024-12-31", "2024-12-31")

    assert session["timezone"] == "Europe/Tallinn"
    assert session["stages"] == [{"stage": "deep", "minutes": 140}]
    assert session["is_nap"] is False
    assert session["sleep_score"] == 89

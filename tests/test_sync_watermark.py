from typing import Any, cast

import pytest

from mi_fitness_mcp.models import DailyActivity
from mi_fitness_mcp.services.sync_service import SyncService
from mi_fitness_mcp.storage import Database


def _activity(date: str, steps: int = 100) -> DailyActivity:
    return DailyActivity(
        id=f"activity-{date}",
        provider="mi_fitness",
        source_type="cloud_session",
        source_record_id=None,
        user_id="user-1",
        device_id=None,
        timezone="UTC",
        collected_at=None,
        date=date,
        steps=steps,
        distance_m=80,
        active_kcal=5,
        total_kcal=None,
        floors=None,
        active_minutes=None,
    )


class ActivityAdapter:
    def __init__(self, records: list[DailyActivity]):
        self.records = records
        self.requests: list[tuple[str, str]] = []
        self.fail_after_first = False

    def is_connected(self) -> bool:
        return True

    def get_user_id(self) -> str:
        return "user-1"

    async def iter_daily_activity(self, start_date: str, end_date: str):
        self.requests.append((start_date, end_date))
        for index, record in enumerate(self.records):
            yield record
            if self.fail_after_first and index == 0:
                raise RuntimeError("partial fetch")


@pytest.mark.asyncio
async def test_daily_activity_uses_logical_date_watermark(tmp_path):
    db = Database(tmp_path / "daily.db")
    adapter = ActivityAdapter([_activity("2025-04-01")])
    service = SyncService(cast(Any, adapter), db)

    await service.sync_data_type("daily_activity", "2025-04-01", "2025-04-03")
    await service.sync_data_type("daily_activity", end_date="2025-04-04")

    assert adapter.requests == [
        ("2025-04-01", "2025-04-03"),
        ("2025-04-03", "2025-04-04"),
    ]
    state = cast(Any, db).get_sync_state("daily_activity", "mi_fitness", "user-1")
    assert state["high_watermark"] == "2025-04-04"
    assert state["last_record_timestamp"] == "2025-04-04"


@pytest.mark.asyncio
async def test_empty_success_updates_success_time_and_watermark(tmp_path):
    db = Database(tmp_path / "empty.db")
    adapter = ActivityAdapter([])
    service = SyncService(cast(Any, adapter), db)

    result = await service.sync_data_type(
        "daily_activity", "2025-04-01", "2025-04-02"
    )
    state = cast(Any, db).get_sync_state("daily_activity", "mi_fitness", "user-1")

    assert result["added"] == result["updated"] == result["skipped"] == 0
    assert state["last_success_at"] is not None
    assert state["high_watermark"] == "2025-04-02"
    assert state["records_count"] == 0
    assert state["last_error"] is None


@pytest.mark.asyncio
async def test_partial_failure_does_not_advance_watermark(tmp_path):
    db = Database(tmp_path / "partial.db")
    cast(Any, db).update_sync_success(
        "daily_activity", "2025-04-01", 10, "mi_fitness", "user-1"
    )
    adapter = ActivityAdapter([_activity("2025-04-02"), _activity("2025-04-03")])
    adapter.fail_after_first = True
    service = SyncService(cast(Any, adapter), db)

    with pytest.raises(RuntimeError, match="partial fetch"):
        await service.sync_data_type("daily_activity", end_date="2025-04-03")

    state = cast(Any, db).get_sync_state("daily_activity", "mi_fitness", "user-1")
    assert state["high_watermark"] == "2025-04-01"
    assert state["records_count"] == 10
    assert state["last_error"] == "partial fetch"
    assert db.query_daily_activity("user-1", "2025-04-02", "2025-04-02")[0]["steps"] == 100


@pytest.mark.asyncio
async def test_daily_activity_stats_are_exact_for_mixed_outcomes(tmp_path):
    db = Database(tmp_path / "stats.db")
    db.insert_daily_activity(_activity("2025-04-01"))
    db.insert_daily_activity(_activity("2025-04-02"))
    adapter = ActivityAdapter(
        [
            _activity("2025-04-01"),
            _activity("2025-04-02", steps=200),
            _activity("2025-04-03"),
        ]
    )
    service = SyncService(cast(Any, adapter), db)

    result = await service.sync_data_type(
        "daily_activity", "2025-04-01", "2025-04-03", force_full=True
    )

    assert (result["added"], result["updated"], result["skipped"]) == (1, 1, 1)
    state = cast(Any, db).get_sync_state("daily_activity", "mi_fitness", "user-1")
    assert state["records_count"] == 3

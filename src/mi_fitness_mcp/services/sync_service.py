"""Sync service for importing data from adapters to database."""

import asyncio
import logging
from collections.abc import AsyncIterator
from datetime import datetime
from typing import Any, cast

from ..adapters.base import DataAdapter
from ..auth import sanitize_diagnostic
from ..storage import Database, WriteOutcome

logger = logging.getLogger(__name__)


class SyncService:
    """Service for synchronizing data from adapters to local database."""

    def __init__(self, adapter: DataAdapter, db: Database):
        """Initialize sync service.

        Args:
            adapter: Data source adapter
            db: Database instance
        """
        self.adapter = adapter
        self.db = db

    async def _iterate_records(self, records: Any) -> AsyncIterator[Any]:
        if hasattr(records, "__aiter__"):
            async for record in records:
                yield record
            return

        for record in records:
            yield record

    def _record_outcome(self, outcome: WriteOutcome, counts: dict[str, int]) -> None:
        counts[outcome.value] += 1

    async def sync_data_type(
        self,
        data_type: str,
        start_date: str | None = None,
        end_date: str | None = None,
        force_full: bool = False,
    ) -> dict[str, Any]:
        """Synchronize a specific data type.

        Args:
            data_type: Type of data to sync (daily_activity, sleep, workouts, body_measurements)
            start_date: Start date (YYYY-MM-DD), defaults to 30 days ago
            end_date: End date (YYYY-MM-DD), defaults to today
            force_full: Force full sync ignoring last sync state

        Returns:
            Dict with sync statistics
        """
        if not self.adapter.is_connected():
            raise RuntimeError("Adapter not connected")

        # Get last sync state for incremental sync
        last_record_ts = None
        user_id = self.adapter.get_user_id() or "unknown"
        if not force_full:
            state = cast(Any, self.db).get_sync_state(data_type, "mi_fitness", user_id)
            if state and state.get("high_watermark"):
                high_watermark = state["high_watermark"]
                if data_type == "daily_activity":
                    start_date = high_watermark[:10]
                else:
                    last_record_ts = datetime.fromisoformat(high_watermark)

        if not end_date:
            end_date = datetime.now().strftime("%Y-%m-%d")
        if not start_date:
            start_date = last_record_ts.strftime("%Y-%m-%d") if last_record_ts else "2020-01-01"

        counts = {"inserted": 0, "updated": 0, "unchanged": 0}
        last_ts = None

        try:
            if data_type == "daily_activity":
                records = self.adapter.iter_daily_activity(start_date, end_date)
                async for activity in self._iterate_records(records):
                    self._record_outcome(self.db.upsert_daily_activity(activity), counts)
            elif data_type == "sleep":
                records = self.adapter.iter_sleep_sessions(start_date, end_date)
                async for sleep in self._iterate_records(records):
                    self._record_outcome(self.db.upsert_sleep_session(sleep), counts)
                    if last_ts is None or sleep.start_at > last_ts:
                        last_ts = sleep.start_at
            elif data_type == "workouts":
                records = self.adapter.iter_workouts(start_date, end_date)
                async for workout in self._iterate_records(records):
                    self._record_outcome(self.db.upsert_workout(workout), counts)
                    if last_ts is None or workout.start_at > last_ts:
                        last_ts = workout.start_at
            elif data_type == "body_measurements":
                records = self.adapter.iter_body_measurements(start_date, end_date)
                async for measurement in self._iterate_records(records):
                    self._record_outcome(self.db.upsert_body_measurement(measurement), counts)
                    if last_ts is None or measurement.timestamp > last_ts:
                        last_ts = measurement.timestamp
            elif data_type == "heart_rate":
                records = self.adapter.iter_heart_rate(start_date, end_date)
                async for sample in self._iterate_records(records):
                    self._record_outcome(self.db.upsert_heart_rate_sample(sample), counts)
                    if last_ts is None or sample.timestamp > last_ts:
                        last_ts = sample.timestamp
            else:
                raise ValueError(f"Unknown data type: {data_type}")
        except Exception as exc:
            error = sanitize_diagnostic(
                exc,
                user_id=user_id,
                pass_token=getattr(self.adapter, "pass_token", None),
            )
            cast(Any, self.db).update_sync_failure(
                data_type, error, "mi_fitness", user_id
            )
            raise

        high_watermark = end_date if data_type == "daily_activity" else None
        if last_ts is not None:
            high_watermark = last_ts.isoformat()
        cast(Any, self.db).update_sync_success(
            data_type,
            high_watermark,
            sum(counts.values()),
            "mi_fitness",
            user_id,
        )

        logger.info(
            f"Synced {data_type}: {counts['inserted']} added, {counts['updated']} updated, "
            f"range {start_date} to {end_date}"
        )

        return {
            "data_type": data_type,
            "added": counts["inserted"],
            "updated": counts["updated"],
            "skipped": counts["unchanged"],
            "start_date": start_date,
            "end_date": end_date,
        }

    def sync_data_type_sync(
        self,
        data_type: str,
        start_date: str | None = None,
        end_date: str | None = None,
        force_full: bool = False,
    ) -> dict[str, Any]:
        """Synchronous wrapper for sync_data_type.

        Use this when calling from synchronous code.
        """
        return asyncio.run(self.sync_data_type(data_type, start_date, end_date, force_full))

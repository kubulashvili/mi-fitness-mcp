from types import SimpleNamespace
from typing import Any, cast

import pytest

from mi_fitness_mcp import server


class _WorkoutQueryService:
    def get_workouts(self, *args, **kwargs):
        return [{"workout_id": "workout-1", "activity_type": "outdoor_running"}]

    def summarize_workouts(self, *args, **kwargs):
        return {"totals": {"workout_count": 1}}

    def get_workout_records(self, *args, **kwargs):
        return {"records": {"longest_distance": {"value": 10000}}}

    def compare_workout_periods(self, *args, **kwargs):
        return {"changes": {"workout_count": {"absolute": 1, "percent": None}}}


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("handler", "arguments", "data_key"),
    [
        (
            server._handle_query_workouts,
            {"start_date": "2025-04-01", "end_date": "2025-04-30"},
            "workouts",
        ),
        (
            server._handle_summarize_workouts,
            {"start_date": "2025-04-01", "end_date": "2025-04-30"},
            "totals",
        ),
        (
            server._handle_get_workout_records,
            {"start_date": "2025-04-01", "end_date": "2025-04-30"},
            "records",
        ),
        (
            server._handle_compare_workout_periods,
            {
                "first_start_date": "2025-03-01",
                "first_end_date": "2025-03-31",
                "second_start_date": "2025-04-01",
                "second_end_date": "2025-04-30",
            },
            "changes",
        ),
    ],
)
async def test_workout_tools_expose_query_and_analytics(
    monkeypatch, handler, arguments, data_key
):
    runtime = SimpleNamespace(query_service=_WorkoutQueryService())
    monkeypatch.setattr(server, "runtime", cast(Any, runtime))

    response = await handler(arguments)

    assert response["status"] == "ok"
    assert data_key in response["data"]

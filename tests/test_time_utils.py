import importlib
from datetime import UTC, datetime
from typing import Any, cast

import pytest

time_utils = cast(Any, importlib.import_module("mi_fitness_mcp.time_utils"))
api_window = time_utils.api_window
local_date_for_record = time_utils.local_date_for_record
utc_instant = time_utils.utc_instant


@pytest.mark.parametrize(
    ("timezone", "start", "end"),
    [
        ("Asia/Tashkent", 1743447600, 1743534000),
        ("America/New_York", 1743480000, 1743566400),
    ],
)
def test_api_window_handles_positive_and_negative_offsets(timezone, start, end):
    assert api_window("2025-04-01", "2025-04-01", timezone) == (start, end)


def test_local_date_can_cross_utc_midnight_in_both_directions():
    instant = int(datetime(2025, 4, 1, 23, 30, tzinfo=UTC).timestamp())

    assert local_date_for_record(instant, "UTC", 7200) == "2025-04-02"
    assert local_date_for_record(instant, "UTC", -7200) == "2025-04-01"
    assert utc_instant(instant) == datetime(2025, 4, 1, 23, 30, tzinfo=UTC)


def test_api_window_respects_dst_day_lengths():
    spring_start, spring_end = api_window("2025-03-09", "2025-03-09", "America/New_York")
    fall_start, fall_end = api_window("2025-11-02", "2025-11-02", "America/New_York")

    assert spring_end - spring_start == 23 * 60 * 60
    assert fall_end - fall_start == 25 * 60 * 60


def test_api_window_ends_at_exclusive_next_local_midnight():
    start, end = api_window("2025-04-01", "2025-04-02", "UTC")

    assert datetime.fromtimestamp(start, UTC) == datetime(2025, 4, 1, tzinfo=UTC)
    assert datetime.fromtimestamp(end, UTC) == datetime(2025, 4, 3, tzinfo=UTC)
    assert end - start == 2 * 24 * 60 * 60

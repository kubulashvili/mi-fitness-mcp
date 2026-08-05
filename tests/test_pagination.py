from datetime import UTC, datetime
from typing import Any, cast

import pytest

from mi_fitness_mcp.adapters.mi_fitness_cloud import MiFitnessCloudAdapter


async def _fetch_with_results(results, max_pages=100):
    adapter = cast(Any, MiFitnessCloudAdapter)(
        user_id="u1", pass_token="p1", max_pages=max_pages
    )
    requests = []

    async def fake_request(base_url, api_path, payload):
        requests.append(payload)
        return results.pop(0)

    adapter._request = fake_request
    items = await adapter._fetch_key("steps", "2025-04-01", "2025-04-01")
    return items, requests


@pytest.mark.asyncio
async def test_pagination_collects_multiple_pages():
    items, requests = await _fetch_with_results(
        [
            {"data_list": [{"id": 1}], "has_more": True, "next_key": "page-2"},
            {"data_list": [{"id": 2}], "has_more": False},
        ]
    )

    assert items == [{"id": 1}, {"id": 2}]
    assert "next_key" not in requests[0]
    assert requests[1]["next_key"] == "page-2"


@pytest.mark.asyncio
async def test_pagination_rejects_missing_cursor():
    with pytest.raises(RuntimeError, match="cursor is missing"):
        await _fetch_with_results([{"data_list": [], "has_more": True}])


@pytest.mark.asyncio
async def test_pagination_rejects_repeated_cursor():
    with pytest.raises(RuntimeError, match="cursor repeated"):
        await _fetch_with_results(
            [
                {"data_list": [], "has_more": True, "next_key": "same"},
                {"data_list": [], "has_more": True, "next_key": "same"},
            ]
        )


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "result",
    [
        [],
        {"data_list": {}, "has_more": False},
        {"data_list": [1], "has_more": False},
        {"data_list": [], "has_more": "yes"},
        {"data_list": [], "has_more": True, "next_key": 7},
    ],
)
async def test_pagination_rejects_malformed_results(result):
    with pytest.raises(RuntimeError, match="Mi Fitness"):
        await _fetch_with_results([result])


@pytest.mark.asyncio
async def test_pagination_stops_at_configured_max_pages():
    with pytest.raises(RuntimeError, match="exceeded max_pages"):
        await _fetch_with_results(
            [
                {"data_list": [{"id": 1}], "has_more": True, "next_key": "page-2"},
                {"data_list": [{"id": 2}], "has_more": True, "next_key": "page-3"},
            ],
            max_pages=2,
        )


@pytest.mark.asyncio
async def test_explicit_one_page_probe_does_not_follow_cursor(monkeypatch):
    adapter = MiFitnessCloudAdapter(user_id="u1", pass_token="p1")
    calls = []

    async def fake_request(base_url, api_path, payload):
        calls.append(payload)
        return {"data_list": [{"id": 1}], "has_more": True, "next_key": "page-2"}

    monkeypatch.setattr(adapter, "_request", fake_request)

    items = await cast(Any, adapter)._fetch_key(
        "steps", "2025-04-01", "2025-04-01", max_pages=1
    )

    assert items == [{"id": 1}]
    assert len(calls) == 1


@pytest.mark.asyncio
async def test_sport_records_use_30_day_chunks_and_cursor_pagination(monkeypatch):
    adapter = MiFitnessCloudAdapter(user_id="u1", pass_token="p1", region="de")
    responses = [
        {"sport_records": [{"id": 1}], "has_more": True, "next_key": "page-2"},
        {"sport_records": [{"id": 2}], "has_more": False},
        {"sport_records": [{"id": 3}], "has_more": False},
    ]
    calls = []

    async def fake_request(base_url, api_path, payload):
        calls.append((base_url, api_path, payload))
        return responses.pop(0)

    monkeypatch.setattr(adapter, "_request", fake_request)
    records = await cast(Any, adapter)._fetch_sport_records("2025-01-01", "2025-02-05")

    assert records == [{"id": 1}, {"id": 2}, {"id": 3}]
    assert [call[1] for call in calls] == [
        "/app/v1/data/get_sport_records_by_time",
        "/app/v1/data/get_sport_records_by_time",
        "/app/v1/data/get_sport_records_by_time",
    ]
    assert calls[0][0] == "https://de.hlth.io.mi.com"
    assert calls[0][2] == {
        "category": "",
        "start_time": int(datetime(2025, 1, 1, tzinfo=UTC).timestamp()),
        "end_time": int(datetime(2025, 1, 31, tzinfo=UTC).timestamp()),
        "reverse": True,
        "next_key": "",
        "limit": 20,
    }
    assert calls[1][2]["next_key"] == "page-2"
    assert calls[2][2]["start_time"] == int(datetime(2025, 1, 31, tzinfo=UTC).timestamp())
    assert calls[2][2]["end_time"] == int(datetime(2025, 2, 6, tzinfo=UTC).timestamp())

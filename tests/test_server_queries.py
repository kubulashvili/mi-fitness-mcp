import json
from collections.abc import Awaitable, Callable
from types import SimpleNamespace
from typing import Any, cast

import pytest
from mcp.types import CallToolResult, TextContent

from mi_fitness_mcp import server


class _Adapter:
    def get_available_data_types(self):
        return ["daily_activity", "workouts"]


class _SyncService:
    adapter = _Adapter()

    def __init__(self, failures: set[str]):
        self.failures = failures

    async def sync_data_type(self, data_type, **kwargs):
        if data_type in self.failures:
            raise RuntimeError(f"{data_type} failed")
        return {"added": 1, "updated": 2, "skipped": 3}


class _HeartRateQueryService:
    def __init__(self):
        self.limit: int | None = None

    def get_heart_rate_samples(self, **kwargs):
        self.limit = kwargs["limit"]
        return []


def _tool_payload(result: CallToolResult) -> dict[str, Any]:
    assert len(result.content) == 1
    content = result.content[0]
    assert isinstance(content, TextContent)
    return json.loads(content.text)


async def _call_tool(name: str, arguments: dict[str, Any]) -> CallToolResult:
    handler = cast(
        Callable[[str, dict[str, Any]], Awaitable[CallToolResult]],
        server.call_tool,
    )
    return await handler(name, arguments)


@pytest.mark.asyncio
async def test_sync_data_reports_partial_failures(monkeypatch):
    runtime = SimpleNamespace(
        adapter=None,
        sync_service=_SyncService({"workouts"}),
    )
    monkeypatch.setattr(server, "runtime", cast(Any, runtime))

    response = await server._handle_sync_data(
        {"data_types": ["daily_activity", "workouts"]}
    )

    assert response["status"] == "ok"
    assert response["data_types_synced"] == ["daily_activity"]
    assert response["failed_data_types"] == ["workouts"]
    assert response["errors"] == {"workouts": "Sync failed"}


@pytest.mark.asyncio
async def test_sync_data_returns_error_when_every_type_fails(monkeypatch):
    runtime = SimpleNamespace(
        adapter=None,
        sync_service=_SyncService({"daily_activity", "workouts"}),
    )
    monkeypatch.setattr(server, "runtime", cast(Any, runtime))

    response = await server._handle_sync_data(
        {"data_types": ["daily_activity", "workouts"]}
    )

    assert response["status"] == "error"
    assert response["data_types_synced"] == []
    assert response["failed_data_types"] == ["daily_activity", "workouts"]
    assert response["error"] == "All requested data types failed to sync"


@pytest.mark.asyncio
async def test_unknown_tool_sets_protocol_error():
    result = await _call_tool("does_not_exist", {})

    assert result.isError is True
    assert _tool_payload(result) == {
        "status": "error",
        "error": "Unknown tool: does_not_exist",
    }


@pytest.mark.asyncio
async def test_handler_exception_sets_protocol_error_without_details(monkeypatch, caplog):
    async def fail():
        raise ValueError("passToken=private-secret")

    monkeypatch.setattr(server, "_handle_get_profile", fail)

    result = await _call_tool("get_profile", {})

    assert result.isError is True
    assert _tool_payload(result) == {"status": "error", "error": "Internal error"}
    assert "private-secret" not in caplog.text


@pytest.mark.asyncio
async def test_sync_failure_returns_generic_error_without_internal_details(monkeypatch):
    runtime = SimpleNamespace(
        adapter=None,
        sync_service=_SyncService({"workouts"}),
    )
    monkeypatch.setattr(server, "runtime", cast(Any, runtime))

    response = await server._handle_sync_data({"data_types": ["daily_activity", "workouts"]})

    assert response["errors"] == {"workouts": "Sync failed"}


@pytest.mark.asyncio
async def test_total_sync_failure_sets_protocol_error(monkeypatch):
    runtime = SimpleNamespace(
        adapter=None,
        sync_service=_SyncService({"daily_activity", "workouts"}),
    )
    monkeypatch.setattr(server, "runtime", cast(Any, runtime))

    result = await _call_tool(
        "sync_data",
        {"data_types": ["daily_activity", "workouts"]},
    )

    assert result.isError is True
    assert _tool_payload(result)["status"] == "error"


@pytest.mark.asyncio
async def test_sync_data_schema_enumerates_supported_types():
    handler = cast(Callable[[], Awaitable[list[Any]]], server.list_tools)
    tools = {tool.name: tool for tool in await handler()}

    item_schema = tools["sync_data"].inputSchema["properties"]["data_types"]["items"]

    assert item_schema["enum"] == server.SYNC_DATA_TYPES
    assert "sleep" in item_schema["enum"]


class _SleepQueryService:
    def __init__(self):
        self.calls: list[dict[str, Any]] = []

    def get_sleep_sessions(self, **kwargs):
        self.calls.append(kwargs)
        return [{"sleep_id": "s1"}]


@pytest.mark.asyncio
async def test_query_sleep_passes_range_and_nap_choice(monkeypatch):
    query_service = _SleepQueryService()
    monkeypatch.setattr(server, "runtime", cast(Any, SimpleNamespace(query_service=query_service)))

    result = await _call_tool(
        "query_sleep",
        {"start_date": "2025-01-01", "end_date": "2025-01-07", "include_naps": False},
    )

    assert result.isError is False
    assert _tool_payload(result)["data"] == {"sessions": [{"sleep_id": "s1"}], "count": 1}
    assert query_service.calls == [
        {"start_date": "2025-01-01", "end_date": "2025-01-07", "include_naps": False}
    ]


@pytest.mark.asyncio
async def test_query_sleep_includes_naps_by_default(monkeypatch):
    query_service = _SleepQueryService()
    monkeypatch.setattr(server, "runtime", cast(Any, SimpleNamespace(query_service=query_service)))

    await _call_tool("query_sleep", {"start_date": "2025-01-01", "end_date": "2025-01-07"})

    assert query_service.calls[0]["include_naps"] is True


@pytest.mark.asyncio
async def test_query_heart_rate_accepts_limit_zero(monkeypatch):
    query_service = _HeartRateQueryService()
    runtime = SimpleNamespace(query_service=query_service)
    monkeypatch.setattr(server, "runtime", cast(Any, runtime))
    list_tools_handler = cast(Callable[[], Awaitable[list[Any]]], server.list_tools)
    tools = {tool.name: tool for tool in await list_tools_handler()}

    result = await _call_tool(
        "query_heart_rate",
        {"start_date": "2025-04-01", "end_date": "2025-04-01", "limit": 0},
    )

    limit_schema = tools["query_heart_rate"].inputSchema["properties"]["limit"]
    assert limit_schema.get("minimum", 0) == 0
    assert result.isError is False
    assert _tool_payload(result)["data"] == {"samples": [], "count": 0}
    assert query_service.limit == 0


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("arguments", "message"),
    [
        (
            {"start_date": "2025-04-31", "end_date": "2025-05-01"},
            "start_date must use YYYY-MM-DD format",
        ),
        (
            {"start_date": "2025-05-01", "end_date": "2025-04-01"},
            "start_date must not be after end_date",
        ),
        (
            {"start_date": "2025-04-01", "end_date": "2025-05-01", "limit": -1},
            "limit must be a non-negative integer",
        ),
    ],
)
async def test_heart_rate_rejects_invalid_dates_and_limit(monkeypatch, arguments, message):
    runtime = SimpleNamespace(query_service=object())
    monkeypatch.setattr(server, "runtime", cast(Any, runtime))

    result = await _call_tool("query_heart_rate", arguments)

    assert result.isError is True
    assert _tool_payload(result) == {"status": "error", "error": message}

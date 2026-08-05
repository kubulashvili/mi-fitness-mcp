import json
import sys
from collections.abc import Awaitable, Callable
from pathlib import Path
from typing import Any, cast

import pytest
from pydantic import ValidationError

from mi_fitness_mcp import main as cli
from mi_fitness_mcp import server
from mi_fitness_mcp.adapters.mi_fitness_cloud import MiFitnessCloudAdapter
from mi_fitness_mcp.models import QueryResponse
from mi_fitness_mcp.server import list_tools

SNAPSHOT_PATH = Path(__file__).parent / "snapshots" / "list_tools.json"


@pytest.mark.asyncio
async def test_list_tools_schema_matches_snapshot():
    expected = cast(list[dict[str, Any]], json.loads(SNAPSHOT_PATH.read_text(encoding="utf-8")))
    handler = cast(Callable[[], Awaitable[list[Any]]], list_tools)
    tools = await handler()
    actual = [tool.model_dump(by_alias=True, exclude_none=True) for tool in tools]

    assert actual == expected


@pytest.mark.asyncio
async def test_sleep_tools_are_not_advertised_without_verified_endpoint():
    handler = cast(Callable[[], Awaitable[list[Any]]], list_tools)
    tools = await handler()

    assert all("sleep" not in tool.name for tool in tools)
    assert all("sleep" not in tool.description.lower() for tool in tools)


@pytest.mark.asyncio
async def test_tool_registry_is_the_single_source_for_specs_and_handlers():
    handler = cast(Callable[[], Awaitable[list[Any]]], list_tools)
    advertised_tools = await handler()
    registry = server.TOOL_REGISTRY

    assert [definition.tool for definition in registry] == advertised_tools
    assert len({definition.tool.name for definition in registry}) == len(registry)
    assert all(callable(definition.handler) for definition in registry)


def test_sleep_is_not_advertised_as_an_available_cloud_data_type():
    adapter = MiFitnessCloudAdapter()

    assert "sleep" not in adapter.get_available_data_types()


def test_query_response_preserves_ok_and_error_statuses():
    ok = QueryResponse(status="ok", source="cache", data={"value": 1})
    error = QueryResponse(status="error", source="unknown", error="failed")

    assert ok.model_dump()["status"] == "ok"
    assert error.model_dump()["status"] == "error"

    with pytest.raises(ValidationError):
        QueryResponse.model_validate({"status": "partial", "source": "cache"})


def test_cli_help_preserves_entry_point_and_subcommands(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
):
    monkeypatch.setattr(sys, "argv", ["mi-fitness-mcp", "--help"])

    with pytest.raises(SystemExit) as exc_info:
        cli.main()

    assert exc_info.value.code == 0
    output = capsys.readouterr().out
    assert "usage: mi-fitness-mcp" in output
    for subcommand in ("serve", "setup", "doctor", "sync"):
        assert subcommand in output

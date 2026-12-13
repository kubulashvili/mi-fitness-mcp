"""MCP server implementation for Mi Fitness."""

import json
import logging
import uuid
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any, cast

from mcp.server import Server
from mcp.server.stdio import stdio_server
from mcp.types import CallToolResult, TextContent, Tool

from mi_fitness_mcp.auth import (
    load_mi_fitness_token,
    mask_account_id,
    sanitize_diagnostic,
)
from mi_fitness_mcp.config import load_config
from mi_fitness_mcp.models import ConnectionStatus, QueryResponse
from mi_fitness_mcp.runtime import RuntimeContext, create_runtime

logging.basicConfig(level=logging.INFO)
logger = logging.getLogger(__name__)

SYNC_DATA_TYPES = ["daily_activity", "heart_rate", "body_measurements", "workouts", "sleep"]

app = Server("mi-fitness-mcp")

runtime: RuntimeContext | None = None


class ToolValidationError(ValueError):
    """Safe validation error that can be returned to MCP clients."""


ToolHandler = Callable[[dict[str, Any]], Awaitable[dict[str, Any]]]


@dataclass(frozen=True)
class ToolDefinition:
    tool: Tool
    handler: ToolHandler


TOOL_REGISTRY: tuple[ToolDefinition, ...] = (
    ToolDefinition(
        tool=Tool(
            name="get_connection_status",
            description="Check connection status",
            inputSchema={"type": "object", "properties": {}},
        ),
        handler=lambda arguments: _handle_get_connection_status(),
    ),
    ToolDefinition(
        tool=Tool(
            name="sync_data",
            description="Synchronize Mi Fitness data",
            inputSchema={
                "type": "object",
                "properties": {
                    "data_types": {
                        "type": "array",
                        "items": {"type": "string", "enum": SYNC_DATA_TYPES},
                    },
                    "start_date": {"type": "string"},
                    "end_date": {"type": "string"},
                    "force_full_sync": {"type": "boolean"},
                },
            },
        ),
        handler=lambda arguments: _handle_sync_data(arguments),
    ),
    ToolDefinition(
        tool=Tool(
            name="get_profile",
            description="Get user profile information",
            inputSchema={"type": "object", "properties": {}},
        ),
        handler=lambda arguments: _handle_get_profile(),
    ),
    ToolDefinition(
        tool=Tool(
            name="get_daily_summary",
            description="Get daily activity summary",
            inputSchema={
                "type": "object",
                "properties": {
                    "date": {"type": "string"},
                    "start_date": {"type": "string"},
                    "end_date": {"type": "string"},
                },
            },
        ),
        handler=lambda arguments: _handle_get_daily_summary(arguments),
    ),
    ToolDefinition(
        tool=Tool(
            name="query_metric_series",
            description="Query metric series",
            inputSchema={
                "type": "object",
                "properties": {
                    "metric": {
                        "type": "string",
                        "enum": ["steps", "distance_m", "active_kcal", "weight_kg"],
                    },
                    "start_date": {"type": "string"},
                    "end_date": {"type": "string"},
                    "granularity": {"type": "string", "enum": ["day", "week", "month"]},
                    "aggregation": {
                        "type": "string",
                        "enum": ["sum", "avg", "min", "max", "latest"],
                    },
                },
                "required": ["metric", "start_date", "end_date"],
            },
        ),
        handler=lambda arguments: _handle_query_metric_series(arguments),
    ),
    ToolDefinition(
        tool=Tool(
            name="query_heart_rate",
            description="Query heart rate samples",
            inputSchema={
                "type": "object",
                "properties": {
                    "start_date": {"type": "string"},
                    "end_date": {"type": "string"},
                    "sample_type": {
                        "type": "string",
                        "enum": ["resting", "active", "passive", "workout"],
                    },
                    "limit": {"type": "integer", "minimum": 0},
                },
                "required": ["start_date", "end_date"],
            },
        ),
        handler=lambda arguments: _handle_query_heart_rate(arguments),
    ),
    ToolDefinition(
        tool=Tool(
            name="query_body_measurements",
            description="Query body measurements",
            inputSchema={
                "type": "object",
                "properties": {
                    "start_date": {"type": "string"},
                    "end_date": {"type": "string"},
                    "metrics": {
                        "type": "array",
                        "items": {
                            "type": "string",
                            "enum": [
                                "weight_kg",
                                "bmi",
                                "body_fat_pct",
                                "muscle_mass_kg",
                                "water_pct",
                            ],
                        },
                    },
                    "latest_only": {"type": "boolean"},
                },
                "required": ["start_date", "end_date"],
            },
        ),
        handler=lambda arguments: _handle_query_body_measurements(arguments),
    ),
    ToolDefinition(
        tool=Tool(
            name="query_sleep",
            description=(
                "Query sleep sessions: bedtime and wake-up (UTC, with the recording time "
                "zone), minutes in bed, asleep and awake, minutes per stage, the app's "
                "sleep score of the night, and whether it was a nap (sleep the band did "
                "not split into stages)"
            ),
            inputSchema={
                "type": "object",
                "properties": {
                    "start_date": {"type": "string"},
                    "end_date": {"type": "string"},
                    "include_naps": {"type": "boolean"},
                },
                "required": ["start_date", "end_date"],
            },
        ),
        handler=lambda arguments: _handle_query_sleep(arguments),
    ),
    ToolDefinition(
        tool=Tool(
            name="query_workouts",
            description="Query official Xiaomi workout sessions",
            inputSchema={
                "type": "object",
                "properties": {
                    "start_date": {"type": "string"},
                    "end_date": {"type": "string"},
                    "activity_types": {"type": "array", "items": {"type": "string"}},
                    "min_duration": {"type": "integer", "minimum": 0},
                    "min_distance_km": {"type": "number", "minimum": 0},
                },
                "required": ["start_date", "end_date"],
            },
        ),
        handler=lambda arguments: _handle_query_workouts(arguments),
    ),
    ToolDefinition(
        tool=Tool(
            name="summarize_workouts",
            description="Summarize workout volume by sport or ISO week",
            inputSchema={
                "type": "object",
                "properties": {
                    "start_date": {"type": "string"},
                    "end_date": {"type": "string"},
                    "group_by": {"type": "string", "enum": ["activity_type", "week"]},
                },
                "required": ["start_date", "end_date"],
            },
        ),
        handler=lambda arguments: _handle_summarize_workouts(arguments),
    ),
    ToolDefinition(
        tool=Tool(
            name="get_workout_records",
            description="Get personal workout records for a date range",
            inputSchema={
                "type": "object",
                "properties": {
                    "start_date": {"type": "string"},
                    "end_date": {"type": "string"},
                    "activity_type": {"type": "string"},
                },
                "required": ["start_date", "end_date"],
            },
        ),
        handler=lambda arguments: _handle_get_workout_records(arguments),
    ),
    ToolDefinition(
        tool=Tool(
            name="compare_workout_periods",
            description="Compare workout totals between two date ranges",
            inputSchema={
                "type": "object",
                "properties": {
                    "first_start_date": {"type": "string"},
                    "first_end_date": {"type": "string"},
                    "second_start_date": {"type": "string"},
                    "second_end_date": {"type": "string"},
                },
                "required": [
                    "first_start_date",
                    "first_end_date",
                    "second_start_date",
                    "second_end_date",
                ],
            },
        ),
        handler=lambda arguments: _handle_compare_workout_periods(arguments),
    ),
    ToolDefinition(
        tool=Tool(
            name="get_data_coverage",
            description="Get data coverage",
            inputSchema={
                "type": "object",
                "properties": {"data_types": {"type": "array", "items": {"type": "string"}}},
            },
        ),
        handler=lambda arguments: _handle_get_data_coverage(arguments),
    ),
)


@app.list_tools()
async def list_tools() -> list[Tool]:
    return [definition.tool for definition in TOOL_REGISTRY]


@app.call_tool()
async def call_tool(name: str, arguments: dict[str, Any]) -> CallToolResult:
    try:
        definition = next(
            (definition for definition in TOOL_REGISTRY if definition.tool.name == name),
            None,
        )
        if definition is None:
            result = {"status": "error", "error": f"Unknown tool: {name}"}
        else:
            result = await definition.handler(arguments)
        return CallToolResult(
            content=[TextContent(type="text", text=json.dumps(result, default=str))],
            isError=result.get("status") == "error",
        )
    except ToolValidationError as error:
        result = {"status": "error", "error": str(error)}
        return CallToolResult(
            content=[TextContent(type="text", text=json.dumps(result))],
            isError=True,
        )
    except Exception as error:
        logger.error("Mi Fitness tool error while handling %s: %s", name, type(error).__name__)
        result = {"status": "error", "error": "Internal error"}
        return CallToolResult(
            content=[TextContent(type="text", text=json.dumps(result))],
            isError=True,
        )


async def _handle_get_connection_status() -> dict[str, Any]:
    current_runtime = runtime
    if not current_runtime or current_runtime.config.mode == "not_configured":
        return ConnectionStatus(
            mode="not_configured", connected=False, message="Server not configured."
        ).model_dump()

    current_adapter = current_runtime.adapter
    connected = current_adapter is not None and current_adapter.is_connected()
    last_sync = None
    available_types = []
    user_id = current_adapter.get_user_id() if current_adapter else "unknown"
    for data_type in SYNC_DATA_TYPES:
        state = cast(Any, current_runtime.db).get_sync_state(
            data_type, "mi_fitness", user_id or "unknown"
        )
        if state and state.get("last_sync_at"):
            available_types.append(data_type)
            sync_time = datetime.fromisoformat(state["last_sync_at"])
            if last_sync is None or sync_time > last_sync:
                last_sync = sync_time
    return ConnectionStatus(
        mode=current_runtime.config.mode,
        connected=connected,
        last_sync_at=last_sync,
        available_data_types=available_types,
        account_id_masked=mask_account_id(
            current_adapter.get_user_id() if current_adapter else None
        ),
    ).model_dump()


async def _handle_sync_data(arguments: dict[str, Any]) -> dict[str, Any]:
    current_runtime = runtime
    if not current_runtime or not current_runtime.sync_service:
        return {"status": "error", "error": "Sync service not initialized"}
    sync_service = current_runtime.sync_service
    _validate_date_range(arguments.get("start_date"), arguments.get("end_date"))
    data_types = arguments.get("data_types") or sync_service.adapter.get_available_data_types()
    unsupported_types = [data_type for data_type in data_types if data_type not in SYNC_DATA_TYPES]
    if unsupported_types:
        raise ToolValidationError(f"Unsupported data types: {', '.join(unsupported_types)}")
    sync_id = str(uuid.uuid4())
    started_at = datetime.now(UTC)
    total_added = 0
    total_updated = 0
    total_skipped = 0
    types_synced = []
    failed_data_types = []
    errors = {}
    for data_type in data_types:
        try:
            result = await sync_service.sync_data_type(
                data_type=data_type,
                start_date=arguments.get("start_date"),
                end_date=arguments.get("end_date"),
                force_full=arguments.get("force_full_sync", False),
            )
            total_added += result.get("added", 0)
            total_updated += result.get("updated", 0)
            total_skipped += result.get("skipped", 0)
            types_synced.append(data_type)
        except Exception as error:
            current_adapter = current_runtime.adapter
            user_id = current_adapter.get_user_id() if current_adapter else None
            pass_token = getattr(current_adapter, "pass_token", None) if current_adapter else None
            diagnostic = sanitize_diagnostic(error, user_id=user_id, pass_token=pass_token)
            logger.error("Failed to sync %s: %s", data_type, diagnostic)
            failed_data_types.append(data_type)
            errors[data_type] = "Sync failed"
    finished_at = datetime.now(UTC)
    response = {
        "status": "ok" if types_synced else "error",
        "sync_id": sync_id,
        "started_at": started_at.isoformat(),
        "finished_at": finished_at.isoformat(),
        "records_added": total_added,
        "records_updated": total_updated,
        "records_skipped": total_skipped,
        "data_types_synced": types_synced,
        "failed_data_types": failed_data_types,
        "errors": errors,
    }
    if not types_synced:
        response["error"] = "All requested data types failed to sync"
    return response


async def _handle_get_profile() -> dict[str, Any]:
    current_runtime = runtime
    current_adapter = current_runtime.adapter if current_runtime else None
    if not current_runtime or not current_adapter or not current_adapter.is_connected():
        return {"status": "error", "error": "Not connected to data source"}
    return QueryResponse(
        status="ok",
        source=(
            "mi_fitness_cloud"
            if current_runtime.config.mode == "mi_fitness_cloud"
            else "unknown"
        ),
        data={
            "profile": {
                "user_id": mask_account_id(current_adapter.get_user_id()) or "unknown",
                "timezone": current_runtime.config.timezone,
                "devices": [],
            }
        },
    ).model_dump()


async def _handle_get_daily_summary(arguments: dict[str, Any]) -> dict[str, Any]:
    if not runtime:
        return {"status": "error", "error": "Query service not initialized"}
    query_service = runtime.query_service
    start_date = arguments.get("date") or arguments.get("start_date")
    end_date = arguments.get("date") or arguments.get("end_date")
    if not start_date or not end_date:
        return {"status": "error", "error": "date or start_date/end_date required"}
    _validate_date_range(start_date, end_date)
    summaries = query_service.get_daily_summaries(start_date, end_date)
    return QueryResponse(status="ok", source="cache", data={"summaries": summaries}).model_dump()


async def _handle_query_metric_series(arguments: dict[str, Any]) -> dict[str, Any]:
    if not runtime:
        return {"status": "error", "error": "Query service not initialized"}
    query_service = runtime.query_service
    _validate_date_range(arguments["start_date"], arguments["end_date"])
    series = query_service.get_metric_series(
        metric=arguments["metric"],
        start_date=arguments["start_date"],
        end_date=arguments["end_date"],
        granularity=arguments.get("granularity", "day"),
        aggregation=arguments.get("aggregation", "sum"),
    )
    return QueryResponse(
        status="ok", source="cache", data={"metric": arguments["metric"], "series": series}
    ).model_dump()


async def _handle_query_heart_rate(arguments: dict[str, Any]) -> dict[str, Any]:
    if not runtime:
        return {"status": "error", "error": "Query service not initialized"}
    query_service = runtime.query_service
    _validate_date_range(arguments["start_date"], arguments["end_date"])
    limit = arguments.get("limit")
    if limit is not None and (isinstance(limit, bool) or not isinstance(limit, int) or limit < 0):
        raise ToolValidationError("limit must be a non-negative integer")
    samples = query_service.get_heart_rate_samples(
        start_date=arguments["start_date"],
        end_date=arguments["end_date"],
        sample_type=arguments.get("sample_type"),
        limit=limit,
    )
    return QueryResponse(
        status="ok", source="cache", data={"samples": samples, "count": len(samples)}
    ).model_dump()


async def _handle_query_body_measurements(arguments: dict[str, Any]) -> dict[str, Any]:
    if not runtime:
        return {"status": "error", "error": "Query service not initialized"}
    query_service = runtime.query_service
    _validate_date_range(arguments["start_date"], arguments["end_date"])
    measurements = query_service.get_body_measurements(
        start_date=arguments["start_date"],
        end_date=arguments["end_date"],
        metrics=arguments.get("metrics"),
    )
    if arguments.get("latest_only") and measurements:
        measurements = [measurements[-1]]
    return QueryResponse(
        status="ok", source="cache", data={"measurements": measurements, "count": len(measurements)}
    ).model_dump()


async def _handle_query_sleep(arguments: dict[str, Any]) -> dict[str, Any]:
    if not runtime:
        return {"status": "error", "error": "Query service not initialized"}
    query_service = runtime.query_service
    _validate_date_range(arguments["start_date"], arguments["end_date"])
    sessions = query_service.get_sleep_sessions(
        start_date=arguments["start_date"],
        end_date=arguments["end_date"],
        include_naps=arguments.get("include_naps", True),
    )
    return QueryResponse(
        status="ok", source="cache", data={"sessions": sessions, "count": len(sessions)}
    ).model_dump()


async def _handle_query_workouts(arguments: dict[str, Any]) -> dict[str, Any]:
    if not runtime:
        return {"status": "error", "error": "Query service not initialized"}
    query_service = runtime.query_service
    _validate_date_range(arguments["start_date"], arguments["end_date"])
    workouts = query_service.get_workouts(
        start_date=arguments["start_date"],
        end_date=arguments["end_date"],
        activity_types=arguments.get("activity_types"),
        min_duration=arguments.get("min_duration"),
        min_distance_km=arguments.get("min_distance_km"),
    )
    return QueryResponse(
        status="ok", source="cache", data={"workouts": workouts, "count": len(workouts)}
    ).model_dump()


async def _handle_summarize_workouts(arguments: dict[str, Any]) -> dict[str, Any]:
    if not runtime:
        return {"status": "error", "error": "Query service not initialized"}
    query_service = runtime.query_service
    _validate_date_range(arguments["start_date"], arguments["end_date"])
    data = query_service.summarize_workouts(
        arguments["start_date"], arguments["end_date"], arguments.get("group_by", "activity_type")
    )
    return QueryResponse(status="ok", source="cache", data=data).model_dump()


async def _handle_get_workout_records(arguments: dict[str, Any]) -> dict[str, Any]:
    if not runtime:
        return {"status": "error", "error": "Query service not initialized"}
    query_service = runtime.query_service
    _validate_date_range(arguments["start_date"], arguments["end_date"])
    data = query_service.get_workout_records(
        arguments["start_date"], arguments["end_date"], arguments.get("activity_type")
    )
    return QueryResponse(status="ok", source="cache", data=data).model_dump()


async def _handle_compare_workout_periods(arguments: dict[str, Any]) -> dict[str, Any]:
    if not runtime:
        return {"status": "error", "error": "Query service not initialized"}
    query_service = runtime.query_service
    _validate_date_range(arguments["first_start_date"], arguments["first_end_date"])
    _validate_date_range(arguments["second_start_date"], arguments["second_end_date"])
    data = query_service.compare_workout_periods(
        arguments["first_start_date"],
        arguments["first_end_date"],
        arguments["second_start_date"],
        arguments["second_end_date"],
    )
    return QueryResponse(status="ok", source="cache", data=data).model_dump()


async def _handle_get_data_coverage(arguments: dict[str, Any]) -> dict[str, Any]:
    if not runtime:
        return {"status": "error", "error": "Query service not initialized"}
    query_service = runtime.query_service
    coverage = query_service.get_data_coverage(arguments.get("data_types"))
    return QueryResponse(status="ok", source="cache", data={"coverage": coverage}).model_dump()


def _validate_date_range(start_date: str | None, end_date: str | None) -> None:
    """Validate optional ISO date boundaries and their ordering."""
    parsed = {}
    for label, value in (("start_date", start_date), ("end_date", end_date)):
        if value is None:
            continue
        if not isinstance(value, str):
            raise ToolValidationError(f"{label} must use YYYY-MM-DD format")
        try:
            parsed[label] = datetime.strptime(value, "%Y-%m-%d").date()
        except ValueError as exc:
            raise ToolValidationError(f"{label} must use YYYY-MM-DD format") from exc
    if (
        parsed.get("start_date")
        and parsed.get("end_date")
        and parsed["start_date"] > parsed["end_date"]
    ):
        raise ToolValidationError("start_date must not be after end_date")


async def main():
    global runtime
    current_runtime = await create_runtime(load_config(), load_mi_fitness_token())
    runtime = current_runtime
    try:
        if current_runtime.adapter and current_runtime.adapter.is_connected():
            logger.info("Connected to Mi Fitness cloud API")
        elif current_runtime.adapter:
            logger.warning("Failed to connect to Mi Fitness cloud API")
        async with stdio_server() as (read_stream, write_stream):
            await app.run(read_stream, write_stream, app.create_initialization_options())
    finally:
        await current_runtime.close()
        if runtime is current_runtime:
            runtime = None

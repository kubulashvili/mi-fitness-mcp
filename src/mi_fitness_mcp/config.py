"""Configuration management for Mi Fitness MCP."""

import json
import logging
from pathlib import Path
from typing import Any, Literal

from platformdirs import user_config_dir, user_data_dir, user_log_dir
from pydantic import BaseModel, ConfigDict, Field

logger = logging.getLogger(__name__)

DEPRECATED_NO_OP_KEYS = (
    "auto_sync_on_start",
    "stale_after_minutes",
    "store_raw_payloads",
    "default_lookback_days",
    "logs_path",
)
DEPRECATED_NO_OP_SCHEMA: dict[str, Any] = {"deprecated": True, "x-no-op": True}


def _default_database_path() -> Path:
    return Path(user_data_dir("mi-fitness-mcp")) / "mi_fitness.db"


def _default_logs_path() -> Path:
    return Path(user_log_dir("mi-fitness-mcp")) / "mi_fitness.log"


class Config(BaseModel):
    mode: Literal["mi_fitness_cloud", "not_configured"] = "not_configured"
    region: str = "ru"
    timezone: str = Field(default="UTC")
    database_path: Path = Field(default_factory=_default_database_path)
    busy_timeout: int = Field(default=5000, ge=0)
    logs_path: Path = Field(
        default_factory=_default_logs_path,
        json_schema_extra=DEPRECATED_NO_OP_SCHEMA,
    )
    auto_sync_on_start: bool = Field(
        default=True,
        json_schema_extra=DEPRECATED_NO_OP_SCHEMA,
    )
    stale_after_minutes: int = Field(
        default=60,
        json_schema_extra=DEPRECATED_NO_OP_SCHEMA,
    )
    store_raw_payloads: bool = Field(
        default=True,
        json_schema_extra=DEPRECATED_NO_OP_SCHEMA,
    )
    default_lookback_days: int = Field(
        default=30,
        json_schema_extra=DEPRECATED_NO_OP_SCHEMA,
    )

    model_config = ConfigDict(arbitrary_types_allowed=True)


def get_config_dir() -> Path:
    config_dir = Path(user_config_dir("mi-fitness-mcp"))
    config_dir.mkdir(parents=True, exist_ok=True)
    return config_dir


def get_config_path() -> Path:
    return get_config_dir() / "config.json"


def load_config() -> Config:
    config_path = get_config_path()
    if not config_path.exists():
        config = Config()
        save_config(config)
        return config

    with open(config_path, encoding="utf-8") as f:
        data = json.load(f)

    deprecated_keys = [key for key in DEPRECATED_NO_OP_KEYS if key in data]
    if deprecated_keys:
        logger.warning(
            "Deprecated config keys are retained but ignored: %s",
            ", ".join(deprecated_keys),
        )

    if "database_path" in data and isinstance(data["database_path"], str):
        data["database_path"] = Path(data["database_path"])
    if "logs_path" in data and isinstance(data["logs_path"], str):
        data["logs_path"] = Path(data["logs_path"])

    return Config(**data)


def save_config(config: Config) -> None:
    config_path = get_config_path()
    config_path.parent.mkdir(parents=True, exist_ok=True)

    data = config.model_dump()
    data["database_path"] = str(data["database_path"])
    data["logs_path"] = str(data["logs_path"])

    with open(config_path, "w", encoding="utf-8") as f:
        json.dump(data, f, indent=2)

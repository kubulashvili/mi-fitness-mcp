import json
import logging

from mi_fitness_mcp.config import Config, load_config, save_config


def test_config_roundtrip(tmp_path, monkeypatch):
    config_file = tmp_path / "config.json"
    monkeypatch.setattr("mi_fitness_mcp.config.get_config_path", lambda: config_file)

    config = Config(mode="mi_fitness_cloud", region="ru")
    save_config(config)
    loaded = load_config()

    assert loaded.mode == "mi_fitness_cloud"
    assert loaded.region == "ru"
    assert loaded.database_path.name == "mi_fitness.db"
    assert loaded.busy_timeout == 5000


def test_load_config_marks_legacy_no_op_keys_as_deprecated(tmp_path, monkeypatch, caplog):
    config_file = tmp_path / "config.json"
    config_file.write_text(
        json.dumps(
            {
                "mode": "mi_fitness_cloud",
                "auto_sync_on_start": False,
                "stale_after_minutes": 10,
                "store_raw_payloads": False,
                "default_lookback_days": 7,
                "logs_path": str(tmp_path / "legacy.log"),
            }
        )
    )
    monkeypatch.setattr("mi_fitness_mcp.config.get_config_path", lambda: config_file)

    with caplog.at_level(logging.WARNING, logger="mi_fitness_mcp.config"):
        loaded = load_config()

    assert loaded.auto_sync_on_start is False
    assert loaded.logs_path == tmp_path / "legacy.log"
    assert "retained but ignored" in caplog.text
    schema = Config.model_json_schema()["properties"]
    assert all(
        schema[key]["deprecated"] is True and schema[key]["x-no-op"] is True
        for key in (
            "auto_sync_on_start",
            "stale_after_minutes",
            "store_raw_payloads",
            "default_lookback_days",
            "logs_path",
        )
    )

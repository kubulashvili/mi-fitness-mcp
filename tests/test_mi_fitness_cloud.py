import json
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, cast
from zoneinfo import ZoneInfo

import pytest

from mi_fitness_mcp.adapters.mi_fitness_cloud import MiFitnessCloudAdapter
from mi_fitness_mcp.errors import ProtocolError

FIXTURES = Path(__file__).parent / "fixtures"


async def _collect(async_iterable):
    items = []
    async for item in async_iterable:
        items.append(item)
    return items


def test_optional_number_helpers():
    adapter = MiFitnessCloudAdapter(user_id="u1", pass_token="p1")
    assert adapter._optional_float(0) is None
    assert adapter._optional_float("1.5") == 1.5
    assert adapter._optional_int(0) is None
    assert adapter._optional_int("7") == 7


def test_parse_value_dict_and_json():
    adapter = MiFitnessCloudAdapter(user_id="u1", pass_token="p1")
    assert adapter._parse_value({"value": {"steps": 1}}) == {"steps": 1}
    assert adapter._parse_value({"value": '{"steps": 2}'}) == {"steps": 2}


def test_record_datetime_stores_truthful_utc_instant():
    adapter = MiFitnessCloudAdapter(user_id="u1", pass_token="p1")
    dt = adapter._record_datetime({"time": 0, "zone_offset": 10800})
    assert dt == datetime(1970, 1, 1, tzinfo=UTC)
    assert cast(Any, adapter)._record_local_date(
        {"time": 82800, "zone_offset": 10800}
    ) == "1970-01-02"


@pytest.mark.asyncio
async def test_fetch_key_uses_timezone_aware_half_open_window(monkeypatch):
    adapter = cast(Any, MiFitnessCloudAdapter)(
        user_id="u1", pass_token="p1", timezone="America/New_York"
    )
    captured = []

    async def fake_request(base_url, api_path, payload):
        captured.append(payload)
        return {"data_list": [], "has_more": False}

    monkeypatch.setattr(adapter, "_request", fake_request)

    await adapter._fetch_key("steps", "2025-03-09", "2025-03-09")

    assert captured == [
        {
            "start_time": int(datetime(2025, 3, 9, 5, 0, tzinfo=UTC).timestamp()),
            "end_time": int(datetime(2025, 3, 10, 4, 0, tzinfo=UTC).timestamp()),
            "key": "steps",
        }
    ]


@pytest.mark.asyncio
async def test_fetch_sport_records_uses_timezone_aware_half_open_window(monkeypatch):
    adapter = cast(Any, MiFitnessCloudAdapter)(
        user_id="u1", pass_token="p1", timezone="America/New_York"
    )
    captured = []

    async def fake_request(base_url, api_path, payload):
        captured.append(payload)
        return {"sport_records": [], "has_more": False}

    monkeypatch.setattr(adapter, "_request", fake_request)

    await adapter._fetch_sport_records("2025-04-01", "2025-04-01")

    assert captured == [
        {
            "category": "",
            "start_time": int(datetime(2025, 4, 1, 4, 0, tzinfo=UTC).timestamp()),
            "end_time": int(datetime(2025, 4, 2, 4, 0, tzinfo=UTC).timestamp()),
            "reverse": True,
            "next_key": "",
            "limit": 20,
        }
    ]


@pytest.mark.asyncio
async def test_iter_daily_activity_aggregates_steps_and_calories(monkeypatch):
    adapter = MiFitnessCloudAdapter(user_id="u1", pass_token="p1")
    adapter._connected = True
    monkeypatch.setattr(adapter, "is_connected", lambda: True)

    async def fake_fetch(key, start_date, end_date, region=None, max_pages=None):
        if key == "steps":
            return [
                {
                    "time": 1743467400,
                    "zone_offset": 0,
                    "value": '{"steps": 10, "distance": 8, "calories": 1}',
                },
                {
                    "time": 1743467460,
                    "zone_offset": 0,
                    "value": '{"steps": 20, "distance": 16, "calories": 2}',
                },
            ]
        if key == "calories":
            return [
                {"time": 1743467400, "zone_offset": 0, "value": '{"calories": 5}'},
                {"time": 1743467460, "zone_offset": 0, "value": '{"calories": 7}'},
            ]
        return []

    monkeypatch.setattr(adapter, "_fetch_key", fake_fetch)
    items = await _collect(adapter.iter_daily_activity("2025-04-01", "2025-04-01"))

    assert len(items) == 1
    assert items[0].steps == 30
    assert items[0].distance_m == 24
    assert items[0].active_kcal == 12
    assert items[0].id == "mi_fitness_activity_u1_2025-04-01"


@pytest.mark.asyncio
async def test_iter_workouts_parses_official_fixture_with_rich_metrics(monkeypatch):
    adapter = MiFitnessCloudAdapter(user_id="u1", pass_token="p1")
    adapter._connected = True
    fixture = json.loads((FIXTURES / "xiaomi_sport_records.json").read_text(encoding="utf-8"))

    async def fake_sport_records(start_date, end_date, region=None, max_pages=None):
        return fixture["sport_records"]

    monkeypatch.setattr(adapter, "_fetch_sport_records", fake_sport_records)
    workouts = await _collect(adapter.iter_workouts("2025-04-01", "2025-04-01"))

    assert len(workouts) == 1
    workout = workouts[0]
    assert workout.id == "mi_fitness_workout_u1_device-1_1743501600_outdoor_running"
    assert workout.activity_type == "outdoor_running"
    assert workout.sport_category == "running"
    assert workout.start_at == datetime(2025, 4, 1, 10, 0, tzinfo=UTC)
    assert workout.end_at == datetime(2025, 4, 1, 11, 0, tzinfo=UTC)
    assert workout.duration_minutes == 60
    assert workout.distance_m == 10000
    assert workout.avg_heart_rate_bpm == 152
    assert workout.extended_metrics == {
        "avg_speed": 2.78,
        "max_speed": 5.2,
        "avg_cadence": 174,
        "max_cadence": 192,
        "min_hrm": 88,
        "train_effect": 3.8,
        "anaerobic_train_effect": 1.7,
        "train_load": 132,
        "train_load_level": 3,
        "recover_time": 64800,
        "vo2_max": 51,
        "rise_height": 124,
        "fall_height": 119,
        "vitality": 18,
        "hrm_warm_up_duration": 300,
        "hrm_fat_burning_duration": 600,
        "hrm_aerobic_duration": 1800,
        "hrm_anaerobic_duration": 750,
        "hrm_extreme_duration": 150,
    }
    assert workout.raw_payload == fixture["sport_records"][0]


def _sleep_adapter(monkeypatch, sleep_rows, report_rows):
    adapter = MiFitnessCloudAdapter(user_id="u1", pass_token="p1")
    adapter._connected = True
    adapter._client = cast(Any, object())

    async def fake_fetch(key, start_date, end_date, region=None, max_pages=None):
        assert key == "sleep"
        return sleep_rows

    async def fake_report(key, start_date, end_date):
        assert key == "sleep"
        if isinstance(report_rows, Exception):
            raise report_rows
        return report_rows

    monkeypatch.setattr(adapter, "_fetch_key", fake_fetch)
    monkeypatch.setattr(adapter, "_fetch_daily_report", fake_report)
    return adapter


def _sleep_fixture():
    return json.loads((FIXTURES / "xiaomi_sleep_records.json").read_text(encoding="utf-8"))


@pytest.mark.asyncio
async def test_iter_sleep_sessions_parses_night_and_nap_from_fixture(monkeypatch):
    fixture = _sleep_fixture()
    adapter = _sleep_adapter(monkeypatch, fixture["sleep"], fixture["daily_report"])

    night, nap = await _collect(adapter.iter_sleep_sessions("2025-01-01", "2025-01-01"))

    assert night.start_at == datetime(2024, 12, 31, 22, 0, tzinfo=UTC)
    assert night.end_at == datetime(2025, 1, 1, 6, 32, tzinfo=UTC)
    assert night.timezone == "Europe/Tallinn"
    assert night.device_id == "device-1"
    assert night.duration_minutes == 512
    assert night.time_asleep_minutes == 500
    assert night.time_awake_minutes == 12
    assert [(stage.stage, stage.minutes) for stage in night.stages] == [
        ("deep", 140),
        ("light", 235),
        ("rem", 125),
        ("awake", 12),
    ]
    assert night.is_nap is False
    assert night.sleep_score == 89

    assert nap.start_at == datetime(2025, 1, 1, 15, 0, tzinfo=UTC)
    assert nap.duration_minutes == 39
    assert nap.time_asleep_minutes == 39
    assert nap.time_awake_minutes == 0
    assert nap.stages == []
    assert nap.is_nap is True
    assert nap.sleep_score is None
    assert night.sleep_id != nap.sleep_id


@pytest.mark.asyncio
async def test_iter_sleep_sessions_skips_deleted_rows_and_same_night_copies(monkeypatch):
    fixture = _sleep_fixture()
    night = fixture["sleep"][0]
    value = json.loads(night["value"])
    unstaged_copy = {
        **night,
        "sid": "hlth.gen-1",
        "value": json.dumps(
            {
                **value,
                "bedtime": value["bedtime"] + 600,
                "duration": value["duration"] + 30,
                "sleep_deep_duration": 0,
                "sleep_light_duration": 0,
                "sleep_rem_duration": 0,
                "items": [],
            }
        ),
    }
    deleted = {**fixture["sleep"][1], "deleted": True}
    # the copy is longer, so only its missing stages can rule it out
    adapter = _sleep_adapter(monkeypatch, [unstaged_copy, night, deleted], [])

    sessions = await _collect(adapter.iter_sleep_sessions("2025-01-01", "2025-01-01"))

    assert [(session.device_id, session.is_nap) for session in sessions] == [("device-1", False)]


@pytest.mark.asyncio
async def test_iter_sleep_sessions_counts_unstaged_sleep_with_awake_minutes_as_nap(monkeypatch):
    nap = _sleep_fixture()["sleep"][1]
    restless_nap = {
        **nap,
        "value": json.dumps({**json.loads(nap["value"]), "sleep_awake_duration": 3}),
    }
    adapter = _sleep_adapter(monkeypatch, [restless_nap], [])

    (session,) = await _collect(adapter.iter_sleep_sessions("2025-01-01", "2025-01-01"))

    assert [(stage.stage, stage.minutes) for stage in session.stages] == [("awake", 3)]
    assert session.is_nap is True


@pytest.mark.asyncio
async def test_iter_sleep_sessions_reads_zone_from_offset_when_name_is_missing(monkeypatch):
    fixture = _sleep_fixture()
    night = {key: value for key, value in fixture["sleep"][0].items() if key != "zone_name"}
    late_upload = {**night, "zone_offset": 10800}
    adapter = _sleep_adapter(monkeypatch, [late_upload], [])

    (session,) = await _collect(adapter.iter_sleep_sessions("2025-01-01", "2025-01-01"))

    assert session.timezone == "Etc/GMT-3"
    assert session.start_at.astimezone(ZoneInfo(session.timezone)).hour == 1


@pytest.mark.asyncio
async def test_iter_sleep_sessions_keeps_sessions_when_daily_report_fails(monkeypatch):
    fixture = _sleep_fixture()
    adapter = _sleep_adapter(
        monkeypatch, fixture["sleep"], ProtocolError("Mi Fitness request failed")
    )

    sessions = await _collect(adapter.iter_sleep_sessions("2025-01-01", "2025-01-01"))

    assert [session.sleep_score for session in sessions] == [None, None]


@pytest.mark.asyncio
async def test_fetch_daily_report_reads_aggregated_rows_over_utc_days(monkeypatch):
    adapter = cast(Any, MiFitnessCloudAdapter)(
        user_id="u1", pass_token="p1", timezone="America/New_York"
    )
    captured = []

    async def fake_request(base_url, api_path, payload):
        captured.append((api_path, payload))
        return {"data_list": [{"time": 1}], "has_more": False}

    monkeypatch.setattr(adapter, "_request", fake_request)

    assert await adapter._fetch_daily_report("sleep", "2025-03-09", "2025-03-09") == [{"time": 1}]
    assert captured == [
        (
            "/app/v1/data/get_aggregated_fitness_data_by_time",
            {
                "start_time": int(datetime(2025, 3, 8, tzinfo=UTC).timestamp()),
                "end_time": int(datetime(2025, 3, 11, tzinfo=UTC).timestamp()),
                "key": "sleep",
                "tag": "daily_report",
            },
        )
    ]


@pytest.mark.asyncio
async def test_iter_workouts_assigns_local_date_from_record_offset(monkeypatch):
    adapter = MiFitnessCloudAdapter(
        user_id="u1", pass_token="p1", timezone="America/New_York"
    )
    adapter._connected = True
    start_ts = int(datetime(2025, 4, 2, 3, 30, tzinfo=UTC).timestamp())

    async def fake_sport_records(start_date, end_date, region=None, max_pages=None):
        return [
            {
                "sid": "device-1",
                "category": "running",
                "key": "outdoor_running",
                "time": start_ts,
                "zone_offset": -4 * 60 * 60,
                "zone_name": "America/New_York",
                "value": {
                    "start_time": start_ts,
                    "end_time": start_ts + 1800,
                    "duration": 1800,
                },
            }
        ]

    monkeypatch.setattr(adapter, "_fetch_sport_records", fake_sport_records)

    workouts = await _collect(adapter.iter_workouts("2025-04-01", "2025-04-01"))

    assert workouts[0].start_at == datetime(2025, 4, 2, 3, 30, tzinfo=UTC)
    assert workouts[0].local_date == "2025-04-01"


@pytest.mark.asyncio
async def test_cloud_record_ids_are_scoped_to_user_and_sample_type(monkeypatch):
    async def fake_fetch(key, start_date, end_date, region=None, max_pages=None):
        if key == "weight":
            return [{"time": 10, "zone_offset": 0, "value": {"weight": 70}}]
        if key == "heart_rate":
            return [{"time": 10, "zone_offset": 0, "value": {"bpm": 60, "type": 0}}]
        return []

    adapters = [
        MiFitnessCloudAdapter(user_id="first", pass_token="token"),
        MiFitnessCloudAdapter(user_id="second", pass_token="token"),
    ]
    records = []
    for adapter in adapters:
        adapter._connected = True
        monkeypatch.setattr(adapter, "is_connected", lambda: True)
        monkeypatch.setattr(adapter, "_fetch_key", fake_fetch)
        body = await _collect(adapter.iter_body_measurements("2025-01-01", "2025-01-01"))
        heart_rate = await _collect(adapter.iter_heart_rate("2025-01-01", "2025-01-01"))
        records.append((body[0], heart_rate[0]))

    assert records[0][0].id == "mi_fitness_weight_first_10"
    assert records[1][0].id == "mi_fitness_weight_second_10"
    assert records[0][1].id == "mi_fitness_hr_first_10_passive"
    assert records[1][1].id == "mi_fitness_hr_second_10_passive"


@pytest.mark.asyncio
async def test_region_prefers_configured_endpoint_even_when_empty(monkeypatch):
    adapter = MiFitnessCloudAdapter(user_id="u1", pass_token="p1", region="eu-west")
    calls = []

    async def fake_fetch(key, start_date, end_date, region=None, max_pages=None):
        calls.append((key, start_date, end_date, region, max_pages))
        return []

    async def fake_sport_fetch(start_date, end_date, region=None, max_pages=None):
        assert (start_date, end_date, region, max_pages) == (
            "2026-05-23",
            "2026-07-22",
            "ru",
            1,
        )
        return []

    monkeypatch.setattr(adapter, "_fetch_key", fake_fetch)
    monkeypatch.setattr(adapter, "_fetch_sport_records", fake_sport_fetch)

    assert await adapter._discover_region("eu-west") == "eu-west"
    assert calls == [("steps", calls[0][1], calls[0][2], "eu-west", 1)]
    assert cast(Any, adapter).discovery_diagnostics["region"]["status"] == "configured"
    assert cast(Any, adapter).discovery_diagnostics["region"]["data_observed"] is False


@pytest.mark.asyncio
async def test_region_falls_back_only_after_configured_endpoint_error(monkeypatch):
    adapter = MiFitnessCloudAdapter(user_id="u1", pass_token="p1", region="ru")
    calls = []

    async def fake_fetch(key, start_date, end_date, region=None, max_pages=None):
        calls.append(region)
        if region in {"ru", "cn"}:
            raise RuntimeError("endpoint rejected")
        if region == "de":
            return [{"time": 1}]
        raise AssertionError("fallback continued after successful discovery")

    monkeypatch.setattr(adapter, "_fetch_key", fake_fetch)

    assert await adapter._discover_region("ru") == "de"
    assert calls == ["ru", "cn", "de"]
    assert cast(Any, adapter).discovery_diagnostics["region"]["status"] == "discovered"


@pytest.mark.asyncio
async def test_region_keeps_configured_value_when_fallbacks_are_ambiguous(monkeypatch):
    adapter = MiFitnessCloudAdapter(user_id="u1", pass_token="p1", region="ru")

    async def fake_fetch(key, start_date, end_date, region=None, max_pages=None):
        if region == "ru":
            raise RuntimeError("configured endpoint failed")
        return []

    monkeypatch.setattr(adapter, "_fetch_key", fake_fetch)

    assert await adapter._discover_region("ru") == "ru"
    diagnostic = cast(Any, adapter).discovery_diagnostics["region"]
    assert diagnostic["status"] == "ambiguous"
    assert len(diagnostic["accepted_empty"]) > 1


@pytest.mark.asyncio
async def test_discovery_uses_rolling_dates_and_one_page_per_probe(monkeypatch):
    adapter = cast(Any, MiFitnessCloudAdapter)(
        user_id="u1",
        pass_token="p1",
        region="ru",
        clock=lambda: datetime(2026, 7, 22, 12, 0, tzinfo=UTC),
    )
    calls = []

    async def fake_fetch(key, start_date, end_date, region=None, max_pages=None):
        calls.append((key, start_date, end_date, region, max_pages))
        return []

    monkeypatch.setattr(adapter, "_fetch_key", fake_fetch)

    assert await adapter._discover_data_types() == [
        "daily_activity",
        "body_measurements",
        "heart_rate",
        "workouts",
        "sleep",
    ]
    assert calls == [
        ("steps", "2026-05-23", "2026-07-22", "ru", 1),
        ("heart_rate", "2026-05-23", "2026-07-22", "ru", 1),
        ("weight", "2026-05-23", "2026-07-22", "ru", 1),
        ("sleep", "2026-05-23", "2026-07-22", "ru", 1),
    ]
    assert cast(Any, adapter).get_data_type_coverage() == {
        "daily_activity": False,
        "body_measurements": False,
        "heart_rate": False,
        "workouts": False,
        "sleep": False,
    }


@pytest.mark.asyncio
async def test_connect_persists_confidently_discovered_region(monkeypatch):
    persisted = []
    adapter = cast(Any, MiFitnessCloudAdapter)(
        user_id="u1", pass_token="p1", region="ru", persist_region=persisted.append
    )

    async def fake_login(user_id, pass_token):
        return None

    async def fake_region(preferred):
        return "de"

    async def fake_types():
        return adapter.get_available_data_types()

    async def fake_close():
        return None

    monkeypatch.setattr(adapter, "_login_with_token", fake_login)
    monkeypatch.setattr(adapter, "_discover_region", fake_region)
    monkeypatch.setattr(adapter, "_discover_data_types", fake_types)
    monkeypatch.setattr(adapter, "_close_client", fake_close)

    assert await adapter.connect() is True
    assert persisted == ["de"]
    await adapter.close()


@pytest.mark.parametrize("region", ["bad.region", "-bad", "bad-", "bad_name", "x" * 64])
def test_region_rejects_invalid_hostname_labels(region):
    with pytest.raises(ValueError, match="hostname label"):
        MiFitnessCloudAdapter(user_id="u1", pass_token="p1", region=region)

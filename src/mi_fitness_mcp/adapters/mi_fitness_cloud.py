import asyncio
import base64
import binascii
import importlib
import json
import logging
from collections import defaultdict
from collections.abc import AsyncIterator, Callable
from datetime import UTC, date, datetime, timedelta
from typing import Any, cast

import httpx

from ..models import (
    BodyMeasurement,
    DailyActivity,
    HeartRateSample,
    SleepSession,
    SleepStage,
    Workout,
)
from .base import DataAdapter

time_utils = cast(Any, importlib.import_module("mi_fitness_mcp.time_utils"))
api_window = time_utils.api_window
local_date_for_record = time_utils.local_date_for_record
utc_instant = time_utils.utc_instant
errors = cast(Any, importlib.import_module("mi_fitness_mcp.errors"))
AuthenticationError = errors.AuthenticationError
ProtocolError = errors.ProtocolError
RegionError = errors.RegionError
xiaomi_crypto = cast(
    Any, importlib.import_module("mi_fitness_mcp.adapters.xiaomi_crypto")
)
generate_nonce = xiaomi_crypto.generate_nonce
generate_signature = xiaomi_crypto.generate_signature
generate_signed_nonce = xiaomi_crypto.generate_signed_nonce
rc4_crypt = xiaomi_crypto.rc4_crypt
serialize_encrypted_form = xiaomi_crypto.serialize_encrypted_form

logger = logging.getLogger(__name__)

LOGIN_PREFIX = b"&&&START&&&"
RAW_DATA_PATH = "/app/v1/data/get_fitness_data_by_time"
DAILY_REPORT_PATH = "/app/v1/data/get_aggregated_fitness_data_by_time"
KNOWN_REGIONS = ["ru", "cn", "de", "i2", "sg", "us"]
IMPLEMENTED_DATA_TYPES = (
    "daily_activity",
    "body_measurements",
    "heart_rate",
    "workouts",
    "sleep",
)
WORKOUT_METRIC_KEYS = (
    "avg_speed",
    "max_speed",
    "avg_cadence",
    "max_cadence",
    "min_hrm",
    "train_effect",
    "anaerobic_train_effect",
    "train_load",
    "train_load_level",
    "recover_time",
    "vo2_max",
    "rise_height",
    "fall_height",
    "vitality",
    "hrm_warm_up_duration",
    "hrm_fat_burning_duration",
    "hrm_aerobic_duration",
    "hrm_anaerobic_duration",
    "hrm_extreme_duration",
)
SLEEP_STAGE_FIELDS = (
    ("deep", "sleep_deep_duration"),
    ("light", "sleep_light_duration"),
    ("rem", "sleep_rem_duration"),
    ("awake", "sleep_awake_duration"),
)


def _read_login_payload(text: str) -> dict[str, Any]:
    payload = text.encode()
    if not payload.startswith(LOGIN_PREFIX):
        raise ProtocolError("Unexpected Xiaomi login response")
    try:
        parsed = json.loads(payload[len(LOGIN_PREFIX) :].decode())
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise ProtocolError("Malformed Xiaomi login response") from exc
    if not isinstance(parsed, dict):
        raise ProtocolError("Malformed Xiaomi login response")
    return parsed


def _rc4_crypt(key: bytes, payload: bytes) -> bytes:
    return rc4_crypt(key, payload)


def _gen_nonce() -> bytes:
    return generate_nonce()


def _gen_signed_nonce(ssecurity: bytes, nonce: bytes) -> bytes:
    return generate_signed_nonce(ssecurity, nonce)


def _gen_signature(method: str, path: str, values: dict[str, str], signed_nonce: bytes) -> str:
    return generate_signature(method, path, values, signed_nonce)


class MiFitnessCloudAdapter(DataAdapter):
    def __init__(
        self,
        user_id: str | None = None,
        pass_token: str | None = None,
        region: str = "ru",
        timezone: str = "UTC",
        clock: Callable[[], datetime] | None = None,
        persist_region: Callable[[str], None] | None = None,
        client_factory: Callable[[], httpx.AsyncClient] | None = None,
        max_pages: int = 100,
    ):
        self.user_id = user_id
        self.pass_token = pass_token
        self.region = self._normalize_region(region)
        self.timezone = timezone
        self._clock = clock or (lambda: datetime.now(UTC))
        self._persist_region = persist_region
        self._client_factory = client_factory or (
            lambda: httpx.AsyncClient(timeout=30.0, follow_redirects=False)
        )
        if max_pages < 1:
            raise ValueError("max_pages must be at least 1")
        self.max_pages = max_pages
        self._cookies = ""
        self._ssecurity = b""
        self._client: httpx.AsyncClient | None = None
        self._connected = False
        self._available_types: list[str] = list(IMPLEMENTED_DATA_TYPES)
        self._data_type_coverage: dict[str, bool | None] = dict.fromkeys(IMPLEMENTED_DATA_TYPES)
        self._data_type_coverage["workouts"] = False
        self.discovery_diagnostics: dict[str, Any] = {}
        self.last_error: dict[str, str] | None = None

    async def connect(self) -> bool:
        if not self.user_id or not self.pass_token:
            self.last_error = {
                "category": "authentication",
                "code": "missing_credentials",
                "message": "Mi Fitness credentials are not configured",
            }
            return False

        await self._close_client()
        self._client = self._client_factory()
        self.last_error = None

        try:
            await self._login_with_token(self.user_id, self.pass_token)
            configured_region = self.region
            self.region = await self._discover_region(configured_region)
            if self.region != configured_region and self._persist_region:
                self._persist_region(self.region)
            await self._discover_data_types()
            self._connected = True
            self.discovery_diagnostics["connection"] = {"status": "connected"}
            return True
        except Exception as exc:
            self._connected = False
            self.last_error = self._sanitize_error(exc)
            self.discovery_diagnostics["connection"] = {
                "status": "error",
                **self.last_error,
            }
            await self._close_client()
            return False

    def _sanitize_error(self, exc: Exception) -> dict[str, str]:
        if isinstance(exc, AuthenticationError):
            return {
                "category": "authentication",
                "code": "invalid_credentials",
                "message": "Xiaomi authentication failed",
            }
        if isinstance(exc, RegionError):
            return {
                "category": "region",
                "code": "region_unavailable",
                "message": "Mi Fitness region endpoint is unavailable",
            }
        if isinstance(exc, (ProtocolError, ValueError, TypeError)):
            return {
                "category": "protocol",
                "code": "invalid_response",
                "message": "Xiaomi returned an invalid response",
            }
        if isinstance(exc, httpx.HTTPError):
            return {
                "category": "network",
                "code": "request_failed",
                "message": "Xiaomi network request failed",
            }
        return {
            "category": "internal",
            "code": "unexpected_error",
            "message": "Mi Fitness connection failed",
        }

    def is_connected(self) -> bool:
        return self._connected and self._client is not None

    def get_user_id(self) -> str | None:
        return self.user_id

    def get_available_data_types(self) -> list[str]:
        return self._available_types.copy()

    def get_data_type_coverage(self) -> dict[str, bool | None]:
        return self._data_type_coverage.copy()

    def _normalize_region(self, region: str) -> str:
        normalized = region.strip().lower()
        if normalized in ("", "cn"):
            return normalized
        if len(normalized) > 63:
            raise ValueError("Region must be a valid hostname label")
        if not normalized[0].isalnum() or not normalized[-1].isalnum():
            raise ValueError("Region must be a valid hostname label")
        if any(not (character.isalnum() or character == "-") for character in normalized):
            raise ValueError("Region must be a valid hostname label")
        if not normalized.isascii():
            raise ValueError("Region must be a valid hostname label")
        return normalized

    def _region_base_url(self, region: str) -> str:
        normalized = self._normalize_region(region)
        if normalized in ("", "cn"):
            return "https://hlth.io.mi.com"
        return f"https://{normalized}.hlth.io.mi.com"

    def _probe_dates(self) -> tuple[str, str]:
        end_date = self._clock().date()
        start_date = end_date - timedelta(days=60)
        return start_date.isoformat(), end_date.isoformat()

    async def _close_client(self) -> None:
        if self._client:
            await self._client.aclose()
            self._client = None

    async def _login_with_token(self, user_id: str, pass_token: str) -> None:
        if not self._client:
            raise ProtocolError("Client not initialized")

        response = await self._client.get(
            "https://account.xiaomi.com/pass/serviceLogin?_json=true&sid=miothealth",
            headers={"Cookie": f"userId={user_id}; passToken={pass_token}"},
        )
        response.raise_for_status()
        payload = _read_login_payload(response.text)
        if (
            not isinstance(payload.get("passToken"), str)
            or not isinstance(payload.get("userId"), (str, int))
            or not isinstance(payload.get("ssecurity"), str)
            or not isinstance(payload.get("location"), str)
        ):
            raise AuthenticationError("Xiaomi login response is missing credentials")
        refreshed_token = str(payload["passToken"])
        refreshed_user_id = str(payload["userId"])
        location = str(payload["location"])
        if not refreshed_token or not refreshed_user_id or not location.startswith("https://"):
            raise AuthenticationError("Xiaomi login response is missing credentials")
        try:
            ssecurity = base64.b64decode(str(payload["ssecurity"]), validate=True)
        except (ValueError, TypeError, binascii.Error) as exc:
            raise ProtocolError("Invalid Xiaomi security token") from exc
        if not ssecurity:
            raise ProtocolError("Invalid Xiaomi security token")

        redirect = await self._client.get(location)
        redirect.raise_for_status()
        cookie_parts = [value.split(";", 1)[0] for value in redirect.headers.get_list("set-cookie")]
        cookies = "; ".join(cookie_parts)
        if not cookies:
            raise AuthenticationError("Xiaomi login did not return session cookies")

        self.pass_token = refreshed_token
        self.user_id = refreshed_user_id
        self._ssecurity = ssecurity
        self._cookies = cookies

    async def _request(
        self, base_url: str, api_path: str, payload: dict[str, Any]
    ) -> dict[str, Any]:
        if not self._client:
            raise RuntimeError("client not initialized")

        last_error: Exception | None = None
        for attempt in range(3):
            try:
                nonce = _gen_nonce()
                signed_nonce = _gen_signed_nonce(self._ssecurity, nonce)
                content = serialize_encrypted_form(
                    "POST", api_path, payload, self._ssecurity, nonce
                )

                response = await self._client.post(
                    base_url + api_path,
                    headers={
                        "Cookie": self._cookies,
                        "Content-Type": "application/x-www-form-urlencoded",
                    },
                    content=content,
                )
                response.raise_for_status()
                plaintext = _rc4_crypt(signed_nonce, base64.b64decode(response.text))
                body = json.loads(plaintext)
                if body.get("code") != 0:
                    raise RuntimeError(body.get("message", "unknown mi fitness error"))
                return body.get("result", {})
            except Exception as exc:
                last_error = exc
                if attempt == 2:
                    break
                await asyncio.sleep(0.5 * (attempt + 1))
        if isinstance(last_error, httpx.HTTPError):
            raise last_error
        raise ProtocolError("Mi Fitness request failed") from last_error

    async def _fetch_key(
        self,
        key: str,
        start_date: str,
        end_date: str,
        region: str | None = None,
        max_pages: int | None = None,
    ) -> list[dict[str, Any]]:
        start_time, end_time = api_window(start_date, end_date, self.timezone)
        return await self._fetch_data_list(
            RAW_DATA_PATH,
            {"start_time": start_time, "end_time": end_time, "key": key},
            region,
            max_pages,
        )

    async def _fetch_daily_report(
        self, key: str, start_date: str, end_date: str
    ) -> list[dict[str, Any]]:
        """Read the app's daily summaries of a key.

        Each row is stamped with the UTC midnight of the local day it stands for, so
        the window spans UTC days, with one day of margin on each side.
        """
        first_day = date.fromisoformat(start_date) - timedelta(days=1)
        last_day = date.fromisoformat(end_date) + timedelta(days=1)
        start_time, end_time = api_window(first_day.isoformat(), last_day.isoformat(), "UTC")
        return await self._fetch_data_list(
            DAILY_REPORT_PATH,
            {"start_time": start_time, "end_time": end_time, "key": key, "tag": "daily_report"},
        )

    async def _fetch_data_list(
        self,
        api_path: str,
        query: dict[str, Any],
        region: str | None = None,
        max_pages: int | None = None,
    ) -> list[dict[str, Any]]:
        base_url = self._region_base_url(region or self.region)
        page_limit = max_pages or self.max_pages
        next_key: str | None = None
        seen_cursors: set[str] = set()
        items: list[dict[str, Any]] = []
        pages = 0

        while True:
            pages += 1
            payload = dict(query)
            if next_key:
                payload["next_key"] = next_key

            result = await self._request(base_url, api_path, payload)
            if not isinstance(result, dict):
                raise ProtocolError("Mi Fitness pagination result must be an object")
            data_list = result.get("data_list", [])
            has_more = result.get("has_more", False)
            cursor = result.get("next_key")
            if not isinstance(data_list, list) or not all(
                isinstance(item, dict) for item in data_list
            ):
                raise ProtocolError("Mi Fitness data_list must be a list of objects")
            if not isinstance(has_more, bool):
                raise ProtocolError("Mi Fitness has_more must be a boolean")
            if cursor is not None and not isinstance(cursor, str):
                raise ProtocolError("Mi Fitness next_key must be a string")
            items.extend(data_list)
            if not has_more:
                break
            if max_pages is not None and pages >= max_pages:
                break
            if not cursor:
                raise ProtocolError("Mi Fitness pagination cursor is missing")
            if cursor in seen_cursors:
                raise ProtocolError("Mi Fitness pagination cursor repeated")
            if pages >= page_limit:
                raise ProtocolError("Mi Fitness pagination exceeded max_pages")
            seen_cursors.add(cursor)
            next_key = cursor

        return items

    async def _fetch_sport_records(
        self,
        start_date: str,
        end_date: str,
        region: str | None = None,
        max_pages: int | None = None,
    ) -> list[dict[str, Any]]:
        base_url = self._region_base_url(region or self.region)
        range_start = date.fromisoformat(start_date)
        range_end = date.fromisoformat(end_date)
        page_limit = max_pages or self.max_pages
        records: list[dict[str, Any]] = []

        chunk_start = range_start
        while chunk_start <= range_end:
            chunk_end = min(chunk_start + timedelta(days=29), range_end)
            window_start, window_end = api_window(
                chunk_start.isoformat(), chunk_end.isoformat(), self.timezone
            )
            next_key = ""
            seen_cursors: set[str] = set()
            pages = 0

            while True:
                pages += 1
                payload = {
                    "category": "",
                    "start_time": window_start,
                    "end_time": window_end,
                    "reverse": True,
                    "next_key": next_key,
                    "limit": 20,
                }
                result = await self._request(
                    base_url, "/app/v1/data/get_sport_records_by_time", payload
                )
                if not isinstance(result, dict):
                    raise ProtocolError("Mi Fitness sport pagination result must be an object")
                sport_records = result.get("sport_records", [])
                has_more = result.get("has_more", False)
                cursor = result.get("next_key")
                if not isinstance(sport_records, list) or not all(
                    isinstance(item, dict) for item in sport_records
                ):
                    raise ProtocolError("Mi Fitness sport_records must be a list of objects")
                if not isinstance(has_more, bool):
                    raise ProtocolError("Mi Fitness sport has_more must be a boolean")
                if cursor is not None and not isinstance(cursor, str):
                    raise ProtocolError("Mi Fitness sport next_key must be a string")
                records.extend(sport_records)
                if not has_more:
                    break
                if max_pages is not None and pages >= max_pages:
                    break
                if not cursor:
                    raise ProtocolError("Mi Fitness sport pagination cursor is missing")
                if cursor in seen_cursors:
                    raise ProtocolError("Mi Fitness sport pagination cursor repeated")
                if pages >= page_limit:
                    raise ProtocolError("Mi Fitness sport pagination exceeded max_pages")
                seen_cursors.add(cursor)
                next_key = cursor

            chunk_start = chunk_end + timedelta(days=1)

        return records

    async def _discover_region(self, preferred_region: str) -> str:
        preferred_region = self._normalize_region(preferred_region)
        start_date, end_date = self._probe_dates()
        try:
            items = await self._fetch_key(
                "steps", start_date, end_date, region=preferred_region, max_pages=1
            )
        except Exception as preferred_error:
            accepted_empty: list[str] = []
            errors: dict[str, str] = {preferred_region: str(preferred_error)}
            candidates = [region for region in KNOWN_REGIONS if region != preferred_region]
            for region in candidates:
                try:
                    items = await self._fetch_key(
                        "steps", start_date, end_date, region=region, max_pages=1
                    )
                except Exception as exc:
                    errors[region] = str(exc)
                    continue
                if items:
                    self.discovery_diagnostics["region"] = {
                        "status": "discovered",
                        "configured": preferred_region,
                        "selected": region,
                        "data_observed": True,
                    }
                    return region
                accepted_empty.append(region)
            if len(accepted_empty) == 1:
                selected = accepted_empty[0]
                self.discovery_diagnostics["region"] = {
                    "status": "discovered",
                    "configured": preferred_region,
                    "selected": selected,
                    "data_observed": False,
                }
                return selected
            self.discovery_diagnostics["region"] = {
                "status": "ambiguous",
                "configured": preferred_region,
                "selected": preferred_region,
                "accepted_empty": accepted_empty,
                "errors": errors,
            }
            if not accepted_empty and errors:
                raise RegionError(
                    "No Mi Fitness region endpoint accepted the request"
                ) from preferred_error
            return preferred_region
        self.discovery_diagnostics["region"] = {
            "status": "configured",
            "configured": preferred_region,
            "selected": preferred_region,
            "data_observed": bool(items),
        }
        return preferred_region

    async def _discover_data_types(self) -> list[str]:
        start_date, end_date = self._probe_dates()
        probes = {
            "daily_activity": "steps",
            "heart_rate": "heart_rate",
            "body_measurements": "weight",
            "sleep": "sleep",
        }
        for data_type, key in probes.items():
            try:
                items = await self._fetch_key(
                    key, start_date, end_date, region=self.region, max_pages=1
                )
                self._data_type_coverage[data_type] = bool(items)
            except Exception:
                self._data_type_coverage[data_type] = None
        try:
            workout_items = await self._fetch_sport_records(
                start_date, end_date, region=self.region, max_pages=1
            )
            self._data_type_coverage["workouts"] = bool(workout_items)
        except Exception:
            self._data_type_coverage["workouts"] = False
        self.discovery_diagnostics["coverage"] = self.get_data_type_coverage()
        return self.get_available_data_types()

    def _record_datetime(self, item: dict[str, Any]) -> datetime:
        return utc_instant(item.get("time", 0))

    def _record_local_date(self, item: dict[str, Any]) -> str:
        return local_date_for_record(
            item.get("time", 0), self.timezone, item.get("zone_offset")
        )

    def _parse_value(self, item: dict[str, Any]) -> dict[str, Any]:
        raw = item.get("value", "{}")
        if isinstance(raw, dict):
            return raw
        return json.loads(raw)

    def _optional_float(self, value: Any) -> float | None:
        if value is None:
            return None
        parsed = float(value)
        return None if parsed == 0 else parsed

    def _optional_int(self, value: Any) -> int | None:
        if value is None:
            return None
        parsed = int(float(value))
        return None if parsed == 0 else parsed

    async def iter_daily_activity(
        self,
        start_date: str | None = None,
        end_date: str | None = None,
    ) -> AsyncIterator[DailyActivity]:
        if not self.is_connected() or not start_date or not end_date:
            return
            yield

        records = await self._fetch_key("steps", start_date, end_date)
        daily: dict[str, dict[str, float]] = defaultdict(
            lambda: {"steps": 0, "distance_m": 0.0, "active_kcal": 0.0}
        )
        for item in records:
            payload = self._parse_value(item)
            date_str = self._record_local_date(item)
            daily[date_str]["steps"] += int(payload.get("steps", 0))
            daily[date_str]["distance_m"] += float(payload.get("distance", 0))
            daily[date_str]["active_kcal"] += float(payload.get("calories", 0))

        calorie_records = await self._fetch_key("calories", start_date, end_date)
        calorie_totals: dict[str, float] = defaultdict(float)
        for item in calorie_records:
            payload = self._parse_value(item)
            date_str = self._record_local_date(item)
            calorie_totals[date_str] += float(payload.get("calories", 0))

        for date_str, total in calorie_totals.items():
            daily[date_str]["active_kcal"] = total

        for date_str, values in sorted(daily.items()):
            user_id = self.user_id or "unknown"
            yield DailyActivity(
                id=f"mi_fitness_activity_{user_id}_{date_str}",
                provider="mi_fitness",
                source_type="cloud_session",
                source_record_id=None,
                user_id=user_id,
                device_id=None,
                timezone=self.timezone,
                collected_at=None,
                date=date_str,
                steps=int(values["steps"]),
                distance_m=values["distance_m"],
                active_kcal=values["active_kcal"],
                total_kcal=None,
                floors=None,
                active_minutes=None,
            )

    async def iter_sleep_sessions(
        self,
        start_date: str | None = None,
        end_date: str | None = None,
    ) -> AsyncIterator[SleepSession]:
        if not self.is_connected() or not start_date or not end_date:
            return
            yield

        records = await self._fetch_key("sleep", start_date, end_date)
        scores = await self._sleep_scores(start_date, end_date)
        sessions = [
            self._sleep_session(record, scores) for record in records if not record.get("deleted")
        ]
        for session in _without_same_night_copies(sessions):
            yield session

    def _sleep_session(
        self, record: dict[str, Any], scores: dict[tuple[int, int], int]
    ) -> SleepSession:
        """One raw ``sleep`` record: a night, or a nap the band did not split into stages.

        ``duration`` is the time asleep (deep + light + REM); the awake minutes come on
        top of it, and the two together fill bedtime to wake-up.
        """
        payload = self._parse_value(record)
        bedtime = int(payload["bedtime"])
        wake_up_time = int(payload["wake_up_time"])
        stages = [
            SleepStage(stage=stage, minutes=int(payload[field]))
            for stage, field in SLEEP_STAGE_FIELDS
            if payload.get(field)
        ]
        sid = str(record.get("sid") or "unknown")
        user_id = self.user_id or "unknown"
        native_id = f"{sid}_{bedtime}"
        return SleepSession(
            id=f"mi_fitness_sleep_{user_id}_{native_id}",
            provider="mi_fitness",
            source_type="cloud_session",
            source_record_id=f"{sid}:{bedtime}:{wake_up_time}",
            user_id=user_id,
            device_id=None if sid == "unknown" else sid,
            timezone=self._record_zone(record),
            collected_at=None,
            sleep_id=native_id,
            start_at=utc_instant(bedtime),
            end_at=utc_instant(wake_up_time),
            duration_minutes=max(0, (wake_up_time - bedtime) // 60),
            time_asleep_minutes=int(payload.get("duration", 0)),
            time_awake_minutes=int(payload.get("sleep_awake_duration", 0)),
            sleep_score=scores.get((bedtime, wake_up_time)),
            is_nap=not any(stage.stage != "awake" for stage in stages),
            stages=stages,
        )

    def _record_zone(self, record: dict[str, Any]) -> str:
        """The zone a record was made in.

        Records uploaded late can lack ``zone_name`` but keep ``zone_offset``; a whole
        hour offset becomes its fixed ``Etc/GMT`` zone, whose sign is inverted by IANA.
        """
        if record.get("zone_name"):
            return str(record["zone_name"])
        offset = record.get("zone_offset")
        if offset is None or int(offset) % 3600:
            return self.timezone
        hours = int(offset) // 3600
        return f"Etc/GMT{-hours:+d}" if hours else "UTC"

    async def _sleep_scores(self, start_date: str, end_date: str) -> dict[tuple[int, int], int]:
        """The app's sleep score of each day, keyed by the bedtime and wake-up time of
        that day's longest session, which the score describes.

        Sessions stay usable without it: a failed read leaves them unscored.
        """
        try:
            reports = await self._fetch_daily_report("sleep", start_date, end_date)
        except (ProtocolError, httpx.HTTPError):
            logger.warning("Mi Fitness sleep scores could not be read; sessions stay unscored")
            return {}
        scores: dict[tuple[int, int], int] = {}
        for report in reports:
            summary = self._parse_value(report)
            score = self._optional_int(summary.get("sleep_score"))
            segments = summary.get("segment_details") or []
            if score is None or not segments:
                continue
            main = max(segments, key=lambda segment: int(segment.get("duration", 0)))
            scores[(int(main["bedtime"]), int(main["wake_up_time"]))] = score
        return scores

    async def iter_workouts(
        self,
        start_date: str | None = None,
        end_date: str | None = None,
    ) -> AsyncIterator[Workout]:
        if not self._connected or not start_date or not end_date:
            return
            yield

        records = await self._fetch_sport_records(start_date, end_date)
        for record in records:
            payload = self._parse_value(record)
            start_ts = int(payload.get("start_time", record.get("time", 0)))
            end_ts = int(payload.get("end_time", start_ts))
            duration_seconds = int(payload.get("duration", max(0, end_ts - start_ts)))
            sid = str(record.get("sid") or "unknown")
            activity_type = str(record.get("key") or record.get("category") or "unknown")
            user_id = self.user_id or "unknown"
            native_id = f"{sid}_{start_ts}_{activity_type}"
            record_timezone = str(record.get("zone_name") or self.timezone)
            extended_metrics = {
                key: payload[key] for key in WORKOUT_METRIC_KEYS if payload.get(key) is not None
            }

            yield Workout(
                id=f"mi_fitness_workout_{user_id}_{native_id}",
                provider="mi_fitness",
                source_type="cloud_session",
                source_record_id=f"{sid}:{start_ts}:{activity_type}",
                user_id=user_id,
                device_id=None if sid == "unknown" else sid,
                timezone=record_timezone,
                collected_at=None,
                workout_id=native_id,
                local_date=local_date_for_record(
                    start_ts, record_timezone, record.get("zone_offset")
                ),
                activity_type=activity_type,
                sport_category=str(record.get("category") or "") or None,
                start_at=utc_instant(start_ts),
                end_at=utc_instant(end_ts),
                duration_minutes=max(0, round(duration_seconds / 60)),
                distance_m=self._optional_float(payload.get("distance")),
                calories_kcal=self._optional_float(payload.get("calories")),
                avg_heart_rate_bpm=self._optional_int(payload.get("avg_hrm")),
                max_heart_rate_bpm=self._optional_int(payload.get("max_hrm")),
                avg_pace_sec_per_km=self._optional_float(payload.get("avg_pace")),
                max_pace_sec_per_km=self._optional_float(payload.get("max_pace")),
                total_steps=self._optional_int(payload.get("steps")),
                extended_metrics=extended_metrics,
                raw_payload=record,
            )

    async def iter_body_measurements(
        self,
        start_date: str | None = None,
        end_date: str | None = None,
    ) -> AsyncIterator[BodyMeasurement]:
        if not self.is_connected() or not start_date or not end_date:
            return
            yield

        records = await self._fetch_key("weight", start_date, end_date)
        for item in records:
            payload = self._parse_value(item)
            measured_at = self._record_datetime(item)
            user_id = self.user_id or "unknown"
            yield BodyMeasurement(
                id=f"mi_fitness_weight_{user_id}_{int(item.get('time', 0))}",
                provider="mi_fitness",
                source_type="cloud_session",
                source_record_id=None,
                user_id=user_id,
                device_id=None,
                timezone=self.timezone,
                collected_at=None,
                timestamp=measured_at,
                local_date=self._record_local_date(item),
                weight_kg=float(payload.get("weight", 0)),
                bmi=float(payload["bmi"]) if payload.get("bmi") is not None else None,
                body_fat_pct=self._optional_float(payload.get("body_fat_rate")),
                muscle_mass_kg=self._optional_float(payload.get("muscle_rate")),
                water_pct=self._optional_float(payload.get("moisture_rate")),
                bone_mass_kg=self._optional_float(payload.get("bone_mass")),
                visceral_fat_score=self._optional_int(payload.get("visceral_fat")),
                basal_metabolism_kcal=self._optional_int(payload.get("basal_metabolism")),
                metabolic_age=self._optional_int(payload.get("body_age")),
            )

    async def iter_heart_rate(
        self,
        start_date: str | None = None,
        end_date: str | None = None,
    ) -> AsyncIterator[HeartRateSample]:
        if not self.is_connected() or not start_date or not end_date:
            return
            yield

        records = await self._fetch_key("heart_rate", start_date, end_date)
        for item in records:
            payload = self._parse_value(item)
            sample_type = "passive" if int(payload.get("type", 0)) == 0 else "active"
            user_id = self.user_id or "unknown"
            yield HeartRateSample(
                id=(
                    f"mi_fitness_hr_{user_id}_{int(item.get('time', 0))}_{sample_type}"
                ),
                provider="mi_fitness",
                source_type="cloud_session",
                source_record_id=None,
                user_id=user_id,
                device_id=None,
                timezone=self.timezone,
                collected_at=None,
                timestamp=self._record_datetime(item),
                local_date=self._record_local_date(item),
                bpm=int(payload.get("bpm", 0)),
                sample_type=sample_type,
            )

    async def close(self) -> None:
        await self._close_client()
        self._connected = False


def _without_same_night_copies(sessions: list[SleepSession]) -> list[SleepSession]:
    """Sessions in start order, one per stretch of sleep.

    The same night can arrive twice, from the band and from Xiaomi's health platform,
    with slightly different times. Of overlapping sessions the staged one is kept,
    then the one with more time asleep.
    """
    kept: list[SleepSession] = []
    for session in sorted(sessions, key=lambda item: item.start_at):
        if kept and session.start_at < kept[-1].end_at:
            kept[-1] = max(
                kept[-1], session, key=lambda item: (not item.is_nap, item.time_asleep_minutes)
            )
        else:
            kept.append(session)
    return kept

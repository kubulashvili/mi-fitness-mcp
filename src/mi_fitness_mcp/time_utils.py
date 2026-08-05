from datetime import UTC, date, datetime, time, timedelta
from zoneinfo import ZoneInfo


def api_window(start_date: str, end_date: str, timezone: str) -> tuple[int, int]:
    zone = ZoneInfo(timezone)
    start = datetime.combine(date.fromisoformat(start_date), time.min, zone)
    end = datetime.combine(date.fromisoformat(end_date) + timedelta(days=1), time.min, zone)
    return int(start.astimezone(UTC).timestamp()), int(end.astimezone(UTC).timestamp())


def utc_instant(timestamp: int | str) -> datetime:
    return datetime.fromtimestamp(int(timestamp), tz=UTC)


def local_date_for_record(
    timestamp: int | str,
    timezone: str,
    zone_offset: int | str | None = None,
) -> str:
    instant = utc_instant(timestamp)
    if zone_offset is not None:
        return (instant + timedelta(seconds=int(zone_offset))).date().isoformat()
    return instant.astimezone(ZoneInfo(timezone)).date().isoformat()

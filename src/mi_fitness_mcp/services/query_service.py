"""Query service for retrieving data from database."""

import json
from contextlib import suppress
from datetime import datetime, timedelta
from typing import Any

from mi_fitness_mcp.storage import Database


class QueryService:
    """Service for querying fitness data from local database."""

    def __init__(self, db: Database, user_id: str):
        """Initialize query service.

        Args:
            db: Database instance
            user_id: User identifier
        """
        self.db = db
        self.user_id = user_id

    def get_daily_summaries(self, start_date: str, end_date: str) -> list[dict[str, Any]]:
        """Get daily activity summaries for date range."""
        records = self.db.query_daily_activity(self.user_id, start_date, end_date)

        # Group by date and aggregate
        summaries = {}
        for record in records:
            date = record["date"]
            if date not in summaries:
                summaries[date] = {
                    "date": date,
                    "steps": 0,
                    "distance_m": 0,
                    "active_kcal": 0,
                    "total_kcal": 0,
                    "floors": 0,
                    "active_minutes": 0,
                }

            summaries[date]["steps"] += record.get("steps", 0)
            summaries[date]["distance_m"] += record.get("distance_m", 0)
            summaries[date]["active_kcal"] += record.get("active_kcal", 0)
            if record.get("total_kcal"):
                summaries[date]["total_kcal"] += record["total_kcal"]
            if record.get("floors"):
                summaries[date]["floors"] += record["floors"]
            if record.get("active_minutes"):
                summaries[date]["active_minutes"] += record["active_minutes"]

        return list(summaries.values())

    def get_metric_series(
        self,
        metric: str,
        start_date: str,
        end_date: str,
        granularity: str = "day",
        aggregation: str = "sum",
    ) -> list[dict[str, Any]]:
        """Get time series for a metric."""
        if metric == "weight_kg":
            records = self.get_body_measurements(start_date, end_date, metrics=[metric])
            date_field = "local_date"
        else:
            records = self.get_daily_summaries(start_date, end_date)
            date_field = "date"

        series = []
        for record in records:
            value = record.get(metric)
            if value is not None:
                series.append(
                    {
                        "date": str(record.get(date_field) or record["timestamp"])[:10],
                        "value": value,
                    }
                )

        # Apply aggregation if needed
        if granularity == "day":
            series = self._aggregate_by_day(series, aggregation)
        elif granularity == "week":
            series = self._aggregate_by_week(series, aggregation)
        elif granularity == "month":
            series = self._aggregate_by_month(series, aggregation)

        return series

    def _aggregate_by_day(
        self,
        series: list[dict[str, Any]],
        aggregation: str,
    ) -> list[dict[str, Any]]:
        days: dict[str, list[float]] = {}
        for item in series:
            days.setdefault(item["date"], []).append(item["value"])

        result = []
        for day, values in sorted(days.items()):
            if aggregation == "avg":
                value = sum(values) / len(values)
            elif aggregation == "min":
                value = min(values)
            elif aggregation == "max":
                value = max(values)
            elif aggregation == "latest":
                value = values[-1]
            else:
                value = sum(values)
            result.append({"date": day, "value": value})
        return result

    def _aggregate_by_week(
        self,
        series: list[dict[str, Any]],
        aggregation: str,
    ) -> list[dict[str, Any]]:
        """Aggregate daily series by week."""
        weeks = {}

        for item in series:
            date = datetime.strptime(item["date"], "%Y-%m-%d")
            # Get week start (Monday)
            week_start = date - timedelta(days=date.weekday())
            week_key = week_start.strftime("%Y-%m-%d")

            if week_key not in weeks:
                weeks[week_key] = []
            weeks[week_key].append(item["value"])

        result = []
        for week_key, values in sorted(weeks.items()):
            if aggregation == "sum":
                value = sum(values)
            elif aggregation == "avg":
                value = sum(values) / len(values)
            elif aggregation == "min":
                value = min(values)
            elif aggregation == "max":
                value = max(values)
            elif aggregation == "latest":
                value = values[-1]
            else:
                value = sum(values)

            result.append({"date": week_key, "value": value})

        return result

    def _aggregate_by_month(
        self,
        series: list[dict[str, Any]],
        aggregation: str,
    ) -> list[dict[str, Any]]:
        """Aggregate daily series by month."""
        months = {}

        for item in series:
            date = datetime.strptime(item["date"], "%Y-%m-%d")
            month_key = date.strftime("%Y-%m")

            if month_key not in months:
                months[month_key] = []
            months[month_key].append(item["value"])

        result = []
        for month_key, values in sorted(months.items()):
            if aggregation == "sum":
                value = sum(values)
            elif aggregation == "avg":
                value = sum(values) / len(values)
            elif aggregation == "min":
                value = min(values)
            elif aggregation == "max":
                value = max(values)
            elif aggregation == "latest":
                value = values[-1]
            else:
                value = sum(values)

            result.append({"date": month_key + "-01", "value": value})

        return result

    def get_sleep_sessions(
        self,
        start_date: str,
        end_date: str,
        include_naps: bool = True,
    ) -> list[dict[str, Any]]:
        """Get sleep sessions for date range."""
        records = self.db.query_sleep_sessions(self.user_id, start_date, end_date)

        sessions = []
        for record in records:
            # Skip naps if not included
            if not include_naps and record.get("is_nap"):
                continue

            session = {
                "sleep_id": record["sleep_id"],
                "start_at": record["start_at"],
                "end_at": record["end_at"],
                "timezone": record["timezone"],
                "duration_minutes": record["duration_minutes"],
                "time_asleep_minutes": record["time_asleep_minutes"],
                "time_awake_minutes": record["time_awake_minutes"],
                "sleep_score": record.get("sleep_score"),
                "is_nap": bool(record.get("is_nap")),
            }

            # Parse stages if available
            if record.get("stages"):
                import json

                with suppress(json.JSONDecodeError):
                    session["stages"] = json.loads(record["stages"])

            sessions.append(session)

        return sessions

    def get_workouts(
        self,
        start_date: str,
        end_date: str,
        activity_types: list[str] | None = None,
        min_duration: int | None = None,
        min_distance_km: float | None = None,
    ) -> list[dict[str, Any]]:
        """Get workouts for date range with optional filters."""
        records = self.db.query_workouts(self.user_id, start_date, end_date)

        workouts = []
        for record in records:
            # Apply filters
            if activity_types and record["activity_type"].lower() not in [
                t.lower() for t in activity_types
            ]:
                continue

            if min_duration and record.get("duration_minutes", 0) < min_duration:
                continue

            if min_distance_km:
                distance_km = (record.get("distance_m") or 0) / 1000
                if distance_km < min_distance_km:
                    continue

            workouts.append(
                {
                    "workout_id": record["workout_id"],
                    "local_date": record.get("local_date"),
                    "activity_type": record["activity_type"],
                    "sport_category": record.get("sport_category"),
                    "start_at": record["start_at"],
                    "end_at": record["end_at"],
                    "duration_minutes": record["duration_minutes"],
                    "distance_m": record.get("distance_m"),
                    "calories_kcal": record.get("calories_kcal"),
                    "avg_heart_rate_bpm": record.get("avg_heart_rate_bpm"),
                    "max_heart_rate_bpm": record.get("max_heart_rate_bpm"),
                    "avg_pace_sec_per_km": record.get("avg_pace_sec_per_km"),
                    "max_pace_sec_per_km": record.get("max_pace_sec_per_km"),
                    "total_steps": record.get("total_steps"),
                    "extended_metrics": (
                        json.loads(record["extended_metrics"])
                        if record.get("extended_metrics")
                        else {}
                    ),
                    "raw_payload": (
                        json.loads(record["raw_payload"]) if record.get("raw_payload") else {}
                    ),
                }
            )

        return workouts

    def summarize_workouts(
        self, start_date: str, end_date: str, group_by: str = "activity_type"
    ) -> dict[str, Any]:
        workouts = self.get_workouts(start_date, end_date)
        groups: dict[str, dict[str, Any]] = {}
        for workout in workouts:
            if group_by == "week":
                workout_date = datetime.fromisoformat(
                    str(workout.get("local_date") or workout["start_at"])
                )
                year, week, _ = workout_date.isocalendar()
                key = f"{year}-W{week:02d}"
            else:
                key = str(workout["activity_type"])
            group = groups.setdefault(
                key,
                {
                    "workout_count": 0,
                    "duration_minutes": 0,
                    "distance_m": 0.0,
                    "calories_kcal": 0.0,
                },
            )
            group["workout_count"] += 1
            group["duration_minutes"] += workout["duration_minutes"] or 0
            group["distance_m"] += workout["distance_m"] or 0
            group["calories_kcal"] += workout["calories_kcal"] or 0

        totals = {
            "workout_count": len(workouts),
            "duration_minutes": sum(workout["duration_minutes"] or 0 for workout in workouts),
            "distance_m": sum(workout["distance_m"] or 0 for workout in workouts),
            "calories_kcal": sum(workout["calories_kcal"] or 0 for workout in workouts),
        }
        return {"start_date": start_date, "end_date": end_date, "totals": totals, "groups": groups}

    def get_workout_records(
        self, start_date: str, end_date: str, activity_type: str | None = None
    ) -> dict[str, Any]:
        workouts = self.get_workouts(
            start_date,
            end_date,
            activity_types=[activity_type] if activity_type else None,
        )
        metrics = {
            "longest_duration": "duration_minutes",
            "longest_distance": "distance_m",
            "most_calories": "calories_kcal",
            "highest_avg_heart_rate": "avg_heart_rate_bpm",
        }
        records = {}
        for label, field in metrics.items():
            candidates = [workout for workout in workouts if workout.get(field) is not None]
            if candidates:
                winner = max(candidates, key=lambda workout: workout[field])
                records[label] = {"value": winner[field], "workout": winner}
        return {"start_date": start_date, "end_date": end_date, "records": records}

    def compare_workout_periods(
        self,
        first_start_date: str,
        first_end_date: str,
        second_start_date: str,
        second_end_date: str,
    ) -> dict[str, Any]:
        first = self.summarize_workouts(first_start_date, first_end_date)["totals"]
        second = self.summarize_workouts(second_start_date, second_end_date)["totals"]
        changes = {}
        for metric in first:
            delta = second[metric] - first[metric]
            changes[metric] = {
                "absolute": delta,
                "percent": round(delta / first[metric] * 100, 1) if first[metric] else None,
            }
        return {"first_period": first, "second_period": second, "changes": changes}

    def get_body_measurements(
        self,
        start_date: str,
        end_date: str,
        metrics: list[str] | None = None,
    ) -> list[dict[str, Any]]:
        """Get body measurements for date range."""
        records = self.db.query_body_measurements(self.user_id, start_date, end_date)

        measurements = []
        for record in records:
            measurement = {
                "timestamp": record["timestamp"],
                "local_date": record.get("local_date"),
                "weight_kg": record["weight_kg"],
            }

            # Add optional metrics
            optional_fields = [
                "bmi",
                "body_fat_pct",
                "muscle_mass_kg",
                "water_pct",
                "bone_mass_kg",
                "visceral_fat_score",
                "basal_metabolism_kcal",
                "metabolic_age",
            ]

            for field in optional_fields:
                if record.get(field) is not None:
                    measurement[field] = record[field]

            # Filter metrics if specified
            if metrics:
                filtered = {
                    "timestamp": measurement["timestamp"],
                    "local_date": measurement["local_date"],
                }
                for metric in metrics:
                    if metric in measurement:
                        filtered[metric] = measurement[metric]
                measurement = filtered

            measurements.append(measurement)

        return measurements

    def get_heart_rate_samples(
        self,
        start_date: str,
        end_date: str,
        sample_type: str | None = None,
        limit: int | None = None,
    ) -> list[dict[str, Any]]:
        records = self.db.query_heart_rate_samples(self.user_id, start_date, end_date)

        samples = []
        for record in records:
            if sample_type and record.get("sample_type") != sample_type:
                continue
            samples.append(
                {
                    "timestamp": record["timestamp"],
                    "bpm": record["bpm"],
                    "sample_type": record.get("sample_type", "passive"),
                }
            )

        if limit is not None:
            return samples[:limit]
        return samples

    def get_data_coverage(self, data_types: list[str] | None = None) -> list[dict[str, Any]]:
        """Get data coverage information."""
        coverage = self.db.get_data_coverage(self.user_id)

        if data_types:
            coverage = [c for c in coverage if c["data_type"] in data_types]

        return coverage

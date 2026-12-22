"""Pure logical validation gates for daily and weekly stats payloads.

Runtime JSON Schema validation is intentionally omitted because jsonschema is a
dev-only dependency; this module enforces domain invariants before publishing.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from typing import Any, Literal, TypeGuard

_MAX_DAILY_HOURS = 25.0  # Europe/Kyiv fall-back DST day
_MAX_WEEKLY_HOURS = 175.0  # 7 * 25.0h DST upper bound
_MAX_MONTHLY_HOURS = 775.0  # 31 * 25.0h DST upper bound


def _is_number(value: Any) -> TypeGuard[int | float]:
    return isinstance(value, (int, float)) and not isinstance(value, bool)


def _check_pct(violations: list[str], path: str, value: Any) -> None:
    if value is None:
        return
    if not _is_number(value):
        violations.append(f"{path}: expected number, got {type(value).__name__}")
        return
    if value < 0.0 or value > 100.0:
        violations.append(f"{path}: {value} outside [0, 100]")


def _check_non_negative(violations: list[str], path: str, value: Any) -> None:
    if value is None:
        return
    if not _is_number(value):
        violations.append(f"{path}: expected number, got {type(value).__name__}")
        return
    if value < 0:
        violations.append(f"{path}: negative value {value}")


def _check_max_hours(violations: list[str], path: str, value: Any, limit: float) -> None:
    if value is None:
        return
    if not _is_number(value):
        violations.append(f"{path}: expected number, got {type(value).__name__}")
        return
    if value < 0.0:
        violations.append(f"{path}: negative value {value}")
    elif value > limit:
        violations.append(f"{path}: {value} exceeds {limit}")


def _validate_common(
    payload: Mapping[str, Any],
    *,
    period_kind: Literal["daily", "weekly", "monthly"],
) -> list[str]:
    violations: list[str] = []
    if period_kind == "daily":
        affected_field = "affected_houses"
        unique_field = "unique_houses"
        avg_field = "avg_hours_per_house"
        hours_limit = _MAX_DAILY_HOURS
    elif period_kind == "weekly":
        affected_field = "affected_houses_week"
        unique_field = "unique_houses_week"
        avg_field = "avg_hours_per_affected_house"
        hours_limit = _MAX_WEEKLY_HOURS
    else:
        affected_field = "affected_houses_month"
        unique_field = "unique_houses_month"
        avg_field = "avg_hours_per_affected_house"
        hours_limit = _MAX_MONTHLY_HOURS

    for section_name in ("emergency", "planned"):
        section = payload.get(section_name)
        if not isinstance(section, Mapping):
            continue
        _check_pct(
            violations,
            f"{section_name}.affected_addresses_pct",
            section.get("affected_addresses_pct"),
        )
        _check_non_negative(
            violations,
            f"{section_name}.total_house_hours",
            section.get("total_house_hours"),
        )
        _check_non_negative(
            violations,
            f"{section_name}.{unique_field}",
            section.get(unique_field),
        )
        _check_non_negative(
            violations,
            f"{section_name}.events_count",
            section.get("events_count"),
        )
        _check_max_hours(
            violations,
            f"{section_name}.{avg_field}",
            section.get(avg_field),
            hours_limit,
        )
        if period_kind == "daily":
            _check_max_hours(
                violations,
                f"{section_name}.max_hours",
                section.get("max_hours"),
                hours_limit,
            )

    gpv = payload.get("gpv")
    if isinstance(gpv, Mapping):
        _check_non_negative(violations, f"gpv.{affected_field}", gpv.get(affected_field))
        _check_non_negative(violations, "gpv.total_house_hours", gpv.get("total_house_hours"))
        _check_max_hours(violations, f"gpv.{avg_field}", gpv.get(avg_field), hours_limit)

    combined = payload.get("combined")
    if isinstance(combined, Mapping):
        total_reg = combined.get("total_registry_houses")
        comb_affected = combined.get(affected_field)
        _check_non_negative(violations, "combined.total_registry_houses", total_reg)
        _check_non_negative(violations, f"combined.{affected_field}", comb_affected)
        _check_non_negative(
            violations, "combined.total_house_hours", combined.get("total_house_hours")
        )
        _check_non_negative(
            violations,
            "combined.overlap_house_hours",
            combined.get("overlap_house_hours"),
        )
        _check_non_negative(
            violations,
            "combined.unmatched_event_houses",
            combined.get("unmatched_event_houses"),
        )
        _check_pct(
            violations,
            "combined.affected_addresses_pct",
            combined.get("affected_addresses_pct"),
        )
        _check_max_hours(
            violations,
            f"combined.{avg_field}",
            combined.get(avg_field),
            hours_limit,
        )
        if period_kind == "monthly":
            _check_max_hours(
                violations,
                "combined.avg_daily_hours_per_affected_house",
                combined.get("avg_daily_hours_per_affected_house"),
                _MAX_DAILY_HOURS,
            )

        if _is_number(total_reg) and _is_number(comb_affected) and comb_affected > total_reg:
            violations.append(
                f"combined: {affected_field} {comb_affected} > total_registry_houses {total_reg}"
            )

        if isinstance(gpv, Mapping) and _is_number(total_reg):
            gpv_affected = gpv.get(affected_field)
            if _is_number(gpv_affected) and gpv_affected > total_reg:
                violations.append(
                    f"gpv: {affected_field} {gpv_affected} > "
                    f"combined.total_registry_houses {total_reg}"
                )

        by_okruh = combined.get("by_okruh")
        if isinstance(by_okruh, Sequence) and not isinstance(by_okruh, (str, bytes)):
            sum_total = 0
            sum_affected = 0
            has_rows = False
            for row in by_okruh:
                if not isinstance(row, Mapping):
                    continue
                has_rows = True
                okruh_id = str(row.get("okruh_id") or "unknown")
                row_total = row.get("total_houses")
                row_affected = row.get("affected_houses")
                _check_non_negative(
                    violations,
                    f"combined.by_okruh[{okruh_id}].total_houses",
                    row_total,
                )
                _check_non_negative(
                    violations,
                    f"combined.by_okruh[{okruh_id}].affected_houses",
                    row_affected,
                )
                _check_non_negative(
                    violations,
                    f"combined.by_okruh[{okruh_id}].total_house_hours",
                    row.get("total_house_hours"),
                )
                _check_pct(
                    violations,
                    f"combined.by_okruh[{okruh_id}].affected_addresses_pct",
                    row.get("affected_addresses_pct"),
                )
                if _is_number(row_total) and _is_number(row_affected):
                    sum_total += int(row_total)
                    sum_affected += int(row_affected)
                    if row_affected > row_total:
                        violations.append(
                            f"combined.by_okruh[{okruh_id}]: "
                            f"affected_houses {row_affected} > total_houses {row_total}"
                        )
            if has_rows:
                if _is_number(total_reg) and sum_total != int(total_reg):
                    violations.append(
                        f"combined.by_okruh: sum total_houses {sum_total} != "
                        f"total_registry_houses {int(total_reg)}"
                    )
                if _is_number(comb_affected) and sum_affected != int(comb_affected):
                    violations.append(
                        f"combined.by_okruh: sum affected_houses {sum_affected} != "
                        f"{affected_field} {int(comb_affected)}"
                    )

    if period_kind == "monthly":
        weeks = payload.get("weeks")
        if isinstance(weeks, Sequence) and not isinstance(weeks, (str, bytes)):
            sum_covered = 0
            has_weeks = False
            for idx, week in enumerate(weeks):
                if not isinstance(week, Mapping):
                    continue
                has_weeks = True
                w_cov = week.get("covered_days")
                w_exp = week.get("expected_days")
                _check_non_negative(violations, f"weeks[{idx}].covered_days", w_cov)
                _check_non_negative(violations, f"weeks[{idx}].expected_days", w_exp)
                if _is_number(w_cov) and _is_number(w_exp):
                    sum_covered += int(w_cov)
                    if w_cov > w_exp:
                        violations.append(
                            f"weeks[{idx}]: covered_days {w_cov} > expected_days {w_exp}"
                        )
                _check_max_hours(
                    violations,
                    f"weeks[{idx}].combined_avg_daily_hours_per_affected_house",
                    week.get("combined_avg_daily_hours_per_affected_house"),
                    _MAX_DAILY_HOURS,
                )
                _check_max_hours(
                    violations,
                    f"weeks[{idx}].gpv_avg_daily_outage_hours",
                    week.get("gpv_avg_daily_outage_hours"),
                    24.0,
                )
            period = payload.get("period")
            if has_weeks and isinstance(period, Mapping):
                p_cov = period.get("covered_days")
                if _is_number(p_cov) and sum_covered != int(p_cov):
                    violations.append(
                        f"weeks: sum covered_days {sum_covered} != period.covered_days {int(p_cov)}"
                    )

    return violations


def validate_daily_stats(payload: Mapping[str, Any]) -> list[str]:
    """Validate logical invariants of a daily stats payload."""
    return _validate_common(payload, period_kind="daily")


def validate_weekly_stats(payload: Mapping[str, Any]) -> list[str]:
    """Validate logical invariants of a weekly stats payload."""
    return _validate_common(payload, period_kind="weekly")


def validate_monthly_stats(payload: Mapping[str, Any]) -> list[str]:
    """Validate logical invariants of a monthly stats payload."""
    return _validate_common(payload, period_kind="monthly")

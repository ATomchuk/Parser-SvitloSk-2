"""Pure logical validation gates for daily, weekly and monthly stats payloads.

Runtime JSON Schema validation is intentionally omitted because jsonschema is a
dev-only dependency; this module enforces domain invariants before publishing.
The period readiness primitives are re-exported from
:mod:`src.core.stats_readiness` so callers may import them from either module.
"""

from __future__ import annotations

import calendar
import re
from collections.abc import Mapping, Sequence
from datetime import date, timedelta
from typing import Any, Literal, TypeGuard

from src.core.constants import SUBQUEUE_IDS
from src.core.stats_readiness import (
    period_ready as period_ready,
)
from src.core.stats_readiness import (
    period_state as period_state,
)

_MAX_DAILY_HOURS = 25.0  # Europe/Kyiv fall-back DST day
_MAX_WEEKLY_HOURS = 175.0  # 7 * 25.0h DST upper bound
_MAX_MONTHLY_HOURS = 775.0  # 31 * 25.0h DST upper bound
_MAX_GPV_DAY_HOURS = 24.0
_ISO_WEEK_RE = re.compile(r"^(\d{4})-W(\d{2})$")
_ISO_MONTH_RE = re.compile(r"^(\d{4})-(0[1-9]|1[0-2])$")
_WEEK_COVERAGE_VALUES: frozenset[str] = frozenset({"complete", "partial", "missing"})


def _is_number(value: Any) -> TypeGuard[int | float]:
    return isinstance(value, (int, float)) and not isinstance(value, bool)


def _is_int(value: Any) -> TypeGuard[int]:
    return isinstance(value, int) and not isinstance(value, bool)


def _parse_date(value: Any) -> date | None:
    if not isinstance(value, str):
        return None
    try:
        return date.fromisoformat(value)
    except ValueError:
        return None


def _check_close(
    violations: list[str],
    path: str,
    actual: Any,
    expected: float,
    *,
    tolerance: float = 0.2,
) -> None:
    if _is_number(actual) and abs(float(actual) - expected) > tolerance:
        violations.append(
            f"{path}: {actual} inconsistent with {expected:.1f} (tolerance {tolerance})"
        )


def _calendar_period_bounds(
    payload: Mapping[str, Any], period_kind: Literal["weekly", "monthly"]
) -> tuple[date, date, int] | None:
    """Return expected inclusive calendar bounds and length for the period id."""
    if period_kind == "weekly":
        match = _ISO_WEEK_RE.fullmatch(str(payload.get("iso_week", "")))
        if match is None:
            return None
        try:
            start = date.fromisocalendar(int(match.group(1)), int(match.group(2)), 1)
        except ValueError:
            return None
        return start, start + timedelta(days=6), 7
    match = _ISO_MONTH_RE.fullmatch(str(payload.get("month", "")))
    if match is None:
        return None
    try:
        year, month = int(match.group(1)), int(match.group(2))
        expected_days = calendar.monthrange(year, month)[1]
        start = date(year, month, 1)
    except ValueError:
        return None
    return start, start + timedelta(days=expected_days - 1), expected_days


def _validate_period(
    payload: Mapping[str, Any],
    period_kind: Literal["weekly", "monthly"],
    violations: list[str],
) -> None:
    """Validate period bounds, calendar length, coverage and status consistency."""
    period = payload.get("period")
    if not isinstance(period, Mapping):
        violations.append("period: missing or not an object")
        return

    bounds = _calendar_period_bounds(payload, period_kind)
    if bounds is None:
        id_field = "iso_week" if period_kind == "weekly" else "month"
        violations.append(f"{id_field}: invalid value {payload.get(id_field)!r}")
        return
    expected_from, expected_to, expected_days = bounds

    if period.get("from") != expected_from.isoformat():
        violations.append(
            f"period.from: {period.get('from')!r} != expected {expected_from.isoformat()!r}"
        )
    if period.get("to") != expected_to.isoformat():
        violations.append(
            f"period.to: {period.get('to')!r} != expected {expected_to.isoformat()!r}"
        )

    p_expected = period.get("expected_days")
    if p_expected != expected_days:
        violations.append(f"period.expected_days: {p_expected!r} != expected {expected_days}")

    raw_covered = period.get("covered_days")
    p_covered: int | None = None
    if not _is_int(raw_covered):
        violations.append(f"period.covered_days: expected integer, got {raw_covered!r}")
    else:
        p_covered = raw_covered
        if p_covered < 0 or p_covered > expected_days:
            violations.append(f"period.covered_days: {p_covered} outside [0, {expected_days}]")

    missing = period.get("missing_days")
    if not isinstance(missing, list):
        violations.append("period.missing_days: expected array")
    else:
        seen_missing: set[str] = set()
        for raw_missing in missing:
            parsed = _parse_date(raw_missing)
            if parsed is None or not (expected_from <= parsed <= expected_to):
                violations.append(
                    f"period.missing_days: invalid date {raw_missing!r} outside period"
                )
            elif raw_missing in seen_missing:
                violations.append(f"period.missing_days: duplicate date {raw_missing!r}")
            else:
                seen_missing.add(raw_missing)
        if p_covered is not None and len(missing) != expected_days - p_covered:
            violations.append(
                f"period.missing_days: {len(missing)} entries != "
                f"expected_days - covered_days ({expected_days - p_covered})"
            )

    if payload.get("status") != "ok":
        return
    if p_covered is not None and p_covered != expected_days:
        violations.append(
            f"status: 'ok' requires full coverage, got {p_covered}/{expected_days} days"
        )
    if isinstance(missing, list) and missing:
        violations.append("status: 'ok' requires empty period.missing_days")
    combined = payload.get("combined")
    if not isinstance(combined, Mapping):
        violations.append("status: 'ok' requires a combined section")
    elif combined.get("data_available") is not True:
        violations.append("status: 'ok' requires combined.data_available true")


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


def _validate_monthly_weeks(
    payload: Mapping[str, Any],
    violations: list[str],
) -> None:
    weeks = payload.get("weeks")
    if not isinstance(weeks, Sequence) or isinstance(weeks, (str, bytes)):
        violations.append("weeks: expected array")
        return
    if len(weeks) < 4 or len(weeks) > 6:
        violations.append(f"weeks: expected 4..6 fragments, got {len(weeks)}")

    period = payload.get("period")
    month_start: date | None = None
    month_end: date | None = None
    if isinstance(period, Mapping):
        month_start = _parse_date(period.get("from"))
        month_end = _parse_date(period.get("to"))

    sum_covered = 0
    sum_expected = 0
    has_weeks = False
    previous_end: date | None = None
    for idx, week in enumerate(weeks):
        if not isinstance(week, Mapping):
            violations.append(f"weeks[{idx}]: expected object")
            continue
        has_weeks = True
        w_cov = week.get("covered_days")
        w_exp = week.get("expected_days")
        _check_non_negative(violations, f"weeks[{idx}].covered_days", w_cov)
        _check_non_negative(violations, f"weeks[{idx}].expected_days", w_exp)
        if _is_number(w_cov) and _is_number(w_exp):
            sum_covered += int(w_cov)
            sum_expected += int(w_exp)
            if w_cov > w_exp:
                violations.append(f"weeks[{idx}]: covered_days {w_cov} > expected_days {w_exp}")
        coverage = week.get("coverage")
        if coverage not in _WEEK_COVERAGE_VALUES:
            violations.append(f"weeks[{idx}].coverage: unsupported value {coverage!r}")

        w_from = _parse_date(week.get("from"))
        w_to = _parse_date(week.get("to"))
        if w_from is None or w_to is None:
            violations.append(f"weeks[{idx}]: from/to must be ISO dates")
        else:
            expected_start = previous_end + timedelta(days=1) if previous_end else month_start
            if expected_start is not None and w_from != expected_start:
                if previous_end is None:
                    violations.append(f"weeks[{idx}].from: {w_from} != period.from {month_start}")
                else:
                    violations.append(
                        f"weeks[{idx}]: from {w_from} is not contiguous with {previous_end}"
                    )
            if w_to < w_from:
                violations.append(f"weeks[{idx}]: to {w_to} before from {w_from}")
            else:
                if month_end is not None and w_to > month_end:
                    violations.append(f"weeks[{idx}].to: {w_to} outside period ending {month_end}")
                previous_end = w_to
                if _is_number(w_exp) and int(w_exp) != (w_to - w_from).days + 1:
                    violations.append(
                        f"weeks[{idx}].expected_days: {w_exp} != "
                        f"fragment length {(w_to - w_from).days + 1}"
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
            _MAX_GPV_DAY_HOURS,
        )

    if has_weeks and isinstance(period, Mapping):
        p_cov = period.get("covered_days")
        if _is_number(p_cov) and sum_covered != int(p_cov):
            violations.append(
                f"weeks: sum covered_days {sum_covered} != period.covered_days {int(p_cov)}"
            )
        p_exp = period.get("expected_days")
        if _is_number(p_exp) and sum_expected != int(p_exp):
            violations.append(
                f"weeks: sum expected_days {sum_expected} != period.expected_days {int(p_exp)}"
            )
    if month_end is not None and previous_end is not None and previous_end != month_end:
        violations.append(f"weeks: last fragment ends at {previous_end}, not period.to {month_end}")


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
        else:
            unique_value = section.get(unique_field)
            section_hours = section.get("total_house_hours")
            section_avg = section.get(avg_field)
            if (
                _is_number(unique_value)
                and unique_value > 0
                and _is_number(section_hours)
                and _is_number(section_avg)
            ):
                _check_close(
                    violations,
                    f"{section_name}.{avg_field}",
                    section_avg,
                    float(section_hours) / float(unique_value),
                    tolerance=0.15,
                )

    gpv = payload.get("gpv")
    houses_by_sq: Any = None
    if isinstance(gpv, Mapping):
        _check_non_negative(violations, f"gpv.{affected_field}", gpv.get(affected_field))
        _check_non_negative(violations, "gpv.total_house_hours", gpv.get("total_house_hours"))
        _check_max_hours(violations, f"gpv.{avg_field}", gpv.get(avg_field), hours_limit)
        if period_kind in ("weekly", "monthly"):
            _check_non_negative(violations, "gpv.covered_days", gpv.get("covered_days"))
            _check_max_hours(
                violations,
                "gpv.avg_daily_outage_hours",
                gpv.get("avg_daily_outage_hours"),
                _MAX_GPV_DAY_HOURS,
            )
            houses_by_sq = gpv.get("houses_by_subqueue")
            if houses_by_sq is not None:
                if not isinstance(houses_by_sq, Mapping):
                    violations.append(
                        f"gpv.houses_by_subqueue: expected object or null, "
                        f"got {type(houses_by_sq).__name__}"
                    )
                else:
                    expected_sqs = set(SUBQUEUE_IDS)
                    actual_sqs = set(houses_by_sq)
                    missing_sqs = sorted(expected_sqs - actual_sqs)
                    extra_sqs = sorted(str(k) for k in actual_sqs - expected_sqs)
                    if missing_sqs:
                        violations.append(
                            f"gpv.houses_by_subqueue: missing keys {missing_sqs}"
                        )
                    if extra_sqs:
                        violations.append(
                            f"gpv.houses_by_subqueue: unexpected keys {extra_sqs}"
                        )
                    for sq in SUBQUEUE_IDS:
                        if sq not in houses_by_sq:
                            continue
                        cnt = houses_by_sq[sq]
                        if not _is_int(cnt):
                            violations.append(
                                f"gpv.houses_by_subqueue[{sq}]: expected integer, "
                                f"got {cnt!r}"
                            )
                        elif cnt < 0:
                            violations.append(
                                f"gpv.houses_by_subqueue[{sq}]: negative value {cnt}"
                            )
            gpv_days = gpv.get("days")
            if isinstance(gpv_days, Sequence) and not isinstance(gpv_days, (str, bytes)):
                expected_sqs = set(SUBQUEUE_IDS)
                available_days = 0
                valid_hbs_available_days = 0
                sq_sums = {sq: 0.0 for sq in SUBQUEUE_IDS}
                for idx, day in enumerate(gpv_days):
                    if not isinstance(day, Mapping):
                        continue
                    is_avail = day.get("data_available") is True
                    if is_avail:
                        available_days += 1
                    day_hbs = day.get("hours_by_subqueue")
                    if day_hbs is None:
                        continue
                    if not isinstance(day_hbs, Mapping):
                        violations.append(
                            f"gpv.days[{idx}].hours_by_subqueue: expected object or null, "
                            f"got {type(day_hbs).__name__}"
                        )
                        continue
                    actual_sqs = set(day_hbs)
                    missing_sqs = sorted(expected_sqs - actual_sqs)
                    extra_sqs = sorted(str(k) for k in actual_sqs - expected_sqs)
                    if missing_sqs:
                        violations.append(
                            f"gpv.days[{idx}].hours_by_subqueue: missing keys {missing_sqs}"
                        )
                    if extra_sqs:
                        violations.append(
                            f"gpv.days[{idx}].hours_by_subqueue: unexpected keys {extra_sqs}"
                        )
                    day_valid = not missing_sqs and not extra_sqs
                    for sq in SUBQUEUE_IDS:
                        if sq not in day_hbs:
                            day_valid = False
                            continue
                        val = day_hbs[sq]
                        if not _is_number(val):
                            violations.append(
                                f"gpv.days[{idx}].hours_by_subqueue[{sq}]: expected number, "
                                f"got {val!r}"
                            )
                            day_valid = False
                        elif val < 0.0 or val > _MAX_GPV_DAY_HOURS:
                            violations.append(
                                f"gpv.days[{idx}].hours_by_subqueue[{sq}]: {val} "
                                f"outside [0, {_MAX_GPV_DAY_HOURS}]"
                            )
                            day_valid = False
                    if is_avail and day_valid:
                        valid_hbs_available_days += 1
                        for sq in SUBQUEUE_IDS:
                            sq_sums[sq] += float(day_hbs[sq])
                if available_days > 0 and valid_hbs_available_days == available_days:
                    total_by_sq = gpv.get("total_hours_by_subqueue")
                    if isinstance(total_by_sq, Mapping):
                        for sq in SUBQUEUE_IDS:
                            total_val = total_by_sq.get(sq)
                            if _is_number(total_val):
                                _check_close(
                                    violations,
                                    f"gpv.total_hours_by_subqueue[{sq}]",
                                    total_val,
                                    sq_sums[sq],
                                    tolerance=0.2,
                                )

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
        if (
            _is_int(total_reg)
            and total_reg > 0
            and _is_int(comb_affected)
            and comb_affected <= total_reg
            and _is_number(combined.get("affected_addresses_pct"))
        ):
            expected_pct = round(float(comb_affected) / float(total_reg) * 100.0, 1)
            _check_close(
                violations,
                "combined.affected_addresses_pct",
                combined.get("affected_addresses_pct"),
                expected_pct,
                tolerance=0.11,
            )
        if period_kind == "monthly":
            _check_max_hours(
                violations,
                "combined.avg_daily_hours_per_affected_house",
                combined.get("avg_daily_hours_per_affected_house"),
                _MAX_DAILY_HOURS,
            )
            period = payload.get("period")
            if isinstance(period, Mapping):
                covered = period.get("covered_days")
                avg_hours = combined.get("avg_hours_per_affected_house")
                avg_daily = combined.get("avg_daily_hours_per_affected_house")
                if (
                    _is_number(covered)
                    and covered > 0
                    and _is_number(avg_hours)
                    and _is_number(avg_daily)
                ):
                    _check_close(
                        violations,
                        "combined.avg_daily_hours_per_affected_house",
                        avg_daily,
                        float(avg_hours) / float(covered),
                        tolerance=0.2,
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
            if (
                period_kind in ("weekly", "monthly")
                and _is_int(total_reg)
                and isinstance(houses_by_sq, Mapping)
            ):
                all_valid = True
                total_sq_sum = 0
                for sq in SUBQUEUE_IDS:
                    if sq not in houses_by_sq:
                        all_valid = False
                        continue
                    cnt = houses_by_sq[sq]
                    if not _is_int(cnt) or cnt < 0:
                        all_valid = False
                        continue
                    total_sq_sum += cnt
                    if cnt > total_reg:
                        violations.append(
                            f"gpv.houses_by_subqueue[{sq}]: {cnt} > "
                            f"combined.total_registry_houses {total_reg}"
                        )
                if all_valid and total_sq_sum < total_reg:
                    violations.append(
                        f"gpv.houses_by_subqueue: sum {total_sq_sum} < "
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
                row_hours = row.get("total_house_hours")
                row_avg = row.get("avg_hours_per_house")
                if (
                    _is_number(row_affected)
                    and row_affected > 0
                    and _is_number(row_hours)
                    and _is_number(row_avg)
                ):
                    _check_close(
                        violations,
                        f"combined.by_okruh[{okruh_id}].avg_hours_per_house",
                        row_avg,
                        float(row_hours) / float(row_affected),
                        tolerance=0.2,
                    )
                if (
                    _is_number(row_total)
                    and row_total > 0
                    and _is_number(row_affected)
                    and row_affected <= row_total
                    and _is_number(row.get("affected_addresses_pct"))
                ):
                    expected_row_pct = round(float(row_affected) / float(row_total) * 100.0, 1)
                    _check_close(
                        violations,
                        f"combined.by_okruh[{okruh_id}].affected_addresses_pct",
                        row.get("affected_addresses_pct"),
                        expected_row_pct,
                        tolerance=0.11,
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
        _validate_monthly_weeks(payload, violations)

    if period_kind in ("weekly", "monthly"):
        _validate_period(payload, period_kind, violations)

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

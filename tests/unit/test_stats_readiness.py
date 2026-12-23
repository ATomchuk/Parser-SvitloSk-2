"""Unit tests for the pure weekly/monthly period readiness contract."""

from __future__ import annotations

import copy
from datetime import date, datetime, timedelta
from typing import Any

from src.core import stats_readiness
from src.core.analytics import (
    build_monthly_stats,
    build_subqueues_registry_index,
    build_weekly_stats,
)
from src.core.clock import KYIV_TZ
from src.core.constants import ALL_LIGHT_GRID_48, SUBQUEUE_IDS
from src.core.stats_guard import period_ready, period_state

COMMUNITY_ID = "UA68040390000011141"


def _gpv_slice(day: date) -> dict[str, Any]:
    return {
        "schema_version": "1.0",
        "dataset": "gpv",
        "slice": "today",
        "date": day.isoformat(),
        "generated_at": f"{day.isoformat()}T23:00:00+02:00",
        "status": "updated",
        "revision": 1,
        "subqueues": {sq: {"grid_48": ALL_LIGHT_GRID_48} for sq in SUBQUEUE_IDS},
    }


def _registry() -> Any:
    return build_subqueues_registry_index(
        {
            "reference_version": "2026-11-30",
            "items": [
                {
                    "settlement_id": "UA_CITY",
                    "settlement": "м. Старокостянтинів",
                    "canonical_street": "Миру",
                    "aliases": [],
                    "house_key": "1",
                    "subqueues": ["1.1"],
                }
            ],
        },
        settlement_to_okruh={"UA_CITY": ("city_center", "м. Старокостянтинів")},
    )


def _full_weekly() -> dict[str, Any]:
    reg = _registry()
    monday = date(2026, 11, 30)
    week = [monday + timedelta(days=i) for i in range(7)]
    archives = {day: {"emergency": None, "planned": None, "gpv": _gpv_slice(day)} for day in week}
    return build_weekly_stats(
        2026,
        49,
        community_id=COMMUNITY_ID,
        generated_at=datetime(2026, 12, 7, 0, 3, tzinfo=KYIV_TZ),
        daily_raw_archives=archives,
        daily_registries={day: reg for day in week},
    )


def _full_monthly() -> dict[str, Any]:
    reg = _registry()
    days = [date(2027, 2, n) for n in range(1, 29)]
    archives = {day: {"emergency": None, "planned": None, "gpv": _gpv_slice(day)} for day in days}
    return build_monthly_stats(
        2027,
        2,
        community_id=COMMUNITY_ID,
        generated_at=datetime(2027, 3, 1, 0, 3, tzinfo=KYIV_TZ),
        daily_raw_archives=archives,
        daily_registries={day: reg for day in days},
    )


def test_full_weekly_and_monthly_are_ok_and_ready() -> None:
    weekly = _full_weekly()
    assert weekly["status"] == "ok"
    assert period_state("weekly", weekly) == "ok"
    assert period_ready(weekly) is True

    monthly = _full_monthly()
    assert monthly["status"] == "ok"
    assert period_state("monthly", monthly) == "ok"
    assert period_ready(monthly) is True


def test_partial_period_is_waiting_and_never_ready() -> None:
    partial = copy.deepcopy(_full_weekly())
    partial["period"]["covered_days"] = 6
    partial["period"]["missing_days"] = ["2026-12-06"]
    assert partial["status"] == "ok"  # stale builder status must not make it ready
    assert period_state("weekly", partial) == "waiting"
    assert period_ready(partial) is False
    partial["status"] = "waiting"
    assert period_ready(partial) is False

    monthly = copy.deepcopy(_full_monthly())
    monthly["period"]["covered_days"] = 27
    monthly["period"]["missing_days"] = ["2027-02-28"]
    assert period_state("monthly", monthly) == "waiting"
    assert period_ready(monthly) is False
    monthly["status"] = "waiting"
    assert period_ready(monthly) is False


def test_coverage_only_state_requires_calendar_consistency_and_combined() -> None:
    weekly = _full_weekly()

    no_combined = copy.deepcopy(weekly)
    del no_combined["combined"]
    assert period_state("weekly", no_combined) == "waiting"
    assert period_ready(no_combined) is False

    unavailable = copy.deepcopy(weekly)
    unavailable["combined"]["data_available"] = False
    assert period_state("weekly", unavailable) == "waiting"
    assert period_ready(unavailable) is False

    wrong_expected = copy.deepcopy(weekly)
    wrong_expected["period"]["expected_days"] = 6
    assert period_state("weekly", wrong_expected) == "waiting"

    non_empty_missing = copy.deepcopy(weekly)
    non_empty_missing["period"]["missing_days"] = ["2026-12-06"]
    assert period_state("weekly", non_empty_missing) == "waiting"

    covered_mismatch = copy.deepcopy(weekly)
    covered_mismatch["period"]["covered_days"] = 6
    covered_mismatch["period"]["missing_days"] = []
    assert period_state("weekly", covered_mismatch) == "waiting"


def test_full_coverage_without_registry_is_waiting() -> None:
    monday = date(2026, 11, 30)
    week = [monday + timedelta(days=i) for i in range(7)]
    archives = {day: {"emergency": None, "planned": None, "gpv": _gpv_slice(day)} for day in week}
    weekly = build_weekly_stats(
        2026,
        49,
        community_id=COMMUNITY_ID,
        generated_at=datetime(2026, 12, 7, 0, 3, tzinfo=KYIV_TZ),
        daily_raw_archives=archives,
    )
    assert weekly["period"]["covered_days"] == 7
    assert "combined" not in weekly
    assert weekly["status"] == "waiting"
    assert period_state("weekly", weekly) == "waiting"
    assert period_ready(weekly) is False


def test_malformed_and_placeholder_payloads_are_not_ready() -> None:
    assert period_ready(None) is False
    assert period_ready({}) is False
    placeholder = {
        "iso_week": None,
        "period": {"covered_days": 0, "expected_days": 7, "missing_days": []},
        "status": "waiting",
    }
    assert period_ready(placeholder) is False
    assert period_state("weekly", placeholder) == "waiting"

    bad_week = {
        "iso_week": "2026-W54",
        "period": {"covered_days": 7, "expected_days": 7, "missing_days": []},
    }
    assert period_state("weekly", bad_week) == "waiting"
    assert period_state("monthly", {"month": "2026-13"}) == "waiting"
    assert period_state("monthly", {"month": "2026-12", "period": "nope"}) == "waiting"
    assert period_state("weekly", {"iso_week": "2026-W49", "period": None}) == "waiting"

    invalid_kind: Any = "daily"
    try:
        period_state(invalid_kind, {})
    except ValueError:
        pass
    else:
        raise AssertionError("period_state must reject unsupported period kinds")


def test_stats_guard_reexports_readiness_helpers() -> None:
    from src.core import stats_guard

    assert stats_guard.period_ready is stats_readiness.period_ready
    assert stats_guard.period_state is stats_readiness.period_state

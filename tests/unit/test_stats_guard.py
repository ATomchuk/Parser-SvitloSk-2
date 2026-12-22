"""Unit tests for pure logical stats validation guards."""

from __future__ import annotations

from datetime import date, datetime
from typing import Any

from src.core.analytics import (
    build_daily_stats,
    build_monthly_stats,
    build_subqueues_registry_index,
    build_weekly_stats,
)
from src.core.clock import KYIV_TZ
from src.core.constants import ALL_LIGHT_GRID_48
from src.core.stats_guard import (
    validate_daily_stats,
    validate_monthly_stats,
    validate_weekly_stats,
)

COMMUNITY_ID = "UA68040390000011141"


def _sample_reg() -> Any:
    return build_subqueues_registry_index(
        {
            "reference_version": "2026-12-18",
            "items": [
                {
                    "settlement_id": "UA_CITY",
                    "settlement": "м. Старокостянтинів",
                    "canonical_street": "Миру",
                    "aliases": [],
                    "house_key": "1",
                    "subqueues": ["1.1"],
                },
                {
                    "settlement_id": "UA_CITY",
                    "settlement": "м. Старокостянтинів",
                    "canonical_street": "Миру",
                    "aliases": [],
                    "house_key": "2",
                    "subqueues": ["1.1"],
                },
            ],
        },
        settlement_to_okruh={"UA_CITY": ("city_center", "м. Старокостянтинів")},
    )


def test_clean_daily_and_weekly_pass_guard() -> None:
    d_day = date(2026, 12, 18)
    reg = _sample_reg()
    gpv_slice = {
        "schema_version": "1.0",
        "dataset": "gpv",
        "slice": "today",
        "date": d_day.isoformat(),
        "generated_at": "2026-12-18T23:00:00+02:00",
        "status": "updated",
        "revision": 1,
        "subqueues": {"1.1": {"grid_48": "0" * 4 + ALL_LIGHT_GRID_48[4:]}},
    }
    daily = build_daily_stats(
        d_day,
        community_id=COMMUNITY_ID,
        generated_at=datetime(2026, 12, 19, 0, 3, tzinfo=KYIV_TZ),
        emergency_slice=None,
        planned_slice=None,
        gpv_slice=gpv_slice,
        registry_index=reg,
    )
    weekly = build_weekly_stats(
        2026,
        51,
        community_id=COMMUNITY_ID,
        generated_at=datetime(2026, 12, 21, 0, 3, tzinfo=KYIV_TZ),
        daily_raw_archives={d_day: {"emergency": None, "planned": None, "gpv": gpv_slice}},
        daily_registries={d_day: reg},
    )
    assert validate_daily_stats(daily) == []
    assert validate_weekly_stats(weekly) == []


def test_weekly_guard_catches_affected_gt_total_pct_sum_and_hours() -> None:
    bad_weekly = {
        "emergency": {
            "affected_addresses_pct": 100.1,
            "total_house_hours": -5.0,
            "avg_hours_per_affected_house": 180.0,
        },
        "planned": {
            "affected_addresses_pct": 0.0,
        },
        "gpv": {
            "affected_houses_week": 14905,
            "total_house_hours": 1000.0,
            "avg_hours_per_affected_house": 10.0,
        },
        "combined": {
            "total_registry_houses": 14884,
            "affected_houses_week": 14901,
            "affected_addresses_pct": 100.1,
            "total_house_hours": 1000.0,
            "avg_hours_per_affected_house": 20.0,
            "overlap_house_hours": 0.0,
            "unmatched_event_houses": 0,
            "by_okruh": [
                {
                    "okruh_id": "city_center",
                    "total_houses": 6277,
                    "affected_houses": 6284,
                    "affected_addresses_pct": 100.1,
                    "total_house_hours": 500.0,
                },
            ],
        },
    }
    violations = validate_weekly_stats(bad_weekly)
    joined = "\n".join(violations)
    assert "emergency.affected_addresses_pct: 100.1 outside [0, 100]" in joined
    assert "emergency.total_house_hours: negative value -5.0" in joined
    assert "emergency.avg_hours_per_affected_house: 180.0 exceeds 175.0" in joined
    assert "combined: affected_houses_week 14901 > total_registry_houses 14884" in joined
    assert "gpv: affected_houses_week 14905 > combined.total_registry_houses 14884" in joined
    assert "combined.by_okruh[city_center]: affected_houses 6284 > total_houses 6277" in joined
    assert "sum total_houses 6277 != total_registry_houses 14884" in joined
    assert "sum affected_houses 6284 != affected_houses_week 14901" in joined


def test_daily_guard_catches_hours_over_dst_limit_and_pct() -> None:
    bad_daily = {
        "emergency": {
            "affected_addresses_pct": -1.0,
            "avg_hours_per_house": 26.0,
            "max_hours": 27.0,
        },
        "gpv": {
            "avg_hours_per_house": 25.5,
        },
        "combined": {
            "total_registry_houses": 2,
            "affected_houses": 3,
            "affected_addresses_pct": 150.0,
            "avg_hours_per_house": 26.0,
            "by_okruh": [],
        },
    }
    violations = validate_daily_stats(bad_daily)
    joined = "\n".join(violations)
    assert "emergency.affected_addresses_pct: -1.0 outside [0, 100]" in joined
    assert "emergency.avg_hours_per_house: 26.0 exceeds 25.0" in joined
    assert "emergency.max_hours: 27.0 exceeds 25.0" in joined
    assert "gpv.avg_hours_per_house: 25.5 exceeds 25.0" in joined
    assert "combined.affected_houses" not in joined or "3 > total_registry_houses 2" in joined
    assert "combined.affected_addresses_pct: 150.0 outside [0, 100]" in joined
    assert "combined.avg_hours_per_house: 26.0 exceeds 25.0" in joined


def test_monthly_guard_clean_and_violations() -> None:
    d_day = date(2026, 12, 18)
    reg = _sample_reg()
    gpv_slice = {
        "schema_version": "1.0",
        "dataset": "gpv",
        "slice": "today",
        "date": d_day.isoformat(),
        "generated_at": "2026-12-18T23:00:00+02:00",
        "status": "updated",
        "revision": 1,
        "subqueues": {"1.1": {"grid_48": "0" * 4 + ALL_LIGHT_GRID_48[4:]}},
    }
    monthly = build_monthly_stats(
        2026,
        12,
        community_id=COMMUNITY_ID,
        generated_at=datetime(2027, 1, 1, 0, 3, tzinfo=KYIV_TZ),
        daily_raw_archives={d_day: {"emergency": None, "planned": None, "gpv": gpv_slice}},
        daily_registries={d_day: reg},
    )
    assert validate_monthly_stats(monthly) == []

    bad_monthly = {
        "period": {"covered_days": 10},
        "weeks": [
            {
                "covered_days": 4,
                "expected_days": 3,
                "combined_avg_daily_hours_per_affected_house": 26.0,
                "gpv_avg_daily_outage_hours": 24.5,
            },
            {
                "covered_days": 5,
                "expected_days": 7,
                "combined_avg_daily_hours_per_affected_house": 10.0,
                "gpv_avg_daily_outage_hours": 8.0,
            },
        ],
        "emergency": {
            "affected_addresses_pct": 105.0,
            "avg_hours_per_affected_house": 780.0,
            "total_house_hours": -1.0,
        },
        "gpv": {
            "affected_houses_month": 3,
        },
        "combined": {
            "total_registry_houses": 2,
            "affected_houses_month": 3,
            "affected_addresses_pct": 150.0,
            "avg_hours_per_affected_house": 776.0,
            "avg_daily_hours_per_affected_house": 26.0,
            "by_okruh": [
                {
                    "okruh_id": "city_center",
                    "total_houses": 1,
                    "affected_houses": 2,
                    "affected_addresses_pct": 200.0,
                    "total_house_hours": 10.0,
                }
            ],
        },
    }
    violations = "\n".join(validate_monthly_stats(bad_monthly))
    assert "emergency.affected_addresses_pct: 105.0 outside [0, 100]" in violations
    assert "emergency.avg_hours_per_affected_house: 780.0 exceeds 775.0" in violations
    assert "emergency.total_house_hours: negative value -1.0" in violations
    assert "combined: affected_houses_month 3 > total_registry_houses 2" in violations
    assert "combined.avg_hours_per_affected_house: 776.0 exceeds 775.0" in violations
    assert "combined.avg_daily_hours_per_affected_house: 26.0 exceeds 25.0" in violations
    assert "gpv: affected_houses_month 3 > combined.total_registry_houses 2" in violations
    assert "combined.by_okruh[city_center]: affected_houses 2 > total_houses 1" in violations
    assert "sum total_houses 1 != total_registry_houses 2" in violations
    assert "sum affected_houses 2 != affected_houses_month 3" in violations
    assert "weeks[0]: covered_days 4 > expected_days 3" in violations
    assert "weeks[0].combined_avg_daily_hours_per_affected_house: 26.0 exceeds 25.0" in violations
    assert "weeks[0].gpv_avg_daily_outage_hours: 24.5 exceeds 24.0" in violations
    assert "weeks: sum covered_days 9 != period.covered_days 10" in violations

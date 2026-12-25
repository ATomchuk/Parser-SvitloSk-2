"""Unit tests for pure logical stats validation guards."""

from __future__ import annotations

import copy
from datetime import date, datetime, timedelta
from typing import Any

from src.core.analytics import (
    build_daily_stats,
    build_monthly_stats,
    build_subqueues_registry_index,
    build_weekly_stats,
)
from src.core.clock import KYIV_TZ
from src.core.constants import ALL_LIGHT_GRID_48, SUBQUEUE_IDS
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


def _gpv_day(day: date) -> dict[str, Any]:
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


def _emergency_event(day: date, houses: list[str]) -> dict[str, Any]:
    start = f"{day.isoformat()}T08:00:00+02:00"
    end = f"{day.isoformat()}T10:00:00+02:00"
    return {
        "event_id": f"g-{day.isoformat()}",
        "event_uid": f"uid-{day.isoformat()}",
        "kind": "emergency",
        "state": "restored",
        "is_overdue": False,
        "starts_at": start,
        "ends_at": end,
        "resolved_at": end,
        "first_seen_at": start,
        "last_seen_at": end,
        "territory": {
            "community_id": COMMUNITY_ID,
            "unit_type": "administrative_center",
            "okrug_id": None,
            "okrug_name": None,
            "settlement_id": "UA_CITY",
            "settlement": "м. Старокостянтинів",
        },
        "addresses": [{"street": "Миру", "houses": houses, "address_status": "verified"}],
        "changes": [{"at": start, "type": "added"}],
    }


def _emergency_slice(day: date, houses: list[str]) -> dict[str, Any]:
    events = [_emergency_event(day, houses)] if houses else []
    return {
        "schema_version": "1.0",
        "dataset": "emergency",
        "slice": "today",
        "date": day.isoformat(),
        "generated_at": f"{day.isoformat()}T22:00:00+02:00",
        "source_url": "https://hoe.com.ua/shutdown/all",
        "status": "ok",
        "events": events,
        "summary": {
            "total_events": len(events),
            "active_or_upcoming": 0,
            "affected_settlements": 1 if events else 0,
        },
    }


def _guard_registry() -> Any:
    return build_subqueues_registry_index(
        {
            "reference_version": "2026-11-30",
            "items": [
                {
                    "settlement_id": "UA_CITY",
                    "settlement": "м. Старокостянтинів",
                    "canonical_street": "Миру",
                    "aliases": [],
                    "house_key": house,
                    "subqueues": ["1.1"],
                }
                for house in ("1", "2")
            ],
        },
        settlement_to_okruh={"UA_CITY": ("city_center", "м. Старокостянтинів")},
    )


def _guard_full_weekly(*, with_event: bool = False) -> dict[str, Any]:
    reg = _guard_registry()
    monday = date(2026, 11, 30)
    days = [monday + timedelta(days=i) for i in range(7)]
    archives: dict[date, dict[str, Any]] = {}
    for day in days:
        houses = ["1"] if with_event and day == monday else []
        archives[day] = {
            "emergency": _emergency_slice(day, houses),
            "planned": None,
            "gpv": _gpv_day(day),
        }
    return build_weekly_stats(
        2026,
        49,
        community_id=COMMUNITY_ID,
        generated_at=datetime(2026, 12, 7, 0, 3, tzinfo=KYIV_TZ),
        daily_raw_archives=archives,
        daily_registries={day: reg for day in days},
    )


def _guard_full_monthly() -> dict[str, Any]:
    reg = _guard_registry()
    days = [date(2027, 2, n) for n in range(1, 29)]
    archives: dict[date, dict[str, Any]] = {
        day: {"emergency": None, "planned": None, "gpv": _gpv_day(day)} for day in days
    }
    return build_monthly_stats(
        2027,
        2,
        community_id=COMMUNITY_ID,
        generated_at=datetime(2027, 3, 1, 0, 3, tzinfo=KYIV_TZ),
        daily_raw_archives=archives,
        daily_registries={day: reg for day in days},
    )


def test_guard_accepts_full_weekly_and_monthly_with_consistency() -> None:
    weekly = _guard_full_weekly(with_event=True)
    assert weekly["status"] == "ok"
    assert validate_weekly_stats(weekly) == []
    monthly = _guard_full_monthly()
    assert monthly["status"] == "ok"
    assert validate_monthly_stats(monthly) == []


def test_guard_weekly_status_calendar_and_combined_rules() -> None:
    weekly = _guard_full_weekly()
    assert validate_weekly_stats(weekly) == []

    partial = copy.deepcopy(weekly)
    partial["status"] = "waiting"
    partial["period"]["covered_days"] = 6
    partial["period"]["missing_days"] = ["2026-12-06"]
    assert validate_weekly_stats(partial) == []

    bad_status = copy.deepcopy(partial)
    bad_status["status"] = "ok"
    joined = "\n".join(validate_weekly_stats(bad_status))
    assert "status: 'ok' requires full coverage, got 6/7 days" in joined
    assert "status: 'ok' requires empty period.missing_days" in joined

    bad_combined = copy.deepcopy(weekly)
    bad_combined["combined"]["data_available"] = False
    joined = "\n".join(validate_weekly_stats(bad_combined))
    assert "status: 'ok' requires combined.data_available true" in joined

    missing_combined = copy.deepcopy(weekly)
    del missing_combined["combined"]
    joined = "\n".join(validate_weekly_stats(missing_combined))
    assert "status: 'ok' requires a combined section" in joined

    bad_calendar = copy.deepcopy(weekly)
    bad_calendar["period"]["from"] = "2026-11-29"
    bad_calendar["period"]["to"] = "2026-12-05"
    joined = "\n".join(validate_weekly_stats(bad_calendar))
    assert "period.from: '2026-11-29' != expected '2026-11-30'" in joined
    assert "period.to: '2026-12-05' != expected '2026-12-06'" in joined

    bad_expected = copy.deepcopy(weekly)
    bad_expected["period"]["expected_days"] = 6
    joined = "\n".join(validate_weekly_stats(bad_expected))
    assert "period.expected_days: 6 != expected 7" in joined

    bad_invalid = copy.deepcopy(weekly)
    bad_invalid["iso_week"] = "2026-W54"
    joined = "\n".join(validate_weekly_stats(bad_invalid))
    assert "iso_week: invalid value '2026-W54'" in joined

    bad_missing = copy.deepcopy(weekly)
    bad_missing["period"]["covered_days"] = 5
    bad_missing["period"]["missing_days"] = ["2026-12-06", "2026-12-06"]
    joined = "\n".join(validate_weekly_stats(bad_missing))
    assert "period.missing_days: duplicate date '2026-12-06'" in joined


def test_guard_weekly_average_and_percentage_consistency() -> None:
    weekly = _guard_full_weekly(with_event=True)
    assert validate_weekly_stats(weekly) == []

    bad_avg = copy.deepcopy(weekly)
    bad_avg["emergency"]["total_house_hours"] = 4.0
    joined = "\n".join(validate_weekly_stats(bad_avg))
    assert "emergency.avg_hours_per_affected_house: 2.0 inconsistent with 4.0" in joined

    bad_pct = copy.deepcopy(weekly)
    bad_pct["combined"]["affected_addresses_pct"] = 10.0
    joined = "\n".join(validate_weekly_stats(bad_pct))
    assert "combined.affected_addresses_pct: 10.0 inconsistent with 50.0" in joined

    bad_row_pct = copy.deepcopy(weekly)
    bad_row_pct["combined"]["by_okruh"][0]["affected_addresses_pct"] = 10.0
    joined = "\n".join(validate_weekly_stats(bad_row_pct))
    assert (
        "combined.by_okruh[city_center].affected_addresses_pct: 10.0 inconsistent with 50.0"
        in joined
    )

    bad_row_avg = copy.deepcopy(weekly)
    bad_row_avg["combined"]["by_okruh"][0]["avg_hours_per_house"] = 9.0
    joined = "\n".join(validate_weekly_stats(bad_row_avg))
    assert "combined.by_okruh[city_center].avg_hours_per_house: 9.0 inconsistent with 2.0" in joined


def test_guard_monthly_fragments_and_coverage_rules() -> None:
    monthly = _guard_full_monthly()
    assert validate_monthly_stats(monthly) == []

    too_few = copy.deepcopy(monthly)
    too_few["weeks"] = too_few["weeks"][:-1]
    joined = "\n".join(validate_monthly_stats(too_few))
    assert "weeks: expected 4..6 fragments, got 3" in joined
    assert "weeks: sum expected_days 21 != period.expected_days 28" in joined
    assert "weeks: last fragment ends at 2027-02-21, not period.to 2027-02-28" in joined

    bad_coverage = copy.deepcopy(monthly)
    bad_coverage["weeks"][0]["coverage"] = "weird"
    joined = "\n".join(validate_monthly_stats(bad_coverage))
    assert "weeks[0].coverage: unsupported value 'weird'" in joined

    gap = copy.deepcopy(monthly)
    gap["weeks"][1]["from"] = "2027-02-09"
    joined = "\n".join(validate_monthly_stats(gap))
    assert "weeks[1]: from 2027-02-09 is not contiguous with 2027-02-07" in joined

    bad_len = copy.deepcopy(monthly)
    bad_len["weeks"][0]["to"] = "2027-02-06"
    joined = "\n".join(validate_monthly_stats(bad_len))
    assert "weeks[0].expected_days: 7 != fragment length 6" in joined

    bad_frag_cov = copy.deepcopy(monthly)
    bad_frag_cov["weeks"][0]["covered_days"] = 6
    joined = "\n".join(validate_monthly_stats(bad_frag_cov))
    assert "weeks: sum covered_days 27 != period.covered_days 28" in joined

    bad_partial_status = copy.deepcopy(monthly)
    bad_partial_status["period"]["covered_days"] = 27
    bad_partial_status["period"]["missing_days"] = ["2027-02-28"]
    bad_partial_status["weeks"][3]["covered_days"] = 6
    joined = "\n".join(validate_monthly_stats(bad_partial_status))
    assert "status: 'ok' requires full coverage, got 27/28 days" in joined

    waiting_partial = copy.deepcopy(bad_partial_status)
    waiting_partial["status"] = "waiting"
    assert validate_monthly_stats(waiting_partial) == []


def test_guard_houses_by_subqueue_weekly_and_monthly() -> None:
    cases = [
        ("weekly", _guard_full_weekly(), validate_weekly_stats),
        ("monthly", _guard_full_monthly(), validate_monthly_stats),
    ]
    for kind, base, validator in cases:
        total_reg = base["combined"]["total_registry_houses"]
        assert total_reg == 2

        # Valid multi-subqueue case: sum > total_registry_houses, each sq <= total_registry_houses
        multi = copy.deepcopy(base)
        hbs_multi = {sq: 0 for sq in SUBQUEUE_IDS}
        hbs_multi["1.1"] = 1
        hbs_multi["2.1"] = 1
        hbs_multi["2.2"] = 1
        multi["gpv"]["houses_by_subqueue"] = hbs_multi
        assert validator(multi) == [], kind

        # Frozen-archive compatibility: None or omitted passes
        with_none = copy.deepcopy(base)
        with_none["gpv"]["houses_by_subqueue"] = None
        assert validator(with_none) == [], kind
        omitted = copy.deepcopy(base)
        omitted["gpv"].pop("houses_by_subqueue", None)
        assert validator(omitted) == [], kind

        # Value > total_registry_houses rejected
        too_big = copy.deepcopy(base)
        hbs_big = {sq: 0 for sq in SUBQUEUE_IDS}
        hbs_big["1.1"] = total_reg + 1
        too_big["gpv"]["houses_by_subqueue"] = hbs_big
        expected_msg = (
            f"gpv.houses_by_subqueue[1.1]: {total_reg + 1} > "
            f"combined.total_registry_houses {total_reg}"
        )
        assert expected_msg in "\n".join(validator(too_big)), kind

        # Negative value rejected
        neg = copy.deepcopy(base)
        hbs_neg = {sq: 0 for sq in SUBQUEUE_IDS}
        hbs_neg["1.1"] = total_reg
        hbs_neg["3.2"] = -1
        neg["gpv"]["houses_by_subqueue"] = hbs_neg
        assert "gpv.houses_by_subqueue[3.2]: negative value -1" in "\n".join(validator(neg)), kind

        # Bool / float value rejected
        bad_types = copy.deepcopy(base)
        hbs_types: dict[str, Any] = {sq: 0 for sq in SUBQUEUE_IDS}
        hbs_types["1.1"] = True
        hbs_types["1.2"] = 1.0
        bad_types["gpv"]["houses_by_subqueue"] = hbs_types
        joined_types = "\n".join(validator(bad_types))
        assert "gpv.houses_by_subqueue[1.1]: expected integer, got True" in joined_types, kind
        assert "gpv.houses_by_subqueue[1.2]: expected integer, got 1.0" in joined_types, kind

        # Missing key and unexpected extra key rejected
        bad_keys = copy.deepcopy(base)
        hbs_keys = {sq: 0 for sq in SUBQUEUE_IDS if sq != "6.2"}
        hbs_keys["1.1"] = total_reg
        hbs_keys["7.1"] = 0
        bad_keys["gpv"]["houses_by_subqueue"] = hbs_keys
        joined_keys = "\n".join(validator(bad_keys))
        assert "gpv.houses_by_subqueue: missing keys ['6.2']" in joined_keys, kind
        assert "gpv.houses_by_subqueue: unexpected keys ['7.1']" in joined_keys, kind

        # Sum < total_registry_houses rejected
        too_small = copy.deepcopy(base)
        hbs_small = {sq: 0 for sq in SUBQUEUE_IDS}
        hbs_small["1.1"] = 1
        too_small["gpv"]["houses_by_subqueue"] = hbs_small
        assert (
            f"gpv.houses_by_subqueue: sum 1 < combined.total_registry_houses {total_reg}"
            in "\n".join(validator(too_small))
        ), kind

        # Non-mapping rejected
        non_map = copy.deepcopy(base)
        non_map["gpv"]["houses_by_subqueue"] = [1, 2]
        assert "gpv.houses_by_subqueue: expected object or null, got list" in "\n".join(
            validator(non_map)
        ), kind


def test_guard_gpv_days_hours_by_subqueue_weekly_and_monthly() -> None:
    cases = [
        ("weekly", _guard_full_weekly(), validate_weekly_stats),
        ("monthly", _guard_full_monthly(), validate_monthly_stats),
    ]
    for kind, base, validator in cases:
        assert validator(base) == [], kind

        # Legacy frozen archive: hours_by_subqueue omitted or None passes
        omitted = copy.deepcopy(base)
        for day in omitted["gpv"]["days"]:
            day.pop("hours_by_subqueue", None)
        assert validator(omitted) == [], kind

        with_none = copy.deepcopy(base)
        for day in with_none["gpv"]["days"]:
            day["hours_by_subqueue"] = None
        assert validator(with_none) == [], kind

        # Out-of-range values (> 24 or < 0) rejected
        bad_range = copy.deepcopy(base)
        bad_range["gpv"]["days"][0]["hours_by_subqueue"]["1.1"] = 24.5
        bad_range["gpv"]["days"][0]["hours_by_subqueue"]["1.2"] = -0.5
        joined_range = "\n".join(validator(bad_range))
        assert "gpv.days[0].hours_by_subqueue[1.1]: 24.5 outside [0, 24.0]" in joined_range, kind
        assert "gpv.days[0].hours_by_subqueue[1.2]: -0.5 outside [0, 24.0]" in joined_range, kind

        # Bool / non-number rejected
        bad_types = copy.deepcopy(base)
        bad_types["gpv"]["days"][0]["hours_by_subqueue"]["1.1"] = True
        bad_types["gpv"]["days"][0]["hours_by_subqueue"]["1.2"] = "2.0"
        joined_types = "\n".join(validator(bad_types))
        assert "gpv.days[0].hours_by_subqueue[1.1]: expected number, got True" in joined_types, kind
        assert "gpv.days[0].hours_by_subqueue[1.2]: expected number, got '2.0'" in joined_types, (
            kind
        )

        # Missing key and unexpected extra key rejected
        bad_keys = copy.deepcopy(base)
        day_hbs = {sq: 0.0 for sq in SUBQUEUE_IDS if sq != "6.2"}
        day_hbs["7.1"] = 1.0
        bad_keys["gpv"]["days"][0]["hours_by_subqueue"] = day_hbs
        joined_keys = "\n".join(validator(bad_keys))
        assert "gpv.days[0].hours_by_subqueue: missing keys ['6.2']" in joined_keys, kind
        assert "gpv.days[0].hours_by_subqueue: unexpected keys ['7.1']" in joined_keys, kind

        # Non-mapping rejected
        non_map = copy.deepcopy(base)
        non_map["gpv"]["days"][0]["hours_by_subqueue"] = [0.0] * 12
        assert "gpv.days[0].hours_by_subqueue: expected object or null, got list" in "\n".join(
            validator(non_map)
        ), kind

        # Sum mismatch rejected when all available days carry hours_by_subqueue
        bad_sum = copy.deepcopy(base)
        bad_sum["gpv"]["total_hours_by_subqueue"]["1.1"] += 1.0
        assert "gpv.total_hours_by_subqueue[1.1]" in "\n".join(validator(bad_sum)), kind

        # Sum check skipped if at least one available day lacks hours_by_subqueue (None)
        partial_hbs = copy.deepcopy(base)
        partial_hbs["gpv"]["days"][0]["hours_by_subqueue"] = None
        partial_hbs["gpv"]["total_hours_by_subqueue"]["1.1"] += 1.0
        assert validator(partial_hbs) == [], kind

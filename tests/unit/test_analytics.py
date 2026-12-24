"""Unit and schema-contract tests for pure daily and weekly outage/GPV analytics."""

from __future__ import annotations

import copy
import json
from datetime import date, datetime
from pathlib import Path
from typing import Any

from jsonschema import Draft202012Validator, FormatChecker

from src.core.analytics import (
    build_daily_stats,
    build_monthly_stats,
    build_subqueues_registry_index,
    build_waiting_stats_placeholders,
    build_weekly_stats,
    merge_intervals,
)
from src.core.clock import KYIV_TZ
from src.core.constants import ALL_LIGHT_GRID_48, SUBQUEUE_IDS
from src.core.stats_guard import (
    validate_daily_stats,
    validate_monthly_stats,
    validate_weekly_stats,
)

ROOT = Path(__file__).resolve().parent.parent.parent
COMMUNITY_ID = "UA68040390000011141"


def _validate(schema_name: str, payload: Any) -> None:
    schema = json.loads((ROOT / "schemas" / schema_name).read_text(encoding="utf-8"))
    Draft202012Validator(schema, format_checker=FormatChecker()).validate(payload)


def _addr_event(
    event_id: str,
    *,
    kind: str = "emergency",
    state: str = "restored",
    starts_at: str,
    ends_at: str | None,
    resolved_at: str | None = None,
    last_seen_at: str,
    settlement_id: str = "UA68040390010084208",
    settlement: str = "м. Старокостянтинів",
    street: str = "вул. Острозького",
    houses: list[str] | None = None,
) -> dict[str, Any]:
    ev: dict[str, Any] = {
        "event_id": event_id,
        "event_uid": f"uid-{event_id}",
        "kind": kind,
        "state": state,
        "is_overdue": False,
        "starts_at": starts_at,
        "ends_at": ends_at,
        "first_seen_at": starts_at,
        "last_seen_at": last_seen_at,
        "territory": {
            "community_id": COMMUNITY_ID,
            "unit_type": "administrative_center",
            "okrug_id": None,
            "okrug_name": None,
            "settlement_id": settlement_id,
            "settlement": settlement,
        },
        "addresses": [
            {
                "street": street,
                "houses": ["1", "2"] if houses is None else houses,
                "address_status": "verified",
            }
        ],
        "changes": [{"at": starts_at, "type": "added"}],
    }
    if resolved_at is not None:
        ev["resolved_at"] = resolved_at
    return ev


def _addr_slice(
    dataset: str,
    target_date: date,
    events: list[dict[str, Any]],
    *,
    status: str = "ok",
    generated_at: str | None = None,
) -> dict[str, Any]:
    return {
        "schema_version": "1.0",
        "dataset": dataset,
        "slice": "today",
        "date": target_date.isoformat(),
        "generated_at": generated_at or f"{target_date.isoformat()}T23:30:00+02:00",
        "source_url": "https://hoe.com.ua/shutdown/all",
        "status": status,
        "events": events,
        "summary": {
            "total_events": len(events),
            "active_or_upcoming": 0,
            "affected_settlements": len({e["territory"]["settlement_id"] for e in events}),
        },
    }


def _gpv_slice(
    target_date: date,
    *,
    status: str = "initial",
    revision: int = 1,
    grid_by_subqueue: dict[str, str] | None = None,
    generated_at: str | None = None,
) -> dict[str, Any]:
    grids = grid_by_subqueue or {}
    subqueues = {
        sq: {"intervals": [], "grid_48": grids.get(sq, ALL_LIGHT_GRID_48)} for sq in SUBQUEUE_IDS
    }
    return {
        "schema_version": "1.0",
        "dataset": "gpv",
        "slice": "today",
        "date": target_date.isoformat(),
        "status": status,
        "revision": revision,
        "generated_at": generated_at or f"{target_date.isoformat()}T22:35:00+02:00",
        "source_url": "https://hoe.com.ua/page/pogodinni-vidkljuchennja",
        "subqueues": subqueues,
    }


def test_waiting_placeholders_validate_against_schemas() -> None:
    now = datetime(2026, 12, 1, 0, 3, tzinfo=KYIV_TZ)
    daily, weekly = build_waiting_stats_placeholders(community_id=COMMUNITY_ID, generated_at=now)
    _validate("stats-daily.schema.json", daily)
    _validate("stats-weekly.schema.json", weekly)
    assert daily["status"] == "waiting"
    assert daily["is_final"] is False
    assert daily["emergency"]["data_available"] is False
    assert daily["gpv"]["avg_outage_hours"] is None
    assert weekly["status"] == "waiting"
    assert weekly["period"]["covered_days"] == 0


def test_merge_intervals_and_overlapping_house_outages() -> None:
    d = date(2026, 12, 1)
    t1 = datetime(2026, 12, 1, 8, 0, tzinfo=KYIV_TZ)
    t2 = datetime(2026, 12, 1, 11, 0, tzinfo=KYIV_TZ)
    t3 = datetime(2026, 12, 1, 10, 0, tzinfo=KYIV_TZ)
    t4 = datetime(2026, 12, 1, 12, 30, tzinfo=KYIV_TZ)
    assert merge_intervals([(t3, t4), (t1, t2)]) == [(t1, t4)]

    em = _addr_slice(
        "emergency",
        d,
        [
            _addr_event(
                "e1",
                starts_at="2026-12-01T08:00:00+02:00",
                ends_at="2026-12-01T11:00:00+02:00",
                resolved_at="2026-12-01T11:00:00+02:00",
                last_seen_at="2026-12-01T11:30:00+02:00",
                houses=["10"],
            ),
            _addr_event(
                "e2",
                starts_at="2026-12-01T10:00:00+02:00",
                ends_at="2026-12-01T12:30:00+02:00",
                resolved_at="2026-12-01T12:30:00+02:00",
                last_seen_at="2026-12-01T13:00:00+02:00",
                houses=["10", "12"],
            ),
        ],
    )
    daily = build_daily_stats(
        d,
        community_id=COMMUNITY_ID,
        generated_at=datetime(2026, 12, 2, 0, 3, tzinfo=KYIV_TZ),
        emergency_slice=em,
        planned_slice=None,
        gpv_slice=None,
    )
    _validate("stats-daily.schema.json", daily)
    sec = daily["emergency"]
    assert sec["unique_houses"] == 2
    assert sec["house_outage_occurrences"] == 3
    # House 10 = 4.5h (merged), house 12 = 2.5h -> total 7.0h, avg 3.5h, max 4.5h
    assert sec["total_house_hours"] == 7.0
    assert sec["avg_hours_per_house"] == 3.5
    assert sec["max_hours"] == 4.5
    assert sec["active_window_hours"] == 4.5
    assert daily["planned"]["data_available"] is False


def test_midnight_crossing_clipping_across_two_days() -> None:
    d1 = date(2026, 12, 1)
    d2 = date(2026, 12, 2)
    cross_ev = _addr_event(
        "cross",
        starts_at="2026-12-01T23:00:00+02:00",
        ends_at="2026-12-02T03:00:00+02:00",
        resolved_at="2026-12-02T03:00:00+02:00",
        last_seen_at="2026-12-02T03:30:00+02:00",
        houses=["5"],
    )
    s1 = build_daily_stats(
        d1,
        community_id=COMMUNITY_ID,
        generated_at=datetime(2026, 12, 2, 0, 3, tzinfo=KYIV_TZ),
        emergency_slice=_addr_slice("emergency", d1, [cross_ev]),
        planned_slice=None,
        gpv_slice=None,
    )
    s2 = build_daily_stats(
        d2,
        community_id=COMMUNITY_ID,
        generated_at=datetime(2026, 12, 3, 0, 3, tzinfo=KYIV_TZ),
        emergency_slice=_addr_slice("emergency", d2, [cross_ev]),
        planned_slice=None,
        gpv_slice=None,
    )
    _validate("stats-daily.schema.json", s1)
    _validate("stats-daily.schema.json", s2)
    assert s1["emergency"]["total_house_hours"] == 1.0
    assert s2["emergency"]["total_house_hours"] == 3.0


def test_dst_transitions_23h_and_25h_days() -> None:
    # Spring forward 2026-03-29: 01:00+02:00 -> 05:00+03:00 is 3 real hours.
    spring = date(2026, 3, 29)
    spring_ev = _addr_event(
        "dst-spring",
        starts_at="2026-03-29T01:00:00+02:00",
        ends_at="2026-03-29T05:00:00+03:00",
        resolved_at="2026-03-29T05:00:00+03:00",
        last_seen_at="2026-03-29T05:30:00+03:00",
        houses=["1"],
    )
    spring_gpv = _gpv_slice(
        spring,
        status="updated",
        revision=2,
        grid_by_subqueue={"1.1": ("0" * 10) + ("1" * 38)},
        generated_at="2026-03-29T22:00:00+03:00",
    )
    spring_stats = build_daily_stats(
        spring,
        community_id=COMMUNITY_ID,
        generated_at=datetime(2026, 3, 30, 0, 3, tzinfo=KYIV_TZ),
        emergency_slice=_addr_slice(
            "emergency", spring, [spring_ev], generated_at="2026-03-29T23:00:00+03:00"
        ),
        planned_slice=None,
        gpv_slice=spring_gpv,
    )
    _validate("stats-daily.schema.json", spring_stats)
    assert spring_stats["emergency"]["total_house_hours"] == 3.0
    assert spring_stats["gpv"]["duration_semantics"] == "wall_clock_capsules_30m"
    assert spring_stats["gpv"]["by_subqueue"]["1.1"]["outage_hours"] == 5.0

    # Fall back 2026-10-25: 01:00+03:00 -> 05:00+02:00 is 5 real hours.
    autumn = date(2026, 10, 25)
    autumn_ev = _addr_event(
        "dst-autumn",
        starts_at="2026-10-25T01:00:00+03:00",
        ends_at="2026-10-25T05:00:00+02:00",
        resolved_at="2026-10-25T05:00:00+02:00",
        last_seen_at="2026-10-25T05:30:00+02:00",
        houses=["1"],
    )
    autumn_gpv = _gpv_slice(
        autumn,
        status="initial",
        revision=1,
        grid_by_subqueue={"1.1": ("0" * 10) + ("1" * 38)},
        generated_at="2026-10-25T22:00:00+02:00",
    )
    autumn_stats = build_daily_stats(
        autumn,
        community_id=COMMUNITY_ID,
        generated_at=datetime(2026, 10, 26, 0, 3, tzinfo=KYIV_TZ),
        emergency_slice=_addr_slice(
            "emergency", autumn, [autumn_ev], generated_at="2026-10-25T23:00:00+02:00"
        ),
        planned_slice=None,
        gpv_slice=autumn_gpv,
    )
    _validate("stats-daily.schema.json", autumn_stats)
    assert autumn_stats["emergency"]["total_house_hours"] == 5.0
    assert autumn_stats["gpv"]["by_subqueue"]["1.1"]["outage_hours"] == 5.0


def test_open_ended_empty_houses_canceled_and_gpv_states() -> None:
    d = date(2026, 12, 1)
    events = [
        _addr_event(
            "closed-1",
            starts_at="2026-12-01T10:00:00+02:00",
            ends_at="2026-12-01T14:00:00+02:00",
            resolved_at="2026-12-01T14:00:00+02:00",
            last_seen_at="2026-12-01T14:30:00+02:00",
            houses=["1"],
        ),
        _addr_event(
            "open-1",
            state="active",
            starts_at="2026-12-01T18:00:00+02:00",
            ends_at=None,
            last_seen_at="2026-12-01T21:00:00+02:00",
            street="вул. Миру",
            houses=["7", "8"],
        ),
        _addr_event(
            "no-houses",
            starts_at="2026-12-01T09:00:00+02:00",
            ends_at="2026-12-01T12:00:00+02:00",
            resolved_at="2026-12-01T12:00:00+02:00",
            last_seen_at="2026-12-01T12:30:00+02:00",
            street="вул. Садова",
            houses=[],
        ),
        _addr_event(
            "canceled-1",
            state="canceled",
            starts_at="2026-12-01T15:00:00+02:00",
            ends_at="2026-12-01T17:00:00+02:00",
            resolved_at="2026-12-01T14:50:00+02:00",
            last_seen_at="2026-12-01T15:00:00+02:00",
            houses=["99"],
        ),
    ]
    pl = _addr_slice(
        "planned",
        d,
        [
            _addr_event(
                "pl-1",
                kind="planned",
                starts_at="2026-12-01T09:00:00+02:00",
                ends_at="2026-12-01T17:00:00+02:00",
                resolved_at="2026-12-01T17:00:00+02:00",
                last_seen_at="2026-12-01T21:20:08+02:00",
                houses=["2"],
            )
        ],
    )
    gpv_canceled = _gpv_slice(
        d,
        status="canceled",
        revision=3,
        grid_by_subqueue={"1.1": "0000" + ("1" * 44)},
    )
    daily = build_daily_stats(
        d,
        community_id=COMMUNITY_ID,
        generated_at=datetime(2026, 12, 2, 0, 3, tzinfo=KYIV_TZ),
        emergency_slice=_addr_slice("emergency", d, events),
        planned_slice=pl,
        gpv_slice=gpv_canceled,
    )
    _validate("stats-daily.schema.json", daily)

    em = daily["emergency"]
    assert em["events_count"] == 3
    assert em["canceled_count"] == 1
    assert em["unique_streets"] == 3
    assert em["streets_without_house_numbers"] == 1
    assert em["unique_houses"] == 1
    assert em["total_house_hours"] == 4.0
    assert em["avg_hours_per_house"] == 4.0
    assert em["has_open_ended_events"] is True
    assert em["open_ended_events_count"] == 1
    assert em["open_ended_unique_houses"] == 2
    assert em["estimated_open_ended_house_hours"] == 6.0

    assert daily["planned"]["coverage"] == "state_at_rollover"
    assert daily["planned"]["observed_until_at"] == "2026-12-01T21:20:08+02:00"

    gpv = daily["gpv"]
    assert gpv["data_available"] is True
    assert gpv["canceled"] is True
    assert gpv["coverage"] == "partial"
    assert gpv["by_subqueue"]["1.1"]["outage_hours"] == 2.0

    # Quiet day (events=[]) + waiting GPV -> 0.0 for emergency, None for GPV
    quiet = build_daily_stats(
        d,
        community_id=COMMUNITY_ID,
        generated_at=datetime(2026, 12, 2, 0, 3, tzinfo=KYIV_TZ),
        emergency_slice=_addr_slice("emergency", d, []),
        planned_slice=None,
        gpv_slice=_gpv_slice(d, status="waiting", revision=0),
    )
    _validate("stats-daily.schema.json", quiet)
    assert quiet["emergency"]["data_available"] is True
    assert quiet["emergency"]["avg_hours_per_house"] == 0.0
    assert quiet["emergency"]["max_hours_settlement"] is None
    assert quiet["gpv"]["data_available"] is False
    assert quiet["gpv"]["avg_outage_hours"] is None
    assert quiet["gpv"]["by_subqueue"] is None


def test_weekly_stats_set_union_missing_days_and_frozen() -> None:
    mon = date(2026, 11, 30)
    wed = date(2026, 12, 2)
    archives: dict[date, dict[str, dict[str, Any] | None]] = {
        mon: {
            "emergency": _addr_slice(
                "emergency",
                mon,
                [
                    _addr_event(
                        "w-mon",
                        starts_at="2026-11-30T08:00:00+02:00",
                        ends_at="2026-11-30T10:00:00+02:00",
                        resolved_at="2026-11-30T10:00:00+02:00",
                        last_seen_at="2026-11-30T10:30:00+02:00",
                        houses=["10", "12"],
                    )
                ],
            ),
            "planned": _addr_slice("planned", mon, []),
            "gpv": _gpv_slice(mon, grid_by_subqueue={"1.1": ("0" * 4) + ("1" * 44)}),
        },
        wed: {
            "emergency": _addr_slice(
                "emergency",
                wed,
                [
                    _addr_event(
                        "w-wed",
                        starts_at="2026-12-02T09:00:00+02:00",
                        ends_at="2026-12-02T13:00:00+02:00",
                        resolved_at="2026-12-02T13:00:00+02:00",
                        last_seen_at="2026-12-02T13:30:00+02:00",
                        houses=["10"],
                    )
                ],
            ),
            "planned": _addr_slice("planned", wed, []),
            "gpv": _gpv_slice(wed, status="waiting", revision=0),
        },
    }

    weekly = build_weekly_stats(
        2026,
        49,
        community_id=COMMUNITY_ID,
        generated_at=datetime(2026, 12, 7, 0, 3, tzinfo=KYIV_TZ),
        daily_raw_archives=archives,
        recompute_frozen=True,
    )
    _validate("stats-weekly.schema.json", weekly)
    assert weekly["iso_week"] == "2026-W49"
    assert weekly["period"]["covered_days"] == 2
    assert len(weekly["period"]["missing_days"]) == 5
    assert weekly["period"]["recompute_frozen"] is True

    em = weekly["emergency"]
    assert em["coverage"] == "partial"
    # House 10 appeared on both Mon & Wed -> set union = 2 unique houses (10, 12), 3 occurrences
    assert em["unique_houses_week"] == 2
    assert em["house_outage_occurrences"] == 3
    assert em["total_house_hours"] == 8.0
    assert em["avg_hours_per_affected_house"] == 4.0
    assert em["peak_day"] == {
        "date": "2026-11-30",
        "unique_houses": 2,
        "total_house_hours": 4.0,
    }
    assert weekly["gpv"]["covered_days"] == 1
    assert weekly["gpv"]["total_hours_by_subqueue"]["1.1"] == 2.0

    # Empty archives week -> status="waiting", all sections missing
    empty_weekly = build_weekly_stats(
        2026,
        49,
        community_id=COMMUNITY_ID,
        generated_at=datetime(2026, 12, 7, 0, 3, tzinfo=KYIV_TZ),
        daily_raw_archives={},
    )
    _validate("stats-weekly.schema.json", empty_weekly)
    assert empty_weekly["status"] == "waiting"
    assert empty_weekly["emergency"]["data_available"] is False
    assert empty_weekly["gpv"]["data_available"] is False


def test_st1_completed_duration_capped_at_ends_at() -> None:
    d_day = date(2026, 12, 3)
    planned_slice = _addr_slice(
        "planned",
        d_day,
        [
            # Completed event where polling resolved 3h+ after scheduled ends_at -> capped at 09:27.
            _addr_event(
                "pl-late-poll",
                kind="planned",
                state="completed",
                starts_at="2026-12-03T08:27:00+02:00",
                ends_at="2026-12-03T09:27:00+02:00",
                resolved_at="2026-12-03T12:32:00+02:00",
                last_seen_at="2026-12-03T09:00:00+02:00",
                houses=["1"],
            ),
            # Completed event resolved early (before ends_at) -> uses resolved_at (1.5h).
            _addr_event(
                "pl-early-resolved",
                kind="planned",
                state="completed",
                starts_at="2026-12-03T13:00:00+02:00",
                ends_at="2026-12-03T16:00:00+02:00",
                resolved_at="2026-12-03T14:30:00+02:00",
                last_seen_at="2026-12-03T14:00:00+02:00",
                houses=["2"],
            ),
        ],
    )
    emergency_slice = _addr_slice(
        "emergency",
        d_day,
        [
            # Restored event still uses resolved_at even if later than ends_at.
            _addr_event(
                "em-restored",
                kind="emergency",
                state="restored",
                starts_at="2026-12-03T10:00:00+02:00",
                ends_at="2026-12-03T11:00:00+02:00",
                resolved_at="2026-12-03T12:00:00+02:00",
                last_seen_at="2026-12-03T11:30:00+02:00",
                houses=["3"],
            ),
        ],
    )
    daily = build_daily_stats(
        d_day,
        community_id=COMMUNITY_ID,
        generated_at=datetime(2026, 12, 4, 0, 3, tzinfo=KYIV_TZ),
        emergency_slice=emergency_slice,
        planned_slice=planned_slice,
        gpv_slice=None,
    )
    _validate("stats-daily.schema.json", daily)
    assert daily["planned"]["total_house_hours"] == 2.5
    assert daily["emergency"]["total_house_hours"] == 2.0


def test_st4_house_key_normalization_deduplicates_variants() -> None:
    d_day = date(2026, 12, 3)
    em_slice = _addr_slice(
        "emergency",
        d_day,
        [
            _addr_event(
                "em-v1",
                starts_at="2026-12-03T08:00:00+02:00",
                ends_at="2026-12-03T10:00:00+02:00",
                resolved_at="2026-12-03T10:00:00+02:00",
                last_seen_at="2026-12-03T09:30:00+02:00",
                houses=["28/1", "28 / 1", "5a"],
            ),
            _addr_event(
                "em-v2",
                starts_at="2026-12-03T09:00:00+02:00",
                ends_at="2026-12-03T11:00:00+02:00",
                resolved_at="2026-12-03T11:00:00+02:00",
                last_seen_at="2026-12-03T10:30:00+02:00",
                houses=["28/1 ", "5А"],
            ),
        ],
    )
    daily = build_daily_stats(
        d_day,
        community_id=COMMUNITY_ID,
        generated_at=datetime(2026, 12, 4, 0, 3, tzinfo=KYIV_TZ),
        emergency_slice=em_slice,
        planned_slice=None,
        gpv_slice=None,
    )
    _validate("stats-daily.schema.json", daily)
    # 28/1 and 5а -> 2 unique houses, merged [08:00, 11:00] = 3h each -> 6.0 house-hours.
    assert daily["emergency"]["unique_houses"] == 2
    assert daily["emergency"]["total_house_hours"] == 6.0


def test_wave2_subqueues_integration_gpv_combined_okruhy_and_coverage() -> None:
    d_day = date(2026, 12, 3)
    registry_payload = {
        "schema_version": "1.0",
        "reference_version": "2026-12-01",
        "items": [
            {
                "settlement_id": "UA_CITY",
                "settlement": "м. Старокостянтинів",
                "canonical_street": "Шевченка",
                "aliases": ["Шевченка Т."],
                "house_key": "1",
                "subqueues": ["1.1"],
            },
            {
                "settlement_id": "UA_CITY",
                "settlement": "м. Старокостянтинів",
                "canonical_street": "Шевченка",
                "aliases": [],
                "house_key": "2",
                "subqueues": ["1.1", "1.2"],
            },
            {
                "settlement_id": "UA_VILLAGE",
                "settlement": "с. Верхняки",
                "canonical_street": "Лісова",
                "aliases": [],
                "house_key": "3",
                "subqueues": ["2.1"],
            },
            {
                "settlement_id": "UA_VILLAGE",
                "settlement": "с. Верхняки",
                "canonical_street": "Лісова",
                "aliases": [],
                "house_key": "4",
                "subqueues": ["2.1"],
            },
        ],
    }
    settlement_to_okruh = {
        "UA_CITY": ("city_center", "м. Старокостянтинів"),
        "UA_VILLAGE": ("okruh_1", "Верхнянський СО"),
    }
    reg_index = build_subqueues_registry_index(
        registry_payload, settlement_to_okruh=settlement_to_okruh
    )
    assert reg_index is not None and reg_index.total_houses == 4

    def _grid(out_slots: range) -> str:
        chars = ["1"] * 48
        for i in out_slots:
            chars[i] = "0"
        return "".join(chars)

    gpv_slice = {
        "schema_version": "1.0",
        "dataset": "gpv",
        "slice": "today",
        "date": d_day.isoformat(),
        "generated_at": "2026-12-03T23:00:00+02:00",
        "status": "updated",
        "revision": 2,
        "subqueues": {
            **{sq: {"grid_48": ALL_LIGHT_GRID_48} for sq in SUBQUEUE_IDS},
            "1.1": {"grid_48": _grid(range(16, 20))},  # 08:00-10:00 (2h)
            "1.2": {"grid_48": _grid(range(18, 22))},  # 09:00-11:00 (2h); multi-sq house 2 -> 3h
            "2.1": {"grid_48": _grid(range(24, 28))},  # 12:00-14:00 (2h)
        },
    }
    em_slice = _addr_slice(
        "emergency",
        d_day,
        [
            _addr_event(
                "em-alias",
                settlement_id="UA_CITY",
                settlement="м. Старокостянтинів",
                street="Шевченка Т.",
                starts_at="2026-12-03T09:00:00+02:00",
                ends_at="2026-12-03T12:00:00+02:00",
                resolved_at="2026-12-03T12:00:00+02:00",
                last_seen_at="2026-12-03T11:30:00+02:00",
                houses=["1"],
            ),
            _addr_event(
                "em-unmatched",
                settlement_id="UA_VILLAGE",
                settlement="с. Верхняки",
                street="Лісова",
                starts_at="2026-12-03T10:00:00+02:00",
                ends_at="2026-12-03T12:00:00+02:00",
                resolved_at="2026-12-03T12:00:00+02:00",
                last_seen_at="2026-12-03T11:30:00+02:00",
                houses=["99", "гараж 5"],
            ),
        ],
    )
    pl_slice = _addr_slice(
        "planned",
        d_day,
        [
            _addr_event(
                "pl-1",
                settlement_id="UA_VILLAGE",
                settlement="с. Верхняки",
                street="Лісова",
                starts_at="2026-12-03T13:00:00+02:00",
                ends_at="2026-12-03T15:00:00+02:00",
                resolved_at=None,
                last_seen_at="2026-12-03T14:30:00+02:00",
                state="active",
                houses=["3"],
            ),
        ],
    )
    telemetry = [
        {"contour": "emergency", "source_state": "blocked", "status": "error"},
        {"contour": "planned", "source_state": "empty", "status": "ok"},
        {"contour": "gpv-today", "source_state": "ok", "status": "ok"},
    ]

    daily = build_daily_stats(
        d_day,
        community_id=COMMUNITY_ID,
        generated_at=datetime(2026, 12, 4, 0, 3, tzinfo=KYIV_TZ),
        emergency_slice=em_slice,
        planned_slice=pl_slice,
        gpv_slice=gpv_slice,
        registry_index=reg_index,
        telemetry_records=telemetry,
    )
    _validate("stats-daily.schema.json", daily)

    # ST-3: telemetry failure downgrades emergency complete -> partial
    assert daily["emergency"]["coverage"] == "partial"
    assert daily["emergency"]["telemetry_issues_count"] == 1
    assert daily["planned"]["coverage"] == "state_at_rollover"
    assert daily["planned"]["telemetry_issues_count"] == 0
    assert daily["gpv"]["coverage"] == "complete"
    assert daily["gpv"]["telemetry_issues_count"] == 0

    # ST-8: affected_addresses_pct (matched registry houses only; excludes unmatched & premises)
    assert daily["emergency"]["affected_addresses_pct"] == 25.0
    assert daily["planned"]["affected_addresses_pct"] == 25.0

    # ST-5: GPV house-hours (house1=2h, house2=3h, house3=2h, house4=2h -> 9.0h)
    assert daily["gpv"]["affected_houses"] == 4
    assert daily["gpv"]["total_house_hours"] == 9.0
    assert daily["gpv"]["registry_reference_version"] == "2026-12-01"

    # ST-6 + ST-7: combined union & okruhs
    comb = daily["combined"]
    assert comb["affected_houses"] == 4
    assert comb["affected_addresses_pct"] == 100.0
    assert comb["unmatched_event_houses"] == 1  # house 99 only; гараж 5 is excluded
    assert comb["unmatched_by_street"] == [
        {
            "settlement_id": "UA_VILLAGE",
            "settlement": "с. Верхняки",
            "street": "Лісова",
            "unmatched_houses_count": 1,
            "sample_houses": ["99"],
        }
    ]
    assert comb["total_house_hours"] == 14.0  # 4h + 3h + 3h + 2h + 2h(unmatched)
    assert comb["overlap_house_hours"] == 2.0  # 1h on house 1 + 1h on house 3
    by_okruh = {row["okruh_id"]: row for row in comb["by_okruh"]}
    assert by_okruh["city_center"]["total_house_hours"] == 7.0
    assert by_okruh["okruh_1"]["total_house_hours"] == 5.0

    weekly = build_weekly_stats(
        2026,
        49,
        community_id=COMMUNITY_ID,
        generated_at=datetime(2026, 12, 7, 0, 3, tzinfo=KYIV_TZ),
        daily_raw_archives={d_day: {"emergency": em_slice, "planned": pl_slice, "gpv": gpv_slice}},
        daily_registries={d_day: reg_index},
        telemetry_by_date={d_day: telemetry},
    )
    _validate("stats-weekly.schema.json", weekly)
    assert weekly["gpv"]["total_house_hours"] == 9.0
    assert weekly["combined"]["total_house_hours"] == 14.0
    assert weekly["combined"]["unmatched_event_houses"] == 1


def test_st3_maintenance_source_state_downgrades_coverage() -> None:
    d_day = date(2026, 12, 13)
    gpv_slice = {
        "schema_version": "1.0",
        "dataset": "gpv",
        "slice": "today",
        "date": d_day.isoformat(),
        "generated_at": "2026-12-13T23:00:00+02:00",
        "status": "updated",
        "revision": 1,
        "subqueues": {"1.1": {"grid_48": "0" * 10 + "1" * 38}},
    }
    daily = build_daily_stats(
        d_day,
        community_id=COMMUNITY_ID,
        generated_at=datetime(2026, 12, 14, 0, 3, tzinfo=KYIV_TZ),
        emergency_slice=None,
        planned_slice=None,
        gpv_slice=gpv_slice,
        telemetry_records=[
            {"contour": "gpv-today", "source_state": "maintenance", "status": "ok"},
            {"contour": "emergency", "source_state": "empty", "status": "ok"},
        ],
    )
    _validate("stats-daily.schema.json", daily)
    assert daily["gpv"]["telemetry_issues_count"] == 1
    assert daily["gpv"]["coverage"] == "partial"


def test_weekly_combined_midweek_registry_change_keeps_affected_le_total() -> None:
    d_mon = date(2026, 12, 14)
    d_fri = date(2026, 12, 18)
    okruh_map = {"UA_CITY": ("city_center", "м. Старокостянтинів")}
    reg_v1 = build_subqueues_registry_index(
        {
            "reference_version": "2026-12-14",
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
        settlement_to_okruh=okruh_map,
    )
    # Mid-week registry drops house 2 and adds house 3 -> reference v2 has {1, 3} (2 houses)
    reg_v2 = build_subqueues_registry_index(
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
                    "house_key": "3",
                    "subqueues": ["1.1"],
                },
            ],
        },
        settlement_to_okruh=okruh_map,
    )
    assert reg_v1 is not None and reg_v2 is not None
    gpv_grid = "0" * 4 + "1" * 44
    gpv_mon = {
        "schema_version": "1.0",
        "dataset": "gpv",
        "slice": "today",
        "date": d_mon.isoformat(),
        "generated_at": "2026-12-14T23:00:00+02:00",
        "status": "updated",
        "revision": 1,
        "subqueues": {"1.1": {"grid_48": gpv_grid}},
    }
    gpv_fri = {
        **gpv_mon,
        "date": d_fri.isoformat(),
        "generated_at": "2026-12-18T23:00:00+02:00",
    }
    weekly = build_weekly_stats(
        2026,
        51,
        community_id=COMMUNITY_ID,
        generated_at=datetime(2026, 12, 21, 0, 3, tzinfo=KYIV_TZ),
        daily_raw_archives={
            d_mon: {"emergency": None, "planned": None, "gpv": gpv_mon},
            d_fri: {"emergency": None, "planned": None, "gpv": gpv_fri},
        },
        daily_registries={d_mon: reg_v1, d_fri: reg_v2},
    )
    _validate("stats-weekly.schema.json", weekly)
    assert validate_weekly_stats(weekly) == []
    comb = weekly["combined"]
    assert comb["total_registry_houses"] == 2
    assert comb["affected_houses_week"] == 2
    assert comb["affected_addresses_pct"] == 100.0
    city_row = comb["by_okruh"][0]
    assert city_row["affected_houses"] <= city_row["total_houses"]
    assert city_row["total_houses"] == 2
    assert city_row["affected_houses"] == 2
    # House 2's Monday hours still count in total_house_hours (3 houses * 2h = 6.0 + 2 * 2h = 4.0)
    assert comb["total_house_hours"] == 8.0


def test_weekly_registry_rename_via_alias_no_double_count() -> None:
    d_mon = date(2026, 12, 14)
    d_fri = date(2026, 12, 18)
    okruh_map = {"UA_CITY": ("city_center", "м. Старокостянтинів")}
    reg_v1 = build_subqueues_registry_index(
        {
            "reference_version": "2026-12-14",
            "items": [
                {
                    "settlement_id": "UA_CITY",
                    "settlement": "м. Старокостянтинів",
                    "canonical_street": "Миру",
                    "aliases": [],
                    "house_key": "1",
                    "subqueues": ["1.1"],
                },
            ],
        },
        settlement_to_okruh=okruh_map,
    )
    reg_v2 = build_subqueues_registry_index(
        {
            "reference_version": "2026-12-18",
            "items": [
                {
                    "settlement_id": "UA_CITY",
                    "settlement": "м. Старокостянтинів",
                    "canonical_street": "Мирна",
                    "aliases": ["Миру"],
                    "house_key": "1",
                    "subqueues": ["1.1"],
                },
            ],
        },
        settlement_to_okruh=okruh_map,
    )
    assert reg_v1 is not None and reg_v2 is not None
    gpv_grid = "0" * 4 + "1" * 44
    gpv_mon = {
        "schema_version": "1.0",
        "dataset": "gpv",
        "slice": "today",
        "date": d_mon.isoformat(),
        "generated_at": "2026-12-14T23:00:00+02:00",
        "status": "updated",
        "revision": 1,
        "subqueues": {"1.1": {"grid_48": gpv_grid}},
    }
    gpv_fri = {
        **gpv_mon,
        "date": d_fri.isoformat(),
        "generated_at": "2026-12-18T23:00:00+02:00",
    }
    weekly = build_weekly_stats(
        2026,
        51,
        community_id=COMMUNITY_ID,
        generated_at=datetime(2026, 12, 21, 0, 3, tzinfo=KYIV_TZ),
        daily_raw_archives={
            d_mon: {"emergency": None, "planned": None, "gpv": gpv_mon},
            d_fri: {"emergency": None, "planned": None, "gpv": gpv_fri},
        },
        daily_registries={d_mon: reg_v1, d_fri: reg_v2},
    )
    _validate("stats-weekly.schema.json", weekly)
    assert validate_weekly_stats(weekly) == []
    assert weekly["gpv"]["affected_houses_week"] == 1
    assert weekly["combined"]["total_registry_houses"] == 1
    assert weekly["combined"]["affected_houses_week"] == 1
    assert weekly["combined"]["affected_addresses_pct"] == 100.0


def test_weekly_address_pct_uses_reference_and_excludes_unmatched() -> None:
    d_mon = date(2026, 12, 14)
    d_fri = date(2026, 12, 18)
    okruh_map = {"UA_CITY": ("city_center", "м. Старокостянтинів")}
    reg_v1 = build_subqueues_registry_index(
        {
            "reference_version": "2026-12-14",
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
                    "canonical_street": "Стара",
                    "aliases": [],
                    "house_key": "2",
                    "subqueues": ["1.1"],
                },
            ],
        },
        settlement_to_okruh=okruh_map,
    )
    reg_v2 = build_subqueues_registry_index(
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
            ],
        },
        settlement_to_okruh=okruh_map,
    )
    assert reg_v1 is not None and reg_v2 is not None
    em_mon = _addr_slice(
        "emergency",
        d_mon,
        [
            _addr_event(
                "em-1",
                settlement_id="UA_CITY",
                street="Миру",
                starts_at="2026-12-14T08:00:00+02:00",
                ends_at="2026-12-14T10:00:00+02:00",
                resolved_at="2026-12-14T10:00:00+02:00",
                last_seen_at="2026-12-14T10:00:00+02:00",
                houses=["1", "гараж 5"],
            ),
            _addr_event(
                "em-2",
                settlement_id="UA_CITY",
                street="Стара",
                starts_at="2026-12-14T08:00:00+02:00",
                ends_at="2026-12-14T10:00:00+02:00",
                resolved_at="2026-12-14T10:00:00+02:00",
                last_seen_at="2026-12-14T10:00:00+02:00",
                houses=["2"],
            ),
            _addr_event(
                "em-3",
                settlement_id="UA_CITY",
                street="Лісова",
                starts_at="2026-12-14T08:00:00+02:00",
                ends_at="2026-12-14T10:00:00+02:00",
                resolved_at="2026-12-14T10:00:00+02:00",
                last_seen_at="2026-12-14T10:00:00+02:00",
                houses=["99"],
            ),
        ],
    )
    weekly = build_weekly_stats(
        2026,
        51,
        community_id=COMMUNITY_ID,
        generated_at=datetime(2026, 12, 21, 0, 3, tzinfo=KYIV_TZ),
        daily_raw_archives={
            d_mon: {"emergency": em_mon, "planned": None, "gpv": None},
            d_fri: {"emergency": None, "planned": None, "gpv": None},
        },
        daily_registries={d_mon: reg_v1, d_fri: reg_v2},
    )
    _validate("stats-weekly.schema.json", weekly)
    assert validate_weekly_stats(weekly) == []
    # Raw unique_houses_week keeps all observed tokens; pct uses matched reference house only (1/1)
    assert weekly["emergency"]["affected_addresses_pct"] == 100.0


def test_gpv_missing_subqueue_marks_partial() -> None:
    d_day = date(2026, 12, 15)
    subqueues = {sq: {"grid_48": ALL_LIGHT_GRID_48} for sq in SUBQUEUE_IDS if sq != "3.1"}
    subqueues["3.2"] = {"grid_48": "bad"}
    gpv_slice = {
        "schema_version": "1.0",
        "dataset": "gpv",
        "slice": "today",
        "date": d_day.isoformat(),
        "generated_at": "2026-12-15T23:00:00+02:00",
        "status": "updated",
        "revision": 1,
        "subqueues": subqueues,
    }
    daily = build_daily_stats(
        d_day,
        community_id=COMMUNITY_ID,
        generated_at=datetime(2026, 12, 16, 0, 3, tzinfo=KYIV_TZ),
        emergency_slice=None,
        planned_slice=None,
        gpv_slice=gpv_slice,
    )
    _validate("stats-daily.schema.json", daily)
    assert validate_daily_stats(daily) == []
    assert daily["gpv"]["coverage"] == "partial"
    assert "3.1" in daily["gpv"]["summary_text"]
    assert "3.2" in daily["gpv"]["summary_text"]


def test_combined_dst_spring_forward_consistent_hours() -> None:
    # 2027-03-28 is Europe/Kyiv spring-forward (23 real hours).
    d_dst = date(2027, 3, 28)
    okruh_map = {"UA_CITY": ("city_center", "м. Старокостянтинів")}
    reg = build_subqueues_registry_index(
        {
            "reference_version": "2027-03-01",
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
        settlement_to_okruh=okruh_map,
    )
    assert reg is not None
    gpv_slice = {
        "schema_version": "1.0",
        "dataset": "gpv",
        "slice": "today",
        "date": d_dst.isoformat(),
        "generated_at": "2027-03-28T23:00:00+03:00",
        "status": "updated",
        "revision": 1,
        "subqueues": {"1.1": {"grid_48": "0" * 48}},
    }
    em_slice = _addr_slice(
        "emergency",
        d_dst,
        [
            _addr_event(
                "em-dst",
                settlement_id="UA_CITY",
                street="Миру",
                starts_at="2027-03-28T00:00:00+02:00",
                ends_at="2027-03-28T06:00:00+03:00",
                resolved_at="2027-03-28T06:00:00+03:00",
                last_seen_at="2027-03-28T06:00:00+03:00",
                houses=["1"],
            ),
        ],
    )
    daily = build_daily_stats(
        d_dst,
        community_id=COMMUNITY_ID,
        generated_at=datetime(2027, 3, 29, 0, 3, tzinfo=KYIV_TZ),
        emergency_slice=em_slice,
        planned_slice=None,
        gpv_slice=gpv_slice,
        registry_index=reg,
    )
    _validate("stats-daily.schema.json", daily)
    assert validate_daily_stats(daily) == []
    # Both houses get 23 real hours (not 23 for event+GPV and 24 for GPV-only).
    assert daily["combined"]["total_house_hours"] == 46.0
    assert daily["combined"]["avg_hours_per_house"] == 23.0


def test_monthly_stats_lengths_fragments_empty_and_dst() -> None:
    import calendar
    from datetime import timedelta

    for year, month, expected_days in (
        (2027, 2, 28),
        (2028, 2, 29),
        (2026, 11, 30),
        (2026, 12, 31),
        (2027, 3, 31),  # DST spring-forward month
    ):
        empty = build_monthly_stats(
            year,
            month,
            community_id=COMMUNITY_ID,
            generated_at=datetime(year, month, expected_days, 23, 59, tzinfo=KYIV_TZ),
            daily_raw_archives={},
        )
        _validate("stats-monthly.schema.json", empty)
        assert validate_monthly_stats(empty) == []
        assert empty["status"] == "waiting"
        assert empty["period"]["expected_days"] == expected_days
        assert empty["period"]["covered_days"] == 0
        assert len(empty["period"]["missing_days"]) == expected_days

        weeks = empty["weeks"]
        assert 4 <= len(weeks) <= 6
        assert sum(w["expected_days"] for w in weeks) == expected_days
        assert sum(w["covered_days"] for w in weeks) == 0
        assert weeks[0]["from"] == date(year, month, 1).isoformat()
        assert weeks[-1]["to"] == date(year, month, expected_days).isoformat()
        for prev_w, next_w in zip(weeks, weeks[1:], strict=False):
            prev_to = date.fromisoformat(prev_w["to"])
            next_from = date.fromisoformat(next_w["from"])
            assert prev_to + timedelta(days=1) == next_from

    # Full 31-day DST month (March 2027) with GPV every day
    okruh_map = {"UA_CITY": ("city_center", "м. Старокостянтинів")}
    reg = build_subqueues_registry_index(
        {
            "reference_version": "2027-03-01",
            "items": [
                {
                    "settlement_id": "UA_CITY",
                    "settlement": "м. Старокостянтинів",
                    "canonical_street": "Миру",
                    "aliases": [],
                    "house_key": "1",
                    "subqueues": ["1.1"],
                },
            ],
        },
        settlement_to_okruh=okruh_map,
    )
    assert reg is not None
    raw_mar: dict[date, dict[str, Any]] = {}
    for d_num in range(1, calendar.monthrange(2027, 3)[1] + 1):
        d_cur = date(2027, 3, d_num)
        raw_mar[d_cur] = {
            "emergency": _addr_slice("emergency", d_cur, []),
            "planned": _addr_slice("planned", d_cur, []),
            "gpv": {
                "schema_version": "1.0",
                "dataset": "gpv",
                "slice": "today",
                "date": d_cur.isoformat(),
                "generated_at": f"{d_cur.isoformat()}T23:00:00+02:00",
                "status": "updated",
                "revision": 1,
                "subqueues": {
                    **{sq: {"grid_48": ALL_LIGHT_GRID_48} for sq in SUBQUEUE_IDS},
                    "1.1": {"grid_48": "0" * 48 if d_num == 28 else ("0" * 4 + "1" * 44)},
                },
            },
        }
    mar = build_monthly_stats(
        2027,
        3,
        community_id=COMMUNITY_ID,
        generated_at=datetime(2027, 4, 1, 0, 3, tzinfo=KYIV_TZ),
        daily_raw_archives=raw_mar,
        registry_index=reg,
    )
    _validate("stats-monthly.schema.json", mar)
    assert validate_monthly_stats(mar) == []
    assert mar["status"] == "ok"
    assert mar["period"]["covered_days"] == 31
    assert sum(w["covered_days"] for w in mar["weeks"]) == 31
    assert all(w["coverage"] == "complete" for w in mar["weeks"])
    # 30 normal days * 2.0h + 1 DST spring-forward day * 23.0h = 83.0h (real hours in combined)
    assert mar["combined"]["total_house_hours"] == 83.0
    assert mar["combined"]["avg_hours_per_affected_house"] == 83.0
    assert mar["combined"]["avg_daily_hours_per_affected_house"] == 2.7


def test_monthly_stats_partial_and_alias_dedup() -> None:
    d_1 = date(2026, 12, 1)
    d_15 = date(2026, 12, 15)
    okruh_map = {"UA_CITY": ("city_center", "м. Старокостянтинів")}
    reg_v1 = build_subqueues_registry_index(
        {
            "reference_version": "2026-12-01",
            "items": [
                {
                    "settlement_id": "UA_CITY",
                    "settlement": "м. Старокостянтинів",
                    "canonical_street": "Миру",
                    "aliases": [],
                    "house_key": "1",
                    "subqueues": ["1.1"],
                },
            ],
        },
        settlement_to_okruh=okruh_map,
    )
    reg_v2 = build_subqueues_registry_index(
        {
            "reference_version": "2026-12-15",
            "items": [
                {
                    "settlement_id": "UA_CITY",
                    "settlement": "м. Старокостянтинів",
                    "canonical_street": "Мирна",
                    "aliases": ["Миру"],
                    "house_key": "1",
                    "subqueues": ["1.1"],
                },
            ],
        },
        settlement_to_okruh=okruh_map,
    )
    assert reg_v1 is not None and reg_v2 is not None
    em_1 = _addr_slice(
        "emergency",
        d_1,
        [
            _addr_event(
                "m-1",
                settlement_id="UA_CITY",
                street="Миру",
                starts_at="2026-12-01T08:00:00+02:00",
                ends_at="2026-12-01T10:00:00+02:00",
                resolved_at="2026-12-01T10:00:00+02:00",
                last_seen_at="2026-12-01T10:00:00+02:00",
                houses=["1"],
            )
        ],
    )
    em_15 = _addr_slice(
        "emergency",
        d_15,
        [
            _addr_event(
                "m-2",
                settlement_id="UA_CITY",
                street="Мирна",
                starts_at="2026-12-15T08:00:00+02:00",
                ends_at="2026-12-15T12:00:00+02:00",
                resolved_at="2026-12-15T12:00:00+02:00",
                last_seen_at="2026-12-15T12:00:00+02:00",
                houses=["1"],
            ),
            _addr_event(
                "m-unmatched",
                settlement_id="UA_CITY",
                street="Нова",
                starts_at="2026-12-15T08:00:00+02:00",
                ends_at="2026-12-15T10:00:00+02:00",
                resolved_at="2026-12-15T10:00:00+02:00",
                last_seen_at="2026-12-15T10:00:00+02:00",
                houses=["77"],
            ),
        ],
    )
    monthly = build_monthly_stats(
        2026,
        12,
        community_id=COMMUNITY_ID,
        generated_at=datetime(2027, 1, 1, 0, 3, tzinfo=KYIV_TZ),
        daily_raw_archives={
            d_1: {"emergency": em_1, "planned": None, "gpv": None},
            d_15: {"emergency": em_15, "planned": None, "gpv": None},
        },
        daily_registries={d_1: reg_v1, d_15: reg_v2},
    )
    _validate("stats-monthly.schema.json", monthly)
    assert validate_monthly_stats(monthly) == []
    assert monthly["period"]["covered_days"] == 2
    assert len(monthly["period"]["missing_days"]) == 29
    assert monthly["combined"]["total_registry_houses"] == 1
    assert monthly["combined"]["affected_houses_month"] == 1
    assert monthly["combined"]["affected_addresses_pct"] == 100.0
    assert monthly["combined"]["total_house_hours"] == 8.0
    assert monthly["combined"]["avg_hours_per_affected_house"] == 6.0
    assert monthly["combined"]["avg_daily_hours_per_affected_house"] == 3.0
    # Option A: Миру 1 + Мирна 1 deduplicated to 1; unmatched Нова 77 preserved -> 2 total
    assert monthly["emergency"]["unique_houses_month"] == 2
    assert monthly["emergency"]["avg_hours_per_affected_house"] == 4.0
    assert monthly["emergency"]["top_settlements"][0]["unique_houses_month"] == 2
    assert monthly["emergency"]["affected_addresses_pct"] == 100.0
    assert monthly["weeks"][0]["coverage"] == "partial"
    assert monthly["weeks"][1]["coverage"] == "missing"


def test_monthly_weeks_fragment_coverage_partial_when_planned_missing() -> None:
    raw: dict[date, dict[str, Any]] = {}
    for d_num in range(1, 7):
        d_cur = date(2026, 12, d_num)
        raw[d_cur] = {
            "emergency": _addr_slice("emergency", d_cur, []),
            "planned": None,
            "gpv": {
                "schema_version": "1.0",
                "dataset": "gpv",
                "slice": "today",
                "date": d_cur.isoformat(),
                "generated_at": f"{d_cur.isoformat()}T23:00:00+02:00",
                "status": "updated",
                "revision": 1,
                "subqueues": {sq: {"grid_48": ALL_LIGHT_GRID_48} for sq in SUBQUEUE_IDS},
            },
        }
    monthly = build_monthly_stats(
        2026,
        12,
        community_id=COMMUNITY_ID,
        generated_at=datetime(2027, 1, 1, 0, 3, tzinfo=KYIV_TZ),
        daily_raw_archives=raw,
    )
    _validate("stats-monthly.schema.json", monthly)
    assert validate_monthly_stats(monthly) == []
    assert monthly["weeks"][0]["covered_days"] == 6
    assert monthly["weeks"][0]["expected_days"] == 6
    assert monthly["weeks"][0]["coverage"] == "partial"


def test_weekly_address_alias_dedup_and_gpv_missing_subqueue_partial() -> None:
    d_mon = date(2026, 12, 14)
    d_fri = date(2026, 12, 18)
    okruh_map = {"UA_CITY": ("city_center", "м. Старокостянтинів")}
    reg_v1 = build_subqueues_registry_index(
        {
            "reference_version": "2026-12-14",
            "items": [
                {
                    "settlement_id": "UA_CITY",
                    "settlement": "м. Старокостянтинів",
                    "canonical_street": "Миру",
                    "aliases": [],
                    "house_key": "1",
                    "subqueues": ["1.1"],
                },
            ],
        },
        settlement_to_okruh=okruh_map,
    )
    reg_v2 = build_subqueues_registry_index(
        {
            "reference_version": "2026-12-18",
            "items": [
                {
                    "settlement_id": "UA_CITY",
                    "settlement": "м. Старокостянтинів",
                    "canonical_street": "Мирна",
                    "aliases": ["Миру"],
                    "house_key": "1",
                    "subqueues": ["1.1"],
                },
            ],
        },
        settlement_to_okruh=okruh_map,
    )
    assert reg_v1 is not None and reg_v2 is not None
    em_mon = _addr_slice(
        "emergency",
        d_mon,
        [
            _addr_event(
                "w-1",
                settlement_id="UA_CITY",
                street="Миру",
                starts_at="2026-12-14T08:00:00+02:00",
                ends_at="2026-12-14T10:00:00+02:00",
                resolved_at="2026-12-14T10:00:00+02:00",
                last_seen_at="2026-12-14T10:00:00+02:00",
                houses=["1"],
            )
        ],
    )
    em_fri = _addr_slice(
        "emergency",
        d_fri,
        [
            _addr_event(
                "w-2",
                settlement_id="UA_CITY",
                street="Мирна",
                starts_at="2026-12-18T08:00:00+02:00",
                ends_at="2026-12-18T12:00:00+02:00",
                resolved_at="2026-12-18T12:00:00+02:00",
                last_seen_at="2026-12-18T12:00:00+02:00",
                houses=["1"],
            )
        ],
    )
    from datetime import timedelta

    raw_week: dict[date, dict[str, Any]] = {}
    for offset in range(7):
        d_cur = d_mon + timedelta(days=offset)
        subqs = {sq: {"grid_48": ALL_LIGHT_GRID_48} for sq in SUBQUEUE_IDS}
        if d_cur == d_fri:
            subqs.pop("6.2")
        raw_week[d_cur] = {
            "emergency": em_mon if d_cur == d_mon else (em_fri if d_cur == d_fri else None),
            "planned": None,
            "gpv": {
                "schema_version": "1.0",
                "dataset": "gpv",
                "slice": "today",
                "date": d_cur.isoformat(),
                "generated_at": f"{d_cur.isoformat()}T23:00:00+02:00",
                "status": "updated",
                "revision": 1,
                "subqueues": subqs,
            },
        }
    weekly = build_weekly_stats(
        2026,
        51,
        community_id=COMMUNITY_ID,
        generated_at=datetime(2026, 12, 21, 0, 3, tzinfo=KYIV_TZ),
        daily_raw_archives=raw_week,
        daily_registries={
            d_mon + timedelta(days=i): (reg_v1 if i < 4 else reg_v2) for i in range(7)
        },
    )
    _validate("stats-weekly.schema.json", weekly)
    assert validate_weekly_stats(weekly) == []
    # Alias rename deduplicated in weekly emergency section too
    assert weekly["emergency"]["unique_houses_week"] == 1
    assert weekly["emergency"]["avg_hours_per_affected_house"] == 6.0
    assert weekly["emergency"]["top_settlements"][0]["unique_houses_week"] == 1
    assert weekly["emergency"]["affected_addresses_pct"] == 100.0
    # Missing subqueue 6.2 on Friday degrades weekly gpv & combined coverage to partial
    assert weekly["gpv"]["coverage"] == "partial"
    assert weekly["combined"]["coverage"] == "partial"


def test_houses_by_subqueue_weekly_monthly_and_multisubqueue() -> None:
    from src.core.analytics import build_monthly_stats, build_waiting_stats_placeholders

    reg_v1 = build_subqueues_registry_index(
        {
            "reference_version": "2026-12-10",
            "items": [
                {
                    "settlement_id": "UA_CITY",
                    "settlement": "м. Старокостянтинів",
                    "canonical_street": "Миру",
                    "aliases": [],
                    "house_key": "1",
                    "subqueues": ["1.1"],
                },
            ],
        },
        settlement_to_okruh={"UA_CITY": ("city_center", "м. Старокостянтинів")},
    )
    reg_v2 = build_subqueues_registry_index(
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
                    "subqueues": ["2.1", "2.2"],
                },
            ],
        },
        settlement_to_okruh={"UA_CITY": ("city_center", "м. Старокостянтинів")},
    )
    assert reg_v1 is not None and reg_v2 is not None

    d_mon = date(2026, 12, 14)
    d_fri = date(2026, 12, 18)
    archives = {
        d_mon: {
            "emergency": None,
            "planned": None,
            "gpv": _gpv_slice(d_mon, grid_by_subqueue={"1.1": "0" * 4 + "1" * 44}),
        },
        d_fri: {
            "emergency": None,
            "planned": None,
            "gpv": _gpv_slice(d_fri, grid_by_subqueue={"2.1": "0" * 2 + "1" * 46}),
        },
    }

    weekly = build_weekly_stats(
        2026,
        51,
        community_id=COMMUNITY_ID,
        generated_at=datetime(2026, 12, 21, 0, 3, tzinfo=KYIV_TZ),
        daily_raw_archives=archives,
        daily_registries={d_mon: reg_v1, d_fri: reg_v2},
    )
    _validate("stats-weekly.schema.json", weekly)
    assert validate_weekly_stats(weekly) == []
    weekly_hbs = weekly["gpv"]["houses_by_subqueue"]
    assert weekly_hbs is not None
    assert set(weekly_hbs) == set(SUBQUEUE_IDS)
    assert weekly_hbs["1.1"] == 1
    assert weekly_hbs["2.1"] == 1
    assert weekly_hbs["2.2"] == 1
    assert sum(v for k, v in weekly_hbs.items() if k not in {"1.1", "2.1", "2.2"}) == 0
    assert sum(weekly_hbs.values()) == 3
    assert weekly["combined"]["total_registry_houses"] == 2
    assert weekly["gpv"]["registry_reference_version"] == "2026-12-18"

    monthly = build_monthly_stats(
        2026,
        12,
        community_id=COMMUNITY_ID,
        generated_at=datetime(2027, 1, 1, 0, 3, tzinfo=KYIV_TZ),
        daily_raw_archives=archives,
        daily_registries={d_mon: reg_v1, d_fri: reg_v2},
    )
    _validate("stats-monthly.schema.json", monthly)
    assert validate_monthly_stats(monthly) == []
    monthly_hbs = monthly["gpv"]["houses_by_subqueue"]
    assert monthly_hbs == weekly_hbs
    assert monthly["combined"]["total_registry_houses"] == 2
    assert monthly["gpv"]["registry_reference_version"] == "2026-12-18"

    no_reg_weekly = build_weekly_stats(
        2026,
        51,
        community_id=COMMUNITY_ID,
        generated_at=datetime(2026, 12, 21, 0, 3, tzinfo=KYIV_TZ),
        daily_raw_archives=archives,
    )
    _validate("stats-weekly.schema.json", no_reg_weekly)
    assert validate_weekly_stats(no_reg_weekly) == []
    assert no_reg_weekly["gpv"]["houses_by_subqueue"] is None

    empty_weekly = build_weekly_stats(
        2026,
        51,
        community_id=COMMUNITY_ID,
        generated_at=datetime(2026, 12, 21, 0, 3, tzinfo=KYIV_TZ),
        daily_raw_archives={},
        registry_index=reg_v2,
    )
    _validate("stats-weekly.schema.json", empty_weekly)
    assert validate_weekly_stats(empty_weekly) == []
    assert empty_weekly["gpv"]["houses_by_subqueue"] is None

    _, waiting_weekly = build_waiting_stats_placeholders(
        community_id=COMMUNITY_ID,
        generated_at=datetime(2026, 12, 21, 0, 3, tzinfo=KYIV_TZ),
    )
    _validate("stats-weekly.schema.json", waiting_weekly)
    assert waiting_weekly["gpv"]["houses_by_subqueue"] is None


def test_gpv_days_hours_by_subqueue_weekly_monthly_and_legacy_compat() -> None:
    from src.core.analytics import build_monthly_stats

    d_mon = date(2026, 12, 14)
    d_tue = date(2026, 12, 15)
    d_wed = date(2026, 12, 16)
    archives = {
        d_mon: {
            "emergency": None,
            "planned": None,
            "gpv": _gpv_slice(
                d_mon,
                grid_by_subqueue={
                    "1.1": "0" * 4 + "1" * 44,  # 2.0h
                    "6.2": "0" * 6 + "1" * 42,  # 3.0h
                },
            ),
        },
        d_tue: {
            "emergency": None,
            "planned": None,
            "gpv": _gpv_slice(
                d_tue,
                grid_by_subqueue={
                    "1.1": "0" * 2 + "1" * 46,  # 1.0h
                    "3.2": "0" * 8 + "1" * 40,  # 4.0h
                },
            ),
        },
        d_wed: {
            "emergency": None,
            "planned": None,
            "gpv": _gpv_slice(d_wed, status="waiting", revision=0),
        },
    }

    for kind, payload, schema_name, validator in (
        (
            "weekly",
            build_weekly_stats(
                2026,
                51,
                community_id=COMMUNITY_ID,
                generated_at=datetime(2026, 12, 21, 0, 3, tzinfo=KYIV_TZ),
                daily_raw_archives=archives,
            ),
            "stats-weekly.schema.json",
            validate_weekly_stats,
        ),
        (
            "monthly",
            build_monthly_stats(
                2026,
                12,
                community_id=COMMUNITY_ID,
                generated_at=datetime(2027, 1, 1, 0, 3, tzinfo=KYIV_TZ),
                daily_raw_archives=archives,
            ),
            "stats-monthly.schema.json",
            validate_monthly_stats,
        ),
    ):
        _validate(schema_name, payload)
        assert validator(payload) == [], kind
        days_by_date = {d["date"]: d for d in payload["gpv"]["days"]}
        mon_hbs = days_by_date[d_mon.isoformat()]["hours_by_subqueue"]
        tue_hbs = days_by_date[d_tue.isoformat()]["hours_by_subqueue"]
        wed_hbs = days_by_date[d_wed.isoformat()]["hours_by_subqueue"]

        assert mon_hbs is not None and set(mon_hbs) == set(SUBQUEUE_IDS)
        assert mon_hbs["1.1"] == 2.0 and mon_hbs["6.2"] == 3.0 and mon_hbs["3.2"] == 0.0
        assert tue_hbs is not None and set(tue_hbs) == set(SUBQUEUE_IDS)
        assert tue_hbs["1.1"] == 1.0 and tue_hbs["3.2"] == 4.0 and tue_hbs["6.2"] == 0.0
        assert wed_hbs is None

        avail_days = [d for d in payload["gpv"]["days"] if d["data_available"]]
        for sq in SUBQUEUE_IDS:
            sq_sum = round(sum(d["hours_by_subqueue"][sq] for d in avail_days), 1)
            assert sq_sum == payload["gpv"]["total_hours_by_subqueue"][sq], (kind, sq)

        # Legacy frozen archives without hours_by_subqueue remain valid
        legacy = copy.deepcopy(payload)
        for day in legacy["gpv"]["days"]:
            day.pop("hours_by_subqueue", None)
        _validate(schema_name, legacy)
        assert validator(legacy) == [], kind

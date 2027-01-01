"""Unit tests for the derived data/display/ channel (ADR-010)."""

from __future__ import annotations

import json
from datetime import date, datetime
from pathlib import Path
from typing import Any

from jsonschema import Draft202012Validator, FormatChecker

from src.core.clock import KYIV_TZ
from src.core.constants import ALL_LIGHT_GRID_48, SUBQUEUE_IDS
from src.core.display import (
    build_display_outages,
    build_display_summary,
    refresh_display_channel,
)
from src.core.storage import atomic_write_json, read_json

ROOT = Path(__file__).resolve().parent.parent.parent


def _validator(schema_name: str) -> Draft202012Validator:
    schema = json.loads((ROOT / "schemas" / schema_name).read_text(encoding="utf-8"))
    return Draft202012Validator(schema, format_checker=FormatChecker())


def _sample_profile() -> dict[str, Any]:
    return {
        "administrative_center": {
            "settlement_id": "UA68040390010084208",
            "prefix": "м.",
            "name": "Старокостянтинів",
        },
        "starostynski_okruhy": [
            {
                "okrug_id": "first_okrug",
                "name": "Перший округ",
                "settlements": [
                    {"settlement_id": "UA-V1", "name": "с. Альфа"},
                    {"settlement_id": "UA-V2", "name": "с. Бета"},
                ],
            },
            {
                "okrug_id": "empty_okrug",
                "name": "Порожній округ",
                "settlements": [{"settlement_id": "UA-EMPTY", "name": "с. Пусте"}],
            },
            {
                "okrug_id": "last_okrug",
                "name": "Останній округ",
                "settlements": [{"settlement_id": "UA-V3", "name": "с. Гамма"}],
            },
        ],
    }


def _make_event(
    event_id: str,
    *,
    kind: str,
    state: str,
    starts_at: str,
    ends_at: str | None = None,
    resolved_at: str | None = None,
    is_overdue: bool = False,
    unit_type: str = "starostynskyi_okrug",
    okrug_id: str | None = "first_okrug",
    okrug_name: str | None = "Перший округ",
    settlement_id: str = "UA-V1",
    settlement: str = "с. Альфа",
    street: str = "вул. Миру",
    houses: list[str] | None = None,
    houses_display: str | None = None,
    changed_at: str = "2026-12-25T10:00:00+02:00",
    change_type: str = "added",
) -> dict[str, Any]:
    h_list = houses if houses is not None else ["1", "2"]
    return {
        "event_id": event_id,
        "event_uid": event_id,
        "kind": kind,
        "state": state,
        "is_overdue": is_overdue,
        "starts_at": starts_at,
        "ends_at": ends_at,
        "resolved_at": resolved_at,
        "first_seen_at": changed_at,
        "last_seen_at": changed_at,
        "territory": {
            "community_id": "UA68040390000011141",
            "unit_type": unit_type,
            "okrug_id": okrug_id,
            "okrug_name": okrug_name,
            "settlement_id": settlement_id,
            "settlement": settlement,
        },
        "addresses": [
            {
                "street": street,
                "houses": h_list,
                "houses_display": houses_display
                if houses_display is not None
                else ", ".join(h_list),
                "address_status": "verified",
            }
        ],
        "changes": [{"at": changed_at, "type": change_type}],
    }


def _make_gpv_slice(
    target_date: str,
    *,
    status: str = "initial",
    revision: int = 1,
    active_sq: dict[str, tuple[str, list[dict[str, str]]]] | None = None,
) -> dict[str, Any]:
    subqueues: dict[str, Any] = {}
    for sq in SUBQUEUE_IDS:
        if active_sq and sq in active_sq:
            grid, ivs = active_sq[sq]
            subqueues[sq] = {"grid_48": grid, "intervals": ivs}
        else:
            subqueues[sq] = {"grid_48": ALL_LIGHT_GRID_48, "intervals": []}
    return {
        "schema_version": "1.0",
        "dataset": "gpv",
        "slice": "today",
        "date": target_date,
        "status": status,
        "revision": revision,
        "generated_at": f"{target_date}T08:00:00+02:00",
        "source_url": "https://hoe.com.ua/page/pogodinni-vidkljuchennja",
        "subqueues": subqueues,
    }


def test_build_display_outages_hierarchy_and_event_ordering() -> None:
    now = datetime(2026, 12, 25, 14, 0, tzinfo=KYIV_TZ)
    emergency_slice = {
        "status": "ok",
        "events": [
            _make_event(
                "em-v1-restored",
                kind="emergency",
                state="restored",
                starts_at="2026-12-25T07:00:00+02:00",
                resolved_at="2026-12-25T09:00:00+02:00",
                houses=["1", "2"],
                changed_at="2026-12-25T09:05:00+02:00",
                change_type="restored",
            ),
            _make_event(
                "em-v1-active",
                kind="emergency",
                state="active",
                starts_at="2026-12-25T11:00:00+02:00",
                is_overdue=True,
                houses=["2", "3"],
                changed_at="2026-12-25T13:30:00+02:00",
                change_type="time_changed",
            ),
            _make_event(
                "em-last-okrug",
                kind="emergency",
                state="active",
                starts_at="2026-12-25T12:00:00+02:00",
                okrug_id="last_okrug",
                okrug_name="Останній округ",
                settlement_id="UA-V3",
                settlement="с. Гамма",
                houses=["10"],
            ),
        ],
    }
    planned_slice = {
        "status": "ok",
        "events": [
            _make_event(
                "pl-admin",
                kind="planned",
                state="upcoming",
                starts_at="2026-12-25T15:00:00+02:00",
                ends_at="2026-12-25T18:00:00+02:00",
                unit_type="administrative_center",
                okrug_id=None,
                okrug_name=None,
                settlement_id="UA68040390010084208",
                settlement="м. Старокостянтинів",
                houses=["5", "6"],
            ),
            _make_event(
                "pl-v1-active",
                kind="planned",
                state="active",
                starts_at="2026-12-25T09:00:00+02:00",
                ends_at="2026-12-25T16:00:00+02:00",
                houses=["4"],
            ),
            _make_event(
                "pl-v1-completed",
                kind="planned",
                state="completed",
                starts_at="2026-12-25T06:00:00+02:00",
                ends_at="2026-12-25T08:00:00+02:00",
                resolved_at="2026-12-25T08:15:00+02:00",
                houses=["7"],
            ),
            _make_event(
                "pl-v1-canceled",
                kind="planned",
                state="canceled",
                starts_at="2026-12-25T08:00:00+02:00",
                houses=["8"],
            ),
            _make_event(
                "pl-v1-upcoming",
                kind="planned",
                state="upcoming",
                starts_at="2026-12-25T16:00:00+02:00",
                houses=["9"],
            ),
        ],
    }
    payload = build_display_outages(
        "today",
        target_date=date(2026, 12, 25),
        generated_at=now,
        emergency_slice=emergency_slice,
        planned_slice=planned_slice,
        profile=_sample_profile(),
        contour_statuses={
            "emergency": {"status": "ok", "last_checked_at": "2026-12-25T13:50:00+02:00"},
            "planned": {"status": "ok", "last_checked_at": "2026-12-25T13:20:00+02:00"},
        },
    )

    _validator("display-outages.schema.json").validate(payload)
    assert "upcoming_preview" not in payload
    assert [s["okrug_id"] for s in payload["sections"]] == [None, "first_okrug", "last_okrug"]
    assert payload["sections"][0]["unit_type"] == "administrative_center"

    v1_events = payload["sections"][1]["settlements"][0]["events"]
    assert [e["id"] for e in v1_events] == [
        "em-v1-active",
        "pl-v1-active",
        "pl-v1-upcoming",
        "em-v1-restored",
        "pl-v1-completed",
        "pl-v1-canceled",
    ]
    assert payload["last_change_at"] == "2026-12-25T13:30:00+02:00"
    assert payload["counts"] == {
        "total_events": 8,
        "emergency_active": 2,
        "planned_active": 1,
        "upcoming": 2,
        "completed": 3,
        "settlements": 3,
        "houses": 10,  # house "2" deduplicated on UA-V1 / вул. Миру (7 + 1 + 2)
    }

    # Verify compact streets format (no house numbers / addresses) and ordering
    multi_street_ev = _make_event(
        "em-multi-street",
        kind="emergency",
        state="active",
        starts_at="2026-12-25T11:00:00+02:00",
    )
    multi_street_ev["addresses"] = [
        {"street": "вул. Яблунева", "houses": ["1", "2"], "houses_display": "1, 2"},
        {"street": "вул. Берегова", "houses": ["1", "2"], "houses_display": "1, 2"},
        {"street": "вул. Центральна", "houses": ["1", "2", "3", "4", "5"], "houses_display": "1-5"},
    ]
    ms_payload = build_display_outages(
        "today",
        target_date=date(2026, 12, 25),
        generated_at=now,
        emergency_slice={"status": "ok", "events": [multi_street_ev]},
        planned_slice={"status": "ok", "events": []},
        profile=_sample_profile(),
    )
    _validator("display-outages.schema.json").validate(ms_payload)
    ms_event = ms_payload["sections"][0]["settlements"][0]["events"][0]
    assert "addresses" not in ms_event
    assert "houses_display" not in json.dumps(ms_event, ensure_ascii=False)
    assert ms_event["streets"] == [
        {"name": "вул. Центральна", "houses_count": 5},
        {"name": "вул. Берегова", "houses_count": 2},
        {"name": "вул. Яблунева", "houses_count": 2},
    ]


def test_build_display_tomorrow_with_upcoming_preview() -> None:
    now = datetime(2026, 12, 25, 18, 0, tzinfo=KYIV_TZ)
    upcoming = {
        "horizon": {"from": "2026-12-27", "to": "2027-01-01"},
        "events": [
            _make_event(
                "pl-u2",
                kind="planned",
                state="upcoming",
                starts_at="2026-12-29T09:00:00+02:00",
            ),
            _make_event(
                "pl-u1",
                kind="planned",
                state="upcoming",
                starts_at="2026-12-27T10:00:00+02:00",
            ),
        ],
    }
    payload = build_display_outages(
        "tomorrow",
        target_date=date(2026, 12, 26),
        generated_at=now,
        emergency_slice={"status": "ok", "events": []},
        planned_slice={"status": "ok", "events": []},
        profile=_sample_profile(),
        upcoming_slice=upcoming,
    )
    _validator("display-outages.schema.json").validate(payload)
    assert payload["upcoming_preview"] == {
        "events_count": 2,
        "next_date": "2026-12-27",
        "horizon_to": "2027-01-01",
    }

    empty_payload = build_display_outages(
        "tomorrow",
        target_date=date(2026, 12, 26),
        generated_at=now,
        emergency_slice=None,
        planned_slice=None,
        upcoming_slice=None,
    )
    _validator("display-outages.schema.json").validate(empty_payload)
    assert empty_payload["status"] == "waiting"
    assert empty_payload["upcoming_preview"] == {
        "events_count": 0,
        "next_date": None,
        "horizon_to": None,
    }


def test_build_display_summary_gpv_yesterday_subqueues_and_health() -> None:
    now = datetime(2026, 12, 25, 14, 0, tzinfo=KYIV_TZ)
    today_outages = build_display_outages(
        "today",
        target_date=date(2026, 12, 25),
        generated_at=now,
        emergency_slice={
            "status": "ok",
            "events": [
                _make_event(
                    "em-1",
                    kind="emergency",
                    state="active",
                    starts_at="2026-12-25T10:00:00+02:00",
                    is_overdue=True,
                )
            ],
        },
        planned_slice={"status": "ok", "events": []},
    )
    gpv_grid = "0000" + ("1" * 44)  # 2.0 hours
    gpv_today = _make_gpv_slice(
        "2026-12-25",
        status="updated",
        revision=2,
        active_sq={"1.1": (gpv_grid, [{"from": "00:00", "to": "02:00"}])},
    )
    gpv_tomorrow = _make_gpv_slice(
        "2026-12-26",
        status="canceled",
        revision=1,
        active_sq={"2.2": ("00" + ("1" * 46), [{"from": "00:00", "to": "01:00"}])},
    )
    stats_daily = {
        "date": "2026-12-24",
        "status": "ok",
        "is_final": True,
        "emergency": {
            "data_available": True,
            "events_count": 8,
            "max_hours": 11.5,
            "by_settlement": [
                {
                    "settlement_id": "UA-DRACHI",
                    "settlement": "с. Драчі",
                    "events_count": 2,
                    "unique_houses": 125,
                    "max_hours": 11.5,
                    "total_house_hours": 1438.0,
                },
                {
                    "settlement_id": "UA-BER",
                    "settlement": "с. Березне",
                    "events_count": 2,
                    "unique_houses": 53,
                    "max_hours": 11.5,
                    "total_house_hours": 609.7,
                },
            ],
        },
        "planned": {
            "data_available": True,
            "events_count": 3,
            "max_hours": 4.8,
            "by_settlement": [
                {
                    "settlement_id": "UA-DRACHI",
                    "settlement": "с. Драчі",
                    "events_count": 1,
                    "unique_houses": 10,
                    "max_hours": 4.8,
                    "total_house_hours": 48.0,
                },
            ],
        },
        "gpv": {"data_available": True, "avg_outage_hours": 4.5, "max_outage_hours": 6.0},
        "combined": {
            "data_available": True,
            "affected_houses": 262,
            "affected_addresses_pct": 1.8,
            "avg_hours_per_house": 6.2,
        },
    }
    subq_status = {
        "status": "ok",
        "last_checked_at": "2026-12-25T05:48:00+02:00",
        "details": {"reference_version": "2026-12-22", "addresses_total": 14887},
    }
    sample_mass_change = {
        "reference_version": "2026-12-22",
        "detected_at": "2026-12-22T14:48:00+02:00",
        "settlement_id": "UA68040390220012345",
        "settlement": "с. Загірне",
        "old_subqueues": ["2.1"],
        "new_subqueues": ["3.1"],
        "changed_count": 42,
        "total_addresses": 42,
    }
    subq_changes = {
        "latest_reference_version": "2026-12-22",
        "summary": {"mass_changes": [sample_mass_change]},
        "items": [
            {"reference_version": "2026-12-22"},
            {"reference_version": "2026-12-22"},
            {"reference_version": "2026-12-16"},
        ],
    }

    summary = build_display_summary(
        target_date=date(2026, 12, 25),
        generated_at=now,
        display_today=today_outages,
        gpv_today=gpv_today,
        gpv_tomorrow=gpv_tomorrow,
        stats_daily=stats_daily,
        subqueues_status=subq_status,
        subqueues_changes=subq_changes,
        contour_statuses={
            "emergency": {"status": "error", "last_checked_at": "2026-12-25T13:00:00+02:00"},
            "planned": {"status": "ok", "last_checked_at": "2026-12-25T13:20:00+02:00"},
            "subqueues-sync": subq_status,
        },
        current_contour_ok="emergency",
    )
    _validator("display-summary.schema.json").validate(summary)
    assert summary["health"]["state"] == "ok"
    assert summary["health"]["stale_contours"] == []
    assert summary["outages_today"]["has_overdue"] is True
    assert summary["gpv"]["today"]["has_outages"] is True
    assert summary["gpv"]["today"]["hours_by_subqueue"]["1.1"] == 2.0
    assert summary["gpv"]["tomorrow"]["status"] == "canceled"
    assert summary["gpv"]["tomorrow"]["max_hours"] == 1.0
    assert summary["yesterday"] == {
        "date": "2026-12-24",
        "emergency_events": 8,
        "planned_events": 3,
        "affected_houses": 262,
        "affected_pct": 1.8,
        "gpv_avg_hours": 4.5,
        "combined_avg_hours": 6.2,
        "max_outage_hours": 11.5,
        "top_settlement": {
            "name": "с. Драчі",
            "events": 3,
            "houses": 135,
            "max_hours": 11.5,
        },
    }
    assert summary["subqueues"] == {
        "reference_version": "2026-12-22",
        "addresses_total": 14887,
        "last_batch_changes": 2,
        "mass_changes": [sample_mass_change],
    }

    # Older changes.json without summary.mass_changes yields empty list
    summary_empty_mc = build_display_summary(
        target_date=date(2026, 12, 25),
        generated_at=now,
        display_today=today_outages,
        gpv_today=gpv_today,
        gpv_tomorrow=gpv_tomorrow,
        stats_daily=stats_daily,
        subqueues_status=subq_status,
        subqueues_changes={"latest_reference_version": "2026-12-22", "items": []},
    )
    _validator("display-summary.schema.json").validate(summary_empty_mc)
    assert summary_empty_mc["subqueues"]["mass_changes"] == []

    # Degraded health and non-final yesterday
    degraded = build_display_summary(
        target_date=date(2026, 12, 25),
        generated_at=now,
        display_today=today_outages,
        gpv_today=_make_gpv_slice("2026-12-25", status="waiting", revision=0),
        gpv_tomorrow=None,
        stats_daily={**stats_daily, "is_final": False},
        subqueues_status=None,
        subqueues_changes=None,
        contour_statuses={
            "gpv-today": {"status": "stale", "last_checked_at": "2026-12-25T10:00:00+02:00"},
        },
    )
    _validator("display-summary.schema.json").validate(degraded)
    assert degraded["health"]["state"] == "degraded"
    assert degraded["health"]["stale_contours"] == ["gpv-today"]
    assert degraded["status"] == "stale"
    assert degraded["yesterday"] is None
    assert degraded["subqueues"] is None
    assert degraded["gpv"]["tomorrow"]["max_hours"] is None

    # Empty by_settlement yields top_settlement=None
    no_settlements = build_display_summary(
        target_date=date(2026, 12, 25),
        generated_at=now,
        display_today=today_outages,
        gpv_today=_make_gpv_slice("2026-12-25", status="waiting", revision=0),
        gpv_tomorrow=None,
        stats_daily={
            **stats_daily,
            "emergency": {"data_available": True, "events_count": 0, "by_settlement": []},
            "planned": {"data_available": True, "events_count": 0, "by_settlement": []},
        },
        subqueues_status=None,
        subqueues_changes=None,
    )
    _validator("display-summary.schema.json").validate(no_settlements)
    assert no_settlements["yesterday"]["top_settlement"] is None
    assert no_settlements["yesterday"]["max_outage_hours"] == 6.0


def test_refresh_display_channel_is_idempotent(tmp_path: Path) -> None:
    atomic_write_json(
        tmp_path / "reference" / "community-profile.json",
        _sample_profile(),
    )
    atomic_write_json(
        tmp_path / "emergency" / "today.json",
        {
            "schema_version": "1.0",
            "dataset": "emergency",
            "slice": "today",
            "date": "2026-12-25",
            "status": "ok",
            "events": [
                _make_event(
                    "em-1",
                    kind="emergency",
                    state="active",
                    starts_at="2026-12-25T10:00:00+02:00",
                )
            ],
        },
    )
    atomic_write_json(
        tmp_path / "planned" / "today.json",
        {
            "schema_version": "1.0",
            "dataset": "planned",
            "slice": "today",
            "date": "2026-12-25",
            "status": "ok",
            "events": [],
        },
    )
    atomic_write_json(
        tmp_path / "planned" / "tomorrow.json",
        {
            "schema_version": "1.0",
            "dataset": "planned",
            "slice": "tomorrow",
            "date": "2026-12-26",
            "status": "ok",
            "events": [],
        },
    )
    atomic_write_json(
        tmp_path / "gpv" / "today.json",
        _make_gpv_slice("2026-12-25", status="waiting", revision=0),
    )

    first = refresh_display_channel(tmp_path, datetime(2026, 12, 25, 12, 0, tzinfo=KYIV_TZ))
    assert first == {"today": True, "tomorrow": True, "summary": True}

    second = refresh_display_channel(tmp_path, datetime(2026, 12, 25, 12, 30, tzinfo=KYIV_TZ))
    assert second == {"today": False, "tomorrow": False, "summary": False}

    today_obj = read_json(tmp_path / "display" / "today.json")
    tomorrow_obj = read_json(tmp_path / "display" / "tomorrow.json")
    summary_obj = read_json(tmp_path / "display" / "summary.json")
    _validator("display-outages.schema.json").validate(today_obj)
    _validator("display-outages.schema.json").validate(tomorrow_obj)
    _validator("display-summary.schema.json").validate(summary_obj)

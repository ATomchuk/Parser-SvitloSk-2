"""Unit, contract, and Hypothesis property tests for daily rollover and CLI."""

from __future__ import annotations

import json
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Any, Literal

from hypothesis import given, settings
from hypothesis import strategies as st
from jsonschema import Draft202012Validator, FormatChecker

from src.core.clock import KYIV_TZ, FixedClock
from src.core.config import load_config
from src.core.rollover import (
    ALL_LIGHT_GRID_48,
    SUBQUEUE_IDS,
    _parse_iso_week_stem,
    build_empty_address_slice,
    build_empty_gpv_slice,
    ensure_rollover,
    filter_events_for_day,
    filter_events_for_horizon,
    run_rollover,
)
from src.core.storage import atomic_write_json, read_json
from src.runners import run_daily_rollover

ROOT = Path(__file__).resolve().parent.parent.parent


def _validate(schema_name: str, payload: Any) -> None:
    schema = json.loads((ROOT / "schemas" / schema_name).read_text(encoding="utf-8"))
    Draft202012Validator(schema, format_checker=FormatChecker()).validate(payload)


def _validate_all_outputs(data_dir: Path) -> None:
    for ds in ("emergency", "planned"):
        for path in (data_dir / ds).glob("*.json"):
            payload = read_json(path)
            assert payload is not None
            _validate("address-slice.schema.json", payload)

    for path in (data_dir / "gpv").glob("*.json"):
        payload = read_json(path)
        assert payload is not None
        _validate("gpv-slice.schema.json", payload)

    manifest = read_json(data_dir / "manifest.json")
    assert manifest is not None
    _validate("manifest.schema.json", manifest)
    for ds_key, ds_entry in manifest["datasets"].items():
        if ds_key.startswith(("stats/weekly/", "stats/monthly/")):
            assert ds_entry["path"] == f"data/archive/{ds_key}.json"
        else:
            assert ds_entry["path"] == f"data/{ds_key}.json"

    rollover_status = read_json(data_dir / "status" / "rollover.json")
    assert rollover_status is not None
    _validate("status.schema.json", rollover_status)

    for ds, schema_name in (
        ("emergency", "address-slice.schema.json"),
        ("planned", "address-slice.schema.json"),
        ("gpv", "gpv-slice.schema.json"),
    ):
        arch_dir = data_dir / "archive" / ds
        if arch_dir.is_dir():
            for arch_file in arch_dir.glob("*.json"):
                archived = read_json(arch_file)
                assert archived is not None
                _validate(schema_name, archived)

    stats_daily = read_json(data_dir / "stats" / "daily.json")
    stats_weekly = read_json(data_dir / "stats" / "weekly.json")
    stats_status = read_json(data_dir / "status" / "stats.json")
    assert stats_daily is not None
    assert stats_weekly is not None
    assert stats_status is not None
    _validate("stats-daily.schema.json", stats_daily)
    _validate("stats-weekly.schema.json", stats_weekly)
    _validate("status.schema.json", stats_status)

    stats_arch_dir = data_dir / "archive" / "stats"
    if stats_arch_dir.is_dir():
        for arch_file in stats_arch_dir.glob("*.json"):
            archived = read_json(arch_file)
            assert archived is not None
            _validate("stats-daily.schema.json", archived)
    stats_weekly_arch_dir = stats_arch_dir / "weekly"
    if stats_weekly_arch_dir.is_dir():
        for arch_file in stats_weekly_arch_dir.glob("*.json"):
            archived = read_json(arch_file)
            assert archived is not None
            _validate("stats-weekly.schema.json", archived)
    stats_monthly = read_json(data_dir / "stats" / "monthly.json")
    if stats_monthly is not None:
        _validate("stats-monthly.schema.json", stats_monthly)
    stats_monthly_arch_dir = stats_arch_dir / "monthly"
    if stats_monthly_arch_dir.is_dir():
        for arch_file in stats_monthly_arch_dir.glob("*.json"):
            archived = read_json(arch_file)
            assert archived is not None
            _validate("stats-monthly.schema.json", archived)


def _sample_event(
    event_id: str,
    kind: str,
    starts_at: str,
    ends_at: str,
    *,
    settlement_id: str = "UA68040390010084208",
    settlement: str = "м. Старокостянтинів",
) -> dict[str, Any]:
    return {
        "event_id": event_id,
        "event_uid": f"uid-{event_id}",
        "kind": kind,
        "state": "upcoming",
        "is_overdue": False,
        "starts_at": starts_at,
        "ends_at": ends_at,
        "first_seen_at": "2026-11-29T10:00:00+02:00",
        "last_seen_at": "2026-11-29T12:00:00+02:00",
        "territory": {
            "community_id": "UA68040390000011141",
            "unit_type": "administrative_center",
            "okrug_id": None,
            "okrug_name": None,
            "settlement_id": settlement_id,
            "settlement": settlement,
        },
        "addresses": [
            {
                "street": "вул. Острозького",
                "houses": ["1", "2"],
                "address_status": "verified",
            }
        ],
        "changes": [{"at": "2026-11-29T10:00:00+02:00", "type": "added"}],
    }


def test_cold_start_initializes_all_valid_showcase_slices(tmp_path: Path) -> None:
    cfg = load_config(ROOT / "config.yaml")
    clock = FixedClock(datetime(2026, 11, 29, 0, 3, tzinfo=KYIV_TZ))
    res = run_rollover(tmp_path, cfg, clock=clock)

    assert res.rolled_over is True
    assert res.target_date == date(2026, 11, 29)
    assert res.archived == ()
    assert len(res.advanced) == 9
    em_tm = read_json(tmp_path / "emergency" / "tomorrow.json")
    gpv_tm = read_json(tmp_path / "gpv" / "tomorrow.json")
    assert em_tm is not None and em_tm["status"] == "ok"
    assert gpv_tm is not None and gpv_tm["subqueues"]["1.1"]["grid_48"] == ALL_LIGHT_GRID_48
    _validate_all_outputs(tmp_path)


def test_daily_rollover_archives_promotes_and_filters_horizon(tmp_path: Path) -> None:
    cfg = load_config(ROOT / "config.yaml")
    d0 = date(2026, 11, 29)
    d1 = date(2026, 11, 30)
    d2 = date(2026, 12, 1)
    d3 = date(2026, 12, 2)
    t0 = datetime(2026, 11, 29, 21, 0, tzinfo=KYIV_TZ)

    # Seed D showcase slices.
    em_today = build_empty_address_slice(
        "emergency",
        "today",
        target_date=d0,
        horizon=None,
        generated_at=t0,
        source_url=cfg.sources.shutdown_page,
        status="ok",
    )
    # Event 1 ended on D0, event 2 crosses midnight into D1.
    em_today["events"] = [
        _sample_event(
            "em-d0", "emergency", "2026-11-29T10:00:00+02:00", "2026-11-29T16:00:00+02:00"
        ),
        _sample_event(
            "em-cross", "emergency", "2026-11-29T22:00:00+02:00", "2026-11-30T03:00:00+02:00"
        ),
    ]
    atomic_write_json(tmp_path / "emergency" / "today.json", em_today)
    atomic_write_json(
        tmp_path / "emergency" / "tomorrow.json",
        build_empty_address_slice(
            "emergency",
            "tomorrow",
            target_date=d1,
            horizon=None,
            generated_at=t0,
            source_url=cfg.sources.shutdown_page,
            status="waiting",
        ),
    )

    pl_today = build_empty_address_slice(
        "planned",
        "today",
        target_date=d0,
        horizon=None,
        generated_at=t0,
        source_url=cfg.sources.shutdown_page,
        status="ok",
    )
    pl_tomorrow = build_empty_address_slice(
        "planned",
        "tomorrow",
        target_date=d1,
        horizon=None,
        generated_at=t0,
        source_url=cfg.sources.shutdown_page,
        status="ok",
    )
    pl_tomorrow["events"] = [
        _sample_event("pl-d1", "planned", "2026-11-30T09:00:00+02:00", "2026-11-30T17:00:00+02:00")
    ]
    pl_upcoming = build_empty_address_slice(
        "planned",
        "upcoming",
        target_date=None,
        horizon=(d2, d0 + timedelta(days=7)),
        generated_at=t0,
        source_url=cfg.sources.shutdown_page,
        status="ok",
    )
    pl_upcoming["events"] = [
        _sample_event("pl-d2", "planned", "2026-12-01T08:00:00+02:00", "2026-12-01T14:00:00+02:00"),
        _sample_event(
            "pl-d3",
            "planned",
            "2026-12-02T08:00:00+02:00",
            "2026-12-02T14:00:00+02:00",
            settlement_id="UA68040390050000001",
            settlement="с. Григорівка",
        ),
    ]
    atomic_write_json(tmp_path / "planned" / "today.json", pl_today)
    atomic_write_json(tmp_path / "planned" / "tomorrow.json", pl_tomorrow)
    atomic_write_json(tmp_path / "planned" / "upcoming.json", pl_upcoming)

    gpv_today = build_empty_gpv_slice(
        "today",
        target_date=d0,
        generated_at=t0,
        source_url=cfg.sources.gpv_page,
        status="initial",
    )
    gpv_tomorrow = build_empty_gpv_slice(
        "tomorrow",
        target_date=d1,
        generated_at=t0,
        source_url=cfg.sources.gpv_page,
        status="initial",
    )
    gpv_tomorrow["revision"] = 1
    gpv_tomorrow["subqueues"]["1.1"] = {
        "intervals": [{"from": "00:00", "to": "02:00"}],
        "grid_48": "0000" + "1" * 44,
    }
    atomic_write_json(tmp_path / "gpv" / "today.json", gpv_today)
    atomic_write_json(tmp_path / "gpv" / "tomorrow.json", gpv_tomorrow)

    # Execute midnight rollover to D1.
    clock_d1 = FixedClock(datetime(2026, 11, 30, 0, 3, tzinfo=KYIV_TZ))
    res = run_rollover(tmp_path, cfg, clock=clock_d1)
    assert res.rolled_over is True
    assert set(res.archived) == {
        "archive/emergency/2026-11-29.json",
        "archive/planned/2026-11-29.json",
        "archive/gpv/2026-11-29.json",
    }

    _validate_all_outputs(tmp_path)

    new_em_today = read_json(tmp_path / "emergency" / "today.json")
    new_em_tm = read_json(tmp_path / "emergency" / "tomorrow.json")
    assert new_em_today is not None
    assert [e["event_id"] for e in new_em_today["events"]] == ["em-cross"]
    assert new_em_tm is not None and new_em_tm["status"] == "ok"

    new_pl_today = read_json(tmp_path / "planned" / "today.json")
    new_pl_tm = read_json(tmp_path / "planned" / "tomorrow.json")
    new_pl_up = read_json(tmp_path / "planned" / "upcoming.json")
    assert new_pl_today is not None and [e["event_id"] for e in new_pl_today["events"]] == ["pl-d1"]
    assert new_pl_tm is not None and new_pl_tm["date"] == d2.isoformat()
    assert [e["event_id"] for e in new_pl_tm["events"]] == ["pl-d2"]
    assert new_pl_up is not None and new_pl_up["horizon"] == {
        "from": d3.isoformat(),
        "to": (d1 + timedelta(days=7)).isoformat(),
    }
    assert [e["event_id"] for e in new_pl_up["events"]] == ["pl-d3"]

    new_gpv_today = read_json(tmp_path / "gpv" / "today.json")
    new_gpv_tm = read_json(tmp_path / "gpv" / "tomorrow.json")
    assert new_gpv_today is not None
    assert new_gpv_today["status"] == "initial"
    assert new_gpv_today["subqueues"]["1.1"]["grid_48"].startswith("0000")
    assert new_gpv_tm is not None
    assert new_gpv_tm["status"] == "waiting"
    assert set(new_gpv_tm["subqueues"]) == set(SUBQUEUE_IDS)
    assert new_gpv_tm["subqueues"]["1.1"]["grid_48"] == ALL_LIGHT_GRID_48


def test_multi_day_catchup_and_retention_pruning(tmp_path: Path) -> None:
    cfg = load_config(ROOT / "config.yaml")
    run_rollover(
        tmp_path,
        cfg,
        clock=FixedClock(datetime(2026, 11, 20, 0, 3, tzinfo=KYIV_TZ)),
    )

    # Plant old and boundary archive + operational raw/revisions/runs files.
    op_dir = tmp_path.parent / "op_runs"
    op_dir.mkdir(parents=True, exist_ok=True)
    old_arch = tmp_path / "archive" / "emergency" / "2026-10-01.json"
    keep_arch = tmp_path / "archive" / "emergency" / "2026-10-25.json"
    old_arch.parent.mkdir(parents=True, exist_ok=True)
    old_arch.write_text("{}", encoding="utf-8")
    atomic_write_json(
        keep_arch,
        build_empty_address_slice(
            "emergency",
            "today",
            target_date=date(2026, 10, 25),
            horizon=None,
            generated_at=datetime(2026, 10, 25, 12, 0, tzinfo=KYIV_TZ),
            source_url=cfg.sources.shutdown_page,
            status="ok",
        ),
    )

    old_raw_dir = tmp_path / "operational" / "raw" / "2026-11-01"
    keep_raw_dir = tmp_path / "operational" / "raw" / "2026-11-18"
    old_rev_dir = tmp_path / "operational" / "revisions" / "2026-11-01"
    keep_rev_dir = tmp_path / "operational" / "revisions" / "2026-11-18"
    for folder in (old_raw_dir, keep_raw_dir, old_rev_dir, keep_rev_dir):
        folder.mkdir(parents=True, exist_ok=True)
        (folder / "marker.txt").write_text("ok\n", encoding="utf-8")

    old_op = op_dir / "2026-11-01.jsonl"
    keep_op = op_dir / "2026-11-18.jsonl"
    old_op.write_text("{}\n", encoding="utf-8")
    keep_op.write_text("{}\n", encoding="utf-8")

    # Jump 3 days forward (missed Nov 21 and Nov 22).
    res = run_rollover(
        tmp_path,
        cfg,
        clock=FixedClock(datetime(2026, 11, 23, 8, 15, tzinfo=KYIV_TZ)),
        operational_dir=op_dir,
    )
    assert res.rolled_over is True
    assert "archive/emergency/2026-11-20.json" in res.archived
    assert "archive/emergency/2026-11-22.json" in res.archived
    assert not old_arch.exists()
    assert keep_arch.exists()
    assert not old_raw_dir.exists()
    assert keep_raw_dir.exists()
    assert not old_rev_dir.exists()
    assert keep_rev_dir.exists()
    assert not old_op.exists()
    assert keep_op.exists()

    # ensure_rollover on the same day is a clean no-op.
    second = ensure_rollover(
        tmp_path,
        cfg,
        clock=FixedClock(datetime(2026, 11, 23, 14, 0, tzinfo=KYIV_TZ)),
    )
    assert second.rolled_over is False
    _validate_all_outputs(tmp_path)


@settings(max_examples=10, deadline=None)
@given(
    day_offset=st.integers(min_value=0, max_value=40),
    extra_calls=st.integers(min_value=1, max_value=3),
)
def test_hypothesis_rollover_idempotency(
    tmp_path_factory: Any, day_offset: int, extra_calls: int
) -> None:
    cfg = load_config(ROOT / "config.yaml")
    data_dir = tmp_path_factory.mktemp("rollover_prop")
    base_date = date(2026, 11, 1) + timedelta(days=day_offset)
    clock = FixedClock(
        datetime(base_date.year, base_date.month, base_date.day, 1, 0, tzinfo=KYIV_TZ)
    )

    first = run_rollover(data_dir, cfg, clock=clock)
    assert first.rolled_over is True
    snapshot = {
        rel: (data_dir / rel).read_bytes()
        for rel in (
            "emergency/today.json",
            "planned/upcoming.json",
            "gpv/today.json",
            "manifest.json",
        )
    }

    for _ in range(extra_calls):
        repeat = run_rollover(data_dir, cfg, clock=clock)
        assert repeat.rolled_over is False
        assert repeat.archived == ()
        for rel, content in snapshot.items():
            assert (data_dir / rel).read_bytes() == content


def test_cli_runner_smoke(tmp_path: Path, capsys: Any) -> None:
    exit_code = run_daily_rollover.main(
        [
            "--config",
            str(ROOT / "config.yaml"),
            "--data-dir",
            str(tmp_path),
            "--date",
            "2026-11-29",
        ]
    )
    assert exit_code == 0
    out = json.loads(capsys.readouterr().out)
    assert out["target_date"] == "2026-11-29"
    assert out["rolled_over"] is True
    _validate_all_outputs(tmp_path)


def test_parse_iso_week_stem_validation() -> None:
    assert _parse_iso_week_stem("2026-W01") == (2026, 1)
    assert _parse_iso_week_stem("2026-W49") == (2026, 49)
    assert _parse_iso_week_stem("2025-W53") is None  # 2025 has 52 ISO weeks
    assert _parse_iso_week_stem("2026-W53") == (2026, 53)  # 2026 starts on Thursday -> 53 weeks
    assert _parse_iso_week_stem("2026-W00") is None
    assert _parse_iso_week_stem("2026-12-01") is None
    assert _parse_iso_week_stem("not-a-week") is None


def test_ensure_rollover_same_day_zero_write_without_weekly(tmp_path: Path) -> None:
    cfg = load_config(ROOT / "config.yaml")
    t0 = datetime(2026, 11, 30, 0, 3, tzinfo=KYIV_TZ)
    first = run_rollover(tmp_path, cfg, clock=FixedClock(t0))
    assert first.rolled_over is True

    # Simulate pre-weekly state (before first completed ISO week exists).
    weekly_path = tmp_path / "stats" / "weekly.json"
    if weekly_path.exists():
        weekly_path.unlink()

    rollover_status_path = tmp_path / "status" / "rollover.json"
    stats_status_path = tmp_path / "status" / "stats.json"
    tel_path = tmp_path / "operational" / "telemetry" / "2026-11-30.jsonl"
    before_rollover_bytes = rollover_status_path.read_bytes()
    before_stats_bytes = stats_status_path.read_bytes()
    before_tel_lines = tel_path.read_text(encoding="utf-8").splitlines()

    t1 = datetime(2026, 11, 30, 10, 2, tzinfo=KYIV_TZ)
    res = ensure_rollover(tmp_path, cfg, clock=FixedClock(t1))
    assert res.rolled_over is False
    assert rollover_status_path.read_bytes() == before_rollover_bytes
    assert stats_status_path.read_bytes() == before_stats_bytes
    assert tel_path.read_text(encoding="utf-8").splitlines() == before_tel_lines


def test_run_daily_rollover_cli_quiet_noop_preserves_status(tmp_path: Path) -> None:
    cfg_path = str(ROOT / "config.yaml")
    data_str = str(tmp_path)

    # Day 0 initialization + Day 1 real advance so archived/advanced are populated
    assert (
        run_daily_rollover.main(
            ["--config", cfg_path, "--data-dir", data_str, "--date", "2026-12-08", "--quiet-noop"]
        )
        == 0
    )
    assert (
        run_daily_rollover.main(
            ["--config", cfg_path, "--data-dir", data_str, "--date", "2026-12-09", "--quiet-noop"]
        )
        == 0
    )

    rollover_status_path = tmp_path / "status" / "rollover.json"
    initial_status = read_json(rollover_status_path)
    assert initial_status is not None
    assert initial_status["last_rollover_date"] == "2026-12-09"
    assert len(initial_status["archived"]) > 0
    assert len(initial_status["advanced"]) > 0
    before_bytes = rollover_status_path.read_bytes()

    # Repeat for the same Kyiv day with --quiet-noop -> byte-identical status file
    assert (
        run_daily_rollover.main(
            ["--config", cfg_path, "--data-dir", data_str, "--date", "2026-12-09", "--quiet-noop"]
        )
        == 0
    )
    assert rollover_status_path.read_bytes() == before_bytes


def test_overnight_event_preserved_across_two_days(tmp_path: Path) -> None:
    cfg = load_config(ROOT / "config.yaml")
    day1 = date(2026, 12, 18)
    day2 = date(2026, 12, 19)
    t_day1 = datetime(2026, 12, 18, 22, 30, tzinfo=KYIV_TZ)
    t_day2 = datetime(2026, 12, 19, 0, 3, tzinfo=KYIV_TZ)

    # Seed day 1 slices with overnight events crossing midnight into day 2.
    datasets: tuple[tuple[Literal["emergency", "planned"], str], ...] = (
        ("emergency", "emergency"),
        ("planned", "planned"),
    )
    for dataset, kind in datasets:
        slice_today = build_empty_address_slice(
            dataset,
            "today",
            target_date=day1,
            horizon=None,
            generated_at=t_day1,
            source_url="https://hoe.com.ua/shutdown/all",
            schema_version="1.0",
            status="ok",
        )
        event = _sample_event(
            f"overnight-{dataset}",
            kind,
            "2026-12-18T22:00:00+02:00",
            "2026-12-19T06:00:00+02:00",
        )
        slice_today["events"] = [event]
        atomic_write_json(tmp_path / dataset / "today.json", slice_today)

        slice_tomorrow = build_empty_address_slice(
            dataset,
            "tomorrow",
            target_date=day2,
            horizon=None,
            generated_at=t_day1,
            source_url="https://hoe.com.ua/shutdown/all",
            schema_version="1.0",
            status="ok" if dataset == "emergency" else "waiting",
        )
        atomic_write_json(tmp_path / dataset / "tomorrow.json", slice_tomorrow)

    run_rollover(tmp_path, cfg, clock=FixedClock(t_day2))

    manifest = read_json(tmp_path / "manifest.json")
    assert manifest is not None
    _validate("manifest.schema.json", manifest)

    for dataset in ("emergency", "planned"):
        archived_day1 = read_json(tmp_path / "archive" / dataset / f"{day1.isoformat()}.json")
        current_day2 = read_json(tmp_path / dataset / "today.json")
        assert archived_day1 is not None
        assert current_day2 is not None
        _validate("address-slice.schema.json", archived_day1)
        _validate("address-slice.schema.json", current_day2)
        assert current_day2["date"] == day2.isoformat()

        ev_day1 = [e for e in archived_day1["events"] if e["event_id"] == f"overnight-{dataset}"]
        ev_day2 = [e for e in current_day2["events"] if e["event_id"] == f"overnight-{dataset}"]
        assert len(ev_day1) == 1
        assert len(ev_day2) == 1
        assert ev_day1[0]["event_uid"] == ev_day2[0]["event_uid"]
        assert ev_day1[0]["starts_at"] == "2026-12-18T22:00:00+02:00"
        assert ev_day2[0]["starts_at"] == "2026-12-18T22:00:00+02:00"
        assert ev_day1[0]["ends_at"] == "2026-12-19T06:00:00+02:00"
        assert ev_day2[0]["ends_at"] == "2026-12-19T06:00:00+02:00"


def test_open_ended_and_terminal_events_window_filtering_and_rollover(tmp_path: Path) -> None:
    cfg = load_config(ROOT / "config.yaml")
    d0 = date(2026, 12, 30)
    d1 = date(2026, 12, 31)
    d2 = date(2027, 1, 1)

    def _ev(
        event_id: str,
        kind: str,
        state: str,
        starts_at: str,
        ends_at: str | None = None,
        resolved_at: str | None = None,
    ) -> dict[str, Any]:
        ev = _sample_event(event_id, kind, starts_at, ends_at or starts_at)
        ev["state"] = state
        ev["ends_at"] = ends_at
        ev["resolved_at"] = resolved_at
        return ev

    ev_upcoming_open = _ev("pl-up-open", "planned", "upcoming", "2026-12-30T17:00:00+02:00")
    ev_canceled_open = _ev(
        "pl-canc-open",
        "planned",
        "canceled",
        "2026-12-30T17:00:00+02:00",
        resolved_at="2026-12-30T16:20:51+02:00",
    )
    ev_active_open = _ev("em-act-open", "emergency", "active", "2026-12-30T22:00:00+02:00")
    ev_restored_same_day = _ev(
        "em-rest-same",
        "emergency",
        "restored",
        "2026-12-30T10:00:00+02:00",
        resolved_at="2026-12-30T14:00:00+02:00",
    )
    events = [ev_upcoming_open, ev_canceled_open, ev_active_open, ev_restored_same_day]

    # Day D contains all 4 events.
    assert [e["event_id"] for e in filter_events_for_day(events, d0, KYIV_TZ)] == [
        "pl-up-open",
        "pl-canc-open",
        "em-act-open",
        "em-rest-same",
    ]
    # Tomorrow (include_open_ended_carryover=False) and upcoming horizon contain NONE.
    assert filter_events_for_day(events, d1, KYIV_TZ, include_open_ended_carryover=False) == []
    assert filter_events_for_horizon(events, d2, d0 + timedelta(days=7), KYIV_TZ) == []

    # Rollover carry-over keeps ONLY the active open-ended event.
    assert [
        e["event_id"]
        for e in filter_events_for_day(events, d1, KYIV_TZ, include_open_ended_carryover=True)
    ] == ["em-act-open"]

    # Full multi-day rollover check:
    t_d0 = datetime(2026, 12, 30, 23, 0, tzinfo=KYIV_TZ)
    em_today = build_empty_address_slice(
        "emergency",
        "today",
        target_date=d0,
        horizon=None,
        generated_at=t_d0,
        source_url=cfg.sources.shutdown_page,
        status="ok",
    )
    em_today["events"] = [ev_active_open, ev_restored_same_day]
    atomic_write_json(tmp_path / "emergency" / "today.json", em_today)
    atomic_write_json(
        tmp_path / "emergency" / "tomorrow.json",
        build_empty_address_slice(
            "emergency",
            "tomorrow",
            target_date=d1,
            horizon=None,
            generated_at=t_d0,
            source_url=cfg.sources.shutdown_page,
            status="ok",
        ),
    )

    pl_today = build_empty_address_slice(
        "planned",
        "today",
        target_date=d0,
        horizon=None,
        generated_at=t_d0,
        source_url=cfg.sources.shutdown_page,
        status="ok",
    )
    pl_today["events"] = [ev_upcoming_open, ev_canceled_open]
    atomic_write_json(tmp_path / "planned" / "today.json", pl_today)
    atomic_write_json(
        tmp_path / "planned" / "tomorrow.json",
        build_empty_address_slice(
            "planned",
            "tomorrow",
            target_date=d1,
            horizon=None,
            generated_at=t_d0,
            source_url=cfg.sources.shutdown_page,
            status="waiting",
        ),
    )
    atomic_write_json(
        tmp_path / "planned" / "upcoming.json",
        build_empty_address_slice(
            "planned",
            "upcoming",
            target_date=None,
            horizon=(d2, d0 + timedelta(days=7)),
            generated_at=t_d0,
            source_url=cfg.sources.shutdown_page,
            status="waiting",
        ),
    )

    # Midnight rollover D0 -> D1: active open emergency carries over into today;
    # upcoming/canceled planned open events do NOT carry over.
    run_rollover(tmp_path, cfg, clock=FixedClock(datetime(2026, 12, 31, 0, 3, tzinfo=KYIV_TZ)))
    em_d1 = read_json(tmp_path / "emergency" / "today.json")
    em_d1_tm = read_json(tmp_path / "emergency" / "tomorrow.json")
    pl_d1 = read_json(tmp_path / "planned" / "today.json")
    pl_d1_tm = read_json(tmp_path / "planned" / "tomorrow.json")
    pl_d1_up = read_json(tmp_path / "planned" / "upcoming.json")

    assert em_d1 is not None and [e["event_id"] for e in em_d1["events"]] == ["em-act-open"]
    assert em_d1_tm is not None and em_d1_tm["events"] == []
    assert pl_d1 is not None and pl_d1["events"] == []
    assert pl_d1_tm is not None and pl_d1_tm["events"] == []
    assert pl_d1_up is not None and pl_d1_up["events"] == []

    # Mark the emergency restored on D1 at 08:00 -> rollover D1 -> D2 stops carrying it over.
    em_d1["events"][0]["state"] = "restored"
    em_d1["events"][0]["resolved_at"] = "2026-12-31T08:00:00+02:00"
    atomic_write_json(tmp_path / "emergency" / "today.json", em_d1)

    run_rollover(tmp_path, cfg, clock=FixedClock(datetime(2027, 1, 1, 0, 3, tzinfo=KYIV_TZ)))
    em_d2 = read_json(tmp_path / "emergency" / "today.json")
    assert em_d2 is not None and em_d2["events"] == []

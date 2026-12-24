"""Integration-style unit tests for stats lifecycle in rollover, self-healing, and retention."""

from __future__ import annotations

import json
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Any

from jsonschema import Draft202012Validator, FormatChecker

from src.core.clock import KYIV_TZ, FixedClock
from src.core.config import load_config
from src.core.constants import ALL_LIGHT_GRID_48
from src.core.manifest import canonical_sha256
from src.core.rollover import (
    build_empty_address_slice,
    build_empty_gpv_slice,
    ensure_rollover,
    finalize_daily_stats,
    finalize_weekly_stats,
    run_rollover,
)
from src.core.storage import atomic_write_json, read_json

ROOT = Path(__file__).resolve().parent.parent.parent
COMMUNITY_ID = "UA68040390000011141"


def _validate(schema_name: str, payload: Any) -> None:
    schema = json.loads((ROOT / "schemas" / schema_name).read_text(encoding="utf-8"))
    Draft202012Validator(schema, format_checker=FormatChecker()).validate(payload)


def _sample_event(
    event_id: str,
    kind: str,
    day: date,
    start_hhmm: str,
    end_hhmm: str,
    houses: list[str],
) -> dict[str, Any]:
    start_iso = f"{day.isoformat()}T{start_hhmm}:00+02:00"
    end_iso = f"{day.isoformat()}T{end_hhmm}:00+02:00"
    return {
        "event_id": event_id,
        "event_uid": f"uid-{event_id}",
        "kind": kind,
        "state": "restored" if kind == "emergency" else "completed",
        "is_overdue": False,
        "starts_at": start_iso,
        "ends_at": end_iso,
        "resolved_at": end_iso,
        "first_seen_at": start_iso,
        "last_seen_at": end_iso,
        "territory": {
            "community_id": COMMUNITY_ID,
            "unit_type": "administrative_center",
            "okrug_id": None,
            "okrug_name": None,
            "settlement_id": "UA68040390010084208",
            "settlement": "м. Старокостянтинів",
        },
        "addresses": [
            {
                "street": "вул. Острозького",
                "houses": houses,
                "address_status": "verified",
            }
        ],
        "changes": [{"at": start_iso, "type": "added"}],
    }


def _seed_raw_day(
    data_dir: Path,
    day: date,
    *,
    em_events: list[dict[str, Any]] | None = None,
    pl_events: list[dict[str, Any]] | None = None,
    gpv_status: str = "initial",
    gpv_11_grid: str = ALL_LIGHT_GRID_48,
) -> None:
    gen_at = datetime(day.year, day.month, day.day, 22, 0, tzinfo=KYIV_TZ)
    em_slice = build_empty_address_slice(
        "emergency",
        "today",
        target_date=day,
        horizon=None,
        generated_at=gen_at,
        source_url="https://hoe.com.ua/shutdown/all",
        status="ok",
    )
    em_slice["events"] = em_events or []
    atomic_write_json(data_dir / "archive" / "emergency" / f"{day.isoformat()}.json", em_slice)

    pl_slice = build_empty_address_slice(
        "planned",
        "today",
        target_date=day,
        horizon=None,
        generated_at=gen_at,
        source_url="https://hoe.com.ua/shutdown/all",
        status="ok",
    )
    pl_slice["events"] = pl_events or []
    atomic_write_json(data_dir / "archive" / "planned" / f"{day.isoformat()}.json", pl_slice)

    gpv_slice = build_empty_gpv_slice(
        "today",
        target_date=day,
        generated_at=gen_at,
        source_url="https://hoe.com.ua/page/pogodinni-vidkljuchennja",
        status=gpv_status,
    )
    if gpv_status != "waiting":
        gpv_slice["revision"] = 1
    gpv_slice["subqueues"]["1.1"] = {"intervals": [], "grid_48": gpv_11_grid}
    atomic_write_json(data_dir / "archive" / "gpv" / f"{day.isoformat()}.json", gpv_slice)


def _seed_subqueues_registry(data_dir: Path, reference_version: str = "2026-12-01") -> None:
    """Write a minimal live subqueues registry matching _sample_event addresses."""
    items = [
        {
            "address_key": f"UA68040390010084208|острозького|{house}",
            "settlement_id": "UA68040390010084208",
            "settlement": "м. Старокостянтинів",
            "canonical_street": "вул. Острозького",
            "aliases": [],
            "house_key": house,
            "subqueues": ["1.1"],
        }
        for house in ("1", "2")
    ]
    atomic_write_json(
        data_dir / "subqueues" / "registry.json",
        {
            "schema_version": "1.0",
            "generated_at": f"{reference_version}T05:48:00+02:00",
            "reference_version": reference_version,
            "status": "ok",
            "items": items,
        },
    )


def test_day0_bootstrap_creates_waiting_stats_and_ok_status(tmp_path: Path) -> None:
    cfg = load_config(ROOT / "config.yaml")
    clock = FixedClock(datetime(2026, 12, 1, 0, 3, tzinfo=KYIV_TZ))
    run_rollover(tmp_path, cfg, clock=clock)

    daily = read_json(tmp_path / "stats" / "daily.json")
    weekly = read_json(tmp_path / "stats" / "weekly.json")
    stats_status = read_json(tmp_path / "status" / "stats.json")
    manifest = read_json(tmp_path / "manifest.json")

    assert daily is not None and daily["status"] == "waiting" and daily["is_final"] is False
    assert weekly is not None and weekly["status"] == "waiting"
    assert stats_status is not None and stats_status["status"] == "ok"
    assert manifest is not None
    assert "stats/daily" in manifest["datasets"]
    assert "stats/weekly" in manifest["datasets"]
    _validate("stats-daily.schema.json", daily)
    _validate("stats-weekly.schema.json", weekly)
    _validate("status.schema.json", stats_status)
    _validate("manifest.schema.json", manifest)


def test_golden_sunday_to_monday_rollover_finalizes_daily_and_weekly(tmp_path: Path) -> None:
    cfg = load_config(ROOT / "config.yaml")
    # Seed Mon..Sat raw archives (2026-11-30 .. 2026-12-05, ISO week 2026-W49)
    mon = date(2026, 11, 30)
    for offset in range(6):
        d = mon + timedelta(days=offset)
        houses = ["10", "12"] if offset == 0 else (["10"] if offset == 2 else [])
        evs = (
            [_sample_event(f"em-{offset}", "emergency", d, "08:00", "10:00", houses)]
            if houses
            else []
        )
        _seed_raw_day(
            tmp_path,
            d,
            em_events=evs,
            gpv_status="initial",
            gpv_11_grid=("00" + "1" * 46) if offset == 0 else ALL_LIGHT_GRID_48,
        )

    # Seed Sunday 2026-12-06 as active showcase today slices prior to Monday 00:03 rollover.
    sunday = date(2026, 12, 6)
    sun_t = datetime(2026, 12, 6, 22, 0, tzinfo=KYIV_TZ)
    sun_em = build_empty_address_slice(
        "emergency",
        "today",
        target_date=sunday,
        horizon=None,
        generated_at=sun_t,
        source_url=cfg.sources.shutdown_page,
        status="ok",
    )
    sun_em["events"] = [
        _sample_event("em-sun", "emergency", sunday, "14:00", "17:00", ["10", "20"])
    ]
    atomic_write_json(tmp_path / "emergency" / "today.json", sun_em)
    atomic_write_json(
        tmp_path / "emergency" / "tomorrow.json",
        build_empty_address_slice(
            "emergency",
            "tomorrow",
            target_date=date(2026, 12, 7),
            horizon=None,
            generated_at=sun_t,
            source_url=cfg.sources.shutdown_page,
            status="ok",
        ),
    )
    atomic_write_json(
        tmp_path / "planned" / "today.json",
        build_empty_address_slice(
            "planned",
            "today",
            target_date=sunday,
            horizon=None,
            generated_at=sun_t,
            source_url=cfg.sources.shutdown_page,
            status="ok",
        ),
    )
    atomic_write_json(
        tmp_path / "planned" / "tomorrow.json",
        build_empty_address_slice(
            "planned",
            "tomorrow",
            target_date=date(2026, 12, 7),
            horizon=None,
            generated_at=sun_t,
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
            horizon=(date(2026, 12, 8), date(2026, 12, 13)),
            generated_at=sun_t,
            source_url=cfg.sources.shutdown_page,
            status="waiting",
        ),
    )
    sun_gpv = build_empty_gpv_slice(
        "today",
        target_date=sunday,
        generated_at=sun_t,
        source_url=cfg.sources.gpv_page,
        status="initial",
    )
    sun_gpv["revision"] = 1
    atomic_write_json(tmp_path / "gpv" / "today.json", sun_gpv)
    atomic_write_json(
        tmp_path / "gpv" / "tomorrow.json",
        build_empty_gpv_slice(
            "tomorrow",
            target_date=date(2026, 12, 7),
            generated_at=sun_t,
            source_url=cfg.sources.gpv_page,
            status="waiting",
        ),
    )

    monday_clock = FixedClock(datetime(2026, 12, 7, 0, 3, tzinfo=KYIV_TZ))
    res = run_rollover(tmp_path, cfg, clock=monday_clock)
    assert res.rolled_over is True

    daily_arch = read_json(tmp_path / "archive" / "stats" / "2026-12-06.json")
    daily_show = read_json(tmp_path / "stats" / "daily.json")
    weekly_arch = read_json(tmp_path / "archive" / "stats" / "weekly" / "2026-W49.json")
    weekly_show = read_json(tmp_path / "stats" / "weekly.json")
    stats_status = read_json(tmp_path / "status" / "stats.json")
    manifest = read_json(tmp_path / "manifest.json")

    assert daily_arch is not None and daily_show is not None
    assert daily_show["date"] == "2026-12-06"
    assert daily_show["is_final"] is True
    assert daily_show["emergency"]["total_house_hours"] == 6.0

    assert weekly_arch is not None and weekly_show is not None
    assert weekly_show["iso_week"] == "2026-W49"
    assert weekly_show["period"]["covered_days"] == 7
    # Houses across Mon..Sun: {10, 12, 20} -> unique_houses_week == 3
    assert weekly_show["emergency"]["unique_houses_week"] == 3
    assert weekly_show["emergency"]["house_outage_occurrences"] == 5
    # Mon: 2*2=4h, Wed: 1*2=2h, Sun: 2*3=6h -> total 12.0h
    assert weekly_show["emergency"]["total_house_hours"] == 12.0
    assert weekly_show["gpv"]["total_hours_by_subqueue"]["1.1"] == 1.0

    assert stats_status is not None and stats_status["status"] == "ok"
    assert manifest is not None
    assert manifest["datasets"]["stats/daily"]["sha256"] == canonical_sha256(daily_show)
    assert manifest["datasets"]["stats/weekly"]["sha256"] == canonical_sha256(weekly_show)

    _validate("stats-daily.schema.json", daily_show)
    _validate("stats-weekly.schema.json", weekly_show)
    _validate("status.schema.json", stats_status)
    _validate("manifest.schema.json", manifest)


def test_self_healing_before_early_exit_does_not_re_rotate_slices(tmp_path: Path) -> None:
    cfg = load_config(ROOT / "config.yaml")
    d0 = date(2026, 12, 1)
    d1 = date(2026, 12, 2)
    run_rollover(tmp_path, cfg, clock=FixedClock(datetime(2026, 12, 1, 0, 3, tzinfo=KYIV_TZ)))
    run_rollover(tmp_path, cfg, clock=FixedClock(datetime(2026, 12, 2, 0, 3, tzinfo=KYIV_TZ)))

    em_before = (tmp_path / "emergency" / "today.json").read_bytes()
    # Simulate crash after advancing slices: remove archive/stats/2026-12-01.json & status/stats
    (tmp_path / "archive" / "stats" / f"{d0.isoformat()}.json").unlink()
    (tmp_path / "status" / "stats.json").unlink()

    healed = ensure_rollover(
        tmp_path, cfg, clock=FixedClock(datetime(2026, 12, 2, 6, 15, tzinfo=KYIV_TZ))
    )
    assert healed.rolled_over is False
    assert (tmp_path / "emergency" / "today.json").read_bytes() == em_before
    assert (tmp_path / "archive" / "stats" / f"{d0.isoformat()}.json").is_file()
    assert (tmp_path / "status" / "stats.json").is_file()
    daily_show = read_json(tmp_path / "stats" / "daily.json")
    assert daily_show is not None and daily_show["date"] == d0.isoformat()
    assert daily_show["is_final"] is True
    assert d1.isoformat() != d0.isoformat()


def test_missing_and_corrupt_raw_archives_status_and_preservation(tmp_path: Path) -> None:
    cfg = load_config(ROOT / "config.yaml")
    d0 = date(2026, 12, 1)
    d1 = date(2026, 12, 2)
    run_rollover(tmp_path, cfg, clock=FixedClock(datetime(2026, 12, 1, 0, 3, tzinfo=KYIV_TZ)))
    run_rollover(tmp_path, cfg, clock=FixedClock(datetime(2026, 12, 2, 0, 3, tzinfo=KYIV_TZ)))

    # Missing raw emergency archive for D-1 -> daily.json stays "ok", status="attention"
    (tmp_path / "archive" / "emergency" / f"{d0.isoformat()}.json").unlink()
    (tmp_path / "archive" / "stats" / f"{d0.isoformat()}.json").unlink()
    run_rollover(tmp_path, cfg, clock=FixedClock(datetime(2026, 12, 2, 1, 0, tzinfo=KYIV_TZ)))

    daily_missing = read_json(tmp_path / "stats" / "daily.json")
    stats_status = read_json(tmp_path / "status" / "stats.json")
    assert daily_missing is not None
    assert daily_missing["status"] == "ok"
    assert daily_missing["emergency"]["data_available"] is False
    assert daily_missing["emergency"]["coverage"] == "missing"
    assert stats_status is not None and stats_status["status"] == "attention"

    # Corrupt raw archive for D-1 on next rollover -> preserves valid daily.json, status="error"
    prev_daily_bytes = (tmp_path / "stats" / "daily.json").read_bytes()
    (tmp_path / "archive" / "emergency" / f"{d1.isoformat()}.json").parent.mkdir(
        parents=True, exist_ok=True
    )
    (tmp_path / "archive" / "emergency" / f"{d1.isoformat()}.json").write_text(
        "{corrupt json", encoding="utf-8"
    )
    # _advance_address_dataset does not overwrite existing archive files, so corrupt file persists
    run_rollover(tmp_path, cfg, clock=FixedClock(datetime(2026, 12, 3, 0, 3, tzinfo=KYIV_TZ)))

    assert (tmp_path / "stats" / "daily.json").read_bytes() == prev_daily_bytes
    err_status = read_json(tmp_path / "status" / "stats.json")
    assert err_status is not None and err_status["status"] == "error"


def test_stats_retention_and_frozen_week_protection(tmp_path: Path) -> None:
    cfg = load_config(ROOT / "config.yaml")
    ref_date = date(2026, 12, 10)
    now = datetime(2026, 12, 10, 0, 3, tzinfo=KYIV_TZ)

    # Week 2026-W44 (Monday 2026-10-26) is > 30 days older than 2026-12-10 -> frozen.
    old_mon = date(2026, 10, 26)
    _seed_raw_day(
        tmp_path,
        old_mon,
        em_events=[_sample_event("old-1", "emergency", old_mon, "08:00", "10:00", ["1"])],
    )
    changed, corrupt = finalize_weekly_stats(
        tmp_path,
        2026,
        44,
        config=cfg,
        now=now,
        tz=KYIV_TZ,
        write_showcase_weekly=False,
        reference_date=ref_date,
    )
    assert changed is True and corrupt is False
    frozen_path = tmp_path / "archive" / "stats" / "weekly" / "2026-W44.json"
    frozen_payload = read_json(frozen_path)
    assert frozen_payload is not None and frozen_payload["period"]["recompute_frozen"] is True

    # Even if raw archive for old_mon disappears later, frozen week archive is NOT overwritten.
    (tmp_path / "archive" / "emergency" / f"{old_mon.isoformat()}.json").unlink()
    before_bytes = frozen_path.read_bytes()
    changed2, corrupt2 = finalize_weekly_stats(
        tmp_path,
        2026,
        44,
        config=cfg,
        now=now,
        tz=KYIV_TZ,
        write_showcase_weekly=False,
        reference_date=ref_date,
    )
    assert changed2 is False and corrupt2 is False
    assert frozen_path.read_bytes() == before_bytes

    # Plant expired stats daily (> 30d) and weekly (> 12w) archives and run rollover pruning.
    run_rollover(tmp_path, cfg, clock=FixedClock(datetime(2026, 12, 9, 0, 3, tzinfo=KYIV_TZ)))
    expired_daily = tmp_path / "archive" / "stats" / "2026-10-01.json"
    keep_daily = tmp_path / "archive" / "stats" / "2026-11-25.json"
    expired_daily.parent.mkdir(parents=True, exist_ok=True)
    expired_daily.write_text("{}", encoding="utf-8")
    keep_daily.write_text("{}", encoding="utf-8")

    expired_weekly = tmp_path / "archive" / "stats" / "weekly" / "2026-W30.json"
    expired_weekly.parent.mkdir(parents=True, exist_ok=True)
    expired_weekly.write_text("{}", encoding="utf-8")

    res = run_rollover(tmp_path, cfg, clock=FixedClock(now))
    assert "archive/stats/2026-10-01.json" in res.pruned
    assert "archive/stats/weekly/2026-W30.json" in res.pruned
    assert not expired_daily.exists()
    assert not expired_weekly.exists()
    assert keep_daily.exists()
    assert frozen_path.exists()


def test_wave2_historical_subqueues_snapshot_selection_and_telemetry(tmp_path: Path) -> None:
    import gzip

    cfg = load_config(ROOT / "config.yaml")
    ref_dir = tmp_path / "reference"
    ref_dir.mkdir(parents=True, exist_ok=True)
    (ref_dir / "community-profile.json").write_text(
        (ROOT / "data" / "reference" / "community-profile.json").read_text(encoding="utf-8"),
        encoding="utf-8",
    )

    # Create two historical subqueue snapshots (2026-12-01 with 2 houses, 2026-12-05 with 3 houses)
    sub_arch = tmp_path / "archive" / "subqueues"
    sub_arch.mkdir(parents=True, exist_ok=True)
    base_items = [
        {
            "address_key": "UA68040390010018125|шевченка|1",
            "settlement_id": "UA68040390010018125",
            "settlement": "м. Старокостянтинів",
            "canonical_street": "Шевченка",
            "aliases": [],
            "house_key": "1",
            "subqueues": ["1.1"],
        },
        {
            "address_key": "UA68040390010018125|шевченка|2",
            "settlement_id": "UA68040390010018125",
            "settlement": "м. Старокостянтинів",
            "canonical_street": "Шевченка",
            "aliases": [],
            "house_key": "2",
            "subqueues": ["1.1"],
        },
    ]
    snap_dec01 = {"schema_version": "1.0", "reference_version": "2026-12-01", "items": base_items}
    snap_dec05 = {
        "schema_version": "1.0",
        "reference_version": "2026-12-05",
        "items": [
            *base_items,
            {
                "address_key": "UA68040390010018125|шевченка|3",
                "settlement_id": "UA68040390010018125",
                "settlement": "м. Старокостянтинів",
                "canonical_street": "Шевченка",
                "aliases": [],
                "house_key": "3",
                "subqueues": ["1.1"],
            },
        ],
    }
    (sub_arch / "2026-12-01_aaaa1111.json.gz").write_bytes(
        gzip.compress(json.dumps(snap_dec01).encode("utf-8"))
    )
    (sub_arch / "2026-12-05_bbbb2222.json.gz").write_bytes(
        gzip.compress(json.dumps(snap_dec05).encode("utf-8"))
    )

    tel_dir = tmp_path / "operational" / "telemetry"
    tel_dir.mkdir(parents=True, exist_ok=True)
    (tel_dir / "2026-12-03.jsonl").write_text(
        json.dumps({"contour": "emergency", "source_state": "http_error", "status": "error"})
        + "\n",
        encoding="utf-8",
    )

    d3 = date(2026, 12, 3)
    _seed_raw_day(
        tmp_path,
        d3,
        em_events=[_sample_event("e1", "emergency", d3, "08:00", "10:00", ["1"])],
    )
    now = datetime(2026, 12, 4, 0, 3, tzinfo=KYIV_TZ)
    changed, missing_raw, corrupt = finalize_daily_stats(
        tmp_path, d3, config=cfg, now=now, tz=KYIV_TZ, write_showcase_daily=True
    )
    assert changed is True and missing_raw is False and corrupt is False

    daily = read_json(tmp_path / "stats" / "daily.json")
    assert daily is not None
    _validate("stats-daily.schema.json", daily)
    assert daily["gpv"]["registry_reference_version"] == "2026-12-01"
    assert daily["combined"]["total_registry_houses"] == 2
    assert daily["emergency"]["coverage"] == "partial"
    assert daily["emergency"]["telemetry_issues_count"] == 1


def test_stats_gate_blocks_write_and_marks_error(tmp_path: Path, monkeypatch: Any) -> None:
    from src.core import stats_pipeline

    cfg = load_config(ROOT / "config.yaml")
    ref_dir = tmp_path / "reference"
    ref_dir.mkdir(parents=True, exist_ok=True)
    (ref_dir / "community-profile.json").write_text(
        (ROOT / "data" / "reference" / "community-profile.json").read_text(encoding="utf-8"),
        encoding="utf-8",
    )
    d_day = date(2026, 12, 19)
    _seed_raw_day(
        tmp_path,
        d_day,
        em_events=[_sample_event("g1", "emergency", d_day, "08:00", "10:00", ["1"])],
    )
    monkeypatch.setattr(
        stats_pipeline,
        "validate_daily_stats",
        lambda _payload: ["combined: affected_houses 3 > total_registry_houses 2"],
    )
    now = datetime(2026, 12, 20, 0, 3, tzinfo=KYIV_TZ)
    changed = stats_pipeline._sync_stats_for_date(
        tmp_path,
        date(2026, 12, 20),
        config=cfg,
        now=now,
        tz=KYIV_TZ,
        finalized_days=[d_day],
    )
    assert changed is False
    assert not (tmp_path / "archive" / "stats" / f"{d_day.isoformat()}.json").exists()
    assert not (tmp_path / "stats" / "daily.json").exists()
    st = read_json(tmp_path / "status" / "stats.json")
    assert st is not None
    assert st["status"] == "error"
    assert "Stats validation gate failed" in st["last_error"]
    assert st["details"]["gate_violations"] == [
        f"{d_day.isoformat()}: combined: affected_houses 3 > total_registry_houses 2"
    ]


def test_corrupt_day_in_weekly_builds_partial_when_new_and_preserves_when_existing(
    tmp_path: Path,
) -> None:
    cfg = load_config(ROOT / "config.yaml")
    d_mon = date(2026, 12, 14)
    d_tue = date(2026, 12, 15)
    _seed_raw_day(
        tmp_path,
        d_mon,
        em_events=[_sample_event("w1", "emergency", d_mon, "08:00", "10:00", ["1"])],
    )
    em_tue = tmp_path / "archive" / "emergency" / f"{d_tue.isoformat()}.json"
    em_tue.parent.mkdir(parents=True, exist_ok=True)
    em_tue.write_text("{bad json", encoding="utf-8")
    now = datetime(2026, 12, 21, 0, 3, tzinfo=KYIV_TZ)
    changed, corrupt = finalize_weekly_stats(
        tmp_path,
        2026,
        51,
        config=cfg,
        now=now,
        tz=KYIV_TZ,
        write_showcase_weekly=False,
        reference_date=date(2026, 12, 21),
    )
    assert changed is True and corrupt is True
    week_path = tmp_path / "archive" / "stats" / "weekly" / "2026-W51.json"
    weekly = read_json(week_path)
    assert weekly is not None
    assert d_tue.isoformat() in weekly["period"]["missing_days"]
    assert weekly["emergency"]["coverage"] == "partial"

    # Second run with existing weekly archive must NOT overwrite it.
    before_bytes = week_path.read_bytes()
    changed2, corrupt2 = finalize_weekly_stats(
        tmp_path,
        2026,
        51,
        config=cfg,
        now=now,
        tz=KYIV_TZ,
        write_showcase_weekly=False,
        reference_date=date(2026, 12, 21),
    )
    assert changed2 is False and corrupt2 is True
    assert week_path.read_bytes() == before_bytes


def test_missing_community_profile_sets_attention_and_run_cache_reads_once(
    tmp_path: Path, monkeypatch: Any
) -> None:
    from src.core import stats_pipeline

    cfg = load_config(ROOT / "config.yaml")
    d_day = date(2026, 12, 19)
    _seed_raw_day(
        tmp_path,
        d_day,
        em_events=[_sample_event("c1", "emergency", d_day, "08:00", "10:00", ["1"])],
    )
    atomic_write_json(
        tmp_path / "subqueues" / "registry.json",
        {
            "schema_version": "1.0",
            "reference_version": "2026-12-18",
            "items": [
                {
                    "address_key": "UA68040390010084208|острозького|1",
                    "settlement_id": "UA68040390010084208",
                    "settlement": "м. Старокостянтинів",
                    "canonical_street": "Острозького",
                    "aliases": [],
                    "house_key": "1",
                    "subqueues": ["1.1"],
                }
            ],
        },
    )
    orig_read = stats_pipeline._read_archive_safe
    read_calls: list[Path] = []

    def _counting_read(path: Path) -> tuple[Any, bool]:
        read_calls.append(path)
        return orig_read(path)

    monkeypatch.setattr(stats_pipeline, "_read_archive_safe", _counting_read)

    now = datetime(2026, 12, 20, 0, 3, tzinfo=KYIV_TZ)
    stats_pipeline._sync_stats_for_date(
        tmp_path,
        date(2026, 12, 20),
        config=cfg,
        now=now,
        tz=KYIV_TZ,
        finalized_days=[d_day],
    )
    # Each (day, dataset) path must be read at most once per _sync_stats_for_date.
    assert len(read_calls) == len(set(read_calls))

    st = read_json(tmp_path / "status" / "stats.json")
    assert st is not None
    assert st["status"] == "attention"
    assert any("community-profile.json" in w for w in st["details"]["warnings"])


def test_monthly_rollover_freeze_ready_manifest_and_retention(tmp_path: Path) -> None:
    from src.core.stats_pipeline import _stats_ready, finalize_monthly_stats
    from src.core.storage import refresh_manifest

    cfg = load_config(ROOT / "config.yaml")
    assert cfg.retention.archive_days == 35
    assert cfg.retention.stats_days == 35
    assert cfg.retention.subqueues_archive_days == 35
    assert cfg.retention.stats_monthly_months == 14
    assert cfg.retention.monthly_completion_grace_days == 7

    # Before a completed calendar month has raw data, stats/monthly.json must not appear.
    run_rollover(tmp_path, cfg, clock=FixedClock(datetime(2026, 12, 15, 0, 3, tzinfo=KYIV_TZ)))
    assert not (tmp_path / "stats" / "monthly.json").exists()

    # Seed Dec 2026 raw archives (1st and 15th) and run rollover on 2027-01-01.
    _seed_raw_day(
        tmp_path,
        date(2026, 12, 1),
        em_events=[_sample_event("m1", "emergency", date(2026, 12, 1), "08:00", "10:00", ["1"])],
    )
    _seed_raw_day(
        tmp_path,
        date(2026, 12, 15),
        em_events=[_sample_event("m2", "emergency", date(2026, 12, 15), "08:00", "11:00", ["1"])],
    )

    m_dir = tmp_path / "archive" / "stats" / "monthly"
    m_dir.mkdir(parents=True, exist_ok=True)

    # _stats_ready must return False while Dec 2026 monthly archive is missing
    # (the draft has not been built yet; the grace deadline is 2027-01-08).
    assert _stats_ready(tmp_path, date(2027, 1, 1), cfg) is False

    # Plant old monthly archives (14th month kept, 15th month pruned).
    keep_m = {
        "schema_version": "1.0",
        "generated_at": "2025-12-01T00:03:00+02:00",
        "status": "ok",
    }
    atomic_write_json(m_dir / "2025-11.json", keep_m)
    atomic_write_json(m_dir / "2025-09.json", keep_m)

    res = run_rollover(tmp_path, cfg, clock=FixedClock(datetime(2027, 1, 1, 0, 3, tzinfo=KYIV_TZ)))
    assert "archive/stats/monthly/2025-09.json" in res.pruned
    assert (m_dir / "2025-11.json").exists()
    assert not (m_dir / "2025-09.json").exists()

    monthly_arch_path = m_dir / "2026-12.json"
    monthly_show_path = tmp_path / "stats" / "monthly.json"
    assert monthly_arch_path.exists()
    # Partial month (Dec 1 + catch-up Dec 15..31 = 18/31): draft archive only,
    # waiting, unfrozen, no showcase within the 7-day grace window.
    monthly_payload = read_json(monthly_arch_path)
    assert monthly_payload is not None
    _validate("stats-monthly.schema.json", monthly_payload)
    assert monthly_payload["month"] == "2026-12"
    assert monthly_payload["period"]["covered_days"] == 18
    assert monthly_payload["period"]["recompute_frozen"] is False
    assert monthly_payload["status"] == "waiting"
    assert monthly_payload["revision"] == 1
    assert not monthly_show_path.exists()
    assert _stats_ready(tmp_path, date(2027, 1, 1), cfg) is True

    stats_status = read_json(tmp_path / "status" / "stats.json")
    assert stats_status is not None and stats_status["status"] == "ok"
    assert "digest_readiness" not in stats_status["details"]
    assert stats_status["details"]["monthly_digest"] == {
        "period": "2026-12",
        "covered_days": 18,
        "expected_days": 31,
        "ready": False,
        "frozen": False,
        "revision": 1,
    }

    manifest = read_json(tmp_path / "manifest.json")
    assert manifest is not None
    assert manifest["data_contract"] == {"major": 1, "minor": 2}
    assert manifest["datasets"]["stats/monthly/2026-12"]["sha256"] == canonical_sha256(
        monthly_payload
    )
    assert "stats/monthly" not in manifest["datasets"]
    assert "stats/monthly/2025-11" in manifest["datasets"]
    assert "stats/monthly/2025-09" not in manifest["datasets"]
    assert any(k.startswith("stats/weekly/2026-W") for k in manifest["datasets"])

    # A timestamp-only rebuild of the draft neither rewrites it nor bumps revision.
    draft_bytes = monthly_arch_path.read_bytes()
    changed_ts, corrupt_ts = finalize_monthly_stats(
        tmp_path,
        2026,
        12,
        config=cfg,
        now=datetime(2027, 1, 1, 6, 0, tzinfo=KYIV_TZ),
        tz=KYIV_TZ,
        write_showcase_monthly=True,
        reference_date=date(2027, 1, 1),
    )
    assert changed_ts is False and corrupt_ts is False
    assert monthly_arch_path.read_bytes() == draft_bytes
    timestamp_only = read_json(monthly_arch_path)
    assert timestamp_only is not None and timestamp_only["revision"] == 1

    # Adding a missing Dec 2026 day triggers recompute and bumps the draft revision.
    _seed_raw_day(
        tmp_path,
        date(2026, 12, 3),
        em_events=[_sample_event("m3", "emergency", date(2026, 12, 3), "08:00", "09:00", ["1"])],
    )
    assert _stats_ready(tmp_path, date(2027, 1, 2), cfg) is False
    run_rollover(tmp_path, cfg, clock=FixedClock(datetime(2027, 1, 2, 0, 3, tzinfo=KYIV_TZ)))
    rebuilt = read_json(monthly_arch_path)
    assert rebuilt is not None
    assert rebuilt["period"]["covered_days"] == 19
    assert rebuilt["period"]["recompute_frozen"] is False
    assert rebuilt["revision"] == 2
    assert not monthly_show_path.exists()

    # On the grace deadline (2027-01-08) the still-incomplete draft is frozen as
    # waiting without a showcase; frozen archives are never rewritten afterwards.
    assert _stats_ready(tmp_path, date(2027, 1, 8), cfg) is False
    run_rollover(tmp_path, cfg, clock=FixedClock(datetime(2027, 1, 8, 0, 3, tzinfo=KYIV_TZ)))
    frozen = read_json(monthly_arch_path)
    assert frozen is not None
    assert frozen["period"]["recompute_frozen"] is True
    assert frozen["status"] == "waiting"
    assert frozen["revision"] == 3
    assert not monthly_show_path.exists()
    assert _stats_ready(tmp_path, date(2027, 1, 8), cfg) is True
    # Retention on the deadline no longer protects December raw archives.
    assert not (tmp_path / "archive" / "emergency" / "2026-12-01.json").exists()

    # Frozen monthly archive must NOT be overwritten even if raw archives disappear.
    frozen_bytes = monthly_arch_path.read_bytes()
    (tmp_path / "archive" / "emergency" / "2026-12-15.json").unlink()
    changed_frozen, corrupt_frozen = finalize_monthly_stats(
        tmp_path,
        2026,
        12,
        config=cfg,
        now=datetime(2027, 1, 9, 0, 3, tzinfo=KYIV_TZ),
        tz=KYIV_TZ,
        write_showcase_monthly=True,
        reference_date=date(2027, 1, 9),
    )
    assert changed_frozen is False and corrupt_frozen is False
    assert monthly_arch_path.read_bytes() == frozen_bytes
    run_rollover(tmp_path, cfg, clock=FixedClock(datetime(2027, 1, 9, 0, 3, tzinfo=KYIV_TZ)))
    assert monthly_arch_path.read_bytes() == frozen_bytes

    # Manual refresh after removing an archive removes it from manifest.
    (m_dir / "2025-11.json").unlink()
    refreshed = refresh_manifest(tmp_path, datetime(2027, 1, 9, 0, 5, tzinfo=KYIV_TZ))
    assert "stats/monthly/2025-11" not in refreshed["datasets"]


def test_monthly_bootstrap_tail_past_retention_is_not_created(tmp_path: Path) -> None:
    from src.core.stats_pipeline import _stats_ready

    cfg = load_config(ROOT / "config.yaml")
    # Seed only the tail day 2026-11-30 (like initial launch in live data branch).
    _seed_raw_day(
        tmp_path,
        date(2026, 11, 30),
        em_events=[_sample_event("t1", "emergency", date(2026, 11, 30), "08:00", "10:00", ["1"])],
    )
    # On 2026-12-22, 2026-11-01 < 2026-12-22 - 35d (2026-11-17) and only 1/30 days exist.
    run_rollover(tmp_path, cfg, clock=FixedClock(datetime(2026, 12, 22, 0, 3, tzinfo=KYIV_TZ)))

    assert not (tmp_path / "archive" / "stats" / "monthly" / "2026-11.json").exists()
    assert not (tmp_path / "stats" / "monthly.json").exists()
    manifest = read_json(tmp_path / "manifest.json")
    assert manifest is not None
    assert "stats/monthly" not in manifest["datasets"]
    assert "stats/monthly/2026-11" not in manifest["datasets"]
    assert _stats_ready(tmp_path, date(2026, 12, 22), cfg) is True


def test_status_digest_readiness_absent_archives_are_null_objects(tmp_path: Path) -> None:
    cfg = load_config(ROOT / "config.yaml")
    run_rollover(tmp_path, cfg, clock=FixedClock(datetime(2026, 12, 1, 0, 3, tzinfo=KYIV_TZ)))

    st = read_json(tmp_path / "status" / "stats.json")
    assert st is not None
    details = st["details"]
    assert "digest_readiness" not in details
    assert details["weekly_digest"] == {
        "period": "2026-W48",
        "covered_days": None,
        "expected_days": None,
        "ready": False,
        "frozen": None,
        "revision": None,
    }
    assert details["monthly_digest"] == {
        "period": "2026-11",
        "covered_days": None,
        "expected_days": None,
        "ready": False,
        "frozen": None,
        "revision": None,
    }
    _validate("status.schema.json", st)


def test_status_digest_readiness_full_month_showcase_and_revision(tmp_path: Path) -> None:
    cfg = load_config(ROOT / "config.yaml")
    (tmp_path / "reference").mkdir(parents=True, exist_ok=True)
    (tmp_path / "reference" / "community-profile.json").write_text(
        (ROOT / "data" / "reference" / "community-profile.json").read_text(encoding="utf-8"),
        encoding="utf-8",
    )
    _seed_subqueues_registry(tmp_path, "2026-12-01")
    for day_num in range(1, 32):
        d = date(2026, 12, day_num)
        events = (
            [_sample_event("full-em", "emergency", d, "08:00", "10:00", ["1"])]
            if day_num == 10
            else []
        )
        _seed_raw_day(tmp_path, d, em_events=events)

    run_rollover(tmp_path, cfg, clock=FixedClock(datetime(2027, 1, 1, 0, 3, tzinfo=KYIV_TZ)))

    monthly_path = tmp_path / "archive" / "stats" / "monthly" / "2026-12.json"
    weekly_path = tmp_path / "archive" / "stats" / "weekly" / "2026-W52.json"
    monthly_arch = read_json(monthly_path)
    monthly_show = read_json(tmp_path / "stats" / "monthly.json")
    assert monthly_arch is not None and monthly_show is not None
    _validate("stats-monthly.schema.json", monthly_arch)
    assert monthly_arch["status"] == "ok"
    assert monthly_arch["period"]["covered_days"] == 31
    assert monthly_arch["period"]["expected_days"] == 31
    assert monthly_arch["period"]["recompute_frozen"] is True
    assert monthly_arch["revision"] == 1
    assert monthly_show["month"] == "2026-12"
    assert canonical_sha256(monthly_show) == canonical_sha256(monthly_arch)

    weekly_show = read_json(tmp_path / "stats" / "weekly.json")
    assert weekly_show is not None
    _validate("stats-weekly.schema.json", weekly_show)
    assert weekly_show["iso_week"] == "2026-W52"
    assert weekly_show["status"] == "ok"
    assert weekly_show["period"]["covered_days"] == 7
    assert weekly_show["period"]["recompute_frozen"] is False
    assert weekly_show["revision"] == 1

    st = read_json(tmp_path / "status" / "stats.json")
    assert st is not None and st["status"] == "ok"
    _validate("status.schema.json", st)
    details = st["details"]
    assert "digest_readiness" not in details
    assert set(details["weekly_digest"]) == {
        "period",
        "covered_days",
        "expected_days",
        "ready",
        "frozen",
        "revision",
    }
    assert details["weekly_digest"] == {
        "period": "2026-W52",
        "covered_days": 7,
        "expected_days": 7,
        "ready": True,
        "frozen": False,
        "revision": 1,
    }
    assert details["monthly_digest"] == {
        "period": "2026-12",
        "covered_days": 31,
        "expected_days": 31,
        "ready": True,
        "frozen": True,
        "revision": 1,
    }

    manifest = read_json(tmp_path / "manifest.json")
    assert manifest is not None
    assert manifest["datasets"]["stats/monthly"]["sha256"] == canonical_sha256(monthly_arch)
    assert manifest["datasets"]["stats/monthly/2026-12"]["sha256"] == canonical_sha256(monthly_arch)
    assert manifest["datasets"]["stats/weekly"]["sha256"] == canonical_sha256(weekly_show)
    assert manifest["datasets"]["stats/weekly/2026-W52"]["sha256"] == canonical_sha256(weekly_show)

    # Next rollover: timestamp-only rebuild keeps frozen month and stable week untouched.
    monthly_bytes = monthly_path.read_bytes()
    weekly_bytes = weekly_path.read_bytes()
    run_rollover(tmp_path, cfg, clock=FixedClock(datetime(2027, 1, 2, 0, 3, tzinfo=KYIV_TZ)))
    assert monthly_path.read_bytes() == monthly_bytes
    assert weekly_path.read_bytes() == weekly_bytes
    st2 = read_json(tmp_path / "status" / "stats.json")
    assert st2 is not None
    assert st2["details"]["weekly_digest"]["revision"] == 1
    assert st2["details"]["monthly_digest"]["revision"] == 1


def test_monthly_draft_grace_bootstrap_tail_and_time_based_protection(tmp_path: Path) -> None:
    from src.core.rollover import prune_retention, prune_subqueues_history
    from src.core.stats_pipeline import _stats_ready

    cfg = load_config(ROOT / "config.yaml")
    _seed_raw_day(
        tmp_path,
        date(2026, 12, 1),
        em_events=[_sample_event("p1", "emergency", date(2026, 12, 1), "08:00", "10:00", ["1"])],
    )
    _seed_raw_day(
        tmp_path,
        date(2026, 12, 15),
        em_events=[_sample_event("p2", "emergency", date(2026, 12, 15), "08:00", "10:00", ["1"])],
    )
    tel = tmp_path / "operational" / "telemetry" / "2026-12-01.jsonl"
    tel.parent.mkdir(parents=True, exist_ok=True)
    tel.write_text('{"contour":"emergency","source_state":"ok","status":"ok"}\n', encoding="utf-8")
    sq_arch = tmp_path / "archive" / "subqueues"
    sq_arch.mkdir(parents=True, exist_ok=True)
    for name in (
        "2026-11-20_aaaa1111.json.gz",
        "2026-12-03_bbbb2222.json.gz",
        "2026-12-20_cccc3333.json.gz",
        "2027-01-05_dddd4444.json.gz",
    ):
        (sq_arch / name).write_bytes(b"gz")

    # Before the deadline (Jan 8) the previous month is protected by time even
    # though no monthly draft archive exists yet.
    assert not (tmp_path / "archive" / "stats" / "monthly" / "2026-12.json").exists()
    now_before = datetime(2027, 1, 7, 0, 3, tzinfo=KYIV_TZ)
    pruned_before = prune_retention(
        tmp_path,
        date(2027, 1, 7),
        archive_days=35,
        operational_days=10,
        stats_monthly_months=14,
    )
    assert (tmp_path / "archive" / "emergency" / "2026-12-01.json").is_file()
    assert tel.is_file()
    assert "archive/emergency/2026-12-01.json" not in pruned_before
    assert "operational/telemetry/2026-12-01.jsonl" not in pruned_before

    _, pruned_sq_before = prune_subqueues_history(
        tmp_path,
        date(2027, 1, 7),
        archive_days=35,
        now=now_before,
        protect_unfrozen_prev_month=True,
    )
    assert pruned_sq_before == []
    assert (sq_arch / "2026-11-20_aaaa1111.json.gz").is_file()
    assert (sq_arch / "2026-12-03_bbbb2222.json.gz").is_file()

    # After the deadline without an archive the protection ends and old data is pruned.
    now_after = datetime(2027, 1, 9, 0, 3, tzinfo=KYIV_TZ)
    pruned_after = prune_retention(
        tmp_path,
        date(2027, 1, 9),
        archive_days=35,
        operational_days=10,
        stats_monthly_months=14,
    )
    assert not (tmp_path / "archive" / "emergency" / "2026-12-01.json").exists()
    assert not tel.exists()
    assert "archive/emergency/2026-12-01.json" in pruned_after
    assert "operational/telemetry/2026-12-01.jsonl" in pruned_after

    _, pruned_sq_after = prune_subqueues_history(
        tmp_path,
        date(2027, 1, 9),
        archive_days=35,
        now=now_after,
        protect_unfrozen_prev_month=True,
    )
    assert "archive/subqueues/2026-11-20_aaaa1111.json.gz" in pruned_sq_after
    assert "archive/subqueues/2026-12-03_bbbb2222.json.gz" in pruned_sq_after
    assert (sq_arch / "2026-12-20_cccc3333.json.gz").is_file()

    # Bootstrap-tail guard: a partial month after the deadline creates no archive/showcase.
    run_rollover(tmp_path, cfg, clock=FixedClock(now_after))
    assert not (tmp_path / "archive" / "stats" / "monthly" / "2026-12.json").exists()
    assert not (tmp_path / "stats" / "monthly.json").exists()
    manifest = read_json(tmp_path / "manifest.json")
    assert manifest is not None
    assert "stats/monthly" not in manifest["datasets"]
    assert "stats/monthly/2026-12" not in manifest["datasets"]
    assert _stats_ready(tmp_path, date(2027, 1, 9), cfg) is True


def test_monthly_draft_revision_semantic_changes_and_frozen_immutability(tmp_path: Path) -> None:
    from src.core.stats_pipeline import finalize_monthly_stats

    cfg = load_config(ROOT / "config.yaml")
    d1, d2, d3, d4 = (date(2026, 12, n) for n in (1, 2, 3, 4))
    _seed_raw_day(
        tmp_path,
        d1,
        em_events=[_sample_event("r1", "emergency", d1, "08:00", "10:00", ["1"])],
    )
    _seed_raw_day(tmp_path, d2)

    arch_path = tmp_path / "archive" / "stats" / "monthly" / "2026-12.json"
    show_path = tmp_path / "stats" / "monthly.json"

    def _finalize(now: datetime, ref: date) -> tuple[bool, bool]:
        return finalize_monthly_stats(
            tmp_path,
            2026,
            12,
            config=cfg,
            now=now,
            tz=KYIV_TZ,
            write_showcase_monthly=True,
            reference_date=ref,
        )

    assert _finalize(datetime(2027, 1, 2, 0, 3, tzinfo=KYIV_TZ), date(2027, 1, 2)) == (True, False)
    payload = read_json(arch_path)
    assert payload is not None
    assert payload["status"] == "waiting"
    assert payload["period"]["covered_days"] == 2
    assert payload["period"]["recompute_frozen"] is False
    assert payload["revision"] == 1
    assert not show_path.exists()

    # Timestamp-only rebuild: no rewrite, no revision bump.
    first_bytes = arch_path.read_bytes()
    assert _finalize(datetime(2027, 1, 2, 6, 0, tzinfo=KYIV_TZ), date(2027, 1, 2)) == (
        False,
        False,
    )
    assert arch_path.read_bytes() == first_bytes
    after_ts = read_json(arch_path)
    assert after_ts is not None and after_ts["revision"] == 1

    # Semantic change while still a draft bumps the revision.
    _seed_raw_day(
        tmp_path,
        d3,
        em_events=[_sample_event("r3", "emergency", d3, "08:00", "09:00", ["1"])],
    )
    assert _finalize(datetime(2027, 1, 3, 0, 3, tzinfo=KYIV_TZ), date(2027, 1, 3)) == (True, False)
    payload3 = read_json(arch_path)
    assert payload3 is not None
    assert payload3["period"]["covered_days"] == 3
    assert payload3["period"]["recompute_frozen"] is False
    assert payload3["revision"] == 2
    assert not show_path.exists()

    # At the grace deadline the incomplete draft freezes as waiting (revision 3), no showcase.
    assert _finalize(datetime(2027, 1, 8, 0, 3, tzinfo=KYIV_TZ), date(2027, 1, 8)) == (True, False)
    payload4 = read_json(arch_path)
    assert payload4 is not None
    assert payload4["period"]["recompute_frozen"] is True
    assert payload4["status"] == "waiting"
    assert payload4["revision"] == 3
    assert not show_path.exists()
    frozen_bytes = arch_path.read_bytes()

    # Frozen archive is never rewritten, even when raw archives change.
    _seed_raw_day(
        tmp_path,
        d4,
        em_events=[_sample_event("r4", "emergency", d4, "08:00", "10:00", ["1"])],
    )
    assert _finalize(datetime(2027, 1, 9, 0, 3, tzinfo=KYIV_TZ), date(2027, 1, 9)) == (
        False,
        False,
    )
    assert arch_path.read_bytes() == frozen_bytes
    after_frozen = read_json(arch_path)
    assert after_frozen is not None and after_frozen["revision"] == 3


def test_weekly_archive_revision_semantic_changes_and_frozen_immutability(tmp_path: Path) -> None:
    from src.core.stats_pipeline import finalize_weekly_stats

    cfg = load_config(ROOT / "config.yaml")
    monday = date(2026, 11, 30)
    _seed_subqueues_registry(tmp_path, "2026-11-30")
    for offset in range(7):
        d = monday + timedelta(days=offset)
        events = (
            [_sample_event("w-em", "emergency", d, "08:00", "10:00", ["1"])] if offset == 1 else []
        )
        _seed_raw_day(tmp_path, d, em_events=events)

    arch_path = tmp_path / "archive" / "stats" / "weekly" / "2026-W49.json"
    show_path = tmp_path / "stats" / "weekly.json"

    def _finalize(now: datetime, ref: date) -> tuple[bool, bool]:
        return finalize_weekly_stats(
            tmp_path,
            2026,
            49,
            config=cfg,
            now=now,
            tz=KYIV_TZ,
            write_showcase_weekly=True,
            reference_date=ref,
        )

    assert _finalize(datetime(2026, 12, 7, 0, 3, tzinfo=KYIV_TZ), date(2026, 12, 7)) == (
        True,
        False,
    )
    payload = read_json(arch_path)
    assert payload is not None
    _validate("stats-weekly.schema.json", payload)
    assert payload["status"] == "ok"
    assert payload["period"]["covered_days"] == 7
    assert payload["period"]["recompute_frozen"] is False
    assert payload["revision"] == 1
    assert show_path.is_file()
    first_bytes = arch_path.read_bytes()
    show_bytes = show_path.read_bytes()

    # Timestamp-only rebuild: no archive rewrite, no revision bump, no showcase rewrite.
    assert _finalize(datetime(2026, 12, 7, 6, 0, tzinfo=KYIV_TZ), date(2026, 12, 7)) == (
        False,
        False,
    )
    assert arch_path.read_bytes() == first_bytes
    assert show_path.read_bytes() == show_bytes
    weekly_after_ts = read_json(arch_path)
    assert weekly_after_ts is not None and weekly_after_ts["revision"] == 1

    # Semantic change: revision increments and the archive is rewritten.
    tue = date(2026, 12, 1)
    _seed_raw_day(
        tmp_path,
        tue,
        em_events=[
            _sample_event("w-em", "emergency", tue, "08:00", "10:00", ["1"]),
            _sample_event("w-em2", "emergency", tue, "12:00", "13:00", ["2"]),
        ],
    )
    assert _finalize(datetime(2026, 12, 8, 0, 3, tzinfo=KYIV_TZ), date(2026, 12, 8)) == (
        True,
        False,
    )
    payload3 = read_json(arch_path)
    assert payload3 is not None
    assert payload3["revision"] == 2
    assert payload3["emergency"]["unique_houses_week"] == 2
    assert payload3["emergency"]["total_house_hours"] == 3.0
    weekly_after_change = read_json(show_path)
    assert weekly_after_change is not None and weekly_after_change["revision"] == 2

    # A freshly frozen old week is written once (revision 3), then never rewritten again.
    assert _finalize(datetime(2027, 2, 1, 0, 3, tzinfo=KYIV_TZ), date(2027, 2, 1)) == (
        True,
        False,
    )
    payload4 = read_json(arch_path)
    assert payload4 is not None
    assert payload4["period"]["recompute_frozen"] is True
    assert payload4["revision"] == 3
    frozen_bytes = arch_path.read_bytes()

    _seed_raw_day(
        tmp_path,
        tue,
        em_events=[_sample_event("w-em3", "emergency", tue, "08:00", "09:00", ["1"])],
    )
    assert _finalize(datetime(2027, 2, 2, 0, 3, tzinfo=KYIV_TZ), date(2027, 2, 2)) == (
        False,
        False,
    )
    assert arch_path.read_bytes() == frozen_bytes
    weekly_after_frozen = read_json(arch_path)
    assert weekly_after_frozen is not None and weekly_after_frozen["revision"] == 3


def test_manual_month_backfill_cli_archive_only_and_latest_showcase(
    tmp_path: Path, capsys: Any
) -> None:
    from src.runners.run_daily_rollover import main as rollover_main

    (tmp_path / "reference").mkdir(parents=True, exist_ok=True)
    (tmp_path / "reference" / "community-profile.json").write_text(
        (ROOT / "data" / "reference" / "community-profile.json").read_text(encoding="utf-8"),
        encoding="utf-8",
    )
    _seed_subqueues_registry(tmp_path, "2026-11-01")
    for month, month_days in ((11, 30), (12, 31)):
        for day_num in range(1, month_days + 1):
            d = date(2026, month, day_num)
            events = (
                [_sample_event(f"bf-{month}-{day_num}", "emergency", d, "08:00", "10:00", ["1"])]
                if day_num == 5
                else []
            )
            _seed_raw_day(tmp_path, d, em_events=events)

    def _run_month(month: str, target: str = "2027-01-10") -> tuple[int, dict[str, Any]]:
        code = rollover_main(
            [
                "--config",
                str(ROOT / "config.yaml"),
                "--data-dir",
                str(tmp_path),
                "--date",
                target,
                "--month",
                month,
            ]
        )
        output = capsys.readouterr().out.strip().splitlines()
        return code, json.loads(output[-1])

    nov_arch = tmp_path / "archive" / "stats" / "monthly" / "2026-11.json"
    dec_arch = tmp_path / "archive" / "stats" / "monthly" / "2026-12.json"
    showcase = tmp_path / "stats" / "monthly.json"

    # Latest completed month: archive + showcase.
    code, summary = _run_month("2026-12")
    assert code == 0
    assert summary["month"] == "2026-12"
    assert summary["archive_exists"] is True
    assert summary["showcase_exists"] is True
    assert summary["frozen"] is True
    assert summary["status"] == "ok"
    assert summary["revision"] == 1
    assert summary["gate_violations"] == []
    assert summary["skipped_reason"] is None
    dec_payload = read_json(dec_arch)
    assert dec_payload is not None
    assert dec_payload["month"] == "2026-12"
    assert dec_payload["period"]["covered_days"] == 31
    assert dec_payload["period"]["recompute_frozen"] is True
    assert dec_payload["status"] == "ok"
    dec_showcase = read_json(showcase)
    assert dec_showcase is not None and dec_showcase["month"] == "2026-12"
    st = read_json(tmp_path / "status" / "stats.json")
    assert st is not None and st["status"] == "ok"
    _validate("status.schema.json", st)
    assert st["details"]["monthly_digest"] == {
        "period": "2026-12",
        "covered_days": 31,
        "expected_days": 31,
        "ready": True,
        "frozen": True,
        "revision": 1,
    }
    manifest = read_json(tmp_path / "manifest.json")
    assert manifest is not None
    assert manifest["datasets"]["stats/monthly"]["sha256"] == canonical_sha256(dec_payload)
    assert manifest["datasets"]["stats/monthly/2026-12"]["sha256"] == canonical_sha256(dec_payload)

    # Older month: archive-only; December showcase and status/stats.json stay untouched.
    showcase_bytes = showcase.read_bytes()
    status_bytes = (tmp_path / "status" / "stats.json").read_bytes()
    code, summary = _run_month("2026-11")
    assert code == 0
    assert summary["month"] == "2026-11"
    assert summary["archive_exists"] is True
    assert summary["frozen"] is True
    assert summary["status"] == "ok"
    assert summary["gate_violations"] == []
    assert summary["skipped_reason"] is None
    nov_payload = read_json(nov_arch)
    assert nov_payload is not None
    assert nov_payload["month"] == "2026-11"
    assert nov_payload["period"]["covered_days"] == 30
    assert nov_payload["period"]["recompute_frozen"] is True
    assert showcase.read_bytes() == showcase_bytes
    assert (tmp_path / "status" / "stats.json").read_bytes() == status_bytes
    manifest = read_json(tmp_path / "manifest.json")
    assert manifest is not None
    assert manifest["datasets"]["stats/monthly/2026-11"]["sha256"] == canonical_sha256(nov_payload)
    assert manifest["datasets"]["stats/monthly/2026-12"]["sha256"] == canonical_sha256(dec_payload)
    assert manifest["datasets"]["stats/monthly"]["sha256"] == canonical_sha256(dec_payload)

    # Re-running a frozen month is a no-op: no rewrite, no revision bump.
    dec_bytes = dec_arch.read_bytes()
    code, summary = _run_month("2026-12")
    assert code == 0
    assert summary["changed"] is False
    assert summary["revision"] == 1
    assert summary["skipped_reason"] == "already_frozen"
    assert dec_arch.read_bytes() == dec_bytes
    assert showcase.read_bytes() == showcase_bytes

    # A month that has not completed yet and a malformed month id are rejected.
    code, summary = _run_month("2027-01")
    assert code == 2
    assert "not completed" in summary["error"]
    assert not (tmp_path / "archive" / "stats" / "monthly" / "2027-01.json").exists()

    code, summary = _run_month("2026-13")
    assert code == 2
    assert "Invalid --month" in summary["error"]


def test_monthly_backfill_skip_reasons_and_draft_to_ready_status_sync(
    tmp_path: Path,
) -> None:
    from src.core.stats_pipeline import backfill_monthly_stats

    cfg = load_config(ROOT / "config.yaml")
    (tmp_path / "reference").mkdir(parents=True, exist_ok=True)
    (tmp_path / "reference" / "community-profile.json").write_text(
        (ROOT / "data" / "reference" / "community-profile.json").read_text(encoding="utf-8"),
        encoding="utf-8",
    )
    _seed_subqueues_registry(tmp_path, "2026-12-01")

    # No raw data at all -> no_raw_archives.
    res_empty = backfill_monthly_stats(
        tmp_path,
        2026,
        12,
        config=cfg,
        now=datetime(2027, 1, 2, 0, 3, tzinfo=KYIV_TZ),
        tz=KYIV_TZ,
        reference_date=date(2027, 1, 2),
    )
    assert res_empty.changed is False
    assert res_empty.archive_exists is False
    assert res_empty.skipped_reason == "no_raw_archives"

    # Seed partial December (days 1..30).
    for day_num in range(1, 31):
        _seed_raw_day(tmp_path, date(2026, 12, day_num))

    # Past grace deadline without prior archive -> after_grace_incomplete.
    res_after = backfill_monthly_stats(
        tmp_path,
        2026,
        12,
        config=cfg,
        now=datetime(2027, 1, 10, 0, 3, tzinfo=KYIV_TZ),
        tz=KYIV_TZ,
        reference_date=date(2027, 1, 10),
    )
    assert res_after.changed is False
    assert res_after.archive_exists is False
    assert res_after.skipped_reason == "after_grace_incomplete"

    # Within grace window -> draft archive written (waiting), status/stats.json updated.
    res_draft = backfill_monthly_stats(
        tmp_path,
        2026,
        12,
        config=cfg,
        now=datetime(2027, 1, 2, 0, 3, tzinfo=KYIV_TZ),
        tz=KYIV_TZ,
        reference_date=date(2027, 1, 2),
    )
    assert res_draft.changed is True
    assert res_draft.archive_exists is True
    assert res_draft.showcase_exists is False
    assert res_draft.status == "waiting"
    assert res_draft.frozen is False
    assert res_draft.skipped_reason is None
    st_draft = read_json(tmp_path / "status" / "stats.json")
    assert st_draft is not None
    _validate("status.schema.json", st_draft)
    assert st_draft["details"]["monthly_digest"] == {
        "period": "2026-12",
        "covered_days": 30,
        "expected_days": 31,
        "ready": False,
        "frozen": False,
        "revision": 1,
    }

    # Timestamp-only draft rebuild -> unchanged.
    res_same = backfill_monthly_stats(
        tmp_path,
        2026,
        12,
        config=cfg,
        now=datetime(2027, 1, 2, 6, 0, tzinfo=KYIV_TZ),
        tz=KYIV_TZ,
        reference_date=date(2027, 1, 2),
    )
    assert res_same.changed is False
    assert res_same.revision == 1
    assert res_same.skipped_reason == "unchanged"

    # Adding the missing day 31 transitions draft -> ready showcase & status/stats.json.
    _seed_raw_day(tmp_path, date(2026, 12, 31))
    res_ready = backfill_monthly_stats(
        tmp_path,
        2026,
        12,
        config=cfg,
        now=datetime(2027, 1, 3, 0, 3, tzinfo=KYIV_TZ),
        tz=KYIV_TZ,
        reference_date=date(2027, 1, 3),
    )
    assert res_ready.changed is True
    assert res_ready.showcase_exists is True
    assert res_ready.status == "ok"
    assert res_ready.frozen is True
    assert res_ready.revision == 2
    assert res_ready.skipped_reason is None
    st_ready = read_json(tmp_path / "status" / "stats.json")
    assert st_ready is not None and st_ready["status"] == "ok"
    _validate("status.schema.json", st_ready)
    assert st_ready["details"]["monthly_digest"] == {
        "period": "2026-12",
        "covered_days": 31,
        "expected_days": 31,
        "ready": True,
        "frozen": True,
        "revision": 2,
    }


def test_weekly_showcase_preserved_against_partial_week_and_stats_ready_growth(
    tmp_path: Path,
) -> None:
    from src.core.stats_pipeline import _stats_ready, _sync_stats_for_date

    cfg = load_config(ROOT / "config.yaml")
    (tmp_path / "reference").mkdir(parents=True, exist_ok=True)
    (tmp_path / "reference" / "community-profile.json").write_text(
        (ROOT / "data" / "reference" / "community-profile.json").read_text(encoding="utf-8"),
        encoding="utf-8",
    )
    _seed_subqueues_registry(tmp_path, "2026-12-01")

    # Seed complete week 2026-W50 (2026-12-07 .. 2026-12-13).
    w50_mon = date(2026, 12, 7)
    for offset in range(7):
        d = w50_mon + timedelta(days=offset)
        evs = (
            [_sample_event("w50-em", "emergency", d, "08:00", "10:00", ["1"])]
            if offset == 0
            else []
        )
        _seed_raw_day(tmp_path, d, em_events=evs)

    _sync_stats_for_date(
        tmp_path,
        date(2026, 12, 14),
        config=cfg,
        now=datetime(2026, 12, 14, 0, 3, tzinfo=KYIV_TZ),
        tz=KYIV_TZ,
    )
    showcase_path = tmp_path / "stats" / "weekly.json"
    w50_show = read_json(showcase_path)
    assert w50_show is not None
    assert w50_show["iso_week"] == "2026-W50"
    assert w50_show["status"] == "ok"
    w50_bytes = showcase_path.read_bytes()

    # Seed partial week 2026-W51 (5/7 days: Mon..Fri).
    w51_mon = date(2026, 12, 14)
    for offset in range(5):
        _seed_raw_day(tmp_path, w51_mon + timedelta(days=offset))

    _sync_stats_for_date(
        tmp_path,
        date(2026, 12, 21),
        config=cfg,
        now=datetime(2026, 12, 21, 0, 3, tzinfo=KYIV_TZ),
        tz=KYIV_TZ,
    )
    w51_arch_path = tmp_path / "archive" / "stats" / "weekly" / "2026-W51.json"
    w51_5 = read_json(w51_arch_path)
    assert w51_5 is not None
    assert w51_5["status"] == "waiting"
    assert w51_5["period"]["covered_days"] == 5
    assert w51_5["revision"] == 1
    assert showcase_path.read_bytes() == w50_bytes
    st5 = read_json(tmp_path / "status" / "stats.json")
    assert st5 is not None
    assert st5["details"]["weekly_digest"] == {
        "period": "2026-W51",
        "covered_days": 5,
        "expected_days": 7,
        "ready": False,
        "frozen": False,
        "revision": 1,
    }
    assert _stats_ready(tmp_path, date(2026, 12, 21), cfg) is True

    # Adding day 6 makes _stats_ready False, rebuilds archive to 6/7 (rev 2), keeps W50 showcase.
    _seed_raw_day(tmp_path, w51_mon + timedelta(days=5))
    assert _stats_ready(tmp_path, date(2026, 12, 21), cfg) is False
    _sync_stats_for_date(
        tmp_path,
        date(2026, 12, 21),
        config=cfg,
        now=datetime(2026, 12, 21, 6, 0, tzinfo=KYIV_TZ),
        tz=KYIV_TZ,
    )
    w51_6 = read_json(w51_arch_path)
    assert w51_6 is not None
    assert w51_6["status"] == "waiting"
    assert w51_6["period"]["covered_days"] == 6
    assert w51_6["revision"] == 2
    assert showcase_path.read_bytes() == w50_bytes
    assert _stats_ready(tmp_path, date(2026, 12, 21), cfg) is True

    # Adding day 7 completes W51 -> status ok (rev 3), advances showcase to W51.
    _seed_raw_day(tmp_path, w51_mon + timedelta(days=6))
    assert _stats_ready(tmp_path, date(2026, 12, 21), cfg) is False
    _sync_stats_for_date(
        tmp_path,
        date(2026, 12, 21),
        config=cfg,
        now=datetime(2026, 12, 21, 12, 0, tzinfo=KYIV_TZ),
        tz=KYIV_TZ,
    )
    w51_7 = read_json(w51_arch_path)
    assert w51_7 is not None
    assert w51_7["status"] == "ok"
    assert w51_7["period"]["covered_days"] == 7
    assert w51_7["revision"] == 3
    w51_show = read_json(showcase_path)
    assert w51_show is not None and w51_show["iso_week"] == "2026-W51"
    assert w51_show["status"] == "ok"
    assert _stats_ready(tmp_path, date(2026, 12, 21), cfg) is True


def test_daily_rollover_workflow_defines_month_dispatch_input() -> None:
    import yaml

    wf_text = (ROOT / ".github" / "workflows" / "daily-rollover.yml").read_text(encoding="utf-8")
    wf = yaml.safe_load(wf_text)
    assert isinstance(wf, dict)
    on_block = wf.get(True) or wf.get("on")
    assert isinstance(on_block, dict)
    dispatch = on_block["workflow_dispatch"]
    month_input = dispatch["inputs"]["month"]
    assert month_input["required"] is False
    assert month_input["type"] == "string"
    steps = wf["jobs"]["rollover"]["steps"]
    run_step = next(s for s in steps if s.get("id") == "run")
    assert "set -o pipefail" in run_step["run"]
    assert 'ARGS+=(--month "${INPUT_MONTH}")' in run_step["run"]
    assert run_step["env"]["INPUT_MONTH"] == "${{ inputs.month }}"

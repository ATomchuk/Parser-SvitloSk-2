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
    from src.core.rollover import prune_retention
    from src.core.stats_pipeline import _stats_ready
    from src.core.storage import refresh_manifest

    cfg = load_config(ROOT / "config.yaml")
    assert cfg.retention.archive_days == 35
    assert cfg.retention.stats_days == 35
    assert cfg.retention.subqueues_archive_days == 35
    assert cfg.retention.stats_monthly_months == 14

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

    # Without a frozen archive/stats/monthly/2026-12.json, prune_retention protects Dec 2026 raw.
    dec1_path = tmp_path / "archive" / "emergency" / "2026-12-01.json"
    m_dir = tmp_path / "archive" / "stats" / "monthly"
    m_dir.mkdir(parents=True, exist_ok=True)
    atomic_write_json(
        m_dir / "2026-12.json",
        {
            "schema_version": "1.0",
            "generated_at": "2027-01-01T00:03:00+02:00",
            "status": "ok",
            "period": {"recompute_frozen": False},
        },
    )
    pruned_protected = prune_retention(
        tmp_path,
        date(2027, 1, 10),
        archive_days=35,
        operational_days=10,
        stats_monthly_months=14,
    )
    assert dec1_path.exists()
    assert "archive/emergency/2026-12-01.json" not in pruned_protected
    (m_dir / "2026-12.json").unlink()

    # _stats_ready must return False while Dec 2026 monthly archive is missing.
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
    assert monthly_arch_path.exists() and monthly_show_path.exists()
    monthly_payload = read_json(monthly_arch_path)
    assert monthly_payload is not None
    _validate("stats-monthly.schema.json", monthly_payload)
    assert monthly_payload["month"] == "2026-12"
    # Partial month (Dec 1 + catch-up Dec 15..31 = 18/31) within 35d window must NOT be frozen yet
    assert monthly_payload["period"]["covered_days"] == 18
    assert monthly_payload["period"]["recompute_frozen"] is False
    assert _stats_ready(tmp_path, date(2027, 1, 1), cfg) is True

    # Manifest must contain stats/monthly, stats/monthly/2026-12, and weekly archives,
    # and must NOT contain pruned 2025-09.
    manifest = read_json(tmp_path / "manifest.json")
    assert manifest is not None
    assert manifest["data_contract"] == {"major": 1, "minor": 1}
    assert manifest["datasets"]["stats/monthly"]["sha256"] == canonical_sha256(monthly_payload)
    assert manifest["datasets"]["stats/monthly/2026-12"]["sha256"] == canonical_sha256(
        monthly_payload
    )
    assert "stats/monthly/2025-11" in manifest["datasets"]
    assert "stats/monthly/2025-09" not in manifest["datasets"]
    assert any(k.startswith("stats/weekly/2026-W") for k in manifest["datasets"])

    # Adding a missing Dec 2026 day triggers recompute of the unfrozen partial month.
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

    # Past 35-day retention cutoff (2027-01-10: 2026-12-01 < 2026-12-06), archive freezes.
    # Also verify subqueues snapshots (baseline <= Dec 1 + Dec 10) are protected while unfrozen.
    from src.core.rollover import prune_subqueues_history

    sq_arch = tmp_path / "archive" / "subqueues"
    sq_arch.mkdir(parents=True, exist_ok=True)
    for name in (
        "2026-11-20_aaaa1111.json.gz",
        "2026-12-05_bbbb2222.json.gz",
        "2026-12-20_cccc3333.json.gz",
        "2027-01-05_dddd4444.json.gz",
    ):
        (sq_arch / name).write_bytes(b"gz")
    _, pruned_sq_before = prune_subqueues_history(
        tmp_path,
        date(2027, 1, 10),
        archive_days=35,
        now=datetime(2027, 1, 10, 0, 3, tzinfo=KYIV_TZ),
        protect_unfrozen_prev_month=True,
    )
    assert "archive/subqueues/2026-11-20_aaaa1111.json.gz" not in pruned_sq_before
    assert "archive/subqueues/2026-12-05_bbbb2222.json.gz" not in pruned_sq_before

    run_rollover(tmp_path, cfg, clock=FixedClock(datetime(2027, 1, 10, 0, 3, tzinfo=KYIV_TZ)))
    frozen = read_json(monthly_arch_path)
    assert frozen is not None and frozen["period"]["recompute_frozen"] is True
    assert not (sq_arch / "2026-11-20_aaaa1111.json.gz").exists()

    # Frozen monthly archive must NOT be overwritten even if raw archives disappear.
    before_bytes = monthly_arch_path.read_bytes()
    dec1_path.unlink(missing_ok=True)
    run_rollover(tmp_path, cfg, clock=FixedClock(datetime(2027, 1, 11, 0, 3, tzinfo=KYIV_TZ)))
    assert monthly_arch_path.read_bytes() == before_bytes

    # Manual refresh after removing an archive removes it from manifest.
    (m_dir / "2025-11.json").unlink()
    refreshed = refresh_manifest(tmp_path, datetime(2027, 1, 11, 0, 5, tzinfo=KYIV_TZ))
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

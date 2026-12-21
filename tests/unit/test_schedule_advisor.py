"""Unit tests for operational run telemetry logging, pruning, and tools/schedule_advisor.py."""

from __future__ import annotations

import json
from datetime import datetime
from pathlib import Path
from typing import Any

from src.core.clock import KYIV_TZ
from src.core.rollover import prune_retention
from src.core.status import append_run_telemetry, update_contour_status
from src.core.storage import atomic_write_json
from tools import schedule_advisor


def test_telemetry_append_and_retention_pruning(tmp_path: Path) -> None:
    d1 = datetime(2026, 10, 20, 12, 0, tzinfo=KYIV_TZ)
    d2 = datetime(2026, 11, 29, 12, 30, tzinfo=KYIV_TZ)

    old_file = append_run_telemetry(
        tmp_path,
        "emergency",
        status="ok",
        source_state="empty",
        checked_at=d1,
        data_changed=False,
    )
    update_contour_status(
        tmp_path,
        "gpv-today",
        schema_version="1.0",
        status="ok",
        source_state="ok",
        checked_at=d2,
        data_changed=True,
        details={"revision": 1},
        record_telemetry=True,
    )

    new_file = tmp_path / "operational" / "telemetry" / "2026-11-29.jsonl"
    assert old_file.is_file()
    assert new_file.is_file()
    lines = new_file.read_text(encoding="utf-8").splitlines()
    assert len(lines) == 1
    parsed = json.loads(lines[0])
    assert parsed["contour"] == "gpv-today"
    assert parsed["data_changed"] is True
    assert parsed["details"]["revision"] == 1

    pruned = prune_retention(
        tmp_path,
        datetime(2026, 11, 30, 0, 5, tzinfo=KYIV_TZ).date(),
        archive_days=30,
        operational_days=10,
    )
    assert "operational/telemetry/2026-10-20.jsonl" in pruned
    assert not old_file.exists()
    assert new_file.exists()


def test_schedule_advisor_analyzes_collisions_lag_and_gpv(tmp_path: Path) -> None:
    # Seed 3 days of telemetry with collisions between emergency and gpv-tomorrow at 19:00
    for day in (27, 28, 29):
        base = datetime(2026, 11, day, 19, 0, 10, tzinfo=KYIV_TZ)
        append_run_telemetry(
            tmp_path,
            "emergency",
            status="ok",
            source_state="empty",
            checked_at=base,
            data_changed=False,
        )
        append_run_telemetry(
            tmp_path,
            "gpv-tomorrow",
            status="ok",
            source_state="ok",
            checked_at=base.replace(second=55),
            data_changed=(day == 29),
        )
        append_run_telemetry(
            tmp_path,
            "emergency",
            status="ok",
            source_state="empty",
            checked_at=datetime(2026, 11, day, 1, 0, tzinfo=KYIV_TZ),
            data_changed=False,
        )

    # Seed outage archive with known detection lag (created 10:00, first seen 10:15 -> 15 min)
    atomic_write_json(
        tmp_path / "archive" / "emergency" / "2026-11-29.json",
        {
            "schema_version": "1.0",
            "dataset": "emergency",
            "slice": "today",
            "date": "2026-11-29",
            "generated_at": "2026-11-29T10:15:00+02:00",
            "source_url": "https://hoe.com.ua/shutdown/all",
            "status": "ok",
            "events": [
                {
                    "event_id": "em-1",
                    "event_uid": "em-1",
                    "kind": "emergency",
                    "state": "completed",
                    "is_overdue": False,
                    "created_at_source": "29.11.2026 10:00",
                    "starts_at": "2026-11-29T10:00:00+02:00",
                    "ends_at": "2026-11-29T14:00:00+02:00",
                    "resolved_at": "2026-11-29T14:00:00+02:00",
                    "first_seen_at": "2026-11-29T10:15:00+02:00",
                    "last_seen_at": "2026-11-29T13:45:00+02:00",
                    "territory": {
                        "community_id": "UA68040390000011141",
                        "settlement_id": "UA68040390010084208",
                        "settlement": "м. Старокостянтинів",
                        "unit_type": "administrative_center",
                    },
                    "addresses": [],
                    "changes": [{"at": "2026-11-29T10:15:00+02:00", "type": "added"}],
                }
            ],
            "summary": {"total_events": 1, "active_or_upcoming": 0, "affected_settlements": 1},
        },
    )

    # Seed GPV archive with prior-day forecast at 19:20 and intraday stamp (оновлено, 14:15)
    atomic_write_json(
        tmp_path / "archive" / "gpv" / "2026-11-29.json",
        {
            "schema_version": "1.0",
            "dataset": "gpv",
            "slice": "today",
            "date": "2026-11-29",
            "status": "updated",
            "revision": 2,
            "generated_at": "2026-11-29T14:35:00+02:00",
            "source_url": "https://hoe.com.ua/page/pogodinni-vidkljuchennja",
            "subqueues": {},
            "revisions_summary": [
                {
                    "revision": 1,
                    "at": "2026-11-28T19:20:00+02:00",
                    "mode": "base_schedule",
                    "changed_subqueues": ["1.1"],
                    "evidence_text": "29.11.2026 р. Години відсутності електроенергії:",
                    "block_hash": "abc1",
                },
                {
                    "revision": 2,
                    "at": "2026-11-29T14:35:00+02:00",
                    "mode": "intraday_override",
                    "changed_subqueues": ["1.1"],
                    "evidence_text": "на 29 листопада (оновлено, 14:15)",
                    "block_hash": "abc2",
                },
            ],
        },
    )

    md_path = tmp_path / "schedule.md"
    json_path = tmp_path / "schedule.json"
    exit_code = schedule_advisor.main(
        [
            "--data-dir",
            str(tmp_path),
            "--summary-md",
            str(md_path),
            "--json-out",
            str(json_path),
            "--min-days-for-trim",
            "3",
        ]
    )
    assert exit_code == 0

    report_dict: dict[str, Any] = json.loads(json_path.read_text(encoding="utf-8"))
    assert report_dict["telemetry_days"] == 3
    assert report_dict["telemetry_records"] == 9
    assert report_dict["collisions"][0]["contour_a"] == "emergency"
    assert report_dict["collisions"][0]["contour_b"] == "gpv-tomorrow"
    assert report_dict["collisions"][0]["occurrences"] == 3

    em_summary = next(item for item in report_dict["outages"] if item["dataset"] == "emergency")
    assert em_summary["median_lag_minutes"] == 15.0
    assert em_summary["max_lag_minutes"] == 15.0

    assert report_dict["gpv"]["earliest_tomorrow_hhmm"] == "19:20"
    assert report_dict["gpv"]["source_stamp_hours"]["14"] == 1

    md_text = md_path.read_text(encoding="utf-8")
    assert "Schedule Optimization Report" in md_text
    assert "Cron overlap" in md_text
    assert "0% data changes" in md_text


def test_schedule_advisor_fixes_a1_a2_a3_a4_a6(tmp_path: Path) -> None:
    # 5 days of telemetry: A1 (stats + same run_id excluded), A2 (attention + http_error),
    # A4 (run_id + trigger), A6 (5 days < 14 -> caution, no dead-hour trim).
    for idx, day in enumerate((1, 2, 3, 4, 5)):
        base = datetime(2026, 12, day, 10, 0, tzinfo=KYIV_TZ)
        rid = f"run-{idx}"
        append_run_telemetry(
            tmp_path,
            "stats",
            status="ok",
            source_state=None,
            checked_at=base,
            data_changed=False,
            run_id=rid,
            trigger="workflow_dispatch",
        )
        append_run_telemetry(
            tmp_path,
            "emergency",
            status="ok",
            source_state="empty",
            checked_at=base,
            data_changed=False,
            run_id=rid,
            trigger="workflow_dispatch",
        )
        # Same run_id different contour at same time should not count as cron collision.
        append_run_telemetry(
            tmp_path,
            "gpv-today",
            status="attention" if day == 3 else "ok",
            source_state="ok",
            checked_at=base,
            data_changed=False,
            run_id=rid,
            trigger="workflow_dispatch",
        )
        if day == 4:
            append_run_telemetry(
                tmp_path,
                "emergency",
                status="degraded",
                source_state="http_error",
                checked_at=base.replace(hour=12),
                data_changed=False,
                run_id="run-err",
                trigger="schedule",
            )

    # A3: emergency event with date-only created_at_source falls back to starts_at (lag = 29m).
    atomic_write_json(
        tmp_path / "archive" / "emergency" / "2026-12-03.json",
        {
            "schema_version": "1.0",
            "dataset": "emergency",
            "slice": "today",
            "date": "2026-12-03",
            "generated_at": "2026-12-03T08:32:00+02:00",
            "source_url": "https://hoe.com.ua/shutdown/all",
            "status": "ok",
            "events": [
                {
                    "event_id": "em-date-only",
                    "event_uid": "em-date-only",
                    "kind": "emergency",
                    "state": "completed",
                    "is_overdue": False,
                    "created_at_source": "03.12.2026",
                    "starts_at": "2026-12-03T08:03:00+02:00",
                    "ends_at": "2026-12-03T10:00:00+02:00",
                    "resolved_at": "2026-12-03T10:00:00+02:00",
                    "first_seen_at": "2026-12-03T08:32:00+02:00",
                    "last_seen_at": "2026-12-03T09:32:00+02:00",
                    "territory": {
                        "community_id": "UA68040390000011141",
                        "settlement_id": "UA68040390010084208",
                        "settlement": "м. Старокостянтинів",
                        "unit_type": "administrative_center",
                    },
                    "addresses": [],
                    "changes": [{"at": "2026-12-03T08:32:00+02:00", "type": "added"}],
                }
            ],
            "summary": {"total_events": 1, "active_or_upcoming": 0, "affected_settlements": 1},
        },
    )

    report = schedule_advisor.analyze_data_dir(tmp_path)
    assert report.telemetry_days == 5
    assert report.collisions == ()  # A1: stats and same run_id excluded
    assert report.triggers == {"schedule": 1, "workflow_dispatch": 15}  # A4

    by_c = {c.contour: c for c in report.contours}
    assert by_c["gpv-today"].attention_runs == 1  # A2
    assert by_c["emergency"].error_runs == 1  # A2

    em_out = next(o for o in report.outages if o.dataset == "emergency")
    assert em_out.events_with_lag == 1  # A3
    assert em_out.median_lag_minutes == 29.0

    # A6: 5 days < 14 -> caution message, no dead-hour trim recommendation.
    assert any("collect at least 14 full days" in r for r in report.recommendations)
    assert not any("0% data changes" in r for r in report.recommendations)

    md = schedule_advisor.render_schedule_markdown(report)
    assert "| `gpv-today` | 5 | 0 | 0.0% | 1 | 0 |" in md
    assert "Triggers:" in md


def test_build_ops_weekly_stats_schema_valid(tmp_path: Path) -> None:
    from datetime import date, datetime

    from jsonschema import Draft202012Validator, FormatChecker

    from src.core.clock import KYIV_TZ
    from src.core.config import load_config
    from src.core.ops_analytics import build_ops_weekly_stats
    from src.core.stats_pipeline import finalize_ops_weekly_stats

    root = Path(__file__).resolve().parent.parent.parent
    schema = json.loads((root / "schemas" / "stats-ops-weekly.schema.json").read_text("utf-8"))
    validator = Draft202012Validator(schema, format_checker=FormatChecker())

    d1 = date(2026, 12, 14)
    tel_dir = tmp_path / "operational" / "telemetry"
    tel_dir.mkdir(parents=True, exist_ok=True)
    rec = {
        "at": "2026-12-14T19:38:10+02:00",
        "contour": "gpv-tomorrow",
        "status": "degraded",
        "source_state": "maintenance",
        "data_changed": False,
        "trigger": "workflow_dispatch",
        "run_id": "999",
    }
    (tel_dir / "2026-12-14.jsonl").write_text(json.dumps(rec) + "\n", encoding="utf-8")

    payload = build_ops_weekly_stats(
        2026,
        51,
        community_id="UA68040390000011141",
        generated_at=datetime(2026, 12, 21, 0, 3, tzinfo=KYIV_TZ),
        telemetry_by_date={d1: [rec]},
        daily_raw_archives={},
    )
    validator.validate(payload)
    assert payload["status"] == "ok"
    assert payload["telemetry_days"] == 1
    assert payload["contours"][0]["error_runs"] == 1  # maintenance counts as error_runs

    cfg = load_config(root / "config.yaml")
    changed = finalize_ops_weekly_stats(
        tmp_path,
        2026,
        51,
        config=cfg,
        now=datetime(2026, 12, 21, 0, 3, tzinfo=KYIV_TZ),
        tz=KYIV_TZ,
        write_showcase_ops=True,
    )
    assert changed is True
    saved = json.loads((tmp_path / "stats" / "ops-weekly.json").read_text(encoding="utf-8"))
    validator.validate(saved)
    assert (tmp_path / "archive" / "stats" / "ops" / "2026-W51.json").is_file()

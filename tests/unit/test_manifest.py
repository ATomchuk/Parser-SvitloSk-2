"""Unit tests for canonical JSON hashing and manifest generation."""

from __future__ import annotations

import json
from datetime import datetime
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

import pytest
from jsonschema import Draft202012Validator, FormatChecker

from src.core.manifest import (
    build_manifest,
    canonical_json_bytes,
    canonical_sha256,
    normalize_manifest_status,
)

ROOT = Path(__file__).resolve().parent.parent.parent
KYIV_TZ = ZoneInfo("Europe/Kyiv")


def test_canonical_json_ignores_key_order_and_preserves_cyrillic() -> None:
    a = {"b": 2, "а": "Старокостянтинів", "nested": {"y": True, "x": 1}}
    b = {"nested": {"x": 1, "y": True}, "а": "Старокостянтинів", "b": 2}

    raw_a = canonical_json_bytes(a)
    raw_b = canonical_json_bytes(b)

    assert raw_a == raw_b
    assert not raw_a.endswith(b"\n")
    assert "Старокостянтинів" in raw_a.decode("utf-8")
    assert canonical_sha256(a) == canonical_sha256(b)


@pytest.mark.parametrize(
    ("raw_status", "expected"),
    [
        ("ok", "ok"),
        ("initial", "ok"),
        ("updated", "ok"),
        ("waiting", "waiting"),
        ("stale", "stale"),
        ("expired", "stale"),
        ("canceled", "canceled"),
        ("error", "error"),
    ],
)
def test_normalize_manifest_status(raw_status: str, expected: str) -> None:
    assert normalize_manifest_status(raw_status) == expected


def test_normalize_manifest_status_rejects_unknown() -> None:
    with pytest.raises(ValueError, match="Unsupported slice status") as exc_info:
        normalize_manifest_status("unknown")
    msg = str(exc_info.value)
    for allowed in ("canceled", "error", "ok", "stale", "waiting"):
        assert allowed in msg


def test_build_manifest_rejects_naive_datetime() -> None:
    with pytest.raises(ValueError, match="timezone-aware"):
        build_manifest({}, datetime(2026, 11, 29, 12, 0, 0))


def test_build_manifest_validates_against_schema() -> None:
    emergency_today = {
        "schema_version": "1.0",
        "dataset": "emergency",
        "slice": "today",
        "date": "2026-11-29",
        "generated_at": "2026-11-29T12:00:00+02:00",
        "source_url": "https://hoe.com.ua/shutdown/all",
        "status": "ok",
        "events": [],
        "summary": {"total_events": 0, "active_or_upcoming": 0, "affected_settlements": 0},
    }
    gpv_today = {
        "schema_version": "1.0",
        "dataset": "gpv",
        "slice": "today",
        "date": "2026-11-29",
        "status": "updated",
        "revision": 2,
        "generated_at": "2026-11-29T12:05:00+02:00",
        "source_url": "https://hoe.com.ua/page/pogodinni-vidkljuchennja",
        "subqueues": {},
    }
    planned_upcoming: dict[str, Any] = {
        "schema_version": "1.0",
        "dataset": "planned",
        "slice": "upcoming",
        "date": None,
        "horizon": {"from": "2026-12-01", "to": "2026-12-06"},
        "generated_at": "2026-11-29T11:20:00+02:00",
        "source_url": "https://hoe.com.ua/shutdown/all",
        "status": "ok",
        "events": [],
        "summary": {"total_events": 0, "active_or_upcoming": 0, "affected_settlements": 0},
    }

    manifest = build_manifest(
        {
            "gpv/today": ("data/gpv/today.json", gpv_today),
            "emergency/today": ("data/emergency/today.json", emergency_today),
            "planned/upcoming": ("data/planned/upcoming.json", planned_upcoming),
        },
        generated_at=datetime(2026, 11, 29, 12, 10, 0, tzinfo=KYIV_TZ),
    )

    assert manifest["data_contract"] == {"major": 1, "minor": 1}
    assert list(manifest["datasets"].keys()) == [
        "emergency/today",
        "gpv/today",
        "planned/upcoming",
    ]
    assert manifest["datasets"]["gpv/today"]["status"] == "ok"
    assert manifest["datasets"]["planned/upcoming"]["date"] is None

    schema = json.loads((ROOT / "schemas" / "manifest.schema.json").read_text(encoding="utf-8"))
    Draft202012Validator(schema, format_checker=FormatChecker()).validate(manifest)


def test_refresh_manifest_includes_stats_archives_and_skips_corrupt(tmp_path: Path) -> None:
    from src.core.storage import atomic_write_json, refresh_manifest

    weekly_arch = {
        "schema_version": "1.0",
        "generated_at": "2026-12-22T00:03:00+02:00",
        "status": "ok",
    }
    monthly_arch = {
        "schema_version": "1.0",
        "generated_at": "2027-01-01T00:03:00+02:00",
        "status": "ok",
    }
    atomic_write_json(tmp_path / "stats" / "monthly.json", monthly_arch)
    atomic_write_json(tmp_path / "archive" / "stats" / "weekly" / "2026-W51.json", weekly_arch)
    atomic_write_json(tmp_path / "archive" / "stats" / "monthly" / "2026-12.json", monthly_arch)
    (tmp_path / "archive" / "stats" / "weekly" / "2026-W50.json").write_text(
        "{corrupt", encoding="utf-8"
    )
    (tmp_path / "archive" / "stats" / "monthly" / "2026-11.json").write_bytes(b"\xff\xfe\x00")
    atomic_write_json(tmp_path / "archive" / "stats" / "weekly" / "notes.json", weekly_arch)

    manifest = refresh_manifest(tmp_path, datetime(2027, 1, 1, 0, 5, tzinfo=KYIV_TZ))
    assert manifest["data_contract"] == {"major": 1, "minor": 1}
    ds = manifest["datasets"]
    assert "stats/monthly" in ds
    assert "stats/weekly/2026-W51" in ds
    assert "stats/monthly/2026-12" in ds
    assert "stats/monthly/2026-11" not in ds
    assert "stats/weekly/2026-W50" not in ds
    assert "stats/weekly/notes" not in ds
    assert ds["stats/weekly/2026-W51"]["path"] == "data/archive/stats/weekly/2026-W51.json"
    assert ds["stats/weekly/2026-W51"]["sha256"] == canonical_sha256(weekly_arch)
    assert ds["stats/monthly/2026-12"]["path"] == "data/archive/stats/monthly/2026-12.json"
    assert ds["stats/monthly/2026-12"]["sha256"] == canonical_sha256(monthly_arch)

    schema = json.loads((ROOT / "schemas" / "manifest.schema.json").read_text(encoding="utf-8"))
    Draft202012Validator(schema, format_checker=FormatChecker()).validate(manifest)

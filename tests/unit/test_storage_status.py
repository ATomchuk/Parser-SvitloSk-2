"""Unit and schema-contract tests for atomic storage and contour status writers."""

from __future__ import annotations

import json
from datetime import date, datetime
from pathlib import Path
from typing import Any

import pytest
from jsonschema import Draft202012Validator, FormatChecker

from src.core.clock import KYIV_TZ
from src.core.status import (
    UnrecognizedObservation,
    update_contour_status,
    update_unrecognized_addresses,
)
from src.core.storage import (
    atomic_write_bytes,
    atomic_write_json,
    read_gzip_json,
    read_json,
    refresh_manifest,
    write_gzip_json,
    write_json_if_changed,
)

ROOT = Path(__file__).resolve().parent.parent.parent


def _validate(schema_name: str, payload: Any) -> None:
    schema = json.loads((ROOT / "schemas" / schema_name).read_text(encoding="utf-8"))
    Draft202012Validator(schema, format_checker=FormatChecker()).validate(payload)


def test_atomic_write_and_write_if_changed(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    target = tmp_path / "nested" / "slice.json"
    atomic_write_bytes(target, b"initial")
    assert target.read_bytes() == b"initial"
    assert [p.name for p in target.parent.iterdir()] == ["slice.json"]

    # Simulate failure before replace -> original content intact and no .tmp leaks.
    def _boom(src: Path, dst: Path) -> None:
        raise OSError("disk full")

    monkeypatch.setattr("src.core.storage.os.replace", _boom)
    with pytest.raises(OSError, match="disk full"):
        atomic_write_bytes(target, b"corrupted")
    assert target.read_bytes() == b"initial"
    assert [p.name for p in target.parent.iterdir()] == ["slice.json"]
    monkeypatch.undo()

    json_target = tmp_path / "nested" / "data.json"
    payload_v1 = {"generated_at": "2026-11-29T10:00:00+02:00", "city": "Старокостянтинів"}
    assert write_json_if_changed(json_target, payload_v1) is True
    assert "\r" not in json_target.read_text(encoding="utf-8")

    # Changing only ignored generated_at should not rewrite file.
    payload_same = {"generated_at": "2026-11-29T10:30:00+02:00", "city": "Старокостянтинів"}
    assert write_json_if_changed(json_target, payload_same) is False
    saved = read_json(json_target)
    assert saved is not None
    assert saved["generated_at"] == "2026-11-29T10:00:00+02:00"

    # Changing semantic field writes atomically.
    payload_v2 = {"generated_at": "2026-11-29T10:30:00+02:00", "city": "Григорівка"}
    assert write_json_if_changed(json_target, payload_v2) is True
    saved_v2 = read_json(json_target)
    assert saved_v2 is not None
    assert saved_v2["city"] == "Григорівка"


def test_gzip_deterministic_roundtrip_and_manifest_refresh(tmp_path: Path) -> None:
    gz_a = tmp_path / "archive" / "a.json.gz"
    gz_b = tmp_path / "archive" / "b.json.gz"
    sample = {"date": "2026-11-29", "settlement": "Старокостянтинів"}
    write_gzip_json(gz_a, sample)
    write_gzip_json(gz_b, sample)
    assert gz_a.read_bytes() == gz_b.read_bytes()
    assert read_gzip_json(gz_a) == sample
    assert read_gzip_json(tmp_path / "missing.json.gz") is None

    # Populate showcase files and build manifest.
    em_today = {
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
    atomic_write_json(tmp_path / "emergency" / "today.json", em_today)
    manifest = refresh_manifest(tmp_path, datetime(2026, 11, 29, 12, 5, tzinfo=KYIV_TZ))
    _validate("manifest.schema.json", manifest)
    assert "emergency/today" in manifest["datasets"]
    assert manifest["datasets"]["emergency/today"]["path"] == "data/emergency/today.json"


def test_contour_status_transitions_and_unrecognized_addresses(tmp_path: Path) -> None:
    t1 = datetime(2026, 11, 29, 10, 0, tzinfo=KYIV_TZ)
    t2 = datetime(2026, 11, 29, 10, 30, tzinfo=KYIV_TZ)
    t3 = datetime(2026, 11, 29, 11, 0, tzinfo=KYIV_TZ)

    st_ok = update_contour_status(
        tmp_path,
        "emergency",
        schema_version="1.0",
        status="ok",
        source_state="ok",
        checked_at=t1,
        data_changed=True,
    )
    _validate("status.schema.json", st_ok)
    assert st_ok["consecutive_failures"] == 0
    assert st_ok["last_success_at"] == "2026-11-29T10:00:00+02:00"

    st_err = update_contour_status(
        tmp_path,
        "emergency",
        schema_version="1.0",
        status="degraded",
        source_state="http_error",
        checked_at=t2,
        error="HTTP 503",
    )
    _validate("status.schema.json", st_err)
    assert st_err["consecutive_failures"] == 1
    assert st_err["last_success_at"] == "2026-11-29T10:00:00+02:00"
    assert st_err["last_data_change_at"] == "2026-11-29T10:00:00+02:00"
    assert st_err["last_error"] == "HTTP 503"

    st_recovered = update_contour_status(
        tmp_path,
        "emergency",
        schema_version="1.0",
        status="ok",
        source_state="empty",
        checked_at=t3,
        last_rollover_date=date(2026, 11, 29),
    )
    _validate("status.schema.json", st_recovered)
    assert st_recovered["consecutive_failures"] == 0
    assert st_recovered["last_error"] is None

    with pytest.raises(ValueError, match="Unsupported contour"):
        update_contour_status(
            tmp_path,
            "unknown",  # type: ignore[arg-type]
            schema_version="1.0",
            status="ok",
            source_state="ok",
            checked_at=t1,
        )

    obs1 = [
        UnrecognizedObservation(
            settlement_id="UA68040390010084208",
            settlement="м. Старокостянтинів",
            raw_street="пров. Невідомий",
            houses=("1", "3"),
        )
    ]
    unrec1 = update_unrecognized_addresses(tmp_path, obs1, schema_version="1.0", updated_at=t1)
    _validate("unrecognized-addresses.schema.json", unrec1)
    assert unrec1["items"][0]["occurrences"] == 1

    obs2 = [
        UnrecognizedObservation(
            settlement_id="UA68040390010084208",
            settlement="м. Старокостянтинів",
            raw_street="пров. Невідомий",
            houses=("3", "5"),
        )
    ]
    unrec2 = update_unrecognized_addresses(tmp_path, obs2, schema_version="1.0", updated_at=t2)
    _validate("unrecognized-addresses.schema.json", unrec2)
    assert unrec2["items"][0]["occurrences"] == 2
    assert unrec2["items"][0]["example_houses"] == ["1", "3", "5"]


def test_skip_write_if_unchanged_behavior(tmp_path: Path) -> None:
    t0 = datetime(2026, 12, 4, 10, 0, tzinfo=KYIV_TZ)
    t1 = datetime(2026, 12, 4, 10, 30, tzinfo=KYIV_TZ)
    t2 = datetime(2026, 12, 4, 11, 0, tzinfo=KYIV_TZ)
    t3 = datetime(2026, 12, 4, 11, 30, tzinfo=KYIV_TZ)
    t4 = datetime(2026, 12, 4, 12, 0, tzinfo=KYIV_TZ)
    t_next_day = datetime(2026, 12, 5, 0, 5, tzinfo=KYIV_TZ)

    # First write always persists status and telemetry.
    update_contour_status(
        tmp_path,
        "emergency",
        schema_version="1.0",
        status="ok",
        source_state="empty",
        checked_at=t0,
        data_changed=False,
        record_telemetry=True,
        skip_write_if_unchanged=True,
    )
    status_path = tmp_path / "status" / "emergency.json"
    tel_day1 = tmp_path / "operational" / "telemetry" / "2026-12-04.jsonl"
    assert len(tel_day1.read_text(encoding="utf-8").splitlines()) == 1

    # Same-day identical clean ok no-op is skipped.
    res_skip = update_contour_status(
        tmp_path,
        "emergency",
        schema_version="1.0",
        status="ok",
        source_state="empty",
        checked_at=t1,
        data_changed=False,
        record_telemetry=True,
        skip_write_if_unchanged=True,
    )
    assert res_skip["last_checked_at"] == "2026-12-04T10:00:00+02:00"
    st_skip = read_json(status_path)
    assert st_skip is not None
    assert st_skip["last_checked_at"] == "2026-12-04T10:00:00+02:00"
    assert len(tel_day1.read_text(encoding="utf-8").splitlines()) == 1

    # source_state change (empty -> ok) writes.
    update_contour_status(
        tmp_path,
        "emergency",
        schema_version="1.0",
        status="ok",
        source_state="ok",
        checked_at=t2,
        data_changed=False,
        record_telemetry=True,
        skip_write_if_unchanged=True,
    )
    st_state = read_json(status_path)
    assert st_state is not None
    assert st_state["last_checked_at"] == "2026-12-04T11:00:00+02:00"
    assert len(tel_day1.read_text(encoding="utf-8").splitlines()) == 2

    # data_changed=True writes.
    update_contour_status(
        tmp_path,
        "emergency",
        schema_version="1.0",
        status="ok",
        source_state="ok",
        checked_at=t3,
        data_changed=True,
        record_telemetry=True,
        skip_write_if_unchanged=True,
    )
    assert len(tel_day1.read_text(encoding="utf-8").splitlines()) == 3

    # Non-ok status (degraded/attention) always writes, and recovery writes too.
    update_contour_status(
        tmp_path,
        "emergency",
        schema_version="1.0",
        status="attention",
        source_state="ok",
        checked_at=t4,
        data_changed=False,
        error="warning",
        record_telemetry=True,
        skip_write_if_unchanged=True,
    )
    assert len(tel_day1.read_text(encoding="utf-8").splitlines()) == 4

    # Recovery to ok resets consecutive_failures and writes.
    t4b = datetime(2026, 12, 4, 12, 30, tzinfo=KYIV_TZ)
    update_contour_status(
        tmp_path,
        "emergency",
        schema_version="1.0",
        status="ok",
        source_state="ok",
        checked_at=t4b,
        data_changed=False,
        record_telemetry=True,
        skip_write_if_unchanged=True,
    )
    st_rec = read_json(status_path)
    assert st_rec is not None
    assert st_rec["consecutive_failures"] == 0
    assert len(tel_day1.read_text(encoding="utf-8").splitlines()) == 5

    # New Kyiv calendar date writes at least once.
    update_contour_status(
        tmp_path,
        "emergency",
        schema_version="1.0",
        status="ok",
        source_state="ok",
        checked_at=t_next_day,
        data_changed=False,
        record_telemetry=True,
        skip_write_if_unchanged=True,
    )
    st_next = read_json(status_path)
    assert st_next is not None
    assert st_next["last_checked_at"] == "2026-12-05T00:05:00+02:00"
    tel_day2 = tmp_path / "operational" / "telemetry" / "2026-12-05.jsonl"
    assert len(tel_day2.read_text(encoding="utf-8").splitlines()) == 1

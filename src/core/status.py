"""Health status writers for pipeline contours and unrecognized addresses."""

from __future__ import annotations

import json
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import date, datetime
from pathlib import Path
from typing import Any, Literal

from src.core.clock import ensure_aware, format_iso
from src.core.http import SourceState
from src.core.storage import atomic_write_bytes, atomic_write_json, read_json

ContourName = Literal[
    "emergency", "planned", "gpv-today", "gpv-tomorrow", "rollover", "stats", "subqueues-sync"
]
StatusLevel = Literal["ok", "degraded", "attention", "error"]

ALLOWED_CONTOURS: frozenset[str] = frozenset(
    {"emergency", "planned", "gpv-today", "gpv-tomorrow", "rollover", "stats", "subqueues-sync"}
)
ALLOWED_STATUS_LEVELS: frozenset[str] = frozenset({"ok", "degraded", "attention", "error"})
ALLOWED_SOURCE_STATES: frozenset[str | None] = frozenset(
    {"ok", "empty", "blocked", "layout_changed", "http_error", "maintenance", None}
)


@dataclass(frozen=True, slots=True)
class UnrecognizedObservation:
    """Single occurrence of an unmatched street within a known settlement."""

    settlement_id: str
    settlement: str
    raw_street: str
    houses: tuple[str, ...] = ()


def append_run_telemetry(
    data_dir: Path,
    contour: ContourName,
    *,
    status: StatusLevel,
    source_state: SourceState | None,
    checked_at: datetime,
    data_changed: bool,
    details: Mapping[str, Any] | None = None,
    error: str | None = None,
    run_id: str | None = None,
    trigger: str | None = None,
) -> Path:
    """Append one compact UTF-8 LF JSON line to data/operational/telemetry/YYYY-MM-DD.jsonl."""
    aware = ensure_aware(checked_at)
    target = data_dir / "operational" / "telemetry" / f"{aware.date().isoformat()}.jsonl"
    record: dict[str, Any] = {
        "at": format_iso(aware),
        "contour": contour,
        "status": status,
        "source_state": source_state,
        "data_changed": data_changed,
        "details": dict(details) if details is not None else {},
        "error": error,
    }
    if run_id:
        record["run_id"] = run_id
    if trigger:
        record["trigger"] = trigger
    line = (
        json.dumps(record, sort_keys=True, separators=(",", ":"), ensure_ascii=False) + "\n"
    ).encode("utf-8")
    existing = target.read_bytes() if target.is_file() else b""
    if existing and not existing.endswith(b"\n"):
        existing += b"\n"
    atomic_write_bytes(target, existing + line)
    return target


def _is_same_kyiv_day_clean_noop(
    prev_map: Mapping[str, Any],
    *,
    status: StatusLevel,
    source_state: SourceState | None,
    checked_at: datetime,
    data_changed: bool,
    failures_int: int,
    heartbeat_minutes: int | None = None,
) -> bool:
    if (
        data_changed
        or status != "ok"
        or prev_map.get("status") != "ok"
        or failures_int != 0
        or prev_map.get("source_state") != source_state
    ):
        return False
    prev_checked_raw = prev_map.get("last_checked_at")
    if not isinstance(prev_checked_raw, str) or not prev_checked_raw:
        return False
    try:
        prev_dt = ensure_aware(datetime.fromisoformat(prev_checked_raw))
    except ValueError:
        return False
    curr_dt = ensure_aware(checked_at)
    if prev_dt.date() != curr_dt.date():
        return False
    if heartbeat_minutes is not None and heartbeat_minutes > 0:
        elapsed_sec = (curr_dt - prev_dt).total_seconds()
        if elapsed_sec >= heartbeat_minutes * 60:
            return False
    return True


def update_contour_status(
    data_dir: Path,
    contour: ContourName,
    *,
    schema_version: str,
    status: StatusLevel,
    source_state: SourceState | None,
    checked_at: datetime,
    data_changed: bool = False,
    error: str | None = None,
    last_rollover_date: date | None = None,
    archived: Sequence[str] | None = None,
    advanced: Sequence[str] | None = None,
    details: Mapping[str, Any] | None = None,
    record_telemetry: bool = False,
    skip_write_if_unchanged: bool = False,
    heartbeat_minutes: int | None = None,
    run_id: str | None = None,
    trigger: str | None = None,
) -> dict[str, Any]:
    """Update data/status/<contour>.json preserving failure history and success timestamps."""
    if contour not in ALLOWED_CONTOURS:
        raise ValueError(f"Unsupported contour: {contour!r}")
    if status not in ALLOWED_STATUS_LEVELS:
        raise ValueError(f"Unsupported status level: {status!r}")
    if source_state not in ALLOWED_SOURCE_STATES:
        raise ValueError(f"Unsupported source_state: {source_state!r}")

    status_path = data_dir / "status" / f"{contour}.json"
    prev = read_json(status_path)
    prev_map = prev if isinstance(prev, Mapping) else {}

    checked_iso = format_iso(checked_at)
    prev_failures = prev_map.get("consecutive_failures")
    failures_int = prev_failures if isinstance(prev_failures, int) and prev_failures >= 0 else 0

    if (
        skip_write_if_unchanged
        and isinstance(prev, Mapping)
        and _is_same_kyiv_day_clean_noop(
            prev_map,
            status=status,
            source_state=source_state,
            checked_at=checked_at,
            data_changed=data_changed,
            failures_int=failures_int,
            heartbeat_minutes=heartbeat_minutes,
        )
    ):
        return dict(prev_map)

    if status == "ok":
        consecutive_failures = 0
        last_success_at: str | None = checked_iso
        last_error: str | None = None
    else:
        consecutive_failures = failures_int + 1
        prev_success = prev_map.get("last_success_at")
        last_success_at = prev_success if isinstance(prev_success, str) else None
        last_error = error or (
            prev_map.get("last_error") if isinstance(prev_map.get("last_error"), str) else None
        )

    if data_changed:
        last_data_change_at: str | None = checked_iso
    else:
        prev_change = prev_map.get("last_data_change_at")
        last_data_change_at = prev_change if isinstance(prev_change, str) else None

    payload: dict[str, Any] = {
        "schema_version": schema_version,
        "contour": contour,
        "status": status,
        "last_checked_at": checked_iso,
        "last_success_at": last_success_at,
        "last_data_change_at": last_data_change_at,
        "source_state": source_state,
        "consecutive_failures": consecutive_failures,
        "last_error": last_error,
    }

    resolved_details: dict[str, Any] | None = dict(details) if details is not None else None
    if source_state == "maintenance":
        prev_details_raw = prev_map.get("details")
        prev_details_map = prev_details_raw if isinstance(prev_details_raw, Mapping) else {}
        prev_since = prev_details_map.get("maintenance_since")
        maint_since = (
            prev_since
            if prev_map.get("source_state") == "maintenance"
            and isinstance(prev_since, str)
            and prev_since
            else checked_iso
        )
        if resolved_details is None:
            resolved_details = {}
        resolved_details.setdefault("maintenance_since", maint_since)

    if last_rollover_date is not None:
        payload["last_rollover_date"] = last_rollover_date.isoformat()
    if archived is not None:
        payload["archived"] = list(archived)
    if advanced is not None:
        payload["advanced"] = list(advanced)
    if resolved_details is not None:
        payload["details"] = resolved_details

    atomic_write_json(status_path, payload)
    if record_telemetry:
        append_run_telemetry(
            data_dir,
            contour,
            status=status,
            source_state=source_state,
            checked_at=checked_at,
            data_changed=data_changed,
            details=resolved_details,
            error=error,
            run_id=run_id,
            trigger=trigger,
        )
    return payload


def update_unrecognized_addresses(
    data_dir: Path,
    observations: Sequence[UnrecognizedObservation],
    *,
    schema_version: str,
    updated_at: datetime,
    max_examples: int = 10,
) -> dict[str, Any]:
    """Merge unrecognized street observations into data/status/unrecognized-addresses.json."""
    target = data_dir / "status" / "unrecognized-addresses.json"
    existing = read_json(target)
    existing_items = existing.get("items", []) if isinstance(existing, Mapping) else []

    by_key: dict[tuple[str, str], dict[str, Any]] = {}
    for item in existing_items:
        if isinstance(item, Mapping):
            key = (str(item["settlement_id"]), str(item["raw_street"]))
            by_key[key] = {
                "settlement_id": str(item["settlement_id"]),
                "settlement": str(item["settlement"]),
                "raw_street": str(item["raw_street"]),
                "example_houses": list(item.get("example_houses", [])),
                "first_seen_at": str(item["first_seen_at"]),
                "last_seen_at": str(item["last_seen_at"]),
                "occurrences": int(item.get("occurrences", 1)),
            }

    now_iso = format_iso(updated_at)
    for obs in observations:
        key = (obs.settlement_id, obs.raw_street)
        entry = by_key.get(key)
        if entry is None:
            houses = sorted(set(obs.houses))[:max_examples]
            by_key[key] = {
                "settlement_id": obs.settlement_id,
                "settlement": obs.settlement,
                "raw_street": obs.raw_street,
                "example_houses": houses,
                "first_seen_at": now_iso,
                "last_seen_at": now_iso,
                "occurrences": 1,
            }
        else:
            merged_houses = sorted(set(entry["example_houses"]) | set(obs.houses))[:max_examples]
            entry["settlement"] = obs.settlement
            entry["example_houses"] = merged_houses
            entry["last_seen_at"] = now_iso
            entry["occurrences"] = int(entry["occurrences"]) + 1

    sorted_items = sorted(
        by_key.values(),
        key=lambda row: (
            -int(row["occurrences"]),
            str(row["settlement_id"]),
            str(row["raw_street"]),
        ),
    )
    payload: dict[str, Any] = {
        "schema_version": schema_version,
        "updated_at": now_iso,
        "items": sorted_items,
    }
    atomic_write_json(target, payload)
    return payload

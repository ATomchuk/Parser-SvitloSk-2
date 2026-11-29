"""Health status writers for pipeline contours and unrecognized addresses."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import date, datetime
from pathlib import Path
from typing import Any, Literal

from src.core.clock import format_iso
from src.core.http import SourceState
from src.core.storage import atomic_write_json, read_json

ContourName = Literal["emergency", "planned", "gpv-today", "gpv-tomorrow", "rollover"]
StatusLevel = Literal["ok", "degraded", "attention", "error"]

ALLOWED_CONTOURS: frozenset[str] = frozenset(
    {"emergency", "planned", "gpv-today", "gpv-tomorrow", "rollover"}
)
ALLOWED_STATUS_LEVELS: frozenset[str] = frozenset({"ok", "degraded", "attention", "error"})
ALLOWED_SOURCE_STATES: frozenset[str | None] = frozenset(
    {"ok", "empty", "blocked", "layout_changed", "http_error", None}
)


@dataclass(frozen=True, slots=True)
class UnrecognizedObservation:
    """Single occurrence of an unmatched street within a known settlement."""

    settlement_id: str
    settlement: str
    raw_street: str
    houses: tuple[str, ...] = ()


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

    if last_rollover_date is not None:
        payload["last_rollover_date"] = last_rollover_date.isoformat()
    if archived is not None:
        payload["archived"] = list(archived)
    if advanced is not None:
        payload["advanced"] = list(advanced)
    if details is not None:
        payload["details"] = dict(details)

    atomic_write_json(status_path, payload)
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

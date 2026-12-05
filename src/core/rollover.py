"""Idempotent, self-healing daily rollover for showcase slices and retention pruning."""

from __future__ import annotations

import copy
import json
import re
import shutil
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Any, Literal
from zoneinfo import ZoneInfo

from src.core.analytics import (
    build_daily_stats,
    build_waiting_stats_placeholders,
    build_weekly_stats,
)
from src.core.clock import KYIV_TZ, Clock, SystemClock, day_bounds, ensure_aware, format_iso
from src.core.config import AppConfig
from src.core.constants import ALL_LIGHT_GRID_48 as ALL_LIGHT_GRID_48
from src.core.constants import SUBQUEUE_IDS as SUBQUEUE_IDS
from src.core.status import StatusLevel, update_contour_status
from src.core.storage import (
    atomic_write_json,
    read_json,
    refresh_manifest,
    write_json_if_changed,
)


@dataclass(frozen=True, slots=True)
class RolloverResult:
    """Summary of a rollover or ensure_rollover invocation."""

    target_date: date
    rolled_over: bool
    archived: tuple[str, ...]
    advanced: tuple[str, ...]
    pruned: tuple[str, ...]


def build_empty_address_slice(
    dataset: Literal["emergency", "planned"],
    slice_name: Literal["today", "tomorrow", "upcoming"],
    *,
    target_date: date | None,
    horizon: tuple[date, date] | None,
    generated_at: datetime,
    source_url: str,
    schema_version: str = "1.0",
    status: str = "waiting",
) -> dict[str, Any]:
    """Construct a schema-valid empty emergency or planned address slice."""
    payload: dict[str, Any] = {
        "schema_version": schema_version,
        "dataset": dataset,
        "slice": slice_name,
        "date": None
        if slice_name == "upcoming"
        else (target_date.isoformat() if target_date else None),
        "generated_at": format_iso(generated_at),
        "source_url": source_url,
        "status": status,
        "events": [],
        "summary": {
            "total_events": 0,
            "active_or_upcoming": 0,
            "affected_settlements": 0,
        },
    }
    if slice_name == "upcoming":
        if horizon is None:
            raise ValueError("upcoming slice requires horizon=(from_date, to_date)")
        payload["date"] = None
        payload["horizon"] = {
            "from": horizon[0].isoformat(),
            "to": horizon[1].isoformat(),
        }
    elif target_date is None:
        raise ValueError(f"{slice_name} slice requires target_date")
    return payload


def build_empty_gpv_slice(
    slice_name: Literal["today", "tomorrow"],
    *,
    target_date: date,
    generated_at: datetime,
    source_url: str,
    schema_version: str = "1.0",
    status: str = "waiting",
) -> dict[str, Any]:
    """Construct a schema-valid empty GPV slice with 12 all-light 48-slot subqueues."""
    return {
        "schema_version": schema_version,
        "dataset": "gpv",
        "slice": slice_name,
        "date": target_date.isoformat(),
        "status": status,
        "revision": 0,
        "generated_at": format_iso(generated_at),
        "source_url": source_url,
        "subqueues": {sq: {"intervals": [], "grid_48": ALL_LIGHT_GRID_48} for sq in SUBQUEUE_IDS},
    }


def compute_address_summary(events: Sequence[Mapping[str, Any]]) -> dict[str, int]:
    """Compute address-slice summary counts matching address-slice.schema.json."""
    active_or_upcoming = 0
    settlements: set[str] = set()
    for event in events:
        if event.get("state") in {"active", "upcoming"}:
            active_or_upcoming += 1
        territory = event.get("territory")
        if isinstance(territory, Mapping):
            settlement_id = territory.get("settlement_id")
            if isinstance(settlement_id, str) and settlement_id:
                settlements.add(settlement_id)
    return {
        "total_events": len(events),
        "active_or_upcoming": active_or_upcoming,
        "affected_settlements": len(settlements),
    }


def _event_bounds(
    event: Mapping[str, Any], tz: ZoneInfo
) -> tuple[datetime, datetime | None] | None:
    raw_start = event.get("starts_at")
    if not isinstance(raw_start, str) or not raw_start:
        return None
    starts_at = ensure_aware(datetime.fromisoformat(raw_start), tz)
    raw_end = event.get("ends_at")
    ends_at: datetime | None = None
    if isinstance(raw_end, str) and raw_end:
        ends_at = ensure_aware(datetime.fromisoformat(raw_end), tz)
    return starts_at, ends_at


def _event_intersects_window(
    event: Mapping[str, Any],
    window_start: datetime,
    window_end: datetime,
    tz: ZoneInfo,
) -> bool:
    bounds = _event_bounds(event, tz)
    if bounds is None:
        return False
    starts_at, ends_at = bounds
    if ends_at is None:
        return starts_at < window_end
    if ends_at <= starts_at:
        return window_start <= starts_at < window_end
    return starts_at < window_end and ends_at > window_start


def filter_events_for_day(
    events: Sequence[Mapping[str, Any]],
    target_date: date,
    tz: ZoneInfo = KYIV_TZ,
) -> list[dict[str, Any]]:
    """Return deep copies of events whose interval intersects target_date in tz."""
    day_start, day_end = day_bounds(target_date, tz)
    return [
        copy.deepcopy(dict(ev))
        for ev in events
        if _event_intersects_window(ev, day_start, day_end, tz)
    ]


def filter_events_for_horizon(
    events: Sequence[Mapping[str, Any]],
    horizon_from: date,
    horizon_to: date,
    tz: ZoneInfo = KYIV_TZ,
) -> list[dict[str, Any]]:
    """Return deep copies of events intersecting [horizon_from, horizon_to] in tz."""
    if horizon_to < horizon_from:
        return []
    win_start, _ = day_bounds(horizon_from, tz)
    _, win_end = day_bounds(horizon_to, tz)
    return [
        copy.deepcopy(dict(ev))
        for ev in events
        if _event_intersects_window(ev, win_start, win_end, tz)
    ]


def _parse_iso_date_stem(stem: str) -> date | None:
    try:
        return date.fromisoformat(stem)
    except ValueError:
        return None


_ISO_WEEK_STEM_RE = re.compile(r"^(\d{4})-W(\d{2})$")


def _parse_iso_week_stem(stem: str) -> tuple[int, int] | None:
    match = _ISO_WEEK_STEM_RE.fullmatch(stem)
    if match is None:
        return None
    year = int(match.group(1))
    week = int(match.group(2))
    try:
        date.fromisocalendar(year, week, 1)
    except ValueError:
        return None
    return year, week


def prune_retention(
    data_dir: Path,
    target_date: date,
    *,
    archive_days: int,
    operational_days: int,
    operational_dir: Path | None = None,
    daily_archive_datasets: Sequence[str] = ("emergency", "planned", "gpv"),
    stats_days: int | None = None,
    stats_weekly_weeks: int | None = None,
) -> list[str]:
    """Delete archive .json and operational raw/revisions/runs older than retention window."""
    pruned: list[str] = []
    archive_cutoff = target_date - timedelta(days=archive_days)
    for dataset in daily_archive_datasets:
        ds_dir = data_dir / "archive" / dataset
        if not ds_dir.is_dir():
            continue
        for item in sorted(ds_dir.glob("*.json")):
            stem_date = _parse_iso_date_stem(item.stem)
            if stem_date is not None and stem_date < archive_cutoff:
                item.unlink()
                pruned.append(item.relative_to(data_dir).as_posix())

    if stats_days is not None:
        stats_cutoff = target_date - timedelta(days=stats_days)
        stats_dir = data_dir / "archive" / "stats"
        if stats_dir.is_dir():
            for item in sorted(stats_dir.glob("*.json")):
                stem_date = _parse_iso_date_stem(item.stem)
                if stem_date is not None and stem_date < stats_cutoff:
                    item.unlink()
                    pruned.append(item.relative_to(data_dir).as_posix())

    if stats_weekly_weeks is not None:
        weekly_cutoff = target_date - timedelta(weeks=stats_weekly_weeks)
        weekly_dir = data_dir / "archive" / "stats" / "weekly"
        if weekly_dir.is_dir():
            for item in sorted(weekly_dir.glob("*.json")):
                parsed_week = _parse_iso_week_stem(item.stem)
                if parsed_week is not None:
                    week_monday = date.fromisocalendar(parsed_week[0], parsed_week[1], 1)
                    if week_monday < weekly_cutoff:
                        item.unlink()
                        pruned.append(item.relative_to(data_dir).as_posix())

    op_cutoff = target_date - timedelta(days=operational_days)
    for bucket in ("raw", "revisions"):
        bucket_dir = data_dir / "operational" / bucket
        if not bucket_dir.is_dir():
            continue
        for subdir in sorted(bucket_dir.iterdir()):
            if not subdir.is_dir():
                continue
            dir_date = _parse_iso_date_stem(subdir.name)
            if dir_date is not None and dir_date < op_cutoff:
                shutil.rmtree(subdir)
                pruned.append(subdir.relative_to(data_dir).as_posix())

    telemetry_dir = data_dir / "operational" / "telemetry"
    if telemetry_dir.is_dir():
        for item in sorted(telemetry_dir.glob("*.jsonl")):
            stem_date = _parse_iso_date_stem(item.stem)
            if stem_date is not None and stem_date < archive_cutoff:
                item.unlink()
                pruned.append(item.relative_to(data_dir).as_posix())

    if operational_dir is not None and operational_dir.is_dir():
        for item in sorted(operational_dir.glob("*.jsonl")):
            stem_date = _parse_iso_date_stem(item.stem)
            if stem_date is not None and stem_date < op_cutoff:
                item.unlink()
                pruned.append(item.as_posix())

    return pruned


def _recompute_subqueues_summary(
    items: Sequence[Mapping[str, Any]],
    prev_summary: Any,
) -> dict[str, Any]:
    street_renamed = 0
    mass_changes: list[Any] = []
    if isinstance(prev_summary, Mapping):
        raw_sr = prev_summary.get("street_renamed", 0)
        if isinstance(raw_sr, int):
            street_renamed = raw_sr
        raw_mc = prev_summary.get("mass_changes", [])
        if isinstance(raw_mc, list):
            mass_changes = list(raw_mc)
    return {
        "total_events": len(items),
        "subqueue_changed": sum(1 for it in items if it.get("change_type") == "subqueue_changed"),
        "added": sum(1 for it in items if it.get("change_type") == "added"),
        "removed": sum(1 for it in items if it.get("change_type") == "removed"),
        "street_renamed": street_renamed,
        "mass_changes": mass_changes,
    }


def prune_subqueues_history(
    data_dir: Path,
    target_date: date,
    *,
    changes_window_days: int = 30,
    archive_days: int = 30,
    now: datetime,
) -> tuple[bool, list[str]]:
    """Prune stale changes.json entries (keeping pinned latest batch) and old subqueue archives."""
    changes_changed = False
    changes_path = data_dir / "subqueues" / "changes.json"
    changes_payload = read_json(changes_path)
    if isinstance(changes_payload, Mapping) and isinstance(changes_payload.get("items"), list):
        latest_ref = changes_payload.get("latest_reference_version")
        policy = changes_payload.get("retention_policy")
        pinned = (
            bool(policy.get("pinned_latest_batch_if_stale", True))
            if isinstance(policy, Mapping)
            else True
        )
        cutoff = target_date - timedelta(days=changes_window_days)
        raw_items = [it for it in changes_payload["items"] if isinstance(it, Mapping)]
        kept_items: list[dict[str, Any]] = []
        for item in raw_items:
            raw_det = item.get("detected_at")
            raw_ref = item.get("reference_version")
            item_date: date | None = None
            if isinstance(raw_det, str) and len(raw_det) >= 10:
                item_date = _parse_iso_date_stem(raw_det[:10])
            if item_date is None and isinstance(raw_ref, str) and len(raw_ref) >= 10:
                item_date = _parse_iso_date_stem(raw_ref[:10])

            is_pinned_latest = (
                pinned
                and isinstance(latest_ref, str)
                and bool(latest_ref)
                and raw_ref == latest_ref
            )
            if item_date is None or item_date >= cutoff or is_pinned_latest:
                kept_items.append(copy.deepcopy(dict(item)))

        if len(kept_items) != len(raw_items):
            updated = copy.deepcopy(dict(changes_payload))
            updated["generated_at"] = format_iso(ensure_aware(now))
            updated["items"] = kept_items
            updated["summary"] = _recompute_subqueues_summary(
                kept_items, changes_payload.get("summary")
            )
            changes_changed = write_json_if_changed(
                changes_path, updated, ignore_keys=frozenset({"generated_at"})
            )

    pruned_archives: list[str] = []
    archive_dir = data_dir / "archive" / "subqueues"
    if archive_dir.is_dir():
        candidates: list[tuple[date, str, Path]] = []
        for arch_file in archive_dir.glob("*.json.gz"):
            prefix = arch_file.name.split("_", 1)[0]
            parsed_date = _parse_iso_date_stem(prefix)
            if parsed_date is not None:
                candidates.append((parsed_date, arch_file.name, arch_file))
        candidates.sort(key=lambda row: (row[0], row[1]), reverse=True)
        archive_cutoff = target_date - timedelta(days=archive_days)
        for idx, (file_date, _name, path) in enumerate(candidates):
            if idx < 2:
                continue
            if file_date < archive_cutoff:
                path.unlink()
                pruned_archives.append(path.relative_to(data_dir).as_posix())

    return changes_changed, pruned_archives


def _archive_today_slice(
    data_dir: Path,
    dataset: Literal["emergency", "planned", "gpv"],
    payload: Mapping[str, Any] | None,
    fallback_date: date,
    archived_paths: list[str],
) -> None:
    if not isinstance(payload, Mapping):
        return
    raw_date = payload.get("date")
    slice_date = _parse_iso_date_stem(raw_date) if isinstance(raw_date, str) else None
    archive_date = slice_date or fallback_date
    archive_path = data_dir / "archive" / dataset / f"{archive_date.isoformat()}.json"
    if not archive_path.is_file():
        atomic_write_json(archive_path, dict(payload))
        archived_paths.append(archive_path.relative_to(data_dir).as_posix())


def _dedupe_events(events: Sequence[Mapping[str, Any]]) -> list[dict[str, Any]]:
    seen_ids: set[str] = set()
    result: list[dict[str, Any]] = []
    for ev in events:
        ev_id = ev.get("event_id")
        if isinstance(ev_id, str) and ev_id:
            if ev_id in seen_ids:
                continue
            seen_ids.add(ev_id)
        result.append(copy.deepcopy(dict(ev)))
    return result


def _advance_address_dataset(
    data_dir: Path,
    dataset: Literal["emergency", "planned"],
    step_date: date,
    *,
    now: datetime,
    config: AppConfig,
    tz: ZoneInfo,
    archived_paths: list[str],
) -> list[str]:
    ds_dir = data_dir / dataset
    today_path = ds_dir / "today.json"
    tomorrow_path = ds_dir / "tomorrow.json"
    upcoming_path = ds_dir / "upcoming.json"
    source_url = config.sources.shutdown_page
    schema_version = config.project.schema_version

    old_today = read_json(today_path)
    old_tomorrow = read_json(tomorrow_path)
    old_upcoming = read_json(upcoming_path) if dataset == "planned" else None

    _archive_today_slice(
        data_dir,
        dataset,
        old_today if isinstance(old_today, Mapping) else None,
        step_date - timedelta(days=1),
        archived_paths,
    )

    now_iso = format_iso(now, tz)
    next_day = step_date + timedelta(days=1)

    # Promote old tomorrow (if matching step_date) + carry-over intersecting events from old today.
    today_candidates: list[dict[str, Any]] = []
    today_status = "waiting"
    today_source_url = source_url

    if isinstance(old_tomorrow, Mapping) and old_tomorrow.get("date") == step_date.isoformat():
        raw_events = old_tomorrow.get("events", [])
        if isinstance(raw_events, list):
            today_candidates.extend(filter_events_for_day(raw_events, step_date, tz))
        if isinstance(old_tomorrow.get("status"), str):
            today_status = str(old_tomorrow["status"])
        if isinstance(old_tomorrow.get("source_url"), str):
            today_source_url = str(old_tomorrow["source_url"])

    if isinstance(old_today, Mapping):
        old_today_events = old_today.get("events", [])
        if isinstance(old_today_events, list):
            carry = filter_events_for_day(old_today_events, step_date, tz)
            today_candidates.extend(carry)
            if carry and today_status == "waiting":
                today_status = "ok"

    new_today_events = _dedupe_events(today_candidates)
    new_today = build_empty_address_slice(
        dataset,
        "today",
        target_date=step_date,
        horizon=None,
        generated_at=now,
        source_url=today_source_url,
        schema_version=schema_version,
        status=today_status,
    )
    new_today["events"] = new_today_events
    new_today["summary"] = compute_address_summary(new_today_events)
    new_today["generated_at"] = now_iso
    write_json_if_changed(today_path, new_today, ignore_keys=frozenset({"generated_at"}))
    advanced = [today_path.relative_to(data_dir).as_posix()]

    # Build new tomorrow slice (D+1 relative to step_date).
    tomorrow_candidates: list[dict[str, Any]] = []
    tomorrow_status = "ok" if dataset == "emergency" else "waiting"
    tomorrow_source_url = source_url
    if isinstance(old_upcoming, Mapping):
        up_events = old_upcoming.get("events", [])
        if isinstance(up_events, list):
            tomorrow_candidates.extend(filter_events_for_day(up_events, next_day, tz))
        if isinstance(old_upcoming.get("status"), str) and tomorrow_candidates:
            tomorrow_status = str(old_upcoming["status"])
        if isinstance(old_upcoming.get("source_url"), str):
            tomorrow_source_url = str(old_upcoming["source_url"])

    if isinstance(old_tomorrow, Mapping) and old_tomorrow.get("date") == next_day.isoformat():
        # Already matches next_day (should not happen in normal step, kept defensive).
        raw_tm = old_tomorrow.get("events", [])
        if isinstance(raw_tm, list):
            tomorrow_candidates.extend(filter_events_for_day(raw_tm, next_day, tz))

    new_tomorrow_events = _dedupe_events(tomorrow_candidates)
    new_tomorrow = build_empty_address_slice(
        dataset,
        "tomorrow",
        target_date=next_day,
        horizon=None,
        generated_at=now,
        source_url=tomorrow_source_url,
        schema_version=schema_version,
        status=tomorrow_status,
    )
    new_tomorrow["events"] = new_tomorrow_events
    new_tomorrow["summary"] = compute_address_summary(new_tomorrow_events)
    new_tomorrow["generated_at"] = now_iso
    write_json_if_changed(tomorrow_path, new_tomorrow, ignore_keys=frozenset({"generated_at"}))
    advanced.append(tomorrow_path.relative_to(data_dir).as_posix())

    if dataset == "planned":
        horizon_from = step_date + timedelta(days=2)
        horizon_to = step_date + timedelta(days=config.outages.planned_horizon_days)
        up_candidates: list[dict[str, Any]] = []
        up_status = "waiting"
        up_source_url = source_url
        if isinstance(old_upcoming, Mapping):
            raw_up = old_upcoming.get("events", [])
            if isinstance(raw_up, list):
                up_candidates = filter_events_for_horizon(raw_up, horizon_from, horizon_to, tz)
            if isinstance(old_upcoming.get("status"), str) and up_candidates:
                up_status = str(old_upcoming["status"])
            if isinstance(old_upcoming.get("source_url"), str):
                up_source_url = str(old_upcoming["source_url"])

        new_upcoming = build_empty_address_slice(
            "planned",
            "upcoming",
            target_date=None,
            horizon=(horizon_from, horizon_to),
            generated_at=now,
            source_url=up_source_url,
            schema_version=schema_version,
            status=up_status,
        )
        new_upcoming["events"] = _dedupe_events(up_candidates)
        new_upcoming["summary"] = compute_address_summary(new_upcoming["events"])
        new_upcoming["generated_at"] = now_iso
        write_json_if_changed(upcoming_path, new_upcoming, ignore_keys=frozenset({"generated_at"}))
        advanced.append(upcoming_path.relative_to(data_dir).as_posix())

    return advanced


def _advance_gpv_dataset(
    data_dir: Path,
    step_date: date,
    *,
    now: datetime,
    config: AppConfig,
    tz: ZoneInfo,
    archived_paths: list[str],
) -> list[str]:
    gpv_dir = data_dir / "gpv"
    today_path = gpv_dir / "today.json"
    tomorrow_path = gpv_dir / "tomorrow.json"
    source_url = config.sources.gpv_page
    schema_version = config.project.schema_version

    old_today = read_json(today_path)
    old_tomorrow = read_json(tomorrow_path)

    _archive_today_slice(
        data_dir,
        "gpv",
        old_today if isinstance(old_today, Mapping) else None,
        step_date - timedelta(days=1),
        archived_paths,
    )

    now_iso = format_iso(now, tz)
    if isinstance(old_tomorrow, Mapping) and old_tomorrow.get("date") == step_date.isoformat():
        new_today = copy.deepcopy(dict(old_tomorrow))
        new_today["slice"] = "today"
        new_today["generated_at"] = now_iso
    else:
        new_today = build_empty_gpv_slice(
            "today",
            target_date=step_date,
            generated_at=now,
            source_url=source_url,
            schema_version=schema_version,
            status="waiting",
        )
    write_json_if_changed(today_path, new_today, ignore_keys=frozenset({"generated_at"}))

    new_tomorrow = build_empty_gpv_slice(
        "tomorrow",
        target_date=step_date + timedelta(days=1),
        generated_at=now,
        source_url=source_url,
        schema_version=schema_version,
        status="waiting",
    )
    write_json_if_changed(tomorrow_path, new_tomorrow, ignore_keys=frozenset({"generated_at"}))
    return [
        today_path.relative_to(data_dir).as_posix(),
        tomorrow_path.relative_to(data_dir).as_posix(),
    ]


def _initialize_showcase(
    data_dir: Path,
    target_date: date,
    *,
    now: datetime,
    config: AppConfig,
) -> list[str]:
    schema_version = config.project.schema_version
    tomorrow_date = target_date + timedelta(days=1)
    horizon = (
        target_date + timedelta(days=2),
        target_date + timedelta(days=config.outages.planned_horizon_days),
    )

    targets: list[tuple[Path, dict[str, Any]]] = [
        (
            data_dir / "emergency" / "today.json",
            build_empty_address_slice(
                "emergency",
                "today",
                target_date=target_date,
                horizon=None,
                generated_at=now,
                source_url=config.sources.shutdown_page,
                schema_version=schema_version,
            ),
        ),
        (
            data_dir / "emergency" / "tomorrow.json",
            build_empty_address_slice(
                "emergency",
                "tomorrow",
                target_date=tomorrow_date,
                horizon=None,
                generated_at=now,
                source_url=config.sources.shutdown_page,
                schema_version=schema_version,
                status="ok",
            ),
        ),
        (
            data_dir / "planned" / "today.json",
            build_empty_address_slice(
                "planned",
                "today",
                target_date=target_date,
                horizon=None,
                generated_at=now,
                source_url=config.sources.shutdown_page,
                schema_version=schema_version,
            ),
        ),
        (
            data_dir / "planned" / "tomorrow.json",
            build_empty_address_slice(
                "planned",
                "tomorrow",
                target_date=tomorrow_date,
                horizon=None,
                generated_at=now,
                source_url=config.sources.shutdown_page,
                schema_version=schema_version,
            ),
        ),
        (
            data_dir / "planned" / "upcoming.json",
            build_empty_address_slice(
                "planned",
                "upcoming",
                target_date=None,
                horizon=horizon,
                generated_at=now,
                source_url=config.sources.shutdown_page,
                schema_version=schema_version,
            ),
        ),
        (
            data_dir / "gpv" / "today.json",
            build_empty_gpv_slice(
                "today",
                target_date=target_date,
                generated_at=now,
                source_url=config.sources.gpv_page,
                schema_version=schema_version,
            ),
        ),
        (
            data_dir / "gpv" / "tomorrow.json",
            build_empty_gpv_slice(
                "tomorrow",
                target_date=tomorrow_date,
                generated_at=now,
                source_url=config.sources.gpv_page,
                schema_version=schema_version,
            ),
        ),
    ]

    daily_stats_ph, weekly_stats_ph = build_waiting_stats_placeholders(
        community_id=config.community.community_id,
        generated_at=now,
        tz=ZoneInfo(config.project.timezone),
        schema_version=schema_version,
    )
    targets.extend(
        [
            (data_dir / "stats" / "daily.json", daily_stats_ph),
            (data_dir / "stats" / "weekly.json", weekly_stats_ph),
        ]
    )

    advanced: list[str] = []
    for file_path, payload in targets:
        write_json_if_changed(
            file_path, payload, ignore_keys=frozenset({"generated_at", "finalized_at"})
        )
        advanced.append(file_path.relative_to(data_dir).as_posix())
    return advanced


def _last_completed_iso_week(effective_date: date) -> tuple[int, int]:
    prev_sunday = effective_date - timedelta(days=effective_date.weekday() + 1)
    iso = prev_sunday.isocalendar()
    return iso.year, iso.week


def _read_archive_safe(path: Path) -> tuple[Mapping[str, Any] | None, bool]:
    if not path.is_file():
        return None, False
    try:
        loaded = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return None, True
    if not isinstance(loaded, Mapping):
        return None, True
    return loaded, False


def _available_raw_archive_dates(data_dir: Path) -> set[date]:
    dates: set[date] = set()
    for ds in ("emergency", "planned", "gpv"):
        ds_dir = data_dir / "archive" / ds
        if not ds_dir.is_dir():
            continue
        for item in ds_dir.glob("*.json"):
            parsed = _parse_iso_date_stem(item.stem)
            if parsed is not None:
                dates.add(parsed)
    return dates


def finalize_daily_stats(
    data_dir: Path,
    day: date,
    *,
    config: AppConfig,
    now: datetime,
    tz: ZoneInfo,
    write_showcase_daily: bool,
) -> tuple[bool, bool, bool]:
    """Compute and persist daily stats from raw D-1 archives without altering raw slices."""
    day_iso = day.isoformat()
    em_path = data_dir / "archive" / "emergency" / f"{day_iso}.json"
    pl_path = data_dir / "archive" / "planned" / f"{day_iso}.json"
    gpv_path = data_dir / "archive" / "gpv" / f"{day_iso}.json"

    em_payload, em_corrupt = _read_archive_safe(em_path)
    pl_payload, pl_corrupt = _read_archive_safe(pl_path)
    gpv_payload, gpv_corrupt = _read_archive_safe(gpv_path)
    if em_corrupt or pl_corrupt or gpv_corrupt:
        return False, False, True

    missing_raw = any(not p.is_file() for p in (em_path, pl_path, gpv_path))
    stats_payload = build_daily_stats(
        day,
        community_id=config.community.community_id,
        generated_at=now,
        emergency_slice=em_payload,
        planned_slice=pl_payload,
        gpv_slice=gpv_payload,
        tz=tz,
        schema_version=config.project.schema_version,
        is_final=True,
        finalized_at=now,
    )
    ignore = frozenset({"generated_at", "finalized_at"})
    arch_changed = write_json_if_changed(
        data_dir / "archive" / "stats" / f"{day_iso}.json",
        stats_payload,
        ignore_keys=ignore,
    )
    showcase_changed = False
    if write_showcase_daily:
        showcase_changed = write_json_if_changed(
            data_dir / "stats" / "daily.json",
            stats_payload,
            ignore_keys=ignore,
        )
    return arch_changed or showcase_changed, missing_raw, False


def finalize_weekly_stats(
    data_dir: Path,
    iso_year: int,
    iso_week: int,
    *,
    config: AppConfig,
    now: datetime,
    tz: ZoneInfo,
    write_showcase_weekly: bool,
    reference_date: date,
) -> tuple[bool, bool]:
    """Compute and persist ISO-week stats from raw archives, respecting frozen weeks."""
    monday = date.fromisocalendar(iso_year, iso_week, 1)
    week_id = f"{iso_year:04d}-W{iso_week:02d}"
    archive_path = data_dir / "archive" / "stats" / "weekly" / f"{week_id}.json"
    showcase_path = data_dir / "stats" / "weekly.json"
    freeze_cutoff = reference_date - timedelta(days=config.retention.archive_days)
    is_frozen_window = monday < freeze_cutoff
    ignore = frozenset({"generated_at", "finalized_at"})

    if is_frozen_window and archive_path.is_file():
        existing = read_json(archive_path)
        if isinstance(existing, Mapping):
            period = existing.get("period")
            if isinstance(period, Mapping) and period.get("recompute_frozen") is True:
                showcase_changed = False
                if write_showcase_weekly and not showcase_path.is_file():
                    showcase_changed = write_json_if_changed(
                        showcase_path, existing, ignore_keys=ignore
                    )
                return showcase_changed, False

    raw_archives: dict[date, dict[str, Mapping[str, Any] | None]] = {}
    for offset in range(7):
        day = monday + timedelta(days=offset)
        day_iso = day.isoformat()
        em_payload, em_corrupt = _read_archive_safe(
            data_dir / "archive" / "emergency" / f"{day_iso}.json"
        )
        pl_payload, pl_corrupt = _read_archive_safe(
            data_dir / "archive" / "planned" / f"{day_iso}.json"
        )
        gpv_payload, gpv_corrupt = _read_archive_safe(
            data_dir / "archive" / "gpv" / f"{day_iso}.json"
        )
        if em_corrupt or pl_corrupt or gpv_corrupt:
            return False, True
        if em_payload is not None or pl_payload is not None or gpv_payload is not None:
            raw_archives[day] = {
                "emergency": em_payload,
                "planned": pl_payload,
                "gpv": gpv_payload,
            }

    weekly_payload = build_weekly_stats(
        iso_year,
        iso_week,
        community_id=config.community.community_id,
        generated_at=now,
        daily_raw_archives=raw_archives,
        tz=tz,
        schema_version=config.project.schema_version,
        recompute_frozen=is_frozen_window,
        finalized_at=now,
    )
    arch_changed = write_json_if_changed(archive_path, weekly_payload, ignore_keys=ignore)
    showcase_changed = False
    if write_showcase_weekly:
        showcase_changed = write_json_if_changed(showcase_path, weekly_payload, ignore_keys=ignore)
    return arch_changed or showcase_changed, False


def _stats_ready(data_dir: Path, effective_date: date, config: AppConfig) -> bool:
    if not (data_dir / "status" / "stats.json").is_file():
        return False

    raw_dates = _available_raw_archive_dates(data_dir)
    prev_day = effective_date - timedelta(days=1)
    if prev_day in raw_dates:
        if not (data_dir / "archive" / "stats" / f"{prev_day.isoformat()}.json").is_file():
            return False
        daily_showcase = read_json(data_dir / "stats" / "daily.json")
        if not (
            isinstance(daily_showcase, Mapping)
            and daily_showcase.get("date") == prev_day.isoformat()
            and daily_showcase.get("is_final") is True
        ):
            return False

    backfill_floor = effective_date - timedelta(days=config.retention.stats_days)
    for raw_day in raw_dates:
        if backfill_floor <= raw_day < effective_date and not (
            (data_dir / "archive" / "stats" / f"{raw_day.isoformat()}.json").is_file()
        ):
            return False

    wy, wn = _last_completed_iso_week(effective_date)
    monday = date.fromisocalendar(wy, wn, 1)
    week_dates = {monday + timedelta(days=offset) for offset in range(7)}
    if raw_dates & week_dates:
        week_id = f"{wy:04d}-W{wn:02d}"
        if not (data_dir / "archive" / "stats" / "weekly" / f"{week_id}.json").is_file():
            return False
        weekly_showcase = read_json(data_dir / "stats" / "weekly.json")
        if not (
            isinstance(weekly_showcase, Mapping) and weekly_showcase.get("iso_week") == week_id
        ):
            return False

    return True


def _sync_stats_for_date(
    data_dir: Path,
    effective_date: date,
    *,
    config: AppConfig,
    now: datetime,
    tz: ZoneInfo,
    finalized_days: Sequence[date] = (),
    run_id: str | None = None,
    trigger: str | None = None,
) -> bool:
    raw_dates = _available_raw_archive_dates(data_dir)
    prev_day = effective_date - timedelta(days=1)
    backfill_floor = effective_date - timedelta(days=config.retention.stats_days)

    days_to_finalize: set[date] = set(finalized_days)
    for raw_day in raw_dates:
        if backfill_floor <= raw_day < effective_date and not (
            (data_dir / "archive" / "stats" / f"{raw_day.isoformat()}.json").is_file()
        ):
            days_to_finalize.add(raw_day)
    if prev_day in raw_dates:
        days_to_finalize.add(prev_day)

    any_changed = False
    any_corrupt = False
    prev_missing_raw = False

    for day in sorted(days_to_finalize):
        is_prev = day == prev_day
        changed, missing_raw, corrupt = finalize_daily_stats(
            data_dir,
            day,
            config=config,
            now=now,
            tz=tz,
            write_showcase_daily=is_prev,
        )
        any_changed = any_changed or changed
        any_corrupt = any_corrupt or corrupt
        if is_prev and missing_raw:
            prev_missing_raw = True

    last_wy, last_wn = _last_completed_iso_week(effective_date)
    last_monday = date.fromisocalendar(last_wy, last_wn, 1)
    for week_offset in range(config.stats.weekly_recompute_weeks):
        target_monday = last_monday - timedelta(weeks=week_offset)
        iso = target_monday.isocalendar()
        week_dates = {target_monday + timedelta(days=d) for d in range(7)}
        if not (raw_dates & week_dates) and not (days_to_finalize & week_dates):
            continue
        w_changed, w_corrupt = finalize_weekly_stats(
            data_dir,
            iso.year,
            iso.week,
            config=config,
            now=now,
            tz=tz,
            write_showcase_weekly=(week_offset == 0),
            reference_date=effective_date,
        )
        any_changed = any_changed or w_changed
        any_corrupt = any_corrupt or w_corrupt

    stats_status: StatusLevel = "ok"
    stats_error: str | None = None
    if any_corrupt:
        stats_status = "error"
        stats_error = "Corrupt raw archive encountered during stats finalization"
    elif prev_missing_raw:
        stats_status = "attention"
        stats_error = f"Missing raw archive for {prev_day.isoformat()}"

    update_contour_status(
        data_dir,
        "stats",
        schema_version=config.project.schema_version,
        status=stats_status,
        source_state=None,
        checked_at=now,
        data_changed=any_changed,
        error=stats_error,
        details={
            "target_date": effective_date.isoformat(),
            "stats_day": prev_day.isoformat(),
            "missing_raw": prev_missing_raw,
        },
        record_telemetry=True,
        run_id=run_id,
        trigger=trigger,
    )
    return any_changed


def _infer_existing_today_date(data_dir: Path) -> date | None:
    dates: list[date] = []
    for rel in (
        ("emergency", "today.json"),
        ("planned", "today.json"),
        ("gpv", "today.json"),
    ):
        payload = read_json(data_dir.joinpath(*rel))
        if isinstance(payload, Mapping) and isinstance(payload.get("date"), str):
            parsed = _parse_iso_date_stem(str(payload["date"]))
            if parsed is not None:
                dates.append(parsed)
    return min(dates) if dates else None


def _all_showcase_present(data_dir: Path) -> bool:
    required_paths = (
        data_dir / "emergency" / "today.json",
        data_dir / "emergency" / "tomorrow.json",
        data_dir / "planned" / "today.json",
        data_dir / "planned" / "tomorrow.json",
        data_dir / "planned" / "upcoming.json",
        data_dir / "gpv" / "today.json",
        data_dir / "gpv" / "tomorrow.json",
        data_dir / "stats" / "daily.json",
        data_dir / "manifest.json",
    )
    return all(path.is_file() for path in required_paths)


def run_rollover(
    data_dir: Path,
    config: AppConfig,
    *,
    clock: Clock | None = None,
    target_date: date | None = None,
    operational_dir: Path | None = None,
    write_noop_status: bool = True,
    run_id: str | None = None,
    trigger: str | None = None,
) -> RolloverResult:
    """Execute idempotent daily rollover and multi-day catch-up up to target_date."""
    tz = ZoneInfo(config.project.timezone)
    active_clock = clock or SystemClock(tz=tz)
    now = ensure_aware(active_clock.now(), tz)
    effective_date = target_date or now.date()

    status_path = data_dir / "status" / "rollover.json"
    prev_status = read_json(status_path)
    last_rollover_date: date | None = None
    if isinstance(prev_status, Mapping):
        raw_last = prev_status.get("last_rollover_date")
        if isinstance(raw_last, str):
            last_rollover_date = _parse_iso_date_stem(raw_last)

    if last_rollover_date is None:
        last_rollover_date = _infer_existing_today_date(data_dir)

    if last_rollover_date == effective_date and _all_showcase_present(data_dir):
        if not _stats_ready(data_dir, effective_date, config):
            stats_changed = _sync_stats_for_date(
                data_dir,
                effective_date,
                config=config,
                now=now,
                tz=tz,
                run_id=run_id,
                trigger=trigger,
            )
            refresh_manifest(data_dir, now)
            update_contour_status(
                data_dir,
                "rollover",
                schema_version=config.project.schema_version,
                status="ok",
                source_state=None,
                checked_at=now,
                data_changed=stats_changed,
                last_rollover_date=effective_date,
                archived=[],
                advanced=[],
                run_id=run_id,
                trigger=trigger,
            )
            return RolloverResult(
                target_date=effective_date,
                rolled_over=False,
                archived=(),
                advanced=(),
                pruned=(),
            )
        if write_noop_status:
            update_contour_status(
                data_dir,
                "rollover",
                schema_version=config.project.schema_version,
                status="ok",
                source_state=None,
                checked_at=now,
                data_changed=False,
                last_rollover_date=effective_date,
                archived=[],
                advanced=[],
            )
        return RolloverResult(
            target_date=effective_date,
            rolled_over=False,
            archived=(),
            advanced=(),
            pruned=(),
        )

    if last_rollover_date is not None and last_rollover_date > effective_date:
        update_contour_status(
            data_dir,
            "rollover",
            schema_version=config.project.schema_version,
            status="attention",
            source_state=None,
            checked_at=now,
            data_changed=False,
            error=(
                f"Target date {effective_date.isoformat()} precedes "
                f"last_rollover_date {last_rollover_date.isoformat()}"
            ),
            last_rollover_date=last_rollover_date,
            archived=[],
            advanced=[],
        )
        return RolloverResult(
            target_date=effective_date,
            rolled_over=False,
            archived=(),
            advanced=(),
            pruned=(),
        )

    archived_paths: list[str] = []
    advanced_paths: list[str] = []
    finalized_days: list[date] = []

    if last_rollover_date is None:
        advanced_paths = _initialize_showcase(data_dir, effective_date, now=now, config=config)
        _sync_stats_for_date(
            data_dir,
            effective_date,
            config=config,
            now=now,
            tz=tz,
            run_id=run_id,
            trigger=trigger,
        )
    else:
        gap_days = (effective_date - last_rollover_date).days
        for offset in range(1, gap_days + 1):
            step_date = last_rollover_date + timedelta(days=offset)
            step_advanced: list[str] = []
            step_advanced.extend(
                _advance_address_dataset(
                    data_dir,
                    "emergency",
                    step_date,
                    now=now,
                    config=config,
                    tz=tz,
                    archived_paths=archived_paths,
                )
            )
            step_advanced.extend(
                _advance_address_dataset(
                    data_dir,
                    "planned",
                    step_date,
                    now=now,
                    config=config,
                    tz=tz,
                    archived_paths=archived_paths,
                )
            )
            step_advanced.extend(
                _advance_gpv_dataset(
                    data_dir,
                    step_date,
                    now=now,
                    config=config,
                    tz=tz,
                    archived_paths=archived_paths,
                )
            )
            finalized_days.append(step_date - timedelta(days=1))
            if offset == gap_days:
                advanced_paths = step_advanced

        _sync_stats_for_date(
            data_dir,
            effective_date,
            config=config,
            now=now,
            tz=tz,
            finalized_days=finalized_days,
            run_id=run_id,
            trigger=trigger,
        )

    pruned_paths = prune_retention(
        data_dir,
        effective_date,
        archive_days=config.retention.archive_days,
        operational_days=config.retention.operational_days,
        operational_dir=operational_dir,
        stats_days=config.retention.stats_days,
        stats_weekly_weeks=config.retention.stats_weekly_weeks,
    )
    changes_pruned, subq_pruned = prune_subqueues_history(
        data_dir,
        effective_date,
        changes_window_days=config.retention.subqueues_changes_days,
        archive_days=config.retention.subqueues_archive_days,
        now=now,
    )
    pruned_paths.extend(subq_pruned)
    refresh_manifest(data_dir, now)

    update_contour_status(
        data_dir,
        "rollover",
        schema_version=config.project.schema_version,
        status="ok",
        source_state=None,
        checked_at=now,
        data_changed=bool(archived_paths or advanced_paths or pruned_paths or changes_pruned),
        last_rollover_date=effective_date,
        archived=archived_paths,
        advanced=advanced_paths,
        record_telemetry=True,
        run_id=run_id,
        trigger=trigger,
    )
    return RolloverResult(
        target_date=effective_date,
        rolled_over=True,
        archived=tuple(archived_paths),
        advanced=tuple(advanced_paths),
        pruned=tuple(pruned_paths),
    )


def ensure_rollover(
    data_dir: Path,
    config: AppConfig,
    *,
    clock: Clock | None = None,
    operational_dir: Path | None = None,
) -> RolloverResult:
    """Run catch-up rollover if current Kyiv date has not yet rolled over."""
    return run_rollover(
        data_dir,
        config,
        clock=clock,
        target_date=None,
        operational_dir=operational_dir,
        write_noop_status=False,
    )

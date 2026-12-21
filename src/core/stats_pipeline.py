"""I/O pipeline for outage analytics: archive loading, subqueues registry snapshots, and sync."""

from __future__ import annotations

import json
import re
from collections.abc import Mapping, Sequence
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

from src.core.analytics import (
    SubqueuesRegistryIndex,
    build_daily_stats,
    build_subqueues_registry_index,
    build_weekly_stats,
)
from src.core.community import CommunityIndex
from src.core.config import AppConfig
from src.core.ops_analytics import build_ops_weekly_stats
from src.core.status import StatusLevel, update_contour_status
from src.core.storage import read_gzip_json, read_json, write_json_if_changed

_ISO_DATE_STEM_RE = re.compile(r"^(\d{4}-\d{2}-\d{2})$")
_SUBQUEUES_ARCHIVE_PREFIX_RE = re.compile(r"^(\d{4}-\d{2}-\d{2})(?:_|$)")


def _parse_iso_date_stem(stem: str) -> date | None:
    match = _ISO_DATE_STEM_RE.fullmatch(stem)
    if not match:
        return None
    try:
        return date.fromisoformat(match.group(1))
    except ValueError:
        return None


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


def load_settlement_to_okruh(data_dir: Path) -> dict[str, tuple[str, str]]:
    """Load settlement_id -> (okruh_id, okruh_name) mapping from community-profile.json."""
    profile_path = data_dir / "reference" / "community-profile.json"
    if not profile_path.is_file():
        return {}
    try:
        community_idx = CommunityIndex.from_file(profile_path)
    except (OSError, ValueError):
        return {}

    mapping: dict[str, tuple[str, str]] = {}
    for sid, rec in community_idx.settlement_by_id.items():
        if rec.okrug_id and rec.okrug_name:
            mapping[sid] = (rec.okrug_id, rec.okrug_name)
        elif rec.display_name.startswith("м.") or sid == "UA68040390010018125":
            mapping[sid] = ("city_center", "м. Старокостянтинів")
        else:
            mapping[sid] = (f"settlement_{sid}", rec.display_name or sid)
    return mapping


def _list_subqueues_snapshots(data_dir: Path) -> list[tuple[date, Path]]:
    candidates: list[tuple[date, Path]] = []
    archive_dir = data_dir / "archive" / "subqueues"
    if archive_dir.is_dir():
        for item in sorted(archive_dir.glob("*.json.gz")):
            match = _SUBQUEUES_ARCHIVE_PREFIX_RE.match(item.name)
            if not match:
                continue
            try:
                snap_date = date.fromisoformat(match.group(1))
            except ValueError:
                continue
            candidates.append((snap_date, item))

    live_path = data_dir / "subqueues" / "registry.json"
    if live_path.is_file():
        live_payload = read_json(live_path)
        if isinstance(live_payload, Mapping):
            raw_ref = live_payload.get("reference_version")
            live_date = _parse_iso_date_stem(raw_ref) if isinstance(raw_ref, str) else None
            if live_date is not None:
                candidates.append((live_date, live_path))
    return candidates


def _select_subqueues_snapshot_path(
    candidates: Sequence[tuple[date, Path]],
    target_date: date,
) -> Path | None:
    if not candidates:
        return None
    not_after = [pair for pair in candidates if pair[0] <= target_date]
    if not_after:
        # Prefer .json.gz archive on exact tie over live file only trivially; latest date wins
        best_date = max(pair[0] for pair in not_after)
        tied = [pair[1] for pair in not_after if pair[0] == best_date]
        return tied[-1]
    # Target predates earliest archive snapshot: fall back to earliest known snapshot
    earliest_date = min(pair[0] for pair in candidates)
    for snap_date, path in candidates:
        if snap_date == earliest_date:
            return path
    return None


def load_subqueues_registry_for_day(
    data_dir: Path,
    target_date: date,
    *,
    settlement_to_okruh: Mapping[str, tuple[str, str]] | None = None,
    cache: dict[Path, SubqueuesRegistryIndex | None] | None = None,
    snapshots: Sequence[tuple[date, Path]] | None = None,
) -> SubqueuesRegistryIndex | None:
    """Load the subqueue registry snapshot active on target_date (with optional memo cache)."""
    candidates = snapshots if snapshots is not None else _list_subqueues_snapshots(data_dir)
    selected = _select_subqueues_snapshot_path(candidates, target_date)
    if selected is None:
        return None
    if cache is not None and selected in cache:
        return cache[selected]

    payload: Any | None
    if selected.suffix == ".gz":
        try:
            payload = read_gzip_json(selected)
        except OSError:
            payload = None
    else:
        payload = read_json(selected)

    okruh_map = (
        settlement_to_okruh
        if settlement_to_okruh is not None
        else load_settlement_to_okruh(data_dir)
    )
    index = build_subqueues_registry_index(
        payload if isinstance(payload, Mapping) else None,
        settlement_to_okruh=okruh_map,
    )
    if cache is not None:
        cache[selected] = index
    return index


def load_day_telemetry(data_dir: Path, target_date: date) -> list[Mapping[str, Any]] | None:
    """Read operational/telemetry/<YYYY-MM-DD>.jsonl if present; return None when missing."""
    telemetry_path = data_dir / "operational" / "telemetry" / f"{target_date.isoformat()}.jsonl"
    if not telemetry_path.is_file():
        return None
    records: list[Mapping[str, Any]] = []
    try:
        lines = telemetry_path.read_text(encoding="utf-8").splitlines()
    except OSError:
        return None
    for line in lines:
        stripped = line.strip()
        if not stripped:
            continue
        try:
            parsed = json.loads(stripped)
        except json.JSONDecodeError:
            continue
        if isinstance(parsed, Mapping):
            records.append(parsed)
    return records


def finalize_daily_stats(
    data_dir: Path,
    day: date,
    *,
    config: AppConfig,
    now: datetime,
    tz: ZoneInfo,
    write_showcase_daily: bool,
    settlement_to_okruh: Mapping[str, tuple[str, str]] | None = None,
    registry_cache: dict[Path, SubqueuesRegistryIndex | None] | None = None,
    snapshots: Sequence[tuple[date, Path]] | None = None,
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
    okruh_map = (
        settlement_to_okruh
        if settlement_to_okruh is not None
        else load_settlement_to_okruh(data_dir)
    )
    registry_index = load_subqueues_registry_for_day(
        data_dir,
        day,
        settlement_to_okruh=okruh_map,
        cache=registry_cache,
        snapshots=snapshots,
    )
    telemetry_records = load_day_telemetry(data_dir, day)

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
        registry_index=registry_index,
        telemetry_records=telemetry_records,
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
    settlement_to_okruh: Mapping[str, tuple[str, str]] | None = None,
    registry_cache: dict[Path, SubqueuesRegistryIndex | None] | None = None,
    snapshots: Sequence[tuple[date, Path]] | None = None,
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

    okruh_map = (
        settlement_to_okruh
        if settlement_to_okruh is not None
        else load_settlement_to_okruh(data_dir)
    )
    snap_list = snapshots if snapshots is not None else _list_subqueues_snapshots(data_dir)
    cache = registry_cache if registry_cache is not None else {}

    raw_archives: dict[date, dict[str, Mapping[str, Any] | None]] = {}
    daily_registries: dict[date, SubqueuesRegistryIndex] = {}
    telemetry_by_date: dict[date, list[Mapping[str, Any]]] = {}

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
        reg = load_subqueues_registry_for_day(
            data_dir,
            day,
            settlement_to_okruh=okruh_map,
            cache=cache,
            snapshots=snap_list,
        )
        if reg is not None:
            daily_registries[day] = reg
        day_tel = load_day_telemetry(data_dir, day)
        if day_tel is not None:
            telemetry_by_date[day] = day_tel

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
        daily_registries=daily_registries or None,
        telemetry_by_date=telemetry_by_date or None,
    )
    arch_changed = write_json_if_changed(archive_path, weekly_payload, ignore_keys=ignore)
    showcase_changed = False
    if write_showcase_weekly:
        showcase_changed = write_json_if_changed(showcase_path, weekly_payload, ignore_keys=ignore)
    return arch_changed or showcase_changed, False


def finalize_ops_weekly_stats(
    data_dir: Path,
    iso_year: int,
    iso_week: int,
    *,
    config: AppConfig,
    now: datetime,
    tz: ZoneInfo,
    write_showcase_ops: bool,
) -> bool:
    """Compute and persist weekly operational analytics (ST-11) without new HTTP."""
    monday = date.fromisocalendar(iso_year, iso_week, 1)
    week_id = f"{iso_year:04d}-W{iso_week:02d}"
    archive_path = data_dir / "archive" / "stats" / "ops" / f"{week_id}.json"
    showcase_path = data_dir / "stats" / "ops-weekly.json"
    ignore = frozenset({"generated_at", "finalized_at"})

    telemetry_by_date: dict[date, list[Mapping[str, Any]]] = {}
    daily_raw_archives: dict[date, dict[str, Mapping[str, Any] | None]] = {}
    for offset in range(7):
        day = monday + timedelta(days=offset)
        day_iso = day.isoformat()
        day_tel = load_day_telemetry(data_dir, day)
        if day_tel is not None:
            telemetry_by_date[day] = day_tel
        em_payload, em_corrupt = _read_archive_safe(
            data_dir / "archive" / "emergency" / f"{day_iso}.json"
        )
        pl_payload, pl_corrupt = _read_archive_safe(
            data_dir / "archive" / "planned" / f"{day_iso}.json"
        )
        gpv_payload, gpv_corrupt = _read_archive_safe(
            data_dir / "archive" / "gpv" / f"{day_iso}.json"
        )
        if not (em_corrupt or pl_corrupt or gpv_corrupt) and (
            em_payload is not None or pl_payload is not None or gpv_payload is not None
        ):
            daily_raw_archives[day] = {
                "emergency": em_payload,
                "planned": pl_payload,
                "gpv": gpv_payload,
            }

    ops_payload = build_ops_weekly_stats(
        iso_year,
        iso_week,
        community_id=config.community.community_id,
        generated_at=now,
        telemetry_by_date=telemetry_by_date,
        daily_raw_archives=daily_raw_archives,
        tz=tz,
        schema_version=config.project.schema_version,
        finalized_at=now,
    )
    arch_changed = write_json_if_changed(archive_path, ops_payload, ignore_keys=ignore)
    showcase_changed = False
    if write_showcase_ops:
        showcase_changed = write_json_if_changed(showcase_path, ops_payload, ignore_keys=ignore)
    return arch_changed or showcase_changed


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

    okruh_map = load_settlement_to_okruh(data_dir)
    snapshots = _list_subqueues_snapshots(data_dir)
    registry_cache: dict[Path, SubqueuesRegistryIndex | None] = {}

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
            settlement_to_okruh=okruh_map,
            registry_cache=registry_cache,
            snapshots=snapshots,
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
            settlement_to_okruh=okruh_map,
            registry_cache=registry_cache,
            snapshots=snapshots,
        )
        any_changed = any_changed or w_changed
        any_corrupt = any_corrupt or w_corrupt
        ops_changed = finalize_ops_weekly_stats(
            data_dir,
            iso.year,
            iso.week,
            config=config,
            now=now,
            tz=tz,
            write_showcase_ops=(week_offset == 0),
        )
        any_changed = any_changed or ops_changed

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

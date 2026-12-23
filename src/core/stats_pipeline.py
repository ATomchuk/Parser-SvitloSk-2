"""I/O pipeline for outage analytics: archive loading, subqueues registry snapshots, and sync."""

from __future__ import annotations

import calendar
import json
import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

from src.core.analytics import (
    SubqueuesRegistryIndex,
    build_daily_stats,
    build_monthly_stats,
    build_subqueues_registry_index,
    build_weekly_stats,
    weekly_registry_dropped_keys,
)
from src.core.community import CommunityIndex
from src.core.config import AppConfig
from src.core.manifest import canonical_json_bytes
from src.core.ops_analytics import build_ops_weekly_stats
from src.core.stats_guard import (
    validate_daily_stats,
    validate_monthly_stats,
    validate_weekly_stats,
)
from src.core.stats_readiness import period_ready
from src.core.status import StatusLevel, update_contour_status
from src.core.storage import read_gzip_json, read_json, write_json_if_changed

_ISO_DATE_STEM_RE = re.compile(r"^(\d{4}-\d{2}-\d{2})$")
_SUBQUEUES_ARCHIVE_PREFIX_RE = re.compile(r"^(\d{4}-\d{2}-\d{2})(?:_|$)")
_RAW_DATASETS: tuple[str, ...] = ("emergency", "planned", "gpv")


@dataclass(slots=True)
class _StatsRunReport:
    """Collects validation gate failures, warnings, and anomalies during a stats sync run."""

    gate_violations: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    retroactive_days: set[date] = field(default_factory=set)
    corrupt_days: set[date] = field(default_factory=set)
    dropped_registry_keys: int = 0
    monthly_skip_reason: str | None = None


class _RunCache:
    """Per-run memoization of raw daily archives and operational telemetry."""

    def __init__(self, data_dir: Path) -> None:
        self._data_dir = data_dir
        self._raw: dict[date, tuple[dict[str, Mapping[str, Any] | None], set[str]]] = {}
        self._telemetry: dict[date, list[Mapping[str, Any]] | None] = {}

    def raw(self, day: date) -> tuple[dict[str, Mapping[str, Any] | None], set[str]]:
        if day not in self._raw:
            day_iso = day.isoformat()
            payloads: dict[str, Mapping[str, Any] | None] = {}
            corrupt: set[str] = set()
            for ds in _RAW_DATASETS:
                path = self._data_dir / "archive" / ds / f"{day_iso}.json"
                payload, is_corrupt = _read_archive_safe(path)
                payloads[ds] = payload
                if is_corrupt:
                    corrupt.add(ds)
            self._raw[day] = (payloads, corrupt)
        return self._raw[day]

    def telemetry(self, day: date) -> list[Mapping[str, Any]] | None:
        if day not in self._telemetry:
            self._telemetry[day] = load_day_telemetry(self._data_dir, day)
        return self._telemetry[day]


def _is_registry_retroactive(
    snapshots: Sequence[tuple[date, Path]],
    target_date: date,
) -> bool:
    return bool(snapshots) and all(snap_date > target_date for snap_date, _ in snapshots)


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


def _last_completed_calendar_month(effective_date: date) -> tuple[int, int]:
    prev_end = effective_date.replace(day=1) - timedelta(days=1)
    return prev_end.year, prev_end.month


def _read_archive_safe(path: Path) -> tuple[Mapping[str, Any] | None, bool]:
    if not path.is_file():
        return None, False
    try:
        loaded = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeError, json.JSONDecodeError):
        return None, True
    if not isinstance(loaded, Mapping):
        return None, True
    return loaded, False


def _is_monthly_archive_frozen(data_dir: Path, year: int, month: int) -> bool:
    """Return True only when the monthly archive exists and has period.recompute_frozen=True."""
    archive_path = data_dir / "archive" / "stats" / "monthly" / f"{year:04d}-{month:02d}.json"
    payload, corrupt = _read_archive_safe(archive_path)
    if corrupt or payload is None:
        return False
    period = payload.get("period")
    return isinstance(period, Mapping) and period.get("recompute_frozen") is True


def _monthly_completion_deadline(year: int, month: int, grace_days: int) -> date:
    """Return the first date on which an incomplete monthly draft is finalized."""
    next_month_start = date(year + 1, 1, 1) if month == 12 else date(year, month + 1, 1)
    return next_month_start + timedelta(days=grace_days)


def _today_month_deadline(config: AppConfig, year: int, month: int) -> date:
    return _monthly_completion_deadline(year, month, config.retention.monthly_completion_grace_days)


def _existing_revision(payload: Mapping[str, Any] | None) -> int:
    """Return a valid existing archive revision, defaulting to 1."""
    if isinstance(payload, Mapping):
        raw_revision = payload.get("revision")
        if (
            isinstance(raw_revision, int)
            and not isinstance(raw_revision, bool)
            and raw_revision >= 1
        ):
            return raw_revision
    return 1


def _month_showcase_eligible(payload: Mapping[str, Any]) -> bool:
    """Showcase only a ready (complete, non-corrupt, combined-available) month."""
    return period_ready(payload)


def _weekly_showcase_should_update(showcase_path: Path, candidate: Mapping[str, Any]) -> bool:
    """Preserve an existing ready weekly showcase from being replaced by a waiting week."""
    if period_ready(candidate):
        return True
    existing, corrupt = _read_archive_safe(showcase_path)
    if corrupt or not isinstance(existing, Mapping):
        return True
    return not period_ready(existing)


def _without_timestamps(payload: Mapping[str, Any], ignore_keys: frozenset[str]) -> dict[str, Any]:
    return {key: value for key, value in payload.items() if key not in ignore_keys}


def _semantic_content_changed(
    previous: Mapping[str, Any],
    next_payload: Mapping[str, Any],
    ignore_keys: frozenset[str],
) -> bool:
    """Compare semantic content, ignoring timestamps and the revision counter itself."""
    semantic_ignore = ignore_keys | {"revision"}
    return canonical_json_bytes(
        _without_timestamps(previous, semantic_ignore)
    ) != canonical_json_bytes(_without_timestamps(next_payload, semantic_ignore))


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
    except (OSError, UnicodeError):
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
    run_cache: _RunCache | None = None,
    report: _StatsRunReport | None = None,
) -> tuple[bool, bool, bool]:
    """Compute and persist daily stats from raw D-1 archives without altering raw slices."""
    day_iso = day.isoformat()
    io_cache = run_cache if run_cache is not None else _RunCache(data_dir)
    payloads, corrupt_ds = io_cache.raw(day)
    if corrupt_ds:
        if report is not None:
            report.corrupt_days.add(day)
        return False, False, True

    em_payload = payloads["emergency"]
    pl_payload = payloads["planned"]
    gpv_payload = payloads["gpv"]
    missing_raw = any(payloads[ds] is None for ds in _RAW_DATASETS)

    okruh_map = (
        settlement_to_okruh
        if settlement_to_okruh is not None
        else load_settlement_to_okruh(data_dir)
    )
    snap_list = snapshots if snapshots is not None else _list_subqueues_snapshots(data_dir)
    if report is not None and _is_registry_retroactive(snap_list, day):
        report.retroactive_days.add(day)

    registry_index = load_subqueues_registry_for_day(
        data_dir,
        day,
        settlement_to_okruh=okruh_map,
        cache=registry_cache,
        snapshots=snap_list,
    )
    telemetry_records = io_cache.telemetry(day)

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
    violations = validate_daily_stats(stats_payload)
    if violations:
        if report is not None:
            report.gate_violations.extend(f"{day_iso}: {v}" for v in violations)
        return False, missing_raw, False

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
    run_cache: _RunCache | None = None,
    report: _StatsRunReport | None = None,
) -> tuple[bool, bool]:
    """Compute and persist ISO-week stats from raw archives, respecting frozen weeks."""
    monday = date.fromisocalendar(iso_year, iso_week, 1)
    week_id = f"{iso_year:04d}-W{iso_week:02d}"
    archive_path = data_dir / "archive" / "stats" / "weekly" / f"{week_id}.json"
    showcase_path = data_dir / "stats" / "weekly.json"
    freeze_cutoff = reference_date - timedelta(days=config.retention.archive_days)
    is_frozen_window = monday < freeze_cutoff
    ignore = frozenset({"generated_at", "finalized_at"})
    existing_archive, existing_corrupt = _read_archive_safe(archive_path)
    existing_revision = _existing_revision(existing_archive if not existing_corrupt else None)

    if isinstance(existing_archive, Mapping) and not existing_corrupt:
        period = existing_archive.get("period")
        if isinstance(period, Mapping) and period.get("recompute_frozen") is True:
            # A frozen weekly archive is never rewritten; the showcase may still
            # be resynchronised from it (canonical compare ignores timestamps).
            showcase_changed = False
            if write_showcase_weekly and _weekly_showcase_should_update(
                showcase_path, existing_archive
            ):
                showcase_changed = write_json_if_changed(
                    showcase_path, existing_archive, ignore_keys=ignore
                )
            return showcase_changed, False

    okruh_map = (
        settlement_to_okruh
        if settlement_to_okruh is not None
        else load_settlement_to_okruh(data_dir)
    )
    snap_list = snapshots if snapshots is not None else _list_subqueues_snapshots(data_dir)
    cache = registry_cache if registry_cache is not None else {}
    io_cache = run_cache if run_cache is not None else _RunCache(data_dir)

    raw_archives: dict[date, dict[str, Mapping[str, Any] | None]] = {}
    daily_registries: dict[date, SubqueuesRegistryIndex] = {}
    telemetry_by_date: dict[date, list[Mapping[str, Any]]] = {}
    week_has_corrupt = False

    for offset in range(7):
        day = monday + timedelta(days=offset)
        payloads, corrupt_ds = io_cache.raw(day)
        if corrupt_ds:
            week_has_corrupt = True
            if report is not None:
                report.corrupt_days.add(day)
        if any(payloads[ds] is not None for ds in _RAW_DATASETS):
            raw_archives[day] = {
                "emergency": payloads["emergency"],
                "planned": payloads["planned"],
                "gpv": payloads["gpv"],
            }
        if report is not None and _is_registry_retroactive(snap_list, day):
            report.retroactive_days.add(day)
        reg = load_subqueues_registry_for_day(
            data_dir,
            day,
            settlement_to_okruh=okruh_map,
            cache=cache,
            snapshots=snap_list,
        )
        if reg is not None:
            daily_registries[day] = reg
        day_tel = io_cache.telemetry(day)
        if day_tel is not None:
            telemetry_by_date[day] = day_tel

    if week_has_corrupt and archive_path.is_file():
        return False, True

    weekly_payload = build_weekly_stats(
        iso_year,
        iso_week,
        community_id=config.community.community_id,
        generated_at=now,
        daily_raw_archives=raw_archives,
        tz=tz,
        schema_version=config.project.schema_version,
        recompute_frozen=is_frozen_window,
        revision=existing_revision,
        finalized_at=now,
        daily_registries=daily_registries or None,
        telemetry_by_date=telemetry_by_date or None,
    )
    if week_has_corrupt and weekly_payload.get("status") == "ok":
        weekly_payload["status"] = "waiting"
    violations = validate_weekly_stats(weekly_payload)
    if violations:
        if report is not None:
            report.gate_violations.extend(f"{week_id}: {v}" for v in violations)
        return False, week_has_corrupt

    if write_showcase_weekly and report is not None and daily_registries:
        report.dropped_registry_keys = weekly_registry_dropped_keys(daily_registries)

    if (
        isinstance(existing_archive, Mapping)
        and not existing_corrupt
        and (_semantic_content_changed(existing_archive, weekly_payload, ignore))
    ):
        weekly_payload["revision"] = existing_revision + 1

    arch_changed = write_json_if_changed(archive_path, weekly_payload, ignore_keys=ignore)
    showcase_changed = False
    if write_showcase_weekly and _weekly_showcase_should_update(showcase_path, weekly_payload):
        showcase_changed = write_json_if_changed(showcase_path, weekly_payload, ignore_keys=ignore)
    return arch_changed or showcase_changed, week_has_corrupt


def finalize_ops_weekly_stats(
    data_dir: Path,
    iso_year: int,
    iso_week: int,
    *,
    config: AppConfig,
    now: datetime,
    tz: ZoneInfo,
    write_showcase_ops: bool,
    run_cache: _RunCache | None = None,
    report: _StatsRunReport | None = None,
) -> bool:
    """Compute and persist weekly operational analytics (ST-11) without new HTTP."""
    monday = date.fromisocalendar(iso_year, iso_week, 1)
    week_id = f"{iso_year:04d}-W{iso_week:02d}"
    archive_path = data_dir / "archive" / "stats" / "ops" / f"{week_id}.json"
    showcase_path = data_dir / "stats" / "ops-weekly.json"
    ignore = frozenset({"generated_at", "finalized_at"})
    io_cache = run_cache if run_cache is not None else _RunCache(data_dir)

    telemetry_by_date: dict[date, list[Mapping[str, Any]]] = {}
    daily_raw_archives: dict[date, dict[str, Mapping[str, Any] | None]] = {}
    for offset in range(7):
        day = monday + timedelta(days=offset)
        day_tel = io_cache.telemetry(day)
        if day_tel is not None:
            telemetry_by_date[day] = day_tel
        payloads, corrupt_ds = io_cache.raw(day)
        if corrupt_ds and report is not None:
            report.corrupt_days.add(day)
        if not corrupt_ds and any(payloads[ds] is not None for ds in _RAW_DATASETS):
            daily_raw_archives[day] = {
                "emergency": payloads["emergency"],
                "planned": payloads["planned"],
                "gpv": payloads["gpv"],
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


def finalize_monthly_stats(
    data_dir: Path,
    year: int,
    month: int,
    *,
    config: AppConfig,
    now: datetime,
    tz: ZoneInfo,
    write_showcase_monthly: bool,
    reference_date: date | None = None,
    settlement_to_okruh: Mapping[str, tuple[str, str]] | None = None,
    registry_cache: dict[Path, SubqueuesRegistryIndex | None] | None = None,
    snapshots: Sequence[tuple[date, Path]] | None = None,
    run_cache: _RunCache | None = None,
    report: _StatsRunReport | None = None,
) -> tuple[bool, bool]:
    """Compute and persist calendar-month stats; freeze only when complete or past retention."""
    month_id = f"{year:04d}-{month:02d}"
    archive_path = data_dir / "archive" / "stats" / "monthly" / f"{month_id}.json"
    showcase_path = data_dir / "stats" / "monthly.json"
    ignore = frozenset({"generated_at", "finalized_at"})
    existing_archive, existing_corrupt = _read_archive_safe(archive_path)
    existing_revision = _existing_revision(existing_archive if not existing_corrupt else None)

    if isinstance(existing_archive, Mapping) and not existing_corrupt:
        period = existing_archive.get("period")
        if isinstance(period, Mapping) and period.get("recompute_frozen") is True:
            # A frozen monthly archive is never rewritten; only an eligible
            # (ready, complete, non-corrupt) frozen month may refresh the showcase.
            showcase_changed = False
            if write_showcase_monthly and _month_showcase_eligible(existing_archive):
                showcase_changed = write_json_if_changed(
                    showcase_path, existing_archive, ignore_keys=ignore
                )
            if report is not None:
                report.monthly_skip_reason = None if showcase_changed else "already_frozen"
            return showcase_changed, False

    okruh_map = (
        settlement_to_okruh
        if settlement_to_okruh is not None
        else load_settlement_to_okruh(data_dir)
    )
    snap_list = snapshots if snapshots is not None else _list_subqueues_snapshots(data_dir)
    cache = registry_cache if registry_cache is not None else {}
    io_cache = run_cache if run_cache is not None else _RunCache(data_dir)

    days_in_month = calendar.monthrange(year, month)[1]
    raw_archives: dict[date, dict[str, Mapping[str, Any] | None]] = {}
    daily_registries: dict[date, SubqueuesRegistryIndex] = {}
    telemetry_by_date: dict[date, list[Mapping[str, Any]]] = {}
    month_has_corrupt = False

    for day_num in range(1, days_in_month + 1):
        day = date(year, month, day_num)
        payloads, corrupt_ds = io_cache.raw(day)
        if corrupt_ds:
            month_has_corrupt = True
            if report is not None:
                report.corrupt_days.add(day)
        if any(payloads[ds] is not None for ds in _RAW_DATASETS):
            raw_archives[day] = {
                "emergency": payloads["emergency"],
                "planned": payloads["planned"],
                "gpv": payloads["gpv"],
            }
        if report is not None and _is_registry_retroactive(snap_list, day):
            report.retroactive_days.add(day)
        reg = load_subqueues_registry_for_day(
            data_dir,
            day,
            settlement_to_okruh=okruh_map,
            cache=cache,
            snapshots=snap_list,
        )
        if reg is not None:
            daily_registries[day] = reg
        day_tel = io_cache.telemetry(day)
        if day_tel is not None:
            telemetry_by_date[day] = day_tel

    if not raw_archives:
        if report is not None:
            report.monthly_skip_reason = "no_raw_archives"
        return False, month_has_corrupt

    if month_has_corrupt and archive_path.is_file():
        if report is not None:
            report.monthly_skip_reason = "corrupt_raw_existing_archive"
        return False, True

    ref_date = reference_date if reference_date is not None else now.astimezone(tz).date()
    is_complete_month = (len(raw_archives) == days_in_month) and not month_has_corrupt
    is_after_grace = ref_date >= _today_month_deadline(config, year, month)
    if not archive_path.is_file() and is_after_grace and not is_complete_month:
        if report is not None:
            report.monthly_skip_reason = "after_grace_incomplete"
        return False, month_has_corrupt
    should_freeze = is_complete_month or is_after_grace

    monthly_payload = build_monthly_stats(
        year,
        month,
        community_id=config.community.community_id,
        generated_at=now,
        daily_raw_archives=raw_archives,
        tz=tz,
        schema_version=config.project.schema_version,
        recompute_frozen=should_freeze,
        revision=existing_revision,
        finalized_at=now,
        daily_registries=daily_registries or None,
        telemetry_by_date=telemetry_by_date or None,
    )
    if month_has_corrupt and monthly_payload.get("status") == "ok":
        monthly_payload["status"] = "waiting"
    violations = validate_monthly_stats(monthly_payload)
    if violations:
        if report is not None:
            report.monthly_skip_reason = "gate_violation"
            report.gate_violations.extend(f"{month_id}: {v}" for v in violations)
        return False, month_has_corrupt

    if (
        isinstance(existing_archive, Mapping)
        and not existing_corrupt
        and (_semantic_content_changed(existing_archive, monthly_payload, ignore))
    ):
        monthly_payload["revision"] = existing_revision + 1

    arch_changed = write_json_if_changed(archive_path, monthly_payload, ignore_keys=ignore)
    showcase_changed = False
    if write_showcase_monthly and _month_showcase_eligible(monthly_payload):
        showcase_changed = write_json_if_changed(showcase_path, monthly_payload, ignore_keys=ignore)
    changed = arch_changed or showcase_changed
    if report is not None:
        report.monthly_skip_reason = None if changed else "unchanged"
    return changed, month_has_corrupt


@dataclass(slots=True)
class MonthlyBackfillResult:
    """Summary of a manual ``--month YYYY-MM`` backfill run."""

    month: str
    changed: bool
    archive_exists: bool
    showcase_exists: bool
    frozen: bool | None
    status: str | None
    revision: int | None
    corrupt: bool
    gate_violations: list[str]
    warnings: list[str]
    skipped_reason: str | None = None

    def as_dict(self) -> dict[str, Any]:
        return {
            "month": self.month,
            "changed": self.changed,
            "archive_exists": self.archive_exists,
            "showcase_exists": self.showcase_exists,
            "frozen": self.frozen,
            "status": self.status,
            "revision": self.revision,
            "corrupt": self.corrupt,
            "gate_violations": self.gate_violations,
            "warnings": self.warnings,
            "skipped_reason": self.skipped_reason,
        }


def parse_month_id(value: str) -> tuple[int, int] | None:
    """Parse a ``YYYY-MM`` month identifier, returning ``None`` when invalid."""
    match = re.fullmatch(r"(\d{4})-(0[1-9]|1[0-2])", value)
    if match is None:
        return None
    year = int(match.group(1))
    if year < 1:
        return None
    return year, int(match.group(2))


def _sync_stats_status_after_monthly_backfill(
    data_dir: Path,
    *,
    month_id: str,
    ref_date: date,
    config: AppConfig,
    now: datetime,
    changed: bool,
    corrupt: bool,
    report: _StatsRunReport,
    run_id: str | None = None,
    trigger: str | None = None,
) -> None:
    """Refresh ``status/stats.json`` digest readiness after latest-month backfill."""
    prev_status, prev_corrupt = _read_archive_safe(data_dir / "status" / "stats.json")
    prev_map: Mapping[str, Any] = (
        prev_status if isinstance(prev_status, Mapping) and not prev_corrupt else {}
    )
    prev_details = prev_map.get("details")
    details: dict[str, Any] = dict(prev_details) if isinstance(prev_details, Mapping) else {}
    details["monthly_digest"] = _digest_readiness(
        data_dir / "archive" / "stats" / "monthly" / f"{month_id}.json",
        expected_period=month_id,
    )
    if not isinstance(details.get("weekly_digest"), Mapping):
        last_wy, last_wn = _last_completed_iso_week(ref_date)
        week_id = f"{last_wy:04d}-W{last_wn:02d}"
        details["weekly_digest"] = _digest_readiness(
            data_dir / "archive" / "stats" / "weekly" / f"{week_id}.json",
            expected_period=week_id,
        )
    if report.gate_violations:
        details["gate_violations"] = report.gate_violations[:10]
    if report.warnings:
        details["warnings"] = list(report.warnings)

    stats_status: StatusLevel = "ok"
    stats_error: str | None = None
    if report.gate_violations:
        stats_status = "error"
        extra = len(report.gate_violations) - 1
        stats_error = f"Stats validation gate failed: {report.gate_violations[0]}" + (
            f" (+{extra} more)" if extra > 0 else ""
        )
    elif corrupt:
        stats_status = "error"
        stats_error = "Corrupt raw archive encountered during monthly backfill"
    elif report.warnings:
        stats_status = "attention"
        stats_error = "; ".join(report.warnings)
    elif prev_map.get("status") == "attention":
        stats_status = "attention"
        prev_err = prev_map.get("last_error")
        stats_error = prev_err if isinstance(prev_err, str) else None

    update_contour_status(
        data_dir,
        "stats",
        schema_version=config.project.schema_version,
        status=stats_status,
        source_state=None,
        checked_at=now,
        data_changed=changed,
        error=stats_error,
        details=details,
        record_telemetry=True,
        run_id=run_id,
        trigger=trigger,
    )


def backfill_monthly_stats(
    data_dir: Path,
    year: int,
    month: int,
    *,
    config: AppConfig,
    now: datetime,
    tz: ZoneInfo,
    reference_date: date | None = None,
    run_id: str | None = None,
    trigger: str | None = None,
) -> MonthlyBackfillResult:
    """Rebuild one completed calendar month without running the daily rollover.

    Older months are archive-only; only the latest completed calendar month may
    also refresh ``stats/monthly.json``.  A month that has not completed yet is
    rejected, and a frozen archive is never rewritten.
    """
    if month < 1 or month > 12 or year < 1:
        raise ValueError(f"Invalid calendar month: {year:04d}-{month:02d}")
    ref_date = reference_date if reference_date is not None else now.astimezone(tz).date()
    latest_year, latest_month = _last_completed_calendar_month(ref_date)
    month_id = f"{year:04d}-{month:02d}"
    if (year, month) > (latest_year, latest_month):
        raise ValueError(
            f"Month {month_id} is not completed yet; latest completed month is "
            f"{latest_year:04d}-{latest_month:02d}"
        )
    write_showcase = (year, month) == (latest_year, latest_month)

    report = _StatsRunReport()
    okruh_map = load_settlement_to_okruh(data_dir)
    snapshots = _list_subqueues_snapshots(data_dir)
    if not okruh_map and snapshots:
        report.warnings.append(
            "community-profile.json unavailable: by_okruh falls back to settlements"
        )
    changed, corrupt = finalize_monthly_stats(
        data_dir,
        year,
        month,
        config=config,
        now=now,
        tz=tz,
        write_showcase_monthly=write_showcase,
        reference_date=ref_date,
        settlement_to_okruh=okruh_map,
        snapshots=snapshots,
        run_cache=_RunCache(data_dir),
        report=report,
    )

    archive_payload, archive_corrupt = _read_archive_safe(
        data_dir / "archive" / "stats" / "monthly" / f"{month_id}.json"
    )
    showcase_payload, showcase_corrupt = _read_archive_safe(data_dir / "stats" / "monthly.json")
    period = archive_payload.get("period") if isinstance(archive_payload, Mapping) else None
    period_map: Mapping[str, Any] = period if isinstance(period, Mapping) else {}
    raw_status = archive_payload.get("status") if isinstance(archive_payload, Mapping) else None
    raw_revision = archive_payload.get("revision") if isinstance(archive_payload, Mapping) else None
    archive_exists = isinstance(archive_payload, Mapping) and not archive_corrupt
    is_corrupt = corrupt or archive_corrupt
    if write_showcase:
        _sync_stats_status_after_monthly_backfill(
            data_dir,
            month_id=month_id,
            ref_date=ref_date,
            config=config,
            now=now,
            changed=changed,
            corrupt=is_corrupt,
            report=report,
            run_id=run_id,
            trigger=trigger,
        )
    return MonthlyBackfillResult(
        month=month_id,
        changed=changed,
        archive_exists=archive_exists,
        showcase_exists=isinstance(showcase_payload, Mapping) and not showcase_corrupt,
        frozen=(period_map.get("recompute_frozen") is True) if archive_exists else None,
        status=raw_status if isinstance(raw_status, str) else None,
        revision=raw_revision
        if isinstance(raw_revision, int) and not isinstance(raw_revision, bool)
        else None,
        corrupt=is_corrupt,
        gate_violations=list(report.gate_violations),
        warnings=list(report.warnings),
        skipped_reason=report.monthly_skip_reason,
    )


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
    raw_in_week = raw_dates & week_dates
    if raw_in_week:
        week_id = f"{wy:04d}-W{wn:02d}"
        week_archive_path = data_dir / "archive" / "stats" / "weekly" / f"{week_id}.json"
        existing_week, week_corrupt = _read_archive_safe(week_archive_path)
        if week_corrupt or not isinstance(existing_week, Mapping):
            return False
        existing_week_period = existing_week.get("period")
        if not isinstance(existing_week_period, Mapping):
            return False
        if existing_week_period.get("recompute_frozen") is not True and len(
            raw_in_week
        ) != existing_week_period.get("covered_days"):
            return False
        weekly_showcase_path = data_dir / "stats" / "weekly.json"
        if _weekly_showcase_should_update(weekly_showcase_path, existing_week):
            weekly_showcase, w_show_corrupt = _read_archive_safe(weekly_showcase_path)
            if (
                w_show_corrupt
                or not isinstance(weekly_showcase, Mapping)
                or weekly_showcase.get("iso_week") != week_id
            ):
                return False
            w_show_period = weekly_showcase.get("period")
            if not isinstance(w_show_period, Mapping) or w_show_period.get(
                "covered_days"
            ) != existing_week_period.get("covered_days"):
                return False

    my, mm = _last_completed_calendar_month(effective_date)
    days_in_month = calendar.monthrange(my, mm)[1]
    month_dates = {date(my, mm, d) for d in range(1, days_in_month + 1)}
    raw_in_month = raw_dates & month_dates
    if not raw_in_month:
        return True

    month_id = f"{my:04d}-{mm:02d}"
    month_archive_path = data_dir / "archive" / "stats" / "monthly" / f"{month_id}.json"
    deadline = _today_month_deadline(config, my, mm)
    existing_month, month_corrupt = _read_archive_safe(month_archive_path)
    if existing_month is None and not month_corrupt:
        # Missing archive: a complete raw month must be archived, a partial month
        # becomes a draft before the deadline, and after the deadline an
        # incomplete month is intentionally skipped (bootstrap-tail guard).
        if len(raw_in_month) >= days_in_month:
            return False
        return effective_date >= deadline
    if month_corrupt or existing_month is None:
        return False
    existing_period = existing_month.get("period")
    if not isinstance(existing_period, Mapping):
        return False
    if existing_period.get("recompute_frozen") is True:
        if _month_showcase_eligible(existing_month):
            monthly_showcase, show_corrupt = _read_archive_safe(data_dir / "stats" / "monthly.json")
            if show_corrupt or not (
                isinstance(monthly_showcase, Mapping) and monthly_showcase.get("month") == month_id
            ):
                return False
        return True
    # Unfrozen draft: rebuild when raw days grow or when the grace deadline passed.
    if len(raw_in_month) != existing_period.get("covered_days"):
        return False
    return effective_date < deadline


def _digest_readiness(archive_path: Path, expected_period: str) -> dict[str, Any]:
    """Return the compact digest-readiness object for the expected period."""
    payload, corrupt = _read_archive_safe(archive_path)
    if corrupt or not isinstance(payload, Mapping):
        return {
            "period": expected_period,
            "covered_days": None,
            "expected_days": None,
            "ready": False,
            "frozen": None,
            "revision": None,
        }
    period = payload.get("period")
    period_map: Mapping[str, Any] = period if isinstance(period, Mapping) else {}
    covered = period_map.get("covered_days")
    expected = period_map.get("expected_days")
    revision = payload.get("revision")
    payload_period = payload.get("iso_week")
    if not isinstance(payload_period, str) or not payload_period:
        payload_period = payload.get("month")
    period_id = (
        payload_period if isinstance(payload_period, str) and payload_period else expected_period
    )
    return {
        "period": period_id,
        "covered_days": covered
        if isinstance(covered, int) and not isinstance(covered, bool)
        else None,
        "expected_days": expected
        if isinstance(expected, int) and not isinstance(expected, bool)
        else None,
        "ready": period_ready(payload) and period_id == expected_period,
        "frozen": period_map.get("recompute_frozen") is True,
        "revision": revision
        if isinstance(revision, int) and not isinstance(revision, bool)
        else None,
    }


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
    run_cache = _RunCache(data_dir)
    report = _StatsRunReport()
    if not okruh_map and snapshots:
        report.warnings.append(
            "community-profile.json unavailable: by_okruh falls back to settlements"
        )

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
            run_cache=run_cache,
            report=report,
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
            run_cache=run_cache,
            report=report,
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
            run_cache=run_cache,
            report=report,
        )
        any_changed = any_changed or ops_changed

    my, mm = _last_completed_calendar_month(effective_date)
    days_in_month = calendar.monthrange(my, mm)[1]
    month_dates = {date(my, mm, d) for d in range(1, days_in_month + 1)}
    if (raw_dates & month_dates) or (days_to_finalize & month_dates):
        m_changed, m_corrupt = finalize_monthly_stats(
            data_dir,
            my,
            mm,
            config=config,
            now=now,
            tz=tz,
            write_showcase_monthly=True,
            reference_date=effective_date,
            settlement_to_okruh=okruh_map,
            registry_cache=registry_cache,
            snapshots=snapshots,
            run_cache=run_cache,
            report=report,
        )
        any_changed = any_changed or m_changed
        any_corrupt = any_corrupt or m_corrupt

    stats_status: StatusLevel = "ok"
    stats_error: str | None = None
    if report.gate_violations:
        stats_status = "error"
        extra = len(report.gate_violations) - 1
        stats_error = f"Stats validation gate failed: {report.gate_violations[0]}" + (
            f" (+{extra} more)" if extra > 0 else ""
        )
    elif any_corrupt:
        stats_status = "error"
        stats_error = "Corrupt raw archive encountered during stats finalization"
    elif prev_missing_raw or report.warnings:
        stats_status = "attention"
        parts: list[str] = []
        if prev_missing_raw:
            parts.append(f"Missing raw archive for {prev_day.isoformat()}")
        parts.extend(report.warnings)
        stats_error = "; ".join(parts)

    week_id = f"{last_wy:04d}-W{last_wn:02d}"
    month_id = f"{my:04d}-{mm:02d}"
    weekly_readiness = _digest_readiness(
        data_dir / "archive" / "stats" / "weekly" / f"{week_id}.json",
        expected_period=week_id,
    )
    monthly_readiness = _digest_readiness(
        data_dir / "archive" / "stats" / "monthly" / f"{month_id}.json",
        expected_period=month_id,
    )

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
            "gate_violations": report.gate_violations[:10],
            "warnings": report.warnings,
            "registry_retroactive_days": sorted(d.isoformat() for d in report.retroactive_days)[
                :31
            ],
            "corrupt_days": sorted(d.isoformat() for d in report.corrupt_days)[:31],
            "weekly_registry_dropped_keys": report.dropped_registry_keys,
            "weekly_digest": weekly_readiness,
            "monthly_digest": monthly_readiness,
        },
        record_telemetry=True,
        run_id=run_id,
        trigger=trigger,
    )
    return any_changed

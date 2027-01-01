"""Retention pruning helpers for showcase archives, operational logs, and subqueues history."""

from __future__ import annotations

import copy
import re
import shutil
from collections.abc import Mapping, Sequence
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Any

from src.core.clock import ensure_aware, format_iso
from src.core.stats_pipeline import (
    _monthly_completion_deadline,
    _read_archive_safe,
)
from src.core.storage import read_json, write_json_if_changed
from src.core.subqueues.serialize import compute_mass_changes, extract_mass_change_totals

_ISO_WEEK_STEM_RE = re.compile(r"^(\d{4})-W(\d{2})$")
_ISO_MONTH_STEM_RE = re.compile(r"^(\d{4})-(0[1-9]|1[0-2])$")


def _parse_iso_date_stem(stem: str) -> date | None:
    try:
        return date.fromisoformat(stem)
    except ValueError:
        return None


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


def _parse_iso_month_stem(stem: str) -> tuple[int, int] | None:
    match = _ISO_MONTH_STEM_RE.fullmatch(stem)
    if match is None:
        return None
    return int(match.group(1)), int(match.group(2))


def _prev_month_archive_unfrozen(data_dir: Path, year: int, month: int) -> bool:
    """Return True only when an existing previous-month archive is a draft."""
    path = data_dir / "archive" / "stats" / "monthly" / f"{year:04d}-{month:02d}.json"
    payload, corrupt = _read_archive_safe(path)
    if corrupt or payload is None:
        return False
    period = payload.get("period")
    return isinstance(period, Mapping) and period.get("recompute_frozen") is not True


def _protected_prev_month(
    data_dir: Path,
    target_date: date,
    *,
    monthly_retention_enabled: bool,
    monthly_completion_grace_days: int,
) -> tuple[int, int] | None:
    """Return the previous calendar month whose raw data must still be retained.

    Protection is time-based: the previous month stays protected until its
    completion deadline (first day of the next month + grace days) even when no
    draft archive exists yet, and also while an existing archive is still
    unfrozen (for example if the deadline has passed but finalization did not
    run yet).
    """
    if not monthly_retention_enabled:
        return None
    prev_end = target_date.replace(day=1) - timedelta(days=1)
    deadline = _monthly_completion_deadline(
        prev_end.year, prev_end.month, monthly_completion_grace_days
    )
    if target_date < deadline or _prev_month_archive_unfrozen(
        data_dir, prev_end.year, prev_end.month
    ):
        return (prev_end.year, prev_end.month)
    return None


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
    stats_monthly_months: int | None = None,
    monthly_completion_grace_days: int = 7,
) -> list[str]:
    """Delete archive .json and operational raw/revisions/runs older than retention window."""
    pruned: list[str] = []
    archive_cutoff = target_date - timedelta(days=archive_days)
    protect_prev_month_ym = _protected_prev_month(
        data_dir,
        target_date,
        monthly_retention_enabled=stats_monthly_months is not None,
        monthly_completion_grace_days=monthly_completion_grace_days,
    )
    for dataset in daily_archive_datasets:
        ds_dir = data_dir / "archive" / dataset
        if not ds_dir.is_dir():
            continue
        for item in sorted(ds_dir.glob("*.json")):
            stem_date = _parse_iso_date_stem(item.stem)
            if stem_date is not None and stem_date < archive_cutoff:
                if (
                    protect_prev_month_ym is not None
                    and (stem_date.year, stem_date.month) == protect_prev_month_ym
                ):
                    continue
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
        ops_dir = data_dir / "archive" / "stats" / "ops"
        if ops_dir.is_dir():
            for item in sorted(ops_dir.glob("*.json")):
                parsed_week = _parse_iso_week_stem(item.stem)
                if parsed_week is not None:
                    week_monday = date.fromisocalendar(parsed_week[0], parsed_week[1], 1)
                    if week_monday < weekly_cutoff:
                        item.unlink()
                        pruned.append(item.relative_to(data_dir).as_posix())

    if stats_monthly_months is not None:
        monthly_dir = data_dir / "archive" / "stats" / "monthly"
        if monthly_dir.is_dir():
            target_ordinal = target_date.year * 12 + target_date.month
            for item in sorted(monthly_dir.glob("*.json")):
                parsed_month = _parse_iso_month_stem(item.stem)
                if parsed_month is not None:
                    month_ordinal = parsed_month[0] * 12 + parsed_month[1]
                    if target_ordinal - month_ordinal > stats_monthly_months:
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
                if (
                    protect_prev_month_ym is not None
                    and (stem_date.year, stem_date.month) == protect_prev_month_ym
                ):
                    continue
                item.unlink()
                pruned.append(item.relative_to(data_dir).as_posix())

    if operational_dir is not None and operational_dir.is_dir():
        for item in sorted(operational_dir.glob("*.jsonl")):
            stem_date = _parse_iso_date_stem(item.stem)
            if stem_date is not None and stem_date < op_cutoff:
                item.unlink()
                pruned.append(item.as_posix())

    return pruned


def _load_tree_settlement_totals(data_dir: Path) -> dict[str, int]:
    """Read current house counts per settlement_id from subqueues/tree.json."""
    totals: dict[str, int] = {}
    tree = read_json(data_dir / "subqueues" / "tree.json")
    if not isinstance(tree, Mapping):
        return totals

    def _accumulate(node: Any) -> None:
        if not isinstance(node, Mapping):
            return
        sid = node.get("settlement_id")
        streets = node.get("streets")
        if not isinstance(sid, str) or not sid or not isinstance(streets, Mapping):
            return
        count = 0
        for st_entry in streets.values():
            if isinstance(st_entry, Mapping):
                houses = st_entry.get("houses")
                if isinstance(houses, Mapping):
                    count += len(houses)
        totals[sid] = count

    _accumulate(tree.get("administrative_center"))
    okruhy = tree.get("starostynski_okruhy")
    if isinstance(okruhy, Sequence) and not isinstance(okruhy, (str, bytes)):
        for ok in okruhy:
            if not isinstance(ok, Mapping):
                continue
            settlements = ok.get("settlements")
            if isinstance(settlements, Sequence) and not isinstance(settlements, (str, bytes)):
                for s_node in settlements:
                    _accumulate(s_node)
    return totals


def _recompute_subqueues_summary(
    items: Sequence[Mapping[str, Any]],
    prev_summary: Any,
    *,
    settlement_totals: Mapping[str, int] | None = None,
) -> dict[str, Any]:
    street_renamed = 0
    prev_totals_fallback: dict[tuple[str, str, tuple[str, ...], tuple[str, ...]], int] = {}
    if isinstance(prev_summary, Mapping):
        raw_sr = prev_summary.get("street_renamed", 0)
        if isinstance(raw_sr, int):
            street_renamed = raw_sr
        prev_totals_fallback = extract_mass_change_totals(prev_summary)
    mass_changes = compute_mass_changes(
        items,
        settlement_totals=settlement_totals,
        prev_totals_fallback=prev_totals_fallback,
    )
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
    protect_unfrozen_prev_month: bool = False,
    monthly_completion_grace_days: int = 7,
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
            settlement_totals = _load_tree_settlement_totals(data_dir)
            updated["summary"] = _recompute_subqueues_summary(
                kept_items,
                changes_payload.get("summary"),
                settlement_totals=settlement_totals,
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
        prev_start: date | None = None
        prev_end: date | None = None
        baseline_date: date | None = None
        if protect_unfrozen_prev_month:
            pe = target_date.replace(day=1) - timedelta(days=1)
            deadline = _monthly_completion_deadline(
                pe.year, pe.month, monthly_completion_grace_days
            )
            if target_date < deadline or _prev_month_archive_unfrozen(data_dir, pe.year, pe.month):
                prev_end = pe
                prev_start = date(pe.year, pe.month, 1)
                baseline_date = max((d for d, _, _ in candidates if d <= prev_start), default=None)
        for idx, (file_date, _name, path) in enumerate(candidates):
            if idx < 2:
                continue
            if (
                prev_start is not None
                and prev_end is not None
                and (
                    prev_start <= file_date <= prev_end
                    or (baseline_date is not None and file_date == baseline_date)
                )
            ):
                continue
            if file_date < archive_cutoff:
                path.unlink()
                pruned_archives.append(path.relative_to(data_dir).as_posix())

    return changes_changed, pruned_archives

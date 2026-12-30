"""Idempotent, self-healing daily rollover for showcase slices and retention pruning."""

from __future__ import annotations

import copy
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Any, Literal
from zoneinfo import ZoneInfo

from src.core.analytics import build_waiting_stats_placeholders
from src.core.clock import KYIV_TZ, Clock, SystemClock, day_bounds, ensure_aware, format_iso
from src.core.config import AppConfig
from src.core.constants import ALL_LIGHT_GRID_48 as ALL_LIGHT_GRID_48
from src.core.constants import SUBQUEUE_IDS as SUBQUEUE_IDS
from src.core.display import refresh_display_channel
from src.core.retention import (
    _parse_iso_date_stem as _parse_iso_date_stem,
)
from src.core.retention import (
    _parse_iso_month_stem as _parse_iso_month_stem,
)
from src.core.retention import (
    _parse_iso_week_stem as _parse_iso_week_stem,
)
from src.core.retention import (
    prune_retention as prune_retention,
)
from src.core.retention import (
    prune_subqueues_history as prune_subqueues_history,
)
from src.core.stats_pipeline import (
    _available_raw_archive_dates as _available_raw_archive_dates,
)
from src.core.stats_pipeline import (
    _is_monthly_archive_frozen as _is_monthly_archive_frozen,
)
from src.core.stats_pipeline import (
    _last_completed_iso_week as _last_completed_iso_week,
)
from src.core.stats_pipeline import (
    _monthly_completion_deadline as _monthly_completion_deadline,
)
from src.core.stats_pipeline import (
    _read_archive_safe as _read_archive_safe,
)
from src.core.stats_pipeline import (
    _stats_ready as _stats_ready,
)
from src.core.stats_pipeline import (
    _sync_stats_for_date as _sync_stats_for_date,
)
from src.core.stats_pipeline import (
    finalize_daily_stats as finalize_daily_stats,
)
from src.core.stats_pipeline import (
    finalize_weekly_stats as finalize_weekly_stats,
)
from src.core.status import update_contour_status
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


_TERMINAL_EVENT_STATES = frozenset({"completed", "restored", "canceled"})


def _parse_optional_dt(value: Any, tz: ZoneInfo) -> datetime | None:
    if not isinstance(value, str) or not value.strip():
        return None
    raw = value.strip()
    if raw.endswith("Z"):
        raw = raw[:-1] + "+00:00"
    try:
        dt = datetime.fromisoformat(raw)
    except ValueError:
        return None
    return ensure_aware(dt, tz)


def _event_bounds(
    event: Mapping[str, Any], tz: ZoneInfo
) -> tuple[datetime, datetime | None] | None:
    starts_at = _parse_optional_dt(event.get("starts_at"), tz)
    if starts_at is None:
        return None
    ends_at = _parse_optional_dt(event.get("ends_at"), tz)
    return starts_at, ends_at


def _event_intersects_window(
    event: Mapping[str, Any],
    window_start: datetime,
    window_end: datetime,
    tz: ZoneInfo,
    *,
    include_open_ended_carryover: bool = True,
) -> bool:
    bounds = _event_bounds(event, tz)
    if bounds is None:
        return False
    starts_at, ends_at = bounds
    if ends_at is None:
        state = event.get("state")
        if state in _TERMINAL_EVENT_STATES:
            resolved_at = _parse_optional_dt(event.get("resolved_at"), tz)
            if resolved_at is not None and resolved_at > starts_at:
                return starts_at < window_end and resolved_at > window_start
            return window_start <= starts_at < window_end
        if state == "active" and include_open_ended_carryover:
            return starts_at < window_end
        return window_start <= starts_at < window_end
    if ends_at <= starts_at:
        return window_start <= starts_at < window_end
    return starts_at < window_end and ends_at > window_start


def filter_events_for_day(
    events: Sequence[Mapping[str, Any]],
    target_date: date,
    tz: ZoneInfo = KYIV_TZ,
    *,
    include_open_ended_carryover: bool = True,
) -> list[dict[str, Any]]:
    """Return deep copies of events whose interval intersects target_date in tz."""
    day_start, day_end = day_bounds(target_date, tz)
    return [
        copy.deepcopy(dict(ev))
        for ev in events
        if _event_intersects_window(
            ev,
            day_start,
            day_end,
            tz,
            include_open_ended_carryover=include_open_ended_carryover,
        )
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
        if _event_intersects_window(
            ev,
            win_start,
            win_end,
            tz,
            include_open_ended_carryover=False,
        )
    ]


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
            tomorrow_candidates.extend(
                filter_events_for_day(up_events, next_day, tz, include_open_ended_carryover=False)
            )
        if isinstance(old_upcoming.get("status"), str) and tomorrow_candidates:
            tomorrow_status = str(old_upcoming["status"])
        if isinstance(old_upcoming.get("source_url"), str):
            tomorrow_source_url = str(old_upcoming["source_url"])

    if isinstance(old_tomorrow, Mapping) and old_tomorrow.get("date") == next_day.isoformat():
        # Already matches next_day (should not happen in normal step, kept defensive).
        raw_tm = old_tomorrow.get("events", [])
        if isinstance(raw_tm, list):
            tomorrow_candidates.extend(
                filter_events_for_day(raw_tm, next_day, tz, include_open_ended_carryover=False)
            )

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
            refresh_display_channel(data_dir, now, current_contour_ok="rollover")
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
        stats_monthly_months=config.retention.stats_monthly_months,
        monthly_completion_grace_days=config.retention.monthly_completion_grace_days,
    )
    changes_pruned, subq_pruned = prune_subqueues_history(
        data_dir,
        effective_date,
        changes_window_days=config.retention.subqueues_changes_days,
        archive_days=config.retention.subqueues_archive_days,
        now=now,
        protect_unfrozen_prev_month=True,
        monthly_completion_grace_days=config.retention.monthly_completion_grace_days,
    )
    pruned_paths.extend(subq_pruned)
    refresh_display_channel(data_dir, now, current_contour_ok="rollover")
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

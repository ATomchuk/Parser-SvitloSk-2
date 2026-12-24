"""Pure domain analytics for daily and weekly outage/GPV statistics.

Computes daily and ISO-weekly metrics strictly from archived raw slices
without network I/O, filesystem access, or wall-clock calls.
"""

from __future__ import annotations

import calendar
from collections import defaultdict
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from datetime import UTC, date, datetime, timedelta
from typing import Any, Literal
from zoneinfo import ZoneInfo

from src.core.clock import KYIV_TZ, day_bounds, ensure_aware, format_iso
from src.core.community import normalize_lookup_text
from src.core.constants import ALL_LIGHT_GRID_48, SUBQUEUE_IDS
from src.core.houses import classify_house_token
from src.core.stats_readiness import period_state

_UNAVAILABLE_SLICE_STATUSES: frozenset[str] = frozenset({"waiting", "stale", "error"})
_CLOSED_STATES: frozenset[str] = frozenset({"restored", "completed"})
_HEALTHY_SOURCE_STATES: frozenset[str | None] = frozenset({"ok", "empty", None})
_ISSUE_TELEMETRY_STATUSES: frozenset[str] = frozenset({"degraded", "error"})
_TOP_SETTLEMENTS_LIMIT = 10
_DEFAULT_CITY_OKRUH_ID = "city_center"
_DEFAULT_CITY_OKRUH_NAME = "м. Старокостянтинів"

HouseKey = tuple[str, str, str]


@dataclass(frozen=True, slots=True)
class _DayAddressFacts:
    """Intermediate per-day address outage aggregates for daily and weekly stats."""

    target_date: date
    data_available: bool
    coverage: Literal["complete", "partial", "state_at_rollover", "missing"]
    observed_until_at: str | None
    events_count: int
    canceled_count: int
    affected_settlements: dict[str, str]
    unique_streets: set[tuple[str, str]]
    streets_without_house_numbers: set[tuple[str, str]]
    house_outage_occurrences: int
    open_ended_events_count: int
    closed_house_intervals: dict[HouseKey, list[tuple[datetime, datetime]]]
    open_ended_house_intervals: dict[HouseKey, list[tuple[datetime, datetime]]]
    all_closed_event_intervals: list[tuple[datetime, datetime]]
    settlement_events: dict[str, int]
    settlement_streets: dict[str, set[str]]
    settlement_house_intervals: dict[str, dict[tuple[str, str], list[tuple[datetime, datetime]]]]
    total_house_hours_raw: float
    estimated_open_ended_hours_raw: float
    by_settlement: list[dict[str, Any]]
    avg_hours_per_house: float | None
    max_hours: float | None
    max_hours_settlement: str | None
    active_window_hours: float | None
    excluded_house_keys: set[HouseKey] = field(default_factory=set)
    street_display_names: dict[tuple[str, str], str] = field(default_factory=dict)


@dataclass(frozen=True, slots=True)
class _DayGpvFacts:
    """Intermediate per-day GPV capsule aggregates."""

    target_date: date
    data_available: bool
    coverage: Literal["complete", "partial", "missing"]
    canceled: bool
    source_slice_status: str | None
    revision: int | None
    avg_outage_hours: float | None
    min_outage_hours: float | None
    max_outage_hours: float | None
    by_subqueue: dict[str, dict[str, float]] | None
    subqueue_grids: dict[str, str] | None = None
    missing_subqueues: tuple[str, ...] = ()


@dataclass(frozen=True, slots=True)
class _WeeklyRegistryView:
    """Maps per-day registry keys onto the week's reference (latest) registry."""

    reference: SubqueuesRegistryIndex
    day_registries: dict[date, SubqueuesRegistryIndex]
    day_key_maps: dict[date, dict[HouseKey, HouseKey | None]]
    dropped_keys_count: int = 0

    def to_reference(self, day: date, canon_key: HouseKey) -> HouseKey | None:
        key_map = self.day_key_maps.get(day)
        if not key_map:
            return canon_key if canon_key in self.reference.house_subqueues else None
        if canon_key in key_map:
            return key_map[canon_key]
        return canon_key if canon_key in self.reference.house_subqueues else None


@dataclass(frozen=True, slots=True)
class SubqueuesRegistryIndex:
    """Pure in-memory index over subqueues/registry.json for house-level analytics."""

    reference_version: str | None
    total_houses: int
    house_subqueues: dict[HouseKey, tuple[str, ...]]
    lookup_to_canonical: dict[HouseKey, HouseKey]
    house_okruh: dict[HouseKey, str]
    okruh_names: dict[str, str]
    okruh_total_houses: dict[str, int]
    tuple_counts: dict[tuple[str, ...], int]


def build_subqueues_registry_index(
    registry_payload: Mapping[str, Any] | None,
    *,
    settlement_to_okruh: Mapping[str, tuple[str, str]] | None = None,
) -> SubqueuesRegistryIndex | None:
    """Build an in-memory SubqueuesRegistryIndex from a subqueue-registry JSON payload."""
    if not isinstance(registry_payload, Mapping):
        return None
    items = registry_payload.get("items")
    if not isinstance(items, Sequence) or isinstance(items, (str, bytes)):
        return None

    raw_ref = registry_payload.get("reference_version")
    ref_version = str(raw_ref) if isinstance(raw_ref, str) and raw_ref else None

    house_subqueues_sets: dict[HouseKey, set[str]] = defaultdict(set)
    lookup_to_canonical: dict[HouseKey, HouseKey] = {}
    house_settlement_names: dict[HouseKey, str] = {}

    for item in items:
        if not isinstance(item, Mapping):
            continue
        sid = str(item.get("settlement_id") or "").strip()
        sname = str(item.get("settlement") or sid).strip()
        canon_street = normalize_lookup_text(str(item.get("canonical_street") or "").strip())
        house_norm = _canonical_house_key(str(item.get("house_key") or ""))
        if not canon_street or not house_norm:
            continue

        raw_sqs = item.get("subqueues")
        if not isinstance(raw_sqs, Sequence) or isinstance(raw_sqs, (str, bytes)):
            continue
        sqs = [str(sq).strip() for sq in raw_sqs if str(sq).strip() in SUBQUEUE_IDS]
        if not sqs:
            continue

        canon_key: HouseKey = (sid, canon_street, house_norm)
        house_subqueues_sets[canon_key].update(sqs)
        lookup_to_canonical[canon_key] = canon_key
        if sid and sname:
            house_settlement_names[canon_key] = sname

        aliases = item.get("aliases")
        if isinstance(aliases, Sequence) and not isinstance(aliases, (str, bytes)):
            for alias in aliases:
                alias_norm = normalize_lookup_text(str(alias or "").strip())
                if alias_norm:
                    lookup_to_canonical[(sid, alias_norm, house_norm)] = canon_key

    house_subqueues: dict[HouseKey, tuple[str, ...]] = {}
    tuple_counts: dict[tuple[str, ...], int] = defaultdict(int)
    house_okruh: dict[HouseKey, str] = {}
    okruh_names: dict[str, str] = {}
    okruh_total_houses: dict[str, int] = defaultdict(int)

    for canon_key, sq_set in house_subqueues_sets.items():
        sq_tuple = tuple(sorted(sq_set))
        house_subqueues[canon_key] = sq_tuple
        tuple_counts[sq_tuple] += 1

        sid = canon_key[0]
        mapped = settlement_to_okruh.get(sid) if settlement_to_okruh else None
        if mapped is not None:
            okruh_id, okruh_name = mapped
        else:
            sname = house_settlement_names.get(canon_key, sid)
            if sid == "UA68040390010018125" or sname.startswith("м."):
                okruh_id, okruh_name = _DEFAULT_CITY_OKRUH_ID, _DEFAULT_CITY_OKRUH_NAME
            else:
                okruh_id = f"settlement_{sid}" if sid else "unknown"
                okruh_name = sname or "Невідомий округ"
        house_okruh[canon_key] = okruh_id
        okruh_names[okruh_id] = okruh_name
        okruh_total_houses[okruh_id] += 1

    return SubqueuesRegistryIndex(
        reference_version=ref_version,
        total_houses=len(house_subqueues),
        house_subqueues=house_subqueues,
        lookup_to_canonical=lookup_to_canonical,
        house_okruh=house_okruh,
        okruh_names=okruh_names,
        okruh_total_houses=dict(okruh_total_houses),
        tuple_counts=dict(tuple_counts),
    )


def _count_telemetry_issues(
    telemetry_records: Sequence[Mapping[str, Any]] | None,
    *,
    contours: frozenset[str],
) -> int | None:
    if telemetry_records is None:
        return None
    issues = 0
    for rec in telemetry_records:
        if not isinstance(rec, Mapping):
            continue
        if rec.get("contour") not in contours:
            continue
        if (
            rec.get("source_state") not in _HEALTHY_SOURCE_STATES
            or rec.get("status") in _ISSUE_TELEMETRY_STATUSES
        ):
            issues += 1
    return issues


def _apply_telemetry_coverage(coverage: str, issues: int | None) -> Any:
    if coverage == "complete" and issues is not None and issues > 0:
        return "partial"
    return coverage


def _map_registry_keys(
    src: SubqueuesRegistryIndex,
    ref: SubqueuesRegistryIndex,
) -> dict[HouseKey, HouseKey | None]:
    """Map canonical keys of src onto canonical keys of ref via direct key or aliases."""
    if src is ref:
        return {}
    aliases_by_canon: dict[HouseKey, list[HouseKey]] = defaultdict(list)
    for lookup_key, canon_key in src.lookup_to_canonical.items():
        if lookup_key != canon_key:
            aliases_by_canon[canon_key].append(lookup_key)

    mapping: dict[HouseKey, HouseKey | None] = {}
    for canon_key in src.house_subqueues:
        target = ref.lookup_to_canonical.get(canon_key)
        if target is None:
            for alias_key in aliases_by_canon.get(canon_key, ()):
                candidate = ref.lookup_to_canonical.get(alias_key)
                if candidate is not None:
                    target = candidate
                    break
        mapping[canon_key] = target
    return mapping


def _build_weekly_registry_view(
    week_days: Sequence[date],
    resolved_registries: Mapping[date, SubqueuesRegistryIndex],
    reference: SubqueuesRegistryIndex,
) -> _WeeklyRegistryView:
    key_map_cache: dict[int, dict[HouseKey, HouseKey | None]] = {}
    day_key_maps: dict[date, dict[HouseKey, HouseKey | None]] = {}
    dropped_src_keys: set[HouseKey] = set()
    for day in week_days:
        reg = resolved_registries.get(day)
        if reg is None:
            continue
        reg_id = id(reg)
        if reg_id not in key_map_cache:
            mapped = _map_registry_keys(reg, reference)
            key_map_cache[reg_id] = mapped
            for src_key, target_key in mapped.items():
                if target_key is None:
                    dropped_src_keys.add(src_key)
        day_key_maps[day] = key_map_cache[reg_id]
    return _WeeklyRegistryView(
        reference=reference,
        day_registries=dict(resolved_registries),
        day_key_maps=day_key_maps,
        dropped_keys_count=len(dropped_src_keys),
    )


def weekly_registry_dropped_keys(
    daily_registries: Mapping[date, SubqueuesRegistryIndex] | None,
) -> int:
    """Count distinct historical canonical keys absent from the latest weekly registry."""
    if not daily_registries:
        return 0
    sorted_days = sorted(daily_registries)
    reference = daily_registries[sorted_days[-1]]
    view = _build_weekly_registry_view(sorted_days, daily_registries, reference)
    return view.dropped_keys_count


def _calc_affected_pct(affected: int, total: int) -> float | None:
    if total <= 0:
        return None
    return round((affected / total) * 100.0, 1)


def _grid_to_intervals(
    grid_48: str,
    target_date: date,
    tz: ZoneInfo,
) -> list[tuple[datetime, datetime]]:
    day_start, _ = day_bounds(target_date, tz)
    intervals: list[tuple[datetime, datetime]] = []
    run_start: int | None = None
    for idx, ch in enumerate(grid_48):
        if ch == "0":
            if run_start is None:
                run_start = idx
        elif run_start is not None:
            intervals.append(
                (
                    day_start + timedelta(minutes=30 * run_start),
                    day_start + timedelta(minutes=30 * idx),
                )
            )
            run_start = None
    if run_start is not None:
        intervals.append(
            (
                day_start + timedelta(minutes=30 * run_start),
                day_start + timedelta(minutes=30 * len(grid_48)),
            )
        )
    return intervals


def _combine_subqueue_grids(sq_tuple: tuple[str, ...], subqueue_grids: Mapping[str, str]) -> str:
    if len(sq_tuple) == 1:
        return subqueue_grids.get(sq_tuple[0], ALL_LIGHT_GRID_48)
    grids = [subqueue_grids.get(sq, ALL_LIGHT_GRID_48) for sq in sq_tuple]
    return "".join("0" if any(grid[slot] == "0" for grid in grids) else "1" for slot in range(48))


def merge_intervals(
    intervals: Sequence[tuple[datetime, datetime]],
) -> list[tuple[datetime, datetime]]:
    """Sort and merge overlapping or adjacent timezone-aware [start, end) intervals."""
    valid: list[tuple[datetime, datetime]] = []
    for raw_start, raw_end in intervals:
        start = ensure_aware(raw_start)
        end = ensure_aware(raw_end)
        if end.astimezone(UTC) > start.astimezone(UTC):
            valid.append((start, end))

    if not valid:
        return []

    valid.sort(key=lambda pair: (pair[0].astimezone(UTC), pair[1].astimezone(UTC)))
    merged: list[tuple[datetime, datetime]] = [valid[0]]
    for start, end in valid[1:]:
        prev_start, prev_end = merged[-1]
        if start.astimezone(UTC) <= prev_end.astimezone(UTC):
            new_end = end if end.astimezone(UTC) > prev_end.astimezone(UTC) else prev_end
            merged[-1] = (prev_start, new_end)
        else:
            merged.append((start, end))
    return merged


def _intervals_hours(intervals: Sequence[tuple[datetime, datetime]]) -> float:
    merged = merge_intervals(intervals)
    total_seconds = sum(
        (end.astimezone(UTC) - start.astimezone(UTC)).total_seconds() for start, end in merged
    )
    return total_seconds / 3600.0


def _parse_iso_aware(raw: Any, tz: ZoneInfo) -> datetime | None:
    if not isinstance(raw, str) or not raw:
        return None
    try:
        dt = datetime.fromisoformat(raw)
    except ValueError:
        return None
    if dt.tzinfo is None:
        return None
    return dt.astimezone(tz)


def _clip_interval(
    start: datetime,
    end: datetime,
    bound_start: datetime,
    bound_end: datetime,
) -> tuple[datetime, datetime] | None:
    s_utc = start.astimezone(UTC)
    e_utc = end.astimezone(UTC)
    bs_utc = bound_start.astimezone(UTC)
    be_utc = bound_end.astimezone(UTC)
    if e_utc <= bs_utc or s_utc >= be_utc or e_utc <= s_utc:
        return None
    clipped_start = start if s_utc >= bs_utc else bound_start
    clipped_end = end if e_utc <= be_utc else bound_end
    return (clipped_start, clipped_end)


def _format_int(value: int) -> str:
    return f"{value:,}".replace(",", " ")


def _format_day_dot(d: date) -> str:
    return d.strftime("%d.%m.%Y")


def _format_period_uk(start_day: date, end_day: date) -> str:
    if start_day.month == end_day.month and start_day.year == end_day.year:
        return f"{start_day.strftime('%d')}–{end_day.strftime('%d.%m.%Y')}"
    return f"{start_day.strftime('%d.%m')}–{end_day.strftime('%d.%m.%Y')}"


def _unavailable_address_facts(target_date: date) -> _DayAddressFacts:
    return _DayAddressFacts(
        target_date=target_date,
        data_available=False,
        coverage="missing",
        observed_until_at=None,
        events_count=0,
        canceled_count=0,
        affected_settlements={},
        unique_streets=set(),
        streets_without_house_numbers=set(),
        house_outage_occurrences=0,
        open_ended_events_count=0,
        closed_house_intervals={},
        open_ended_house_intervals={},
        all_closed_event_intervals=[],
        settlement_events={},
        settlement_streets={},
        settlement_house_intervals={},
        total_house_hours_raw=0.0,
        estimated_open_ended_hours_raw=0.0,
        by_settlement=[],
        avg_hours_per_house=None,
        max_hours=None,
        max_hours_settlement=None,
        active_window_hours=None,
    )


def _canonical_house_key(raw_house: str) -> str:
    """Normalize a house token via unified houses.classify_house_token()."""
    stripped = raw_house.strip()
    if not stripped:
        return ""
    classified = classify_house_token(stripped)
    if classified.house_key:
        return classified.house_key
    return normalize_lookup_text(stripped) or stripped


def _collect_day_address_facts(
    target_date: date,
    slice_payload: Mapping[str, Any] | None,
    *,
    dataset: Literal["emergency", "planned"],
    tz: ZoneInfo,
) -> _DayAddressFacts:
    if not isinstance(slice_payload, Mapping):
        return _unavailable_address_facts(target_date)
    raw_status = slice_payload.get("status")
    if not isinstance(raw_status, str) or raw_status in _UNAVAILABLE_SLICE_STATUSES:
        return _unavailable_address_facts(target_date)

    coverage: Literal["complete", "state_at_rollover"] = (
        "complete" if dataset == "emergency" else "state_at_rollover"
    )
    day_start, day_end = day_bounds(target_date, tz)
    events = slice_payload.get("events", [])
    if not isinstance(events, Sequence):
        events = []

    observed_candidates: list[datetime] = []
    slice_gen = _parse_iso_aware(slice_payload.get("generated_at"), tz)

    events_count = 0
    canceled_count = 0
    affected_settlements: dict[str, str] = {}
    unique_streets: set[tuple[str, str]] = set()
    streets_without_houses: set[tuple[str, str]] = set()
    house_outage_occurrences = 0
    open_ended_events_count = 0
    closed_house_intervals: dict[HouseKey, list[tuple[datetime, datetime]]] = defaultdict(list)
    open_ended_house_intervals: dict[HouseKey, list[tuple[datetime, datetime]]] = defaultdict(list)
    excluded_house_keys: set[HouseKey] = set()
    street_display_names: dict[tuple[str, str], str] = {}
    all_closed_event_intervals: list[tuple[datetime, datetime]] = []
    settlement_events: dict[str, int] = defaultdict(int)
    settlement_streets: dict[str, set[str]] = defaultdict(set)
    settlement_house_intervals: dict[
        str, dict[tuple[str, str], list[tuple[datetime, datetime]]]
    ] = defaultdict(lambda: defaultdict(list))

    for ev in events:
        if not isinstance(ev, Mapping):
            continue
        last_seen = _parse_iso_aware(ev.get("last_seen_at"), tz)
        if last_seen is not None:
            observed_candidates.append(last_seen)

        start_dt = _parse_iso_aware(ev.get("starts_at"), tz)
        if start_dt is None:
            continue

        if ev.get("state") == "canceled":
            canceled_count += 1
            continue

        state_str = str(ev.get("state") or "")
        resolved_dt = (
            _parse_iso_aware(ev.get("resolved_at"), tz) if state_str in _CLOSED_STATES else None
        )
        ends_dt = _parse_iso_aware(ev.get("ends_at"), tz)
        if state_str == "completed":
            if resolved_dt is not None and ends_dt is not None:
                end_dt: datetime | None = min(
                    resolved_dt, ends_dt, key=lambda dt: dt.astimezone(UTC)
                )
            else:
                end_dt = ends_dt if ends_dt is not None else resolved_dt
        elif state_str == "restored":
            end_dt = resolved_dt if resolved_dt is not None else ends_dt
        else:
            end_dt = ends_dt

        clipped_closed: tuple[datetime, datetime] | None = None
        clipped_open: tuple[datetime, datetime] | None = None
        is_open_ended = end_dt is None

        if is_open_ended:
            if start_dt.astimezone(UTC) >= day_end.astimezone(UTC):
                continue
            open_ended_events_count += 1
            est_end = last_seen if last_seen is not None else start_dt
            clipped_open = _clip_interval(start_dt, est_end, day_start, day_end)
        else:
            assert end_dt is not None
            clipped_closed = _clip_interval(start_dt, end_dt, day_start, day_end)
            if clipped_closed is None:
                continue
            all_closed_event_intervals.append(clipped_closed)

        events_count += 1
        territory = ev.get("territory")
        if isinstance(territory, Mapping):
            sid = str(territory.get("settlement_id") or "")
            sname = str(territory.get("settlement") or sid)
        else:
            sid = ""
            sname = ""

        if sid:
            affected_settlements[sid] = sname
            settlement_events[sid] += 1

        addresses = ev.get("addresses", [])
        if not isinstance(addresses, Sequence):
            continue

        for addr in addresses:
            if not isinstance(addr, Mapping):
                continue
            street_name = str(addr.get("street") or "").strip()
            street_key = normalize_lookup_text(street_name)
            if not street_key:
                continue
            unique_streets.add((sid, street_key))
            street_display_names.setdefault((sid, street_key), street_name)
            if sid:
                settlement_streets[sid].add(street_key)

            houses_raw = addr.get("houses", [])
            houses_list: list[str] = []
            seen_house_keys: set[str] = set()
            if isinstance(houses_raw, Sequence) and not isinstance(houses_raw, (str, bytes)):
                for raw_h in houses_raw:
                    raw_s = str(raw_h).strip()
                    if not raw_s:
                        continue
                    classified = classify_house_token(raw_s)
                    key = (
                        classified.house_key
                        if classified.house_key
                        else (normalize_lookup_text(raw_s) or raw_s)
                    )
                    if classified.disposition == "excluded":
                        excluded_house_keys.add((sid, street_key, key))
                    if key not in seen_house_keys:
                        seen_house_keys.add(key)
                        houses_list.append(key)
            if not houses_list:
                streets_without_houses.add((sid, street_key))
                continue

            if clipped_closed is not None:
                for house in houses_list:
                    closed_house_intervals[(sid, street_key, house)].append(clipped_closed)
                    house_outage_occurrences += 1
                    if sid:
                        settlement_house_intervals[sid][(street_key, house)].append(clipped_closed)
            elif clipped_open is not None:
                for house in houses_list:
                    open_ended_house_intervals[(sid, street_key, house)].append(clipped_open)

    observed_dt = (
        max(observed_candidates, key=lambda dt: dt.astimezone(UTC))
        if observed_candidates
        else slice_gen
    )
    observed_until_at = format_iso(observed_dt, tz) if observed_dt is not None else None

    by_settlement: list[dict[str, Any]] = []
    max_hours = 0.0
    max_hours_settlement: str | None = None

    for sid, sname in sorted(affected_settlements.items()):
        s_houses = settlement_house_intervals.get(sid, {})
        house_durations = [_intervals_hours(ivs) for ivs in s_houses.values()]
        s_total = sum(house_durations)
        s_unique_houses = len(house_durations)
        s_avg = s_total / s_unique_houses if s_unique_houses > 0 else 0.0
        s_max = max(house_durations) if house_durations else 0.0
        if s_unique_houses > 0 and (max_hours_settlement is None or s_max > max_hours):
            max_hours = s_max
            max_hours_settlement = sname
        by_settlement.append(
            {
                "settlement_id": sid,
                "settlement": sname,
                "events_count": settlement_events[sid],
                "unique_streets": len(settlement_streets[sid]),
                "unique_houses": s_unique_houses,
                "avg_hours_per_house": round(s_avg, 1),
                "max_hours": round(s_max, 1),
                "total_house_hours": round(s_total, 1),
            }
        )

    by_settlement.sort(
        key=lambda row: (-row["total_house_hours"], -row["unique_houses"], row["settlement_id"])
    )

    all_house_durations = [_intervals_hours(ivs) for ivs in closed_house_intervals.values()]
    total_house_hours_raw = sum(all_house_durations)
    unique_houses_count = len(all_house_durations)
    avg_hours = total_house_hours_raw / unique_houses_count if unique_houses_count > 0 else 0.0
    if unique_houses_count == 0:
        max_hours = 0.0
        max_hours_settlement = None

    est_open_hours_raw = sum(_intervals_hours(ivs) for ivs in open_ended_house_intervals.values())
    active_window = _intervals_hours(all_closed_event_intervals)

    return _DayAddressFacts(
        target_date=target_date,
        data_available=True,
        coverage=coverage,
        observed_until_at=observed_until_at,
        events_count=events_count,
        canceled_count=canceled_count,
        affected_settlements=affected_settlements,
        unique_streets=unique_streets,
        streets_without_house_numbers=streets_without_houses,
        house_outage_occurrences=house_outage_occurrences,
        open_ended_events_count=open_ended_events_count,
        closed_house_intervals=dict(closed_house_intervals),
        open_ended_house_intervals=dict(open_ended_house_intervals),
        all_closed_event_intervals=all_closed_event_intervals,
        settlement_events=dict(settlement_events),
        settlement_streets={k: set(v) for k, v in settlement_streets.items()},
        settlement_house_intervals={k: dict(v) for k, v in settlement_house_intervals.items()},
        total_house_hours_raw=total_house_hours_raw,
        estimated_open_ended_hours_raw=est_open_hours_raw,
        by_settlement=by_settlement,
        avg_hours_per_house=round(avg_hours, 1),
        max_hours=round(max_hours, 1),
        max_hours_settlement=max_hours_settlement,
        active_window_hours=round(active_window, 1),
        excluded_house_keys=excluded_house_keys,
        street_display_names=street_display_names,
    )


def _format_daily_address_section(
    facts: _DayAddressFacts,
    *,
    dataset: Literal["emergency", "planned"],
    registry_index: SubqueuesRegistryIndex | None = None,
    telemetry_issues_count: int | None = None,
) -> dict[str, Any]:
    label = "Аварійні" if dataset == "emergency" else "Планові"
    day_str = _format_day_dot(facts.target_date)
    if not facts.data_available:
        return {
            "data_available": False,
            "coverage": "missing",
            "observed_until_at": None,
            "events_count": None,
            "canceled_count": None,
            "affected_settlements": None,
            "unique_streets": None,
            "unique_houses": None,
            "house_outage_occurrences": None,
            "streets_without_house_numbers": None,
            "has_open_ended_events": False,
            "open_ended_events_count": None,
            "open_ended_unique_houses": None,
            "estimated_open_ended_house_hours": None,
            "avg_hours_per_house": None,
            "max_hours": None,
            "max_hours_settlement": None,
            "active_window_hours": None,
            "total_house_hours": None,
            "affected_addresses_pct": None,
            "telemetry_issues_count": telemetry_issues_count,
            "by_settlement": [],
            "summary_text": f"{label} за {day_str}: дані за добу відсутні.",
        }

    unique_houses = len(facts.closed_house_intervals)
    open_unique_houses = len(facts.open_ended_house_intervals)
    has_open = facts.open_ended_events_count > 0
    scope_note = " (зафіксовано до закриття доби)" if dataset == "planned" else ""
    effective_coverage = _apply_telemetry_coverage(facts.coverage, telemetry_issues_count)
    pct: float | None = None
    if registry_index is not None:
        matched_keys: set[HouseKey] = set()
        for raw_key in facts.closed_house_intervals:
            if raw_key in facts.excluded_house_keys:
                continue
            canon = registry_index.lookup_to_canonical.get(raw_key)
            if canon is not None:
                matched_keys.add(canon)
        pct = _calc_affected_pct(len(matched_keys), registry_index.total_houses)

    if facts.events_count == 0:
        summary = f"{label} за {day_str}{scope_note}: відключень не зафіксовано."
    else:
        extras: list[str] = []
        if facts.streets_without_house_numbers:
            extras.append(f"+ {len(facts.streets_without_house_numbers)} вул. без номерів")
        if has_open:
            extras.append(f"+ {facts.open_ended_events_count} незакрита подія без часу завершення")
        extra_str = f" ({'; '.join(extras)})" if extras else ""
        avg_val = facts.avg_hours_per_house
        avg_str = f"{avg_val:.1f}" if avg_val is not None else "0"
        summary = (
            f"{label} за {day_str}{scope_note}: {len(facts.affected_settlements)} н.п., "
            f"{len(facts.unique_streets)} вулиць, {_format_int(unique_houses)} будинків"
            f"{extra_str}; підтверджено в середньому {avg_str} год без світла."
        )

    return {
        "data_available": True,
        "coverage": effective_coverage,
        "observed_until_at": facts.observed_until_at,
        "events_count": facts.events_count,
        "canceled_count": facts.canceled_count,
        "affected_settlements": len(facts.affected_settlements),
        "unique_streets": len(facts.unique_streets),
        "unique_houses": unique_houses,
        "house_outage_occurrences": facts.house_outage_occurrences,
        "streets_without_house_numbers": len(facts.streets_without_house_numbers),
        "has_open_ended_events": has_open,
        "open_ended_events_count": facts.open_ended_events_count,
        "open_ended_unique_houses": open_unique_houses,
        "estimated_open_ended_house_hours": round(facts.estimated_open_ended_hours_raw, 1),
        "avg_hours_per_house": facts.avg_hours_per_house,
        "max_hours": facts.max_hours,
        "max_hours_settlement": facts.max_hours_settlement,
        "active_window_hours": facts.active_window_hours,
        "total_house_hours": round(facts.total_house_hours_raw, 1),
        "affected_addresses_pct": pct,
        "telemetry_issues_count": telemetry_issues_count,
        "by_settlement": facts.by_settlement,
        "summary_text": summary,
    }


def _collect_day_gpv_facts(
    target_date: date,
    gpv_slice: Mapping[str, Any] | None,
) -> _DayGpvFacts:
    if not isinstance(gpv_slice, Mapping):
        return _DayGpvFacts(
            target_date=target_date,
            data_available=False,
            coverage="missing",
            canceled=False,
            source_slice_status=None,
            revision=None,
            avg_outage_hours=None,
            min_outage_hours=None,
            max_outage_hours=None,
            by_subqueue=None,
        )

    raw_status = gpv_slice.get("status")
    status_str = str(raw_status) if isinstance(raw_status, str) else None
    raw_rev = gpv_slice.get("revision")
    revision = raw_rev if isinstance(raw_rev, int) and not isinstance(raw_rev, bool) else None

    if status_str is None or status_str in _UNAVAILABLE_SLICE_STATUSES:
        return _DayGpvFacts(
            target_date=target_date,
            data_available=False,
            coverage="missing",
            canceled=False,
            source_slice_status=status_str,
            revision=revision,
            avg_outage_hours=None,
            min_outage_hours=None,
            max_outage_hours=None,
            by_subqueue=None,
        )

    canceled = status_str == "canceled"
    coverage: Literal["complete", "partial"] = "partial" if canceled else "complete"
    subqueues_raw = gpv_slice.get("subqueues", {})
    subqueues_map = subqueues_raw if isinstance(subqueues_raw, Mapping) else {}

    by_subqueue: dict[str, dict[str, float]] = {}
    subqueue_grids: dict[str, str] = {}
    missing_subqueues: list[str] = []
    outage_values: list[float] = []
    for sq in SUBQUEUE_IDS:
        sq_entry = subqueues_map.get(sq)
        grid = ALL_LIGHT_GRID_48
        has_valid_grid = False
        if isinstance(sq_entry, Mapping):
            candidate = sq_entry.get("grid_48")
            if isinstance(candidate, str) and len(candidate) == 48:
                grid = candidate
                has_valid_grid = True
        if not has_valid_grid:
            missing_subqueues.append(sq)
        subqueue_grids[sq] = grid
        outage_h = round(grid.count("0") * 0.5, 1)
        light_h = round(24.0 - outage_h, 1)
        by_subqueue[sq] = {"outage_hours": outage_h, "light_hours": light_h}
        outage_values.append(outage_h)

    if not canceled and missing_subqueues:
        coverage = "partial"

    avg_h = round(sum(outage_values) / len(outage_values), 1)
    min_h = round(min(outage_values), 1)
    max_h = round(max(outage_values), 1)

    return _DayGpvFacts(
        target_date=target_date,
        data_available=True,
        coverage=coverage,
        canceled=canceled,
        source_slice_status=status_str,
        revision=revision,
        avg_outage_hours=avg_h,
        min_outage_hours=min_h,
        max_outage_hours=max_h,
        by_subqueue=by_subqueue,
        subqueue_grids=subqueue_grids,
        missing_subqueues=tuple(missing_subqueues),
    )


def _format_daily_gpv_section(
    facts: _DayGpvFacts,
    *,
    registry_index: SubqueuesRegistryIndex | None = None,
    telemetry_issues_count: int | None = None,
) -> dict[str, Any]:
    day_str = _format_day_dot(facts.target_date)
    affected_houses: int | None = None
    total_house_hours: float | None = None
    avg_hours_per_house: float | None = None
    reg_ref = registry_index.reference_version if registry_index is not None else None
    effective_coverage = _apply_telemetry_coverage(facts.coverage, telemetry_issues_count)

    if facts.data_available and registry_index is not None and facts.subqueue_grids is not None:
        affected = 0
        total_raw = 0.0
        for sq_tuple, cnt in registry_index.tuple_counts.items():
            combined_grid = _combine_subqueue_grids(sq_tuple, facts.subqueue_grids)
            hours = combined_grid.count("0") * 0.5
            if hours > 0:
                affected += cnt
                total_raw += cnt * hours
        affected_houses = affected
        total_house_hours = round(total_raw, 1)
        avg_hours_per_house = round(total_raw / affected, 1) if affected > 0 else 0.0

    if not facts.data_available:
        summary = f"ГПВ за {day_str}: графік за добу відсутній або не застосовувався."
    elif facts.canceled:
        summary = (
            f"ГПВ за {day_str} (скасовано, ред. №{facts.revision or 0}): "
            f"до скасування у середньому {facts.avg_outage_hours:.1f} капсуло-год без світла."
        )
    else:
        summary = (
            f"ГПВ за {day_str} (ред. №{facts.revision or 0}): "
            f"у середньому {facts.avg_outage_hours:.1f} капсуло-год без світла "
            f"(від {facts.min_outage_hours:.1f} до {facts.max_outage_hours:.1f} по підчергах)."
        )
        if facts.missing_subqueues:
            summary += f" (немає графіка для підчерг: {', '.join(facts.missing_subqueues)})"

    return {
        "data_available": facts.data_available,
        "coverage": effective_coverage,
        "canceled": facts.canceled,
        "source_slice_status": facts.source_slice_status,
        "duration_semantics": "wall_clock_capsules_30m",
        "revision": facts.revision,
        "avg_outage_hours": facts.avg_outage_hours,
        "min_outage_hours": facts.min_outage_hours,
        "max_outage_hours": facts.max_outage_hours,
        "by_subqueue": facts.by_subqueue,
        "affected_houses": affected_houses,
        "total_house_hours": total_house_hours,
        "avg_hours_per_house": avg_hours_per_house,
        "registry_reference_version": reg_ref,
        "telemetry_issues_count": telemetry_issues_count,
        "summary_text": summary,
    }


def _collect_day_combined_contributions(
    target_date: date,
    *,
    em_facts: _DayAddressFacts,
    pl_facts: _DayAddressFacts,
    gpv_facts: _DayGpvFacts,
    registry_index: SubqueuesRegistryIndex,
    tz: ZoneInfo,
) -> tuple[
    dict[HouseKey, float],
    float,
    set[HouseKey],
    float,
    float,
]:
    """Compute per-day matched house union hours, unmatched hours, and individual sum."""
    em_matched: dict[HouseKey, list[tuple[datetime, datetime]]] = defaultdict(list)
    pl_matched: dict[HouseKey, list[tuple[datetime, datetime]]] = defaultdict(list)
    em_unmatched: dict[HouseKey, list[tuple[datetime, datetime]]] = defaultdict(list)
    pl_unmatched: dict[HouseKey, list[tuple[datetime, datetime]]] = defaultdict(list)

    for raw_key, ivs in em_facts.closed_house_intervals.items():
        canon = registry_index.lookup_to_canonical.get(raw_key)
        if canon is not None:
            em_matched[canon].extend(ivs)
        elif raw_key not in em_facts.excluded_house_keys:
            em_unmatched[raw_key].extend(ivs)

    for raw_key, ivs in pl_facts.closed_house_intervals.items():
        canon = registry_index.lookup_to_canonical.get(raw_key)
        if canon is not None:
            pl_matched[canon].extend(ivs)
        elif raw_key not in pl_facts.excluded_house_keys:
            pl_unmatched[raw_key].extend(ivs)

    gpv_active = (
        gpv_facts.data_available and not gpv_facts.canceled and gpv_facts.subqueue_grids is not None
    )
    tuple_hours: dict[tuple[str, ...], float] = {}
    tuple_intervals: dict[tuple[str, ...], list[tuple[datetime, datetime]]] = {}
    if gpv_active:
        assert gpv_facts.subqueue_grids is not None
        for sq_tuple in registry_index.tuple_counts:
            combined_grid = _combine_subqueue_grids(sq_tuple, gpv_facts.subqueue_grids)
            ivs = _grid_to_intervals(combined_grid, target_date, tz) if "0" in combined_grid else []
            tuple_intervals[sq_tuple] = ivs
            tuple_hours[sq_tuple] = _intervals_hours(ivs)

    matched_house_hours: dict[HouseKey, float] = {}
    event_keys = set(em_matched) | set(pl_matched)
    individual_sum_raw = 0.0

    for canon_key, sq_tuple in registry_index.house_subqueues.items():
        gpv_h = tuple_hours.get(sq_tuple, 0.0) if gpv_active else 0.0
        if canon_key in event_keys:
            em_ivs = em_matched.get(canon_key, [])
            pl_ivs = pl_matched.get(canon_key, [])
            gpv_ivs = tuple_intervals.get(sq_tuple, []) if gpv_active else []
            individual_sum_raw += _intervals_hours(em_ivs) + _intervals_hours(pl_ivs) + gpv_h
            union_h = _intervals_hours([*em_ivs, *pl_ivs, *gpv_ivs])
        else:
            individual_sum_raw += gpv_h
            union_h = gpv_h
        if union_h > 0:
            matched_house_hours[canon_key] = union_h

    unmatched_keys = set(em_unmatched) | set(pl_unmatched)
    unmatched_hours_raw = 0.0
    unmatched_affected: set[HouseKey] = set()
    for raw_key in unmatched_keys:
        em_ivs = em_unmatched.get(raw_key, [])
        pl_ivs = pl_unmatched.get(raw_key, [])
        if em_ivs and pl_ivs:
            individual_sum_raw += _intervals_hours(em_ivs) + _intervals_hours(pl_ivs)
            union_h = _intervals_hours([*em_ivs, *pl_ivs])
        else:
            ivs = em_ivs or pl_ivs
            union_h = _intervals_hours(ivs)
            individual_sum_raw += union_h
        if union_h > 0:
            unmatched_hours_raw += union_h
            unmatched_affected.add(raw_key)

    total_hours_raw = sum(matched_house_hours.values()) + unmatched_hours_raw
    return (
        matched_house_hours,
        unmatched_hours_raw,
        unmatched_affected,
        total_hours_raw,
        individual_sum_raw,
    )


def _format_okruh_rows(
    registry_index: SubqueuesRegistryIndex,
    okruh_affected: Mapping[str, int],
    okruh_hours: Mapping[str, float],
) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    for okruh_id, okruh_name in registry_index.okruh_names.items():
        total_h = registry_index.okruh_total_houses.get(okruh_id, 0)
        affected_h = okruh_affected.get(okruh_id, 0)
        hours_raw = okruh_hours.get(okruh_id, 0.0)
        rows.append(
            {
                "okruh_id": okruh_id,
                "okruh_name": okruh_name,
                "total_houses": total_h,
                "affected_houses": affected_h,
                "affected_addresses_pct": _calc_affected_pct(affected_h, total_h),
                "total_house_hours": round(hours_raw, 1),
                "avg_hours_per_house": round(hours_raw / affected_h, 1) if affected_h > 0 else 0.0,
            }
        )
    rows.sort(key=lambda row: (-row["total_house_hours"], -row["affected_houses"], row["okruh_id"]))
    return rows


def _format_unmatched_by_street(
    unmatched_keys: set[HouseKey],
    settlement_names: Mapping[str, str],
    street_names: Mapping[tuple[str, str], str],
    *,
    limit: int = 25,
) -> list[dict[str, Any]]:
    grouped: dict[tuple[str, str], set[str]] = defaultdict(set)
    for sid, street_key, house_key in unmatched_keys:
        grouped[(sid, street_key)].add(house_key)
    rows: list[dict[str, Any]] = []
    for (sid, street_key), houses in grouped.items():
        sname = settlement_names.get(sid, sid or "Невідомий н.п.")
        st_name = street_names.get((sid, street_key), street_key)
        rows.append(
            {
                "settlement_id": sid or "unknown",
                "settlement": sname,
                "street": st_name,
                "unmatched_houses_count": len(houses),
                "sample_houses": sorted(houses)[:10],
            }
        )
    rows.sort(key=lambda row: (-row["unmatched_houses_count"], row["settlement_id"], row["street"]))
    return rows[:limit]


def _build_daily_combined_section(
    target_date: date,
    *,
    em_facts: _DayAddressFacts,
    pl_facts: _DayAddressFacts,
    gpv_facts: _DayGpvFacts,
    registry_index: SubqueuesRegistryIndex,
    em_section: Mapping[str, Any],
    pl_section: Mapping[str, Any],
    gpv_section: Mapping[str, Any],
    tz: ZoneInfo,
) -> dict[str, Any]:
    day_str = _format_day_dot(target_date)
    any_data = em_facts.data_available or pl_facts.data_available or gpv_facts.data_available
    if not any_data:
        return {
            "data_available": False,
            "coverage": "missing",
            "total_registry_houses": registry_index.total_houses,
            "affected_houses": None,
            "affected_addresses_pct": None,
            "total_house_hours": None,
            "avg_hours_per_house": None,
            "overlap_house_hours": None,
            "unmatched_event_houses": None,
            "registry_reference_version": registry_index.reference_version,
            "by_okruh": [],
            "unmatched_by_street": [],
            "summary_text": f"Сукупно за {day_str}: дані за добу відсутні.",
        }

    (
        matched_hours,
        _unmatched_hours_raw,
        unmatched_affected,
        total_hours_raw,
        individual_sum_raw,
    ) = _collect_day_combined_contributions(
        target_date,
        em_facts=em_facts,
        pl_facts=pl_facts,
        gpv_facts=gpv_facts,
        registry_index=registry_index,
        tz=tz,
    )

    okruh_affected: dict[str, int] = defaultdict(int)
    okruh_hours: dict[str, float] = defaultdict(float)
    matched_only_sum = 0.0
    for canon_key, hours in matched_hours.items():
        matched_only_sum += hours
        okruh_id = registry_index.house_okruh[canon_key]
        okruh_affected[okruh_id] += 1
        okruh_hours[okruh_id] += hours

    affected_count = len(matched_hours)
    pct = _calc_affected_pct(affected_count, registry_index.total_houses)
    avg_hours = round(matched_only_sum / affected_count, 1) if affected_count > 0 else 0.0
    overlap_hours = round(max(0.0, individual_sum_raw - total_hours_raw), 1)

    covs = (em_section["coverage"], pl_section["coverage"], gpv_section["coverage"])
    if any(c in ("partial", "missing") for c in covs):
        combined_coverage: Literal["complete", "partial", "state_at_rollover"] = "partial"
    elif "state_at_rollover" in covs:
        combined_coverage = "state_at_rollover"
    else:
        combined_coverage = "complete"

    pct_str = f"{pct:.1f}%" if pct is not None else "—"
    summary = (
        f"Сукупно за {day_str}: {_format_int(affected_count)} з "
        f"{_format_int(registry_index.total_houses)} будинків ({pct_str}) зачеплено; "
        f"{round(total_hours_raw, 1):.1f} будинко-год "
        f"(перетин {overlap_hours:.1f} будинко-год)."
    )

    day_settlement_names = {**pl_facts.affected_settlements, **em_facts.affected_settlements}
    day_street_names = {**pl_facts.street_display_names, **em_facts.street_display_names}
    unmatched_by_street = _format_unmatched_by_street(
        unmatched_affected, day_settlement_names, day_street_names
    )

    return {
        "data_available": True,
        "coverage": combined_coverage,
        "total_registry_houses": registry_index.total_houses,
        "affected_houses": affected_count,
        "affected_addresses_pct": pct,
        "total_house_hours": round(total_hours_raw, 1),
        "avg_hours_per_house": avg_hours,
        "overlap_house_hours": overlap_hours,
        "unmatched_event_houses": len(unmatched_affected),
        "registry_reference_version": registry_index.reference_version,
        "by_okruh": _format_okruh_rows(registry_index, okruh_affected, okruh_hours),
        "unmatched_by_street": unmatched_by_street,
        "summary_text": summary,
    }


def build_daily_stats(
    target_date: date,
    *,
    community_id: str,
    generated_at: datetime,
    emergency_slice: Mapping[str, Any] | None,
    planned_slice: Mapping[str, Any] | None,
    gpv_slice: Mapping[str, Any] | None,
    tz: ZoneInfo = KYIV_TZ,
    schema_version: str = "1.0",
    revision: int = 1,
    is_final: bool = True,
    finalized_at: datetime | None = None,
    registry_index: SubqueuesRegistryIndex | None = None,
    telemetry_records: Sequence[Mapping[str, Any]] | None = None,
) -> dict[str, Any]:
    """Compute daily outage and GPV analytics from archived day slices."""
    aware_gen = ensure_aware(generated_at, tz)
    aware_fin = ensure_aware(finalized_at, tz) if finalized_at is not None else aware_gen

    em_facts = _collect_day_address_facts(target_date, emergency_slice, dataset="emergency", tz=tz)
    pl_facts = _collect_day_address_facts(target_date, planned_slice, dataset="planned", tz=tz)
    gpv_facts = _collect_day_gpv_facts(target_date, gpv_slice)

    em_issues = _count_telemetry_issues(telemetry_records, contours=frozenset({"emergency"}))
    pl_issues = _count_telemetry_issues(telemetry_records, contours=frozenset({"planned"}))
    gpv_issues = _count_telemetry_issues(
        telemetry_records, contours=frozenset({"gpv-today", "gpv"})
    )

    em_section = _format_daily_address_section(
        em_facts,
        dataset="emergency",
        registry_index=registry_index,
        telemetry_issues_count=em_issues,
    )
    pl_section = _format_daily_address_section(
        pl_facts,
        dataset="planned",
        registry_index=registry_index,
        telemetry_issues_count=pl_issues,
    )
    gpv_section = _format_daily_gpv_section(
        gpv_facts,
        registry_index=registry_index,
        telemetry_issues_count=gpv_issues,
    )

    payload: dict[str, Any] = {
        "schema_version": schema_version,
        "community_id": community_id,
        "date": target_date.isoformat(),
        "generated_at": format_iso(aware_gen, tz),
        "finalized_at": format_iso(aware_fin, tz) if is_final else None,
        "revision": revision,
        "status": "ok",
        "is_final": is_final,
        "emergency": em_section,
        "planned": pl_section,
        "gpv": gpv_section,
    }
    if registry_index is not None:
        payload["combined"] = _build_daily_combined_section(
            target_date,
            em_facts=em_facts,
            pl_facts=pl_facts,
            gpv_facts=gpv_facts,
            registry_index=registry_index,
            em_section=em_section,
            pl_section=pl_section,
            gpv_section=gpv_section,
            tz=tz,
        )
    return payload


def _build_period_address_section(
    day_facts: Sequence[_DayAddressFacts],
    *,
    dataset: Literal["emergency", "planned"],
    start_day: date,
    end_day: date,
    period_kind: Literal["weekly", "monthly"] = "weekly",
    view: _WeeklyRegistryView | None = None,
    telemetry_issues_count: int | None = None,
) -> dict[str, Any]:
    label = "Аварійні" if dataset == "emergency" else "Планові"
    period_word = "тиждень" if period_kind == "weekly" else "місяць"
    unique_field = "unique_houses_week" if period_kind == "weekly" else "unique_houses_month"
    period_str = _format_period_uk(start_day, end_day)
    available_days = [f for f in day_facts if f.data_available]

    if not available_days:
        return {
            "data_available": False,
            "coverage": "missing",
            "events_count": None,
            "canceled_count": None,
            "affected_settlements": None,
            unique_field: None,
            "house_outage_occurrences": None,
            "total_house_hours": None,
            "avg_hours_per_affected_house": None,
            "open_ended_events_count": None,
            "estimated_open_ended_house_hours": None,
            "affected_addresses_pct": None,
            "telemetry_issues_count": telemetry_issues_count,
            "peak_day": None,
            "top_settlements": [],
            "days": [
                {
                    "date": f.target_date.isoformat(),
                    "data_available": False,
                    "events_count": None,
                    "unique_houses": None,
                    "avg_hours_per_house": None,
                    "total_house_hours": None,
                }
                for f in day_facts
            ],
            "summary_text": (
                f"{label} за {period_word} {period_str}: дані за {period_word} відсутні."
            ),
        }

    if len(available_days) == len(day_facts):
        coverage: Literal["complete", "partial", "state_at_rollover"] = (
            "complete" if dataset == "emergency" else "state_at_rollover"
        )
    else:
        coverage = "partial"
    coverage = _apply_telemetry_coverage(coverage, telemetry_issues_count)

    events_count = sum(f.events_count for f in available_days)
    canceled_count = sum(f.canceled_count for f in available_days)
    open_ended_count = sum(f.open_ended_events_count for f in available_days)
    est_open_hours = sum(f.estimated_open_ended_hours_raw for f in available_days)
    occurrences = sum(f.house_outage_occurrences for f in available_days)
    total_hours_raw = sum(f.total_house_hours_raw for f in available_days)

    def _canonicalize_key(day: date, raw_key: HouseKey) -> tuple[HouseKey, bool]:
        if view is None:
            return raw_key, False
        day_reg = view.day_registries.get(day)
        if day_reg is None:
            return raw_key, False
        canon = day_reg.lookup_to_canonical.get(raw_key)
        if canon is None:
            return raw_key, False
        ref_key = view.to_reference(day, canon)
        if ref_key is not None:
            return ref_key, True
        return canon, False

    unique_houses_set: set[HouseKey] = set()
    matched_houses_set: set[HouseKey] = set()
    settlement_names: dict[str, str] = {}
    settlement_events: dict[str, int] = defaultdict(int)
    settlement_houses: dict[str, set[tuple[str, str]]] = defaultdict(set)
    settlement_hours: dict[str, float] = defaultdict(float)

    for f in available_days:
        for raw_key in f.closed_house_intervals:
            canon_key, is_matched = _canonicalize_key(f.target_date, raw_key)
            unique_houses_set.add(canon_key)
            if is_matched and raw_key not in f.excluded_house_keys:
                matched_houses_set.add(canon_key)
        settlement_names.update(f.affected_settlements)
        for row in f.by_settlement:
            sid = str(row["settlement_id"])
            settlement_events[sid] += int(row["events_count"])
        for sid, hmap in f.settlement_house_intervals.items():
            for (street_key, house_key), ivs in hmap.items():
                canon_key, _ = _canonicalize_key(f.target_date, (sid, street_key, house_key))
                settlement_houses[sid].add((canon_key[1], canon_key[2]))
                settlement_hours[sid] += _intervals_hours(ivs)

    unique_houses_period = len(unique_houses_set)
    avg_per_house = total_hours_raw / unique_houses_period if unique_houses_period > 0 else 0.0
    pct: float | None = (
        _calc_affected_pct(len(matched_houses_set), view.reference.total_houses)
        if view is not None
        else None
    )

    days_list: list[dict[str, Any]] = []
    peak_day: dict[str, Any] | None = None
    for f in day_facts:
        if not f.data_available:
            days_list.append(
                {
                    "date": f.target_date.isoformat(),
                    "data_available": False,
                    "events_count": None,
                    "unique_houses": None,
                    "avg_hours_per_house": None,
                    "total_house_hours": None,
                }
            )
            continue
        day_unique = len(f.closed_house_intervals)
        day_total = round(f.total_house_hours_raw, 1)
        days_list.append(
            {
                "date": f.target_date.isoformat(),
                "data_available": True,
                "events_count": f.events_count,
                "unique_houses": day_unique,
                "avg_hours_per_house": f.avg_hours_per_house,
                "total_house_hours": day_total,
            }
        )
        if peak_day is None or day_total > peak_day["total_house_hours"]:
            peak_day = {
                "date": f.target_date.isoformat(),
                "unique_houses": day_unique,
                "total_house_hours": day_total,
            }

    top_settlements: list[dict[str, Any]] = [
        {
            "settlement_id": sid,
            "settlement": settlement_names[sid],
            "events_count": settlement_events[sid],
            unique_field: len(settlement_houses[sid]),
            "total_house_hours": round(settlement_hours[sid], 1),
        }
        for sid in settlement_names
    ]
    top_settlements.sort(
        key=lambda row: (
            -row["total_house_hours"],
            -row[unique_field],
            row["settlement_id"],
        )
    )
    top_settlements = top_settlements[:_TOP_SETTLEMENTS_LIMIT]

    scope_note = " (зафіксовано до закриття діб)" if dataset == "planned" else ""
    summary = (
        f"{label} за {period_word} {period_str}{scope_note}: {events_count} подій у "
        f"{len(settlement_names)} н.п., зачеплено {_format_int(unique_houses_period)} "
        f"унікальних будинків ({round(total_hours_raw, 1):.1f} будинко-годин)."
    )

    return {
        "data_available": True,
        "coverage": coverage,
        "events_count": events_count,
        "canceled_count": canceled_count,
        "affected_settlements": len(settlement_names),
        unique_field: unique_houses_period,
        "house_outage_occurrences": occurrences,
        "total_house_hours": round(total_hours_raw, 1),
        "avg_hours_per_affected_house": round(avg_per_house, 1),
        "open_ended_events_count": open_ended_count,
        "estimated_open_ended_house_hours": round(est_open_hours, 1),
        "affected_addresses_pct": pct,
        "telemetry_issues_count": telemetry_issues_count,
        "peak_day": peak_day,
        "top_settlements": top_settlements,
        "days": days_list,
        "summary_text": summary,
    }


def _build_period_gpv_section(
    day_facts: Sequence[_DayGpvFacts],
    *,
    start_day: date,
    end_day: date,
    period_kind: Literal["weekly", "monthly"] = "weekly",
    view: _WeeklyRegistryView | None = None,
    day_registries: Mapping[date, SubqueuesRegistryIndex] | None = None,
    fallback_registry: SubqueuesRegistryIndex | None = None,
    telemetry_issues_count: int | None = None,
) -> dict[str, Any]:
    period_word = "тиждень" if period_kind == "weekly" else "місяць"
    affected_field = "affected_houses_week" if period_kind == "weekly" else "affected_houses_month"
    period_str = _format_period_uk(start_day, end_day)
    available_days = [f for f in day_facts if f.data_available]
    days_list = [
        {
            "date": f.target_date.isoformat(),
            "data_available": f.data_available,
            "canceled": f.canceled,
            "avg_outage_hours": f.avg_outage_hours,
            "hours_by_subqueue": (
                {sq: f.by_subqueue[sq]["outage_hours"] for sq in SUBQUEUE_IDS}
                if f.data_available and f.by_subqueue is not None
                else None
            ),
        }
        for f in day_facts
    ]

    latest_registry: SubqueuesRegistryIndex | None = (
        view.reference if view is not None else fallback_registry
    )
    if view is None and day_registries:
        for f in reversed(day_facts):
            if f.target_date in day_registries:
                latest_registry = day_registries[f.target_date]
                break
    reg_ref = latest_registry.reference_version if latest_registry is not None else None

    if not available_days:
        return {
            "data_available": False,
            "coverage": "missing",
            "duration_semantics": "wall_clock_capsules_30m",
            "covered_days": 0,
            "avg_daily_outage_hours": None,
            "total_hours_by_subqueue": None,
            "houses_by_subqueue": None,
            "days": days_list,
            affected_field: None,
            "total_house_hours": None,
            "avg_hours_per_affected_house": None,
            "registry_reference_version": reg_ref,
            "telemetry_issues_count": telemetry_issues_count,
            "summary_text": f"ГПВ за {period_word} {period_str}: дані за {period_word} відсутні.",
        }

    all_complete = len(available_days) == len(day_facts) and all(
        not f.canceled and f.coverage == "complete" for f in available_days
    )
    coverage: Literal["complete", "partial"] = "complete" if all_complete else "partial"
    coverage = _apply_telemetry_coverage(coverage, telemetry_issues_count)

    total_by_sq: dict[str, float] = {}
    for sq in SUBQUEUE_IDS:
        sq_sum = sum(
            f.by_subqueue[sq]["outage_hours"] for f in available_days if f.by_subqueue is not None
        )
        total_by_sq[sq] = round(sq_sum, 1)

    avg_daily = round(
        sum(f.avg_outage_hours for f in available_days if f.avg_outage_hours is not None)
        / len(available_days),
        1,
    )

    affected_houses_period: int | None = None
    total_house_hours: float | None = None
    avg_hours_per_affected: float | None = None

    has_any_registry = view is not None or latest_registry is not None or bool(day_registries)
    if has_any_registry:
        affected_set: set[HouseKey] = set()
        gpv_total_raw = 0.0
        kept_hours_raw = 0.0
        for f in available_days:
            if f.subqueue_grids is None:
                continue
            day_reg = (
                view.day_registries.get(f.target_date)
                if view is not None
                else (day_registries or {}).get(f.target_date) or fallback_registry
            )
            if day_reg is None:
                continue
            tuple_hours = {
                sq_tuple: _combine_subqueue_grids(sq_tuple, f.subqueue_grids).count("0") * 0.5
                for sq_tuple in day_reg.tuple_counts
            }
            for canon_key, sq_tuple in day_reg.house_subqueues.items():
                h = tuple_hours.get(sq_tuple, 0.0)
                if h > 0:
                    gpv_total_raw += h
                    if view is not None:
                        ref_key = view.to_reference(f.target_date, canon_key)
                        if ref_key is not None:
                            affected_set.add(ref_key)
                            kept_hours_raw += h
                    else:
                        affected_set.add(canon_key)
                        kept_hours_raw += h
        affected_houses_period = len(affected_set)
        total_house_hours = round(gpv_total_raw, 1)
        avg_hours_per_affected = (
            round(kept_hours_raw / affected_houses_period, 1) if affected_houses_period > 0 else 0.0
        )

    houses_by_sq: dict[str, int] | None = None
    if latest_registry is not None:
        counts = {sq: 0 for sq in SUBQUEUE_IDS}
        for sq_tuple, cnt in latest_registry.tuple_counts.items():
            for sq in sq_tuple:
                if sq in counts:
                    counts[sq] += cnt
        houses_by_sq = counts

    summary = (
        f"ГПВ за {period_word} {period_str}: у середньому {avg_daily:.1f} капсуло-год/добу "
        f"по громаді ({len(available_days)}/{len(day_facts)} діб)."
    )

    return {
        "data_available": True,
        "coverage": coverage,
        "duration_semantics": "wall_clock_capsules_30m",
        "covered_days": len(available_days),
        "avg_daily_outage_hours": avg_daily,
        "total_hours_by_subqueue": total_by_sq,
        "houses_by_subqueue": houses_by_sq,
        "days": days_list,
        affected_field: affected_houses_period,
        "total_house_hours": total_house_hours,
        "avg_hours_per_affected_house": avg_hours_per_affected,
        "registry_reference_version": reg_ref,
        "telemetry_issues_count": telemetry_issues_count,
        "summary_text": summary,
    }


def _build_period_combined_section(
    *,
    start_day: date,
    end_day: date,
    em_days: Sequence[_DayAddressFacts],
    pl_days: Sequence[_DayAddressFacts],
    gpv_days: Sequence[_DayGpvFacts],
    view: _WeeklyRegistryView,
    em_section: Mapping[str, Any],
    pl_section: Mapping[str, Any],
    gpv_section: Mapping[str, Any],
    tz: ZoneInfo,
    period_kind: Literal["weekly", "monthly"] = "weekly",
    covered_days: int = 0,
    out_daily_mapped: dict[date, dict[HouseKey, float]] | None = None,
) -> dict[str, Any]:
    reference = view.reference
    period_word = "тиждень" if period_kind == "weekly" else "місяць"
    affected_field = "affected_houses_week" if period_kind == "weekly" else "affected_houses_month"
    period_str = _format_period_uk(start_day, end_day)
    any_data = any(
        em.data_available or pl.data_available or gpv.data_available
        for em, pl, gpv in zip(em_days, pl_days, gpv_days, strict=True)
    )
    if not any_data:
        empty_payload: dict[str, Any] = {
            "data_available": False,
            "coverage": "missing",
            "total_registry_houses": reference.total_houses,
            affected_field: None,
            "affected_addresses_pct": None,
            "total_house_hours": None,
            "avg_hours_per_affected_house": None,
            "overlap_house_hours": None,
            "unmatched_event_houses": None,
            "registry_reference_version": reference.reference_version,
            "by_okruh": [],
            "unmatched_by_street": [],
            "summary_text": (
                f"Сукупно за {period_word} {period_str}: дані за {period_word} відсутні."
            ),
        }
        if period_kind == "monthly":
            empty_payload["avg_daily_hours_per_affected_house"] = None
        return empty_payload

    matched_affected_set: set[HouseKey] = set()
    unmatched_affected_set: set[HouseKey] = set()
    okruh_affected_sets: dict[str, set[HouseKey]] = defaultdict(set)
    okruh_hours: dict[str, float] = defaultdict(float)
    period_settlement_names: dict[str, str] = {}
    period_street_names: dict[tuple[str, str], str] = {}
    matched_hours_sum = 0.0
    total_hours_raw = 0.0
    individual_sum_raw = 0.0

    for em_f, pl_f, gpv_f in zip(em_days, pl_days, gpv_days, strict=True):
        day = em_f.target_date
        day_reg = view.day_registries.get(day, reference)
        period_settlement_names.update(pl_f.affected_settlements)
        period_settlement_names.update(em_f.affected_settlements)
        period_street_names.update(pl_f.street_display_names)
        period_street_names.update(em_f.street_display_names)
        (
            day_matched,
            _day_unmatched_h,
            day_unmatched_keys,
            day_total_h,
            day_indiv_h,
        ) = _collect_day_combined_contributions(
            day,
            em_facts=em_f,
            pl_facts=pl_f,
            gpv_facts=gpv_f,
            registry_index=day_reg,
            tz=tz,
        )
        total_hours_raw += day_total_h
        individual_sum_raw += day_indiv_h
        unmatched_affected_set.update(day_unmatched_keys)
        day_ref_map: dict[HouseKey, float] | None = {} if out_daily_mapped is not None else None
        for canon_key, h in day_matched.items():
            ref_key = view.to_reference(day, canon_key)
            if ref_key is None:
                continue
            matched_hours_sum += h
            matched_affected_set.add(ref_key)
            okruh_id = reference.house_okruh[ref_key]
            okruh_affected_sets[okruh_id].add(ref_key)
            okruh_hours[okruh_id] += h
            if day_ref_map is not None:
                day_ref_map[ref_key] = day_ref_map.get(ref_key, 0.0) + h
        if out_daily_mapped is not None and day_ref_map is not None:
            out_daily_mapped[day] = day_ref_map

    total_registry_ref = reference.total_houses
    affected_period = len(matched_affected_set)
    pct = _calc_affected_pct(affected_period, total_registry_ref)
    avg_affected_raw = matched_hours_sum / affected_period if affected_period > 0 else 0.0
    avg_affected = round(avg_affected_raw, 1)
    overlap_hours = round(max(0.0, individual_sum_raw - total_hours_raw), 1)

    covs = (em_section["coverage"], pl_section["coverage"], gpv_section["coverage"])
    if any(c in ("partial", "missing") for c in covs):
        combined_coverage: Literal["complete", "partial", "state_at_rollover"] = "partial"
    elif "state_at_rollover" in covs:
        combined_coverage = "state_at_rollover"
    else:
        combined_coverage = "complete"

    okruh_affected_counts = {k: len(v) for k, v in okruh_affected_sets.items()}
    unmatched_by_street = _format_unmatched_by_street(
        unmatched_affected_set, period_settlement_names, period_street_names
    )
    pct_str = f"{pct:.1f}%" if pct is not None else "—"
    summary = (
        f"Сукупно за {period_word} {period_str}: {_format_int(affected_period)} з "
        f"{_format_int(total_registry_ref)} будинків ({pct_str}) зачеплено; "
        f"{round(total_hours_raw, 1):.1f} будинко-год."
    )

    result: dict[str, Any] = {
        "data_available": True,
        "coverage": combined_coverage,
        "total_registry_houses": total_registry_ref,
        affected_field: affected_period,
        "affected_addresses_pct": pct,
        "total_house_hours": round(total_hours_raw, 1),
        "avg_hours_per_affected_house": avg_affected,
        "overlap_house_hours": overlap_hours,
        "unmatched_event_houses": len(unmatched_affected_set),
        "registry_reference_version": reference.reference_version,
        "by_okruh": _format_okruh_rows(reference, okruh_affected_counts, okruh_hours),
        "unmatched_by_street": unmatched_by_street,
        "summary_text": summary,
    }
    if period_kind == "monthly":
        result["avg_daily_hours_per_affected_house"] = (
            round(avg_affected_raw / covered_days, 1)
            if affected_period > 0 and covered_days > 0
            else 0.0
        )
    return result


def _month_week_fragments(year: int, month: int) -> list[tuple[date, date]]:
    """Split a calendar month into contiguous Monday-Sunday fragments clipped to month bounds."""
    days_in_month = calendar.monthrange(year, month)[1]
    cur = date(year, month, 1)
    month_end = date(year, month, days_in_month)
    fragments: list[tuple[date, date]] = []
    while cur <= month_end:
        frag_end = min(month_end, cur + timedelta(days=6 - cur.weekday()))
        fragments.append((cur, frag_end))
        cur = frag_end + timedelta(days=1)
    return fragments


def _sum_weekly_telemetry_issues(
    week_days: Sequence[date],
    telemetry_by_date: Mapping[date, Sequence[Mapping[str, Any]]] | None,
    *,
    contours: frozenset[str],
) -> int | None:
    if telemetry_by_date is None:
        return None
    checked = 0
    total_issues = 0
    for day in week_days:
        if day in telemetry_by_date:
            checked += 1
            count = _count_telemetry_issues(telemetry_by_date[day], contours=contours)
            if count is not None:
                total_issues += count
    return total_issues if checked > 0 else None


def build_weekly_stats(
    iso_year: int,
    iso_week: int,
    *,
    community_id: str,
    generated_at: datetime,
    daily_raw_archives: Mapping[date, Mapping[str, Mapping[str, Any] | None]],
    tz: ZoneInfo = KYIV_TZ,
    schema_version: str = "1.0",
    revision: int = 1,
    recompute_frozen: bool = False,
    finalized_at: datetime | None = None,
    registry_index: SubqueuesRegistryIndex | None = None,
    daily_registries: Mapping[date, SubqueuesRegistryIndex] | None = None,
    telemetry_by_date: Mapping[date, Sequence[Mapping[str, Any]]] | None = None,
) -> dict[str, Any]:
    """Compute ISO week (Monday-Sunday) outage and GPV analytics from 7 raw day archives."""
    aware_gen = ensure_aware(generated_at, tz)
    aware_fin = ensure_aware(finalized_at, tz) if finalized_at is not None else aware_gen
    monday = date.fromisocalendar(iso_year, iso_week, 1)
    week_days = [monday + timedelta(days=offset) for offset in range(7)]
    sunday = week_days[-1]

    em_days: list[_DayAddressFacts] = []
    pl_days: list[_DayAddressFacts] = []
    gpv_days: list[_DayGpvFacts] = []
    missing_days: list[str] = []

    for day in week_days:
        day_bundle = daily_raw_archives.get(day)
        em_slice = day_bundle.get("emergency") if isinstance(day_bundle, Mapping) else None
        pl_slice = day_bundle.get("planned") if isinstance(day_bundle, Mapping) else None
        gpv_slice = day_bundle.get("gpv") if isinstance(day_bundle, Mapping) else None

        em_fact = _collect_day_address_facts(day, em_slice, dataset="emergency", tz=tz)
        pl_fact = _collect_day_address_facts(day, pl_slice, dataset="planned", tz=tz)
        gpv_fact = _collect_day_gpv_facts(day, gpv_slice)

        em_days.append(em_fact)
        pl_days.append(pl_fact)
        gpv_days.append(gpv_fact)

        if not (em_fact.data_available or pl_fact.data_available or gpv_fact.data_available):
            missing_days.append(day.isoformat())

    resolved_registries: dict[date, SubqueuesRegistryIndex] = {}
    latest_registry: SubqueuesRegistryIndex | None = registry_index
    for day in week_days:
        reg = (daily_registries or {}).get(day) or registry_index
        if reg is not None:
            resolved_registries[day] = reg
            latest_registry = reg

    em_issues = _sum_weekly_telemetry_issues(
        week_days, telemetry_by_date, contours=frozenset({"emergency"})
    )
    pl_issues = _sum_weekly_telemetry_issues(
        week_days, telemetry_by_date, contours=frozenset({"planned"})
    )
    gpv_issues = _sum_weekly_telemetry_issues(
        week_days, telemetry_by_date, contours=frozenset({"gpv-today", "gpv"})
    )

    weekly_view: _WeeklyRegistryView | None = (
        _build_weekly_registry_view(week_days, resolved_registries, latest_registry)
        if latest_registry is not None
        else None
    )

    covered_days = 7 - len(missing_days)
    em_section = _build_period_address_section(
        em_days,
        dataset="emergency",
        start_day=monday,
        end_day=sunday,
        period_kind="weekly",
        view=weekly_view,
        telemetry_issues_count=em_issues,
    )
    pl_section = _build_period_address_section(
        pl_days,
        dataset="planned",
        start_day=monday,
        end_day=sunday,
        period_kind="weekly",
        view=weekly_view,
        telemetry_issues_count=pl_issues,
    )
    gpv_section = _build_period_gpv_section(
        gpv_days,
        start_day=monday,
        end_day=sunday,
        period_kind="weekly",
        view=weekly_view,
        day_registries=resolved_registries,
        fallback_registry=latest_registry,
        telemetry_issues_count=gpv_issues,
    )

    payload: dict[str, Any] = {
        "schema_version": schema_version,
        "community_id": community_id,
        "iso_week": f"{iso_year:04d}-W{iso_week:02d}",
        "period": {
            "from": monday.isoformat(),
            "to": sunday.isoformat(),
            "covered_days": covered_days,
            "expected_days": 7,
            "missing_days": missing_days,
            "recompute_frozen": recompute_frozen,
        },
        "generated_at": format_iso(aware_gen, tz),
        "finalized_at": format_iso(aware_fin, tz),
        "revision": revision,
        "emergency": em_section,
        "planned": pl_section,
        "gpv": gpv_section,
    }
    if weekly_view is not None:
        payload["combined"] = _build_period_combined_section(
            start_day=monday,
            end_day=sunday,
            em_days=em_days,
            pl_days=pl_days,
            gpv_days=gpv_days,
            view=weekly_view,
            em_section=em_section,
            pl_section=pl_section,
            gpv_section=gpv_section,
            tz=tz,
            period_kind="weekly",
            covered_days=covered_days,
        )
    payload["status"] = period_state("weekly", payload)
    return payload


def build_monthly_stats(
    year: int,
    month: int,
    *,
    community_id: str,
    generated_at: datetime,
    daily_raw_archives: Mapping[date, Mapping[str, Mapping[str, Any] | None]],
    tz: ZoneInfo = KYIV_TZ,
    schema_version: str = "1.0",
    revision: int = 1,
    recompute_frozen: bool = True,
    finalized_at: datetime | None = None,
    registry_index: SubqueuesRegistryIndex | None = None,
    daily_registries: Mapping[date, SubqueuesRegistryIndex] | None = None,
    telemetry_by_date: Mapping[date, Sequence[Mapping[str, Any]]] | None = None,
) -> dict[str, Any]:
    """Compute calendar-month outage and GPV analytics from raw daily archives."""
    aware_gen = ensure_aware(generated_at, tz)
    aware_fin = ensure_aware(finalized_at, tz) if finalized_at is not None else aware_gen
    days_in_month = calendar.monthrange(year, month)[1]
    month_start = date(year, month, 1)
    month_end = date(year, month, days_in_month)
    month_days = [date(year, month, d) for d in range(1, days_in_month + 1)]

    em_days: list[_DayAddressFacts] = []
    pl_days: list[_DayAddressFacts] = []
    gpv_days: list[_DayGpvFacts] = []
    em_by_day: dict[date, _DayAddressFacts] = {}
    pl_by_day: dict[date, _DayAddressFacts] = {}
    gpv_by_day: dict[date, _DayGpvFacts] = {}
    missing_days: list[str] = []
    missing_days_set: set[date] = set()

    for day in month_days:
        day_bundle = daily_raw_archives.get(day)
        em_slice = day_bundle.get("emergency") if isinstance(day_bundle, Mapping) else None
        pl_slice = day_bundle.get("planned") if isinstance(day_bundle, Mapping) else None
        gpv_slice = day_bundle.get("gpv") if isinstance(day_bundle, Mapping) else None

        em_fact = _collect_day_address_facts(day, em_slice, dataset="emergency", tz=tz)
        pl_fact = _collect_day_address_facts(day, pl_slice, dataset="planned", tz=tz)
        gpv_fact = _collect_day_gpv_facts(day, gpv_slice)

        em_days.append(em_fact)
        pl_days.append(pl_fact)
        gpv_days.append(gpv_fact)
        em_by_day[day] = em_fact
        pl_by_day[day] = pl_fact
        gpv_by_day[day] = gpv_fact

        if not (em_fact.data_available or pl_fact.data_available or gpv_fact.data_available):
            missing_days.append(day.isoformat())
            missing_days_set.add(day)

    resolved_registries: dict[date, SubqueuesRegistryIndex] = {}
    latest_registry: SubqueuesRegistryIndex | None = registry_index
    for day in month_days:
        reg = (daily_registries or {}).get(day) or registry_index
        if reg is not None:
            resolved_registries[day] = reg
            latest_registry = reg

    all_contours = frozenset({"emergency", "planned", "gpv-today", "gpv"})
    em_issues = _sum_weekly_telemetry_issues(
        month_days, telemetry_by_date, contours=frozenset({"emergency"})
    )
    pl_issues = _sum_weekly_telemetry_issues(
        month_days, telemetry_by_date, contours=frozenset({"planned"})
    )
    gpv_issues = _sum_weekly_telemetry_issues(
        month_days, telemetry_by_date, contours=frozenset({"gpv-today", "gpv"})
    )

    monthly_view: _WeeklyRegistryView | None = (
        _build_weekly_registry_view(month_days, resolved_registries, latest_registry)
        if latest_registry is not None
        else None
    )

    covered_days = days_in_month - len(missing_days)
    em_section = _build_period_address_section(
        em_days,
        dataset="emergency",
        start_day=month_start,
        end_day=month_end,
        period_kind="monthly",
        view=monthly_view,
        telemetry_issues_count=em_issues,
    )
    pl_section = _build_period_address_section(
        pl_days,
        dataset="planned",
        start_day=month_start,
        end_day=month_end,
        period_kind="monthly",
        view=monthly_view,
        telemetry_issues_count=pl_issues,
    )
    gpv_section = _build_period_gpv_section(
        gpv_days,
        start_day=month_start,
        end_day=month_end,
        period_kind="monthly",
        view=monthly_view,
        day_registries=resolved_registries,
        fallback_registry=latest_registry,
        telemetry_issues_count=gpv_issues,
    )

    daily_mapped: dict[date, dict[HouseKey, float]] | None = (
        {} if monthly_view is not None else None
    )
    combined_section: dict[str, Any] | None = None
    if monthly_view is not None:
        combined_section = _build_period_combined_section(
            start_day=month_start,
            end_day=month_end,
            em_days=em_days,
            pl_days=pl_days,
            gpv_days=gpv_days,
            view=monthly_view,
            em_section=em_section,
            pl_section=pl_section,
            gpv_section=gpv_section,
            tz=tz,
            period_kind="monthly",
            covered_days=covered_days,
            out_daily_mapped=daily_mapped,
        )

    weeks_list: list[dict[str, Any]] = []
    for frag_start, frag_end in _month_week_fragments(year, month):
        frag_days = [d for d in month_days if frag_start <= d <= frag_end]
        frag_expected = len(frag_days)
        frag_covered = sum(1 for d in frag_days if d not in missing_days_set)
        frag_gpv = [gpv_by_day[d] for d in frag_days if gpv_by_day[d].data_available]
        gpv_avg_daily: float | None = (
            round(
                sum(g.avg_outage_hours for g in frag_gpv if g.avg_outage_hours is not None)
                / len(frag_gpv),
                1,
            )
            if frag_gpv
            else None
        )
        frag_tel_issues = _sum_weekly_telemetry_issues(
            frag_days, telemetry_by_date, contours=all_contours
        )
        all_contours_complete = all(
            em_by_day[d].data_available
            and em_by_day[d].coverage == "complete"
            and pl_by_day[d].data_available
            and pl_by_day[d].coverage != "partial"
            and gpv_by_day[d].data_available
            and gpv_by_day[d].coverage == "complete"
            for d in frag_days
        )
        if frag_covered == 0:
            frag_cov: Literal["complete", "partial", "missing"] = "missing"
        elif (
            frag_covered < frag_expected
            or not all_contours_complete
            or (frag_tel_issues is not None and frag_tel_issues > 0)
        ):
            frag_cov = "partial"
        else:
            frag_cov = "complete"

        comb_avg_daily: float | None = None
        if daily_mapped is not None and frag_covered > 0:
            frag_affected: set[HouseKey] = set()
            frag_hours = 0.0
            for d in frag_days:
                for ref_key, h in daily_mapped.get(d, {}).items():
                    frag_affected.add(ref_key)
                    frag_hours += h
            comb_avg_daily = (
                round((frag_hours / len(frag_affected)) / frag_covered, 1) if frag_affected else 0.0
            )

        weeks_list.append(
            {
                "from": frag_start.isoformat(),
                "to": frag_end.isoformat(),
                "covered_days": frag_covered,
                "expected_days": frag_expected,
                "coverage": frag_cov,
                "combined_avg_daily_hours_per_affected_house": comb_avg_daily,
                "gpv_avg_daily_outage_hours": gpv_avg_daily,
            }
        )

    payload: dict[str, Any] = {
        "schema_version": schema_version,
        "community_id": community_id,
        "month": f"{year:04d}-{month:02d}",
        "period": {
            "from": month_start.isoformat(),
            "to": month_end.isoformat(),
            "covered_days": covered_days,
            "expected_days": days_in_month,
            "missing_days": missing_days,
            "recompute_frozen": recompute_frozen,
        },
        "generated_at": format_iso(aware_gen, tz),
        "finalized_at": format_iso(aware_fin, tz),
        "revision": revision,
        "weeks": weeks_list,
        "emergency": em_section,
        "planned": pl_section,
        "gpv": gpv_section,
    }
    if combined_section is not None:
        payload["combined"] = combined_section
    payload["status"] = period_state("monthly", payload)
    return payload


def build_waiting_stats_placeholders(
    *,
    community_id: str,
    generated_at: datetime,
    tz: ZoneInfo = KYIV_TZ,
    schema_version: str = "1.0",
) -> tuple[dict[str, Any], dict[str, Any]]:
    """Build Day-0 waiting placeholders for data/stats/daily.json and weekly.json."""
    aware_gen = ensure_aware(generated_at, tz)
    gen_iso = format_iso(aware_gen, tz)

    def _waiting_daily_addr(label: str) -> dict[str, Any]:
        return {
            "data_available": False,
            "coverage": "missing",
            "observed_until_at": None,
            "events_count": None,
            "canceled_count": None,
            "affected_settlements": None,
            "unique_streets": None,
            "unique_houses": None,
            "house_outage_occurrences": None,
            "streets_without_house_numbers": None,
            "has_open_ended_events": False,
            "open_ended_events_count": None,
            "open_ended_unique_houses": None,
            "estimated_open_ended_house_hours": None,
            "avg_hours_per_house": None,
            "max_hours": None,
            "max_hours_settlement": None,
            "active_window_hours": None,
            "total_house_hours": None,
            "affected_addresses_pct": None,
            "telemetry_issues_count": None,
            "by_settlement": [],
            "summary_text": f"{label}: очікування завершення першої доби спостереження.",
        }

    daily_placeholder: dict[str, Any] = {
        "schema_version": schema_version,
        "community_id": community_id,
        "date": None,
        "generated_at": gen_iso,
        "finalized_at": None,
        "revision": 1,
        "status": "waiting",
        "is_final": False,
        "emergency": _waiting_daily_addr("Аварійні"),
        "planned": _waiting_daily_addr("Планові"),
        "gpv": {
            "data_available": False,
            "coverage": "missing",
            "canceled": False,
            "source_slice_status": None,
            "duration_semantics": "wall_clock_capsules_30m",
            "revision": None,
            "avg_outage_hours": None,
            "min_outage_hours": None,
            "max_outage_hours": None,
            "by_subqueue": None,
            "affected_houses": None,
            "total_house_hours": None,
            "avg_hours_per_house": None,
            "registry_reference_version": None,
            "telemetry_issues_count": None,
            "summary_text": "ГПВ: очікування завершення першої доби спостереження.",
        },
    }

    def _waiting_weekly_addr(label: str) -> dict[str, Any]:
        return {
            "data_available": False,
            "coverage": "missing",
            "events_count": None,
            "canceled_count": None,
            "affected_settlements": None,
            "unique_houses_week": None,
            "house_outage_occurrences": None,
            "total_house_hours": None,
            "avg_hours_per_affected_house": None,
            "open_ended_events_count": None,
            "estimated_open_ended_house_hours": None,
            "affected_addresses_pct": None,
            "telemetry_issues_count": None,
            "peak_day": None,
            "top_settlements": [],
            "days": [],
            "summary_text": f"{label}: очікування завершення першого календарного тижня.",
        }

    weekly_placeholder: dict[str, Any] = {
        "schema_version": schema_version,
        "community_id": community_id,
        "iso_week": None,
        "period": {
            "from": None,
            "to": None,
            "covered_days": 0,
            "expected_days": 7,
            "missing_days": [],
            "recompute_frozen": False,
        },
        "generated_at": gen_iso,
        "finalized_at": None,
        "revision": 1,
        "status": "waiting",
        "emergency": _waiting_weekly_addr("Аварійні"),
        "planned": _waiting_weekly_addr("Планові"),
        "gpv": {
            "data_available": False,
            "coverage": "missing",
            "duration_semantics": "wall_clock_capsules_30m",
            "covered_days": 0,
            "avg_daily_outage_hours": None,
            "total_hours_by_subqueue": None,
            "houses_by_subqueue": None,
            "days": [],
            "affected_houses_week": None,
            "total_house_hours": None,
            "avg_hours_per_affected_house": None,
            "registry_reference_version": None,
            "telemetry_issues_count": None,
            "summary_text": "ГПВ: очікування завершення першого календарного тижня.",
        },
    }
    return daily_placeholder, weekly_placeholder

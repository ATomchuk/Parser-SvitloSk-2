"""Pure domain analytics for daily and weekly outage/GPV statistics.

Computes daily and ISO-weekly metrics strictly from archived raw slices
without network I/O, filesystem access, or wall-clock calls.
"""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
from typing import Any, Literal
from zoneinfo import ZoneInfo

from src.core.clock import KYIV_TZ, day_bounds, ensure_aware, format_iso
from src.core.community import normalize_lookup_text
from src.core.constants import ALL_LIGHT_GRID_48, SUBQUEUE_IDS
from src.core.houses import classify_house_token

_UNAVAILABLE_SLICE_STATUSES: frozenset[str] = frozenset({"waiting", "stale", "error"})
_CLOSED_STATES: frozenset[str] = frozenset({"restored", "completed"})
_TOP_SETTLEMENTS_LIMIT = 10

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
            if sid:
                settlement_streets[sid].add(street_key)

            houses_raw = addr.get("houses", [])
            houses_list = (
                list(
                    dict.fromkeys(
                        key
                        for h in houses_raw
                        if (key := _canonical_house_key(str(h)))
                    )
                )
                if isinstance(houses_raw, Sequence)
                and not isinstance(houses_raw, (str, bytes))
                else []
            )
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
    )


def _format_daily_address_section(
    facts: _DayAddressFacts,
    *,
    dataset: Literal["emergency", "planned"],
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
            "by_settlement": [],
            "summary_text": f"{label} за {day_str}: дані за добу відсутні.",
        }

    unique_houses = len(facts.closed_house_intervals)
    open_unique_houses = len(facts.open_ended_house_intervals)
    has_open = facts.open_ended_events_count > 0
    scope_note = " (зафіксовано до закриття доби)" if dataset == "planned" else ""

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
        "coverage": facts.coverage,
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
    outage_values: list[float] = []
    for sq in SUBQUEUE_IDS:
        sq_entry = subqueues_map.get(sq)
        grid = ALL_LIGHT_GRID_48
        if isinstance(sq_entry, Mapping):
            candidate = sq_entry.get("grid_48")
            if isinstance(candidate, str) and len(candidate) == 48:
                grid = candidate
        outage_h = round(grid.count("0") * 0.5, 1)
        light_h = round(24.0 - outage_h, 1)
        by_subqueue[sq] = {"outage_hours": outage_h, "light_hours": light_h}
        outage_values.append(outage_h)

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
    )


def _format_daily_gpv_section(facts: _DayGpvFacts) -> dict[str, Any]:
    day_str = _format_day_dot(facts.target_date)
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

    return {
        "data_available": facts.data_available,
        "coverage": facts.coverage,
        "canceled": facts.canceled,
        "source_slice_status": facts.source_slice_status,
        "duration_semantics": "wall_clock_capsules_30m",
        "revision": facts.revision,
        "avg_outage_hours": facts.avg_outage_hours,
        "min_outage_hours": facts.min_outage_hours,
        "max_outage_hours": facts.max_outage_hours,
        "by_subqueue": facts.by_subqueue,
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
) -> dict[str, Any]:
    """Compute daily outage and GPV analytics from archived day slices."""
    aware_gen = ensure_aware(generated_at, tz)
    aware_fin = ensure_aware(finalized_at, tz) if finalized_at is not None else aware_gen

    em_facts = _collect_day_address_facts(target_date, emergency_slice, dataset="emergency", tz=tz)
    pl_facts = _collect_day_address_facts(target_date, planned_slice, dataset="planned", tz=tz)
    gpv_facts = _collect_day_gpv_facts(target_date, gpv_slice)

    return {
        "schema_version": schema_version,
        "community_id": community_id,
        "date": target_date.isoformat(),
        "generated_at": format_iso(aware_gen, tz),
        "finalized_at": format_iso(aware_fin, tz) if is_final else None,
        "revision": revision,
        "status": "ok",
        "is_final": is_final,
        "emergency": _format_daily_address_section(em_facts, dataset="emergency"),
        "planned": _format_daily_address_section(pl_facts, dataset="planned"),
        "gpv": _format_daily_gpv_section(gpv_facts),
    }


def _build_weekly_address_section(
    day_facts: Sequence[_DayAddressFacts],
    *,
    dataset: Literal["emergency", "planned"],
    start_day: date,
    end_day: date,
) -> dict[str, Any]:
    label = "Аварійні" if dataset == "emergency" else "Планові"
    period_str = _format_period_uk(start_day, end_day)
    available_days = [f for f in day_facts if f.data_available]

    if not available_days:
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
            "summary_text": f"{label} за тиждень {period_str}: дані за тиждень відсутні.",
        }

    if len(available_days) == len(day_facts):
        coverage: Literal["complete", "partial", "state_at_rollover"] = (
            "complete" if dataset == "emergency" else "state_at_rollover"
        )
    else:
        coverage = "partial"

    events_count = sum(f.events_count for f in available_days)
    canceled_count = sum(f.canceled_count for f in available_days)
    open_ended_count = sum(f.open_ended_events_count for f in available_days)
    est_open_hours = sum(f.estimated_open_ended_hours_raw for f in available_days)
    occurrences = sum(f.house_outage_occurrences for f in available_days)
    total_hours_raw = sum(f.total_house_hours_raw for f in available_days)

    unique_houses_set: set[HouseKey] = set()
    settlement_names: dict[str, str] = {}
    settlement_events: dict[str, int] = defaultdict(int)
    settlement_houses: dict[str, set[tuple[str, str]]] = defaultdict(set)
    settlement_hours: dict[str, float] = defaultdict(float)

    for f in available_days:
        unique_houses_set.update(f.closed_house_intervals.keys())
        settlement_names.update(f.affected_settlements)
        for row in f.by_settlement:
            sid = str(row["settlement_id"])
            settlement_events[sid] += int(row["events_count"])
        for sid, hmap in f.settlement_house_intervals.items():
            settlement_houses[sid].update(hmap.keys())
            settlement_hours[sid] += sum(_intervals_hours(ivs) for ivs in hmap.values())

    unique_houses_week = len(unique_houses_set)
    avg_per_house = total_hours_raw / unique_houses_week if unique_houses_week > 0 else 0.0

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
            "unique_houses_week": len(settlement_houses[sid]),
            "total_house_hours": round(settlement_hours[sid], 1),
        }
        for sid in settlement_names
    ]
    top_settlements.sort(
        key=lambda row: (
            -row["total_house_hours"],
            -row["unique_houses_week"],
            row["settlement_id"],
        )
    )
    top_settlements = top_settlements[:_TOP_SETTLEMENTS_LIMIT]

    scope_note = " (зафіксовано до закриття діб)" if dataset == "planned" else ""
    summary = (
        f"{label} за тиждень {period_str}{scope_note}: {events_count} подій у "
        f"{len(settlement_names)} н.п., зачеплено {_format_int(unique_houses_week)} "
        f"унікальних будинків ({round(total_hours_raw, 1):.1f} будинко-годин)."
    )

    return {
        "data_available": True,
        "coverage": coverage,
        "events_count": events_count,
        "canceled_count": canceled_count,
        "affected_settlements": len(settlement_names),
        "unique_houses_week": unique_houses_week,
        "house_outage_occurrences": occurrences,
        "total_house_hours": round(total_hours_raw, 1),
        "avg_hours_per_affected_house": round(avg_per_house, 1),
        "open_ended_events_count": open_ended_count,
        "estimated_open_ended_house_hours": round(est_open_hours, 1),
        "peak_day": peak_day,
        "top_settlements": top_settlements,
        "days": days_list,
        "summary_text": summary,
    }


def _build_weekly_gpv_section(
    day_facts: Sequence[_DayGpvFacts],
    *,
    start_day: date,
    end_day: date,
) -> dict[str, Any]:
    period_str = _format_period_uk(start_day, end_day)
    available_days = [f for f in day_facts if f.data_available]
    days_list = [
        {
            "date": f.target_date.isoformat(),
            "data_available": f.data_available,
            "canceled": f.canceled,
            "avg_outage_hours": f.avg_outage_hours,
        }
        for f in day_facts
    ]

    if not available_days:
        return {
            "data_available": False,
            "coverage": "missing",
            "duration_semantics": "wall_clock_capsules_30m",
            "covered_days": 0,
            "avg_daily_outage_hours": None,
            "total_hours_by_subqueue": None,
            "days": days_list,
            "summary_text": f"ГПВ за тиждень {period_str}: дані за тиждень відсутні.",
        }

    all_complete = len(available_days) == len(day_facts) and all(
        not f.canceled for f in available_days
    )
    coverage: Literal["complete", "partial"] = "complete" if all_complete else "partial"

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
    summary = (
        f"ГПВ за тиждень {period_str}: у середньому {avg_daily:.1f} капсуло-год/добу "
        f"по громаді ({len(available_days)}/{len(day_facts)} діб)."
    )

    return {
        "data_available": True,
        "coverage": coverage,
        "duration_semantics": "wall_clock_capsules_30m",
        "covered_days": len(available_days),
        "avg_daily_outage_hours": avg_daily,
        "total_hours_by_subqueue": total_by_sq,
        "days": days_list,
        "summary_text": summary,
    }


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

    covered_days = 7 - len(missing_days)
    return {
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
        "status": "ok" if covered_days > 0 else "waiting",
        "emergency": _build_weekly_address_section(
            em_days, dataset="emergency", start_day=monday, end_day=sunday
        ),
        "planned": _build_weekly_address_section(
            pl_days, dataset="planned", start_day=monday, end_day=sunday
        ),
        "gpv": _build_weekly_gpv_section(gpv_days, start_day=monday, end_day=sunday),
    }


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
            "days": [],
            "summary_text": "ГПВ: очікування завершення першого календарного тижня.",
        },
    }
    return daily_placeholder, weekly_placeholder

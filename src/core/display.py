"""Derived zero-HTTP display channel builder (data/display/{today,tomorrow,summary}.json)."""

from __future__ import annotations

import json
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import date, datetime
from pathlib import Path
from typing import Any, Literal

from src.core.clock import ensure_aware, format_iso
from src.core.constants import SUBQUEUE_IDS
from src.core.storage import read_json, write_json_if_changed

_STATE_PRIORITY: dict[str, int] = {
    "active": 0,
    "upcoming": 1,
    "restored": 2,
    "completed": 3,
    "canceled": 4,
}
_KIND_PRIORITY: dict[str, int] = {
    "emergency": 0,
    "planned": 1,
}
_COMPLETED_STATES = frozenset({"completed", "restored", "canceled"})
_ALLOWED_CHANGE_TYPES = frozenset(
    {
        "added",
        "time_changed",
        "addresses_changed",
        "state_changed",
        "restored",
        "canceled",
        "rescheduled",
    }
)
_ALLOWED_GPV_STATUSES = frozenset({"waiting", "initial", "updated", "canceled", "expired"})
_HEALTH_CONTOURS: tuple[str, ...] = (
    "emergency",
    "planned",
    "gpv-today",
    "gpv-tomorrow",
    "rollover",
    "stats",
    "subqueues-sync",
)


@dataclass(frozen=True, slots=True)
class _CommunityOrder:
    okrug_rank: dict[str, int]
    okrug_name: dict[str, str]
    admin_settlement_id: str | None
    admin_settlement_name: str | None
    settlement_rank: dict[tuple[str, str], int]


def _read_mapping_safe(path: Path) -> Mapping[str, Any] | None:
    try:
        data = read_json(path)
    except (OSError, UnicodeError, json.JSONDecodeError):
        return None
    return data if isinstance(data, Mapping) else None


def _parse_iso_dt(value: Any) -> datetime | None:
    if not isinstance(value, str) or not value.strip():
        return None
    raw = value.strip()
    if raw.endswith("Z"):
        raw = raw[:-1] + "+00:00"
    try:
        dt = datetime.fromisoformat(raw)
    except ValueError:
        return None
    return dt if dt.tzinfo is not None and dt.utcoffset() is not None else None


def _parse_iso_date(value: Any) -> date | None:
    if not isinstance(value, str) or len(value.strip()) < 10:
        return None
    try:
        return date.fromisoformat(value.strip()[:10])
    except ValueError:
        return None


def _load_community_order(profile: Mapping[str, Any] | None) -> _CommunityOrder:
    if not isinstance(profile, Mapping):
        return _CommunityOrder({}, {}, None, None, {})

    admin = profile.get("administrative_center")
    admin_id: str | None = None
    admin_name: str | None = None
    if isinstance(admin, Mapping):
        raw_id = admin.get("settlement_id")
        raw_name = admin.get("name")
        raw_prefix = admin.get("prefix")
        if isinstance(raw_id, str) and raw_id.strip():
            admin_id = raw_id.strip()
        if isinstance(raw_name, str) and raw_name.strip():
            prefix = f"{raw_prefix.strip()} " if isinstance(raw_prefix, str) and raw_prefix else ""
            admin_name = f"{prefix}{raw_name.strip()}"

    okrug_rank: dict[str, int] = {}
    okrug_name: dict[str, str] = {}
    settlement_rank: dict[tuple[str, str], int] = {}
    for idx, okrug in enumerate(profile.get("starostynski_okruhy", []), start=1):
        if not isinstance(okrug, Mapping):
            continue
        oid = okrug.get("okrug_id")
        if not isinstance(oid, str) or not oid.strip():
            continue
        oid = oid.strip()
        okrug_rank[oid] = idx
        oname = okrug.get("name")
        if isinstance(oname, str) and oname.strip():
            okrug_name[oid] = oname.strip()
        for s_idx, settlement in enumerate(okrug.get("settlements", [])):
            if not isinstance(settlement, Mapping):
                continue
            sid = settlement.get("settlement_id")
            if isinstance(sid, str) and sid.strip():
                settlement_rank[(oid, sid.strip())] = s_idx

    return _CommunityOrder(
        okrug_rank=okrug_rank,
        okrug_name=okrug_name,
        admin_settlement_id=admin_id,
        admin_settlement_name=admin_name,
        settlement_rank=settlement_rank,
    )


def _extract_last_change(ev: Mapping[str, Any]) -> tuple[str, str | None]:
    best_dt: datetime | None = None
    best_str: str | None = None
    best_type: str | None = None

    raw_changes = ev.get("changes")
    if isinstance(raw_changes, list):
        for ch in raw_changes:
            if not isinstance(ch, Mapping):
                continue
            at_raw = ch.get("at")
            dt = _parse_iso_dt(at_raw)
            if dt is None or not isinstance(at_raw, str):
                continue
            if best_dt is None or dt >= best_dt:
                best_dt = dt
                best_str = at_raw
                raw_type = ch.get("type")
                best_type = (
                    raw_type
                    if isinstance(raw_type, str) and raw_type in _ALLOWED_CHANGE_TYPES
                    else None
                )

    if best_str is not None:
        return best_str, best_type

    for fallback_key in ("last_seen_at", "first_seen_at", "starts_at"):
        val = ev.get(fallback_key)
        if _parse_iso_dt(val) is not None and isinstance(val, str):
            return val, None
    return str(ev.get("starts_at", "")), None


def _derive_combined_status(
    statuses: list[str],
) -> Literal["ok", "waiting", "stale", "error"]:
    if any(s == "error" for s in statuses):
        return "error"
    if any(s == "stale" for s in statuses):
        return "stale"
    if not statuses or all(s == "waiting" for s in statuses):
        return "waiting"
    return "ok"


def _effective_contour_status(
    contour_statuses: Mapping[str, Mapping[str, Any] | None],
    contour: str,
    *,
    now: datetime,
    current_contour_ok: str | None,
) -> tuple[str | None, str | None]:
    if current_contour_ok == contour:
        return "ok", format_iso(now)
    payload = contour_statuses.get(contour)
    if not isinstance(payload, Mapping):
        return None, None
    raw_status = payload.get("status")
    status_str = raw_status if isinstance(raw_status, str) else None
    raw_checked = payload.get("last_checked_at")
    checked_str = raw_checked if _parse_iso_dt(raw_checked) is not None else None
    return status_str, checked_str


def _build_upcoming_preview(upcoming_slice: Mapping[str, Any] | None) -> dict[str, Any]:
    if not isinstance(upcoming_slice, Mapping):
        return {"events_count": 0, "next_date": None, "horizon_to": None}

    raw_events = upcoming_slice.get("events")
    events = (
        [ev for ev in raw_events if isinstance(ev, Mapping)] if isinstance(raw_events, list) else []
    )
    next_dates: list[date] = []
    for ev in events:
        d = _parse_iso_date(ev.get("starts_at"))
        if d is not None:
            next_dates.append(d)

    horizon = upcoming_slice.get("horizon")
    horizon_to: str | None = None
    if isinstance(horizon, Mapping):
        ht = _parse_iso_date(horizon.get("to"))
        horizon_to = ht.isoformat() if ht is not None else None

    return {
        "events_count": len(events),
        "next_date": min(next_dates).isoformat() if next_dates else None,
        "horizon_to": horizon_to,
    }


def _collect_slice_status_list(
    emergency_slice: Mapping[str, Any] | None,
    planned_slice: Mapping[str, Any] | None,
    contour_statuses: Mapping[str, Mapping[str, Any] | None],
    *,
    now: datetime,
    current_contour_ok: str | None,
) -> tuple[Literal["ok", "waiting", "stale", "error"], dict[str, str | None]]:
    observed_statuses: list[str] = []
    checked_at: dict[str, str | None] = {}

    for kind, slc in (("emergency", emergency_slice), ("planned", planned_slice)):
        if isinstance(slc, Mapping):
            raw_slc_status = slc.get("status")
            if isinstance(raw_slc_status, str):
                observed_statuses.append(raw_slc_status)
        st, chk = _effective_contour_status(
            contour_statuses,
            kind,
            now=now,
            current_contour_ok=current_contour_ok,
        )
        checked_at[kind] = chk
        if st is not None:
            observed_statuses.append(st)

    return _derive_combined_status(observed_statuses), checked_at


def _normalize_display_event(
    ev: Mapping[str, Any],
    *,
    default_kind: str,
) -> tuple[dict[str, Any], str, str, list[tuple[str, str]], datetime | None]:
    raw_kind = ev.get("kind")
    kind = raw_kind if raw_kind in ("emergency", "planned") else default_kind
    raw_state = ev.get("state")
    state = raw_state if raw_state in _STATE_PRIORITY else "upcoming"
    event_id = str(ev.get("event_id") or ev.get("event_uid") or "")
    starts_at = str(ev.get("starts_at") or "")
    ends_at_raw = ev.get("ends_at")
    ends_at = ends_at_raw if isinstance(ends_at_raw, str) and ends_at_raw else None
    resolved_raw = ev.get("resolved_at")
    resolved_at = resolved_raw if isinstance(resolved_raw, str) and resolved_raw else None
    is_overdue = bool(ev.get("is_overdue", False))

    changed_at, last_change_type = _extract_last_change(ev)
    changed_dt = _parse_iso_dt(changed_at)

    streets_out: list[dict[str, Any]] = []
    house_pairs: list[tuple[str, str]] = []
    raw_addresses = ev.get("addresses")
    if isinstance(raw_addresses, list):
        for addr in raw_addresses:
            if not isinstance(addr, Mapping):
                continue
            street = str(addr.get("street") or "").strip()
            if not street:
                continue
            raw_houses = addr.get("houses")
            houses_list = (
                [str(h).strip() for h in raw_houses if str(h).strip()]
                if isinstance(raw_houses, list)
                else []
            )
            streets_out.append(
                {
                    "name": street,
                    "houses_count": len(houses_list),
                }
            )
            street_key = street.lower()
            for house in houses_list:
                house_pairs.append((street_key, house.lower()))

    streets_out.sort(key=lambda s: (-int(s["houses_count"]), str(s["name"])))

    item: dict[str, Any] = {
        "id": event_id,
        "kind": kind,
        "state": state,
        "is_overdue": is_overdue,
        "starts_at": starts_at,
        "ends_at": ends_at,
        "resolved_at": resolved_at,
        "changed_at": changed_at,
        "last_change_type": last_change_type,
        "streets": streets_out,
    }
    return item, kind, state, house_pairs, changed_dt


def _section_sort_key(section: Mapping[str, Any], order: _CommunityOrder) -> tuple[int, int, str]:
    if section["unit_type"] == "administrative_center":
        return (0, 0, str(section["name"]))
    oid = section.get("okrug_id")
    if isinstance(oid, str) and oid in order.okrug_rank:
        return (1, order.okrug_rank[oid], str(section["name"]))
    return (2, 0, str(section["name"]))


def build_display_outages(
    slice_name: Literal["today", "tomorrow"],
    *,
    target_date: date,
    generated_at: datetime,
    emergency_slice: Mapping[str, Any] | None,
    planned_slice: Mapping[str, Any] | None,
    profile: Mapping[str, Any] | None = None,
    contour_statuses: Mapping[str, Mapping[str, Any] | None] | None = None,
    upcoming_slice: Mapping[str, Any] | None = None,
    current_contour_ok: str | None = None,
) -> dict[str, Any]:
    """Build lightweight community-grouped display payload for today or tomorrow."""
    aware_now = ensure_aware(generated_at)
    order = _load_community_order(profile)
    statuses_map = contour_statuses or {}

    combined_status, sources_checked_at = _collect_slice_status_list(
        emergency_slice,
        planned_slice,
        statuses_map,
        now=aware_now,
        current_contour_ok=current_contour_ok,
    )

    sections_map: dict[tuple[str, str | None], dict[str, Any]] = {}
    settlement_events: dict[tuple[str, str | None, str], list[dict[str, Any]]] = {}
    settlement_names: dict[tuple[str, str | None, str], str] = {}

    unique_settlements: set[str] = set()
    unique_houses: set[tuple[str, str, str]] = set()
    total_events = 0
    emergency_active = 0
    planned_active = 0
    upcoming_count = 0
    completed_count = 0
    max_change_dt: datetime | None = None
    max_change_str: str | None = None

    for default_kind, slc in (("emergency", emergency_slice), ("planned", planned_slice)):
        if not isinstance(slc, Mapping):
            continue
        raw_events = slc.get("events")
        if not isinstance(raw_events, list):
            continue
        for ev in raw_events:
            if not isinstance(ev, Mapping):
                continue
            territory = ev.get("territory")
            if not isinstance(territory, Mapping):
                continue
            sid = str(territory.get("settlement_id") or "").strip()
            sname = str(territory.get("settlement") or "").strip()
            if not sid or not sname:
                continue

            unit_type_raw = territory.get("unit_type")
            unit_type = (
                "administrative_center"
                if unit_type_raw == "administrative_center"
                or (order.admin_settlement_id is not None and sid == order.admin_settlement_id)
                else "starostynskyi_okrug"
            )
            raw_oid = territory.get("okrug_id")
            okrug_id: str | None = (
                str(raw_oid).strip()
                if unit_type == "starostynskyi_okrug"
                and isinstance(raw_oid, str)
                and raw_oid.strip()
                else None
            )
            raw_oname = territory.get("okrug_name")
            if unit_type == "administrative_center":
                section_name = order.admin_settlement_name or sname
            else:
                section_name = (
                    order.okrug_name.get(okrug_id or "")
                    or (str(raw_oname).strip() if isinstance(raw_oname, str) and raw_oname else "")
                    or okrug_id
                    or sname
                )

            item, kind, state, house_pairs, changed_dt = _normalize_display_event(
                ev,
                default_kind=default_kind,
            )

            sec_key = (unit_type, okrug_id)
            if sec_key not in sections_map:
                sections_map[sec_key] = {
                    "unit_type": unit_type,
                    "okrug_id": okrug_id,
                    "name": section_name,
                    "settlements": [],
                }
            st_key = (unit_type, okrug_id, sid)
            settlement_names[st_key] = sname
            settlement_events.setdefault(st_key, []).append(item)

            total_events += 1
            unique_settlements.add(sid)
            for street_key, house_key in house_pairs:
                unique_houses.add((sid, street_key, house_key))
            if state == "active":
                if kind == "emergency":
                    emergency_active += 1
                else:
                    planned_active += 1
            elif state == "upcoming":
                upcoming_count += 1
            elif state in _COMPLETED_STATES:
                completed_count += 1

            if changed_dt is not None and (max_change_dt is None or changed_dt >= max_change_dt):
                max_change_dt = changed_dt
                max_change_str = item["changed_at"]

    # Assemble sorted sections -> settlements -> events
    grouped_settlements: dict[
        tuple[str, str | None], list[tuple[tuple[int, str], dict[str, Any]]]
    ] = {}
    for (unit_type, okrug_id, sid), events in settlement_events.items():
        events.sort(
            key=lambda e: (
                _STATE_PRIORITY.get(str(e["state"]), 99),
                _KIND_PRIORITY.get(str(e["kind"]), 99),
                str(e["starts_at"]),
                str(e["id"]),
            )
        )
        sname = settlement_names[(unit_type, okrug_id, sid)]
        rank = order.settlement_rank.get((okrug_id or "", sid), 9999)
        grouped_settlements.setdefault((unit_type, okrug_id), []).append(
            (
                (rank, sname),
                {
                    "settlement_id": sid,
                    "name": sname,
                    "events": events,
                },
            )
        )

    sections_out: list[dict[str, Any]] = []
    for sec_key, sec_obj in sorted(
        sections_map.items(),
        key=lambda pair: _section_sort_key(pair[1], order),
    ):
        entries = grouped_settlements.get(sec_key, [])
        entries.sort(key=lambda pair: pair[0])
        sec_obj["settlements"] = [obj for _, obj in entries]
        sections_out.append(sec_obj)

    payload: dict[str, Any] = {
        "schema_version": "1.0",
        "dataset": "display",
        "slice": slice_name,
        "date": target_date.isoformat(),
        "generated_at": format_iso(aware_now),
        "last_change_at": max_change_str,
        "sources_checked_at": sources_checked_at,
        "status": combined_status,
        "counts": {
            "total_events": total_events,
            "emergency_active": emergency_active,
            "planned_active": planned_active,
            "upcoming": upcoming_count,
            "completed": completed_count,
            "settlements": len(unique_settlements),
            "houses": len(unique_houses),
        },
        "sections": sections_out,
    }
    if slice_name == "tomorrow":
        payload["upcoming_preview"] = _build_upcoming_preview(upcoming_slice)
    return payload


def _extract_gpv_intervals_and_hours(
    gpv_slice: Mapping[str, Any] | None,
) -> tuple[dict[str, list[dict[str, str]]], dict[str, float]]:
    intervals_out: dict[str, list[dict[str, str]]] = {sq: [] for sq in SUBQUEUE_IDS}
    hours_out: dict[str, float] = {sq: 0.0 for sq in SUBQUEUE_IDS}
    if not isinstance(gpv_slice, Mapping):
        return intervals_out, hours_out

    sq_map = gpv_slice.get("subqueues")
    if not isinstance(sq_map, Mapping):
        return intervals_out, hours_out

    for sq in SUBQUEUE_IDS:
        entry = sq_map.get(sq)
        if not isinstance(entry, Mapping):
            continue
        raw_intervals = entry.get("intervals")
        parsed_iv: list[dict[str, str]] = []
        if isinstance(raw_intervals, list):
            for iv in raw_intervals:
                if not isinstance(iv, Mapping):
                    continue
                iv_from = iv.get("from")
                iv_to = iv.get("to")
                if isinstance(iv_from, str) and isinstance(iv_to, str):
                    parsed_iv.append({"from": iv_from, "to": iv_to})
        intervals_out[sq] = parsed_iv

        grid_48 = entry.get("grid_48")
        if isinstance(grid_48, str) and len(grid_48) == 48 and set(grid_48) <= {"0", "1"}:
            hours_out[sq] = round(grid_48.count("0") * 0.5, 1)
        elif parsed_iv:
            total_minutes = 0
            for iv in parsed_iv:
                f_h, f_m = iv["from"].split(":")
                t_h, t_m = iv["to"].split(":")
                start_m = int(f_h) * 60 + int(f_m)
                end_m = int(t_h) * 60 + int(t_m)
                if end_m > start_m:
                    total_minutes += end_m - start_m
            hours_out[sq] = round(total_minutes / 60.0, 1)

    return intervals_out, hours_out


def _build_gpv_today_summary(gpv_today: Mapping[str, Any] | None) -> dict[str, Any]:
    intervals, hours = _extract_gpv_intervals_and_hours(gpv_today)
    has_outages = any(bool(iv_list) for iv_list in intervals.values())
    if not isinstance(gpv_today, Mapping):
        return {
            "date": None,
            "status": None,
            "revision": None,
            "updated_at": None,
            "has_outages": False,
            "intervals": intervals,
            "hours_by_subqueue": hours,
        }
    raw_status = gpv_today.get("status")
    status_val = raw_status if raw_status in _ALLOWED_GPV_STATUSES else None
    raw_rev = gpv_today.get("revision")
    rev_val = (
        raw_rev
        if isinstance(raw_rev, int) and not isinstance(raw_rev, bool) and raw_rev >= 0
        else None
    )
    raw_date = gpv_today.get("date")
    date_val = raw_date if _parse_iso_date(raw_date) is not None else None
    raw_updated = gpv_today.get("generated_at")
    updated_val = raw_updated if _parse_iso_dt(raw_updated) is not None else None
    return {
        "date": date_val,
        "status": status_val,
        "revision": rev_val,
        "updated_at": updated_val,
        "has_outages": has_outages,
        "intervals": intervals,
        "hours_by_subqueue": hours,
    }


def _build_gpv_tomorrow_summary(gpv_tomorrow: Mapping[str, Any] | None) -> dict[str, Any]:
    if not isinstance(gpv_tomorrow, Mapping):
        return {
            "date": None,
            "status": None,
            "revision": None,
            "updated_at": None,
            "has_outages": False,
            "max_hours": None,
        }
    intervals, hours = _extract_gpv_intervals_and_hours(gpv_tomorrow)
    has_outages = any(bool(iv_list) for iv_list in intervals.values())
    raw_status = gpv_tomorrow.get("status")
    status_val = raw_status if raw_status in _ALLOWED_GPV_STATUSES else None
    raw_rev = gpv_tomorrow.get("revision")
    rev_val = (
        raw_rev
        if isinstance(raw_rev, int) and not isinstance(raw_rev, bool) and raw_rev >= 0
        else None
    )
    raw_date = gpv_tomorrow.get("date")
    date_val = raw_date if _parse_iso_date(raw_date) is not None else None
    raw_updated = gpv_tomorrow.get("generated_at")
    updated_val = raw_updated if _parse_iso_dt(raw_updated) is not None else None
    max_hours = max(hours.values()) if hours else None
    return {
        "date": date_val,
        "status": status_val,
        "revision": rev_val,
        "updated_at": updated_val,
        "has_outages": has_outages,
        "max_hours": max_hours,
    }


def _build_yesterday_summary(stats_daily: Mapping[str, Any] | None) -> dict[str, Any] | None:
    if not isinstance(stats_daily, Mapping):
        return None
    if stats_daily.get("status") != "ok" or stats_daily.get("is_final") is not True:
        return None
    daily_date = stats_daily.get("date")
    if _parse_iso_date(daily_date) is None or not isinstance(daily_date, str):
        return None

    em = stats_daily.get("emergency")
    pl = stats_daily.get("planned")
    gpv = stats_daily.get("gpv")
    comb = stats_daily.get("combined")

    em_events = (
        em.get("events_count")
        if isinstance(em, Mapping) and em.get("data_available") is True
        else None
    )
    pl_events = (
        pl.get("events_count")
        if isinstance(pl, Mapping) and pl.get("data_available") is True
        else None
    )
    gpv_avg = (
        gpv.get("avg_outage_hours")
        if isinstance(gpv, Mapping) and gpv.get("data_available") is True
        else None
    )
    affected_houses = (
        comb.get("affected_houses")
        if isinstance(comb, Mapping) and comb.get("data_available") is True
        else None
    )
    affected_pct = (
        comb.get("affected_addresses_pct")
        if isinstance(comb, Mapping) and comb.get("data_available") is True
        else None
    )
    combined_avg = (
        comb.get("avg_hours_per_house")
        if isinstance(comb, Mapping) and comb.get("data_available") is True
        else None
    )

    em_max = (
        em.get("max_hours")
        if isinstance(em, Mapping) and em.get("data_available") is True
        else None
    )
    pl_max = (
        pl.get("max_hours")
        if isinstance(pl, Mapping) and pl.get("data_available") is True
        else None
    )
    gpv_max = (
        gpv.get("max_outage_hours")
        if isinstance(gpv, Mapping) and gpv.get("data_available") is True
        else None
    )
    max_candidates = [
        float(v)
        for v in (em_max, pl_max, gpv_max)
        if isinstance(v, (int, float)) and not isinstance(v, bool)
    ]
    max_outage_hours = round(max(max_candidates), 1) if max_candidates else None

    settlement_agg: dict[str, dict[str, Any]] = {}
    for section in (em, pl):
        if not isinstance(section, Mapping) or section.get("data_available") is not True:
            continue
        raw_items = section.get("by_settlement")
        if not isinstance(raw_items, list):
            continue
        for entry in raw_items:
            if not isinstance(entry, Mapping):
                continue
            sid = str(entry.get("settlement_id") or "").strip()
            sname = str(entry.get("settlement") or "").strip()
            if not sid or not sname:
                continue
            ev_cnt = entry.get("events_count")
            ev_int = ev_cnt if isinstance(ev_cnt, int) and not isinstance(ev_cnt, bool) else 0
            h_cnt = entry.get("unique_houses")
            h_int = h_cnt if isinstance(h_cnt, int) and not isinstance(h_cnt, bool) else 0
            hh = entry.get("total_house_hours")
            hh_float = (
                float(hh) if isinstance(hh, (int, float)) and not isinstance(hh, bool) else 0.0
            )
            mh = entry.get("max_hours")
            mh_float = (
                float(mh) if isinstance(mh, (int, float)) and not isinstance(mh, bool) else None
            )
            rec = settlement_agg.get(sid)
            if rec is None:
                settlement_agg[sid] = {
                    "name": sname,
                    "events": ev_int,
                    "houses": h_int,
                    "total_house_hours": hh_float,
                    "max_hours": mh_float,
                }
            else:
                rec["events"] += ev_int
                rec["houses"] += h_int
                rec["total_house_hours"] += hh_float
                if mh_float is not None and (
                    rec["max_hours"] is None or mh_float > rec["max_hours"]
                ):
                    rec["max_hours"] = mh_float

    top_candidates = [rec for rec in settlement_agg.values() if rec["events"] >= 1]
    top_settlement: dict[str, Any] | None = None
    if top_candidates:
        best = min(
            top_candidates,
            key=lambda r: (
                -float(r["total_house_hours"]),
                -(float(r["max_hours"]) if r["max_hours"] is not None else 0.0),
                str(r["name"]),
            ),
        )
        top_settlement = {
            "name": str(best["name"]),
            "events": int(best["events"]),
            "houses": int(best["houses"]),
            "max_hours": round(float(best["max_hours"]), 1)
            if best["max_hours"] is not None
            else None,
        }

    return {
        "date": daily_date,
        "emergency_events": em_events
        if isinstance(em_events, int) and not isinstance(em_events, bool)
        else None,
        "planned_events": pl_events
        if isinstance(pl_events, int) and not isinstance(pl_events, bool)
        else None,
        "affected_houses": affected_houses
        if isinstance(affected_houses, int) and not isinstance(affected_houses, bool)
        else None,
        "affected_pct": float(affected_pct)
        if isinstance(affected_pct, (int, float)) and not isinstance(affected_pct, bool)
        else None,
        "gpv_avg_hours": float(gpv_avg)
        if isinstance(gpv_avg, (int, float)) and not isinstance(gpv_avg, bool)
        else None,
        "combined_avg_hours": float(combined_avg)
        if isinstance(combined_avg, (int, float)) and not isinstance(combined_avg, bool)
        else None,
        "max_outage_hours": max_outage_hours,
        "top_settlement": top_settlement,
    }


def _build_subqueues_summary(
    subqueues_status: Mapping[str, Any] | None,
    subqueues_changes: Mapping[str, Any] | None,
) -> dict[str, Any] | None:
    ref_version: str | None = None
    addresses_total: int | None = None

    if isinstance(subqueues_status, Mapping):
        details = subqueues_status.get("details")
        if isinstance(details, Mapping):
            rv = details.get("reference_version")
            if _parse_iso_date(rv) is not None and isinstance(rv, str):
                ref_version = rv
            at = details.get("addresses_total")
            if isinstance(at, int) and not isinstance(at, bool) and at >= 0:
                addresses_total = at

    if ref_version is None and isinstance(subqueues_changes, Mapping):
        rv = subqueues_changes.get("latest_reference_version")
        if _parse_iso_date(rv) is not None and isinstance(rv, str):
            ref_version = rv

    if ref_version is None or addresses_total is None:
        return None

    last_batch_changes = 0
    mass_changes: list[dict[str, Any]] = []
    if isinstance(subqueues_changes, Mapping):
        latest_rv = subqueues_changes.get("latest_reference_version") or ref_version
        raw_items = subqueues_changes.get("items")
        if isinstance(raw_items, list) and isinstance(latest_rv, str):
            last_batch_changes = sum(
                1
                for item in raw_items
                if isinstance(item, Mapping) and item.get("reference_version") == latest_rv
            )
        raw_summary = subqueues_changes.get("summary")
        raw_mc = raw_summary.get("mass_changes") if isinstance(raw_summary, Mapping) else None
        if isinstance(raw_mc, list):
            valid_sqs = frozenset(SUBQUEUE_IDS)
            for entry in raw_mc:
                if not isinstance(entry, Mapping):
                    continue
                mc_ref = entry.get("reference_version")
                mc_det = entry.get("detected_at")
                mc_sid = entry.get("settlement_id")
                mc_name = entry.get("settlement")
                mc_old = entry.get("old_subqueues")
                mc_new = entry.get("new_subqueues")
                mc_cnt = entry.get("changed_count")
                mc_tot = entry.get("total_addresses")
                if (
                    not isinstance(mc_ref, str)
                    or _parse_iso_date(mc_ref) is None
                    or not isinstance(mc_det, str)
                    or not mc_det
                    or not isinstance(mc_sid, str)
                    or not mc_sid
                    or not isinstance(mc_name, str)
                    or not mc_name
                    or not isinstance(mc_old, list)
                    or not mc_old
                    or not all(isinstance(sq, str) and sq in valid_sqs for sq in mc_old)
                    or not isinstance(mc_new, list)
                    or not mc_new
                    or not all(isinstance(sq, str) and sq in valid_sqs for sq in mc_new)
                    or not isinstance(mc_cnt, int)
                    or isinstance(mc_cnt, bool)
                    or mc_cnt < 1
                ):
                    continue
                tot_val: int | None = None
                if isinstance(mc_tot, int) and not isinstance(mc_tot, bool) and mc_tot >= 1:
                    tot_val = mc_tot
                mass_changes.append(
                    {
                        "reference_version": mc_ref,
                        "detected_at": mc_det,
                        "settlement_id": mc_sid,
                        "settlement": mc_name,
                        "old_subqueues": list(mc_old),
                        "new_subqueues": list(mc_new),
                        "changed_count": mc_cnt,
                        "total_addresses": tot_val,
                    }
                )

    return {
        "reference_version": ref_version,
        "addresses_total": addresses_total,
        "last_batch_changes": last_batch_changes,
        "mass_changes": mass_changes,
    }


def _build_health_summary(
    contour_statuses: Mapping[str, Mapping[str, Any] | None],
    *,
    now: datetime,
    current_contour_ok: str | None,
) -> dict[str, Any]:
    stale_contours: list[str] = []
    max_checked_dt: datetime | None = None
    max_checked_str: str | None = None

    for contour in _HEALTH_CONTOURS:
        st, chk = _effective_contour_status(
            contour_statuses,
            contour,
            now=now,
            current_contour_ok=current_contour_ok,
        )
        if st in ("error", "stale"):
            stale_contours.append(contour)
        dt = _parse_iso_dt(chk)
        if dt is not None and (max_checked_dt is None or dt >= max_checked_dt):
            max_checked_dt = dt
            max_checked_str = chk

    return {
        "state": "degraded" if stale_contours else "ok",
        "checked_at": max_checked_str,
        "stale_contours": stale_contours,
    }


def build_display_summary(
    *,
    target_date: date,
    generated_at: datetime,
    display_today: Mapping[str, Any],
    gpv_today: Mapping[str, Any] | None,
    gpv_tomorrow: Mapping[str, Any] | None,
    stats_daily: Mapping[str, Any] | None,
    subqueues_status: Mapping[str, Any] | None,
    subqueues_changes: Mapping[str, Any] | None,
    contour_statuses: Mapping[str, Mapping[str, Any] | None] | None = None,
    current_contour_ok: str | None = None,
) -> dict[str, Any]:
    """Build compact operational summary for the display board (now + yesterday)."""
    aware_now = ensure_aware(generated_at)
    statuses_map = contour_statuses or {}

    counts = display_today.get("counts", {})
    has_overdue = False
    for section in display_today.get("sections", []):
        if not isinstance(section, Mapping):
            continue
        for settlement in section.get("settlements", []):
            if not isinstance(settlement, Mapping):
                continue
            for ev in settlement.get("events", []):
                if (
                    isinstance(ev, Mapping)
                    and ev.get("state") == "active"
                    and ev.get("is_overdue") is True
                ):
                    has_overdue = True
                    break
            if has_overdue:
                break
        if has_overdue:
            break

    health = _build_health_summary(
        statuses_map,
        now=aware_now,
        current_contour_ok=current_contour_ok,
    )
    today_status_raw = display_today.get("status")
    summary_status: Literal["ok", "waiting", "stale", "error"]
    if health["state"] == "degraded":
        summary_status = "stale" if today_status_raw != "error" else "error"
    elif today_status_raw in ("ok", "waiting", "stale", "error"):
        summary_status = today_status_raw
    else:
        summary_status = "ok"

    return {
        "schema_version": "1.0",
        "dataset": "display",
        "slice": "summary",
        "date": target_date.isoformat(),
        "generated_at": format_iso(aware_now),
        "status": summary_status,
        "outages_today": {
            "emergency_active": int(counts.get("emergency_active", 0)),
            "planned_active": int(counts.get("planned_active", 0)),
            "upcoming": int(counts.get("upcoming", 0)),
            "completed": int(counts.get("completed", 0)),
            "settlements": int(counts.get("settlements", 0)),
            "houses": int(counts.get("houses", 0)),
            "has_overdue": has_overdue,
            "last_change_at": display_today.get("last_change_at"),
        },
        "gpv": {
            "today": _build_gpv_today_summary(gpv_today),
            "tomorrow": _build_gpv_tomorrow_summary(gpv_tomorrow),
        },
        "yesterday": _build_yesterday_summary(stats_daily),
        "subqueues": _build_subqueues_summary(subqueues_status, subqueues_changes),
        "health": health,
    }


def _resolve_slice_date(
    primary: Mapping[str, Any] | None,
    secondary: Mapping[str, Any] | None,
    fallback: date,
) -> date:
    for slc in (primary, secondary):
        if isinstance(slc, Mapping):
            parsed = _parse_iso_date(slc.get("date"))
            if parsed is not None:
                return parsed
    return fallback


def refresh_display_channel(
    data_dir: Path,
    generated_at: datetime,
    *,
    reference_dir: Path | None = None,
    current_contour_ok: str | None = None,
) -> dict[str, bool]:
    """Rebuild and persist data/display/{today,tomorrow,summary}.json when changed."""
    aware_now = ensure_aware(generated_at)
    today_date = aware_now.date()
    tomorrow_date = date.fromordinal(today_date.toordinal() + 1)

    em_today = _read_mapping_safe(data_dir / "emergency" / "today.json")
    em_tomorrow = _read_mapping_safe(data_dir / "emergency" / "tomorrow.json")
    pl_today = _read_mapping_safe(data_dir / "planned" / "today.json")
    pl_tomorrow = _read_mapping_safe(data_dir / "planned" / "tomorrow.json")
    pl_upcoming = _read_mapping_safe(data_dir / "planned" / "upcoming.json")
    gpv_today = _read_mapping_safe(data_dir / "gpv" / "today.json")
    gpv_tomorrow = _read_mapping_safe(data_dir / "gpv" / "tomorrow.json")
    stats_daily = _read_mapping_safe(data_dir / "stats" / "daily.json")
    subq_changes = _read_mapping_safe(data_dir / "subqueues" / "changes.json")

    profile_path = (
        (reference_dir / "community-profile.json")
        if reference_dir is not None
        else (data_dir / "reference" / "community-profile.json")
    )
    profile = _read_mapping_safe(profile_path)

    contour_statuses: dict[str, Mapping[str, Any] | None] = {
        contour: _read_mapping_safe(data_dir / "status" / f"{contour}.json")
        for contour in _HEALTH_CONTOURS
    }

    resolved_today = _resolve_slice_date(em_today, pl_today, today_date)
    resolved_tomorrow = _resolve_slice_date(em_tomorrow, pl_tomorrow, tomorrow_date)

    display_today = build_display_outages(
        "today",
        target_date=resolved_today,
        generated_at=aware_now,
        emergency_slice=em_today,
        planned_slice=pl_today,
        profile=profile,
        contour_statuses=contour_statuses,
        current_contour_ok=current_contour_ok,
    )
    display_tomorrow = build_display_outages(
        "tomorrow",
        target_date=resolved_tomorrow,
        generated_at=aware_now,
        emergency_slice=em_tomorrow,
        planned_slice=pl_tomorrow,
        profile=profile,
        contour_statuses=contour_statuses,
        upcoming_slice=pl_upcoming,
        current_contour_ok=current_contour_ok,
    )
    display_summary = build_display_summary(
        target_date=resolved_today,
        generated_at=aware_now,
        display_today=display_today,
        gpv_today=gpv_today,
        gpv_tomorrow=gpv_tomorrow,
        stats_daily=stats_daily,
        subqueues_status=contour_statuses.get("subqueues-sync"),
        subqueues_changes=subq_changes,
        contour_statuses=contour_statuses,
        current_contour_ok=current_contour_ok,
    )

    ignore = frozenset({"generated_at"})
    display_dir = data_dir / "display"
    today_changed = write_json_if_changed(
        display_dir / "today.json", display_today, ignore_keys=ignore
    )
    tomorrow_changed = write_json_if_changed(
        display_dir / "tomorrow.json", display_tomorrow, ignore_keys=ignore
    )
    summary_changed = write_json_if_changed(
        display_dir / "summary.json", display_summary, ignore_keys=ignore
    )
    return {
        "today": today_changed,
        "tomorrow": tomorrow_changed,
        "summary": summary_changed,
    }

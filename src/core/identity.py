"""Deterministic Event Identity Resolution, overdue detection, and event changes."""

from __future__ import annotations

import copy
import hashlib
import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from typing import Any, Literal
from zoneinfo import ZoneInfo

from src.core.clock import KYIV_TZ, ensure_aware, format_iso
from src.core.config import IdentityConfig
from src.core.rollover import build_empty_address_slice, compute_address_summary

_TERMINAL_STATES = frozenset({"completed", "restored", "canceled"})
_HOUSE_NUM_SPLIT_RE = re.compile(r"(\d+)")


@dataclass(frozen=True, slots=True)
class ObservedEvent:
    """Normalized outage event extracted from a live or fixture source fetch."""

    kind: Literal["emergency", "planned"]
    work_type_label: str
    created_at_source: str | None
    starts_at: datetime
    ends_at: datetime | None
    territory: Mapping[str, Any]
    addresses: tuple[Mapping[str, Any], ...]
    group_id: str | None = None


def _house_sort_key(house: str) -> tuple[tuple[int, int | str], ...]:
    parts = _HOUSE_NUM_SPLIT_RE.split(house)
    key: list[tuple[int, int | str]] = []
    for part in parts:
        if not part:
            continue
        if part.isdigit():
            key.append((0, int(part)))
        else:
            key.append((1, part.lower()))
    return tuple(key)


def compute_event_id(
    kind: Literal["emergency", "planned"],
    settlement_id: str,
    created_at_source: str | None,
    starts_at: datetime,
    streets: Sequence[str],
    tz: ZoneInfo = KYIV_TZ,
) -> str:
    """Compute canonical event_id/event_uid per ADR-003."""
    prefix = "em" if kind == "emergency" else "pl"
    base_key = "|".join(
        [
            kind,
            settlement_id,
            created_at_source or "",
            ",".join(sorted(set(streets))),
        ]
    )
    hash6 = hashlib.sha1(base_key.encode("utf-8")).hexdigest()[:6]
    ts_part = ensure_aware(starts_at, tz).strftime("%Y%m%dT%H%M")
    return f"{prefix}-{settlement_id}-{ts_part}-{hash6}"


def jaccard_similarity(streets_a: set[str], streets_b: set[str]) -> float:
    """Compute Jaccard similarity over canonical street sets."""
    if not streets_a and not streets_b:
        return 1.0
    if not streets_a or not streets_b:
        return 0.0
    return len(streets_a & streets_b) / len(streets_a | streets_b)


def compute_is_overdue(
    state: str,
    ends_at: datetime | None,
    now: datetime,
    grace_minutes: int,
) -> bool:
    """Return True iff event is active with non-null ends_at and now > ends_at + grace."""
    if state != "active" or ends_at is None:
        return False
    aware_now = ensure_aware(now)
    aware_end = ensure_aware(ends_at)
    return aware_now > aware_end + timedelta(minutes=grace_minutes)


def determine_live_state(starts_at: datetime, now: datetime) -> Literal["upcoming", "active"]:
    """Determine live non-terminal state relative to starts_at and now."""
    return "active" if ensure_aware(now) >= ensure_aware(starts_at) else "upcoming"


def _merge_address_lists(
    addr_groups: Sequence[Sequence[Mapping[str, Any]]],
) -> list[dict[str, Any]]:
    """Merge duplicate street entries while keeping natural house order and alphabetical streets."""
    by_street: dict[str, dict[str, Any]] = {}
    for group in addr_groups:
        for raw_addr in group:
            street = str(raw_addr["street"])
            existing = by_street.get(street)
            if existing is None:
                entry = copy.deepcopy(dict(raw_addr))
                houses = list(dict.fromkeys(str(h) for h in entry.get("houses", [])))
                houses.sort(key=_house_sort_key)
                entry["houses"] = houses
                if (houses and "houses_display" not in entry) or (
                    "houses_display" in entry and len(addr_groups) > 1
                ):
                    entry["houses_display"] = ", ".join(houses)
                by_street[street] = entry
            else:
                merged_houses = list(
                    dict.fromkeys(
                        [*existing["houses"], *(str(h) for h in raw_addr.get("houses", []))]
                    )
                )
                merged_houses.sort(key=_house_sort_key)
                existing["houses"] = merged_houses
                if merged_houses or "houses_display" in existing:
                    existing["houses_display"] = ", ".join(merged_houses)
                if raw_addr.get("address_status") == "ambiguous_range":
                    existing["address_status"] = "ambiguous_range"
    return [by_street[key] for key in sorted(by_street)]


def _dedupe_observed_events(
    observed_events: Sequence[ObservedEvent],
    tz: ZoneInfo,
) -> list[tuple[str, ObservedEvent]]:
    grouped: dict[str, list[ObservedEvent]] = {}
    for obs in observed_events:
        sid = str(obs.territory["settlement_id"])
        streets = [str(addr["street"]) for addr in obs.addresses]
        ev_id = compute_event_id(
            obs.kind,
            sid,
            obs.created_at_source,
            obs.starts_at,
            streets,
            tz=tz,
        )
        grouped.setdefault(ev_id, []).append(obs)

    result: list[tuple[str, ObservedEvent]] = []
    for ev_id, items in grouped.items():
        first = items[0]
        if len(items) == 1:
            result.append((ev_id, first))
            continue
        merged_addrs = tuple(_merge_address_lists([item.addresses for item in items]))
        ends_candidates = [item.ends_at for item in items if item.ends_at is not None]
        merged = ObservedEvent(
            kind=first.kind,
            work_type_label=first.work_type_label,
            created_at_source=first.created_at_source,
            starts_at=min(item.starts_at for item in items),
            ends_at=max(ends_candidates) if ends_candidates else None,
            territory=first.territory,
            addresses=merged_addrs,
            group_id=first.group_id,
        )
        result.append((ev_id, merged))
    return result


def _street_set_from_dicts(addresses: Sequence[Mapping[str, Any]]) -> set[str]:
    return {str(addr["street"]) for addr in addresses if addr.get("street")}


def _addresses_signature(
    addresses: Sequence[Mapping[str, Any]],
) -> list[tuple[str, tuple[str, ...], str]]:
    return [
        (
            str(addr["street"]),
            tuple(str(h) for h in addr.get("houses", [])),
            str(addr.get("address_status", "")),
        )
        for addr in addresses
    ]


def _normalize_emitted_event(raw: Mapping[str, Any]) -> dict[str, Any]:
    """Ensure event dictionary contains only schema-valid keys and consistent flags."""
    ev = copy.deepcopy(dict(raw))
    if ev.get("state") != "active":
        ev["is_overdue"] = False
    if ev.get("group_id") is None:
        ev.pop("group_id", None)
    return ev


def _event_sort_key(ev: Mapping[str, Any]) -> tuple[int, str, str, str, str]:
    territory = ev.get("territory", {})
    unit_rank = 0 if territory.get("unit_type") == "administrative_center" else 1
    okrug_name = str(territory.get("okrug_name") or "")
    settlement = str(territory.get("settlement") or "")
    starts_at = str(ev.get("starts_at") or "")
    event_id = str(ev.get("event_id") or "")
    return (unit_rank, okrug_name, settlement, starts_at, event_id)


def _dedupe_previous_events(
    previous_events: Sequence[Mapping[str, Any]],
) -> list[dict[str, Any]]:
    by_uid: dict[str, dict[str, Any]] = {}
    for prev in previous_events:
        uid = str(prev.get("event_uid") or prev.get("event_id") or "")
        if not uid:
            continue
        existing = by_uid.get(uid)
        if existing is None or str(prev.get("last_seen_at", "")) >= str(
            existing.get("last_seen_at", "")
        ):
            by_uid[uid] = copy.deepcopy(dict(prev))
    return list(by_uid.values())


def reconcile_events(
    previous_events: Sequence[Mapping[str, Any]],
    observed_events: Sequence[ObservedEvent],
    *,
    kind: Literal["emergency", "planned"],
    now: datetime,
    identity_config: IdentityConfig,
    overdue_grace_minutes: int,
    tz: ZoneInfo = KYIV_TZ,
) -> list[dict[str, Any]]:
    """Reconcile live observed events with previous non-terminal events per ADR-003."""
    aware_now = ensure_aware(now, tz)
    now_iso = format_iso(aware_now, tz)
    max_delta_seconds = identity_config.start_delta_minutes * 60.0

    deduped_prev = _dedupe_previous_events(previous_events)
    terminal_events: list[dict[str, Any]] = []
    live_candidates: list[dict[str, Any]] = []
    for prev in deduped_prev:
        if prev.get("state") in _TERMINAL_STATES:
            terminal_events.append(_normalize_emitted_event(prev))
        else:
            live_candidates.append(prev)

    matched_prev_indices: set[int] = set()
    reconciled: list[dict[str, Any]] = list(terminal_events)

    for computed_id, obs in _dedupe_observed_events(observed_events, tz):
        obs_sid = str(obs.territory["settlement_id"])
        obs_start = ensure_aware(obs.starts_at, tz)
        obs_end = ensure_aware(obs.ends_at, tz) if obs.ends_at is not None else None
        obs_streets = _street_set_from_dicts(obs.addresses)
        obs_addrs = _merge_address_lists([obs.addresses])

        best_idx: int | None = None
        best_score: tuple[float, float, str] | None = None

        for idx, cand in enumerate(live_candidates):
            if idx in matched_prev_indices:
                continue
            if cand.get("kind") != kind:
                continue
            cand_territory = cand.get("territory", {})
            if cand_territory.get("settlement_id") != obs_sid:
                continue

            cand_start = ensure_aware(datetime.fromisoformat(str(cand["starts_at"])), tz)
            delta_seconds = abs((obs_start - cand_start).total_seconds())
            if delta_seconds > max_delta_seconds:
                continue

            cand_streets = _street_set_from_dicts(cand.get("addresses", []))
            sim = jaccard_similarity(obs_streets, cand_streets)
            if sim < identity_config.jaccard_threshold:
                continue

            score = (-sim, delta_seconds, str(cand.get("event_uid", cand.get("event_id", ""))))
            if best_score is None or score < best_score:
                best_score = score
                best_idx = idx

        new_state = determine_live_state(obs_start, aware_now)
        is_overdue = compute_is_overdue(new_state, obs_end, aware_now, overdue_grace_minutes)
        obs_start_iso = format_iso(obs_start, tz)
        obs_end_iso = format_iso(obs_end, tz) if obs_end is not None else None

        if best_idx is not None:
            matched_prev_indices.add(best_idx)
            prev = live_candidates[best_idx]
            prev_changes = [copy.deepcopy(dict(c)) for c in prev.get("changes", [])]
            prev_start = ensure_aware(datetime.fromisoformat(str(prev["starts_at"])), tz)
            prev_start_iso = format_iso(prev_start, tz)
            raw_prev_end = prev.get("ends_at")
            prev_end_iso = (
                format_iso(ensure_aware(datetime.fromisoformat(str(raw_prev_end)), tz), tz)
                if isinstance(raw_prev_end, str) and raw_prev_end
                else None
            )
            prev_state = str(prev["state"])

            if obs_start_iso != prev_start_iso:
                prev_changes.append(
                    {
                        "at": now_iso,
                        "type": "rescheduled",
                        "note": f"{prev_start_iso} -> {obs_start_iso}",
                    }
                )
            if obs_end_iso != prev_end_iso:
                prev_changes.append(
                    {
                        "at": now_iso,
                        "type": "time_changed",
                        "previous_ends_at": prev_end_iso,
                        "new_ends_at": obs_end_iso,
                    }
                )
            if _addresses_signature(obs_addrs) != _addresses_signature(prev.get("addresses", [])):
                prev_changes.append({"at": now_iso, "type": "addresses_changed"})
            if new_state != prev_state:
                prev_changes.append(
                    {
                        "at": now_iso,
                        "type": "state_changed",
                        "note": f"{prev_state} -> {new_state}",
                    }
                )

            updated: dict[str, Any] = {
                "event_id": str(prev["event_id"]),
                "event_uid": str(prev["event_uid"]),
                "previous_ids": [str(x) for x in prev.get("previous_ids", [])],
                "kind": kind,
                "state": new_state,
                "is_overdue": is_overdue,
                "created_at_source": obs.created_at_source,
                "starts_at": obs_start_iso,
                "ends_at": obs_end_iso,
                "resolved_at": None,
                "first_seen_at": str(prev["first_seen_at"]),
                "last_seen_at": now_iso,
                "territory": copy.deepcopy(dict(obs.territory)),
                "addresses": obs_addrs,
                "changes": prev_changes,
            }
            if obs.work_type_label:
                updated["work_type_label"] = obs.work_type_label
            if obs.group_id is not None:
                updated["group_id"] = obs.group_id
            elif isinstance(prev.get("group_id"), str):
                updated["group_id"] = prev["group_id"]
            reconciled.append(_normalize_emitted_event(updated))
        else:
            created: dict[str, Any] = {
                "event_id": computed_id,
                "event_uid": computed_id,
                "previous_ids": [],
                "kind": kind,
                "state": new_state,
                "is_overdue": is_overdue,
                "created_at_source": obs.created_at_source,
                "starts_at": obs_start_iso,
                "ends_at": obs_end_iso,
                "resolved_at": None,
                "first_seen_at": now_iso,
                "last_seen_at": now_iso,
                "territory": copy.deepcopy(dict(obs.territory)),
                "addresses": obs_addrs,
                "changes": [{"at": now_iso, "type": "added"}],
            }
            if obs.work_type_label:
                created["work_type_label"] = obs.work_type_label
            if obs.group_id is not None:
                created["group_id"] = obs.group_id
            reconciled.append(_normalize_emitted_event(created))

    # Disappeared non-terminal events transition to canceled / restored / completed.
    for idx, prev in enumerate(live_candidates):
        if idx in matched_prev_indices:
            continue
        prev_copy = copy.deepcopy(dict(prev))
        prev_start = ensure_aware(datetime.fromisoformat(str(prev_copy["starts_at"])), tz)
        raw_end = prev_copy.get("ends_at")
        prev_end = (
            ensure_aware(datetime.fromisoformat(str(raw_end)), tz)
            if isinstance(raw_end, str) and raw_end
            else None
        )
        changes = [copy.deepcopy(dict(c)) for c in prev_copy.get("changes", [])]
        if aware_now < prev_start:
            terminal_state = "canceled"
            changes.append({"at": now_iso, "type": "canceled"})
        elif kind == "emergency" and (prev_end is None or aware_now < prev_end):
            terminal_state = "restored"
            changes.append({"at": now_iso, "type": "restored"})
        else:
            terminal_state = "completed"
            changes.append({"at": now_iso, "type": "state_changed", "note": "completed"})

        prev_copy["state"] = terminal_state
        prev_copy["is_overdue"] = False
        prev_copy["resolved_at"] = now_iso
        prev_copy["changes"] = changes
        reconciled.append(_normalize_emitted_event(prev_copy))

    reconciled.sort(key=_event_sort_key)
    return reconciled


def build_address_slice(
    dataset: Literal["emergency", "planned"],
    slice_name: Literal["today", "tomorrow", "upcoming"],
    *,
    events: Sequence[Mapping[str, Any]],
    target_date: date | None,
    horizon: tuple[date, date] | None,
    generated_at: datetime,
    source_url: str,
    schema_version: str = "1.0",
    status: str = "ok",
) -> dict[str, Any]:
    """Assemble a schema-valid address slice payload with events and computed summary."""
    payload = build_empty_address_slice(
        dataset,
        slice_name,
        target_date=target_date,
        horizon=horizon,
        generated_at=generated_at,
        source_url=source_url,
        schema_version=schema_version,
        status=status,
    )
    normalized_events = [_normalize_emitted_event(ev) for ev in events]
    normalized_events.sort(key=_event_sort_key)
    payload["events"] = normalized_events
    payload["summary"] = compute_address_summary(normalized_events)
    return payload

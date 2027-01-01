"""Pure domain engine for subqueues reconciliation, street identity, and diffing."""

from __future__ import annotations

import copy
import hashlib
import re
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import date, datetime
from typing import Any

from src.core.clock import ensure_aware, format_iso
from src.core.constants import SUBQUEUE_IDS
from src.core.houses import HouseKind, classify_house_token, natural_sort_key, split_house_tokens
from src.core.subqueues.overlay import SubqueuesOverlay
from src.core.subqueues.serialize import (
    build_changes_payload,
    build_registry_payload,
    build_tree_payload,
    compute_mass_changes,
    extract_mass_change_totals,
)
from src.core.subqueues.xlsx import XlsxDocument

_SUBQUEUE_ORDER: dict[str, int] = {sq: idx for idx, sq in enumerate(SUBQUEUE_IDS)}
_RENAME_MIN_HOUSES = 3
_RENAME_MIN_OVERLAP = 0.80


class StreetIdCollisionError(ValueError):
    """Raised when both 8-hex and 12-hex street_id derivations collide."""


@dataclass(slots=True)
class _AggregatedHouse:
    settlement_id: str
    settlement: str
    canonical_street: str
    street_match: str
    house_key: str
    raw_house: str
    base_house: str
    kind: HouseKind
    subqueues: set[str]
    source_rows: set[int]


@dataclass(frozen=True, slots=True)
class SubqueuesBuildResult:
    """Complete pure output of building subqueues from an XLSX workbook."""

    tree_payload: dict[str, Any]
    registry_payload: dict[str, Any]
    changes_payload: dict[str, Any]
    state_payload: dict[str, Any]
    review_payload: dict[str, Any]
    excluded_payload: dict[str, Any]
    present_settlement_ids: frozenset[str]
    raw_settlements_seen: tuple[str, ...]
    addresses_total: int
    streets_total: int
    prev_addresses_total: int | None
    prev_streets_total: int | None
    vanished_streets_count: int
    churn_events_count: int
    new_streets_count: int
    ambiguous_deferred_count: int
    review_house_tokens_count: int
    total_house_tokens_count: int


def derive_street_id(
    settlement_id: str,
    canonical_street: str,
    street_registry: Mapping[str, Mapping[str, Any]],
) -> str:
    """Derive a collision-safe immutable street_id (8 hex, escalating to 12 hex)."""
    digest = hashlib.sha256(f"{settlement_id}|{canonical_street}".encode()).hexdigest()
    for length in (8, 12):
        candidate = f"st-{digest[:length]}"
        existing = street_registry.get(candidate)
        if existing is None:
            return candidate
        if (
            str(existing.get("settlement_id")) == settlement_id
            and str(existing.get("key_at_creation")) == canonical_street
        ):
            return candidate
    raise StreetIdCollisionError(
        f"Unresolvable street_id hash collision for ({settlement_id}, {canonical_street!r})"
    )


def bootstrap_state_from_registry(
    registry_payload: Mapping[str, Any],
    *,
    now: datetime,
    schema_version: str = "1.0",
) -> dict[str, Any]:
    """Reconstruct a valid state.json from an existing valid registry.json."""
    aware_now = ensure_aware(now)
    now_iso = format_iso(aware_now)
    raw_generated = registry_payload.get("generated_at")
    created_fallback = str(raw_generated) if isinstance(raw_generated, str) else now_iso

    street_registry: dict[str, dict[str, Any]] = {}
    for item in registry_payload.get("items", []):
        if not isinstance(item, Mapping):
            continue
        street_id = str(item.get("street_id") or "")
        if not street_id or street_id in street_registry:
            continue
        deriv = item.get("id_derivation")
        key_at_creation = (
            str(deriv.get("key_at_creation"))
            if isinstance(deriv, Mapping) and deriv.get("key_at_creation")
            else str(item["canonical_street"])
        )
        street_registry[street_id] = {
            "settlement_id": str(item["settlement_id"]),
            "key_at_creation": key_at_creation,
            "current_key": str(item["canonical_street"]),
            "aliases": [str(a) for a in item.get("aliases", [])],
            "created_at": created_fallback,
        }

    sha = registry_payload.get("source_sha256")
    ref_ver = registry_payload.get("reference_version")
    return {
        "schema_version": schema_version,
        "updated_at": now_iso,
        "last_xlsx_sha256": str(sha) if isinstance(sha, str) else None,
        "last_reference_version": str(ref_ver) if isinstance(ref_ver, str) else None,
        "etag": None,
        "last_modified": None,
        "street_registry": street_registry,
        "missing_houses": {},
        "renamed_streets": [],
    }


def _make_change_id(
    reference_version: date, street_id: str, house_key: str, address_key: str
) -> str:
    ref_compact = reference_version.strftime("%Y%m%d")
    st_compact = street_id.replace("-", "")
    slug = re.sub(r"[^A-Za-z0-9]+", "-", house_key).strip("-")
    if slug and re.fullmatch(r"[A-Za-z0-9_-]+", slug) and slug.isascii():
        suffix = slug
    else:
        suffix = hashlib.sha256(address_key.encode()).hexdigest()[:10]
    return f"chg-{ref_compact}-{st_compact}-{suffix}"


def _build_community_tree_topology(
    overlay: SubqueuesOverlay,
) -> tuple[tuple[str, str], list[tuple[str, list[tuple[str, str]]]]]:
    admin_sid = ""
    admin_name = ""
    okruh_members: dict[str, list[tuple[str, str]]] = {}
    for sid, rec in sorted(overlay.community_index.settlement_by_id.items()):
        if rec.unit_type == "administrative_center":
            admin_sid = sid
            admin_name = rec.display_name
        else:
            ok_id = rec.okrug_id or "other"
            okruh_members.setdefault(ok_id, []).append((sid, rec.display_name))

    okruhy_order = [
        (ok_id, sorted(members, key=lambda pair: pair[0]))
        for ok_id, members in sorted(okruh_members.items())
    ]
    return (admin_sid, admin_name), okruhy_order


def _find_street_id_by_key(
    street_registry: Mapping[str, Mapping[str, Any]],
    settlement_id: str,
    canonical_street: str,
) -> str | None:
    for street_id, entry in street_registry.items():
        if str(entry.get("settlement_id")) != settlement_id:
            continue
        if str(entry.get("current_key")) == canonical_street:
            return street_id
    for street_id, entry in street_registry.items():
        if str(entry.get("settlement_id")) != settlement_id:
            continue
        aliases = [str(a) for a in entry.get("aliases", [])]
        if canonical_street in aliases:
            return street_id
    return None


def _build_change_item(
    *,
    reference_version: date,
    prev_reference_version: str | None,
    detected_at_iso: str,
    change_type: str,
    settlement_id: str,
    settlement: str,
    street_id: str,
    street: str,
    house: str,
    address_key: str,
    old_subqueues: list[str],
    new_subqueues: list[str],
    used_ids: set[str],
) -> dict[str, Any]:
    base_id = _make_change_id(reference_version, street_id, house, address_key)
    change_id = base_id
    if change_id in used_ids:
        change_id = f"{base_id}-{change_type[:3]}"
    counter = 2
    while change_id in used_ids:
        change_id = f"{base_id}-{counter}"
        counter += 1
    used_ids.add(change_id)
    return {
        "change_id": change_id,
        "detected_at": detected_at_iso,
        "reference_version": reference_version.isoformat(),
        "previous_reference_version": prev_reference_version,
        "change_type": change_type,
        "settlement_id": settlement_id,
        "settlement": settlement,
        "street_id": street_id,
        "street": street,
        "house": house,
        "old_subqueues": old_subqueues,
        "new_subqueues": new_subqueues,
    }


def build_subqueues_sync(
    doc: XlsxDocument,
    *,
    overlay: SubqueuesOverlay,
    xlsx_sha256: str,
    source_url: str,
    filename: str,
    reference_version: date,
    now: datetime,
    etag: str | None = None,
    last_modified: str | None = None,
    prev_state: Mapping[str, Any] | None = None,
    prev_registry: Mapping[str, Any] | None = None,
    prev_changes: Mapping[str, Any] | None = None,
    prev_excluded: Mapping[str, Any] | None = None,
    schema_version: str = "1.0",
    changes_window_days: int = 30,
) -> SubqueuesBuildResult:
    """Reconcile parsed XLSX rows against Base+Overlay and previous sync state."""
    aware_now = ensure_aware(now)
    now_iso = format_iso(aware_now)
    community_id = overlay.community_index.community_id

    raw_settlements_seen: list[str] = []
    seen_raw_set: set[str] = set()

    # Aggregators
    houses_agg: dict[tuple[str, str, str], _AggregatedHouse] = {}
    street_matches: dict[tuple[str, str], str] = {}
    new_streets_seen: set[tuple[str, str]] = set()
    ambiguous_deferred_seen: set[tuple[str, str]] = set()

    review_map: dict[tuple[str, str, str], dict[str, Any]] = {}
    excluded_map: dict[tuple[str, str, str, str], dict[str, Any]] = {}

    prev_excl_first_seen: dict[tuple[str, str, str, str], str] = {}
    if isinstance(prev_excluded, Mapping):
        for ex in prev_excluded.get("items", []):
            if isinstance(ex, Mapping):
                k = (
                    str(ex.get("reason", "")),
                    str(ex.get("settlement_id", "")),
                    str(ex.get("raw_street", "")),
                    str(ex.get("raw_token", "")),
                )
                if isinstance(ex.get("first_seen_at"), str):
                    prev_excl_first_seen[k] = str(ex["first_seen_at"])

    total_house_tokens_count = 0
    review_house_tokens_count = 0

    def _add_review(
        *,
        reason: str,
        settlement_id: str,
        settlement: str,
        raw_street: str,
        sample_house: str | None,
        row_number: int,
        fix_type: str,
        target_file: str,
        hint: str,
    ) -> None:
        rkey = (reason, settlement_id, raw_street)
        entry = review_map.get(rkey)
        if entry is None:
            entry = {
                "reason": reason,
                "settlement_id": settlement_id,
                "settlement": settlement,
                "raw_street": raw_street,
                "sample_houses": [],
                "source_rows": [],
                "fix_template": {
                    "type": fix_type,
                    "target_file": target_file,
                    "hint": hint,
                },
            }
            review_map[rkey] = entry
        if (
            sample_house
            and sample_house not in entry["sample_houses"]
            and len(entry["sample_houses"]) < 10
        ):
            entry["sample_houses"].append(sample_house)
        if row_number not in entry["source_rows"]:
            entry["source_rows"].append(row_number)

    def _add_excluded(
        *,
        reason: str,
        settlement_id: str,
        settlement: str,
        raw_street: str,
        raw_token: str,
    ) -> None:
        ekey = (reason, settlement_id, raw_street, raw_token)
        entry = excluded_map.get(ekey)
        if entry is None:
            first_seen = prev_excl_first_seen.get(ekey, now_iso)
            excluded_map[ekey] = {
                "reason": reason,
                "settlement_id": settlement_id,
                "settlement": settlement,
                "raw_street": raw_street,
                "raw_token": raw_token,
                "first_seen_at": first_seen,
                "last_seen_at": now_iso,
                "count": 1,
            }
        else:
            entry["count"] = int(entry["count"]) + 1

    # Dimension A + B + C over XLSX rows
    for row in doc.rows:
        if row.settlement not in seen_raw_set:
            seen_raw_set.add(row.settlement)
            raw_settlements_seen.append(row.settlement)

        settlement_rec = overlay.community_index.match_settlement(row.settlement)
        if settlement_rec is None:
            continue

        sid = settlement_rec.settlement_id
        s_display = settlement_rec.display_name

        norm_res = overlay.normalizer.normalize_address(sid, row.street, "")
        if norm_res is None:
            _add_excluded(
                reason="excluded_street",
                settlement_id=sid,
                settlement=s_display,
                raw_street=row.street,
                raw_token=row.street,
            )
            continue

        target_sid, norm_addr = norm_res
        target_rec = overlay.community_index.settlement_by_id[target_sid]
        target_display = target_rec.display_name
        canonical_street = norm_addr.street

        if norm_addr.address_status == "unverified_street":
            tokens_preview = split_house_tokens(row.houses_raw)
            if overlay.is_ambiguous_in_rem(target_sid):
                ambiguous_deferred_seen.add((target_sid, row.street))
                _add_review(
                    reason="ambiguous_in_rem",
                    settlement_id=target_sid,
                    settlement=target_display,
                    raw_street=row.street,
                    sample_house=tokens_preview[0] if tokens_preview else None,
                    row_number=row.row_number,
                    fix_type="profile_or_exclusion",
                    target_file="data/reference/community-profile.json",
                    hint=(
                        f"Село-тезка ({target_display}): перевірити належність вулиці "
                        f"{row.street!r} до громади перед публікацією"
                    ),
                )
                continue
            street_match = "new_in_xlsx"
            new_streets_seen.add((target_sid, canonical_street))
            _add_review(
                reason="new_street_in_xlsx",
                settlement_id=target_sid,
                settlement=target_display,
                raw_street=row.street,
                sample_house=tokens_preview[0] if tokens_preview else None,
                row_number=row.row_number,
                fix_type="add_to_profile",
                target_file="data/reference/community-profile.json",
                hint=f"Додати нову вулицю {canonical_street!r} до {target_display}",
            )
        else:
            street_match = "exact"

        st_key = (target_sid, canonical_street)
        if st_key not in street_matches:
            street_matches[st_key] = street_match

        for tok in split_house_tokens(row.houses_raw):
            total_house_tokens_count += 1
            classified = classify_house_token(
                tok,
                rules=overlay.house_rules,
                settlement_id=target_sid,
                canonical_street=canonical_street,
            )
            if classified.disposition == "clean" and classified.house_key is not None:
                assert classified.kind is not None
                assert classified.base_house is not None
                hkey = (target_sid, canonical_street, classified.house_key)
                existing_house = houses_agg.get(hkey)
                if existing_house is None:
                    houses_agg[hkey] = _AggregatedHouse(
                        settlement_id=target_sid,
                        settlement=target_display,
                        canonical_street=canonical_street,
                        street_match=street_match,
                        house_key=classified.house_key,
                        raw_house=classified.raw_house,
                        base_house=classified.base_house,
                        kind=classified.kind,
                        subqueues={row.subqueue},
                        source_rows={row.row_number},
                    )
                else:
                    existing_house.subqueues.add(row.subqueue)
                    existing_house.source_rows.add(row.row_number)
            elif classified.disposition == "excluded":
                _add_excluded(
                    reason=classified.reason or "non_residential",
                    settlement_id=target_sid,
                    settlement=target_display,
                    raw_street=row.street,
                    raw_token=classified.raw_house or tok,
                )
            else:
                review_house_tokens_count += 1
                _add_review(
                    reason=classified.reason or "unclassified_token",
                    settlement_id=target_sid,
                    settlement=target_display,
                    raw_street=row.street,
                    sample_house=classified.raw_house or tok,
                    row_number=row.row_number,
                    fix_type="house_rule_or_errata",
                    target_file="data/reference/subqueues_rules/house-rules.json",
                    hint=f"Перевірити токен будинку {tok!r} на {canonical_street}",
                )

    # Immutable street_id resolution + rename detector
    next_street_registry: dict[str, dict[str, Any]] = {}
    if isinstance(prev_state, Mapping) and isinstance(prev_state.get("street_registry"), Mapping):
        for st_id, st_entry in prev_state["street_registry"].items():
            if isinstance(st_entry, Mapping):
                next_street_registry[str(st_id)] = copy.deepcopy(dict(st_entry))

    prev_renamed_streets: list[dict[str, Any]] = []
    if isinstance(prev_state, Mapping) and isinstance(prev_state.get("renamed_streets"), list):
        prev_renamed_streets = [
            copy.deepcopy(dict(r)) for r in prev_state["renamed_streets"] if isinstance(r, Mapping)
        ]

    # Map current active houses by (sid, canonical_street)
    current_by_street: dict[tuple[str, str], dict[str, tuple[str, ...]]] = {}
    for (sid, canonical_street, house_key), agg in houses_agg.items():
        sorted_sqs = tuple(sorted(agg.subqueues, key=lambda sq: _SUBQUEUE_ORDER[sq]))
        current_by_street.setdefault((sid, canonical_street), {})[house_key] = sorted_sqs

    # Previous baseline from prev_registry
    has_prev_baseline = isinstance(prev_registry, Mapping) and isinstance(
        prev_registry.get("items"), list
    )
    prev_items_list: list[Mapping[str, Any]] = (
        [it for it in prev_registry["items"] if isinstance(it, Mapping)]  # type: ignore[index]
        if has_prev_baseline
        else []
    )
    prev_active_by_key: dict[str, Mapping[str, Any]] = {
        str(it["address_key"]): it for it in prev_items_list
    }
    prev_by_street_id: dict[tuple[str, str], dict[str, tuple[str, ...]]] = {}
    for it in prev_items_list:
        prev_sid = str(it["settlement_id"])
        prev_st_id = str(it["street_id"])
        prev_hk = str(it["house_key"])
        prev_sqs = tuple(str(sq) for sq in it.get("subqueues", []))
        prev_by_street_id.setdefault((prev_sid, prev_st_id), {})[prev_hk] = prev_sqs

    resolved_street_ids: dict[tuple[str, str], str] = {}
    unmatched_current_by_sid: dict[str, list[str]] = {}
    for sid, canonical_street in sorted(current_by_street):
        found_id = _find_street_id_by_key(next_street_registry, sid, canonical_street)
        if found_id is not None:
            resolved_street_ids[(sid, canonical_street)] = found_id
        else:
            unmatched_current_by_sid.setdefault(sid, []).append(canonical_street)

    # Rename detector per settlement
    matched_prev_street_ids: set[str] = set(resolved_street_ids.values())
    new_renames_count = 0
    for sid, new_streets in sorted(unmatched_current_by_sid.items()):
        disappeared_ids = [
            st_id
            for (p_sid, st_id), prev_houses in prev_by_street_id.items()
            if p_sid == sid
            and st_id not in matched_prev_street_ids
            and len(prev_houses) >= _RENAME_MIN_HOUSES
        ]
        if not disappeared_ids:
            continue

        candidate_pairs: list[tuple[float, str, str]] = []
        for new_street in new_streets:
            cur_houses = current_by_street[(sid, new_street)]
            if len(cur_houses) < _RENAME_MIN_HOUSES:
                continue
            cur_set = set(cur_houses.items())
            for old_st_id in disappeared_ids:
                old_houses = prev_by_street_id[(sid, old_st_id)]
                old_set = set(old_houses.items())
                denom = max(len(cur_set), len(old_set))
                overlap = len(cur_set & old_set) / denom if denom else 0.0
                if overlap >= _RENAME_MIN_OVERLAP:
                    candidate_pairs.append((overlap, new_street, old_st_id))

        candidate_pairs.sort(key=lambda item: (-item[0], item[1], item[2]))
        used_new: set[str] = set()
        used_old: set[str] = set()
        for overlap, new_street, old_st_id in candidate_pairs:
            if new_street in used_new or old_st_id in used_old:
                continue
            used_new.add(new_street)
            used_old.add(old_st_id)
            matched_prev_street_ids.add(old_st_id)
            resolved_street_ids[(sid, new_street)] = old_st_id

            reg_entry = next_street_registry.setdefault(
                old_st_id,
                {
                    "settlement_id": sid,
                    "key_at_creation": new_street,
                    "current_key": new_street,
                    "aliases": [],
                    "created_at": now_iso,
                },
            )
            old_key = str(reg_entry.get("current_key") or "")
            aliases = [str(a) for a in reg_entry.get("aliases", [])]
            if old_key and old_key != new_street and old_key not in aliases:
                aliases.append(old_key)
            reg_entry["current_key"] = new_street
            reg_entry["aliases"] = aliases

            prev_renamed_streets.append(
                {
                    "detected_at": now_iso,
                    "reference_version": reference_version.isoformat(),
                    "settlement_id": sid,
                    "street_id": old_st_id,
                    "old_key": old_key,
                    "new_key": new_street,
                    "overlap_ratio": round(overlap, 4),
                }
            )
            new_renames_count += 1

    # Derive new street IDs for genuinely new streets
    for sid, canonical_street in sorted(current_by_street):
        if (sid, canonical_street) in resolved_street_ids:
            continue
        street_id = derive_street_id(sid, canonical_street, next_street_registry)
        resolved_street_ids[(sid, canonical_street)] = street_id
        next_street_registry[street_id] = {
            "settlement_id": sid,
            "key_at_creation": canonical_street,
            "current_key": canonical_street,
            "aliases": [],
            "created_at": now_iso,
        }

    # Build current active registry items keyed by address_key
    active_items_by_key: dict[str, dict[str, Any]] = {}
    for (sid, canonical_street, house_key), agg in houses_agg.items():
        street_id = resolved_street_ids[(sid, canonical_street)]
        reg_entry = next_street_registry[street_id]
        address_key = f"{sid}|{street_id}|{house_key}"
        sorted_sqs_list = sorted(agg.subqueues, key=lambda sq: _SUBQUEUE_ORDER[sq])
        active_items_by_key[address_key] = {
            "address_key": address_key,
            "settlement_id": sid,
            "settlement": agg.settlement,
            "street_id": street_id,
            "id_derivation": {
                "settlement_id": str(reg_entry["settlement_id"]),
                "key_at_creation": str(reg_entry["key_at_creation"]),
            },
            "canonical_street": str(reg_entry["current_key"]),
            "aliases": [str(a) for a in reg_entry.get("aliases", [])],
            "street_match": agg.street_match,
            "house_key": agg.house_key,
            "raw_house": agg.raw_house,
            "base_house": agg.base_house,
            "kind": agg.kind,
            "subqueues": sorted_sqs_list,
            "source_rows": sorted(agg.source_rows),
        }

    # Diff + 2-run anti-noise disappearance (miss_count)
    prev_missing_raw: Mapping[str, Any] = {}
    if isinstance(prev_state, Mapping) and isinstance(prev_state.get("missing_houses"), Mapping):
        prev_missing_raw = prev_state["missing_houses"]

    next_missing_houses: dict[str, dict[str, Any]] = {}
    new_change_items: list[dict[str, Any]] = []
    used_change_ids: set[str] = set()
    if isinstance(prev_changes, Mapping):
        for old_ch in prev_changes.get("items", []):
            if isinstance(old_ch, Mapping) and isinstance(old_ch.get("change_id"), str):
                used_change_ids.add(str(old_ch["change_id"]))

    prev_ref_str: str | None = None
    if isinstance(prev_state, Mapping) and isinstance(
        prev_state.get("last_reference_version"), str
    ):
        prev_ref_str = str(prev_state["last_reference_version"])
    elif isinstance(prev_registry, Mapping) and isinstance(
        prev_registry.get("reference_version"), str
    ):
        prev_ref_str = str(prev_registry["reference_version"])

    missing_first_run_count = 0

    if has_prev_baseline:
        for addr_key, cur_item in active_items_by_key.items():
            prev_item = prev_active_by_key.get(addr_key)
            if prev_item is None:
                new_change_items.append(
                    _build_change_item(
                        reference_version=reference_version,
                        prev_reference_version=prev_ref_str,
                        detected_at_iso=now_iso,
                        change_type="added",
                        settlement_id=str(cur_item["settlement_id"]),
                        settlement=str(cur_item["settlement"]),
                        street_id=str(cur_item["street_id"]),
                        street=str(cur_item["canonical_street"]),
                        house=str(cur_item["house_key"]),
                        address_key=addr_key,
                        old_subqueues=[],
                        new_subqueues=list(cur_item["subqueues"]),
                        used_ids=used_change_ids,
                    )
                )
            else:
                old_sqs = list(prev_item.get("subqueues", []))
                new_sqs = list(cur_item["subqueues"])
                if old_sqs != new_sqs:
                    new_change_items.append(
                        _build_change_item(
                            reference_version=reference_version,
                            prev_reference_version=prev_ref_str,
                            detected_at_iso=now_iso,
                            change_type="subqueue_changed",
                            settlement_id=str(cur_item["settlement_id"]),
                            settlement=str(cur_item["settlement"]),
                            street_id=str(cur_item["street_id"]),
                            street=str(cur_item["canonical_street"]),
                            house=str(cur_item["house_key"]),
                            address_key=addr_key,
                            old_subqueues=old_sqs,
                            new_subqueues=new_sqs,
                            used_ids=used_change_ids,
                        )
                    )

        for addr_key, prev_item in prev_active_by_key.items():
            if addr_key in active_items_by_key:
                continue
            prev_miss_entry = prev_missing_raw.get(addr_key)
            prev_miss_count = (
                int(prev_miss_entry.get("miss_count", 0))
                if isinstance(prev_miss_entry, Mapping)
                else 0
            )
            new_miss_count = prev_miss_count + 1
            if new_miss_count == 1:
                first_missing = now_iso
                last_payload = {
                    "house_key": str(prev_item["house_key"]),
                    "raw_house": str(prev_item["raw_house"]),
                    "kind": str(prev_item["kind"]),
                    "subqueues": [str(sq) for sq in prev_item.get("subqueues", [])],
                }
                next_missing_houses[addr_key] = {
                    "miss_count": 1,
                    "first_missing_at": first_missing,
                    "last_payload": last_payload,
                }
                # Hold record active in showcase to suppress 1-run source noise
                held = copy.deepcopy(dict(prev_item))
                prev_st_id = str(held["street_id"])
                if prev_st_id in next_street_registry:
                    reg_entry = next_street_registry[prev_st_id]
                    held["canonical_street"] = str(reg_entry["current_key"])
                    held["aliases"] = [str(a) for a in reg_entry.get("aliases", [])]
                active_items_by_key[addr_key] = held
                missing_first_run_count += 1
            else:
                new_change_items.append(
                    _build_change_item(
                        reference_version=reference_version,
                        prev_reference_version=prev_ref_str,
                        detected_at_iso=now_iso,
                        change_type="removed",
                        settlement_id=str(prev_item["settlement_id"]),
                        settlement=str(prev_item["settlement"]),
                        street_id=str(prev_item["street_id"]),
                        street=str(prev_item["canonical_street"]),
                        house=str(prev_item["house_key"]),
                        address_key=addr_key,
                        old_subqueues=[str(sq) for sq in prev_item.get("subqueues", [])],
                        new_subqueues=[],
                        used_ids=used_change_ids,
                    )
                )

    # Sort registry items deterministically
    final_items = sorted(
        active_items_by_key.values(),
        key=lambda it: (
            str(it["settlement_id"]),
            str(it["canonical_street"]),
            natural_sort_key(str(it["house_key"])),
        ),
    )

    # Build tree structure from final_items
    settlements_tree_data: dict[str, dict[str, dict[str, Any]]] = {}
    for it in final_items:
        sid = str(it["settlement_id"])
        st_name = str(it["canonical_street"])
        st_bucket = settlements_tree_data.setdefault(sid, {}).setdefault(
            st_name,
            {
                "street_id": str(it["street_id"]),
                "aliases": list(it.get("aliases", [])),
                "houses": {},
            },
        )
        st_bucket["houses"][str(it["house_key"])] = list(it["subqueues"])

    admin_center, okruhy_order = _build_community_tree_topology(overlay)
    tree_payload = build_tree_payload(
        community_id=community_id,
        reference_version=reference_version,
        source_sha256=xlsx_sha256,
        generated_at=aware_now,
        settlements_tree_data=settlements_tree_data,
        okruhy_order=okruhy_order,
        admin_center=admin_center,
        schema_version=schema_version,
    )
    registry_payload = build_registry_payload(
        community_id=community_id,
        reference_version=reference_version,
        source_sha256=xlsx_sha256,
        generated_at=aware_now,
        source_url=source_url,
        filename=filename,
        items=final_items,
        schema_version=schema_version,
    )

    existing_changes_items: list[dict[str, Any]] = []
    if isinstance(prev_changes, Mapping) and isinstance(prev_changes.get("items"), list):
        existing_changes_items = [
            copy.deepcopy(dict(it)) for it in prev_changes["items"] if isinstance(it, Mapping)
        ]
    merged_changes = existing_changes_items + new_change_items
    merged_changes.sort(
        key=lambda c: (
            str(c.get("detected_at", "")),
            str(c.get("settlement_id", "")),
            str(c.get("street", "")),
            str(c.get("house", "")),
            str(c.get("change_id", "")),
        )
    )

    prev_street_renamed_total = 0
    prev_totals_fallback: dict[tuple[str, str, tuple[str, ...], tuple[str, ...]], int] = {}
    if isinstance(prev_changes, Mapping) and isinstance(prev_changes.get("summary"), Mapping):
        raw_sr = prev_changes["summary"].get("street_renamed", 0)
        if isinstance(raw_sr, int):
            prev_street_renamed_total = raw_sr
        prev_totals_fallback = extract_mass_change_totals(prev_changes["summary"])

    settlement_totals: dict[str, int] = {}
    for it in final_items:
        sid = str(it["settlement_id"])
        settlement_totals[sid] = settlement_totals.get(sid, 0) + 1

    mass_changes = compute_mass_changes(
        merged_changes,
        settlement_totals=settlement_totals,
        prev_totals_fallback=prev_totals_fallback,
    )

    changes_payload = build_changes_payload(
        community_id=community_id,
        generated_at=aware_now,
        latest_reference_version=reference_version if final_items else None,
        window_days=changes_window_days,
        items=merged_changes,
        street_renamed=prev_street_renamed_total + new_renames_count,
        mass_changes=mass_changes,
        schema_version=schema_version,
    )

    state_payload: dict[str, Any] = {
        "schema_version": schema_version,
        "updated_at": now_iso,
        "last_xlsx_sha256": xlsx_sha256,
        "last_reference_version": reference_version.isoformat(),
        "etag": etag,
        "last_modified": last_modified,
        "rules_sha256": overlay.rules_sha256,
        "street_registry": dict(sorted(next_street_registry.items())),
        "missing_houses": dict(sorted(next_missing_houses.items())),
        "renamed_streets": prev_renamed_streets,
    }

    sorted_reviews = sorted(
        review_map.values(),
        key=lambda it: (str(it["reason"]), str(it["settlement_id"]), str(it["raw_street"])),
    )
    for rev in sorted_reviews:
        rev["source_rows"] = sorted(rev["source_rows"])
    rev_by_reason: dict[str, int] = {}
    for rev in sorted_reviews:
        r = str(rev["reason"])
        rev_by_reason[r] = rev_by_reason.get(r, 0) + 1
    review_payload: dict[str, Any] = {
        "schema_version": schema_version,
        "updated_at": now_iso,
        "reference_version": reference_version.isoformat(),
        "counts": {"total": len(sorted_reviews), "by_reason": dict(sorted(rev_by_reason.items()))},
        "items": sorted_reviews,
    }

    sorted_excluded = sorted(
        excluded_map.values(),
        key=lambda it: (
            str(it["reason"]),
            str(it["settlement_id"]),
            str(it["raw_street"]),
            str(it["raw_token"]),
        ),
    )
    excl_by_reason: dict[str, int] = {}
    for ex in sorted_excluded:
        r = str(ex["reason"])
        excl_by_reason[r] = excl_by_reason.get(r, 0) + int(ex["count"])
    excluded_payload: dict[str, Any] = {
        "schema_version": schema_version,
        "updated_at": now_iso,
        "reference_version": reference_version.isoformat(),
        "counts": {
            "total": sum(int(ex["count"]) for ex in sorted_excluded),
            "by_reason": dict(sorted(excl_by_reason.items())),
        },
        "items": sorted_excluded,
    }

    # Count settlements actively present in the parsed XLSX itself (before miss_count holdover)
    present_sids = frozenset(sid for sid, _street, _hk in houses_agg)
    current_xlsx_street_ids = frozenset(resolved_street_ids.values())
    prev_registry_street_ids = frozenset(str(it["street_id"]) for it in prev_items_list)
    vanished_streets_count = (
        len(prev_registry_street_ids - current_xlsx_street_ids) if has_prev_baseline else 0
    )

    churn_events_count = len(new_change_items) + missing_first_run_count

    return SubqueuesBuildResult(
        tree_payload=tree_payload,
        registry_payload=registry_payload,
        changes_payload=changes_payload,
        state_payload=state_payload,
        review_payload=review_payload,
        excluded_payload=excluded_payload,
        present_settlement_ids=present_sids,
        raw_settlements_seen=tuple(raw_settlements_seen),
        addresses_total=int(tree_payload["counts"]["addresses"]),
        streets_total=int(tree_payload["counts"]["streets"]),
        prev_addresses_total=len(prev_items_list) if has_prev_baseline else None,
        prev_streets_total=len(prev_registry_street_ids) if has_prev_baseline else None,
        vanished_streets_count=vanished_streets_count,
        churn_events_count=churn_events_count,
        new_streets_count=len(new_streets_seen),
        ambiguous_deferred_count=len(ambiguous_deferred_seen),
        review_house_tokens_count=review_house_tokens_count,
        total_house_tokens_count=total_house_tokens_count,
    )

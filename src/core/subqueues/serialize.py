"""Deterministic JSON serializers and atomic writer for subqueues artifacts."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import date, datetime
from pathlib import Path
from typing import TYPE_CHECKING, Any

from src.core.clock import format_iso
from src.core.display import refresh_display_channel
from src.core.houses import natural_sort_key
from src.core.storage import refresh_manifest, write_gzip_json, write_json_if_changed

if TYPE_CHECKING:
    from src.core.subqueues.engine import SubqueuesBuildResult


@dataclass(frozen=True, slots=True)
class SubqueuesWriteResult:
    """File paths updated during a successful subqueues persistence cycle."""

    tree_changed: bool
    registry_changed: bool
    changes_changed: bool
    state_changed: bool
    review_changed: bool
    excluded_changed: bool
    archive_path: str
    manifest_refreshed: bool

    @property
    def any_showcase_changed(self) -> bool:
        return self.tree_changed or self.registry_changed or self.changes_changed


def build_tree_payload(
    *,
    community_id: str,
    reference_version: date,
    source_sha256: str,
    generated_at: datetime,
    settlements_tree_data: dict[str, dict[str, dict[str, Any]]],
    okruhy_order: list[tuple[str, list[tuple[str, str]]]],
    admin_center: tuple[str, str],
    schema_version: str = "1.0",
) -> dict[str, Any]:
    """Assemble tree.json following administrative_center + starostynski_okruhy structure."""
    total_streets = 0
    total_addresses = 0

    def _build_settlement_node(settlement_id: str, display_name: str) -> dict[str, Any]:
        nonlocal total_streets, total_addresses
        raw_streets = settlements_tree_data.get(settlement_id, {})
        streets_obj: dict[str, dict[str, Any]] = {}
        for street_name in sorted(raw_streets):
            entry = raw_streets[street_name]
            sorted_houses = {
                hk: list(entry["houses"][hk])
                for hk in sorted(entry["houses"], key=natural_sort_key)
            }
            if not sorted_houses:
                continue
            total_streets += 1
            total_addresses += len(sorted_houses)
            streets_obj[street_name] = {
                "street_id": str(entry["street_id"]),
                "aliases": list(entry.get("aliases", [])),
                "houses": sorted_houses,
            }
        return {
            "settlement_id": settlement_id,
            "settlement": display_name,
            "streets": streets_obj,
        }

    admin_node = _build_settlement_node(admin_center[0], admin_center[1])
    okruhy_nodes: list[dict[str, Any]] = []
    for okruh_id, members in okruhy_order:
        okruhy_nodes.append(
            {
                "okruh_id": okruh_id,
                "settlements": [_build_settlement_node(sid, sname) for sid, sname in members],
            }
        )

    settlements_covered = sum(
        1
        for node in [admin_node, *(s for ok in okruhy_nodes for s in ok["settlements"])]
        if node["streets"]
    )

    return {
        "schema_version": schema_version,
        "status": "ok",
        "community_id": community_id,
        "reference_version": reference_version.isoformat(),
        "source_sha256": source_sha256,
        "generated_at": format_iso(generated_at),
        "counts": {
            "settlements": settlements_covered,
            "streets": total_streets,
            "addresses": total_addresses,
        },
        "administrative_center": admin_node,
        "starostynski_okruhy": okruhy_nodes,
    }


def build_registry_payload(
    *,
    community_id: str,
    reference_version: date,
    source_sha256: str,
    generated_at: datetime,
    source_url: str,
    filename: str,
    items: list[dict[str, Any]],
    schema_version: str = "1.0",
) -> dict[str, Any]:
    """Assemble flat canonical registry.json payload."""
    multi_count = sum(1 for item in items if len(item.get("subqueues", ())) > 1)
    return {
        "schema_version": schema_version,
        "status": "ok",
        "community_id": community_id,
        "reference_version": reference_version.isoformat(),
        "source_sha256": source_sha256,
        "generated_at": format_iso(generated_at),
        "source": {
            "url": source_url,
            "filename": filename,
            "reference_version": reference_version.isoformat(),
        },
        "counts": {
            "addresses": len(items),
            "multi_subqueue": multi_count,
        },
        "items": items,
    }


MASS_CHANGE_MIN_COUNT = 10
MASS_CHANGE_MIN_RATIO = 0.50
MASS_CHANGE_MIN_SETTLEMENT_SIZE = 3


def extract_mass_change_totals(
    summary: Any,
) -> dict[tuple[str, str, tuple[str, ...], tuple[str, ...]], int]:
    """Extract previously recorded total_addresses values from summary.mass_changes."""
    result: dict[tuple[str, str, tuple[str, ...], tuple[str, ...]], int] = {}
    if not isinstance(summary, Mapping):
        return result
    raw_mc = summary.get("mass_changes")
    if not isinstance(raw_mc, Sequence) or isinstance(raw_mc, (str, bytes)):
        return result
    for entry in raw_mc:
        if not isinstance(entry, Mapping):
            continue
        ref_ver = entry.get("reference_version")
        sid = entry.get("settlement_id")
        old_raw = entry.get("old_subqueues")
        new_raw = entry.get("new_subqueues")
        total = entry.get("total_addresses")
        if (
            not isinstance(ref_ver, str)
            or not ref_ver
            or not isinstance(sid, str)
            or not sid
            or not isinstance(old_raw, Sequence)
            or isinstance(old_raw, (str, bytes))
            or not old_raw
            or not isinstance(new_raw, Sequence)
            or isinstance(new_raw, (str, bytes))
            or not new_raw
            or not isinstance(total, int)
            or isinstance(total, bool)
            or total < 1
        ):
            continue
        key = (
            ref_ver,
            sid,
            tuple(str(sq) for sq in old_raw),
            tuple(str(sq) for sq in new_raw),
        )
        result[key] = total
    return result


def compute_mass_changes(
    items: Sequence[Mapping[str, Any]],
    *,
    settlement_totals: Mapping[str, int] | None = None,
    prev_totals_fallback: Mapping[tuple[str, str, tuple[str, ...], tuple[str, ...]], int]
    | None = None,
    min_count: int = MASS_CHANGE_MIN_COUNT,
    min_ratio: float = MASS_CHANGE_MIN_RATIO,
    min_settlement_size: int = MASS_CHANGE_MIN_SETTLEMENT_SIZE,
) -> list[dict[str, Any]]:
    """Aggregate subqueue_changed events into settlement-level mass-change entries."""
    groups: dict[tuple[str, str, tuple[str, ...], tuple[str, ...]], list[Mapping[str, Any]]] = {}
    for item in items:
        if not isinstance(item, Mapping) or item.get("change_type") != "subqueue_changed":
            continue
        ref_ver = item.get("reference_version")
        detected_at = item.get("detected_at")
        sid = item.get("settlement_id")
        settlement = item.get("settlement")
        old_raw = item.get("old_subqueues")
        new_raw = item.get("new_subqueues")
        if (
            not isinstance(ref_ver, str)
            or not ref_ver
            or not isinstance(detected_at, str)
            or not detected_at
            or not isinstance(sid, str)
            or not sid
            or not isinstance(settlement, str)
            or not settlement
            or not isinstance(old_raw, Sequence)
            or isinstance(old_raw, (str, bytes))
            or not old_raw
            or not isinstance(new_raw, Sequence)
            or isinstance(new_raw, (str, bytes))
            or not new_raw
        ):
            continue
        old_sqs = tuple(str(sq) for sq in old_raw)
        new_sqs = tuple(str(sq) for sq in new_raw)
        key = (ref_ver, sid, old_sqs, new_sqs)
        groups.setdefault(key, []).append(item)

    mass_entries: list[dict[str, Any]] = []
    for key, group_items in groups.items():
        ref_ver, sid, old_sqs, new_sqs = key
        changed_count = len(group_items)
        detected_at = max(str(it["detected_at"]) for it in group_items)
        settlement = str(group_items[0]["settlement"])

        total_addresses: int | None = None
        if settlement_totals is not None:
            raw_tot = settlement_totals.get(sid)
            if isinstance(raw_tot, int) and not isinstance(raw_tot, bool) and raw_tot >= 1:
                total_addresses = raw_tot
        if total_addresses is None and prev_totals_fallback is not None:
            fb_tot = prev_totals_fallback.get(key)
            if isinstance(fb_tot, int) and not isinstance(fb_tot, bool) and fb_tot >= 1:
                total_addresses = fb_tot
        if total_addresses is not None and total_addresses < changed_count:
            total_addresses = changed_count

        is_mass = changed_count >= min_count or (
            total_addresses is not None
            and total_addresses >= min_settlement_size
            and (changed_count / total_addresses) >= min_ratio
        )
        if not is_mass:
            continue

        mass_entries.append(
            {
                "reference_version": ref_ver,
                "detected_at": detected_at,
                "settlement_id": sid,
                "settlement": settlement,
                "old_subqueues": list(old_sqs),
                "new_subqueues": list(new_sqs),
                "changed_count": changed_count,
                "total_addresses": total_addresses,
            }
        )

    mass_entries.sort(key=lambda x: (x["settlement"], x["old_subqueues"], x["new_subqueues"]))
    mass_entries.sort(key=lambda x: (x["reference_version"], x["changed_count"]), reverse=True)
    return mass_entries


def summarize_change_items(
    items: list[dict[str, Any]],
    *,
    street_renamed: int = 0,
    mass_changes: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """Compute schema-compliant summary counts for changes.json."""
    subqueue_changed = sum(1 for it in items if it.get("change_type") == "subqueue_changed")
    added = sum(1 for it in items if it.get("change_type") == "added")
    removed = sum(1 for it in items if it.get("change_type") == "removed")
    return {
        "total_events": len(items),
        "subqueue_changed": subqueue_changed,
        "added": added,
        "removed": removed,
        "street_renamed": street_renamed,
        "mass_changes": list(mass_changes) if mass_changes is not None else [],
    }


def build_changes_payload(
    *,
    community_id: str,
    generated_at: datetime,
    latest_reference_version: date | None,
    window_days: int,
    items: list[dict[str, Any]],
    street_renamed: int,
    mass_changes: list[dict[str, Any]] | None = None,
    schema_version: str = "1.0",
) -> dict[str, Any]:
    """Assemble changes.json payload."""
    return {
        "schema_version": schema_version,
        "status": "ok",
        "community_id": community_id,
        "generated_at": format_iso(generated_at),
        "latest_reference_version": (
            latest_reference_version.isoformat() if latest_reference_version else None
        ),
        "retention_policy": {
            "window_days": window_days,
            "pinned_latest_batch_if_stale": True,
        },
        "summary": summarize_change_items(
            items,
            street_renamed=street_renamed,
            mass_changes=mass_changes,
        ),
        "items": items,
    }


def write_subqueues_outputs(
    data_dir: Path,
    build: SubqueuesBuildResult,
    *,
    now: datetime,
) -> SubqueuesWriteResult:
    """Persist validated subqueues showcases, internal state, reports, and gzipped archive."""
    ignore_gen = frozenset({"generated_at"})
    ignore_upd = frozenset({"updated_at"})

    tree_changed = write_json_if_changed(
        data_dir / "subqueues" / "tree.json", build.tree_payload, ignore_keys=ignore_gen
    )
    registry_changed = write_json_if_changed(
        data_dir / "subqueues" / "registry.json",
        build.registry_payload,
        ignore_keys=ignore_gen,
        indent=None,
    )
    changes_changed = write_json_if_changed(
        data_dir / "subqueues" / "changes.json", build.changes_payload, ignore_keys=ignore_gen
    )
    state_changed = write_json_if_changed(
        data_dir / "subqueues" / "state.json", build.state_payload, ignore_keys=ignore_upd
    )
    review_changed = write_json_if_changed(
        data_dir / "status" / "subqueues-review.json", build.review_payload, ignore_keys=ignore_upd
    )
    excluded_changed = write_json_if_changed(
        data_dir / "status" / "subqueues-excluded.json",
        build.excluded_payload,
        ignore_keys=ignore_upd,
    )

    ref_iso = str(build.registry_payload["reference_version"])
    sha8 = str(build.registry_payload["source_sha256"])[:8]
    archive_file = data_dir / "archive" / "subqueues" / f"{ref_iso}_{sha8}.json.gz"
    if not archive_file.is_file():
        write_gzip_json(archive_file, build.registry_payload)

    manifest_refreshed = False
    if tree_changed or registry_changed or changes_changed:
        refresh_display_channel(data_dir, now, current_contour_ok="subqueues-sync")
        refresh_manifest(data_dir, now)
        manifest_refreshed = True

    return SubqueuesWriteResult(
        tree_changed=tree_changed,
        registry_changed=registry_changed,
        changes_changed=changes_changed,
        state_changed=state_changed,
        review_changed=review_changed,
        excluded_changed=excluded_changed,
        archive_path=archive_file.relative_to(data_dir).as_posix(),
        manifest_refreshed=manifest_refreshed,
    )

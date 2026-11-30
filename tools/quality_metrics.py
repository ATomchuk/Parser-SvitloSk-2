"""Quality metrics and manifest integrity checker for showcase datasets."""

from __future__ import annotations

import argparse
import json
import sys
from collections.abc import Mapping, Sequence
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from src.core.manifest import canonical_sha256  # noqa: E402
from src.core.storage import read_json  # noqa: E402

_ADDRESS_SLICE_PATHS: tuple[tuple[str, str], ...] = (
    ("emergency", "today.json"),
    ("emergency", "tomorrow.json"),
    ("planned", "today.json"),
    ("planned", "tomorrow.json"),
    ("planned", "upcoming.json"),
)
_GPV_SLICE_PATHS: tuple[tuple[str, str], ...] = (
    ("gpv", "today.json"),
    ("gpv", "tomorrow.json"),
)


@dataclass(frozen=True, slots=True)
class QualityMetrics:
    """Aggregated quality and integrity metrics for a data directory."""

    total_address_events: int
    active_events: int
    overdue_events: int
    is_overdue_ratio: float
    total_addresses: int
    unverified_addresses: int
    ambiguous_range_addresses: int
    unverified_pct: float
    gpv_slices_checked: int
    gpv_unparsed_slices: int
    unparsed_pct: float
    manifest_datasets_checked: int
    manifest_hash_mismatches: tuple[str, ...]
    unrecognized_streets_total: int

    def to_dict(self) -> dict[str, Any]:
        """Serialize metrics to a JSON-compatible dictionary."""
        payload = asdict(self)
        payload["manifest_hash_mismatches"] = list(self.manifest_hash_mismatches)
        return payload


def _resolve_manifest_target(data_dir: Path, rel_path: str) -> Path:
    stripped = rel_path.removeprefix("data/")
    return data_dir / stripped


def compute_quality_metrics(data_dir: Path) -> QualityMetrics:
    """Compute quality, coverage, and manifest hash metrics from a data directory."""
    total_address_events = 0
    active_events = 0
    overdue_events = 0
    total_addresses = 0
    unverified_addresses = 0
    ambiguous_range_addresses = 0

    for dataset_dir, filename in _ADDRESS_SLICE_PATHS:
        payload = read_json(data_dir / dataset_dir / filename)
        if not isinstance(payload, Mapping):
            continue
        events = payload.get("events", [])
        if not isinstance(events, list):
            continue
        for event in events:
            if not isinstance(event, Mapping):
                continue
            total_address_events += 1
            if event.get("state") == "active":
                active_events += 1
                if bool(event.get("is_overdue")):
                    overdue_events += 1
            addresses = event.get("addresses", [])
            if not isinstance(addresses, list):
                continue
            for addr in addresses:
                if not isinstance(addr, Mapping):
                    continue
                total_addresses += 1
                addr_status = addr.get("address_status")
                if addr_status == "unverified_street":
                    unverified_addresses += 1
                elif addr_status == "ambiguous_range":
                    ambiguous_range_addresses += 1

    gpv_slices_checked = 0
    gpv_unparsed_slices = 0
    for dataset_dir, filename in _GPV_SLICE_PATHS:
        payload = read_json(data_dir / dataset_dir / filename)
        if not isinstance(payload, Mapping):
            continue
        gpv_slices_checked += 1
        notice = payload.get("unparsed_notice")
        if isinstance(notice, str) and notice.strip():
            gpv_unparsed_slices += 1

    manifest_datasets_checked = 0
    mismatches: list[str] = []
    manifest_payload = read_json(data_dir / "manifest.json")
    if isinstance(manifest_payload, Mapping):
        datasets = manifest_payload.get("datasets", {})
        if isinstance(datasets, Mapping):
            for key in sorted(datasets):
                entry = datasets[key]
                manifest_datasets_checked += 1
                if not isinstance(entry, Mapping):
                    mismatches.append(str(key))
                    continue
                rel_path = entry.get("path")
                expected_sha = entry.get("sha256")
                if not isinstance(rel_path, str) or not isinstance(expected_sha, str):
                    mismatches.append(str(key))
                    continue
                target_payload = read_json(_resolve_manifest_target(data_dir, rel_path))
                if target_payload is None or canonical_sha256(target_payload) != expected_sha:
                    mismatches.append(str(key))

    unrecognized_streets_total = 0
    unrecognized_payload = read_json(data_dir / "status" / "unrecognized-addresses.json")
    if isinstance(unrecognized_payload, Mapping):
        items = unrecognized_payload.get("items", [])
        if isinstance(items, list):
            unrecognized_streets_total = len(items)

    is_overdue_ratio = round(overdue_events / active_events, 4) if active_events > 0 else 0.0
    unverified_pct = (
        round(100.0 * unverified_addresses / total_addresses, 2) if total_addresses > 0 else 0.0
    )
    unparsed_pct = (
        round(100.0 * gpv_unparsed_slices / gpv_slices_checked, 2)
        if gpv_slices_checked > 0
        else 0.0
    )

    return QualityMetrics(
        total_address_events=total_address_events,
        active_events=active_events,
        overdue_events=overdue_events,
        is_overdue_ratio=is_overdue_ratio,
        total_addresses=total_addresses,
        unverified_addresses=unverified_addresses,
        ambiguous_range_addresses=ambiguous_range_addresses,
        unverified_pct=unverified_pct,
        gpv_slices_checked=gpv_slices_checked,
        gpv_unparsed_slices=gpv_unparsed_slices,
        unparsed_pct=unparsed_pct,
        manifest_datasets_checked=manifest_datasets_checked,
        manifest_hash_mismatches=tuple(mismatches),
        unrecognized_streets_total=unrecognized_streets_total,
    )


def render_metrics_markdown(metrics: QualityMetrics) -> str:
    """Format QualityMetrics as a compact Markdown report."""
    mismatch_text = (
        "none"
        if not metrics.manifest_hash_mismatches
        else ", ".join(metrics.manifest_hash_mismatches)
    )
    lines = [
        "# Quality Metrics Summary",
        "",
        "| Metric | Value |",
        "|---|---|",
        f"| Total address events | {metrics.total_address_events} |",
        f"| Active events | {metrics.active_events} |",
        f"| Overdue active events | {metrics.overdue_events} |",
        f"| `is_overdue` ratio | {metrics.is_overdue_ratio:.4f} |",
        f"| Total normalized addresses | {metrics.total_addresses} |",
        (
            f"| Unverified street addresses | {metrics.unverified_addresses} "
            f"({metrics.unverified_pct:.2f}%) |"
        ),
        f"| Ambiguous range addresses | {metrics.ambiguous_range_addresses} |",
        f"| GPV slices checked | {metrics.gpv_slices_checked} |",
        f"| GPV unparsed slices | {metrics.gpv_unparsed_slices} ({metrics.unparsed_pct:.2f}%) |",
        f"| Manifest datasets checked | {metrics.manifest_datasets_checked} |",
        f"| Manifest hash mismatches | {mismatch_text} |",
        f"| Unrecognized streets tracked | {metrics.unrecognized_streets_total} |",
        "",
    ]
    return "\n".join(lines)


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Compute Parser-SvitloSk 2 quality metrics and verify manifest hashes."
    )
    parser.add_argument(
        "--data-dir",
        type=Path,
        default=Path("data"),
        help="Path to the data directory (default: data).",
    )
    parser.add_argument(
        "--summary-md",
        type=Path,
        default=None,
        help="Optional output path for Markdown summary report.",
    )
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    """CLI entry point returning 0 iff manifest hashes match (or no mismatches)."""
    args = _build_parser().parse_args(list(argv) if argv is not None else None)
    metrics = compute_quality_metrics(args.data_dir)
    if args.summary_md is not None:
        args.summary_md.parent.mkdir(parents=True, exist_ok=True)
        args.summary_md.write_text(render_metrics_markdown(metrics), encoding="utf-8", newline="\n")
    print(json.dumps(metrics.to_dict(), indent=2, ensure_ascii=False))
    return 0 if not metrics.manifest_hash_mismatches else 1


if __name__ == "__main__":
    raise SystemExit(main())

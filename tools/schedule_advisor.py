"""Offline CLI analyzer for source publication timing and cron schedule optimization."""

from __future__ import annotations

import argparse
import json
import sys
from collections.abc import Mapping, Sequence
from datetime import datetime
from pathlib import Path
from typing import Any

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from src.core.clock import KYIV_TZ  # noqa: E402
from src.core.ops_analytics import (  # noqa: E402
    CollisionBucket as CollisionBucket,
)
from src.core.ops_analytics import (  # noqa: E402
    ContourTelemetrySummary as ContourTelemetrySummary,
)
from src.core.ops_analytics import (  # noqa: E402
    GpvTimingSummary as GpvTimingSummary,
)
from src.core.ops_analytics import (  # noqa: E402
    HourlyTelemetryStat as HourlyTelemetryStat,
)
from src.core.ops_analytics import (  # noqa: E402
    OutageActivitySummary as OutageActivitySummary,
)
from src.core.ops_analytics import (  # noqa: E402
    ScheduleReport as ScheduleReport,
)
from src.core.ops_analytics import (  # noqa: E402
    build_recommendations,
    parse_iso_tz,
    summarize_gpv_from_slices,
    summarize_outages_from_slices,
    summarize_telemetry,
)
from src.core.ops_analytics import (  # noqa: E402
    render_schedule_markdown as render_schedule_markdown,
)
from src.core.storage import read_json  # noqa: E402


def _load_telemetry(data_dir: Path) -> tuple[int, list[tuple[datetime, dict[str, Any]]]]:
    tel_dir = data_dir / "operational" / "telemetry"
    if not tel_dir.is_dir():
        return 0, []
    files = sorted(tel_dir.glob("*.jsonl"))
    rows: list[tuple[datetime, dict[str, Any]]] = []
    days: set[str] = set()
    for path in files:
        days.add(path.stem)
        for line in path.read_text(encoding="utf-8").splitlines():
            stripped = line.strip()
            if not stripped:
                continue
            try:
                obj = json.loads(stripped)
            except json.JSONDecodeError:
                continue
            if not isinstance(obj, dict):
                continue
            dt = parse_iso_tz(obj.get("at"), KYIV_TZ)
            if dt is not None:
                rows.append((dt, obj))
    rows.sort(key=lambda item: item[0])
    return len(days), rows


def _load_outage_slices(data_dir: Path) -> dict[str, list[Mapping[str, Any]]]:
    slices_by_dataset: dict[str, list[Mapping[str, Any]]] = {"emergency": [], "planned": []}
    for dataset in ("emergency", "planned"):
        for folder in (data_dir / "archive" / dataset, data_dir / dataset):
            if not folder.is_dir():
                continue
            for path in sorted(folder.glob("*.json")):
                payload = read_json(path)
                if isinstance(payload, Mapping):
                    slices_by_dataset[dataset].append(payload)
    return slices_by_dataset


def _load_gpv_slices(data_dir: Path) -> list[Mapping[str, Any]]:
    slices: list[Mapping[str, Any]] = []
    arch_dir = data_dir / "archive" / "gpv"
    if arch_dir.is_dir():
        for path in sorted(arch_dir.glob("*.json")):
            payload = read_json(path)
            if isinstance(payload, Mapping):
                slices.append(payload)
    for name in ("today.json", "tomorrow.json"):
        payload = read_json(data_dir / "gpv" / name)
        if isinstance(payload, Mapping):
            slices.append(payload)
    return slices


def analyze_data_dir(data_dir: Path, *, min_days_for_trim: int = 14) -> ScheduleReport:
    """Analyze telemetry JSONL and archive snapshots to build schedule recommendations."""
    telemetry_days, rows = _load_telemetry(data_dir)
    contours, collisions, triggers = summarize_telemetry(rows)
    outages = summarize_outages_from_slices(_load_outage_slices(data_dir), tz=KYIV_TZ)
    gpv = summarize_gpv_from_slices(_load_gpv_slices(data_dir), tz=KYIV_TZ)
    recs = build_recommendations(
        telemetry_days,
        contours,
        collisions,
        gpv,
        min_days_for_trim=min_days_for_trim,
    )
    return ScheduleReport(
        telemetry_days=telemetry_days,
        telemetry_records=len(rows),
        contours=contours,
        collisions=collisions,
        outages=outages,
        gpv=gpv,
        recommendations=recs,
        triggers=triggers,
    )


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Analyze operational telemetry and archives to optimize cron schedules."
    )
    parser.add_argument(
        "--data-dir",
        type=Path,
        default=Path("data"),
        help="Path to the data directory containing archive/ and operational/ (default: data).",
    )
    parser.add_argument(
        "--summary-md",
        type=Path,
        default=None,
        help="Optional path to write Markdown report.",
    )
    parser.add_argument(
        "--json-out",
        type=Path,
        default=None,
        help="Optional path to write JSON report.",
    )
    parser.add_argument(
        "--min-days-for-trim",
        type=int,
        default=14,
        help="Minimum telemetry days before emitting dead-hour trim suggestions (default: 14).",
    )
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    """CLI entry point returning 0 after generating schedule report."""
    args = _build_parser().parse_args(list(argv) if argv is not None else None)
    report = analyze_data_dir(args.data_dir, min_days_for_trim=args.min_days_for_trim)
    if args.summary_md is not None:
        args.summary_md.parent.mkdir(parents=True, exist_ok=True)
        args.summary_md.write_text(
            render_schedule_markdown(report),
            encoding="utf-8",
            newline="\n",
        )
    payload_text = json.dumps(report.to_dict(), indent=2, ensure_ascii=False)
    if args.json_out is not None:
        args.json_out.parent.mkdir(parents=True, exist_ok=True)
        args.json_out.write_text(payload_text + "\n", encoding="utf-8", newline="\n")
    print(payload_text)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

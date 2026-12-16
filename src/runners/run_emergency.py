"""Thin CLI runner for the emergency outages contour (TypeId=1)."""

from __future__ import annotations

import argparse
import json
import os
from collections.abc import Sequence
from pathlib import Path

from src.core.eventlist import execute_contour_from_paths


def build_parser() -> argparse.ArgumentParser:
    """Create CLI argument parser for run_emergency."""
    parser = argparse.ArgumentParser(
        description="Fetch, normalize, and publish emergency power outage events.",
    )
    parser.add_argument(
        "--config",
        type=Path,
        default=Path("config.yaml"),
        help="Path to config.yaml (default: config.yaml).",
    )
    parser.add_argument(
        "--data-dir",
        type=Path,
        default=Path("data"),
        help="Path to showcase data directory (default: data).",
    )
    parser.add_argument(
        "--reference-dir",
        type=Path,
        default=Path("data/reference"),
        help="Path to reference dictionaries directory (default: data/reference).",
    )
    parser.add_argument(
        "--no-save-raw",
        action="store_true",
        help="Disable saving gzipped raw HTML responses under operational/raw/.",
    )
    parser.add_argument(
        "--quiet-noop",
        action="store_true",
        help=(
            "Skip writing status/raw/telemetry files when a clean ok run has no data "
            "or state change."
        ),
    )
    parser.add_argument(
        "--heartbeat-minutes",
        type=int,
        default=None,
        help="Force periodic status refresh after N minutes even when --quiet-noop is set.",
    )
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    """Run emergency outages contour and print JSON summary to stdout."""
    args = build_parser().parse_args(argv)
    result = execute_contour_from_paths(
        args.config,
        args.data_dir,
        args.reference_dir,
        kind="emergency",
        save_raw=not args.no_save_raw,
        quiet_noop=args.quiet_noop,
        heartbeat_minutes=args.heartbeat_minutes,
        run_id=os.environ.get("GITHUB_RUN_ID") or None,
        trigger=os.environ.get("GITHUB_EVENT_NAME") or None,
    )
    print(
        json.dumps(
            {
                "contour": result.contour,
                "source_state": result.source_state,
                "data_changed": result.data_changed,
                "events_count": result.events_count,
                "unrecognized_count": result.unrecognized_count,
                "raw_files": list(result.raw_files),
                "error": result.error,
            },
            ensure_ascii=False,
        )
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

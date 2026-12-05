"""Thin CLI runner for the GPV Tomorrow contour (gpv-tomorrow)."""

from __future__ import annotations

import argparse
import json
import os
from collections.abc import Sequence
from pathlib import Path

from src.core.gpv.engine import execute_gpv_from_paths


def build_parser() -> argparse.ArgumentParser:
    """Create CLI argument parser for run_gpv_tomorrow."""
    parser = argparse.ArgumentParser(
        description="Fetch and update tomorrow's 12x48 GPV hourly schedule forecast.",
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
        "--no-save-raw",
        action="store_true",
        help="Disable saving gzipped raw HTML and revision logs under operational/.",
    )
    parser.add_argument(
        "--quiet-noop",
        action="store_true",
        help=(
            "Skip writing status/raw/telemetry files when a clean ok run has no data "
            "or state change."
        ),
    )
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    """Run GPV Tomorrow contour and print JSON summary to stdout."""
    args = build_parser().parse_args(argv)
    result = execute_gpv_from_paths(
        args.config,
        args.data_dir,
        slice_name="tomorrow",
        save_raw=not args.no_save_raw,
        quiet_noop=args.quiet_noop,
        run_id=os.environ.get("GITHUB_RUN_ID") or None,
        trigger=os.environ.get("GITHUB_EVENT_NAME") or None,
    )
    print(
        json.dumps(
            {
                "contour": result.contour,
                "target_date": result.target_date.isoformat(),
                "source_state": result.source_state,
                "status": result.status,
                "revision": result.revision,
                "data_changed": result.data_changed,
                "unparsed_notice": result.unparsed_notice,
                "raw_files": list(result.raw_files),
                "error": result.error,
            },
            ensure_ascii=False,
        )
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

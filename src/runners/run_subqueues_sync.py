"""Thin CLI runner for the subqueues directory contour (subqueues-sync)."""

from __future__ import annotations

import argparse
import json
import os
from collections.abc import Sequence
from pathlib import Path

from src.core.subqueues.pipeline import (
    SubqueuesSyncOutcome as SubqueuesSyncOutcome,
)
from src.core.subqueues.pipeline import (
    execute_subqueues_sync as execute_subqueues_sync,
)


def build_parser() -> argparse.ArgumentParser:
    """Create CLI argument parser for run_subqueues_sync."""
    parser = argparse.ArgumentParser(
        description="Synchronize the community address-to-subqueue directory from official XLSX.",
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
        help="Path to base reference JSON directory (default: data/reference).",
    )
    parser.add_argument(
        "--local-xlsx",
        type=Path,
        default=None,
        help="Optional local .xlsx path (bypasses network GET for offline runs or WAF fallback).",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Parse and validate guards without writing showcase, status, or rollover files.",
    )
    parser.add_argument(
        "--accept-mass-change",
        action="store_true",
        help="Override ratio/churn/vanished-street guards after manual verification.",
    )
    parser.add_argument(
        "--quiet-noop",
        action="store_true",
        help="Skip writing status/telemetry files when a clean ok run has no data or state change.",
    )
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    """Run subqueues-sync CLI and exit with 0, 10, 1, or 2."""
    args = build_parser().parse_args(argv)
    outcome = execute_subqueues_sync(
        args.config,
        args.data_dir,
        reference_dir=args.reference_dir,
        local_xlsx_path=args.local_xlsx,
        dry_run=args.dry_run,
        accept_mass_change=args.accept_mass_change,
        quiet_noop=args.quiet_noop,
        run_id=os.environ.get("GITHUB_RUN_ID") or None,
        trigger=os.environ.get("GITHUB_EVENT_NAME") or None,
    )
    print(json.dumps(outcome.to_summary_dict(), ensure_ascii=False))
    return outcome.exit_code


if __name__ == "__main__":
    raise SystemExit(main())

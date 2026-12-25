"""Thin CLI runner to rebuild the derived data/display/ channel on demand."""

from __future__ import annotations

import argparse
import json
from collections.abc import Sequence
from pathlib import Path

from src.core.clock import KYIV_TZ, SystemClock
from src.core.display import refresh_display_channel
from src.core.storage import refresh_manifest


def build_parser() -> argparse.ArgumentParser:
    """Create CLI argument parser for run_display."""
    parser = argparse.ArgumentParser(
        description="Rebuild derived display channel JSON files (today, tomorrow, summary).",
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
        default=None,
        help="Optional path to reference dictionaries directory (default: <data-dir>/reference).",
    )
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    """Rebuild display files, refresh manifest, and print JSON summary."""
    args = build_parser().parse_args(argv)
    now = SystemClock(KYIV_TZ).now()
    ref_dir = args.reference_dir
    if ref_dir is None:
        candidate = args.data_dir / "reference"
        ref_dir = candidate if candidate.is_dir() else Path("data/reference")
    changed = refresh_display_channel(
        args.data_dir,
        now,
        reference_dir=ref_dir,
    )
    refresh_manifest(args.data_dir, now)
    print(json.dumps({"changed": changed, "generated_at": now.isoformat(timespec="seconds")}))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

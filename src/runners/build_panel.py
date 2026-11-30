"""Thin CLI builder for GitHub Pages static monitoring panel."""

from __future__ import annotations

import argparse
import json
from collections.abc import Sequence
from pathlib import Path

from src.core.panel import execute_panel_build_from_paths


def build_parser() -> argparse.ArgumentParser:
    """Create CLI argument parser for build_panel."""
    parser = argparse.ArgumentParser(
        description="Render status/index.html and prepare GitHub Pages artifact directory.",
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
        "--output-dir",
        type=Path,
        default=Path("_site"),
        help="Destination directory for GitHub Pages artifact (default: _site).",
    )
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    """Build Pages artifact directory and print JSON summary to stdout."""
    args = build_parser().parse_args(argv)
    summary = execute_panel_build_from_paths(args.config, args.data_dir, args.output_dir)
    print(json.dumps(summary, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

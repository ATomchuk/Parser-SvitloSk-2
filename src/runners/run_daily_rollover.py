"""Thin CLI runner for the daily midnight rollover."""

from __future__ import annotations

import argparse
import json
import os
from collections.abc import Sequence
from datetime import date, datetime, time
from pathlib import Path
from zoneinfo import ZoneInfo

from src.core.clock import Clock, FixedClock, SystemClock
from src.core.config import load_config
from src.core.rollover import run_rollover


def build_parser() -> argparse.ArgumentParser:
    """Create argument parser for run_daily_rollover."""
    parser = argparse.ArgumentParser(
        description="Execute idempotent daily rollover and retention cleanup.",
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
        "--operational-dir",
        type=Path,
        default=None,
        help="Optional directory with operational/*.jsonl logs for retention pruning.",
    )
    parser.add_argument(
        "--date",
        type=str,
        default=None,
        help="Optional target date YYYY-MM-DD (defaults to today in Europe/Kyiv).",
    )
    parser.add_argument(
        "--quiet-noop",
        action="store_true",
        help="Skip rewriting status/rollover.json when rollover already completed for target_date.",
    )
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    """Run daily rollover and print JSON summary to stdout."""
    args = build_parser().parse_args(argv)
    config = load_config(args.config)
    tz = ZoneInfo(config.project.timezone)

    clock: Clock
    target_date: date | None = None
    if args.date is not None:
        target_date = date.fromisoformat(args.date)
        clock = FixedClock(datetime.combine(target_date, time(0, 3), tzinfo=tz), tz=tz)
    else:
        clock = SystemClock(tz=tz)

    result = run_rollover(
        args.data_dir,
        config,
        clock=clock,
        target_date=target_date,
        operational_dir=args.operational_dir,
        write_noop_status=not args.quiet_noop,
        run_id=os.environ.get("GITHUB_RUN_ID") or None,
        trigger=os.environ.get("GITHUB_EVENT_NAME") or None,
    )
    print(
        json.dumps(
            {
                "target_date": result.target_date.isoformat(),
                "rolled_over": result.rolled_over,
                "archived": list(result.archived),
                "advanced": list(result.advanced),
                "pruned": list(result.pruned),
            },
            ensure_ascii=False,
        )
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

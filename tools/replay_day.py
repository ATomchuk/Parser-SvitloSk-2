"""Deterministic GPV day replay utility from archived raw HTML captures."""

from __future__ import annotations

import argparse
import json
import sys
from collections.abc import Sequence
from datetime import date, datetime, time, timedelta
from pathlib import Path
from typing import Any, Literal
from zoneinfo import ZoneInfo

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from src.core.clock import ensure_aware  # noqa: E402
from src.core.config import AppConfig, load_config  # noqa: E402
from src.core.gpv.engine import collect_blocks_from_sources, replay_gpv_day  # noqa: E402
from src.core.gpv.grammar import ParsedGpvBlock  # noqa: E402
from src.core.storage import atomic_write_json, read_gzip_bytes  # noqa: E402


def _read_raw_html(path: Path) -> str | None:
    name_lower = path.name.lower()
    if name_lower.endswith(".html.gz"):
        raw_bytes = read_gzip_bytes(path)
        return None if raw_bytes is None else raw_bytes.decode("utf-8", errors="replace")
    if name_lower.endswith(".html") or name_lower.endswith(".htm"):
        return path.read_text(encoding="utf-8", errors="replace")
    return None


def replay_from_raw_dir(
    raw_dir: Path,
    *,
    config: AppConfig,
    target_date: date,
    slice_name: Literal["today", "tomorrow"],
    now: datetime | None = None,
    reference_date: date | None = None,
) -> dict[str, Any]:
    """Reconstruct a GPV slice deterministically from .html/.html.gz captures in raw_dir."""
    tz = ZoneInfo(config.project.timezone)
    eff_now = (
        ensure_aware(now, tz)
        if now is not None
        else datetime.combine(target_date, time(23, 59, 0), tzinfo=tz)
    )
    eff_ref_date = (
        reference_date
        if reference_date is not None
        else (target_date if slice_name == "today" else target_date - timedelta(days=1))
    )

    gpv_pages: list[str] = []
    news_pages: list[tuple[str, date | None, str | None]] = []

    if raw_dir.is_dir():
        for path in sorted(raw_dir.iterdir(), key=lambda p: p.name):
            if not path.is_file():
                continue
            html_text = _read_raw_html(path)
            if html_text is None:
                continue
            lower_name = path.name.lower()
            if "news_list" in lower_name:
                continue
            if "news_item" in lower_name or ("news" in lower_name and "gpv" not in lower_name):
                news_pages.append((html_text, None, None))
            else:
                gpv_pages.append(html_text)

    ordered_blocks: list[ParsedGpvBlock] = []
    seen_hashes: set[str] = set()
    all_unparsed: list[str] = []

    if not gpv_pages and news_pages:
        blocks, unparsed = collect_blocks_from_sources(
            None,
            news_pages,
            target_date=target_date,
            reference_date=eff_ref_date,
            selectors=config.selectors.gpv,
            news_selectors=config.selectors.news,
        )
        for block in blocks:
            if block.block_hash not in seen_hashes:
                seen_hashes.add(block.block_hash)
                ordered_blocks.append(block)
        all_unparsed.extend(unparsed)
    else:
        for idx, gpv_html in enumerate(gpv_pages):
            batch_news = news_pages if idx == 0 else []
            blocks, unparsed = collect_blocks_from_sources(
                gpv_html,
                batch_news,
                target_date=target_date,
                reference_date=eff_ref_date,
                selectors=config.selectors.gpv,
                news_selectors=config.selectors.news,
            )
            for block in blocks:
                if block.block_hash not in seen_hashes:
                    seen_hashes.add(block.block_hash)
                    ordered_blocks.append(block)
            all_unparsed.extend(unparsed)

    replayed = replay_gpv_day(
        ordered_blocks,
        slice_name=slice_name,
        target_date=target_date,
        now=eff_now,
        source_url=config.sources.gpv_page,
        schema_version=config.project.schema_version,
        tz=tz,
    )
    if all_unparsed and "unparsed_notice" not in replayed:
        dedup_notices = list(dict.fromkeys(all_unparsed))
        replayed["unparsed_notice"] = "; ".join(dedup_notices)
    return replayed


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Replay a GPV day slice from archived raw HTML captures."
    )
    parser.add_argument(
        "--config",
        type=Path,
        default=Path("config.yaml"),
        help="Path to config.yaml (default: config.yaml).",
    )
    parser.add_argument(
        "--raw-dir",
        type=Path,
        required=True,
        help="Directory containing .html or .html.gz raw captures.",
    )
    parser.add_argument(
        "--date",
        type=date.fromisoformat,
        required=True,
        help="Target calendar date (YYYY-MM-DD).",
    )
    parser.add_argument(
        "--slice",
        dest="slice_name",
        choices=["today", "tomorrow"],
        default="today",
        help="Target GPV slice name (default: today).",
    )
    parser.add_argument(
        "--output",
        type=Path,
        default=None,
        help="Optional JSON output file path.",
    )
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    """CLI entry point for GPV raw capture replay."""
    args = _build_parser().parse_args(list(argv) if argv is not None else None)
    config = load_config(args.config)
    payload = replay_from_raw_dir(
        args.raw_dir,
        config=config,
        target_date=args.date,
        slice_name=args.slice_name,
    )
    if args.output is not None:
        atomic_write_json(args.output, payload)
    else:
        print(json.dumps(payload, indent=2, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

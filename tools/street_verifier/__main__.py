"""CLI entrypoint for offline street verification (`python -m tools.street_verifier`)."""

from __future__ import annotations

import argparse
from pathlib import Path

from tools.street_verifier.adapters.kadastrovakarta import parse_kadastrovakarta_html
from tools.street_verifier.adapters.postcode_in_ua import parse_postcode_in_ua_html
from tools.street_verifier.fetcher import PoliteFetcher
from tools.street_verifier.mapping import (
    DEFAULT_MAP_PATH,
    DEFAULT_OVERLAY_PATH,
    DEFAULT_PROFILE_PATH,
    load_sources_map,
    validate_sources_map,
)
from tools.street_verifier.matcher import (
    XlsxStreetInfo,
    evaluate_settlement,
    extract_xlsx_streets,
    load_address_normalizer,
)
from tools.street_verifier.models import (
    AdapterParseResult,
    SettlementReport,
    SettlementSourceConfig,
)
from tools.street_verifier.reporter import write_verification_artifacts

ROOT = Path(__file__).resolve().parent.parent.parent
DEFAULT_RULES_PATH = ROOT / "data" / "reference" / "address-rules.json"
DEFAULT_EXCLUSIONS_PATH = ROOT / "data" / "reference" / "exclusions.json"
DEFAULT_OUTPUT_DIR = ROOT / "tmp" / "street_verify"
DEFAULT_XLSX_DIR = ROOT / "tmp" / "subqueues_audit"


def _find_default_xlsx(xlsx_dir: Path = DEFAULT_XLSX_DIR) -> Path | None:
    if not xlsx_dir.is_dir():
        return None
    candidates = sorted(xlsx_dir.glob("*.xlsx"), key=lambda p: p.stat().st_mtime, reverse=True)
    return candidates[0] if candidates else None


def run_verification(
    *,
    settlement_ids: list[str] | None = None,
    only_ambiguous: bool = False,
    run_all: bool = False,
    offline: bool = False,
    refresh: bool = False,
    max_requests: int = 150,
    map_path: Path = DEFAULT_MAP_PATH,
    profile_path: Path = DEFAULT_PROFILE_PATH,
    address_rules_path: Path = DEFAULT_RULES_PATH,
    exclusions_path: Path = DEFAULT_EXCLUSIONS_PATH,
    xlsx_path: Path | None = None,
    output_dir: Path = DEFAULT_OUTPUT_DIR,
) -> list[SettlementReport]:
    """Run fetch -> parse -> normalize -> match -> verdict -> report pipeline."""
    entries = load_sources_map(map_path)
    errors = validate_sources_map(
        entries, profile_path=profile_path, overlay_path=DEFAULT_OVERLAY_PATH
    )
    if errors:
        raise ValueError("Invalid sources-map.yaml: " + "; ".join(errors))

    selected: list[SettlementSourceConfig]
    if settlement_ids:
        wanted = set(settlement_ids)
        selected = [e for e in entries if e.settlement_id in wanted]
        missing = sorted(wanted - {e.settlement_id for e in selected})
        if missing:
            raise ValueError(f"Unknown settlement_id(s): {missing}")
    elif only_ambiguous:
        selected = [e for e in entries if e.ambiguous_in_rem]
    elif run_all:
        selected = list(entries)
    else:
        selected = [e for e in entries if e.ambiguous_in_rem]

    community_index, normalizer = load_address_normalizer(
        profile_path=profile_path,
        address_rules_path=address_rules_path,
        exclusions_path=exclusions_path,
    )

    resolved_xlsx = xlsx_path if xlsx_path is not None else _find_default_xlsx()
    xlsx_grouped: dict[str, dict[str, XlsxStreetInfo]] = {}
    if resolved_xlsx is not None and resolved_xlsx.is_file():
        xlsx_grouped = extract_xlsx_streets(resolved_xlsx, normalizer)

    fetcher = PoliteFetcher(
        output_dir / "cache",
        offline=offline,
        refresh=refresh,
        max_requests=max_requests,
    )

    reports: list[SettlementReport] = []
    for cfg in selected:
        settlement_rec = community_index.settlement_by_id[cfg.settlement_id]

        k_res: AdapterParseResult | None = None
        if cfg.kadastrovakarta is not None:
            k_fetch = fetcher.fetch("kadastrovakarta", cfg.settlement_id, cfg.kadastrovakarta.url)
            k_res = parse_kadastrovakarta_html(k_fetch, cfg.kadastrovakarta)

        p_res: AdapterParseResult | None = None
        if cfg.postcode_in_ua is not None:
            p_fetch = fetcher.fetch("postcode_in_ua", cfg.settlement_id, cfg.postcode_in_ua.url)
            p_res = parse_postcode_in_ua_html(p_fetch, cfg.postcode_in_ua)

        rep = evaluate_settlement(
            settlement=settlement_rec,
            config=cfg,
            kadastrovakarta_res=k_res,
            postcode_res=p_res,
            xlsx_streets=xlsx_grouped.get(cfg.settlement_id),
        )
        reports.append(rep)

    write_verification_artifacts(output_dir, reports, xlsx_path=resolved_xlsx)
    return reports


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="python -m tools.street_verifier",
        description=(
            "Offline street verification across all 67 settlements of Starokostiantyniv UTC."
        ),
    )
    parser.add_argument(
        "--settlement",
        action="append",
        dest="settlements",
        help="Target settlement KATOTTG ID (repeatable).",
    )
    parser.add_argument(
        "--only-ambiguous",
        action="store_true",
        help="Verify only the 4 ambiguous_in_rem homonym settlements.",
    )
    parser.add_argument(
        "--all",
        action="store_true",
        help="Verify all 67 settlements in sources-map.yaml.",
    )
    parser.add_argument(
        "--offline",
        action="store_true",
        help="Use cached HTML files only (no HTTP requests).",
    )
    parser.add_argument(
        "--refresh",
        action="store_true",
        help="Re-fetch cached HTML pages from remote sources.",
    )
    parser.add_argument(
        "--max-requests",
        type=int,
        default=150,
        help="Maximum live HTTP requests per invocation (default: 150).",
    )
    parser.add_argument(
        "--xlsx",
        type=Path,
        default=None,
        help="Path to REM XLSX file (defaults to newest in tmp/subqueues_audit/).",
    )
    parser.add_argument(
        "--output-dir",
        type=Path,
        default=DEFAULT_OUTPUT_DIR,
        help="Output directory for cache and reports (default: tmp/street_verify).",
    )
    parser.add_argument(
        "--validate-map",
        action="store_true",
        help="Validate tools/street_verifier/sources-map.yaml and exit.",
    )
    args = parser.parse_args(argv)

    if args.validate_map:
        entries = load_sources_map(DEFAULT_MAP_PATH)
        errors = validate_sources_map(entries)
        if errors:
            for err in errors:
                print(f"ERROR: {err}")
            return 1
        print(f"OK: {len(entries)}/67 settlements validated in {DEFAULT_MAP_PATH}")
        return 0

    reports = run_verification(
        settlement_ids=args.settlements,
        only_ambiguous=args.only_ambiguous,
        run_all=args.all,
        offline=args.offline,
        refresh=args.refresh,
        max_requests=args.max_requests,
        xlsx_path=args.xlsx,
        output_dir=args.output_dir,
    )
    print(f"Verified {len(reports)} settlement(s). Reports written to {args.output_dir}")
    for rep in reports:
        print(
            f"  {rep.display_name} ({rep.settlement_id}): "
            f"confirmed={rep.summary['confirmed']} single={rep.summary['single_source']} "
            f"xlsx_only={rep.summary['xlsx_only']} profile_only={rep.summary['profile_only']} "
            f"states={rep.source_states}"
        )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

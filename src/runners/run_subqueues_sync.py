"""CLI runner for the subqueues directory contour (subqueues-sync)."""

from __future__ import annotations

import argparse
import hashlib
import json
import os
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import date, datetime
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

from src.core.clock import Clock, SystemClock, ensure_aware
from src.core.config import AppConfig, load_config
from src.core.guards import evaluate_subqueue_guards
from src.core.http import HttpClient, SourceState
from src.core.rollover import ensure_rollover
from src.core.status import StatusLevel, update_contour_status
from src.core.subqueues import (
    StreetIdCollisionError,
    SubqueuesOverlay,
    XlsxEmptyError,
    XlsxLayoutError,
    bootstrap_state_from_registry,
    build_subqueues_sync,
    extract_reference_version,
    fetch_subqueues_xlsx,
    parse_xlsx_bytes,
    write_subqueues_outputs,
)


@dataclass(frozen=True, slots=True)
class SubqueuesSyncOutcome:
    """Structured execution outcome matching docs/17 exit codes (0, 10, 1, 2)."""

    exit_code: int
    contour: str
    status: StatusLevel
    source_state: SourceState
    data_changed: bool
    reference_version: str | None
    age_days: int | None
    xlsx_sha256: str | None
    addresses_total: int | None
    streets_total: int | None
    new_streets_count: int
    ambiguous_deferred_count: int
    guard_failed: bool
    failed_guards: tuple[str, ...]
    bootstrapped_state: bool = False
    error: str | None = None

    def to_summary_dict(self) -> dict[str, Any]:
        return {
            "contour": self.contour,
            "exit_code": self.exit_code,
            "status": self.status,
            "source_state": self.source_state,
            "data_changed": self.data_changed,
            "reference_version": self.reference_version,
            "age_days": self.age_days,
            "xlsx_sha256": self.xlsx_sha256,
            "addresses_total": self.addresses_total,
            "streets_total": self.streets_total,
            "new_streets_count": self.new_streets_count,
            "ambiguous_deferred_count": self.ambiguous_deferred_count,
            "guard_failed": self.guard_failed,
            "failed_guards": list(self.failed_guards),
            "bootstrapped_state": self.bootstrapped_state,
            "error": self.error,
        }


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


def _showcases_exist(data_dir: Path) -> bool:
    return all(
        (data_dir / "subqueues" / name).is_file()
        for name in ("tree.json", "registry.json", "changes.json")
    )


def _read_mapping_safe(path: Path) -> tuple[Mapping[str, Any] | None, bool]:
    if not path.is_file():
        return None, False
    try:
        loaded = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return None, True
    if not isinstance(loaded, Mapping):
        return None, True
    return loaded, False


def _is_valid_state_mapping(obj: Mapping[str, Any] | None) -> bool:
    if not isinstance(obj, Mapping):
        return False
    return isinstance(obj.get("street_registry"), Mapping) and isinstance(
        obj.get("missing_houses"), Mapping
    )


def _compute_age_days(ref_iso: str | None, today: date) -> int | None:
    if not ref_iso:
        return None
    try:
        ref_d = date.fromisoformat(ref_iso)
    except ValueError:
        return None
    return max(0, (today - ref_d).days)


def _persist_status(
    data_dir: Path,
    *,
    config: AppConfig,
    status_val: StatusLevel,
    source_state: SourceState,
    now: datetime,
    data_changed: bool,
    error: str | None,
    details: dict[str, Any],
    dry_run: bool,
    quiet_noop: bool = False,
    run_id: str | None = None,
    trigger: str | None = None,
) -> None:
    if dry_run:
        return
    update_contour_status(
        data_dir,
        "subqueues-sync",
        schema_version=config.project.schema_version,
        status=status_val,
        source_state=source_state,
        checked_at=now,
        data_changed=data_changed,
        error=error,
        details=details,
        record_telemetry=True,
        skip_write_if_unchanged=quiet_noop,
        run_id=run_id,
        trigger=trigger,
    )


def execute_subqueues_sync(
    config_path: Path,
    data_dir: Path,
    *,
    reference_dir: Path = Path("data/reference"),
    local_xlsx_path: Path | None = None,
    dry_run: bool = False,
    accept_mass_change: bool = False,
    quiet_noop: bool = False,
    run_id: str | None = None,
    trigger: str | None = None,
    clock: Clock | None = None,
    http_client: HttpClient | None = None,
) -> SubqueuesSyncOutcome:
    """Execute one subqueues-sync pipeline run and return structured outcome."""
    config = load_config(config_path)
    tz = ZoneInfo(config.project.timezone)
    active_clock = clock or SystemClock(tz=tz)
    now = ensure_aware(active_clock.now(), tz)
    today = now.date()

    if not dry_run:
        ensure_rollover(data_dir, config, clock=active_clock)

    overlay_dir = Path(config.subqueues.overlay_dir)
    overlay = SubqueuesOverlay.from_directories(reference_dir, overlay_dir)

    prev_registry, registry_corrupt = _read_mapping_safe(data_dir / "subqueues" / "registry.json")
    prev_state, state_corrupt = _read_mapping_safe(data_dir / "subqueues" / "state.json")
    prev_changes, _ = _read_mapping_safe(data_dir / "subqueues" / "changes.json")
    prev_excluded, _ = _read_mapping_safe(data_dir / "status" / "subqueues-excluded.json")

    bootstrapped_state = False
    if state_corrupt or (prev_state is not None and not _is_valid_state_mapping(prev_state)):
        if (
            not registry_corrupt
            and isinstance(prev_registry, Mapping)
            and isinstance(prev_registry.get("items"), list)
        ):
            prev_state = bootstrap_state_from_registry(
                prev_registry,
                now=now,
                schema_version=config.project.schema_version,
            )
            bootstrapped_state = True
        else:
            err = "Corrupt data/subqueues/state.json could not be recovered from registry.json"
            _persist_status(
                data_dir,
                config=config,
                status_val="error",
                source_state="ok",
                now=now,
                data_changed=False,
                error=err,
                details={
                    "reference_version": None,
                    "age_days": None,
                    "xlsx_sha256": None,
                    "addresses_total": None,
                    "streets_total": None,
                    "new_streets_count": 0,
                    "ambiguous_deferred_count": 0,
                    "guard_failed": False,
                    "failed_guards": [],
                    "guards_summary": {},
                },
                dry_run=dry_run,
                run_id=run_id,
                trigger=trigger,
            )
            return SubqueuesSyncOutcome(
                exit_code=2,
                contour="subqueues-sync",
                status="error",
                source_state="ok",
                data_changed=False,
                reference_version=None,
                age_days=None,
                xlsx_sha256=None,
                addresses_total=None,
                streets_total=None,
                new_streets_count=0,
                ambiguous_deferred_count=0,
                guard_failed=False,
                failed_guards=(),
                error=err,
            )

    prev_ref = (
        str(prev_state.get("last_reference_version"))
        if isinstance(prev_state, Mapping)
        and isinstance(prev_state.get("last_reference_version"), str)
        else (
            str(prev_registry.get("reference_version"))
            if isinstance(prev_registry, Mapping)
            and isinstance(prev_registry.get("reference_version"), str)
            else None
        )
    )
    prev_sha = (
        str(prev_state.get("last_xlsx_sha256"))
        if isinstance(prev_state, Mapping) and isinstance(prev_state.get("last_xlsx_sha256"), str)
        else None
    )
    prev_addr_count = (
        len(prev_registry["items"])
        if isinstance(prev_registry, Mapping) and isinstance(prev_registry.get("items"), list)
        else None
    )
    prev_streets_count = (
        len({str(it.get("street_id", "")) for it in prev_registry["items"]})
        if isinstance(prev_registry, Mapping) and isinstance(prev_registry.get("items"), list)
        else None
    )

    def _unchanged_outcome(
        *,
        etag_sha: str | None = prev_sha,
        ref_ver: str | None = prev_ref,
    ) -> SubqueuesSyncOutcome:
        age = _compute_age_days(ref_ver, today)
        details: dict[str, Any] = {
            "reference_version": ref_ver,
            "age_days": age,
            "xlsx_sha256": etag_sha,
            "addresses_total": prev_addr_count,
            "streets_total": prev_streets_count,
            "new_streets_count": 0,
            "ambiguous_deferred_count": 0,
            "guard_failed": False,
            "failed_guards": [],
            "guards_summary": {},
        }
        _persist_status(
            data_dir,
            config=config,
            status_val="ok",
            source_state="ok",
            now=now,
            data_changed=False,
            error=None,
            details=details,
            dry_run=dry_run,
            quiet_noop=quiet_noop,
            run_id=run_id,
            trigger=trigger,
        )
        return SubqueuesSyncOutcome(
            exit_code=10,
            contour="subqueues-sync",
            status="ok",
            source_state="ok",
            data_changed=False,
            reference_version=ref_ver,
            age_days=age,
            xlsx_sha256=etag_sha,
            addresses_total=prev_addr_count,
            streets_total=prev_streets_count,
            new_streets_count=0,
            ambiguous_deferred_count=0,
            guard_failed=False,
            failed_guards=(),
            bootstrapped_state=bootstrapped_state,
        )

    def _source_failure_outcome(
        source_state: SourceState,
        error: str,
        *,
        xlsx_sha256: str | None = None,
        maintenance_message: str | None = None,
    ) -> SubqueuesSyncOutcome:
        status_level: StatusLevel = (
            "degraded" if source_state in {"http_error", "maintenance"} else "error"
        )
        age = _compute_age_days(prev_ref, today)
        details: dict[str, Any] = {
            "reference_version": prev_ref,
            "age_days": age,
            "xlsx_sha256": xlsx_sha256 or prev_sha,
            "addresses_total": prev_addr_count,
            "streets_total": prev_streets_count,
            "new_streets_count": 0,
            "ambiguous_deferred_count": 0,
            "guard_failed": False,
            "failed_guards": [],
            "guards_summary": {},
        }
        if maintenance_message:
            details["maintenance_message"] = maintenance_message
        _persist_status(
            data_dir,
            config=config,
            status_val=status_level,
            source_state=source_state,
            now=now,
            data_changed=False,
            error=error,
            details=details,
            dry_run=dry_run,
            run_id=run_id,
            trigger=trigger,
        )
        return SubqueuesSyncOutcome(
            exit_code=11 if source_state == "maintenance" else 1,
            contour="subqueues-sync",
            status=status_level,
            source_state=source_state,
            data_changed=False,
            reference_version=prev_ref,
            age_days=age,
            xlsx_sha256=xlsx_sha256,
            addresses_total=prev_addr_count,
            streets_total=prev_streets_count,
            new_streets_count=0,
            ambiguous_deferred_count=0,
            guard_failed=False,
            failed_guards=(),
            bootstrapped_state=bootstrapped_state,
            error=error,
        )

    showcases_ok = _showcases_exist(data_dir)
    prev_rules_sha = (
        str(prev_state.get("rules_sha256"))
        if isinstance(prev_state, Mapping) and isinstance(prev_state.get("rules_sha256"), str)
        else None
    )
    rules_unchanged = prev_rules_sha == overlay.rules_sha256

    xlsx_bytes: bytes
    xlsx_url: str
    filename: str
    ref_version: date
    next_etag: str | None = None
    next_last_modified: str | None = None

    if local_xlsx_path is not None:
        if not local_xlsx_path.is_file():
            return _source_failure_outcome(
                "layout_changed", f"Local XLSX file not found: {local_xlsx_path}"
            )
        file_size = local_xlsx_path.stat().st_size
        if file_size > config.subqueues.max_compressed_bytes:
            return _source_failure_outcome(
                "layout_changed",
                f"Local XLSX exceeds max_compressed_bytes ({file_size})",
            )
        xlsx_bytes = local_xlsx_path.read_bytes()
        filename = local_xlsx_path.name
        ref_version = extract_reference_version(filename, fallback_date=today)
        xlsx_url = f"local://{filename}"
        next_etag = (
            str(prev_state.get("etag"))
            if isinstance(prev_state, Mapping) and isinstance(prev_state.get("etag"), str)
            else None
        )
        next_last_modified = (
            str(prev_state.get("last_modified"))
            if isinstance(prev_state, Mapping) and isinstance(prev_state.get("last_modified"), str)
            else None
        )
    else:
        client = http_client or HttpClient(config.http, clock=active_clock)
        send_cache_headers = showcases_ok and rules_unchanged and not bootstrapped_state
        cond_etag = (
            str(prev_state.get("etag"))
            if send_cache_headers
            and isinstance(prev_state, Mapping)
            and isinstance(prev_state.get("etag"), str)
            else None
        )
        cond_lm = (
            str(prev_state.get("last_modified"))
            if send_cache_headers
            and isinstance(prev_state, Mapping)
            and isinstance(prev_state.get("last_modified"), str)
            else None
        )
        fetch_res = fetch_subqueues_xlsx(
            client,
            config=config,
            now=now,
            prev_etag=cond_etag,
            prev_last_modified=cond_lm,
        )
        if fetch_res.source_state != "ok":
            return _source_failure_outcome(
                fetch_res.source_state,
                fetch_res.error or f"Subqueues fetch failed ({fetch_res.source_state})",
                maintenance_message=fetch_res.maintenance_message,
            )
        if fetch_res.not_modified:
            return _unchanged_outcome(
                ref_ver=(
                    fetch_res.reference_version.isoformat()
                    if fetch_res.reference_version
                    else prev_ref
                )
            )
        if fetch_res.xlsx_bytes is None:
            return _source_failure_outcome(
                "layout_changed", "HTTP OK response did not include XLSX bytes"
            )
        xlsx_bytes = fetch_res.xlsx_bytes
        xlsx_url = fetch_res.xlsx_url or config.sources.gpv_page
        filename = fetch_res.filename or "subqueues.xlsx"
        ref_version = fetch_res.reference_version or today
        next_etag = fetch_res.etag
        next_last_modified = fetch_res.last_modified

    xlsx_sha256 = hashlib.sha256(xlsx_bytes).hexdigest()

    if showcases_ok and prev_sha == xlsx_sha256 and rules_unchanged and not bootstrapped_state:
        return _unchanged_outcome(etag_sha=xlsx_sha256, ref_ver=prev_ref or ref_version.isoformat())

    try:
        doc = parse_xlsx_bytes(
            xlsx_bytes,
            max_compressed_bytes=config.subqueues.max_compressed_bytes,
            max_uncompressed_bytes=config.subqueues.max_uncompressed_bytes,
            max_zip_entries=config.subqueues.max_zip_entries,
        )
    except XlsxEmptyError as exc:
        return _source_failure_outcome("empty", str(exc), xlsx_sha256=xlsx_sha256)
    except XlsxLayoutError as exc:
        return _source_failure_outcome("layout_changed", str(exc), xlsx_sha256=xlsx_sha256)

    try:
        build = build_subqueues_sync(
            doc,
            overlay=overlay,
            xlsx_sha256=xlsx_sha256,
            source_url=xlsx_url,
            filename=filename,
            reference_version=ref_version,
            now=now,
            etag=next_etag,
            last_modified=next_last_modified,
            prev_state=prev_state,
            prev_registry=prev_registry,
            prev_changes=prev_changes,
            prev_excluded=prev_excluded,
            schema_version=config.project.schema_version,
            changes_window_days=config.retention.subqueues_changes_days,
        )
    except StreetIdCollisionError as exc:
        age = _compute_age_days(ref_version.isoformat(), today)
        details: dict[str, Any] = {
            "reference_version": ref_version.isoformat(),
            "age_days": age,
            "xlsx_sha256": xlsx_sha256,
            "addresses_total": prev_addr_count,
            "streets_total": prev_streets_count,
            "new_streets_count": 0,
            "ambiguous_deferred_count": 0,
            "guard_failed": True,
            "failed_guards": ["street_id_collision"],
            "guards_summary": {},
        }
        _persist_status(
            data_dir,
            config=config,
            status_val="error",
            source_state="ok",
            now=now,
            data_changed=False,
            error=str(exc),
            details=details,
            dry_run=dry_run,
            run_id=run_id,
            trigger=trigger,
        )
        return SubqueuesSyncOutcome(
            exit_code=2,
            contour="subqueues-sync",
            status="error",
            source_state="ok",
            data_changed=False,
            reference_version=ref_version.isoformat(),
            age_days=age,
            xlsx_sha256=xlsx_sha256,
            addresses_total=prev_addr_count,
            streets_total=prev_streets_count,
            new_streets_count=0,
            ambiguous_deferred_count=0,
            guard_failed=True,
            failed_guards=("street_id_collision",),
            bootstrapped_state=bootstrapped_state,
            error=str(exc),
        )

    expected_settlements = {
        sid: rec.display_name for sid, rec in overlay.community_index.settlement_by_id.items()
    }
    report = evaluate_subqueue_guards(
        items=build.registry_payload["items"],
        expected_settlements=expected_settlements,
        present_settlement_ids=build.present_settlement_ids,
        raw_settlements_seen=build.raw_settlements_seen,
        current_addresses_count=build.addresses_total,
        current_streets_count=build.streets_total,
        prev_addresses_count=build.prev_addresses_total,
        prev_streets_count=build.prev_streets_total,
        vanished_streets_count=build.vanished_streets_count,
        churn_events_count=build.churn_events_count,
        review_house_tokens_count=build.review_house_tokens_count,
        total_house_tokens_count=build.total_house_tokens_count,
        guards_config=config.subqueues.guards,
        accept_mass_change=accept_mass_change,
    )

    ref_iso = ref_version.isoformat()
    age_days = _compute_age_days(ref_iso, today)
    if not report.passed:
        err = (
            f"Subqueues guards failed: {', '.join(report.failed_guards)}. "
            "Verify source diff or re-run with --accept-mass-change if legitimate."
        )
        details = {
            "reference_version": ref_iso,
            "age_days": age_days,
            "xlsx_sha256": xlsx_sha256,
            "addresses_total": build.addresses_total,
            "streets_total": build.streets_total,
            "new_streets_count": build.new_streets_count,
            "ambiguous_deferred_count": build.ambiguous_deferred_count,
            "guard_failed": True,
            "failed_guards": list(report.failed_guards),
            "guards_summary": report.summary,
        }
        _persist_status(
            data_dir,
            config=config,
            status_val="error",
            source_state="ok",
            now=now,
            data_changed=False,
            error=err,
            details=details,
            dry_run=dry_run,
            run_id=run_id,
            trigger=trigger,
        )
        return SubqueuesSyncOutcome(
            exit_code=2,
            contour="subqueues-sync",
            status="error",
            source_state="ok",
            data_changed=False,
            reference_version=ref_iso,
            age_days=age_days,
            xlsx_sha256=xlsx_sha256,
            addresses_total=build.addresses_total,
            streets_total=build.streets_total,
            new_streets_count=build.new_streets_count,
            ambiguous_deferred_count=build.ambiguous_deferred_count,
            guard_failed=True,
            failed_guards=report.failed_guards,
            bootstrapped_state=bootstrapped_state,
            error=err,
        )

    data_changed = False
    if not dry_run:
        write_res = write_subqueues_outputs(data_dir, build, now=now)
        data_changed = write_res.any_showcase_changed

    details = {
        "reference_version": ref_iso,
        "age_days": age_days,
        "xlsx_sha256": xlsx_sha256,
        "addresses_total": build.addresses_total,
        "streets_total": build.streets_total,
        "new_streets_count": build.new_streets_count,
        "ambiguous_deferred_count": build.ambiguous_deferred_count,
        "guard_failed": False,
        "failed_guards": [],
        "guards_summary": report.summary,
    }
    _persist_status(
        data_dir,
        config=config,
        status_val="ok",
        source_state="ok",
        now=now,
        data_changed=data_changed,
        error=None,
        details=details,
        dry_run=dry_run,
        quiet_noop=quiet_noop,
        run_id=run_id,
        trigger=trigger,
    )

    return SubqueuesSyncOutcome(
        exit_code=0,
        contour="subqueues-sync",
        status="ok",
        source_state="ok",
        data_changed=data_changed,
        reference_version=ref_iso,
        age_days=age_days,
        xlsx_sha256=xlsx_sha256,
        addresses_total=build.addresses_total,
        streets_total=build.streets_total,
        new_streets_count=build.new_streets_count,
        ambiguous_deferred_count=build.ambiguous_deferred_count,
        guard_failed=False,
        failed_guards=(),
        bootstrapped_state=bootstrapped_state,
    )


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

"""Offline analyzer for source publication timing and cron schedule optimization."""

from __future__ import annotations

import argparse
import json
import re
import statistics
import sys
from collections import defaultdict
from collections.abc import Mapping, Sequence
from dataclasses import asdict, dataclass, field
from datetime import date, datetime
from pathlib import Path
from typing import Any

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from src.core.clock import KYIV_TZ  # noqa: E402
from src.core.storage import read_json  # noqa: E402

_CONTOUR_ORDER: tuple[str, ...] = (
    "emergency",
    "planned",
    "gpv-today",
    "gpv-tomorrow",
    "rollover",
)
_INTERNAL_CONTOURS: frozenset[str] = frozenset({"", "rollover", "stats"})
_ERROR_SOURCE_STATES: frozenset[str] = frozenset({"http_error", "blocked", "layout_changed"})
_SOURCE_STAMP_RE = re.compile(r"\((?:оновлено[^)]*?|\s*з\s*)(\d{2}:\d{2})[^)]*\)", re.IGNORECASE)
_CREATED_FORMATS: tuple[str, ...] = ("%d.%m.%Y %H:%M", "%d.%m.%Y %H:%M:%S")


@dataclass(frozen=True, slots=True)
class HourlyTelemetryStat:
    """Aggregated telemetry statistics for a single hour (0..23) of one contour."""

    hour: int
    total_runs: int
    changed_runs: int
    error_runs: int
    useful_pct: float
    attention_runs: int = 0


@dataclass(frozen=True, slots=True)
class ContourTelemetrySummary:
    """Per-contour summary across all telemetry files."""

    contour: str
    total_runs: int
    changed_runs: int
    error_runs: int
    useful_pct: float
    hourly: tuple[HourlyTelemetryStat, ...]
    attention_runs: int = 0


@dataclass(frozen=True, slots=True)
class CollisionBucket:
    """Pair of distinct contours whose runs frequently overlap within <= 120 seconds."""

    contour_a: str
    contour_b: str
    occurrences: int
    sample_hhmm: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class OutageActivitySummary:
    """Observed source creation, detection lag, and hourly activity for an outage dataset."""

    dataset: str
    events_analyzed: int
    events_with_lag: int
    median_lag_minutes: float | None
    max_lag_minutes: float | None
    active_hours: dict[int, int]


@dataclass(frozen=True, slots=True)
class GpvTimingSummary:
    """Observed D-1 arrival times and intraday update hours for GPV schedules."""

    days_analyzed: int
    revisions_analyzed: int
    earliest_tomorrow_hhmm: str | None
    median_tomorrow_hhmm: str | None
    latest_tomorrow_hhmm: str | None
    intraday_update_hours: dict[int, int]
    source_stamp_hours: dict[int, int]


@dataclass(frozen=True, slots=True)
class ScheduleReport:
    """Complete empirical schedule optimization report for a data directory."""

    telemetry_days: int
    telemetry_records: int
    contours: tuple[ContourTelemetrySummary, ...]
    collisions: tuple[CollisionBucket, ...]
    outages: tuple[OutageActivitySummary, ...]
    gpv: GpvTimingSummary
    recommendations: tuple[str, ...]
    triggers: dict[str, int] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        """Serialize report cleanly into a JSON-compatible dictionary."""
        return asdict(self)


def _parse_iso_kyiv(raw: Any) -> datetime | None:
    if not isinstance(raw, str) or not raw.strip():
        return None
    try:
        parsed = datetime.fromisoformat(raw.strip())
    except ValueError:
        return None
    if parsed.tzinfo is None:
        return parsed.replace(tzinfo=KYIV_TZ)
    return parsed.astimezone(KYIV_TZ)


def _parse_created_source(raw: Any) -> datetime | None:
    if not isinstance(raw, str):
        return None
    cleaned = " ".join(raw.split())
    if not cleaned:
        return None
    for fmt in _CREATED_FORMATS:
        try:
            return datetime.strptime(cleaned, fmt).replace(tzinfo=KYIV_TZ)
        except ValueError:
            continue
    return None


def _minutes_to_hhmm(minutes: float) -> str:
    rounded = int(round(minutes)) % (24 * 60)
    return f"{rounded // 60:02d}:{rounded % 60:02d}"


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
            dt = _parse_iso_kyiv(obj.get("at"))
            if dt is not None:
                rows.append((dt, obj))
    rows.sort(key=lambda item: item[0])
    return len(days), rows


def _summarize_telemetry(
    rows: Sequence[tuple[datetime, dict[str, Any]]],
) -> tuple[tuple[ContourTelemetrySummary, ...], tuple[CollisionBucket, ...], dict[str, int]]:
    by_contour_hour: dict[str, dict[int, list[int]]] = defaultdict(
        lambda: defaultdict(lambda: [0, 0, 0, 0])
    )
    by_contour_totals: dict[str, list[int]] = defaultdict(lambda: [0, 0, 0, 0])
    trigger_counts: dict[str, int] = defaultdict(int)

    for dt, obj in rows:
        raw_trigger = obj.get("trigger")
        if isinstance(raw_trigger, str) and raw_trigger.strip():
            trigger_counts[raw_trigger.strip()] += 1
        contour = str(obj.get("contour") or "")
        if not contour:
            continue
        changed = 1 if obj.get("data_changed") else 0
        is_att = 1 if obj.get("status") == "attention" else 0
        is_err = (
            1
            if (
                obj.get("status") in {"error", "degraded"}
                or obj.get("source_state") in _ERROR_SOURCE_STATES
            )
            else 0
        )
        tot = by_contour_totals[contour]
        tot[0] += 1
        tot[1] += changed
        tot[2] += is_err
        tot[3] += is_att
        h_stat = by_contour_hour[contour][dt.hour]
        h_stat[0] += 1
        h_stat[1] += changed
        h_stat[2] += is_err
        h_stat[3] += is_att

    contours: list[ContourTelemetrySummary] = []
    ordered_names = [c for c in _CONTOUR_ORDER if c in by_contour_totals]
    ordered_names.extend(sorted(c for c in by_contour_totals if c not in _CONTOUR_ORDER))
    for contour in ordered_names:
        total, changed, errors, attentions = by_contour_totals[contour]
        useful = round(100.0 * changed / total, 1) if total > 0 else 0.0
        hourly_list: list[HourlyTelemetryStat] = []
        for hour in sorted(by_contour_hour[contour]):
            h_tot, h_chg, h_err, h_att = by_contour_hour[contour][hour]
            h_pct = round(100.0 * h_chg / h_tot, 1) if h_tot > 0 else 0.0
            hourly_list.append(
                HourlyTelemetryStat(
                    hour=hour,
                    total_runs=h_tot,
                    changed_runs=h_chg,
                    error_runs=h_err,
                    useful_pct=h_pct,
                    attention_runs=h_att,
                )
            )
        contours.append(
            ContourTelemetrySummary(
                contour=contour,
                total_runs=total,
                changed_runs=changed,
                error_runs=errors,
                useful_pct=useful,
                hourly=tuple(hourly_list),
                attention_runs=attentions,
            )
        )

    pair_hits: dict[tuple[str, str], list[str]] = defaultdict(list)
    polling_rows = [
        (dt, str(obj.get("contour") or ""), str(obj.get("run_id") or ""))
        for dt, obj in rows
        if str(obj.get("contour") or "") not in _INTERNAL_CONTOURS
    ]
    for idx, (dt_a, contour_a, run_id_a) in enumerate(polling_rows):
        for dt_b, contour_b, run_id_b in polling_rows[idx + 1 :]:
            if (dt_b - dt_a).total_seconds() > 120.0:
                break
            if contour_a == contour_b:
                continue
            if run_id_a and run_id_a == run_id_b:
                continue
            pair = (contour_a, contour_b) if contour_a < contour_b else (contour_b, contour_a)
            pair_hits[pair].append(dt_a.strftime("%H:%M"))

    collisions = [
        CollisionBucket(
            contour_a=pair[0],
            contour_b=pair[1],
            occurrences=len(samples),
            sample_hhmm=tuple(list(dict.fromkeys(samples))[:6]),
        )
        for pair, samples in sorted(pair_hits.items(), key=lambda kv: -len(kv[1]))
    ]
    sorted_triggers = {k: trigger_counts[k] for k in sorted(trigger_counts)}
    return tuple(contours), tuple(collisions), sorted_triggers


def _summarize_outages(data_dir: Path) -> tuple[OutageActivitySummary, ...]:
    summaries: list[OutageActivitySummary] = []
    for dataset in ("emergency", "planned"):
        seen_events: dict[str, Mapping[str, Any]] = {}
        arch_dir = data_dir / "archive" / dataset
        if arch_dir.is_dir():
            for path in sorted(arch_dir.glob("*.json")):
                payload = read_json(path)
                if isinstance(payload, Mapping) and isinstance(payload.get("events"), list):
                    for ev in payload["events"]:
                        if isinstance(ev, Mapping) and isinstance(ev.get("event_id"), str):
                            seen_events[ev["event_id"]] = ev
        live_dir = data_dir / dataset
        if live_dir.is_dir():
            for path in sorted(live_dir.glob("*.json")):
                payload = read_json(path)
                if isinstance(payload, Mapping) and isinstance(payload.get("events"), list):
                    for ev in payload["events"]:
                        if isinstance(ev, Mapping) and isinstance(ev.get("event_id"), str):
                            seen_events[ev["event_id"]] = ev

        lags: list[float] = []
        hours: dict[int, int] = defaultdict(int)
        for ev in seen_events.values():
            created_dt = _parse_created_source(ev.get("created_at_source"))
            if created_dt is None and dataset == "emergency":
                created_dt = _parse_iso_kyiv(ev.get("starts_at"))
            first_seen_dt = _parse_iso_kyiv(ev.get("first_seen_at"))
            if first_seen_dt is not None:
                hours[first_seen_dt.hour] += 1
            if created_dt is not None and first_seen_dt is not None:
                lag_min = (first_seen_dt - created_dt).total_seconds() / 60.0
                if 0.0 <= lag_min <= 24.0 * 60.0:
                    lags.append(round(lag_min, 2))
            for ch in ev.get("changes", []) if isinstance(ev.get("changes"), list) else []:
                if isinstance(ch, Mapping) and ch.get("type") != "added":
                    ch_dt = _parse_iso_kyiv(ch.get("at"))
                    if ch_dt is not None:
                        hours[ch_dt.hour] += 1

        summaries.append(
            OutageActivitySummary(
                dataset=dataset,
                events_analyzed=len(seen_events),
                events_with_lag=len(lags),
                median_lag_minutes=round(statistics.median(lags), 1) if lags else None,
                max_lag_minutes=round(max(lags), 1) if lags else None,
                active_hours={h: hours[h] for h in sorted(hours)},
            )
        )
    return tuple(summaries)


def _summarize_gpv(data_dir: Path) -> GpvTimingSummary:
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

    days_seen: set[str] = set()
    seen_revs: set[tuple[str, str]] = set()
    prior_evening_minutes: list[int] = []
    intraday_hours: dict[int, int] = defaultdict(int)
    stamp_hours: dict[int, int] = defaultdict(int)

    for sl in slices:
        raw_date = sl.get("date")
        if not isinstance(raw_date, str):
            continue
        try:
            target_date = date.fromisoformat(raw_date)
        except ValueError:
            continue
        days_seen.add(raw_date)
        revs = sl.get("revisions_summary")
        if not isinstance(revs, list):
            continue
        for rev in revs:
            if not isinstance(rev, Mapping):
                continue
            bhash = str(rev.get("block_hash") or rev.get("at") or "")
            key = (raw_date, bhash)
            if key in seen_revs:
                continue
            seen_revs.add(key)

            rev_dt = _parse_iso_kyiv(rev.get("at"))
            if rev_dt is not None:
                if rev_dt.date() < target_date:
                    prior_evening_minutes.append(rev_dt.hour * 60 + rev_dt.minute)
                elif rev_dt.date() == target_date:
                    intraday_hours[rev_dt.hour] += 1

            ev_text = rev.get("evidence_text")
            if isinstance(ev_text, str):
                m = _SOURCE_STAMP_RE.search(ev_text)
                if m:
                    hh, _mm = m.group(1).split(":")
                    stamp_hours[int(hh)] += 1

    earliest_tm = _minutes_to_hhmm(min(prior_evening_minutes)) if prior_evening_minutes else None
    median_tm = (
        _minutes_to_hhmm(statistics.median(prior_evening_minutes))
        if prior_evening_minutes
        else None
    )
    latest_tm = _minutes_to_hhmm(max(prior_evening_minutes)) if prior_evening_minutes else None

    return GpvTimingSummary(
        days_analyzed=len(days_seen),
        revisions_analyzed=len(seen_revs),
        earliest_tomorrow_hhmm=earliest_tm,
        median_tomorrow_hhmm=median_tm,
        latest_tomorrow_hhmm=latest_tm,
        intraday_update_hours={h: intraday_hours[h] for h in sorted(intraday_hours)},
        source_stamp_hours={h: stamp_hours[h] for h in sorted(stamp_hours)},
    )


def _build_recommendations(
    telemetry_days: int,
    contours: Sequence[ContourTelemetrySummary],
    collisions: Sequence[CollisionBucket],
    gpv: GpvTimingSummary,
    *,
    min_days_for_trim: int = 14,
) -> tuple[str, ...]:
    recs: list[str] = []
    if telemetry_days < min_days_for_trim:
        recs.append(
            f"Telemetry covers only {telemetry_days} day(s); collect at least "
            f"{min_days_for_trim} full days before tightening or trimming cron slots."
        )
    for col in collisions:
        recs.append(
            f"Cron overlap: '{col.contour_a}' and '{col.contour_b}' ran within 120s "
            f"{col.occurrences} time(s) (samples: {', '.join(col.sample_hhmm)}). "
            "Offset one contour by 2 minutes (e.g. :02/:32) to prevent Pages deploy cancellations."
        )
    if telemetry_days >= min_days_for_trim:
        for cs in contours:
            if cs.contour in _INTERNAL_CONTOURS:
                continue
            dead_hours = [h.hour for h in cs.hourly if h.total_runs >= 3 and h.changed_runs == 0]
            if dead_hours:
                hour_str = ", ".join(f"{h:02d}:xx" for h in dead_hours[:8])
                recs.append(
                    f"Contour '{cs.contour}' recorded 0% data changes during hours: {hour_str}; "
                    "consider widening interval or trimming those slots."
                )
    if gpv.earliest_tomorrow_hhmm is not None:
        recs.append(
            f"Earliest next-day GPV forecast observed at {gpv.earliest_tomorrow_hhmm} Kyiv "
            f"(median {gpv.median_tomorrow_hhmm})."
        )
    if not recs:
        recs.append("No cron collisions or clear anomalies detected in the current window.")
    return tuple(recs)


def analyze_data_dir(data_dir: Path, *, min_days_for_trim: int = 14) -> ScheduleReport:
    """Analyze telemetry JSONL and archive snapshots to build schedule recommendations."""
    telemetry_days, rows = _load_telemetry(data_dir)
    contours, collisions, triggers = _summarize_telemetry(rows)
    outages = _summarize_outages(data_dir)
    gpv = _summarize_gpv(data_dir)
    recs = _build_recommendations(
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


def render_schedule_markdown(report: ScheduleReport) -> str:
    """Render ScheduleReport as a human-readable Markdown analysis report."""
    lines = [
        "# Schedule Optimization Report",
        "",
        f"- Telemetry days observed: **{report.telemetry_days}**",
        f"- Telemetry run records: **{report.telemetry_records}**",
    ]
    if report.triggers:
        trig_str = ", ".join(f"`{k}`: {v}" for k, v in report.triggers.items())
        lines.append(f"- Triggers: {trig_str}")
    lines.extend(
        [
            "",
            "## 1. Contour Yield Summary",
            "",
            "| Contour | Runs | Changed | Useful % | Attention | Errors |",
            "|---|---|---|---|---|---|",
        ]
    )
    for cs in report.contours:
        lines.append(
            f"| `{cs.contour}` | {cs.total_runs} | {cs.changed_runs} | "
            f"{cs.useful_pct:.1f}% | {cs.attention_runs} | {cs.error_runs} |"
        )
    if not report.contours:
        lines.append("| — | 0 | 0 | 0.0% | 0 | 0 |")

    lines.extend(["", "## 2. Outage Detection Latency", ""])
    lines.append("| Dataset | Events | Lag samples | Median lag (min) | Max lag (min) |")
    lines.append("|---|---|---|---|---|")
    for oa in report.outages:
        med = f"{oa.median_lag_minutes:.1f}" if oa.median_lag_minutes is not None else "—"
        mx = f"{oa.max_lag_minutes:.1f}" if oa.max_lag_minutes is not None else "—"
        lines.append(
            f"| `{oa.dataset}` | {oa.events_analyzed} | {oa.events_with_lag} | {med} | {mx} |"
        )

    lines.extend(
        [
            "",
            "## 3. GPV Timing",
            "",
            f"- Days analyzed: **{report.gpv.days_analyzed}** "
            f"(revisions: **{report.gpv.revisions_analyzed}**)",
            f"- Earliest D-1 tomorrow forecast: **{report.gpv.earliest_tomorrow_hhmm or '—'}**",
            f"- Median D-1 tomorrow forecast: **{report.gpv.median_tomorrow_hhmm or '—'}**",
            f"- Latest D-1 tomorrow revision: **{report.gpv.latest_tomorrow_hhmm or '—'}**",
            "",
            "## 4. Recommendations",
            "",
        ]
    )
    for rec in report.recommendations:
        lines.append(f"- {rec}")
    lines.append("")
    return "\n".join(lines)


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

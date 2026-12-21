"""Pure operational analytics for cron telemetry, collisions, lag, and GPV timing."""

from __future__ import annotations

import re
import statistics
from collections import defaultdict
from collections.abc import Mapping, Sequence
from dataclasses import asdict, dataclass, field
from datetime import date, datetime, timedelta
from typing import Any
from zoneinfo import ZoneInfo

from src.core.clock import KYIV_TZ, ensure_aware, format_iso

_CONTOUR_ORDER: tuple[str, ...] = (
    "emergency",
    "planned",
    "gpv-today",
    "gpv-tomorrow",
    "rollover",
)
_INTERNAL_CONTOURS: frozenset[str] = frozenset({"", "rollover", "stats"})
_ERROR_SOURCE_STATES: frozenset[str] = frozenset(
    {"http_error", "blocked", "layout_changed", "maintenance"}
)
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
    """Per-contour summary across telemetry records."""

    contour: str
    total_runs: int
    changed_runs: int
    error_runs: int
    useful_pct: float
    hourly: tuple[HourlyTelemetryStat, ...]
    attention_runs: int = 0


@dataclass(frozen=True, slots=True)
class CollisionBucket:
    """Pair of distinct contours whose runs overlap within <= 120 seconds."""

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
    """Complete empirical schedule optimization report."""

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


def parse_iso_tz(raw: Any, tz: ZoneInfo = KYIV_TZ) -> datetime | None:
    """Parse an ISO-8601 timestamp into the target timezone."""
    if not isinstance(raw, str) or not raw.strip():
        return None
    try:
        parsed = datetime.fromisoformat(raw.strip())
    except ValueError:
        return None
    if parsed.tzinfo is None:
        return parsed.replace(tzinfo=tz)
    return parsed.astimezone(tz)


def _parse_created_source(raw: Any, tz: ZoneInfo) -> datetime | None:
    if not isinstance(raw, str):
        return None
    cleaned = " ".join(raw.split())
    if not cleaned:
        return None
    for fmt in _CREATED_FORMATS:
        try:
            return datetime.strptime(cleaned, fmt).replace(tzinfo=tz)
        except ValueError:
            continue
    return None


def _minutes_to_hhmm(minutes: float) -> str:
    rounded = int(round(minutes)) % (24 * 60)
    return f"{rounded // 60:02d}:{rounded % 60:02d}"


def _format_period_uk(start_day: date, end_day: date) -> str:
    if start_day.month == end_day.month and start_day.year == end_day.year:
        return f"{start_day.strftime('%d')}–{end_day.strftime('%d.%m.%Y')}"
    return f"{start_day.strftime('%d.%m')}–{end_day.strftime('%d.%m.%Y')}"


def summarize_telemetry(
    rows: Sequence[tuple[datetime, Mapping[str, Any]]],
) -> tuple[tuple[ContourTelemetrySummary, ...], tuple[CollisionBucket, ...], dict[str, int]]:
    """Aggregate per-contour yield, collisions (<=120s), and trigger counts."""
    sorted_rows = sorted(rows, key=lambda item: item[0])
    by_contour_hour: dict[str, dict[int, list[int]]] = defaultdict(
        lambda: defaultdict(lambda: [0, 0, 0, 0])
    )
    by_contour_totals: dict[str, list[int]] = defaultdict(lambda: [0, 0, 0, 0])
    trigger_counts: dict[str, int] = defaultdict(int)

    for dt, obj in sorted_rows:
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
        for dt, obj in sorted_rows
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


def summarize_outages_from_slices(
    slices_by_dataset: Mapping[str, Sequence[Mapping[str, Any]]],
    *,
    tz: ZoneInfo = KYIV_TZ,
) -> tuple[OutageActivitySummary, ...]:
    """Compute detection lag and hourly activity from parsed emergency/planned slices."""
    summaries: list[OutageActivitySummary] = []
    for dataset in ("emergency", "planned"):
        seen_events: dict[str, Mapping[str, Any]] = {}
        for payload in slices_by_dataset.get(dataset, ()):
            events = payload.get("events")
            if isinstance(events, list):
                for ev in events:
                    if isinstance(ev, Mapping) and isinstance(ev.get("event_id"), str):
                        seen_events[ev["event_id"]] = ev

        lags: list[float] = []
        hours: dict[int, int] = defaultdict(int)
        for ev in seen_events.values():
            created_dt = _parse_created_source(ev.get("created_at_source"), tz)
            if created_dt is None and dataset == "emergency":
                created_dt = parse_iso_tz(ev.get("starts_at"), tz)
            first_seen_dt = parse_iso_tz(ev.get("first_seen_at"), tz)
            if first_seen_dt is not None:
                hours[first_seen_dt.hour] += 1
            if created_dt is not None and first_seen_dt is not None:
                lag_min = (first_seen_dt - created_dt).total_seconds() / 60.0
                if 0.0 <= lag_min <= 24.0 * 60.0:
                    lags.append(round(lag_min, 2))
            for ch in ev.get("changes", []) if isinstance(ev.get("changes"), list) else []:
                if isinstance(ch, Mapping) and ch.get("type") != "added":
                    ch_dt = parse_iso_tz(ch.get("at"), tz)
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


def summarize_gpv_from_slices(
    slices: Sequence[Mapping[str, Any]],
    *,
    tz: ZoneInfo = KYIV_TZ,
) -> GpvTimingSummary:
    """Summarize D-1 next-day arrival times and intraday updates from GPV slices."""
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

            rev_dt = parse_iso_tz(rev.get("at"), tz)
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


def build_recommendations(
    telemetry_days: int,
    contours: Sequence[ContourTelemetrySummary],
    collisions: Sequence[CollisionBucket],
    gpv: GpvTimingSummary,
    *,
    min_days_for_trim: int = 14,
) -> tuple[str, ...]:
    """Generate actionable schedule tuning recommendations from observed stats."""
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


def build_ops_weekly_stats(
    iso_year: int,
    iso_week: int,
    *,
    community_id: str,
    generated_at: datetime,
    telemetry_by_date: Mapping[date, Sequence[Mapping[str, Any]]],
    daily_raw_archives: Mapping[date, Mapping[str, Mapping[str, Any] | None]],
    tz: ZoneInfo = KYIV_TZ,
    schema_version: str = "1.0",
    finalized_at: datetime | None = None,
    min_days_for_trim: int = 14,
) -> dict[str, Any]:
    """Build schema-valid stats/ops-weekly.json payload for a single ISO week."""
    aware_gen = ensure_aware(generated_at, tz)
    aware_fin = ensure_aware(finalized_at, tz) if finalized_at is not None else aware_gen
    monday = date.fromisocalendar(iso_year, iso_week, 1)
    week_days = [monday + timedelta(days=offset) for offset in range(7)]
    sunday = week_days[-1]

    rows: list[tuple[datetime, Mapping[str, Any]]] = []
    missing_days: list[str] = []
    telemetry_days = 0
    for day in week_days:
        day_tel = telemetry_by_date.get(day)
        if day_tel is not None:
            telemetry_days += 1
            for rec in day_tel:
                dt = parse_iso_tz(rec.get("at"), tz)
                if dt is not None:
                    rows.append((dt, rec))
        else:
            missing_days.append(day.isoformat())

    contours, collisions, triggers = summarize_telemetry(rows)

    slices_by_dataset: dict[str, list[Mapping[str, Any]]] = {"emergency": [], "planned": []}
    gpv_slices: list[Mapping[str, Any]] = []
    for day in week_days:
        bundle = daily_raw_archives.get(day)
        if not isinstance(bundle, Mapping):
            continue
        em = bundle.get("emergency")
        if isinstance(em, Mapping):
            slices_by_dataset["emergency"].append(em)
        pl = bundle.get("planned")
        if isinstance(pl, Mapping):
            slices_by_dataset["planned"].append(pl)
        gpv = bundle.get("gpv")
        if isinstance(gpv, Mapping):
            gpv_slices.append(gpv)

    outages = summarize_outages_from_slices(slices_by_dataset, tz=tz)
    gpv_timing = summarize_gpv_from_slices(gpv_slices, tz=tz)
    recs = build_recommendations(
        telemetry_days,
        contours,
        collisions,
        gpv_timing,
        min_days_for_trim=min_days_for_trim,
    )

    covered_days = telemetry_days
    period_str = _format_period_uk(monday, sunday)
    total_collisions = sum(col.occurrences for col in collisions)
    if covered_days == 0:
        summary = f"Операційний звіт за тиждень {period_str}: телеметрія відсутня."
    else:
        summary = (
            f"Операційний звіт за тиждень {period_str}: {len(rows)} запусків "
            f"({covered_days}/7 діб), {total_collisions} колізій."
        )

    return {
        "schema_version": schema_version,
        "community_id": community_id,
        "iso_week": f"{iso_year:04d}-W{iso_week:02d}",
        "period": {
            "from": monday.isoformat(),
            "to": sunday.isoformat(),
            "covered_days": covered_days,
            "expected_days": 7,
            "missing_days": missing_days,
        },
        "generated_at": format_iso(aware_gen, tz),
        "finalized_at": format_iso(aware_fin, tz),
        "status": "ok" if covered_days > 0 else "waiting",
        "telemetry_days": telemetry_days,
        "telemetry_records": len(rows),
        "triggers": triggers,
        "contours": [
            {
                "contour": cs.contour,
                "total_runs": cs.total_runs,
                "changed_runs": cs.changed_runs,
                "error_runs": cs.error_runs,
                "attention_runs": cs.attention_runs,
                "useful_pct": cs.useful_pct,
            }
            for cs in contours
        ],
        "collisions": [
            {
                "contour_a": col.contour_a,
                "contour_b": col.contour_b,
                "occurrences": col.occurrences,
                "sample_hhmm": list(col.sample_hhmm),
            }
            for col in collisions
        ],
        "outages": [
            {
                "dataset": oa.dataset,
                "events_analyzed": oa.events_analyzed,
                "events_with_lag": oa.events_with_lag,
                "median_lag_minutes": oa.median_lag_minutes,
                "max_lag_minutes": oa.max_lag_minutes,
            }
            for oa in outages
        ],
        "gpv": {
            "days_analyzed": gpv_timing.days_analyzed,
            "revisions_analyzed": gpv_timing.revisions_analyzed,
            "earliest_tomorrow_hhmm": gpv_timing.earliest_tomorrow_hhmm,
            "median_tomorrow_hhmm": gpv_timing.median_tomorrow_hhmm,
            "latest_tomorrow_hhmm": gpv_timing.latest_tomorrow_hhmm,
        },
        "recommendations": list(recs),
        "summary_text": summary,
    }

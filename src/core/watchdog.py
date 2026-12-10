"""Schedule-window watchdog evaluation and GitHub Issue synchronization."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta
from pathlib import Path
from typing import Any, Literal, Protocol
from zoneinfo import ZoneInfo

import requests

from src.core.clock import Clock, SystemClock, ensure_aware, format_iso
from src.core.config import AppConfig, WatchdogConfig, load_config
from src.core.storage import read_json

WATCHDOG_CONTOURS: tuple[str, ...] = (
    "rollover",
    "stats",
    "subqueues-sync",
    "emergency",
    "planned",
    "gpv-today",
    "gpv-tomorrow",
)

CONTOUR_WORKFLOW_FILES: Mapping[str, str] = {
    "emergency": "emergency.yml",
    "planned": "planned.yml",
    "gpv-today": "gpv-today.yml",
    "gpv-tomorrow": "gpv-tomorrow.yml",
    "rollover": "daily-rollover.yml",
    "stats": "daily-rollover.yml",
    "subqueues-sync": "subqueues-sync.yml",
}


@dataclass(frozen=True, slots=True)
class ScheduledSlot:
    """Single expected cron execution slot and its late-alert deadline."""

    run_at: datetime
    deadline: datetime


@dataclass(frozen=True, slots=True)
class ContourHealthReport:
    """Evaluated operational health report for a single pipeline contour."""

    contour: str
    healthy: bool
    severity: Literal["ok", "attention", "degraded", "error"]
    reason: str | None
    last_checked_at: str | None
    expected_by: str | None
    consecutive_failures: int
    details: dict[str, Any]


@dataclass(frozen=True, slots=True)
class IssueSyncAction:
    """Audit record of GitHub Issue open/update/close action taken by watchdog."""

    contour: str
    action: Literal["opened", "updated", "closed", "noop"]
    issue_number: int | None = None


class WorkflowRunsClient(Protocol):
    """Minimal GitHub Actions API protocol for checking workflow run freshness."""

    def latest_successful_run_at(self, workflow_file: str) -> datetime | None:
        """Return UTC/aware timestamp of the most recent successful completed run."""


class RequestsGitHubActionsClient:
    """Production GitHub REST API v3 Actions workflow-runs client."""

    def __init__(
        self,
        repo: str,
        token: str,
        *,
        user_agent: str = "Parser-SvitloSk2-Watchdog/1.0",
        timeout_seconds: int = 15,
    ) -> None:
        self._base_url = f"https://api.github.com/repos/{repo}/actions/workflows"
        self._timeout = timeout_seconds
        self._session = requests.Session()
        self._session.headers.update(
            {
                "Authorization": f"Bearer {token}",
                "Accept": "application/vnd.github+json",
                "X-GitHub-Api-Version": "2022-11-28",
                "User-Agent": user_agent,
            }
        )

    def latest_successful_run_at(self, workflow_file: str) -> datetime | None:
        """Fetch latest completed run with conclusion='success' for workflow_file."""
        try:
            resp = self._session.get(
                f"{self._base_url}/{workflow_file}/runs",
                params={"status": "completed", "per_page": "10"},
                timeout=self._timeout,
            )
            resp.raise_for_status()
            payload = resp.json()
        except (requests.RequestException, ValueError):
            return None

        if not isinstance(payload, Mapping):
            return None
        runs = payload.get("workflow_runs")
        if not isinstance(runs, list):
            return None
        for run in runs:
            if not isinstance(run, Mapping):
                continue
            if run.get("conclusion") != "success":
                continue
            raw_ts = run.get("updated_at") or run.get("run_started_at")
            if not isinstance(raw_ts, str) or not raw_ts:
                continue
            try:
                parsed = datetime.fromisoformat(raw_ts.replace("Z", "+00:00"))
                return ensure_aware(parsed, ZoneInfo("UTC"))
            except ValueError:
                continue
        return None


class GitHubIssueClient(Protocol):
    """Minimal GitHub Issues API protocol for testable issue synchronization."""

    def list_open_issues(self, *, label: str) -> list[dict[str, Any]]:
        """Return currently open issues carrying label."""

    def create_issue(self, *, title: str, body: str, labels: Sequence[str]) -> int:
        """Create a new issue and return its issue number."""

    def update_issue(self, issue_number: int, *, title: str, body: str) -> None:
        """Update an existing open issue."""

    def close_issue(self, issue_number: int, *, comment: str) -> None:
        """Post a recovery comment and close the issue."""


class RequestsGitHubIssueClient:
    """Production GitHub REST API v3 Issues client backed by requests.Session."""

    def __init__(
        self,
        repo: str,
        token: str,
        *,
        user_agent: str = "Parser-SvitloSk2-Watchdog/1.0",
        timeout_seconds: int = 15,
    ) -> None:
        self._base_url = f"https://api.github.com/repos/{repo}/issues"
        self._timeout = timeout_seconds
        self._session = requests.Session()
        self._session.headers.update(
            {
                "Authorization": f"Bearer {token}",
                "Accept": "application/vnd.github+json",
                "X-GitHub-Api-Version": "2022-11-28",
                "User-Agent": user_agent,
            }
        )

    def list_open_issues(self, *, label: str) -> list[dict[str, Any]]:
        resp = self._session.get(
            self._base_url,
            params={"state": "open", "labels": label, "per_page": "50"},
            timeout=self._timeout,
        )
        resp.raise_for_status()
        data = resp.json()
        if not isinstance(data, list):
            return []
        return [item for item in data if isinstance(item, dict) and "pull_request" not in item]

    def create_issue(self, *, title: str, body: str, labels: Sequence[str]) -> int:
        resp = self._session.post(
            self._base_url,
            json={"title": title, "body": body, "labels": list(labels)},
            timeout=self._timeout,
        )
        resp.raise_for_status()
        payload = resp.json()
        return int(payload["number"])

    def update_issue(self, issue_number: int, *, title: str, body: str) -> None:
        resp = self._session.patch(
            f"{self._base_url}/{issue_number}",
            json={"title": title, "body": body},
            timeout=self._timeout,
        )
        resp.raise_for_status()

    def close_issue(self, issue_number: int, *, comment: str) -> None:
        comment_resp = self._session.post(
            f"{self._base_url}/{issue_number}/comments",
            json={"body": comment},
            timeout=self._timeout,
        )
        comment_resp.raise_for_status()
        close_resp = self._session.patch(
            f"{self._base_url}/{issue_number}",
            json={"state": "closed"},
            timeout=self._timeout,
        )
        close_resp.raise_for_status()


def _parse_hhmm(hhmm: str) -> time:
    parts = hhmm.strip().split(":")
    if len(parts) != 2:
        raise ValueError(f"Expected HH:MM time string, got {hhmm!r}")
    return time(int(parts[0]), int(parts[1]))


def _interval_slots(
    day: date,
    start_hhmm: str,
    end_hhmm: str,
    interval_minutes: int,
    grace_minutes: int,
    tz: ZoneInfo,
) -> list[ScheduledSlot]:
    cur = datetime.combine(day, _parse_hhmm(start_hhmm), tzinfo=tz)
    end = datetime.combine(day, _parse_hhmm(end_hhmm), tzinfo=tz)
    delta = timedelta(minutes=interval_minutes)
    grace = timedelta(minutes=grace_minutes)
    slots: list[ScheduledSlot] = []
    while cur <= end:
        slots.append(ScheduledSlot(run_at=cur, deadline=cur + grace))
        cur += delta
    return slots


def _fixed_slots(
    day: date,
    runs: Sequence[str],
    grace_minutes: int,
    tz: ZoneInfo,
) -> list[ScheduledSlot]:
    grace = timedelta(minutes=grace_minutes)
    slots: list[ScheduledSlot] = []
    for hhmm in runs:
        run_at = datetime.combine(day, _parse_hhmm(hhmm), tzinfo=tz)
        slots.append(ScheduledSlot(run_at=run_at, deadline=run_at + grace))
    return slots


def _slots_for_day(
    contour: str,
    day: date,
    wd: WatchdogConfig,
    tz: ZoneInfo,
) -> list[ScheduledSlot]:
    slots: list[ScheduledSlot] = []
    if contour == "emergency":
        slots.extend(
            _fixed_slots(day, wd.emergency.night_runs, wd.emergency.night_grace_minutes, tz)
        )
        slots.extend(
            _interval_slots(
                day,
                wd.emergency.day_window[0],
                wd.emergency.day_window[1],
                wd.emergency.day_interval_minutes,
                wd.emergency.day_grace_minutes,
                tz,
            )
        )
    elif contour == "planned":
        slots.extend(_fixed_slots(day, wd.planned.scheduled_runs, wd.planned.grace_minutes, tz))
    elif contour == "gpv-today":
        win_start, win_end = wd.gpv_today.window
        grace = timedelta(minutes=wd.gpv_today.grace_minutes)
        first_run = datetime.combine(day, _parse_hhmm(win_start), tzinfo=tz)
        day_resume = datetime.combine(day, time(6, 5), tzinfo=tz)
        end_dt = datetime.combine(day, _parse_hhmm(win_end), tzinfo=tz)
        if first_run < day_resume <= end_dt:
            slots.append(ScheduledSlot(run_at=first_run, deadline=first_run + grace))
            slots.extend(
                _interval_slots(
                    day,
                    "06:05",
                    win_end,
                    wd.gpv_today.interval_minutes,
                    wd.gpv_today.grace_minutes,
                    tz,
                )
            )
        else:
            slots.extend(
                _interval_slots(
                    day,
                    win_start,
                    win_end,
                    wd.gpv_today.interval_minutes,
                    wd.gpv_today.grace_minutes,
                    tz,
                )
            )
    elif contour == "gpv-tomorrow":
        slots.extend(
            _interval_slots(
                day,
                wd.gpv_tomorrow.early_window[0],
                wd.gpv_tomorrow.early_window[1],
                wd.gpv_tomorrow.early_interval_minutes,
                wd.gpv_tomorrow.grace_minutes,
                tz,
            )
        )
        slots.extend(
            _interval_slots(
                day,
                wd.gpv_tomorrow.late_window[0],
                wd.gpv_tomorrow.late_window[1],
                wd.gpv_tomorrow.late_interval_minutes,
                wd.gpv_tomorrow.grace_minutes,
                tz,
            )
        )
    elif contour == "rollover":
        slots.extend(_fixed_slots(day, (wd.rollover.scheduled_run,), wd.rollover.grace_minutes, tz))
    elif contour == "stats":
        slots.extend(_fixed_slots(day, (wd.stats.scheduled_run,), wd.stats.grace_minutes, tz))
    elif contour == "subqueues-sync":
        slots.extend(
            _fixed_slots(day, wd.subqueues_sync.scheduled_runs, wd.subqueues_sync.grace_minutes, tz)
        )
    else:
        raise ValueError(f"Unsupported watchdog contour: {contour!r}")

    slots.sort(key=lambda slot: slot.run_at)
    return slots


def latest_due_slot(
    contour: str,
    now: datetime,
    wd: WatchdogConfig,
    tz: ZoneInfo,
) -> ScheduledSlot | None:
    """Return latest expected schedule slot whose grace deadline has already passed."""
    aware_now = ensure_aware(now, tz)
    today = aware_now.date()
    all_slots = [
        *_slots_for_day(contour, today - timedelta(days=1), wd, tz),
        *_slots_for_day(contour, today, wd, tz),
    ]
    due = [slot for slot in all_slots if slot.deadline <= aware_now]
    return max(due, key=lambda slot: slot.run_at) if due else None


def evaluate_contour_health(
    data_dir: Path,
    contour: str,
    config: AppConfig,
    *,
    now: datetime,
    workflow_last_success_at: datetime | None = None,
) -> ContourHealthReport:
    """Evaluate health of one contour against schedule windows, status, and errors."""
    tz = ZoneInfo(config.project.timezone)
    aware_now = ensure_aware(now, tz)
    due = latest_due_slot(contour, aware_now, config.watchdog, tz)
    expected_by = format_iso(due.deadline, tz) if due is not None else None

    status_payload = read_json(data_dir / "status" / f"{contour}.json")
    if not isinstance(status_payload, Mapping):
        if due is not None:
            return ContourHealthReport(
                contour=contour,
                healthy=False,
                severity="error",
                reason="missing_status",
                last_checked_at=None,
                expected_by=expected_by,
                consecutive_failures=0,
                details={},
            )
        return ContourHealthReport(
            contour=contour,
            healthy=True,
            severity="ok",
            reason=None,
            last_checked_at=None,
            expected_by=None,
            consecutive_failures=0,
            details={},
        )

    raw_status = str(status_payload.get("status", "ok"))
    raw_source_state = status_payload.get("source_state")
    raw_last_error = status_payload.get("last_error")
    failures = int(status_payload.get("consecutive_failures") or 0)
    last_checked_raw = status_payload.get("last_checked_at")
    last_checked_str = str(last_checked_raw) if isinstance(last_checked_raw, str) else None
    details = (
        dict(status_payload["details"])
        if isinstance(status_payload.get("details"), Mapping)
        else {}
    )
    if raw_source_state is not None:
        details.setdefault("source_state", str(raw_source_state))

    if raw_source_state == "maintenance":
        since_raw = details.get("maintenance_since")
        since_dt: datetime | None = None
        if isinstance(since_raw, str) and since_raw:
            try:
                since_dt = ensure_aware(datetime.fromisoformat(since_raw), tz)
            except ValueError:
                since_dt = None
        if since_dt is None and last_checked_str:
            try:
                since_dt = ensure_aware(datetime.fromisoformat(last_checked_str), tz)
            except ValueError:
                since_dt = None
        elapsed_minutes = (
            max(0, int((aware_now - since_dt).total_seconds() // 60))
            if since_dt is not None
            else 0
        )
        details["maintenance_elapsed_minutes"] = elapsed_minutes
        threshold = config.watchdog.maintenance_alert_after_minutes
        return ContourHealthReport(
            contour=contour,
            healthy=elapsed_minutes < threshold,
            severity="degraded",
            reason=f"source_maintenance:{elapsed_minutes}m",
            last_checked_at=last_checked_str,
            expected_by=expected_by,
            consecutive_failures=failures,
            details=details,
        )

    if raw_status == "error":
        if details.get("guard_failed") is True:
            raw_failed = details.get("failed_guards")
            if (
                isinstance(raw_failed, Sequence)
                and not isinstance(raw_failed, (str, bytes))
                and raw_failed
            ):
                reason = f"guard_failed:{','.join(str(g) for g in raw_failed)}"
            else:
                reason = "guard_failed"
        else:
            reason = f"contour_error:{raw_last_error or raw_source_state or 'error'}"
        return ContourHealthReport(
            contour=contour,
            healthy=False,
            severity="error",
            reason=reason,
            last_checked_at=last_checked_str,
            expected_by=expected_by,
            consecutive_failures=failures,
            details=details,
        )

    if raw_status == "degraded" and failures >= 3:
        return ContourHealthReport(
            contour=contour,
            healthy=False,
            severity="degraded",
            reason=f"repeated_failures:{failures}",
            last_checked_at=last_checked_str,
            expected_by=expected_by,
            consecutive_failures=failures,
            details=details,
        )

    if raw_status == "attention":
        return ContourHealthReport(
            contour=contour,
            healthy=False,
            severity="attention",
            reason=f"attention:{raw_last_error or 'unparsed'}",
            last_checked_at=last_checked_str,
            expected_by=expected_by,
            consecutive_failures=failures,
            details=details,
        )

    last_checked_dt: datetime | None = None
    if last_checked_str:
        try:
            last_checked_dt = ensure_aware(datetime.fromisoformat(last_checked_str), tz)
        except ValueError:
            last_checked_dt = None

    effective_checked_dt = last_checked_dt
    effective_checked_str = last_checked_str
    if workflow_last_success_at is not None:
        wf_dt = ensure_aware(workflow_last_success_at, tz)
        if effective_checked_dt is None or wf_dt > effective_checked_dt:
            effective_checked_dt = wf_dt
            effective_checked_str = format_iso(wf_dt, tz)
            details["checked_via"] = "github_actions"

    if due is not None:
        if (
            contour == "rollover"
            and due.run_at.date() == aware_now.date()
            and status_payload.get("last_rollover_date") != aware_now.date().isoformat()
        ):
            return ContourHealthReport(
                contour=contour,
                healthy=False,
                severity="error",
                reason="stale_rollover",
                last_checked_at=effective_checked_str,
                expected_by=expected_by,
                consecutive_failures=failures,
                details=details,
            )

        if effective_checked_dt is None or effective_checked_dt < due.run_at:
            return ContourHealthReport(
                contour=contour,
                healthy=False,
                severity="error",
                reason="stale_contour",
                last_checked_at=effective_checked_str,
                expected_by=expected_by,
                consecutive_failures=failures,
                details=details,
            )

    return ContourHealthReport(
        contour=contour,
        healthy=True,
        severity="ok",
        reason=None,
        last_checked_at=effective_checked_str,
        expected_by=expected_by,
        consecutive_failures=failures,
        details=details,
    )


def evaluate_all_contours(
    data_dir: Path,
    config: AppConfig,
    *,
    clock: Clock | None = None,
    workflow_last_success: Mapping[str, datetime | None] | None = None,
) -> list[ContourHealthReport]:
    """Evaluate all operational contours using an injected Clock."""
    tz = ZoneInfo(config.project.timezone)
    active_clock = clock or SystemClock(tz=tz)
    now = ensure_aware(active_clock.now(), tz)
    return [
        evaluate_contour_health(
            data_dir,
            contour,
            config,
            now=now,
            workflow_last_success_at=(
                workflow_last_success.get(contour) if workflow_last_success else None
            ),
        )
        for contour in WATCHDOG_CONTOURS
    ]


def render_watchdog_markdown(
    reports: Sequence[ContourHealthReport],
    *,
    checked_at: datetime,
) -> str:
    """Format Markdown summary table suitable for GITHUB_STEP_SUMMARY."""
    lines = [
        f"### Watchdog Check ({format_iso(checked_at)})",
        "",
        "| Контур | Стан | Severity | Причина | Остання перевірка | Deadline | Відмови |",
        "|---|---|---|---|---|---|---:|",
    ]
    for r in reports:
        if r.details.get("source_state") == "maintenance":
            state_icon = "MAINT" if r.healthy else "MAINT-LONG"
        else:
            state_icon = "OK" if r.healthy else "ALERT"
        lines.append(
            f"| `{r.contour}` | {state_icon} | `{r.severity}` | "
            f"`{r.reason or '-'}` | `{r.last_checked_at or '-'}` | "
            f"`{r.expected_by or '-'}` | {r.consecutive_failures} |"
        )
    return "\n".join(lines) + "\n"


def _issue_title(report: ContourHealthReport) -> str:
    return f"[watchdog] {report.contour}: {report.severity} ({report.reason or 'alert'})"


def _issue_body(report: ContourHealthReport, checked_at: datetime) -> str:
    lines = [
        f"Автоматичне сповіщення **Watchdog** станом на `{format_iso(checked_at)}`.",
        "",
        f"- **Контур:** `{report.contour}`",
        f"- **Severity:** `{report.severity}`",
        f"- **Причина:** `{report.reason or '-'}`",
        f"- **Остання перевірка:** `{report.last_checked_at or '-'}`",
        f"- **Очікувалося до:** `{report.expected_by or '-'}`",
        f"- **Послідовних збоїв:** `{report.consecutive_failures}`",
    ]
    if report.details:
        if report.details.get("guard_failed") is True:
            failed = report.details.get("failed_guards") or []
            lines.append(f"- **Провалені запобіжники (`guard_failed`):** `{list(failed)}`")
            summary = report.details.get("guards_summary")
            if isinstance(summary, Mapping):
                checks = summary.get("checks")
                cov = checks.get("settlements_coverage") if isinstance(checks, Mapping) else None
                cov_details = cov.get("details") if isinstance(cov, Mapping) else None
                missing = (
                    cov_details.get("missing_settlements")
                    if isinstance(cov_details, Mapping)
                    else None
                )
                if isinstance(missing, Sequence) and not isinstance(missing, (str, bytes)):
                    for item in missing:
                        if isinstance(item, Mapping):
                            lines.append(
                                f"  - Відсутній н.п. `{item.get('display_name')}` "
                                f"(`{item.get('settlement_id')}`), схожі в XLSX: "
                                f"`{item.get('suggestions', [])}`"
                            )
            lines.append(
                "- **Дія:** вітрини `subqueues` збережено без змін. Перевірте файл XLSX; "
                "якщо масова зміна коректна, запустіть `Subqueues Directory Sync` із прапорцем "
                "`--accept-mass-change`."
            )
        else:
            lines.append(f"- **Деталі:** `{report.details}`")
    lines.extend(
        [
            "",
            "Див. runbook: `docs/08-scheduling-and-operations.md` §9.",
        ]
    )
    return "\n".join(lines)


_SOURCE_MAINTENANCE_PREFIX = "[source] hoe.com.ua:"


def _source_maintenance_title(reports: Sequence[ContourHealthReport]) -> str:
    contours_txt = ", ".join(r.contour for r in reports)
    return f"{_SOURCE_MAINTENANCE_PREFIX} технічні роботи ({contours_txt})"


def _source_maintenance_body(
    reports: Sequence[ContourHealthReport],
    checked_at: datetime,
) -> str:
    since_candidates = [
        str(r.details["maintenance_since"])
        for r in reports
        if isinstance(r.details.get("maintenance_since"), str) and r.details["maintenance_since"]
    ]
    earliest_since = min(since_candidates) if since_candidates else "-"
    max_elapsed = max(
        (int(r.details.get("maintenance_elapsed_minutes") or 0) for r in reports),
        default=0,
    )
    maint_msg = next(
        (
            str(r.details["maintenance_message"])
            for r in reports
            if isinstance(r.details.get("maintenance_message"), str)
            and r.details["maintenance_message"]
        ),
        None,
    )
    contours_txt = ", ".join(f"`{r.contour}`" for r in reports)
    lines = [
        f"Інформаційне сповіщення **Watchdog** станом на `{format_iso(checked_at)}`.",
        "",
        "На сайті першоджерела **АТ «Хмельницькобленерго» (`hoe.com.ua`)** "
        "тривають технічні/технологічні роботи.",
        "Система **Parser-SvitloSk 2** працює штатно: усі вітрини даних збережено без втрат, "
        "оновлення відновиться автоматично після завершення робіт.",
        "",
        f"- **Зачеплені контури:** {contours_txt}",
        f"- **Початок фіксації:** `{earliest_since}`",
        f"- **Тривалість:** `{max_elapsed} хв`",
    ]
    if maint_msg:
        lines.append(f"- **Повідомлення джерела:** {maint_msg}")
    lines.extend(
        [
            "",
            "Див. runbook: `docs/08-scheduling-and-operations.md` §9.",
        ]
    )
    return "\n".join(lines)


def sync_github_issues(
    reports: Sequence[ContourHealthReport],
    client: GitHubIssueClient,
    *,
    checked_at: datetime,
) -> list[IssueSyncAction]:
    """Keep at most 1 open Issue per contour and 1 aggregated Issue for source maintenance."""
    open_issues = client.list_open_issues(label="watchdog")
    by_contour: dict[str, dict[str, Any]] = {}
    source_maint_issue: dict[str, Any] | None = None
    for issue in open_issues:
        title = str(issue.get("title", ""))
        if title.startswith(_SOURCE_MAINTENANCE_PREFIX) and source_maint_issue is None:
            source_maint_issue = issue
            continue
        for contour in WATCHDOG_CONTOURS:
            if title.startswith(f"[watchdog] {contour}:") and contour not in by_contour:
                by_contour[contour] = issue

    maint_any: list[ContourHealthReport] = [
        r for r in reports if r.details.get("source_state") == "maintenance"
    ]
    maint_alert: list[ContourHealthReport] = [r for r in maint_any if not r.healthy]

    actions: list[IssueSyncAction] = []
    for report in reports:
        existing = by_contour.get(report.contour)
        is_maint = report.details.get("source_state") == "maintenance"
        if not report.healthy and not is_maint:
            title = _issue_title(report)
            body = _issue_body(report, checked_at)
            if existing is None:
                num = client.create_issue(
                    title=title,
                    body=body,
                    labels=("watchdog", f"contour:{report.contour}"),
                )
                actions.append(
                    IssueSyncAction(contour=report.contour, action="opened", issue_number=num)
                )
            else:
                num = int(existing["number"])
                client.update_issue(num, title=title, body=body)
                actions.append(
                    IssueSyncAction(contour=report.contour, action="updated", issue_number=num)
                )
        elif existing is not None:
            num = int(existing["number"])
            if is_maint:
                comment = (
                    f"Контур `{report.contour}` переведено в режим `maintenance` "
                    f"(технічні роботи на `hoe.com.ua`) станом на `{format_iso(checked_at)}`. "
                    "Вітрини даних збережено."
                )
            else:
                comment = (
                    f"Контур `{report.contour}` відновився станом на `{format_iso(checked_at)}` "
                    f"(остання перевірка `{report.last_checked_at or '-'}`)."
                )
            client.close_issue(num, comment=comment)
            actions.append(
                IssueSyncAction(contour=report.contour, action="closed", issue_number=num)
            )
        else:
            actions.append(
                IssueSyncAction(contour=report.contour, action="noop", issue_number=None)
            )

    if maint_alert:
        title = _source_maintenance_title(maint_any)
        body = _source_maintenance_body(maint_any, checked_at)
        if source_maint_issue is None:
            num = client.create_issue(
                title=title,
                body=body,
                labels=("watchdog", "source-maintenance"),
            )
            actions.append(
                IssueSyncAction(contour="source-maintenance", action="opened", issue_number=num)
            )
        else:
            num = int(source_maint_issue["number"])
            client.update_issue(num, title=title, body=body)
            actions.append(
                IssueSyncAction(contour="source-maintenance", action="updated", issue_number=num)
            )
    elif source_maint_issue is not None and not maint_any:
        num = int(source_maint_issue["number"])
        client.close_issue(
            num,
            comment=(
                "Технічні роботи на `hoe.com.ua` завершилися станом на "
                f"`{format_iso(checked_at)}`. "
                "Оновлення контурів відновлено у штатному режимі."
            ),
        )
        actions.append(
            IssueSyncAction(contour="source-maintenance", action="closed", issue_number=num)
        )

    return actions


def ping_healthcheck(url: str, *, timeout_seconds: int = 10) -> bool:
    """Send optional dead-man's-switch ping after healthy watchdog check."""
    try:
        resp = requests.get(url, timeout=timeout_seconds)
        return 200 <= resp.status_code < 400
    except requests.RequestException:
        return False


def execute_watchdog_from_paths(
    config_path: Path,
    data_dir: Path,
    *,
    clock: Clock | None = None,
) -> list[ContourHealthReport]:
    """Load config and evaluate all contours."""
    config = load_config(config_path)
    return evaluate_all_contours(data_dir, config, clock=clock)

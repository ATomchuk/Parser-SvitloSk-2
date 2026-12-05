"""Unit tests for window-aware Watchdog health checks, GitHub Issue sync, and CLI."""

from __future__ import annotations

import json
from collections.abc import Sequence
from datetime import datetime
from pathlib import Path
from typing import Any

from src.core.clock import KYIV_TZ, FixedClock
from src.core.config import load_config
from src.core.status import update_contour_status
from src.core.watchdog import (
    ContourHealthReport,
    evaluate_all_contours,
    evaluate_contour_health,
    latest_due_slot,
    render_watchdog_markdown,
    sync_github_issues,
)
from src.runners import run_watchdog

ROOT = Path(__file__).resolve().parent.parent.parent


class FakeGitHubClient:
    """In-memory GitHub Issues client tracking open/update/close transitions."""

    def __init__(self) -> None:
        self.next_num = 1
        self.issues: dict[int, dict[str, Any]] = {}
        self.comments: dict[int, list[str]] = {}

    def list_open_issues(self, *, label: str) -> list[dict[str, Any]]:
        return [
            dict(issue)
            for issue in self.issues.values()
            if issue["state"] == "open" and label in issue["labels"]
        ]

    def create_issue(self, *, title: str, body: str, labels: Sequence[str]) -> int:
        num = self.next_num
        self.next_num += 1
        self.issues[num] = {
            "number": num,
            "title": title,
            "body": body,
            "labels": list(labels),
            "state": "open",
        }
        return num

    def update_issue(self, issue_number: int, *, title: str, body: str) -> None:
        self.issues[issue_number]["title"] = title
        self.issues[issue_number]["body"] = body

    def close_issue(self, issue_number: int, *, comment: str) -> None:
        self.comments.setdefault(issue_number, []).append(comment)
        self.issues[issue_number]["state"] = "closed"


def _seed_healthy_contours(data_dir: Path, ref_now: datetime) -> None:
    update_contour_status(
        data_dir,
        "rollover",
        schema_version="1.0",
        status="ok",
        source_state=None,
        checked_at=ref_now.replace(hour=0, minute=3),
        last_rollover_date=ref_now.date(),
        archived=[],
        advanced=[],
    )
    update_contour_status(
        data_dir,
        "stats",
        schema_version="1.0",
        status="ok",
        source_state=None,
        checked_at=ref_now.replace(hour=0, minute=3),
    )
    update_contour_status(
        data_dir,
        "subqueues-sync",
        schema_version="1.0",
        status="ok",
        source_state="ok",
        checked_at=(
            ref_now if ref_now.hour >= 6 else datetime(2026, 11, 29, 14, 48, tzinfo=KYIV_TZ)
        ),
    )
    update_contour_status(
        data_dir,
        "emergency",
        schema_version="1.0",
        status="ok",
        source_state="empty",
        checked_at=ref_now,
    )
    update_contour_status(
        data_dir,
        "planned",
        schema_version="1.0",
        status="ok",
        source_state="ok",
        checked_at=ref_now,
    )
    update_contour_status(
        data_dir,
        "gpv-today",
        schema_version="1.0",
        status="ok",
        source_state="ok",
        checked_at=ref_now,
    )
    update_contour_status(
        data_dir,
        "gpv-tomorrow",
        schema_version="1.0",
        status="ok",
        source_state="empty",
        checked_at=datetime(2026, 11, 29, 23, 46, tzinfo=KYIV_TZ),
    )


def test_watchdog_respects_night_pauses_and_grace_windows(tmp_path: Path) -> None:
    cfg = load_config(ROOT / "config.yaml")

    # At 03:30 Kyiv: gpv-today ran at 01:05, emergency at 01:00, gpv-tomorrow at 23:45 (prev day).
    at_0330 = datetime(2026, 11, 30, 3, 30, tzinfo=KYIV_TZ)
    _seed_healthy_contours(tmp_path, datetime(2026, 11, 30, 1, 6, tzinfo=KYIV_TZ))
    update_contour_status(
        tmp_path,
        "planned",
        schema_version="1.0",
        status="ok",
        source_state="ok",
        checked_at=datetime(2026, 11, 29, 21, 22, tzinfo=KYIV_TZ),
    )

    due_gpv_today = latest_due_slot("gpv-today", at_0330, cfg.watchdog, KYIV_TZ)
    assert due_gpv_today is not None and due_gpv_today.run_at.hour == 1

    reports = evaluate_all_contours(tmp_path, cfg, clock=FixedClock(at_0330))
    assert all(r.healthy for r in reports)

    # At 10:00 Kyiv without daytime runs, emergency & gpv-today become stale,
    # whereas gpv-tomorrow remains healthy until 18:00 + 20m!
    at_1000 = datetime(2026, 11, 30, 10, 0, tzinfo=KYIV_TZ)
    rep_tm = evaluate_contour_health(tmp_path, "gpv-tomorrow", cfg, now=at_1000)
    assert rep_tm.healthy is True

    rep_em = evaluate_contour_health(tmp_path, "emergency", cfg, now=at_1000)
    assert rep_em.healthy is False
    assert rep_em.reason == "stale_contour"


def test_watchdog_error_degraded_attention_and_issue_lifecycle(tmp_path: Path) -> None:
    cfg = load_config(ROOT / "config.yaml")
    now = datetime(2026, 11, 30, 12, 0, tzinfo=KYIV_TZ)
    _seed_healthy_contours(tmp_path, now)

    # Trigger degraded 3 times -> unhealthy.
    for _ in range(3):
        update_contour_status(
            tmp_path,
            "emergency",
            schema_version="1.0",
            status="degraded",
            source_state="http_error",
            checked_at=now,
            error="HTTP 503",
        )
    # Trigger attention on gpv-today.
    update_contour_status(
        tmp_path,
        "gpv-today",
        schema_version="1.0",
        status="attention",
        source_state="ok",
        checked_at=now,
        error="Could not bind block",
    )

    reports = evaluate_all_contours(tmp_path, cfg, clock=FixedClock(now))
    by_c = {r.contour: r for r in reports}
    assert by_c["emergency"].healthy is False and by_c["emergency"].severity == "degraded"
    assert by_c["gpv-today"].healthy is False and by_c["gpv-today"].severity == "attention"

    client = FakeGitHubClient()
    actions1 = sync_github_issues(reports, client, checked_at=now)
    opened = [a for a in actions1 if a.action == "opened"]
    assert len(opened) == 2

    # Second run with same error updates existing issues (still 1 per contour).
    actions2 = sync_github_issues(reports, client, checked_at=now)
    assert len([a for a in actions2 if a.action == "updated"]) == 2
    assert len(client.issues) == 2

    # Recover emergency -> issue closed with comment while gpv-today remains updated.
    recovered_reports: list[ContourHealthReport] = [
        ContourHealthReport(
            contour=r.contour,
            healthy=True if r.contour == "emergency" else r.healthy,
            severity="ok" if r.contour == "emergency" else r.severity,
            reason=None if r.contour == "emergency" else r.reason,
            last_checked_at=r.last_checked_at,
            expected_by=r.expected_by,
            consecutive_failures=0 if r.contour == "emergency" else r.consecutive_failures,
            details={},
        )
        for r in reports
    ]
    actions3 = sync_github_issues(recovered_reports, client, checked_at=now)
    assert any(a.contour == "emergency" and a.action == "closed" for a in actions3)

    md = render_watchdog_markdown(recovered_reports, checked_at=now)
    assert "Watchdog Check" in md
    assert "`gpv-today`" in md


def test_watchdog_cli_smoke(tmp_path: Path, capsys: Any) -> None:
    summary_md = tmp_path / "summary.md"
    exit_code = run_watchdog.main(
        [
            "--config",
            str(ROOT / "config.yaml"),
            "--data-dir",
            str(tmp_path),
            "--summary-md",
            str(summary_md),
        ]
    )
    assert exit_code == 0
    out = json.loads(capsys.readouterr().out)
    assert "all_healthy" in out
    assert len(out["reports"]) == 7
    assert summary_md.is_file()
    assert "| Контур |" in summary_md.read_text(encoding="utf-8")


def test_watchdog_alerts_on_stats_attention_or_stale(tmp_path: Path) -> None:
    cfg = load_config(ROOT / "config.yaml")
    now = datetime(2026, 11, 30, 3, 0, tzinfo=KYIV_TZ)
    _seed_healthy_contours(tmp_path, now)
    update_contour_status(
        tmp_path,
        "stats",
        schema_version="1.0",
        status="attention",
        source_state=None,
        checked_at=now.replace(hour=0, minute=3),
        error="Missing raw archive for 2026-11-29",
    )
    rep = evaluate_contour_health(tmp_path, "stats", cfg, now=now)
    assert rep.healthy is False
    assert rep.severity == "attention"

    # Stale stats (last checked previous day, after 00:03 + 120m deadline)
    update_contour_status(
        tmp_path,
        "stats",
        schema_version="1.0",
        status="ok",
        source_state=None,
        checked_at=datetime(2026, 11, 29, 0, 3, tzinfo=KYIV_TZ),
    )
    stale_rep = evaluate_contour_health(tmp_path, "stats", cfg, now=now)
    assert stale_rep.healthy is False
    assert stale_rep.reason == "stale_contour"


def test_watchdog_subqueues_sync_guard_failed_degraded_and_stale(tmp_path: Path) -> None:
    cfg = load_config(ROOT / "config.yaml")
    now = datetime(2026, 11, 30, 12, 0, tzinfo=KYIV_TZ)
    _seed_healthy_contours(tmp_path, now)

    # 1. Normal ok run with new_streets_count & ambiguous_deferred_count stays healthy
    update_contour_status(
        tmp_path,
        "subqueues-sync",
        schema_version="1.0",
        status="ok",
        source_state="ok",
        checked_at=datetime(2026, 11, 30, 5, 49, tzinfo=KYIV_TZ),
        details={"new_streets_count": 1, "ambiguous_deferred_count": 27, "guard_failed": False},
    )
    ok_rep = evaluate_contour_health(tmp_path, "subqueues-sync", cfg, now=now)
    assert ok_rep.healthy is True

    # 2. Degraded (5xx/timeout) alerts only on consecutive_failures >= 3
    for _ in range(2):
        update_contour_status(
            tmp_path,
            "subqueues-sync",
            schema_version="1.0",
            status="degraded",
            source_state="http_error",
            checked_at=now,
            error="HTTP 503",
        )
    assert evaluate_contour_health(tmp_path, "subqueues-sync", cfg, now=now).healthy is True
    update_contour_status(
        tmp_path,
        "subqueues-sync",
        schema_version="1.0",
        status="degraded",
        source_state="http_error",
        checked_at=now,
        error="HTTP 503",
    )
    deg_rep = evaluate_contour_health(tmp_path, "subqueues-sync", cfg, now=now)
    assert deg_rep.healthy is False
    assert deg_rep.severity == "degraded"

    # 3. guard_failed -> immediate error + detailed GitHub Issue body
    update_contour_status(
        tmp_path,
        "subqueues-sync",
        schema_version="1.0",
        status="error",
        source_state="ok",
        checked_at=now,
        error="Guards failed",
        details={
            "guard_failed": True,
            "failed_guards": ["settlements_coverage", "max_churn_ratio"],
            "guards_summary": {
                "checks": {
                    "settlements_coverage": {
                        "details": {
                            "missing_settlements": [
                                {
                                    "settlement_id": "UA68040390030028388",
                                    "display_name": "с. Баглаї",
                                    "suggestions": ["с. Баглаи"],
                                }
                            ]
                        }
                    }
                }
            },
        },
    )
    guard_rep = evaluate_contour_health(tmp_path, "subqueues-sync", cfg, now=now)
    assert guard_rep.healthy is False
    assert guard_rep.severity == "error"
    assert guard_rep.reason == "guard_failed:settlements_coverage,max_churn_ratio"

    gh = FakeGitHubClient()
    sync_github_issues([guard_rep], gh, checked_at=now)
    assert len(gh.issues) == 1
    body = gh.issues[1]["body"]
    assert "settlements_coverage" in body
    assert "--accept-mass-change" in body
    assert "с. Баглаї" in body

    # 4. Stale after 05:48 + 60m deadline when last checked previous day
    update_contour_status(
        tmp_path,
        "subqueues-sync",
        schema_version="1.0",
        status="ok",
        source_state="ok",
        checked_at=datetime(2026, 11, 29, 14, 48, tzinfo=KYIV_TZ),
    )
    stale_sq = evaluate_contour_health(tmp_path, "subqueues-sync", cfg, now=now)
    assert stale_sq.healthy is False
    assert stale_sq.reason == "stale_contour"


def test_watchdog_workflow_last_success_freshness_override(tmp_path: Path) -> None:
    cfg = load_config(ROOT / "config.yaml")
    now = datetime(2026, 11, 30, 12, 0, tzinfo=KYIV_TZ)
    _seed_healthy_contours(tmp_path, now)

    # Stale emergency status (09:02) becomes healthy when Actions API shows 11:32 success.
    update_contour_status(
        tmp_path,
        "emergency",
        schema_version="1.0",
        status="ok",
        source_state="empty",
        checked_at=datetime(2026, 11, 30, 9, 2, tzinfo=KYIV_TZ),
    )
    stale_without_actions = evaluate_contour_health(tmp_path, "emergency", cfg, now=now)
    assert stale_without_actions.healthy is False
    assert stale_without_actions.reason == "stale_contour"

    fresh_actions_rep = evaluate_contour_health(
        tmp_path,
        "emergency",
        cfg,
        now=now,
        workflow_last_success_at=datetime(2026, 11, 30, 11, 32, tzinfo=KYIV_TZ),
    )
    assert fresh_actions_rep.healthy is True
    assert fresh_actions_rep.details.get("checked_via") == "github_actions"
    assert fresh_actions_rep.last_checked_at == "2026-11-30T11:32:00+02:00"

    # Error/attention in status.json still alerts even when workflow_last_success_at is fresh.
    update_contour_status(
        tmp_path,
        "gpv-today",
        schema_version="1.0",
        status="attention",
        source_state="ok",
        checked_at=datetime(2026, 11, 30, 9, 5, tzinfo=KYIV_TZ),
        error="Unparsed GPV block",
    )
    att_rep = evaluate_contour_health(
        tmp_path,
        "gpv-today",
        cfg,
        now=now,
        workflow_last_success_at=datetime(2026, 11, 30, 11, 35, tzinfo=KYIV_TZ),
    )
    assert att_rep.healthy is False
    assert att_rep.severity == "attention"

    # Rollover with old last_rollover_date still triggers stale_rollover even if Actions ran.
    update_contour_status(
        tmp_path,
        "rollover",
        schema_version="1.0",
        status="ok",
        source_state=None,
        checked_at=datetime(2026, 11, 29, 0, 3, tzinfo=KYIV_TZ),
        last_rollover_date=datetime(2026, 11, 29, 0, 3, tzinfo=KYIV_TZ).date(),
        archived=[],
        advanced=[],
    )
    roll_rep = evaluate_contour_health(
        tmp_path,
        "rollover",
        cfg,
        now=now,
        workflow_last_success_at=datetime(2026, 11, 30, 0, 3, tzinfo=KYIV_TZ),
    )
    assert roll_rep.healthy is False
    assert roll_rep.reason == "stale_rollover"

    # evaluate_all_contours forwards workflow_last_success mapping.
    all_reps = evaluate_all_contours(
        tmp_path,
        cfg,
        clock=FixedClock(now),
        workflow_last_success={"emergency": datetime(2026, 11, 30, 11, 32, tzinfo=KYIV_TZ)},
    )
    by_c = {r.contour: r for r in all_reps}
    assert by_c["emergency"].healthy is True
    assert by_c["emergency"].details.get("checked_via") == "github_actions"

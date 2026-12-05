"""Thin CLI runner for the window-aware Watchdog."""

from __future__ import annotations

import argparse
import json
import os
from collections.abc import Sequence
from dataclasses import asdict
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

from src.core.clock import SystemClock
from src.core.config import load_config
from src.core.watchdog import (
    CONTOUR_WORKFLOW_FILES,
    IssueSyncAction,
    RequestsGitHubActionsClient,
    RequestsGitHubIssueClient,
    evaluate_all_contours,
    ping_healthcheck,
    render_watchdog_markdown,
    sync_github_issues,
)


def build_parser() -> argparse.ArgumentParser:
    """Create CLI argument parser for run_watchdog."""
    parser = argparse.ArgumentParser(
        description="Evaluate operational contour health and optionally sync GitHub Issues.",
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
        "--sync-issues",
        action="store_true",
        help="Open/update/close GitHub Issues for unhealthy/recovered contours.",
    )
    parser.add_argument(
        "--check-actions-runs",
        action="store_true",
        help=(
            "Check GitHub Actions API for latest successful workflow runs when evaluating "
            "freshness."
        ),
    )
    parser.add_argument(
        "--repo",
        type=str,
        default=None,
        help="GitHub repository 'owner/name' (defaults to GITHUB_REPOSITORY env var).",
    )
    parser.add_argument(
        "--token-env",
        type=str,
        default="GITHUB_TOKEN",
        help="Environment variable holding GitHub API token (default: GITHUB_TOKEN).",
    )
    parser.add_argument(
        "--healthcheck-url",
        type=str,
        default=None,
        help="Optional dead-man's-switch URL pinged when all contours are healthy.",
    )
    parser.add_argument(
        "--summary-md",
        type=Path,
        default=None,
        help="Optional Markdown file path to append summary (e.g. GITHUB_STEP_SUMMARY).",
    )
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    """Run watchdog evaluation, optional GitHub Issue sync, and print JSON summary."""
    args = build_parser().parse_args(argv)
    config = load_config(args.config)
    tz = ZoneInfo(config.project.timezone)
    clock = SystemClock(tz=tz)
    now = clock.now()

    repo = args.repo or os.environ.get("GITHUB_REPOSITORY")
    token = os.environ.get(args.token_env)

    workflow_last_success: dict[str, datetime | None] | None = None
    if args.check_actions_runs and repo and token:
        actions_client = RequestsGitHubActionsClient(
            repo,
            token,
            user_agent=config.http.user_agent,
        )
        by_workflow: dict[str, datetime | None] = {}
        for wf_file in dict.fromkeys(CONTOUR_WORKFLOW_FILES.values()):
            by_workflow[wf_file] = actions_client.latest_successful_run_at(wf_file)
        workflow_last_success = {
            contour: by_workflow.get(wf_file)
            for contour, wf_file in CONTOUR_WORKFLOW_FILES.items()
        }

    reports = evaluate_all_contours(
        args.data_dir,
        config,
        clock=clock,
        workflow_last_success=workflow_last_success,
    )
    all_healthy = all(r.healthy for r in reports)

    issue_actions: list[IssueSyncAction] = []
    if args.sync_issues and repo and token:
        client = RequestsGitHubIssueClient(
            repo,
            token,
            user_agent=config.http.user_agent,
        )
        issue_actions = sync_github_issues(reports, client, checked_at=now)

    ping_ok: bool | None = None
    if args.healthcheck_url and all_healthy:
        ping_ok = ping_healthcheck(args.healthcheck_url)

    if args.summary_md is not None:
        args.summary_md.parent.mkdir(parents=True, exist_ok=True)
        with args.summary_md.open("a", encoding="utf-8", newline="\n") as fh:
            fh.write(render_watchdog_markdown(reports, checked_at=now))

    print(
        json.dumps(
            {
                "all_healthy": all_healthy,
                "reports": [asdict(r) for r in reports],
                "issue_actions": [asdict(a) for a in issue_actions],
                "healthcheck_pinged": ping_ok,
            },
            ensure_ascii=False,
        )
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

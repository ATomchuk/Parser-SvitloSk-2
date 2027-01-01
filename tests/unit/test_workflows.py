"""Contract tests for GitHub Actions operational workflows."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import yaml

ROOT = Path(__file__).resolve().parent.parent.parent
WORKFLOWS_DIR = ROOT / ".github" / "workflows"

DATA_WORKFLOWS = (
    "daily-rollover.yml",
    "emergency.yml",
    "planned.yml",
    "gpv-today.yml",
    "gpv-tomorrow.yml",
    "subqueues-sync.yml",
)


def _load_wf(name: str) -> dict[Any, Any]:
    data = yaml.safe_load((WORKFLOWS_DIR / name).read_text(encoding="utf-8"))
    assert isinstance(data, dict)
    return data


def test_all_expected_workflows_exist_and_parse() -> None:
    expected = {
        "ci.yml",
        "spike-probe.yml",
        *DATA_WORKFLOWS,
        "watchdog.yml",
        "panel.yml",
    }
    present = {path.name for path in WORKFLOWS_DIR.glob("*.yml")}
    assert expected.issubset(present)
    for name in expected:
        _load_wf(name)


def test_data_workflows_enforce_single_concurrency_group_and_permissions() -> None:
    for name in DATA_WORKFLOWS:
        wf = _load_wf(name)
        triggers = wf.get(True) or wf.get("on")
        assert isinstance(triggers, dict)
        assert "workflow_dispatch" in triggers
        assert "schedule" in triggers
        assert wf["permissions"] == {"contents": "write", "actions": "read"}
        assert wf["concurrency"] == {
            "group": "data-branch",
            "cancel-in-progress": False,
        }


def test_polling_workflows_have_quiet_noop_and_schedule_dedup() -> None:
    polling = (
        "emergency.yml",
        "planned.yml",
        "gpv-today.yml",
        "gpv-tomorrow.yml",
        "subqueues-sync.yml",
    )
    for name in polling:
        raw_text = (WORKFLOWS_DIR / name).read_text(encoding="utf-8")
        assert "--quiet-noop" in raw_text
        assert "id: dedup" in raw_text
        assert "steps.dedup.outputs.skip != 'true'" in raw_text

    assert "--heartbeat-minutes" in (WORKFLOWS_DIR / "emergency.yml").read_text(encoding="utf-8")
    assert "--heartbeat-minutes" in (WORKFLOWS_DIR / "planned.yml").read_text(encoding="utf-8")

    rollover_text = (WORKFLOWS_DIR / "daily-rollover.yml").read_text(encoding="utf-8")
    assert "id: dedup" in rollover_text
    assert "steps.dedup.outputs.skip != 'true'" in rollover_text
    assert "--quiet-noop" in rollover_text
    assert "LAST_KYIV_DAY" in rollover_text
    assert "-lt 3600" not in rollover_text


def test_watchdog_and_panel_workflows_permissions_and_concurrency() -> None:
    wd = _load_wf("watchdog.yml")
    wd_triggers = wd.get(True) or wd.get("on")
    assert isinstance(wd_triggers, dict)
    assert "workflow_dispatch" in wd_triggers and "schedule" in wd_triggers
    assert wd["permissions"] == {"contents": "read", "issues": "write", "actions": "read"}
    assert "--check-actions-runs" in (WORKFLOWS_DIR / "watchdog.yml").read_text(encoding="utf-8")

    panel = _load_wf("panel.yml")
    panel_triggers = panel.get(True) or panel.get("on")
    assert isinstance(panel_triggers, dict)
    assert panel_triggers["push"] == {"branches": ["data"]}
    assert "workflow_run" in panel_triggers
    assert panel_triggers["workflow_run"]["types"] == ["completed"]
    assert set(panel_triggers["workflow_run"]["workflows"]) == {
        "Daily Rollover",
        "Emergency Outages",
        "Planned Outages",
        "GPV Today",
        "GPV Tomorrow",
        "Subqueues Directory Sync",
    }
    assert panel["permissions"] == {"contents": "read", "pages": "write", "id-token": "write"}
    assert panel["concurrency"] == {"group": "pages", "cancel-in-progress": True}
    panel_text = (WORKFLOWS_DIR / "panel.yml").read_text(encoding="utf-8")
    assert "should_deploy" in panel_text


def test_subqueues_sync_workflow_contract() -> None:
    wf = _load_wf("subqueues-sync.yml")
    triggers = wf.get(True) or wf.get("on")
    assert isinstance(triggers, dict)
    dispatch_inputs = triggers["workflow_dispatch"]["inputs"]
    assert set(dispatch_inputs) == {"accept_mass_change", "dry_run"}
    assert [entry["cron"] for entry in triggers["schedule"]] == ["48 3,12 * * *"]

    raw_text = (WORKFLOWS_DIR / "subqueues-sync.yml").read_text(encoding="utf-8")
    assert "set +e" in raw_text
    assert 'if [ "${RC}" = "0" ] || [ "${RC}" = "10" ] || [ "${RC}" = "11" ]; then' in raw_text
    assert "subqueues_rules" not in raw_text

    steps = wf["jobs"]["subqueues-sync"]["steps"]
    step_names = [s.get("name") for s in steps]
    commit_idx = step_names.index("Commit and push data and status changes")
    notify_idx = step_names.index("Notify publisher of subqueues change")
    eval_idx = step_names.index("Evaluate sync exit code")
    assert notify_idx == commit_idx + 1
    assert eval_idx == notify_idx + 1

    commit_step = steps[commit_idx]
    assert commit_step["id"] == "commit-data"
    assert "git diff --cached --quiet -- data/subqueues/changes.json" in commit_step["run"]
    assert 'echo "pushed=true" >> "$GITHUB_OUTPUT"' in commit_step["run"]
    assert 'echo "changes_pushed=${CHANGES_UPDATED}" >> "$GITHUB_OUTPUT"' in commit_step["run"]

    notify_step = steps[notify_idx]
    assert notify_step["if"] == "steps.commit-data.outputs.changes_pushed == 'true'"
    assert notify_step["continue-on-error"] is True
    assert notify_step["env"]["DISPATCH_TOKEN"] == "${{ secrets.PUBLISHER_DISPATCH_TOKEN }}"
    notify_run = notify_step["run"]
    assert (
        "https://api.github.com/repos/ATomchuk/Publisher-SvitloSk-2/"
        "actions/workflows/subqueue-changes.yml/dispatches"
    ) in notify_run
    assert '-d \'{"ref":"main"}\'' in notify_run
    assert '"mode"' not in notify_run


def test_gpv_tomorrow_schedule_skips_outside_evening_kyiv_window() -> None:
    wf = _load_wf("gpv-tomorrow.yml")
    triggers = wf.get(True) or wf.get("on")
    assert isinstance(triggers, dict)
    assert [entry["cron"] for entry in triggers["schedule"]] == [
        "43 17 * * *",
        "13,28,43,58 18-21 * * *",
    ]
    raw_text = (WORKFLOWS_DIR / "gpv-tomorrow.yml").read_text(encoding="utf-8")
    assert 'KYIV_HOUR="$(TZ=Europe/Kyiv date +%H)"' in raw_text
    assert 'if [ "$((10#${KYIV_HOUR}))" -lt 19 ]; then' in raw_text

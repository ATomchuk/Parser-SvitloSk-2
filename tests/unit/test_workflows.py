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
        assert wf["permissions"] == {"contents": "write"}
        assert wf["concurrency"] == {
            "group": "data-branch",
            "cancel-in-progress": False,
        }


def test_watchdog_and_panel_workflows_permissions_and_concurrency() -> None:
    wd = _load_wf("watchdog.yml")
    wd_triggers = wd.get(True) or wd.get("on")
    assert isinstance(wd_triggers, dict)
    assert "workflow_dispatch" in wd_triggers and "schedule" in wd_triggers
    assert wd["permissions"] == {"contents": "read", "issues": "write"}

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
        "Watchdog",
    }
    assert panel["permissions"] == {"contents": "read", "pages": "write", "id-token": "write"}
    assert panel["concurrency"] == {"group": "pages", "cancel-in-progress": True}

"""Integration and unit tests for subqueues engine, runner, guards, and rollover pruning."""

from __future__ import annotations

import json
from collections.abc import Callable, Mapping
from datetime import datetime
from pathlib import Path
from typing import Any

import pytest
from jsonschema import Draft202012Validator, FormatChecker

from src.core.clock import KYIV_TZ, FixedClock
from src.core.config import load_config
from src.core.http import HttpClient, HttpResponse
from src.core.rollover import prune_subqueues_history
from src.core.storage import write_gzip_json
from src.core.subqueues import (
    StreetIdCollisionError,
    derive_street_id,
)
from src.core.subqueues.serialize import compute_mass_changes
from src.runners.run_subqueues_sync import execute_subqueues_sync
from tests.unit.test_subqueues_xlsx import (
    SyntheticCell,
    _base_shared_strings,
    _build_synthetic_xlsx,
    _header_rows,
)

ROOT = Path(__file__).resolve().parent.parent.parent
CONFIG_PATH = ROOT / "config.yaml"
REF_DIR = ROOT / "data" / "reference"
CITY_ID = "UA68040390010084208"
ZALISSYA_ID = "UA68040390250049887"
BAHLAI_ID = "UA68040390030028388"


def _validate_against_schema(payload: dict[str, Any], schema_name: str) -> None:
    schema = json.loads((ROOT / "schemas" / schema_name).read_text(encoding="utf-8"))
    Draft202012Validator(schema, format_checker=FormatChecker()).validate(payload)


def _make_community_xlsx(
    *,
    overrides: dict[tuple[str, str], list[tuple[str, str]]] | None = None,
    skip_settlement_ids: set[str] | None = None,
    extra_rows: list[tuple[str, str, str, str]] | None = None,
) -> bytes:
    """Build a valid synthetic .xlsx covering all 67 settlements of the community."""
    profile = json.loads((REF_DIR / "community-profile.json").read_text(encoding="utf-8"))
    settlement_defs: list[dict[str, Any]] = [profile["administrative_center"]]
    for ok in profile["starostynski_okruhy"]:
        settlement_defs.extend(ok["settlements"])

    rows_data: list[tuple[str, str, str, str]] = []
    for s in settlement_defs:
        sid = str(s["settlement_id"])
        if skip_settlement_ids and sid in skip_settlement_ids:
            continue
        display = f"{s['prefix']} {s['name']}"
        street = str(s["streets"][0]["full_name"])
        if overrides and (sid, street) in overrides:
            for houses, subq in overrides[(sid, street)]:
                rows_data.append((display, street, houses, subq))
        else:
            rows_data.append((display, street, "1, 2, 3, 4", "1.1. підчерга"))

    for item in extra_rows or []:
        rows_data.append(item)

    xml_rows = _header_rows()
    for idx, (s_name, st_name, houses_str, sq_label) in enumerate(rows_data, start=4):
        xml_rows.append(
            (
                idx,
                [
                    SyntheticCell(f"A{idx}", "inlineStr", s_name),
                    SyntheticCell(f"B{idx}", "inlineStr", st_name),
                    SyntheticCell(f"C{idx}", "inlineStr", houses_str),
                    SyntheticCell(f"D{idx}", "inlineStr", sq_label),
                ],
            )
        )
    return _build_synthetic_xlsx(xml_rows, shared_strings=_base_shared_strings())


class _MockTransport:
    def __init__(self, handler: Callable[[str, dict[str, str]], HttpResponse]) -> None:
        self._handler = handler

    def request(
        self,
        method: str,
        url: str,
        *,
        headers: Mapping[str, str] | None = None,
        data: Mapping[str, Any] | None = None,
        params: Mapping[str, Any] | None = None,
        timeout: int = 20,
    ) -> HttpResponse:
        del method, data, params, timeout
        return self._handler(url, dict(headers or {}))


def test_end_to_end_sync_idempotency_and_schema_validation(tmp_path: Path) -> None:
    data_dir = tmp_path / "data"
    xlsx_path = tmp_path / "Черги_на_відключення_Старокостянтинівський_РЕМ_23112026.xlsx"
    xlsx_path.write_bytes(
        _make_community_xlsx(
            extra_rows=[
                ("с. Залісся", "вул. Чужа Тестова", "1, 2", "2.1. підчерга"),
                ("с. Баглаї", "вул. Нова Однозначна", "10, 4гараж", "2.2. підчерга"),
            ]
        )
    )

    t1 = datetime(2026, 12, 2, 14, 48, tzinfo=KYIV_TZ)
    res1 = execute_subqueues_sync(
        CONFIG_PATH,
        data_dir,
        reference_dir=REF_DIR,
        local_xlsx_path=xlsx_path,
        clock=FixedClock(t1),
    )
    assert res1.exit_code == 0
    assert res1.status == "ok"
    assert res1.data_changed is True
    assert res1.new_streets_count == 1
    assert res1.ambiguous_deferred_count == 1

    # Validate all 6 files + status + manifest against JSON Schemas
    tree = json.loads((data_dir / "subqueues" / "tree.json").read_text(encoding="utf-8"))
    registry = json.loads((data_dir / "subqueues" / "registry.json").read_text(encoding="utf-8"))
    changes = json.loads((data_dir / "subqueues" / "changes.json").read_text(encoding="utf-8"))
    state = json.loads((data_dir / "subqueues" / "state.json").read_text(encoding="utf-8"))
    review = json.loads((data_dir / "status" / "subqueues-review.json").read_text(encoding="utf-8"))
    excluded = json.loads(
        (data_dir / "status" / "subqueues-excluded.json").read_text(encoding="utf-8")
    )
    status_sync = json.loads(
        (data_dir / "status" / "subqueues-sync.json").read_text(encoding="utf-8")
    )
    manifest_1 = json.loads((data_dir / "manifest.json").read_text(encoding="utf-8"))

    _validate_against_schema(tree, "subqueue-tree.schema.json")
    _validate_against_schema(registry, "subqueue-registry.schema.json")
    _validate_against_schema(changes, "subqueue-changes.schema.json")
    _validate_against_schema(state, "subqueue-state.schema.json")
    _validate_against_schema(review, "subqueue-review.schema.json")
    _validate_against_schema(excluded, "subqueue-excluded.schema.json")
    _validate_against_schema(status_sync, "status.schema.json")
    _validate_against_schema(manifest_1, "manifest.schema.json")

    assert changes["items"] == []
    assert "age_days" not in tree
    assert len(list((data_dir / "archive" / "subqueues").glob("2026-11-23_*.json.gz"))) == 1
    # Homonym village street deferred, unambiguous new street published
    rev_reasons = {it["reason"] for it in review["items"]}
    assert rev_reasons == {"ambiguous_in_rem", "new_street_in_xlsx"}
    assert not any("Чужа Тестова" in it["canonical_street"] for it in registry["items"])
    assert any("Нова Однозначна" in it["canonical_street"] for it in registry["items"])

    # Run 2 on later date with same XLSX -> exit 10, showcase sha256 identical
    t2 = datetime(2026, 12, 5, 5, 48, tzinfo=KYIV_TZ)
    res2 = execute_subqueues_sync(
        CONFIG_PATH,
        data_dir,
        reference_dir=REF_DIR,
        local_xlsx_path=xlsx_path,
        clock=FixedClock(t2),
    )
    assert res2.exit_code == 10
    assert res2.data_changed is False
    assert res2.age_days == 12
    manifest_2 = json.loads((data_dir / "manifest.json").read_text(encoding="utf-8"))
    for key in ("subqueues/tree", "subqueues/registry", "subqueues/changes"):
        assert manifest_2["datasets"][key]["sha256"] == manifest_1["datasets"][key]["sha256"]


def test_rename_detection_anti_noise_and_state_bootstrap(tmp_path: Path) -> None:
    data_dir = tmp_path / "data"
    xlsx_v1 = tmp_path / "Черги_01122026.xlsx"
    xlsx_v2 = tmp_path / "Черги_02122026.xlsx"
    xlsx_v3 = tmp_path / "Черги_03122026.xlsx"

    # Run 1: extra street with 4 houses + house 99 for miss_count test
    xlsx_v1.write_bytes(
        _make_community_xlsx(
            extra_rows=[
                ("с. Баглаї", "вул. Стара Тестова", "10, 11, 12, 13", "3.1. підчерга"),
                ("с. Баглаї", "вул. Нова Надія", "99, 100", "3.2. підчерга"),
            ]
        )
    )
    r1 = execute_subqueues_sync(
        CONFIG_PATH,
        data_dir,
        reference_dir=REF_DIR,
        local_xlsx_path=xlsx_v1,
        clock=FixedClock(datetime(2026, 12, 1, 14, 48, tzinfo=KYIV_TZ)),
    )
    assert r1.exit_code == 0
    state_1 = json.loads((data_dir / "subqueues" / "state.json").read_text(encoding="utf-8"))
    old_st_id = next(
        sid
        for sid, entry in state_1["street_registry"].items()
        if entry["current_key"] == "вул. Стара Тестова"
    )

    # Run 2: "вул. Стара Тестова" renamed to "вул. Нова Тестова" (4/4 houses match),
    # and house 99 missing once (miss_count=1 -> held active!)
    xlsx_v2.write_bytes(
        _make_community_xlsx(
            extra_rows=[
                ("с. Баглаї", "вул. Нова Тестова", "10, 11, 12, 13", "3.1. підчерга"),
                ("с. Баглаї", "вул. Нова Надія", "100", "4.1. підчерга"),
            ]
        )
    )
    r2 = execute_subqueues_sync(
        CONFIG_PATH,
        data_dir,
        reference_dir=REF_DIR,
        local_xlsx_path=xlsx_v2,
        clock=FixedClock(datetime(2026, 12, 2, 14, 48, tzinfo=KYIV_TZ)),
    )
    assert r2.exit_code == 0
    state_2 = json.loads((data_dir / "subqueues" / "state.json").read_text(encoding="utf-8"))
    reg_2 = json.loads((data_dir / "subqueues" / "registry.json").read_text(encoding="utf-8"))
    changes_2 = json.loads((data_dir / "subqueues" / "changes.json").read_text(encoding="utf-8"))

    assert state_2["street_registry"][old_st_id]["current_key"] == "вул. Нова Тестова"
    assert "вул. Стара Тестова" in state_2["street_registry"][old_st_id]["aliases"]
    assert changes_2["summary"]["street_renamed"] == 1
    assert not any(
        it["street_id"] == old_st_id and it["change_type"] in ("added", "removed")
        for it in changes_2["items"]
    )
    assert any(it["house_key"] == "99" for it in reg_2["items"])
    assert any(
        "miss_count" in v and v["miss_count"] == 1 for v in state_2["missing_houses"].values()
    )
    assert any(
        it["house"] == "100" and it["change_type"] == "subqueue_changed"
        for it in changes_2["items"]
    )

    # Run 3: new XLSX version where house 99 is still missing -> miss_count=2 -> removed
    xlsx_v3.write_bytes(
        _make_community_xlsx(
            extra_rows=[
                ("с. Баглаї", "вул. Нова Тестова", "10, 11, 12, 13", "3.1. підчерга"),
                ("с. Баглаї", "вул. Нова Надія", "100, 101", "4.1. підчерга"),
            ]
        )
    )
    r3 = execute_subqueues_sync(
        CONFIG_PATH,
        data_dir,
        reference_dir=REF_DIR,
        local_xlsx_path=xlsx_v3,
        clock=FixedClock(datetime(2026, 12, 3, 14, 48, tzinfo=KYIV_TZ)),
    )
    assert r3.exit_code == 0
    reg_3 = json.loads((data_dir / "subqueues" / "registry.json").read_text(encoding="utf-8"))
    changes_3 = json.loads((data_dir / "subqueues" / "changes.json").read_text(encoding="utf-8"))
    assert not any(it["house_key"] == "99" for it in reg_3["items"])
    assert any(it["house"] == "99" and it["change_type"] == "removed" for it in changes_3["items"])

    # Corrupt state.json -> automatic bootstrap from registry.json
    (data_dir / "subqueues" / "state.json").write_text("{corrupt", encoding="utf-8")
    r_boot = execute_subqueues_sync(
        CONFIG_PATH,
        data_dir,
        reference_dir=REF_DIR,
        local_xlsx_path=xlsx_v3,
        clock=FixedClock(datetime(2026, 12, 4, 14, 48, tzinfo=KYIV_TZ)),
    )
    assert r_boot.exit_code == 0
    assert r_boot.bootstrapped_state is True


def test_street_id_collision_escalation_and_abort(tmp_path: Path) -> None:
    import hashlib

    digest = hashlib.sha256(f"{CITY_ID}|вул. Нова".encode()).hexdigest()
    st8 = f"st-{digest[:8]}"
    st12 = f"st-{digest[:12]}"

    reg_8_taken = {
        st8: {
            "settlement_id": CITY_ID,
            "key_at_creation": "вул. Інша",
        }
    }
    assert derive_street_id(CITY_ID, "вул. Нова", reg_8_taken) == st12

    reg_both_taken = {
        st8: {"settlement_id": CITY_ID, "key_at_creation": "вул. Інша"},
        st12: {"settlement_id": CITY_ID, "key_at_creation": "вул. Третя"},
    }
    with pytest.raises(StreetIdCollisionError):
        derive_street_id(CITY_ID, "вул. Нова", reg_both_taken)

    # Unrecoverable corrupt state without registry.json -> exit 2
    data_dir = tmp_path / "broken"
    (data_dir / "subqueues").mkdir(parents=True)
    (data_dir / "subqueues" / "state.json").write_text("{broken", encoding="utf-8")
    r_err = execute_subqueues_sync(
        CONFIG_PATH,
        data_dir,
        reference_dir=REF_DIR,
        local_xlsx_path=tmp_path / "missing.xlsx",
        clock=FixedClock(datetime(2026, 12, 3, 14, 48, tzinfo=KYIV_TZ)),
    )
    assert r_err.exit_code == 2
    assert r_err.status == "error"


def test_failure_matrix_preserves_showcases_and_accept_mass_change(tmp_path: Path) -> None:
    data_dir = tmp_path / "data"
    cfg = load_config(CONFIG_PATH)
    now = datetime(2026, 12, 3, 14, 48, tzinfo=KYIV_TZ)

    # Seed valid showcase first
    good_xlsx = tmp_path / "good_01122026.xlsx"
    good_xlsx.write_bytes(_make_community_xlsx())
    assert (
        execute_subqueues_sync(
            CONFIG_PATH,
            data_dir,
            reference_dir=REF_DIR,
            local_xlsx_path=good_xlsx,
            clock=FixedClock(now),
        ).exit_code
        == 0
    )
    prev_tree_bytes = (data_dir / "subqueues" / "tree.json").read_bytes()

    gpv_html = '<a href="/Content/Uploads/GPV6/xls/Старокостянтинів_03122026.xlsx">XLSX</a>'

    def _run_http(xlsx_resp: HttpResponse) -> Any:
        client = HttpClient(
            cfg.http,
            transport=_MockTransport(
                lambda url, _h: (
                    HttpResponse(status_code=200, text=gpv_html, headers={}, url=url)
                    if url == cfg.sources.gpv_page
                    else xlsx_resp
                )
            ),
            sleep_fn=lambda _: None,
        )
        return execute_subqueues_sync(
            CONFIG_PATH,
            data_dir,
            reference_dir=REF_DIR,
            clock=FixedClock(now),
            http_client=client,
        )

    # 1. HTTP 403 -> blocked -> exit 1, error
    out_403 = _run_http(
        HttpResponse(status_code=403, text="Forbidden", headers={}, url="https://hoe.com.ua/f.xlsx")
    )
    assert out_403.exit_code == 1
    assert out_403.status == "error"
    assert out_403.source_state == "blocked"
    assert (data_dir / "subqueues" / "tree.json").read_bytes() == prev_tree_bytes

    # 2. HTTP 503 -> http_error -> exit 1, degraded
    out_503 = _run_http(
        HttpResponse(status_code=503, text="Down", headers={}, url="https://hoe.com.ua/f.xlsx")
    )
    assert out_503.exit_code == 1
    assert out_503.status == "degraded"
    assert out_503.source_state == "http_error"

    # 3. HTML instead of XLSX -> layout_changed -> exit 1, error
    out_html = _run_http(
        HttpResponse(
            status_code=200,
            text="<html>login</html>",
            headers={},
            url="https://hoe.com.ua/f.xlsx",
            content=b"<html>login</html>",
        )
    )
    assert out_html.exit_code == 1
    assert out_html.status == "error"
    assert out_html.source_state == "layout_changed"

    # 4. Guard failure: missing 1 settlement -> exit 2, showcases untouched
    bad_cov_xlsx = tmp_path / "bad_cov_03122026.xlsx"
    bad_cov_xlsx.write_bytes(_make_community_xlsx(skip_settlement_ids={BAHLAI_ID}))
    out_cov = execute_subqueues_sync(
        CONFIG_PATH,
        data_dir,
        reference_dir=REF_DIR,
        local_xlsx_path=bad_cov_xlsx,
        clock=FixedClock(now),
    )
    assert out_cov.exit_code == 2
    assert out_cov.guard_failed is True
    assert "settlements_coverage" in out_cov.failed_guards
    assert (data_dir / "subqueues" / "tree.json").read_bytes() == prev_tree_bytes

    # 5. Mass churn (> 30%) fails without flag, succeeds with --accept-mass-change
    mass_xlsx = tmp_path / "mass_03122026.xlsx"
    profile = json.loads((REF_DIR / "community-profile.json").read_text(encoding="utf-8"))
    mass_overrides = {
        (CITY_ID, str(profile["administrative_center"]["streets"][0]["full_name"])): [
            ("1, 2, 3, 4", "6.2. підчерга")
        ]
    }
    for ok in profile["starostynski_okruhy"]:
        for s in ok["settlements"][:25]:
            mass_overrides[(str(s["settlement_id"]), str(s["streets"][0]["full_name"]))] = [
                ("1, 2, 3, 4", "6.2. підчерга")
            ]
    mass_xlsx.write_bytes(_make_community_xlsx(overrides=mass_overrides))

    out_mass_fail = execute_subqueues_sync(
        CONFIG_PATH,
        data_dir,
        reference_dir=REF_DIR,
        local_xlsx_path=mass_xlsx,
        clock=FixedClock(now),
    )
    assert out_mass_fail.exit_code == 2
    assert "max_churn_ratio" in out_mass_fail.failed_guards
    assert (data_dir / "subqueues" / "tree.json").read_bytes() == prev_tree_bytes

    out_mass_ok = execute_subqueues_sync(
        CONFIG_PATH,
        data_dir,
        reference_dir=REF_DIR,
        local_xlsx_path=mass_xlsx,
        accept_mass_change=True,
        clock=FixedClock(now),
    )
    assert out_mass_ok.exit_code == 0
    assert out_mass_ok.data_changed is True


def test_prune_subqueues_history_pins_latest_and_keeps_min_two_archives(tmp_path: Path) -> None:
    data_dir = tmp_path / "data"
    changes_path = data_dir / "subqueues" / "changes.json"
    changes_path.parent.mkdir(parents=True, exist_ok=True)
    changes_payload = {
        "schema_version": "1.0",
        "status": "ok",
        "community_id": "UA68040390000011141",
        "generated_at": "2026-12-30T00:03:00+02:00",
        "latest_reference_version": "2026-10-15",
        "retention_policy": {"window_days": 30, "pinned_latest_batch_if_stale": True},
        "summary": {
            "total_events": 3,
            "subqueue_changed": 3,
            "added": 0,
            "removed": 0,
            "street_renamed": 0,
            "mass_changes": [],
        },
        "items": [
            {
                "change_id": "chg-old-1",
                "detected_at": "2026-10-01T14:48:00+02:00",
                "reference_version": "2026-10-01",
                "previous_reference_version": None,
                "change_type": "subqueue_changed",
                "settlement_id": CITY_ID,
                "settlement": "м. Старокостянтинів",
                "street_id": "st-a1b2c3d4",
                "street": "вул. Миру",
                "house": "1",
                "old_subqueues": ["1.1"],
                "new_subqueues": ["1.2"],
            },
            {
                "change_id": "chg-pinned-latest",
                "detected_at": "2026-10-15T14:48:00+02:00",
                "reference_version": "2026-10-15",
                "previous_reference_version": "2026-10-01",
                "change_type": "subqueue_changed",
                "settlement_id": CITY_ID,
                "settlement": "м. Старокостянтинів",
                "street_id": "st-a1b2c3d4",
                "street": "вул. Миру",
                "house": "2",
                "old_subqueues": ["2.1"],
                "new_subqueues": ["2.2"],
            },
            {
                "change_id": "chg-recent",
                "detected_at": "2026-12-20T14:48:00+02:00",
                "reference_version": "2026-12-20",
                "previous_reference_version": "2026-10-15",
                "change_type": "subqueue_changed",
                "settlement_id": CITY_ID,
                "settlement": "м. Старокостянтинів",
                "street_id": "st-a1b2c3d4",
                "street": "вул. Миру",
                "house": "3",
                "old_subqueues": ["3.1"],
                "new_subqueues": ["3.2"],
            },
        ],
    }
    changes_path.write_text(json.dumps(changes_payload), encoding="utf-8")

    for stem in ("2026-10-01_11111111", "2026-10-10_22222222", "2026-10-20_33333333"):
        write_gzip_json(data_dir / "archive" / "subqueues" / f"{stem}.json.gz", {"ok": True})

    now = datetime(2026, 12, 30, 0, 3, tzinfo=KYIV_TZ)
    changed, pruned = prune_subqueues_history(
        data_dir,
        now.date(),
        changes_window_days=30,
        archive_days=30,
        now=now,
    )
    assert changed is True
    assert pruned == ["archive/subqueues/2026-10-01_11111111.json.gz"]

    updated_changes = json.loads(changes_path.read_text(encoding="utf-8"))
    kept_ids = [it["change_id"] for it in updated_changes["items"]]
    assert kept_ids == ["chg-pinned-latest", "chg-recent"]
    assert updated_changes["summary"]["total_events"] == 2
    remaining_archives = sorted(
        p.name for p in (data_dir / "archive" / "subqueues").glob("*.json.gz")
    )
    assert remaining_archives == ["2026-10-10_22222222.json.gz", "2026-10-20_33333333.json.gz"]


def test_engine_merges_comma_house_block_without_false_missing_house_review(
    tmp_path: Path,
) -> None:
    data_dir = tmp_path / "data"
    xlsx_path = tmp_path / "Черги_на_відключення_Старокостянтинівський_РЕМ_07122026.xlsx"
    xlsx_path.write_bytes(
        _make_community_xlsx(
            extra_rows=[
                ("м. Старокостянтинів", "вул. Острозького", "13,б.1, 14", "4.2. підчерга"),
                ("с. Баглаї", "вул. Центральна", "бл 1, 2", "1.1. підчерга"),
            ]
        )
    )

    t1 = datetime(2026, 12, 16, 10, 0, tzinfo=KYIV_TZ)
    res = execute_subqueues_sync(
        CONFIG_PATH,
        data_dir,
        reference_dir=REF_DIR,
        local_xlsx_path=xlsx_path,
        clock=FixedClock(t1),
    )
    assert res.exit_code == 0

    tree = json.loads((data_dir / "subqueues" / "tree.json").read_text(encoding="utf-8"))
    ostroz_houses = tree["administrative_center"]["streets"]["вул. Острозького"]["houses"]
    assert ostroz_houses == {"13 блок 1": ["4.2"], "14": ["4.2"]}

    review = json.loads((data_dir / "status" / "subqueues-review.json").read_text(encoding="utf-8"))
    missing_items = [it for it in review["items"] if it["reason"] == "missing_house_number"]
    assert len(missing_items) == 1
    assert missing_items[0]["settlement_id"] == BAHLAI_ID
    assert missing_items[0]["sample_houses"] == ["бл 1"]


def test_compute_mass_changes_thresholds_and_sorting() -> None:
    def _mk_item(
        idx: int,
        ref: str,
        sid: str,
        settlement: str,
        old_sq: list[str],
        new_sq: list[str],
    ) -> dict[str, Any]:
        return {
            "change_id": f"chg-{ref}-{sid}-{idx}",
            "detected_at": f"{ref}T14:48:00+02:00",
            "reference_version": ref,
            "previous_reference_version": "2026-12-01",
            "change_type": "subqueue_changed",
            "settlement_id": sid,
            "settlement": settlement,
            "street_id": "st-a1b2c3d4",
            "street": "вул. Миру",
            "house": str(idx),
            "old_subqueues": old_sq,
            "new_subqueues": new_sq,
        }

    items: list[dict[str, Any]] = []
    # Small village: 3/4 houses changed (75% >= 50%, total >= 3) -> MUST be included
    for i in range(1, 4):
        items.append(_mk_item(i, "2026-12-22", "UA_VILL", "с. Маленьке", ["2.1"], ["3.1"]))
    # Large city: 10 houses changed (>= 10) -> MUST be included
    for i in range(1, 11):
        items.append(_mk_item(i, "2026-12-20", "UA_CITY", "м. Велике", ["6.2"], ["5.2"]))
    # Large city: 2 houses changed (neither >= 10 nor >= 50%) -> MUST be excluded
    for i in range(1, 3):
        items.append(_mk_item(i, "2026-12-22", "UA_CITY", "м. Велике", ["1.1"], ["1.2"]))
    # Tiny settlement: 2/2 houses changed (total < 3, count < 10) -> MUST be excluded
    for i in range(1, 3):
        items.append(_mk_item(i, "2026-12-22", "UA_TINY", "с. Крихітне", ["4.1"], ["4.2"]))

    result = compute_mass_changes(
        items,
        settlement_totals={"UA_VILL": 4, "UA_CITY": 500, "UA_TINY": 2},
    )
    assert result == [
        {
            "reference_version": "2026-12-22",
            "detected_at": "2026-12-22T14:48:00+02:00",
            "settlement_id": "UA_VILL",
            "settlement": "с. Маленьке",
            "old_subqueues": ["2.1"],
            "new_subqueues": ["3.1"],
            "changed_count": 3,
            "total_addresses": 4,
        },
        {
            "reference_version": "2026-12-20",
            "detected_at": "2026-12-20T14:48:00+02:00",
            "settlement_id": "UA_CITY",
            "settlement": "м. Велике",
            "old_subqueues": ["6.2"],
            "new_subqueues": ["5.2"],
            "changed_count": 10,
            "total_addresses": 500,
        },
    ]


def test_engine_populates_and_prune_recomputes_mass_changes(tmp_path: Path) -> None:
    data_dir = tmp_path / "data"
    xlsx_v1 = tmp_path / "Черги_на_відключення_Старокостянтинівський_РЕМ_10122026.xlsx"
    xlsx_v1.write_bytes(
        _make_community_xlsx(
            extra_rows=[
                ("с. Баглаї", "вул. Центральна", "1, 2, 3, 4", "2.1. підчерга"),
                ("м. Старокостянтинів", "вул. Миру", "1, 2, 3, 4, 5", "6.2. підчерга"),
            ]
        )
    )
    out1 = execute_subqueues_sync(
        CONFIG_PATH,
        data_dir,
        reference_dir=REF_DIR,
        local_xlsx_path=xlsx_v1,
        clock=FixedClock(datetime(2026, 12, 10, 14, 48, tzinfo=KYIV_TZ)),
    )
    assert out1.exit_code == 0

    # Wave 2: all 4 houses of с. Баглаї switch 2.1 -> 3.1 (100%), plus 1 house in city (20%)
    xlsx_v2 = tmp_path / "Черги_на_відключення_Старокостянтинівський_РЕМ_22122026.xlsx"
    xlsx_v2.write_bytes(
        _make_community_xlsx(
            extra_rows=[
                ("с. Баглаї", "вул. Центральна", "1, 2, 3, 4", "3.1. підчерга"),
                ("м. Старокостянтинів", "вул. Миру", "1", "5.2. підчерга"),
                ("м. Старокостянтинів", "вул. Миру", "2, 3, 4, 5", "6.2. підчерга"),
            ]
        )
    )
    out2 = execute_subqueues_sync(
        CONFIG_PATH,
        data_dir,
        reference_dir=REF_DIR,
        local_xlsx_path=xlsx_v2,
        clock=FixedClock(datetime(2026, 12, 22, 14, 48, tzinfo=KYIV_TZ)),
    )
    assert out2.exit_code == 0

    changes_path = data_dir / "subqueues" / "changes.json"
    changes = json.loads(changes_path.read_text(encoding="utf-8"))
    validator = Draft202012Validator(
        json.loads((ROOT / "schemas" / "subqueue-changes.schema.json").read_text(encoding="utf-8")),
        format_checker=FormatChecker(),
    )
    validator.validate(changes)
    assert len(changes["summary"]["mass_changes"]) == 1
    mc = changes["summary"]["mass_changes"][0]
    assert mc["settlement_id"] == BAHLAI_ID
    assert mc["old_subqueues"] == ["2.1"]
    assert mc["new_subqueues"] == ["3.1"]
    assert mc["changed_count"] == 4
    # _make_community_xlsx adds 4 baseline houses + 4 on вул. Центральна (4/8 = 50%).
    assert mc["total_addresses"] == 8

    # Inject an expired old mass change batch (> 30 days) and verify prune removes it
    old_items = [
        {
            "change_id": f"chg-old-mass-{i}",
            "detected_at": "2026-10-01T14:48:00+02:00",
            "reference_version": "2026-10-01",
            "previous_reference_version": None,
            "change_type": "subqueue_changed",
            "settlement_id": BAHLAI_ID,
            "settlement": "с. Баглаї",
            "street_id": "st-a1b2c3d4",
            "street": "вул. Центральна",
            "house": str(i),
            "old_subqueues": ["3.1"],
            "new_subqueues": ["2.1"],
        }
        for i in range(1, 5)
    ]
    changes["items"] = old_items + changes["items"]
    changes["summary"]["mass_changes"].append(
        {
            "reference_version": "2026-10-01",
            "detected_at": "2026-10-01T14:48:00+02:00",
            "settlement_id": BAHLAI_ID,
            "settlement": "с. Баглаї",
            "old_subqueues": ["3.1"],
            "new_subqueues": ["2.1"],
            "changed_count": 4,
            "total_addresses": 4,
        }
    )
    changes_path.write_text(json.dumps(changes, ensure_ascii=False), encoding="utf-8")

    now_prune = datetime(2026, 12, 30, 0, 3, tzinfo=KYIV_TZ)
    changed, _ = prune_subqueues_history(
        data_dir,
        now_prune.date(),
        changes_window_days=30,
        archive_days=30,
        now=now_prune,
    )
    assert changed is True
    after_prune = json.loads(changes_path.read_text(encoding="utf-8"))
    validator.validate(after_prune)
    assert [m["reference_version"] for m in after_prune["summary"]["mass_changes"]] == [
        "2026-12-22"
    ]

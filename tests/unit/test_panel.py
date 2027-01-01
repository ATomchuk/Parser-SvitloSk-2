"""Unit tests for static HTML Pages monitoring panel and site builder."""

from __future__ import annotations

import json
from datetime import datetime
from pathlib import Path
from typing import Any

from src.core.clock import KYIV_TZ, FixedClock
from src.core.config import load_config
from src.core.gpv import ALL_LIGHT_GRID_48, SUBQUEUE_IDS
from src.core.manifest import canonical_sha256
from src.core.panel import build_pages_site, render_panel_html
from src.core.rollover import build_empty_gpv_slice, run_rollover
from src.core.status import (
    UnrecognizedObservation,
    update_contour_status,
    update_unrecognized_addresses,
)
from src.core.storage import atomic_write_json
from src.runners import build_panel

ROOT = Path(__file__).resolve().parent.parent.parent


def test_render_panel_html_and_build_pages_site_with_xss_escaping(tmp_path: Path) -> None:
    cfg = load_config(ROOT / "config.yaml")
    data_dir = tmp_path / "data"
    site_dir = tmp_path / "_site"
    now = datetime(2026, 11, 30, 14, 0, tzinfo=KYIV_TZ)

    run_rollover(data_dir, cfg, clock=FixedClock(now))

    gpv_today = build_empty_gpv_slice(
        "today",
        target_date=now.date(),
        generated_at=now,
        source_url=cfg.sources.gpv_page,
        status="updated",
    )
    gpv_today["revision"] = 2
    gpv_today["changed_subqueues"] = ["1.1"]
    gpv_today["subqueues"]["1.1"] = {
        "intervals": [{"from": "10:00", "to": "12:00"}],
        "grid_48": ALL_LIGHT_GRID_48[:20] + "0000" + ALL_LIGHT_GRID_48[24:],
    }
    gpv_today["revisions_summary"] = [
        {
            "revision": 2,
            "at": "2026-11-30T13:55:00+02:00",
            "mode": "delta_addition",
            "changed_subqueues": ["1.1"],
        }
    ]
    atomic_write_json(data_dir / "gpv" / "today.json", gpv_today)

    update_contour_status(
        data_dir,
        "gpv-today",
        schema_version="1.0",
        status="ok",
        source_state="ok",
        checked_at=now,
        data_changed=True,
    )
    update_unrecognized_addresses(
        data_dir,
        [
            UnrecognizedObservation(
                settlement_id="UA68040390010084208",
                settlement="м. Старокостянтинів",
                raw_street="<script>alert(1)</script>",
                houses=("1",),
            )
        ],
        schema_version="1.0",
        updated_at=now,
    )

    # Plant operational raw folder that MUST NOT be published in _site/data.
    op_raw = data_dir / "operational" / "raw" / "2026-11-30"
    op_raw.mkdir(parents=True, exist_ok=True)
    (op_raw / "secret.html.gz").write_bytes(b"internal")

    # Seed subqueues outputs including internal state.json (must stay excluded from _site)
    atomic_write_json(
        data_dir / "subqueues" / "tree.json",
        {
            "schema_version": "1.0",
            "status": "ok",
            "community_id": cfg.community.community_id,
            "reference_version": "2026-11-23",
            "source_sha256": "a" * 64,
            "generated_at": "2026-11-30T14:00:00+02:00",
            "counts": {"settlements": 67, "streets": 698, "addresses": 14512},
            "administrative_center": {
                "settlement_id": "UA1",
                "settlement": "м. Старокостянтинів",
                "streets": {},
            },
            "starostynski_okruhy": [],
        },
    )
    atomic_write_json(
        data_dir / "subqueues" / "registry.json",
        {
            "counts": {"addresses": 14512, "multi_subqueue": 97},
            "items": [],
        },
    )
    atomic_write_json(
        data_dir / "subqueues" / "changes.json",
        {
            "latest_reference_version": "2026-11-23",
            "summary": {
                "total_events": 1,
                "subqueue_changed": 1,
                "added": 0,
                "removed": 0,
                "street_renamed": 0,
                "mass_changes": [
                    {
                        "reference_version": "2026-11-23",
                        "detected_at": "2026-11-23T14:48:00+02:00",
                        "settlement_id": "UA68040390220012345",
                        "settlement": "с. <Загірне>",
                        "old_subqueues": ["2.1"],
                        "new_subqueues": ["3.1"],
                        "changed_count": 42,
                        "total_addresses": 42,
                    }
                ],
            },
            "items": [
                {
                    "reference_version": "2026-11-23",
                    "change_type": "subqueue_changed",
                    "settlement": "м. Старокостянтинів",
                    "street": "вул. Миру",
                    "house": "15",
                }
            ],
        },
    )
    atomic_write_json(data_dir / "subqueues" / "state.json", {"secret": "internal"})
    update_contour_status(
        data_dir,
        "subqueues-sync",
        schema_version="1.0",
        status="ok",
        source_state="ok",
        checked_at=now,
        details={
            "reference_version": "2026-11-23",
            "age_days": 7,
            "new_streets_count": 1,
            "ambiguous_deferred_count": 27,
        },
    )
    atomic_write_json(
        data_dir / "display" / "today.json",
        {
            "schema_version": "1.0",
            "dataset": "display",
            "slice": "today",
            "date": "2026-11-29",
            "generated_at": "2026-11-29T12:00:00+02:00",
            "status": "ok",
            "sections": [],
        },
    )
    atomic_write_json(
        data_dir / "display" / "tomorrow.json",
        {
            "schema_version": "1.0",
            "dataset": "display",
            "slice": "tomorrow",
            "date": "2026-11-30",
            "generated_at": "2026-11-29T12:00:00+02:00",
            "status": "ok",
            "sections": [],
        },
    )
    atomic_write_json(
        data_dir / "display" / "summary.json",
        {
            "schema_version": "1.0",
            "dataset": "display",
            "slice": "summary",
            "date": "2026-11-29",
            "generated_at": "2026-11-29T12:00:00+02:00",
            "status": "ok",
            "health": {"state": "ok", "checked_at": None, "stale_contours": []},
        },
    )
    atomic_write_json(
        data_dir / "status" / "subqueues-review.json",
        {
            "items": [
                {
                    "reason": "ambiguous_in_rem",
                    "settlement": "с. Залісся",
                    "raw_street": "<img src=x onerror=alert(1)>",
                    "sample_houses": ["1", "2"],
                }
            ]
        },
    )

    html_text = render_panel_html(data_dir, generated_at=now)
    assert "Світлофор контурів" in html_text
    assert "<strong>stats</strong>" in html_text
    assert "<strong>subqueues-sync</strong>" in html_text
    assert "Аналітика відключень" in html_text
    assert "Довідник підчерг" in html_text
    assert "2026-11-23" in html_text
    assert "14512" in html_text
    assert "Мультипідчергових: <b>97</b>" in html_text
    assert "Масові зміни (30 дн.):" in html_text
    assert "с. &lt;Загірне&gt;" in html_text
    assert "(42/42: 2.1 → 3.1)" in html_text
    assert "Будинки з живленням від 2+ ліній" in html_text
    assert "Стан ГПВ (12 × 48 капсул)" in html_text
    assert "<script>alert(1)</script>" not in html_text
    assert "<img src=x onerror=alert(1)>" not in html_text
    assert "&lt;script&gt;alert(1)&lt;/script&gt;" in html_text
    assert "&lt;img src=x onerror=alert(1)&gt;" in html_text
    for sq in SUBQUEUE_IDS:
        assert sq in html_text

    status_page = build_pages_site(data_dir, site_dir, generated_at=now)
    assert status_page.is_file()
    assert (site_dir / "index.html").is_file()
    assert (site_dir / ".nojekyll").is_file()
    assert (site_dir / "data" / "manifest.json").is_file()
    assert (site_dir / "data" / "gpv" / "today.json").is_file()
    assert (site_dir / "data" / "stats" / "daily.json").is_file()
    assert (site_dir / "data" / "stats" / "weekly.json").is_file()
    assert (site_dir / "data" / "subqueues" / "tree.json").is_file()
    assert (site_dir / "data" / "subqueues" / "registry.json").is_file()
    src_reg_bytes = (data_dir / "subqueues" / "registry.json").read_bytes()
    site_reg_bytes = (site_dir / "data" / "subqueues" / "registry.json").read_bytes()
    assert b"\n" not in site_reg_bytes
    assert len(site_reg_bytes) <= len(src_reg_bytes)
    assert json.loads(site_reg_bytes.decode("utf-8")) == json.loads(src_reg_bytes.decode("utf-8"))
    assert (site_dir / "data" / "subqueues" / "changes.json").is_file()
    src_ch_bytes = (data_dir / "subqueues" / "changes.json").read_bytes()
    site_ch_bytes = (site_dir / "data" / "subqueues" / "changes.json").read_bytes()
    assert b"\n" not in site_ch_bytes
    assert len(site_ch_bytes) <= len(src_ch_bytes)
    assert canonical_sha256(json.loads(site_ch_bytes.decode("utf-8"))) == canonical_sha256(
        json.loads(src_ch_bytes.decode("utf-8"))
    )
    for disp_name in ("today.json", "tomorrow.json", "summary.json"):
        src_disp_bytes = (data_dir / "display" / disp_name).read_bytes()
        site_disp_bytes = (site_dir / "data" / "display" / disp_name).read_bytes()
        assert b"\n" not in site_disp_bytes
        assert len(site_disp_bytes) < len(src_disp_bytes)
        src_disp_obj = json.loads(src_disp_bytes.decode("utf-8"))
        site_disp_obj = json.loads(site_disp_bytes.decode("utf-8"))
        assert canonical_sha256(site_disp_obj) == canonical_sha256(src_disp_obj)
    assert not (site_dir / "data" / "subqueues" / "state.json").exists()
    assert not (site_dir / "data" / "operational").exists()


def test_build_panel_cli_smoke(tmp_path: Path, capsys: Any) -> None:
    cfg = load_config(ROOT / "config.yaml")
    data_dir = tmp_path / "data"
    out_dir = tmp_path / "_site"
    run_rollover(
        data_dir,
        cfg,
        clock=FixedClock(datetime(2026, 11, 30, 0, 3, tzinfo=KYIV_TZ)),
    )

    exit_code = build_panel.main(
        [
            "--config",
            str(ROOT / "config.yaml"),
            "--data-dir",
            str(data_dir),
            "--output-dir",
            str(out_dir),
        ]
    )
    assert exit_code == 0
    out = json.loads(capsys.readouterr().out)
    assert out["has_manifest"] is True
    assert (out_dir / "status" / "index.html").is_file()

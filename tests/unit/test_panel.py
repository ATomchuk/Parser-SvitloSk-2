"""Unit tests for static HTML Pages monitoring panel and site builder."""

from __future__ import annotations

import json
from datetime import datetime
from pathlib import Path
from typing import Any

from src.core.clock import KYIV_TZ, FixedClock
from src.core.config import load_config
from src.core.gpv import ALL_LIGHT_GRID_48, SUBQUEUE_IDS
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

    html_text = render_panel_html(data_dir, generated_at=now)
    assert "Світлофор контурів" in html_text
    assert "<strong>stats</strong>" in html_text
    assert "Аналітика відключень" in html_text
    assert "Стан ГПВ (12 × 48 капсул)" in html_text
    assert "<script>alert(1)</script>" not in html_text
    assert "&lt;script&gt;alert(1)&lt;/script&gt;" in html_text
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

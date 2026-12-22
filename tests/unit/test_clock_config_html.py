"""Unit tests for clock, config loader, and HTML helpers."""

from __future__ import annotations

from datetime import UTC, date, datetime
from pathlib import Path
from zoneinfo import ZoneInfo

import pytest

from src.core.clock import (
    KYIV_TZ,
    FixedClock,
    SystemClock,
    day_bounds,
    event_intersects_day,
    format_iso,
)
from src.core.config import ConfigError, load_config
from src.core.html import (
    block_sha256,
    extract_clean_text_lines,
    find_by_tag_and_classes,
    parse_html,
    segment_text_lines,
    select_elements,
    split_by_hr,
)

ROOT = Path(__file__).resolve().parent.parent.parent


def test_fixed_and_system_clock() -> None:
    utc_dt = datetime(2026, 11, 29, 10, 0, tzinfo=ZoneInfo("UTC"))
    clock = FixedClock(utc_dt)
    assert clock.now() == datetime(2026, 11, 29, 12, 0, tzinfo=KYIV_TZ)
    assert clock.today() == date(2026, 11, 29)
    assert format_iso(utc_dt) == "2026-11-29T12:00:00+02:00"

    with pytest.raises(ValueError, match="timezone-aware"):
        FixedClock(datetime(2026, 11, 29, 12, 0))

    sys_clock = SystemClock()
    assert sys_clock.now().tzinfo is not None


def test_day_bounds_across_dst_transitions() -> None:
    spring_start, spring_end = day_bounds(date(2026, 3, 29))
    assert (spring_end.astimezone(UTC) - spring_start.astimezone(UTC)).total_seconds() == 23 * 3600

    autumn_start, autumn_end = day_bounds(date(2026, 10, 25))
    assert (autumn_end.astimezone(UTC) - autumn_start.astimezone(UTC)).total_seconds() == 25 * 3600


def test_event_intersects_day_boundaries() -> None:
    target = date(2026, 11, 30)
    # Ends exactly at target 00:00 -> belongs only to previous day.
    assert not event_intersects_day(
        datetime(2026, 11, 29, 22, 0, tzinfo=KYIV_TZ),
        datetime(2026, 11, 30, 0, 0, tzinfo=KYIV_TZ),
        target,
    )
    # Crosses midnight into target day.
    assert event_intersects_day(
        datetime(2026, 11, 29, 23, 0, tzinfo=KYIV_TZ),
        datetime(2026, 11, 30, 2, 0, tzinfo=KYIV_TZ),
        target,
    )
    # Multi-day span covering entire target day.
    assert event_intersects_day(
        datetime(2026, 11, 29, 18, 0, tzinfo=KYIV_TZ),
        datetime(2026, 12, 1, 8, 0, tzinfo=KYIV_TZ),
        target,
    )
    # Point event (ends_at == starts_at).
    assert event_intersects_day(
        datetime(2026, 11, 30, 0, 0, tzinfo=KYIV_TZ),
        datetime(2026, 11, 30, 0, 0, tzinfo=KYIV_TZ),
        target,
    )
    # Open-ended event starting before next day intersects target day, future start does not.
    assert event_intersects_day(
        datetime(2026, 11, 29, 20, 0, tzinfo=KYIV_TZ),
        None,
        target,
    )
    assert not event_intersects_day(
        datetime(2026, 12, 1, 0, 0, tzinfo=KYIV_TZ),
        None,
        target,
    )
    with pytest.raises(ValueError, match="timezone-aware"):
        event_intersects_day(datetime(2026, 11, 30, 10, 0), None, target)


def test_load_real_config_and_reject_invalid(tmp_path: Path) -> None:
    cfg = load_config(ROOT / "config.yaml")
    assert cfg.project.timezone == "Europe/Kyiv"
    assert cfg.community.rem_id == 12
    assert cfg.community.community_id == "UA68040390000011141"
    assert cfg.http.request_delay_ms == (350, 800)
    assert cfg.outages.planned_horizon_days == 7
    assert cfg.retention.operational_days == 10
    assert cfg.retention.archive_days == 35
    assert cfg.retention.stats_days == 35
    assert cfg.retention.stats_weekly_weeks == 12
    assert cfg.retention.stats_monthly_months == 14
    assert cfg.retention.subqueues_changes_days == 30
    assert cfg.retention.subqueues_archive_days == 35
    assert cfg.stats.weekly_recompute_weeks == 4
    assert cfg.subqueues.timeout_seconds == 30
    assert cfg.subqueues.retries == 3
    assert cfg.subqueues.max_compressed_bytes == 8 * 1024 * 1024
    assert cfg.subqueues.max_uncompressed_bytes == 40 * 1024 * 1024
    assert cfg.subqueues.max_zip_entries == 500
    assert cfg.subqueues.overlay_dir == "data/reference/subqueues_rules"
    assert cfg.subqueues.guards.min_addresses_ratio_vs_prev == 0.90
    assert cfg.subqueues.guards.max_vanished_streets_ratio == 0.01
    assert cfg.subqueues.guards.max_churn_ratio == 0.30
    assert cfg.subqueues.guards.max_review_ratio == 0.05
    assert cfg.watchdog.stats.scheduled_run == "00:03"
    assert cfg.watchdog.stats.grace_minutes == 120
    assert cfg.watchdog.subqueues_sync.scheduled_runs == ("05:48", "14:48")
    assert cfg.watchdog.subqueues_sync.grace_minutes == 60

    with pytest.raises(ConfigError, match="not found"):
        load_config(tmp_path / "missing.yaml")

    bad_cfg = tmp_path / "bad.yaml"
    raw = (ROOT / "config.yaml").read_text(encoding="utf-8")
    bad_cfg.write_text(
        raw.replace("request_delay_ms: [350, 800]", "request_delay_ms: [900, 100]"),
        encoding="utf-8",
    )
    with pytest.raises(ConfigError, match="low <= high"):
        load_config(bad_cfg)

    # Backward-compatible defaults when optional stats/retention/watchdog.stats keys are omitted
    legacy_cfg_path = tmp_path / "legacy.yaml"
    legacy_raw = (
        raw.replace("  stats_days: 35\n", "")
        .replace("  stats_weekly_weeks: 12\n", "")
        .replace("  stats_monthly_months: 14\n", "")
    )
    legacy_raw = legacy_raw.replace("stats:\n  weekly_recompute_weeks: 4\n\n", "")
    legacy_raw = legacy_raw.replace(
        '  stats:\n    scheduled_run: "00:03"\n    grace_minutes: 120',
        "",
    )
    legacy_raw = legacy_raw.replace(
        '  subqueues-sync:\n    scheduled_runs: ["05:48", "14:48"]\n    grace_minutes: 60',
        "",
    )
    legacy_raw = legacy_raw.replace(
        """subqueues:
  timeout_seconds: 30
  retries: 3
  max_compressed_bytes: 8388608
  max_uncompressed_bytes: 41943040
  max_zip_entries: 500
  overlay_dir: "data/reference/subqueues_rules"
  guards:
    min_addresses_ratio_vs_prev: 0.90
    max_vanished_streets_ratio: 0.01
    max_churn_ratio: 0.30
    max_review_ratio: 0.05
""",
        "",
    )
    legacy_cfg_path.write_text(legacy_raw, encoding="utf-8")
    legacy_cfg = load_config(legacy_cfg_path)
    assert legacy_cfg.stats.weekly_recompute_weeks == 4
    assert legacy_cfg.retention.stats_days == 35
    assert legacy_cfg.retention.stats_weekly_weeks == 12
    assert legacy_cfg.retention.stats_monthly_months == 14
    assert legacy_cfg.watchdog.stats.scheduled_run == "00:03"
    assert legacy_cfg.subqueues.max_zip_entries == 500
    assert legacy_cfg.subqueues.guards.max_churn_ratio == 0.30
    assert legacy_cfg.watchdog.subqueues_sync.scheduled_runs == ("05:48", "14:48")

    bad_stats_cfg = tmp_path / "bad_stats.yaml"
    bad_stats_cfg.write_text(
        raw.replace("weekly_recompute_weeks: 4", "weekly_recompute_weeks: 0"),
        encoding="utf-8",
    )
    with pytest.raises(ConfigError, match="weekly_recompute_weeks"):
        load_config(bad_stats_cfg)

    bad_guard_cfg = tmp_path / "bad_guard.yaml"
    bad_guard_cfg.write_text(
        raw.replace("max_churn_ratio: 0.30", "max_churn_ratio: 1.50"),
        encoding="utf-8",
    )
    with pytest.raises(ConfigError, match="max_churn_ratio"):
        load_config(bad_guard_cfg)


def test_html_extraction_and_gpv_fixture_split() -> None:
    snippet = parse_html(
        "<div><script>alert(1)</script><p>Перший&nbsp;рядок<br/>Другий   рядок</p></div>"
    )
    assert extract_clean_text_lines(snippet) == ["Перший рядок", "Другий рядок"]
    assert block_sha256(["  Перший\xa0рядок ", "", "Другий   рядок"]) == block_sha256(
        "Перший рядок\nДругий рядок"
    )

    gpv_path = ROOT / "tests" / "fixtures" / "raw" / "gpv_page" / "response.html"
    doc = parse_html(gpv_path.read_text(encoding="utf-8"))
    posts = find_by_tag_and_classes(doc, "div.post")
    assert len(posts) >= 1
    segments = split_by_hr(posts[0])
    assert len(segments) == 10
    first_lines = segment_text_lines(segments[0])
    assert any("Підчерга" in line for line in first_lines)

    with pytest.raises(ValueError, match="empty"):
        parse_html("   ")


def test_select_elements_covers_all_config_selectors_on_real_fixtures() -> None:
    cfg = load_config(ROOT / "config.yaml")

    planned_doc = parse_html(
        (
            ROOT
            / "tests"
            / "fixtures"
            / "raw"
            / "eventlist_planned_rem12_current"
            / "response.html"
        ).read_text(encoding="utf-8")
    )
    ev_sel = cfg.selectors.eventlist
    assert len(select_elements(planned_doc, ev_sel.wrapper)) >= 1
    assert len(select_elements(planned_doc, ev_sel.table)) == 1
    assert len(select_elements(planned_doc, ev_sel.tbody_rows)) > 10
    assert len(select_elements(planned_doc, ev_sel.city)) > 10
    assert len(select_elements(planned_doc, ev_sel.stime)) > 10
    assert len(select_elements(planned_doc, ev_sel.street_item)) > 10
    assert len(select_elements(planned_doc, ev_sel.street_name)) > 10
    assert len(select_elements(planned_doc, ev_sel.street_houses)) > 10

    pag_doc = parse_html('<div class="pagination"><a data-page="2" href="#">2</a></div>')
    assert len(select_elements(pag_doc, ev_sel.pagination_links)) == 1

    news_list_doc = parse_html(
        (ROOT / "tests" / "fixtures" / "raw" / "news_list" / "response.html").read_text(
            encoding="utf-8"
        )
    )
    news_sel = cfg.selectors.news
    cards = select_elements(news_list_doc, news_sel.item_card)
    assert len(cards) >= 1
    assert len(select_elements(cards[0], news_sel.item_link)) >= 1
    assert len(select_elements(cards[0], news_sel.item_date)) >= 1

    news_detail_doc = parse_html(
        (ROOT / "tests" / "fixtures" / "raw" / "news_gpv_item" / "response.html").read_text(
            encoding="utf-8"
        )
    )
    assert len(select_elements(news_detail_doc, news_sel.detail_date)) >= 1
    assert len(select_elements(news_detail_doc, news_sel.detail_title)) == 1
    assert len(select_elements(news_detail_doc, news_sel.detail_body)) >= 1

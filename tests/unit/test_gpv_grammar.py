"""Unit and Hypothesis property tests for GPV grammar, bind_date, and mode state machine."""

from __future__ import annotations

from datetime import date
from pathlib import Path

from hypothesis import given, settings
from hypothesis import strategies as st

from src.core.config import load_config
from src.core.gpv import (
    ALL_LIGHT_GRID_48,
    SUBQUEUE_IDS,
    apply_block,
    bind_date,
    clock_to_effective_slot,
    clock_to_slot,
    extract_gpv_segments,
    grid_to_intervals,
    intervals_to_grid,
    parse_gpv_block,
    parse_news_date,
    validate_grid_and_intervals,
)

ROOT = Path(__file__).resolve().parent.parent.parent
GPV_FIXTURES = ROOT / "tests" / "fixtures" / "gpv"


def test_grid_and_clock_conversions() -> None:
    assert clock_to_slot("00:00") == 0
    assert clock_to_slot("07:30") == 15
    assert clock_to_slot("24:00", is_end=True) == 48
    assert clock_to_slot("00:00", is_end=True) == 48
    assert clock_to_effective_slot("15:00") == 30
    assert clock_to_effective_slot("21:35") == 44

    grid = intervals_to_grid([("00:00", "01:00"), ("22:00", "24:00")])
    assert grid.startswith("0011")
    assert grid.endswith("110000")
    assert len(grid) == 48
    derived = grid_to_intervals(grid)
    assert derived == [{"from": "00:00", "to": "01:00"}, {"from": "22:00", "to": "24:00"}]
    assert validate_grid_and_intervals(grid, derived)


def test_bind_date_and_news_date_including_year_rollover() -> None:
    assert parse_news_date("28 Лис 2026 5906") == date(2026, 11, 28)
    assert bind_date("... 29.11.2026 р. ...", reference_date=date(2026, 11, 29)) == date(
        2026, 11, 29
    )
    assert bind_date("Прогноз ГПВ на 29 листопада", reference_date=date(2026, 11, 28)) == date(
        2026, 11, 29
    )
    # Dec 30 -> Jan 2 year boundary rollover.
    assert bind_date(
        "Прогноз ГПВ на 2 січня",
        reference_date=date(2026, 12, 30),
        news_pub_date=date(2026, 12, 30),
    ) == date(2027, 1, 2)
    # Lingering D-2 archive block on gpv_page (2026-12-03 -> "на 1 грудня") binds cleanly.
    assert bind_date(
        "За розпорядженням НЕК «Укренерго» оновлено ГПВ на 1 грудня (оновлено з 23:45).",
        reference_date=date(2026, 12, 3),
    ) == date(2026, 12, 1)
    assert bind_date(
        "Оновлено ГПВ на 28 грудня",
        reference_date=date(2027, 1, 2),
    ) == date(2026, 12, 28)
    assert bind_date("без дати взагалі", reference_date=date(2026, 11, 29)) is None


def test_fixture_blocks_cover_base_delta_intraday_commands_and_noise() -> None:
    ref = date(2026, 11, 29)

    base_lines = (GPV_FIXTURES / "base_29nov.txt").read_text(encoding="utf-8").splitlines()
    base_block = parse_gpv_block(base_lines, reference_date=ref)
    assert base_block.mode == "base_schedule"
    assert base_block.target_date == ref
    assert len(base_block.subqueues) == 12

    empty_grids = {sq: ALL_LIGHT_GRID_48 for sq in SUBQUEUE_IDS}
    grids_v1, changed_v1, notice_v1, canceled_v1 = apply_block(
        empty_grids, base_block, slice_name="today"
    )
    assert notice_v1 is None and not canceled_v1
    assert len(changed_v1) == 12

    # Delta with trailing dot on "5.1." and "22:00-00:00" -> "22:00-24:00".
    delta_lines = (GPV_FIXTURES / "delta_dot_midnight.txt").read_text(encoding="utf-8").splitlines()
    delta_block = parse_gpv_block(delta_lines, reference_date=ref)
    assert delta_block.mode == "delta_addition"
    assert delta_block.update_time == "23:50"
    assert "5.1" in delta_block.subqueues
    assert delta_block.subqueues["3.2"] == (("22:00", "24:00"),)

    grids_v2, changed_v2, notice_v2, _ = apply_block(grids_v1, delta_block, slice_name="today")
    assert notice_v2 is None
    assert set(changed_v2) == {"1.1", "3.2", "5.1"}
    # Previous daytime outages remain untouched while 00:00-01:00 and 22:00-24:00 are added.
    assert grids_v2["1.1"][:2] == "00"
    assert grids_v2["1.1"][20:26] == "000000"  # 10:00-13:00 kept

    # Intraday override (15:00) on today cements slots 0..30 (< 15:00) for all 12 subqueues.
    intra_lines = (
        (GPV_FIXTURES / "intraday_1500_partial.txt").read_text(encoding="utf-8").splitlines()
    )
    intra_block = parse_gpv_block(intra_lines, reference_date=ref)
    assert intra_block.mode == "intraday_override"
    assert intra_block.update_time == "15:00"
    grids_v3, _, notice_v3, _ = apply_block(grids_v2, intra_block, slice_name="today")
    assert notice_v3 is None
    for sq in SUBQUEUE_IDS:
        assert grids_v3[sq][:30] == grids_v2[sq][:30]
    # Unlisted 3.2 and listed 1.2 ("без відключень") both have light from 15:00 to 24:00.
    assert grids_v3["3.2"][30:] == "1" * 18
    assert grids_v3["1.2"][30:] == "1" * 18

    # Text commands: directional restore + global cancel from 20:00.
    cmd_sections = (GPV_FIXTURES / "text_commands.txt").read_text(encoding="utf-8").split("---")
    restore_cmd = parse_gpv_block(cmd_sections[0].splitlines(), reference_date=ref)
    assert restore_cmd.mode == "text_command"
    grids_v4, changed_v4, _, _ = apply_block(grids_v3, restore_cmd, slice_name="today")
    assert changed_v4 == ["3.1"]
    assert grids_v4["3.1"][32:36] == "1111"  # 16:00-18:00 restored

    cancel_cmd = parse_gpv_block(cmd_sections[1].splitlines(), reference_date=ref)
    assert cancel_cmd.mode == "text_command"
    grids_v5, _, _, is_canceled = apply_block(grids_v4, cancel_cmd, slice_name="today")
    assert is_canceled is True
    assert all(g[40:] == "1" * 8 for g in grids_v5.values())
    assert grids_v5["1.1"][:40] == grids_v4["1.1"][:40]

    # Unparseable block leaves grids untouched and returns notice.
    bad_lines = (
        (GPV_FIXTURES / "noise_and_unparseable.txt").read_text(encoding="utf-8").splitlines()
    )
    bad_block = parse_gpv_block(bad_lines, reference_date=ref)
    assert bad_block.mode is None
    kept_grids, bad_changed, bad_notice, _ = apply_block(grids_v5, bad_block, slice_name="today")
    assert kept_grids == grids_v5
    assert bad_changed == []
    assert bad_notice is not None


def test_live_gpv_page_extracts_single_relevant_segment() -> None:
    cfg = load_config(ROOT / "config.yaml")
    html = (ROOT / "tests" / "fixtures" / "raw" / "gpv_page" / "response.html").read_text(
        encoding="utf-8"
    )
    segs = extract_gpv_segments(html, cfg.selectors.gpv)
    assert len(segs) == 1
    parsed = parse_gpv_block(segs[0], reference_date=date(2026, 11, 29))
    assert parsed.mode == "base_schedule"
    assert parsed.target_date == date(2026, 11, 29)
    assert len(parsed.subqueues) == 12


@settings(max_examples=40, deadline=None)
@given(grid=st.text(alphabet="01", min_size=48, max_size=48))
def test_hypothesis_grid_intervals_bijection(grid: str) -> None:
    intervals = grid_to_intervals(grid)
    assert validate_grid_and_intervals(grid, intervals)
    rebuilt = intervals_to_grid([(it["from"], it["to"]) for it in intervals])
    assert rebuilt == grid


@settings(max_examples=25, deadline=None)
@given(
    base_mask=st.text(alphabet="01", min_size=48, max_size=48),
    delta_a=st.integers(min_value=0, max_value=44),
    delta_b=st.integers(min_value=0, max_value=44),
    cutoff_slot=st.integers(min_value=0, max_value=48),
)
def test_hypothesis_delta_monotonic_and_intraday_cemented_past(
    base_mask: str,
    delta_a: int,
    delta_b: int,
    cutoff_slot: int,
) -> None:
    ref = date(2026, 11, 29)
    base_grids = {sq: ALL_LIGHT_GRID_48 for sq in SUBQUEUE_IDS}
    base_grids["1.1"] = base_mask

    from src.core.gpv.grammar import slot_to_clock

    iv_a = (slot_to_clock(delta_a), slot_to_clock(delta_a + 2))
    iv_b = (slot_to_clock(delta_b), slot_to_clock(delta_b + 3))
    block_d1 = parse_gpv_block(
        [
            "Оновлено на 29.11.2026 р.",
            "Додаткові години відсутності електроенергії:",
            f"Підчерга 1.1 - {iv_a[0]}-{iv_a[1]}",
        ],
        reference_date=ref,
    )
    block_d2 = parse_gpv_block(
        [
            "Оновлено на 29.11.2026 р.",
            "Додаткові години відсутності електроенергії:",
            f"Підчерга 1.1 - {iv_b[0]}-{iv_b[1]}",
        ],
        reference_date=ref,
    )

    g_ab, _, _, _ = apply_block(
        apply_block(base_grids, block_d1, slice_name="today")[0], block_d2, slice_name="today"
    )
    g_ba, _, _, _ = apply_block(
        apply_block(base_grids, block_d2, slice_name="today")[0], block_d1, slice_name="today"
    )
    assert g_ab == g_ba
    # Outages ('0') only added, never removed by delta_addition.
    assert all(g_ab["1.1"][i] == "0" for i in range(48) if base_mask[i] == "0")

    # Intraday override preserves [0:cutoff_slot] strictly untouched on 'today'.
    stamp = slot_to_clock(cutoff_slot)
    intra = parse_gpv_block(
        [
            f"На 29.11.2026 р. (оновлено з {stamp})",
            "Підчерга 1.1 – 22:00-24:00.",
        ],
        reference_date=ref,
    )
    g_intra, _, _, _ = apply_block(base_grids, intra, slice_name="today")
    assert g_intra["1.1"][:cutoff_slot] == base_mask[:cutoff_slot]


def test_full_12_subqueue_update_with_delta_header_is_intraday_override() -> None:
    ref = date(2026, 12, 17)
    lines = (
        (GPV_FIXTURES / "full_update_with_delta_header_17dec.txt")
        .read_text(encoding="utf-8")
        .splitlines()
    )
    block = parse_gpv_block(lines, reference_date=ref)
    assert block.target_date == ref
    assert block.mode == "intraday_override"
    assert block.update_time == "12:30"
    assert len(block.subqueues) == 12

    # Apply over an earlier schedule where 1.1 had 01:00-05:00 (< 12:30) and 6.2 had 14:00-20:00
    # (shortened to 14:00-19:00 in 12:30 override) -> cemented morning stays, shortened tail drops.
    prior_grids = {sq: ALL_LIGHT_GRID_48 for sq in SUBQUEUE_IDS}
    prior_grids["1.1"] = intervals_to_grid([("01:00", "05:00"), ("12:00", "17:00")])
    prior_grids["6.2"] = intervals_to_grid([("06:00", "11:00"), ("14:00", "20:00")])

    # Use a synthetic 12-subqueue block with 13:00-15:00 on 1.2 (shortened from 13:00-17:00).
    shortened_lines = [
        line.replace("11:00-17:00", "13:00-15:00") if line.startswith("Підчерга 1.2") else line
        for line in lines
    ]
    prior_grids["1.2"] = intervals_to_grid([("03:00", "07:00"), ("13:00", "17:00")])
    short_block = parse_gpv_block(shortened_lines, reference_date=ref)
    assert short_block.mode == "intraday_override"

    updated, _, notice, _ = apply_block(prior_grids, short_block, slice_name="today")
    assert notice is None
    # Before 12:30 (slot 25): cemented from prior_grids.
    assert updated["1.1"][:25] == prior_grids["1.1"][:25]
    assert updated["1.2"][:25] == prior_grids["1.2"][:25]
    # 19:00-20:00 on 6.2 (slots 38..40) and 15:00-17:00 on 1.2 (slots 30..34) are removed.
    assert updated["6.2"][38:40] == "11"
    assert updated["1.2"][30:34] == "1111"

    # Partial (< 12) subqueue list with "Додаткові години відсутності" remains delta_addition.
    partial_delta = parse_gpv_block(
        [
            "Оновлено графік погодинних відключень (ГПВ) на 17.12.2026 р. (оновлено з 12:30).",
            "Додаткові години відсутності електроенергії:",
            "Підчерга 1.1 – 18:00-20:00.",
        ],
        reference_date=ref,
    )
    assert partial_delta.mode == "delta_addition"


def test_parse_gpv_block_prefers_own_header_over_title_hint() -> None:
    ref = date(2026, 12, 17)
    title_hint = "Прогноз ГПВ на 17 грудня (ОНОВЛЕНО, 12:30)"
    seg_0915 = [
        "Оновлено графік погодинних відключень (ГПВ) на 17.12.2026 р. (оновлено з 09:15).",
        "Додаткові години відсутності електроенергії:",
        "Підчерга 1.1 – 12:00-17:00.",
    ]
    parsed_0915 = parse_gpv_block(seg_0915, reference_date=ref, title_hint=title_hint)
    assert parsed_0915.update_time == "09:15"
    assert parsed_0915.mode == "delta_addition"

    base_seg = [
        "17.12.2026 р. на Хмельниччині будуть застосовані графіки погодинних відключень (ГПВ).",
        "Години відсутності електроенергії:",
        "Підчерга 1.1 – 01:00-05:00.",
    ]
    parsed_base = parse_gpv_block(
        base_seg,
        reference_date=ref,
        title_hint=title_hint,
        allow_title_update_time=False,
    )
    assert parsed_base.update_time is None
    assert parsed_base.mode == "base_schedule"

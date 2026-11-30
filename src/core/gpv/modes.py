"""Pure state-machine application modes for 48-capsule GPV schedules."""

from __future__ import annotations

from collections.abc import Mapping
from typing import Literal

from src.core.gpv.grammar import (
    ALL_LIGHT_GRID_48,
    SUBQUEUE_IDS,
    ParsedGpvBlock,
    clock_to_effective_slot,
    clock_to_slot,
    grid_to_intervals,
    intervals_to_grid,
    validate_grid_and_intervals,
)


def _normalize_grids(current_grids: Mapping[str, str]) -> dict[str, str]:
    normalized: dict[str, str] = {}
    for sq in SUBQUEUE_IDS:
        raw = current_grids.get(sq, ALL_LIGHT_GRID_48)
        if len(raw) != 48 or any(ch not in ("0", "1") for ch in raw):
            raise ValueError(f"Invalid existing grid_48 for subqueue {sq}: {raw!r}")
        normalized[sq] = raw
    return normalized


def _overlay_outage(base_grid: str, outage_grid: str) -> str:
    return "".join(
        "0" if base_grid[idx] == "0" or outage_grid[idx] == "0" else "1" for idx in range(48)
    )


def _overlay_restore(base_grid: str, target_outage_mask: str) -> str:
    return "".join("1" if target_outage_mask[idx] == "0" else base_grid[idx] for idx in range(48))


def apply_block(
    current_grids: Mapping[str, str],
    block: ParsedGpvBlock,
    *,
    slice_name: Literal["today", "tomorrow"],
) -> tuple[dict[str, str], list[str], str | None, bool]:
    """Apply a ParsedGpvBlock cleanly onto 12x48 grids without mutating inputs.

    Returns (new_grids, changed_subqueues, unparsed_notice, is_canceled).
    """
    base_grids = _normalize_grids(current_grids)

    if block.mode is None:
        return dict(base_grids), [], block.unparsed_reason or "Unparsed GPV block", False

    next_grids = dict(base_grids)
    is_canceled = False

    if block.mode == "base_schedule":
        for sq in SUBQUEUE_IDS:
            intervals = block.subqueues.get(sq, ())
            next_grids[sq] = intervals_to_grid(intervals) if intervals else ALL_LIGHT_GRID_48

    elif block.mode == "delta_addition":
        for sq, intervals in block.subqueues.items():
            if sq in next_grids and intervals:
                add_grid = intervals_to_grid(intervals)
                next_grids[sq] = _overlay_outage(next_grids[sq], add_grid)

    elif block.mode == "intraday_override":
        if slice_name == "tomorrow":
            cutoff_slot = 0
        elif block.update_time is not None:
            cutoff_slot = clock_to_effective_slot(block.update_time)
        else:
            start_slots = [
                clock_to_slot(pair[0], is_end=False)
                for pairs in block.subqueues.values()
                for pair in pairs
            ]
            cutoff_slot = min(start_slots) if start_slots else 0

        for sq in SUBQUEUE_IDS:
            intervals = block.subqueues.get(sq, ())
            replacement = intervals_to_grid(intervals) if intervals else ALL_LIGHT_GRID_48
            next_grids[sq] = base_grids[sq][:cutoff_slot] + replacement[cutoff_slot:]

    elif block.mode == "text_command":
        cmd = block.text_command_action
        if cmd is None:
            return dict(base_grids), [], "Missing command action for text_command block", False

        if cmd.action == "cancel_all":
            cutoff_slot = (
                0
                if slice_name == "tomorrow" or cmd.effective_time is None
                else clock_to_effective_slot(cmd.effective_time)
            )
            tail = "1" * (48 - cutoff_slot)
            for sq in SUBQUEUE_IDS:
                next_grids[sq] = base_grids[sq][:cutoff_slot] + tail
            is_canceled = True

        elif cmd.action == "restore_subqueue":
            mask = intervals_to_grid(cmd.intervals)
            for sq in cmd.subqueues:
                if sq in next_grids:
                    next_grids[sq] = _overlay_restore(next_grids[sq], mask)

        elif cmd.action == "outage_subqueue":
            mask = intervals_to_grid(cmd.intervals)
            for sq in cmd.subqueues:
                if sq in next_grids:
                    next_grids[sq] = _overlay_outage(next_grids[sq], mask)

    for sq, grid in next_grids.items():
        if len(grid) != 48 or not validate_grid_and_intervals(grid, grid_to_intervals(grid)):
            return (
                dict(base_grids),
                [],
                f"Invariant check failed after applying {block.mode} on subqueue {sq}",
                False,
            )

    changed_subqueues = [sq for sq in SUBQUEUE_IDS if next_grids[sq] != base_grids[sq]]
    return next_grids, changed_subqueues, None, is_canceled

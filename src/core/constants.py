"""Shared domain constants across GPV, rollover, analytics, and subqueues modules."""

from __future__ import annotations

SUBQUEUE_IDS: tuple[str, ...] = (
    "1.1",
    "1.2",
    "2.1",
    "2.2",
    "3.1",
    "3.2",
    "4.1",
    "4.2",
    "5.1",
    "5.2",
    "6.1",
    "6.2",
)
ALL_LIGHT_GRID_48: str = "1" * 48

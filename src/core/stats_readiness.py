"""Pure period-readiness contract shared by stats builders, guards and digests.

The contract answers one question from coverage only: is a weekly or monthly
statistics payload a complete calendar period that downstream consumers (for
example the Publisher's stats digest gate) may treat as ready?

A period is ready when:

* the calendar length inferred from ``iso_week`` / ``month`` matches
  ``period.covered_days`` and ``period.expected_days``;
* ``period.missing_days`` is empty;
* the optional aggregate ``combined`` section is available
  (``combined.data_available is True``).

Partial periods are always ``"waiting"``.  ``period_ready`` additionally
requires the payload's own ``status`` to be ``"ok"`` so that stale or
inconsistent payloads can never be reported as ready.
"""

from __future__ import annotations

import calendar
import re
from collections.abc import Mapping
from datetime import date
from typing import Any, Literal

PeriodKind = Literal["weekly", "monthly"]
PeriodState = Literal["ok", "waiting"]

_ISO_WEEK_RE = re.compile(r"^(\d{4})-W(\d{2})$")
_ISO_MONTH_RE = re.compile(r"^(\d{4})-(0[1-9]|1[0-2])$")


def _is_int(value: Any) -> bool:
    return isinstance(value, int) and not isinstance(value, bool)


def infer_period_kind(payload: Mapping[str, Any]) -> PeriodKind | None:
    """Infer the period kind from the payload's ``iso_week`` / ``month`` field."""
    if "iso_week" in payload:
        return "weekly"
    if "month" in payload:
        return "monthly"
    return None


def expected_period_days(kind: PeriodKind, payload: Mapping[str, Any]) -> int | None:
    """Return the calendar length of the payload period, or ``None`` when unknown."""
    if kind == "weekly":
        raw = payload.get("iso_week")
        if not isinstance(raw, str):
            return None
        match = _ISO_WEEK_RE.fullmatch(raw)
        if match is None:
            return None
        try:
            date.fromisocalendar(int(match.group(1)), int(match.group(2)), 1)
        except ValueError:
            return None
        return 7
    if kind == "monthly":
        raw = payload.get("month")
        if not isinstance(raw, str):
            return None
        match = _ISO_MONTH_RE.fullmatch(raw)
        if match is None:
            return None
        try:
            return calendar.monthrange(int(match.group(1)), int(match.group(2)))[1]
        except ValueError:
            return None
    return None


def period_state(kind: PeriodKind, payload: Mapping[str, Any]) -> PeriodState:
    """Return ``"ok"`` only when the payload covers the complete calendar period."""
    if kind not in ("weekly", "monthly"):
        raise ValueError(f"Unsupported stats period kind: {kind!r}")
    if not isinstance(payload, Mapping):
        return "waiting"

    expected_days = expected_period_days(kind, payload)
    if expected_days is None:
        return "waiting"

    period = payload.get("period")
    if not isinstance(period, Mapping):
        return "waiting"

    covered_days = period.get("covered_days")
    declared_expected = period.get("expected_days")
    missing_days = period.get("missing_days")
    if not _is_int(covered_days) or covered_days != expected_days:
        return "waiting"
    if not _is_int(declared_expected) or declared_expected != expected_days:
        return "waiting"
    if not isinstance(missing_days, (list, tuple)) or len(missing_days) != 0:
        return "waiting"

    combined = payload.get("combined")
    if not isinstance(combined, Mapping) or combined.get("data_available") is not True:
        return "waiting"
    return "ok"


def period_ready(payload: Mapping[str, Any] | None) -> bool:
    """Return True only for a payload whose status is ok and coverage is complete."""
    if not isinstance(payload, Mapping):
        return False
    if payload.get("status") != "ok":
        return False
    kind = infer_period_kind(payload)
    if kind is None:
        return False
    return period_state(kind, payload) == "ok"

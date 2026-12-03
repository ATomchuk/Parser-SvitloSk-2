"""Quantitative safety guards evaluated before publishing subqueues showcase outputs."""

from __future__ import annotations

import difflib
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any

from src.core.config import SubqueuesGuardsConfig
from src.core.constants import SUBQUEUE_IDS

_VALID_SUBQUEUES: frozenset[str] = frozenset(SUBQUEUE_IDS)


@dataclass(frozen=True, slots=True)
class GuardCheck:
    """Single guard evaluation result."""

    name: str
    passed: bool
    message: str
    value: float | int
    threshold: float | int
    overridden: bool = False
    details: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return {
            "passed": self.passed,
            "overridden": self.overridden,
            "value": self.value,
            "threshold": self.threshold,
            "message": self.message,
            **({"details": self.details} if self.details else {}),
        }


@dataclass(frozen=True, slots=True)
class GuardsReport:
    """Aggregated subqueues guard report."""

    passed: bool
    failed_guards: tuple[str, ...]
    checks: tuple[GuardCheck, ...]
    summary: dict[str, Any]


def evaluate_subqueue_guards(
    *,
    items: Sequence[Mapping[str, Any]],
    expected_settlements: Mapping[str, str],
    present_settlement_ids: set[str] | frozenset[str],
    raw_settlements_seen: Sequence[str],
    current_addresses_count: int,
    current_streets_count: int,
    prev_addresses_count: int | None,
    prev_streets_count: int | None,
    vanished_streets_count: int,
    churn_events_count: int,
    review_house_tokens_count: int,
    total_house_tokens_count: int,
    guards_config: SubqueuesGuardsConfig,
    accept_mass_change: bool = False,
) -> GuardsReport:
    """Evaluate all 7 mandatory invariants and thresholds for a subqueues build."""
    checks: list[GuardCheck] = []

    # 1. unique_address_keys (strict, never overridden)
    seen_keys: set[str] = set()
    duplicates: list[str] = []
    for item in items:
        key = str(item.get("address_key", ""))
        if not key or key in seen_keys:
            duplicates.append(key)
        seen_keys.add(key)
    checks.append(
        GuardCheck(
            name="unique_address_keys",
            passed=(len(duplicates) == 0),
            message=(
                "All address keys are unique"
                if not duplicates
                else f"Found {len(duplicates)} duplicate/empty address_key values"
            ),
            value=len(duplicates),
            threshold=0,
            details={"sample_duplicates": duplicates[:10]} if duplicates else {},
        )
    )

    # 2. valid_subqueue_ids (strict, never overridden)
    invalid_sq_keys: list[str] = []
    for item in items:
        sqs = item.get("subqueues")
        if (
            not isinstance(sqs, Sequence)
            or isinstance(sqs, (str, bytes))
            or len(sqs) == 0
            or not all(isinstance(sq, str) and sq in _VALID_SUBQUEUES for sq in sqs)
        ):
            invalid_sq_keys.append(str(item.get("address_key", "")))
    checks.append(
        GuardCheck(
            name="valid_subqueue_ids",
            passed=(len(invalid_sq_keys) == 0),
            message=(
                "All records have valid non-empty SUBQUEUE_IDS"
                if not invalid_sq_keys
                else f"Found {len(invalid_sq_keys)} records with invalid/empty subqueues"
            ),
            value=len(invalid_sq_keys),
            threshold=0,
            details={"sample_keys": invalid_sq_keys[:10]} if invalid_sq_keys else {},
        )
    )

    # 3. settlements_coverage (strict, never overridden, with fuzzy close matches)
    missing_ids = sorted(set(expected_settlements) - set(present_settlement_ids))
    missing_hints: list[dict[str, Any]] = []
    if missing_ids:
        candidates = sorted(set(raw_settlements_seen))
        for sid in missing_ids:
            display = expected_settlements[sid]
            matches = difflib.get_close_matches(display, candidates, n=3, cutoff=0.4)
            missing_hints.append(
                {"settlement_id": sid, "display_name": display, "suggestions": matches}
            )
    covered = len(expected_settlements) - len(missing_ids)
    checks.append(
        GuardCheck(
            name="settlements_coverage",
            passed=(len(missing_ids) == 0),
            message=(
                f"All {covered}/{len(expected_settlements)} community settlements covered"
                if not missing_ids
                else (
                    f"Missing {len(missing_ids)} settlement(s) out of {len(expected_settlements)}"
                )
            ),
            value=covered,
            threshold=len(expected_settlements),
            details={"missing_settlements": missing_hints} if missing_hints else {},
        )
    )

    # 4. min_addresses_ratio_vs_prev (bypassable via accept_mass_change)
    if prev_addresses_count is not None and prev_addresses_count > 0:
        addr_ratio = current_addresses_count / prev_addresses_count
    else:
        addr_ratio = 1.0
    min_ratio_ok = addr_ratio >= guards_config.min_addresses_ratio_vs_prev
    checks.append(
        GuardCheck(
            name="min_addresses_ratio_vs_prev",
            passed=min_ratio_ok,
            overridden=(not min_ratio_ok and accept_mass_change),
            message=(
                f"Addresses ratio {addr_ratio:.4f} vs threshold "
                f"{guards_config.min_addresses_ratio_vs_prev:.2f}"
            ),
            value=round(addr_ratio, 6),
            threshold=guards_config.min_addresses_ratio_vs_prev,
        )
    )

    # 5. max_vanished_streets_ratio (bypassable via accept_mass_change)
    if prev_streets_count is not None and prev_streets_count > 0:
        vanished_ratio = vanished_streets_count / prev_streets_count
    else:
        vanished_ratio = 0.0
    vanished_ok = vanished_ratio <= guards_config.max_vanished_streets_ratio
    checks.append(
        GuardCheck(
            name="max_vanished_streets_ratio",
            passed=vanished_ok,
            overridden=(not vanished_ok and accept_mass_change),
            message=(
                f"Vanished streets ratio {vanished_ratio:.4f} vs threshold "
                f"{guards_config.max_vanished_streets_ratio:.2f}"
            ),
            value=round(vanished_ratio, 6),
            threshold=guards_config.max_vanished_streets_ratio,
        )
    )

    # 6. max_churn_ratio (bypassable via accept_mass_change)
    if prev_addresses_count is not None and prev_addresses_count > 0:
        churn_ratio = churn_events_count / prev_addresses_count
    else:
        churn_ratio = 0.0
    churn_ok = churn_ratio <= guards_config.max_churn_ratio
    checks.append(
        GuardCheck(
            name="max_churn_ratio",
            passed=churn_ok,
            overridden=(not churn_ok and accept_mass_change),
            message=(
                f"Churn ratio {churn_ratio:.4f} ({churn_events_count} events) "
                f"vs threshold {guards_config.max_churn_ratio:.2f}"
            ),
            value=round(churn_ratio, 6),
            threshold=guards_config.max_churn_ratio,
        )
    )

    # 7. max_review_ratio (strict, never overridden)
    if total_house_tokens_count > 0:
        review_ratio = review_house_tokens_count / total_house_tokens_count
    else:
        review_ratio = 0.0
    review_ok = review_ratio <= guards_config.max_review_ratio
    checks.append(
        GuardCheck(
            name="max_review_ratio",
            passed=review_ok,
            message=(
                f"Review ratio {review_ratio:.4f} ({review_house_tokens_count}/"
                f"{total_house_tokens_count}) vs threshold {guards_config.max_review_ratio:.2f}"
            ),
            value=round(review_ratio, 6),
            threshold=guards_config.max_review_ratio,
        )
    )

    failed = tuple(c.name for c in checks if not c.passed and not c.overridden)
    overridden = [c.name for c in checks if c.overridden]
    passed = len(failed) == 0

    summary: dict[str, Any] = {
        "addresses_total": current_addresses_count,
        "streets_total": current_streets_count,
        "prev_addresses_total": prev_addresses_count,
        "prev_streets_total": prev_streets_count,
        "vanished_streets_count": vanished_streets_count,
        "churn_events_count": churn_events_count,
        "review_tokens_count": review_house_tokens_count,
        "total_house_tokens_count": total_house_tokens_count,
        "accept_mass_change": accept_mass_change,
        "overridden_guards": overridden,
        "checks": {c.name: c.to_dict() for c in checks},
    }

    return GuardsReport(
        passed=passed,
        failed_guards=failed,
        checks=tuple(checks),
        summary=summary,
    )

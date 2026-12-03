"""Unit tests for the 7 quantitative safety guards in src/core/guards.py."""

from __future__ import annotations

from src.core.config import SubqueuesGuardsConfig
from src.core.guards import evaluate_subqueue_guards

_EXP_SETTLEMENTS = {
    "UA001": "м. Альфа",
    "UA002": "с. Веселе",
}


def _make_item(key: str, *, sqs: list[str] | None = None) -> dict[str, object]:
    return {
        "address_key": key,
        "subqueues": ["1.1"] if sqs is None else sqs,
    }


def test_guards_pass_and_report_summary() -> None:
    report = evaluate_subqueue_guards(
        items=[_make_item("UA001|st-1|1"), _make_item("UA002|st-2|2")],
        expected_settlements=_EXP_SETTLEMENTS,
        present_settlement_ids={"UA001", "UA002"},
        raw_settlements_seen=["м. Альфа", "с. Веселе"],
        current_addresses_count=100,
        current_streets_count=10,
        prev_addresses_count=100,
        prev_streets_count=10,
        vanished_streets_count=0,
        churn_events_count=2,
        review_house_tokens_count=1,
        total_house_tokens_count=100,
        guards_config=SubqueuesGuardsConfig(),
    )
    assert report.passed is True
    assert report.failed_guards == ()


def test_guards_detect_missing_settlement_with_fuzzy_suggestion() -> None:
    report = evaluate_subqueue_guards(
        items=[_make_item("UA001|st-1|1")],
        expected_settlements=_EXP_SETTLEMENTS,
        present_settlement_ids={"UA001"},
        raw_settlements_seen=["м. Альфа", "с. Веселе Нове", "с. Інше"],
        current_addresses_count=100,
        current_streets_count=10,
        prev_addresses_count=100,
        prev_streets_count=10,
        vanished_streets_count=0,
        churn_events_count=0,
        review_house_tokens_count=0,
        total_house_tokens_count=100,
        guards_config=SubqueuesGuardsConfig(),
        accept_mass_change=True,
    )
    # Missing settlement cannot be bypassed by accept_mass_change
    assert report.passed is False
    assert "settlements_coverage" in report.failed_guards
    cov_check = next(c for c in report.checks if c.name == "settlements_coverage")
    hints = cov_check.details["missing_settlements"]
    assert hints[0]["settlement_id"] == "UA002"
    assert "с. Веселе Нове" in hints[0]["suggestions"]


def test_guards_accept_mass_change_overrides_ratio_and_churn_only() -> None:
    kwargs = {
        "items": [_make_item("UA001|st-1|1"), _make_item("UA002|st-2|2")],
        "expected_settlements": _EXP_SETTLEMENTS,
        "present_settlement_ids": {"UA001", "UA002"},
        "raw_settlements_seen": ["м. Альфа", "с. Веселе"],
        "current_addresses_count": 50,
        "current_streets_count": 8,
        "prev_addresses_count": 100,
        "prev_streets_count": 10,
        "vanished_streets_count": 2,
        "churn_events_count": 50,
        "review_house_tokens_count": 1,
        "total_house_tokens_count": 100,
        "guards_config": SubqueuesGuardsConfig(),
    }
    strict_report = evaluate_subqueue_guards(**kwargs, accept_mass_change=False)  # type: ignore[arg-type]
    assert strict_report.passed is False
    assert set(strict_report.failed_guards) == {
        "min_addresses_ratio_vs_prev",
        "max_vanished_streets_ratio",
        "max_churn_ratio",
    }

    overridden_report = evaluate_subqueue_guards(**kwargs, accept_mass_change=True)  # type: ignore[arg-type]
    assert overridden_report.passed is True
    assert overridden_report.failed_guards == ()


def test_guards_strict_checks_never_bypassed() -> None:
    report = evaluate_subqueue_guards(
        items=[
            _make_item("UA001|st-1|1", sqs=["9.9"]),
            _make_item("UA001|st-1|1", sqs=[]),
        ],
        expected_settlements=_EXP_SETTLEMENTS,
        present_settlement_ids={"UA001"},
        raw_settlements_seen=[],
        current_addresses_count=2,
        current_streets_count=1,
        prev_addresses_count=None,
        prev_streets_count=None,
        vanished_streets_count=0,
        churn_events_count=0,
        review_house_tokens_count=10,
        total_house_tokens_count=20,
        guards_config=SubqueuesGuardsConfig(),
        accept_mass_change=True,
    )
    assert report.passed is False
    assert set(report.failed_guards) == {
        "unique_address_keys",
        "valid_subqueue_ids",
        "settlements_coverage",
        "max_review_ratio",
    }

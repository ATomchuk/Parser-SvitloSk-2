"""Unit and Hypothesis property tests for Event Identity Resolution and is_overdue."""

from __future__ import annotations

import hashlib
from datetime import datetime, timedelta
from typing import Any

from hypothesis import given, settings
from hypothesis import strategies as st

from src.core.clock import KYIV_TZ
from src.core.config import IdentityConfig
from src.core.identity import (
    ObservedEvent,
    compute_event_id,
    compute_is_overdue,
    reconcile_events,
)


def _territory(
    sid: str = "UA68040390010084208", name: str = "м. Старокостянтинів"
) -> dict[str, Any]:
    return {
        "community_id": "UA68040390000011141",
        "unit_type": "administrative_center"
        if sid == "UA68040390010084208"
        else "starostynskyi_okrug",
        "okrug_id": None if sid == "UA68040390010084208" else "voronkovetskyi",
        "okrug_name": None
        if sid == "UA68040390010084208"
        else "Воронковецький старостинський округ",
        "settlement_id": sid,
        "settlement": name,
    }


def _addr(street: str, houses: list[str] | None = None) -> dict[str, Any]:
    h = houses if houses is not None else ["1", "2"]
    return {
        "street": street,
        "houses": h,
        "houses_display": ", ".join(h),
        "address_status": "verified",
    }


def _observed(
    *,
    kind: Any = "planned",
    starts_at: datetime,
    ends_at: datetime | None,
    streets: list[str],
    created_at_source: str | None = "25.11.2026",
    sid: str = "UA68040390010084208",
    name: str = "м. Старокостянтинів",
) -> ObservedEvent:
    return ObservedEvent(
        kind=kind,
        work_type_label="Планові" if kind == "planned" else "Аварійні",
        created_at_source=created_at_source,
        starts_at=starts_at,
        ends_at=ends_at,
        territory=_territory(sid, name),
        addresses=tuple(_addr(st_name) for st_name in streets),
    )


def test_compute_event_id_matches_adr003_formula() -> None:
    starts = datetime(2026, 11, 30, 9, 0, tzinfo=KYIV_TZ)
    ev_id = compute_event_id(
        "planned",
        "UA68040390010084208",
        "25.11.2026",
        starts,
        ["вул. Попова", "вул. Есенська"],
    )
    base_key = "planned|UA68040390010084208|25.11.2026|вул. Есенська,вул. Попова"
    expected_hash = hashlib.sha1(base_key.encode("utf-8")).hexdigest()[:6]
    assert ev_id == f"pl-UA68040390010084208-20261130T0900-{expected_hash}"


def test_compute_is_overdue_rules() -> None:
    end = datetime(2026, 11, 30, 12, 0, tzinfo=KYIV_TZ)
    assert (
        compute_is_overdue("active", end, datetime(2026, 11, 30, 12, 30, tzinfo=KYIV_TZ), 30)
        is False
    )
    assert (
        compute_is_overdue("active", end, datetime(2026, 11, 30, 12, 31, tzinfo=KYIV_TZ), 30)
        is True
    )
    assert (
        compute_is_overdue("active", None, datetime(2026, 11, 30, 18, 0, tzinfo=KYIV_TZ), 30)
        is False
    )
    assert (
        compute_is_overdue("upcoming", end, datetime(2026, 11, 30, 18, 0, tzinfo=KYIV_TZ), 30)
        is False
    )
    assert (
        compute_is_overdue("restored", end, datetime(2026, 11, 30, 18, 0, tzinfo=KYIV_TZ), 30)
        is False
    )


def test_reconcile_tracks_changes_tie_breaking_and_terminal_states() -> None:
    cfg = IdentityConfig(jaccard_threshold=0.6, start_delta_minutes=120)
    t0 = datetime(2026, 11, 30, 8, 0, tzinfo=KYIV_TZ)
    starts = datetime(2026, 11, 30, 10, 0, tzinfo=KYIV_TZ)
    ends = datetime(2026, 11, 30, 14, 0, tzinfo=KYIV_TZ)

    obs1 = _observed(
        kind="emergency",
        starts_at=starts,
        ends_at=ends,
        streets=["вул. А", "вул. Б", "вул. В", "вул. Г", "вул. Д"],
    )
    run1 = reconcile_events(
        [],
        [obs1],
        kind="emergency",
        now=t0,
        identity_config=cfg,
        overdue_grace_minutes=30,
    )
    assert len(run1) == 1
    orig_uid = run1[0]["event_uid"]
    assert run1[0]["state"] == "upcoming"
    assert run1[0]["previous_ids"] == []
    assert [c["type"] for c in run1[0]["changes"]] == ["added"]

    # Match with rescheduled start (+30m), extended ends_at (+2h), and active transition.
    t1 = datetime(2026, 11, 30, 11, 0, tzinfo=KYIV_TZ)
    obs2 = _observed(
        kind="emergency",
        starts_at=starts + timedelta(minutes=30),
        ends_at=ends + timedelta(hours=2),
        streets=["вул. А", "вул. Б", "вул. В", "вул. Г"],
    )
    run2 = reconcile_events(
        run1,
        [obs2],
        kind="emergency",
        now=t1,
        identity_config=cfg,
        overdue_grace_minutes=30,
    )
    assert len(run2) == 1
    assert run2[0]["event_uid"] == orig_uid
    assert run2[0]["event_id"] == orig_uid
    assert run2[0]["previous_ids"] == []
    assert run2[0]["state"] == "active"
    change_types = [c["type"] for c in run2[0]["changes"]]
    assert change_types == [
        "added",
        "rescheduled",
        "time_changed",
        "addresses_changed",
        "state_changed",
    ]

    # Disappears before ends_at for emergency -> restored.
    t2 = datetime(2026, 11, 30, 13, 0, tzinfo=KYIV_TZ)
    run3 = reconcile_events(
        run2,
        [],
        kind="emergency",
        now=t2,
        identity_config=cfg,
        overdue_grace_minutes=30,
    )
    assert run3[0]["state"] == "restored"
    assert run3[0]["resolved_at"] == "2026-11-30T13:00:00+02:00"
    assert run3[0]["is_overdue"] is False

    # Disappears before starts_at -> canceled; after ends_at -> completed.
    future_obs = _observed(
        kind="planned",
        starts_at=datetime(2026, 12, 1, 9, 0, tzinfo=KYIV_TZ),
        ends_at=datetime(2026, 12, 1, 17, 0, tzinfo=KYIV_TZ),
        streets=["вул. Садова"],
    )
    pl_init = reconcile_events(
        [],
        [future_obs],
        kind="planned",
        now=t0,
        identity_config=cfg,
        overdue_grace_minutes=30,
    )
    pl_canceled = reconcile_events(
        pl_init,
        [],
        kind="planned",
        now=datetime(2026, 11, 30, 20, 0, tzinfo=KYIV_TZ),
        identity_config=cfg,
        overdue_grace_minutes=30,
    )
    assert pl_canceled[0]["state"] == "canceled"
    assert pl_canceled[0]["resolved_at"] == "2026-11-30T20:00:00+02:00"

    pl_completed = reconcile_events(
        pl_init,
        [],
        kind="planned",
        now=datetime(2026, 12, 1, 18, 0, tzinfo=KYIV_TZ),
        identity_config=cfg,
        overdue_grace_minutes=30,
    )
    assert pl_completed[0]["state"] == "completed"


@settings(max_examples=15, deadline=None)
@given(repeats=st.integers(min_value=1, max_value=4))
def test_hypothesis_reconcile_idempotent_across_repeats(repeats: int) -> None:
    cfg = IdentityConfig(jaccard_threshold=0.6, start_delta_minutes=120)
    now = datetime(2026, 11, 30, 10, 0, tzinfo=KYIV_TZ)
    obs = [
        _observed(
            kind="planned",
            starts_at=datetime(2026, 11, 30, 9, 0, tzinfo=KYIV_TZ),
            ends_at=datetime(2026, 11, 30, 17, 0, tzinfo=KYIV_TZ),
            streets=["вул. Попова", "вул. Есенська"],
        )
    ]
    state = reconcile_events(
        [], obs, kind="planned", now=now, identity_config=cfg, overdue_grace_minutes=30
    )
    base_uid = state[0]["event_uid"]
    base_changes = len(state[0]["changes"])

    for step in range(repeats):
        next_now = now + timedelta(minutes=15 * (step + 1))
        state = reconcile_events(
            state,
            obs,
            kind="planned",
            now=next_now,
            identity_config=cfg,
            overdue_grace_minutes=30,
        )
        assert len(state) == 1
        assert state[0]["event_uid"] == base_uid
        assert len(state[0]["changes"]) == base_changes

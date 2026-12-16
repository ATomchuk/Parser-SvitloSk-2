"""Unit tests for eventlist HTML parsing, stateless pagination, and normalization."""

from __future__ import annotations

from collections.abc import Mapping
from datetime import date, datetime
from pathlib import Path
from typing import Any

from src.core.clock import KYIV_TZ, FixedClock
from src.core.community import CommunityIndex
from src.core.config import load_config
from src.core.eventlist import (
    build_observed_events,
    extract_max_page,
    fetch_eventlist,
    format_daterange,
    parse_eventlist_table,
    parse_hoe_datetime,
    run_outages_contour,
    split_city_entries,
)
from src.core.http import HttpClient, HttpResponse
from src.core.normalize import AddressNormalizer
from src.core.storage import read_json

ROOT = Path(__file__).resolve().parent.parent.parent


class ScriptedTransport:
    """In-memory scripted HttpTransport recording all POST payloads and headers."""

    def __init__(self, responses: list[HttpResponse]) -> None:
        self._responses = list(responses)
        self.calls: list[dict[str, Any]] = []

    def request(
        self,
        method: str,
        url: str,
        *,
        headers: Mapping[str, str] | None = None,
        data: Mapping[str, Any] | None = None,
        params: Mapping[str, Any] | None = None,
        timeout: int = 20,
    ) -> HttpResponse:
        self.calls.append(
            {
                "method": method,
                "url": url,
                "headers": dict(headers or {}),
                "data": dict(data or {}) if data is not None else None,
            }
        )
        return self._responses.pop(0)


def _load_normalizer() -> tuple[CommunityIndex, AddressNormalizer]:
    idx = CommunityIndex.from_file(ROOT / "data" / "reference" / "community-profile.json")
    norm = AddressNormalizer.from_files(
        community_index=idx,
        rules_path=ROOT / "data" / "reference" / "address-rules.json",
        exclusions_path=ROOT / "data" / "reference" / "exclusions.json",
    )
    return idx, norm


def test_parse_helpers_and_live_rem12_fixtures() -> None:
    cfg = load_config(ROOT / "config.yaml")
    idx, norm = _load_normalizer()

    assert format_daterange(date(2026, 11, 29), date(2026, 12, 6)) == "29.11.2026 - 06.12.2026"
    assert parse_hoe_datetime("30.11.2026   09:00") == datetime(2026, 11, 30, 9, 0, tzinfo=KYIV_TZ)
    assert parse_hoe_datetime("") is None
    assert split_city_entries("с. Воронківці, с. Григорівка (Старокостянтинівська громада)") == [
        "с. Воронківці (Старокостянтинівська громада)",
        "с. Григорівка (Старокостянтинівська громада)",
    ]

    # Live 112-row planned fixture: exactly 8 rows belong to Starokostiantyniv community.
    planned_html = (
        ROOT / "tests" / "fixtures" / "raw" / "eventlist_planned_rem12_current" / "response.html"
    ).read_text(encoding="utf-8")
    raw_planned = parse_eventlist_table(planned_html, cfg.selectors.eventlist)
    assert len(raw_planned) == 112
    assert extract_max_page(planned_html, cfg.selectors.eventlist) == 1

    observed_planned, unrec_planned = build_observed_events(
        raw_planned,
        kind="planned",
        community_index=idx,
        normalizer=norm,
    )
    assert len(observed_planned) == 8
    assert unrec_planned == []

    # Verify Popivtsi excluded 2 'вул. автодорога ...' lines leaving clean streets.
    popivtsi = next(ev for ev in observed_planned if ev.territory["settlement"] == "с. Попівці")
    assert len(popivtsi.addresses) == 9
    assert all("автодорога" not in a["street"].lower() for a in popivtsi.addresses)

    # Live emergency fixture contains only Krasyliv -> 0 events for our community.
    emergency_html = (
        ROOT / "tests" / "fixtures" / "raw" / "eventlist_emergency_rem12_current" / "response.html"
    ).read_text(encoding="utf-8")
    raw_em = parse_eventlist_table(emergency_html, cfg.selectors.eventlist)
    assert len(raw_em) == 1
    observed_em, unrec_em = build_observed_events(
        raw_em,
        kind="emergency",
        community_index=idx,
        normalizer=norm,
    )
    assert observed_em == []
    assert unrec_em == []


def test_build_observed_events_edge_cases_multisettlement_alias_move_and_exclusions() -> None:
    cfg = load_config(ROOT / "config.yaml")
    idx, norm = _load_normalizer()

    html = """
    <div class="events-wrapper">
      <table class="table-post-list table-shutdowns">
        <tbody>
          <tr>
            <td>
              <p class="city">с. Воронківці, с. Першотравневе (Старокостянтинівська громада)</p>
            </td>
            <td>Аварійні</td>
            <td>30.11.2026</td>
            <td><div class="stime">30.11.2026 <strong>10:00</strong></div></td>
            <td></td>
          </tr>
          <tr class="street">
            <td colspan="6">
              <p><strong>вул. Незалежності</strong><span class="house">1-8, 12-a</span></p>
              <p><strong>вул. Невідома Тестова</strong><span class="house">5</span></p>
            </td>
          </tr>
          <tr>
            <td><p class="city">с. Воронківці (Старокостянтинівська громада)</p></td>
            <td>Аварійні</td>
            <td>30.11.2026</td>
            <td><div class="stime">30.11.2026 <strong>11:00</strong></div></td>
            <td></td>
          </tr>
          <tr class="street">
            <td colspan="6">
              <p><strong>КТП-15</strong><span class="house">оп. 4</span></p>
            </td>
          </tr>
          <tr>
            <td><p class="city">с. Григорівка (Старокостянтинівська громада)</p></td>
            <td>Аварійні</td>
            <td>30.11.2026</td>
            <td><div class="stime">30.11.2026 <strong>12:00</strong></div></td>
            <td></td>
          </tr>
        </tbody>
      </table>
    </div>
    """
    rows = parse_eventlist_table(html, cfg.selectors.eventlist)
    assert len(rows) == 3

    observed, unrec = build_observed_events(
        rows,
        kind="emergency",
        community_index=idx,
        normalizer=norm,
    )
    # Row 1 splits into 2 settlements (Воронківці + Березівка alias);
    # Row 2 is 100% KTP noise -> dropped;
    # Row 3 is genuine whole-village without streets -> kept with addresses=().
    assert len(observed) == 3
    multi_events = [ev for ev in observed if ev.group_id is not None]
    assert len(multi_events) == 2
    assert multi_events[0].group_id == multi_events[1].group_id
    assert {ev.territory["settlement"] for ev in multi_events} == {"с. Воронківці", "с. Березівка"}
    assert multi_events[0].ends_at is None

    voron_addrs = {a["street"]: a for a in multi_events[0].addresses}
    assert voron_addrs["вул. Незалежності"]["address_status"] == "ambiguous_range"
    assert voron_addrs["вул. Незалежності"]["houses"] == ["1-8", "12А"]
    assert len([u for u in unrec if u.raw_street == "вул. Невідома Тестова"]) == 2

    hryhorivka = next(ev for ev in observed if ev.territory["settlement"] == "с. Григорівка")
    assert hryhorivka.addresses == ()


def test_fetch_eventlist_stateless_pagination_duplicate_stop_and_error_states() -> None:
    cfg = load_config(ROOT / "config.yaml")
    sleeps: list[float] = []
    clock = FixedClock(datetime(2026, 11, 30, 10, 0, tzinfo=KYIV_TZ))

    page1 = """
    <div class="events-wrapper">
      <table class="table-post-list table-shutdowns"><tbody>
        <tr>
          <td><p class="city">м. Старокостянтинів</p></td>
          <td>Планові</td><td>29.11.2026</td>
          <td>30.11.2026 09:00</td><td>30.11.2026 12:00</td>
        </tr>
      </tbody></table>
      <div class="pagination">
        <a data-page="1">1</a><a data-page="2">2</a><a data-page="3">3</a>
      </div>
    </div>
    """
    page2 = """
    <div class="events-wrapper">
      <table class="table-post-list table-shutdowns"><tbody>
        <tr>
          <td><p class="city">с. Григорівка</p></td>
          <td>Планові</td><td>29.11.2026</td>
          <td>01.12.2026 09:00</td><td>01.12.2026 12:00</td>
        </tr>
      </tbody></table>
    </div>
    """
    # Page 3 duplicates Page 2 -> triggers duplicate-hash stop cleanly.
    transport = ScriptedTransport(
        [
            HttpResponse(200, page1, {}, cfg.sources.eventlist_endpoint),
            HttpResponse(200, page2, {}, cfg.sources.eventlist_endpoint),
            HttpResponse(200, page2, {}, cfg.sources.eventlist_endpoint),
        ]
    )
    client = HttpClient(cfg.http, transport=transport, clock=clock, sleep_fn=sleeps.append)
    outcome = fetch_eventlist(
        client,
        cfg,
        kind="emergency",
        date_from=date(2026, 11, 30),
        date_to=date(2026, 12, 1),
    )
    assert outcome.state == "ok"
    assert len(outcome.rows) == 2
    assert outcome.pages_fetched == 2
    assert len(sleeps) == 2  # polite_pause before page 2 and page 3
    # Verify mandatory non-empty DateRange was sent for TypeId=1.
    assert transport.calls[0]["data"]["TypeId"] == 1
    assert transport.calls[0]["data"]["RemId"] == 12
    assert transport.calls[0]["data"]["DateRange"] == "30.11.2026 - 01.12.2026"
    assert transport.calls[0]["headers"]["X-Requested-With"] == "XMLHttpRequest"

    # not_selected -> layout_changed (never empty).
    not_selected_html = (
        ROOT / "tests" / "fixtures" / "raw" / "eventlist_not_selected" / "response.html"
    ).read_text(encoding="utf-8")
    ns_transport = ScriptedTransport(
        [HttpResponse(200, not_selected_html, {}, cfg.sources.eventlist_endpoint)]
    )
    ns_outcome = fetch_eventlist(
        HttpClient(cfg.http, transport=ns_transport, clock=clock, sleep_fn=lambda _: None),
        cfg,
        kind="planned",
        date_from=date(2026, 11, 30),
        date_to=date(2026, 12, 7),
    )
    assert ns_outcome.state == "layout_changed"

    # no_events -> empty.
    empty_transport = ScriptedTransport(
        [HttpResponse(200, "<div>Відключень не знайдено</div>", {}, cfg.sources.eventlist_endpoint)]
    )
    empty_outcome = fetch_eventlist(
        HttpClient(cfg.http, transport=empty_transport, clock=clock, sleep_fn=lambda _: None),
        cfg,
        kind="emergency",
        date_from=date(2026, 11, 30),
        date_to=date(2026, 12, 1),
    )
    assert empty_outcome.state == "empty"


def test_outages_quiet_noop_skips_raw_status_and_telemetry_on_unchanged_run(tmp_path: Path) -> None:
    cfg = load_config(ROOT / "config.yaml")
    idx, norm = _load_normalizer()
    empty_html = "<div>Відключень не знайдено</div>"

    t0 = datetime(2026, 12, 4, 10, 0, tzinfo=KYIV_TZ)
    res1 = run_outages_contour(
        tmp_path,
        cfg,
        kind="emergency",
        community_index=idx,
        normalizer=norm,
        http_client=HttpClient(
            cfg.http,
            transport=ScriptedTransport(
                [HttpResponse(200, empty_html, {}, cfg.sources.eventlist_endpoint)]
            ),
            clock=FixedClock(t0),
            sleep_fn=lambda _: None,
        ),
        clock=FixedClock(t0),
        save_raw=True,
        quiet_noop=True,
    )
    assert res1.source_state == "empty"
    assert res1.data_changed is True  # initial slice creation
    raw_dir = tmp_path / "operational" / "raw" / "2026-12-04"
    assert len(list(raw_dir.glob("*.html.gz"))) == 1
    tel_path = tmp_path / "operational" / "telemetry" / "2026-12-04.jsonl"
    tel_lines_after_1 = len(tel_path.read_text(encoding="utf-8").splitlines())

    # Second unchanged run on same day skips raw, status, and telemetry.
    t1 = datetime(2026, 12, 4, 10, 30, tzinfo=KYIV_TZ)
    res2 = run_outages_contour(
        tmp_path,
        cfg,
        kind="emergency",
        community_index=idx,
        normalizer=norm,
        http_client=HttpClient(
            cfg.http,
            transport=ScriptedTransport(
                [HttpResponse(200, empty_html, {}, cfg.sources.eventlist_endpoint)]
            ),
            clock=FixedClock(t1),
            sleep_fn=lambda _: None,
        ),
        clock=FixedClock(t1),
        save_raw=True,
        quiet_noop=True,
    )
    assert res2.data_changed is False
    assert res2.raw_files == ()
    assert len(list(raw_dir.glob("*.html.gz"))) == 1
    status_em = read_json(tmp_path / "status" / "emergency.json")
    assert status_em is not None
    assert status_em["last_checked_at"] == "2026-12-04T10:00:00+02:00"
    assert len(tel_path.read_text(encoding="utf-8").splitlines()) == tel_lines_after_1

    # Failure (HTTP 503) always updates status and telemetry.
    t2 = datetime(2026, 12, 4, 11, 0, tzinfo=KYIV_TZ)
    res3 = run_outages_contour(
        tmp_path,
        cfg,
        kind="emergency",
        community_index=idx,
        normalizer=norm,
        http_client=HttpClient(
            cfg.http,
            transport=ScriptedTransport(
                [HttpResponse(503, "unavailable", {}, cfg.sources.eventlist_endpoint)] * 4
            ),
            clock=FixedClock(t2),
            sleep_fn=lambda _: None,
        ),
        clock=FixedClock(t2),
        save_raw=True,
        quiet_noop=True,
    )
    assert res3.source_state == "http_error"
    st_err = read_json(tmp_path / "status" / "emergency.json")
    assert st_err is not None
    assert st_err["status"] == "degraded"
    assert len(tel_path.read_text(encoding="utf-8").splitlines()) == tel_lines_after_1 + 1


def test_outages_quiet_noop_heartbeat_refreshes_status_after_interval(tmp_path: Path) -> None:
    cfg = load_config(ROOT / "config.yaml")
    idx, norm = _load_normalizer()
    empty_html = "<div>Відключень не знайдено</div>"

    t0 = datetime(2026, 12, 4, 10, 0, tzinfo=KYIV_TZ)
    run_outages_contour(
        tmp_path,
        cfg,
        kind="emergency",
        community_index=idx,
        normalizer=norm,
        http_client=HttpClient(
            cfg.http,
            transport=ScriptedTransport(
                [HttpResponse(200, empty_html, {}, cfg.sources.eventlist_endpoint)]
            ),
            clock=FixedClock(t0),
            sleep_fn=lambda _: None,
        ),
        clock=FixedClock(t0),
        save_raw=True,
        quiet_noop=True,
        heartbeat_minutes=120,
    )
    raw_dir = tmp_path / "operational" / "raw" / "2026-12-04"
    assert len(list(raw_dir.glob("*.html.gz"))) == 1

    # After 30 min (< 120 min), clean noop still skips status rewrite.
    t1 = datetime(2026, 12, 4, 10, 30, tzinfo=KYIV_TZ)
    run_outages_contour(
        tmp_path,
        cfg,
        kind="emergency",
        community_index=idx,
        normalizer=norm,
        http_client=HttpClient(
            cfg.http,
            transport=ScriptedTransport(
                [HttpResponse(200, empty_html, {}, cfg.sources.eventlist_endpoint)]
            ),
            clock=FixedClock(t1),
            sleep_fn=lambda _: None,
        ),
        clock=FixedClock(t1),
        save_raw=True,
        quiet_noop=True,
        heartbeat_minutes=120,
    )
    st1 = read_json(tmp_path / "status" / "emergency.json")
    assert st1 is not None
    assert st1["last_checked_at"] == "2026-12-04T10:00:00+02:00"
    assert len(list(raw_dir.glob("*.html.gz"))) == 1

    # After 125 min (>= 120 min), heartbeat refreshes status without extra raw HTML.
    t2 = datetime(2026, 12, 4, 12, 5, tzinfo=KYIV_TZ)
    run_outages_contour(
        tmp_path,
        cfg,
        kind="emergency",
        community_index=idx,
        normalizer=norm,
        http_client=HttpClient(
            cfg.http,
            transport=ScriptedTransport(
                [HttpResponse(200, empty_html, {}, cfg.sources.eventlist_endpoint)]
            ),
            clock=FixedClock(t2),
            sleep_fn=lambda _: None,
        ),
        clock=FixedClock(t2),
        save_raw=True,
        quiet_noop=True,
        heartbeat_minutes=120,
    )
    st2 = read_json(tmp_path / "status" / "emergency.json")
    assert st2 is not None
    assert st2["last_checked_at"] == "2026-12-04T12:05:00+02:00"
    assert st2["last_success_at"] == "2026-12-04T12:05:00+02:00"
    assert len(list(raw_dir.glob("*.html.gz"))) == 1

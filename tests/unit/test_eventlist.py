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


def test_parse_new_column_order_transition_and_shift_guard(tmp_path: Path) -> None:
    cfg = load_config(ROOT / "config.yaml")
    idx, norm = _load_normalizer()

    old_html = """
    <div class="events-wrapper">
      <table class="table-post-list table-shutdowns">
        <thead>
          <tr>
            <th>Адреса</th>
            <th>Вид робіт</th>
            <th>Дата створення запису про відключення</th>
            <th>Орієнтований час початку відключення</th>
            <th>Орієнтований час відновлення розподілу ел.ен.</th>
          </tr>
        </thead>
        <tbody>
          <tr>
            <td><p class="city">с. Грибенинка (Старокостянтинівська громада)</p></td>
            <td>Проведення ремонтних робіт</td>
            <td>23.12.2026</td>
            <td><div class="stime">30.12.2026 <strong>09:00</strong></div></td>
            <td><div class="stime">30.12.2026 <strong>17:00</strong></div></td>
          </tr>
          <tr class="street">
            <td colspan="6">
              <p><strong>вул. Центральна</strong><span class="house">1, 2</span></p>
            </td>
          </tr>
          <tr>
            <td><p class="city">с. Немирівка (Старокостянтинівська громада)</p></td>
            <td>Проведення ремонтних робіт</td>
            <td>24.12.2026</td>
            <td><div class="stime">31.12.2026 <strong>09:00</strong></div></td>
            <td><div class="stime">31.12.2026 <strong>17:00</strong></div></td>
          </tr>
          <tr class="street">
            <td colspan="6"><p><strong>вул. Миру</strong><span class="house">3</span></p></td>
          </tr>
        </tbody>
      </table>
    </div>
    """
    new_html = """
    <div class="events-wrapper">
      <table class="table-post-list table-shutdowns">
        <thead>
          <tr>
            <th>Адреса</th>
            <th>Дата створення запису про відключення</th>
            <th>Орієнтований час початку відключення</th>
            <th>Орієнтований час відновлення розподілу ел.ен.</th>
            <th>Вид робіт</th>
          </tr>
        </thead>
        <tbody>
          <tr>
            <td><p class="city">с. Грибенинка (Старокостянтинівська громада)</p></td>
            <td><div class="stime">23.12.2026</div></td>
            <td><div class="stime">30.12.2026 <strong>09:00</strong></div></td>
            <td><div class="stime">30.12.2026 <strong>17:00</strong></div></td>
            <td>Проведення ремонтних робіт</td>
          </tr>
          <tr class="street">
            <td colspan="6">
              <p><strong>вул. Центральна</strong><span class="house">1, 2</span></p>
            </td>
          </tr>
          <tr>
            <td><p class="city">с. Немирівка (Старокостянтинівська громада)</p></td>
            <td><div class="stime">24.12.2026</div></td>
            <td><div class="stime">31.12.2026 <strong>09:00</strong></div></td>
            <td><div class="stime">31.12.2026 <strong>17:00</strong></div></td>
            <td>Проведення ремонтних робіт</td>
          </tr>
          <tr class="street">
            <td colspan="6"><p><strong>вул. Миру</strong><span class="house">3</span></p></td>
          </tr>
        </tbody>
      </table>
    </div>
    """
    new_emergency_html = """
    <div class="events-wrapper">
      <table class="table-post-list table-shutdowns">
        <thead>
          <tr>
            <th>Адреса</th>
            <th>Дата створення запису про відключення</th>
            <th>Орієнтований час початку відключення</th>
            <th>Орієнтований час відновлення розподілу ел.ен.</th>
            <th>Вид робіт</th>
          </tr>
        </thead>
        <tbody>
          <tr>
            <td><p class="city">с. Грибенинка (Старокостянтинівська громада)</p></td>
            <td><div class="stime">30.12.2026</div></td>
            <td><div class="stime">30.12.2026 <strong>10:57</strong></div></td>
            <td><div class="stime">30.12.2026 <strong>16:57</strong></div></td>
            <td>Аварійні</td>
          </tr>
        </tbody>
      </table>
    </div>
    """

    parsed_planned = parse_eventlist_table(new_html, cfg.selectors.eventlist)
    assert len(parsed_planned) == 2
    assert parsed_planned[0].work_type_label == "Проведення ремонтних робіт"
    assert parsed_planned[0].created_raw == "23.12.2026"
    assert parsed_planned[0].starts_at == datetime(2026, 12, 30, 9, 0, tzinfo=KYIV_TZ)
    assert parsed_planned[0].ends_at == datetime(2026, 12, 30, 17, 0, tzinfo=KYIV_TZ)

    parsed_em = parse_eventlist_table(new_emergency_html, cfg.selectors.eventlist)
    assert len(parsed_em) == 1
    assert parsed_em[0].work_type_label == "Аварійні"
    assert parsed_em[0].created_raw == "30.12.2026"
    assert parsed_em[0].starts_at == datetime(2026, 12, 30, 10, 57, tzinfo=KYIV_TZ)
    assert parsed_em[0].ends_at == datetime(2026, 12, 30, 16, 57, tzinfo=KYIV_TZ)

    # Run 1 with old column order at 06:20
    t0 = datetime(2026, 12, 30, 6, 20, tzinfo=KYIV_TZ)
    res1 = run_outages_contour(
        tmp_path,
        cfg,
        kind="planned",
        community_index=idx,
        normalizer=norm,
        http_client=HttpClient(
            cfg.http,
            transport=ScriptedTransport(
                [HttpResponse(200, old_html, {}, cfg.sources.eventlist_endpoint)]
            ),
            clock=FixedClock(t0),
            sleep_fn=lambda _: None,
        ),
        clock=FixedClock(t0),
        save_raw=False,
    )
    assert res1.source_state == "ok"
    today_before = read_json(tmp_path / "planned" / "today.json")
    tm_before = read_json(tmp_path / "planned" / "tomorrow.json")
    assert today_before is not None and tm_before is not None
    orig_today_id = today_before["events"][0]["event_id"]
    orig_tm_id = tm_before["events"][0]["event_id"]

    # Run 2 with new 2026-12-30 column order at 11:21: zero false transitions or null ends_at.
    t1 = datetime(2026, 12, 30, 11, 21, tzinfo=KYIV_TZ)
    res2 = run_outages_contour(
        tmp_path,
        cfg,
        kind="planned",
        community_index=idx,
        normalizer=norm,
        http_client=HttpClient(
            cfg.http,
            transport=ScriptedTransport(
                [HttpResponse(200, new_html, {}, cfg.sources.eventlist_endpoint)]
            ),
            clock=FixedClock(t1),
            sleep_fn=lambda _: None,
        ),
        clock=FixedClock(t1),
        save_raw=False,
    )
    assert res2.source_state == "ok"
    today_after = read_json(tmp_path / "planned" / "today.json")
    tm_after = read_json(tmp_path / "planned" / "tomorrow.json")
    assert today_after is not None and tm_after is not None
    assert len(today_after["events"]) == 1
    assert today_after["events"][0]["event_id"] == orig_today_id
    assert today_after["events"][0]["state"] == "active"
    assert today_after["events"][0]["ends_at"] == "2026-12-30T17:00:00+02:00"
    assert today_after["events"][0]["work_type_label"] == "Проведення ремонтних робіт"
    assert today_after["events"][0]["created_at_source"] == "23.12.2026"
    assert len(tm_after["events"]) == 1
    assert tm_after["events"][0]["event_id"] == orig_tm_id
    assert tm_after["events"][0]["state"] == "upcoming"
    assert tm_after["events"][0]["ends_at"] == "2026-12-31T17:00:00+02:00"

    # Run 3 with shifted body under stale <thead> -> layout_changed, showcase untouched
    today_bytes = (tmp_path / "planned" / "today.json").read_bytes()
    tm_bytes = (tmp_path / "planned" / "tomorrow.json").read_bytes()
    disp_tm_bytes = (tmp_path / "display" / "tomorrow.json").read_bytes()

    shifted_html = old_html.replace(
        """<td>Проведення ремонтних робіт</td>
            <td>23.12.2026</td>
            <td><div class="stime">30.12.2026 <strong>09:00</strong></div></td>
            <td><div class="stime">30.12.2026 <strong>17:00</strong></div></td>""",
        """<td>23.12.2026</td>
            <td><div class="stime">30.12.2026 <strong>09:00</strong></div></td>
            <td><div class="stime">30.12.2026 <strong>17:00</strong></div></td>
            <td>Проведення ремонтних робіт</td>""",
    )
    t2 = datetime(2026, 12, 30, 12, 0, tzinfo=KYIV_TZ)
    res3 = run_outages_contour(
        tmp_path,
        cfg,
        kind="planned",
        community_index=idx,
        normalizer=norm,
        http_client=HttpClient(
            cfg.http,
            transport=ScriptedTransport(
                [HttpResponse(200, shifted_html, {}, cfg.sources.eventlist_endpoint)]
            ),
            clock=FixedClock(t2),
            sleep_fn=lambda _: None,
        ),
        clock=FixedClock(t2),
        save_raw=False,
    )
    assert res3.source_state == "layout_changed"
    assert (tmp_path / "planned" / "today.json").read_bytes() == today_bytes
    assert (tmp_path / "planned" / "tomorrow.json").read_bytes() == tm_bytes
    assert (tmp_path / "display" / "tomorrow.json").read_bytes() == disp_tm_bytes


def test_open_ended_event_does_not_leak_to_tomorrow_or_upcoming(tmp_path: Path) -> None:
    cfg = load_config(ROOT / "config.yaml")
    idx, norm = _load_normalizer()

    open_ended_html = """
    <div class="events-wrapper">
      <table class="table-post-list table-shutdowns">
        <thead>
          <tr>
            <th>Адреса</th>
            <th>Дата створення запису про відключення</th>
            <th>Орієнтований час початку відключення</th>
            <th>Орієнтований час відновлення розподілу ел.ен.</th>
            <th>Вид робіт</th>
          </tr>
        </thead>
        <tbody>
          <tr>
            <td><p class="city">с. Грибенинка (Старокостянтинівська громада)</p></td>
            <td>30.12.2026</td>
            <td><div class="stime">30.12.2026 <strong>17:00</strong></div></td>
            <td></td>
            <td>Планові</td>
          </tr>
        </tbody>
      </table>
    </div>
    """
    t0 = datetime(2026, 12, 30, 11, 21, tzinfo=KYIV_TZ)
    res = run_outages_contour(
        tmp_path,
        cfg,
        kind="planned",
        community_index=idx,
        normalizer=norm,
        http_client=HttpClient(
            cfg.http,
            transport=ScriptedTransport(
                [HttpResponse(200, open_ended_html, {}, cfg.sources.eventlist_endpoint)]
            ),
            clock=FixedClock(t0),
            sleep_fn=lambda _: None,
        ),
        clock=FixedClock(t0),
        save_raw=False,
    )
    assert res.source_state == "ok"

    pl_today = read_json(tmp_path / "planned" / "today.json")
    pl_tm = read_json(tmp_path / "planned" / "tomorrow.json")
    pl_up = read_json(tmp_path / "planned" / "upcoming.json")
    disp_tm = read_json(tmp_path / "display" / "tomorrow.json")

    assert pl_today is not None and len(pl_today["events"]) == 1
    assert pl_today["events"][0]["ends_at"] is None
    assert pl_tm is not None and pl_tm["events"] == []
    assert pl_up is not None and pl_up["events"] == []
    assert disp_tm is not None
    assert disp_tm["counts"]["total_events"] == 0
    assert disp_tm["upcoming_preview"]["events_count"] == 0

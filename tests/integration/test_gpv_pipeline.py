"""Integration and golden tests for GPV dual-radar, rollover continuity, replay, and CLIs."""

from __future__ import annotations

import json
from collections.abc import Mapping
from datetime import datetime
from pathlib import Path
from typing import Any

import pytest
from jsonschema import Draft202012Validator, FormatChecker

from src.core.clock import KYIV_TZ, FixedClock
from src.core.config import load_config
from src.core.gpv import ALL_LIGHT_GRID_48, SUBQUEUE_IDS
from src.core.gpv.engine import collect_blocks_from_sources, replay_gpv_day, run_gpv_contour
from src.core.http import HttpClient, HttpResponse
from src.core.rollover import run_rollover
from src.core.storage import read_gzip_bytes, read_json
from src.runners import run_gpv_today, run_gpv_tomorrow

ROOT = Path(__file__).resolve().parent.parent.parent


class UrlRouterTransport:
    """In-memory HttpTransport routing URLs to configured HttpResponse payloads."""

    def __init__(self, routes: Mapping[str, HttpResponse]) -> None:
        self._routes = dict(routes)
        self.calls: list[tuple[str, dict[str, str]]] = []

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
        self.calls.append((url, dict(headers or {})))
        return self._routes[url]


def _validate(schema_name: str, payload: Any) -> None:
    schema = json.loads((ROOT / "schemas" / schema_name).read_text(encoding="utf-8"))
    Draft202012Validator(schema, format_checker=FormatChecker()).validate(payload)


def test_gpv_today_dual_radar_dedup_on_live_raw_fixtures(tmp_path: Path) -> None:
    cfg = load_config(ROOT / "config.yaml")
    gpv_html = (ROOT / "tests" / "fixtures" / "raw" / "gpv_page" / "response.html").read_text(
        encoding="utf-8"
    )
    news_list_html = (
        ROOT / "tests" / "fixtures" / "raw" / "news_list" / "response.html"
    ).read_text(encoding="utf-8")
    news_item_html = (
        ROOT / "tests" / "fixtures" / "raw" / "news_gpv_item" / "response.html"
    ).read_text(encoding="utf-8")

    routes = {
        cfg.sources.gpv_page: HttpResponse(200, gpv_html, {}, cfg.sources.gpv_page),
        cfg.sources.news_list: HttpResponse(200, news_list_html, {}, cfg.sources.news_list),
        "https://hoe.com.ua/post/prognoz-gpv-na-29-listopada.html": HttpResponse(
            200,
            news_item_html,
            {},
            "https://hoe.com.ua/post/prognoz-gpv-na-29-listopada.html",
        ),
    }

    clock = FixedClock(datetime(2026, 11, 29, 8, 5, tzinfo=KYIV_TZ))
    res = run_gpv_contour(
        tmp_path,
        cfg,
        slice_name="today",
        http_client=HttpClient(
            cfg.http, transport=UrlRouterTransport(routes), clock=clock, sleep_fn=lambda _: None
        ),
        clock=clock,
    )

    assert res.contour == "gpv-today"
    assert res.source_state == "ok"
    assert res.status == "initial"
    assert res.revision == 1  # deduplicated identical block from gpv_page & news_gpv_item!
    assert res.data_changed is True
    assert any(p.endswith(".jsonl.gz") for p in res.raw_files)

    gpv_today = read_json(tmp_path / "gpv" / "today.json")
    manifest = read_json(tmp_path / "manifest.json")
    status_today = read_json(tmp_path / "status" / "gpv-today.json")
    assert gpv_today is not None and manifest is not None and status_today is not None
    _validate("gpv-slice.schema.json", gpv_today)
    _validate("manifest.schema.json", manifest)
    _validate("status.schema.json", status_today)

    assert len(gpv_today["revisions_summary"]) == 1
    assert set(gpv_today["subqueues"]) == set(SUBQUEUE_IDS)
    assert manifest["datasets"]["gpv/today"]["path"] == "data/gpv/today.json"

    rev_file = next(p for p in res.raw_files if p.endswith(".jsonl.gz"))
    rev_raw = read_gzip_bytes(tmp_path / rev_file)
    assert rev_raw is not None and b'"revision": 1' in rev_raw


def test_golden_gpv_tomorrow_rollover_to_today_and_intraday_cement(tmp_path: Path) -> None:
    """Golden test (closing D-6): forecast on D -> midnight rollover -> intraday on D+1."""
    cfg = load_config(ROOT / "config.yaml")

    # Day 0 evening (29.11 19:00): initial forecast for 30.11.
    gpv_html_d0_v1 = """
    <div class="post">
      <p>Прогноз ГПВ на 30 листопада.</p>
      <p>Години відсутності електроенергії:<br/>
      Підчерга 1.1 – 06:00-10:00; 18:00-22:00.<br/>
      Підчерга 2.1 – 10:00-14:00.</p>
    </div>
    """
    t0 = datetime(2026, 11, 29, 19, 0, tzinfo=KYIV_TZ)
    res_tm_1 = run_gpv_contour(
        tmp_path,
        cfg,
        slice_name="tomorrow",
        http_client=HttpClient(
            cfg.http,
            transport=UrlRouterTransport(
                {
                    cfg.sources.gpv_page: HttpResponse(
                        200, gpv_html_d0_v1, {}, cfg.sources.gpv_page
                    ),
                    cfg.sources.news_list: HttpResponse(404, "none", {}, cfg.sources.news_list),
                }
            ),
            clock=FixedClock(t0),
            sleep_fn=lambda _: None,
        ),
        clock=FixedClock(t0),
        save_raw=False,
    )
    assert res_tm_1.revision == 1
    assert res_tm_1.status == "initial"

    # Day 0 late update (29.11 23:40): (ОНОВЛЕНО, 23:40) full rewrite from 00:00 on tomorrow!
    gpv_html_d0_v2 = """
    <div class="post">
      <p>Графік на 30 листопада (оновлено, 23:40).</p>
      <p>Підчерга 1.1 – 08:00-12:00; 18:00-22:00.</p>
    </div>
    """
    t1 = datetime(2026, 11, 29, 23, 40, tzinfo=KYIV_TZ)
    res_tm_2 = run_gpv_contour(
        tmp_path,
        cfg,
        slice_name="tomorrow",
        http_client=HttpClient(
            cfg.http,
            transport=UrlRouterTransport(
                {
                    cfg.sources.gpv_page: HttpResponse(
                        200, gpv_html_d0_v2, {}, cfg.sources.gpv_page
                    ),
                    cfg.sources.news_list: HttpResponse(404, "none", {}, cfg.sources.news_list),
                }
            ),
            clock=FixedClock(t1),
            sleep_fn=lambda _: None,
        ),
        clock=FixedClock(t1),
        save_raw=False,
    )
    assert res_tm_2.revision == 2
    assert res_tm_2.status == "updated"

    # Midnight rollover to 30.11: tomorrow (rev 2) -> today preserving revision & summary.
    roll = run_rollover(
        tmp_path,
        cfg,
        clock=FixedClock(datetime(2026, 11, 30, 0, 3, tzinfo=KYIV_TZ)),
    )
    assert roll.rolled_over is True
    promoted = read_json(tmp_path / "gpv" / "today.json")
    assert promoted is not None
    _validate("gpv-slice.schema.json", promoted)
    assert promoted["revision"] == 2
    assert len(promoted["revisions_summary"]) == 2
    # Morning 08:00-12:00 outage (slots 16..24) is active in today's schedule.
    assert promoted["subqueues"]["1.1"]["grid_48"][16:24] == "00000000"

    # Day 1 intraday update (30.11 15:05): (оновлено з 15:00) cements <15:00 & sets >=15:00.
    gpv_html_d1_v3 = """
    <div class="post">
      <p>Графік на 30.11.2026 (оновлено з 15:00).</p>
      <p>Підчерга 1.1 – 16:00-19:00.<br/>
      Підчерга 2.1 – 17:00-20:00.</p>
    </div>
    """
    t2 = datetime(2026, 11, 30, 15, 5, tzinfo=KYIV_TZ)
    res_td_3 = run_gpv_contour(
        tmp_path,
        cfg,
        slice_name="today",
        http_client=HttpClient(
            cfg.http,
            transport=UrlRouterTransport(
                {
                    cfg.sources.gpv_page: HttpResponse(
                        200, gpv_html_d1_v3, {}, cfg.sources.gpv_page
                    ),
                    cfg.sources.news_list: HttpResponse(404, "none", {}, cfg.sources.news_list),
                }
            ),
            clock=FixedClock(t2),
            sleep_fn=lambda _: None,
        ),
        clock=FixedClock(t2),
        save_raw=False,
    )
    assert res_td_3.revision == 3
    final_today = read_json(tmp_path / "gpv" / "today.json")
    assert final_today is not None
    _validate("gpv-slice.schema.json", final_today)
    # 08:00-12:00 was cemented untouched, while 16:00-19:00 replaced 18:00-22:00!
    assert final_today["subqueues"]["1.1"]["intervals"] == [
        {"from": "08:00", "to": "12:00"},
        {"from": "16:00", "to": "19:00"},
    ]

    # Deterministic replay reproduces the exact same grids & intervals.
    b1, _ = collect_blocks_from_sources(
        gpv_html_d0_v1,
        [],
        target_date=t2.date(),
        reference_date=t0.date(),
        selectors=cfg.selectors.gpv,
    )
    b2, _ = collect_blocks_from_sources(
        gpv_html_d0_v2,
        [],
        target_date=t2.date(),
        reference_date=t0.date(),
        selectors=cfg.selectors.gpv,
    )
    b3, _ = collect_blocks_from_sources(
        gpv_html_d1_v3,
        [],
        target_date=t2.date(),
        reference_date=t2.date(),
        selectors=cfg.selectors.gpv,
    )
    replayed = replay_gpv_day(
        [(b1[0], "tomorrow"), (b2[0], "tomorrow"), (b3[0], "today")],
        slice_name="today",
        target_date=t2.date(),
        now=t2,
        source_url=cfg.sources.gpv_page,
    )
    _validate("gpv-slice.schema.json", replayed)
    assert replayed["subqueues"] == final_today["subqueues"]


def test_gpv_failure_isolation_unparsed_attention_and_cli_smoke(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: Any,
) -> None:
    cfg = load_config(ROOT / "config.yaml")
    valid_html = """
    <div class="post">
      <p>29.11.2026 р. Підчерга 1.1 – 10:00-12:00.</p>
    </div>
    """
    t0 = datetime(2026, 11, 29, 10, 0, tzinfo=KYIV_TZ)
    run_gpv_contour(
        tmp_path,
        cfg,
        slice_name="today",
        http_client=HttpClient(
            cfg.http,
            transport=UrlRouterTransport(
                {
                    cfg.sources.gpv_page: HttpResponse(200, valid_html, {}, cfg.sources.gpv_page),
                    cfg.sources.news_list: HttpResponse(404, "", {}, cfg.sources.news_list),
                }
            ),
            clock=FixedClock(t0),
            sleep_fn=lambda _: None,
        ),
        clock=FixedClock(t0),
        save_raw=False,
    )
    snapshot = (tmp_path / "gpv" / "today.json").read_bytes()

    # layout_changed (missing div.post) preserves showcase bytes & marks error.
    t1 = datetime(2026, 11, 29, 10, 30, tzinfo=KYIV_TZ)
    bad_layout = run_gpv_contour(
        tmp_path,
        cfg,
        slice_name="today",
        http_client=HttpClient(
            cfg.http,
            transport=UrlRouterTransport(
                {
                    cfg.sources.gpv_page: HttpResponse(
                        200, "<div>changed</div>", {}, cfg.sources.gpv_page
                    )
                }
            ),
            clock=FixedClock(t1),
            sleep_fn=lambda _: None,
        ),
        clock=FixedClock(t1),
        save_raw=False,
    )
    assert bad_layout.source_state == "layout_changed"
    assert (tmp_path / "gpv" / "today.json").read_bytes() == snapshot

    # CLI smoke test for run_gpv_today & run_gpv_tomorrow.
    class StubGpvClient(HttpClient):
        def __init__(self, *args: Any, **kwargs: Any) -> None:
            kwargs["transport"] = UrlRouterTransport(
                {
                    cfg.sources.gpv_page: HttpResponse(
                        200,
                        "<div class='post'><p>Архів без графіка</p></div>",
                        {},
                        cfg.sources.gpv_page,
                    ),
                    cfg.sources.news_list: HttpResponse(404, "", {}, cfg.sources.news_list),
                }
            )
            kwargs["sleep_fn"] = lambda _: None
            super().__init__(*args, **kwargs)

    monkeypatch.setattr("src.core.gpv.engine.HttpClient", StubGpvClient)
    assert (
        run_gpv_today.main(
            [
                "--config",
                str(ROOT / "config.yaml"),
                "--data-dir",
                str(tmp_path / "cli_td"),
                "--no-save-raw",
            ]
        )
        == 0
    )
    td_out = json.loads(capsys.readouterr().out)
    assert td_out["contour"] == "gpv-today"
    assert td_out["status"] == "waiting"

    assert (
        run_gpv_tomorrow.main(
            [
                "--config",
                str(ROOT / "config.yaml"),
                "--data-dir",
                str(tmp_path / "cli_tm"),
                "--no-save-raw",
            ]
        )
        == 0
    )
    tm_out = json.loads(capsys.readouterr().out)
    assert tm_out["contour"] == "gpv-tomorrow"
    tm_json = read_json(tmp_path / "cli_tm" / "gpv" / "tomorrow.json")
    assert tm_json is not None and tm_json["subqueues"]["1.1"]["grid_48"] == ALL_LIGHT_GRID_48


def test_gpv_quiet_noop_skips_unchanged_and_keeps_attention(tmp_path: Path) -> None:
    cfg = load_config(ROOT / "config.yaml")
    valid_html = """
    <div class="post">
      <p>Графік на 04.12.2026.</p>
      <p>Години відсутності електроенергії:<br/>
      Підчерга 1.1 – 10:00-12:00.</p>
    </div>
    """
    t0 = datetime(2026, 12, 4, 10, 5, tzinfo=KYIV_TZ)
    res1 = run_gpv_contour(
        tmp_path,
        cfg,
        slice_name="today",
        http_client=HttpClient(
            cfg.http,
            transport=UrlRouterTransport(
                {
                    cfg.sources.gpv_page: HttpResponse(200, valid_html, {}, cfg.sources.gpv_page),
                    cfg.sources.news_list: HttpResponse(404, "", {}, cfg.sources.news_list),
                }
            ),
            clock=FixedClock(t0),
            sleep_fn=lambda _: None,
        ),
        clock=FixedClock(t0),
        save_raw=True,
        quiet_noop=True,
    )
    assert res1.data_changed is True
    assert res1.unparsed_notice is None
    raw_dir = tmp_path / "operational" / "raw" / "2026-12-04"
    raw_count_after_1 = len(list(raw_dir.glob("*.html.gz")))
    assert raw_count_after_1 >= 1
    tel_path = tmp_path / "operational" / "telemetry" / "2026-12-04.jsonl"
    tel_lines_after_1 = len(tel_path.read_text(encoding="utf-8").splitlines())

    # Unchanged second run on same day skips raw, status rewrite, and telemetry.
    t1 = datetime(2026, 12, 4, 10, 35, tzinfo=KYIV_TZ)
    res2 = run_gpv_contour(
        tmp_path,
        cfg,
        slice_name="today",
        http_client=HttpClient(
            cfg.http,
            transport=UrlRouterTransport(
                {
                    cfg.sources.gpv_page: HttpResponse(200, valid_html, {}, cfg.sources.gpv_page),
                    cfg.sources.news_list: HttpResponse(404, "", {}, cfg.sources.news_list),
                }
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
    assert len(list(raw_dir.glob("*.html.gz"))) == raw_count_after_1
    status_gpv = read_json(tmp_path / "status" / "gpv-today.json")
    assert status_gpv is not None
    assert status_gpv["last_checked_at"] == "2026-12-04T10:05:00+02:00"
    assert len(tel_path.read_text(encoding="utf-8").splitlines()) == tel_lines_after_1

    # layout_changed error always writes status and telemetry.
    t2 = datetime(2026, 12, 4, 11, 5, tzinfo=KYIV_TZ)
    res3 = run_gpv_contour(
        tmp_path,
        cfg,
        slice_name="today",
        http_client=HttpClient(
            cfg.http,
            transport=UrlRouterTransport(
                {
                    cfg.sources.gpv_page: HttpResponse(
                        200, "<div>broken</div>", {}, cfg.sources.gpv_page
                    )
                }
            ),
            clock=FixedClock(t2),
            sleep_fn=lambda _: None,
        ),
        clock=FixedClock(t2),
        save_raw=True,
        quiet_noop=True,
    )
    assert res3.source_state == "layout_changed"
    st_err = read_json(tmp_path / "status" / "gpv-today.json")
    assert st_err is not None
    assert st_err["status"] == "error"
    assert len(tel_path.read_text(encoding="utf-8").splitlines()) == tel_lines_after_1 + 1


def test_gpv_news_url_cache_and_conditional_304(tmp_path: Path) -> None:
    cfg = load_config(ROOT / "config.yaml")
    gpv_html = """
    <div class="post">
      <p>Графік на 04.12.2026.</p>
      <p>Підчерга 1.1 – 10:00-12:00.</p>
    </div>
    """
    news_1_url = "https://hoe.com.ua/post/gpv-04-12-1"
    news_2_url = "https://hoe.com.ua/post/gpv-04-12-2"
    news_list_1 = """
    <article class="item">
      <div class="heading"><a href="/post/gpv-04-12-1">ГПВ на 04.12.2026</a></div>
      <div class="item-footer">04.12.2026</div>
    </article>
    """
    news_item_1 = """
    <div class="page-top"><span class="data-item">04.12.2026</span></div>
    <div class="page-heading"><h1>ГПВ на 04.12.2026</h1></div>
    <div class="post">
      <p>Графік на 04.12.2026.</p>
      <p>Підчерга 1.1 – 10:00-12:00.</p>
    </div>
    """
    news_list_2 = """
    <article class="item">
      <div class="heading"><a href="/post/gpv-04-12-2">ГПВ на 04.12.2026 (оновлено)</a></div>
      <div class="item-footer">04.12.2026</div>
    </article>
    <article class="item">
      <div class="heading"><a href="/post/gpv-04-12-1">ГПВ на 04.12.2026</a></div>
      <div class="item-footer">04.12.2026</div>
    </article>
    """
    news_item_2 = """
    <div class="page-top"><span class="data-item">04.12.2026</span></div>
    <div class="page-heading"><h1>ГПВ на 04.12.2026 (оновлено з 14:00)</h1></div>
    <div class="post">
      <p>Графік на 04.12.2026 (оновлено з 14:00).</p>
      <p>Підчерга 1.1 – 14:00-16:00.</p>
    </div>
    """

    # Run 1: fetches gpv_page, news_list, and news_item_1 (1 polite_pause).
    t0 = datetime(2026, 12, 4, 10, 5, tzinfo=KYIV_TZ)
    sleeps_1: list[float] = []
    tr1 = UrlRouterTransport(
        {
            cfg.sources.gpv_page: HttpResponse(
                200,
                gpv_html,
                {"etag": '"gpv-e1"', "last-modified": "Fri, 04 Dec 2026 08:00:00 GMT"},
                cfg.sources.gpv_page,
            ),
            cfg.sources.news_list: HttpResponse(
                200,
                news_list_1,
                {"etag": '"nl-e1"'},
                cfg.sources.news_list,
            ),
            news_1_url: HttpResponse(200, news_item_1, {}, news_1_url),
        }
    )
    res1 = run_gpv_contour(
        tmp_path,
        cfg,
        slice_name="today",
        http_client=HttpClient(
            cfg.http, transport=tr1, clock=FixedClock(t0), sleep_fn=sleeps_1.append
        ),
        clock=FixedClock(t0),
        save_raw=False,
        quiet_noop=True,
    )
    assert res1.data_changed is True
    assert len(sleeps_1) == 1
    assert [u for u, _ in tr1.calls] == [
        cfg.sources.gpv_page,
        cfg.sources.news_list,
        news_1_url,
    ]
    st1 = read_json(tmp_path / "status" / "gpv-today.json")
    assert st1 is not None
    assert st1["details"]["seen_news_urls"] == [news_1_url]

    # Run 2: same news_1_url -> skips news_item_1 (0 polite_pause calls, only 2 GETs).
    t1 = datetime(2026, 12, 4, 10, 35, tzinfo=KYIV_TZ)
    sleeps_2: list[float] = []
    tr2 = UrlRouterTransport(
        {
            cfg.sources.gpv_page: HttpResponse(
                200, gpv_html, {"etag": '"gpv-e1"'}, cfg.sources.gpv_page
            ),
            cfg.sources.news_list: HttpResponse(
                200, news_list_1, {"etag": '"nl-e1"'}, cfg.sources.news_list
            ),
        }
    )
    res2 = run_gpv_contour(
        tmp_path,
        cfg,
        slice_name="today",
        http_client=HttpClient(
            cfg.http, transport=tr2, clock=FixedClock(t1), sleep_fn=sleeps_2.append
        ),
        clock=FixedClock(t1),
        save_raw=False,
        quiet_noop=True,
    )
    assert res2.data_changed is False
    assert sleeps_2 == []
    assert [u for u, _ in tr2.calls] == [cfg.sources.gpv_page, cfg.sources.news_list]
    assert tr2.calls[0][1].get("If-None-Match") == '"gpv-e1"'
    assert tr2.calls[1][1].get("If-None-Match") == '"nl-e1"'

    # Run 3: both endpoints return 304 Not Modified -> preserves source_state='ok', no-op.
    t2 = datetime(2026, 12, 4, 11, 5, tzinfo=KYIV_TZ)
    tr3 = UrlRouterTransport(
        {
            cfg.sources.gpv_page: HttpResponse(304, "", {}, cfg.sources.gpv_page),
            cfg.sources.news_list: HttpResponse(304, "", {}, cfg.sources.news_list),
        }
    )
    res3 = run_gpv_contour(
        tmp_path,
        cfg,
        slice_name="today",
        http_client=HttpClient(
            cfg.http, transport=tr3, clock=FixedClock(t2), sleep_fn=lambda _: None
        ),
        clock=FixedClock(t2),
        save_raw=False,
        quiet_noop=True,
    )
    assert res3.source_state == "ok"
    assert res3.data_changed is False
    assert len(tr3.calls) == 2

    # Run 4: new news_2_url appears -> fetches ONLY news_2_url and merges seen_news_urls.
    t3 = datetime(2026, 12, 4, 14, 5, tzinfo=KYIV_TZ)
    sleeps_4: list[float] = []
    tr4 = UrlRouterTransport(
        {
            cfg.sources.gpv_page: HttpResponse(304, "", {}, cfg.sources.gpv_page),
            cfg.sources.news_list: HttpResponse(
                200, news_list_2, {"etag": '"nl-e2"'}, cfg.sources.news_list
            ),
            news_2_url: HttpResponse(200, news_item_2, {}, news_2_url),
        }
    )
    res4 = run_gpv_contour(
        tmp_path,
        cfg,
        slice_name="today",
        http_client=HttpClient(
            cfg.http, transport=tr4, clock=FixedClock(t3), sleep_fn=sleeps_4.append
        ),
        clock=FixedClock(t3),
        save_raw=False,
        quiet_noop=True,
    )
    assert res4.data_changed is True
    assert res4.revision == 2
    assert len(sleeps_4) == 1
    assert [u for u, _ in tr4.calls] == [
        cfg.sources.gpv_page,
        cfg.sources.news_list,
        news_2_url,
    ]
    st4 = read_json(tmp_path / "status" / "gpv-today.json")
    assert st4 is not None
    assert st4["details"]["seen_news_urls"] == [news_1_url, news_2_url]


def test_gpv_ignores_stale_d_minus_2_archive_block_without_attention(tmp_path: Path) -> None:
    cfg = load_config(ROOT / "config.yaml")
    # Reproduces 2026-12-03 hoe.com.ua page with D, D-1, D-2 (textual), and D-2 (explicit).
    gpv_html = """
    <div class="post">
      <p>За розпорядженням НЕК «Укренерго» 03.12.2026 р. Години відсутності електроенергії:</p>
      <p>Підчерга 1.1 – 08:00-12:00.</p>
      <hr />
      <p>За розпорядженням НЕК «Укренерго» 02.12.2026 р. Години відсутності електроенергії:</p>
      <p>Підчерга 1.1 – 11:00-15:00.</p>
      <hr />
      <p>Оновлено ГПВ на 1 грудня (оновлено з 23:45).</p>
      <p>Додаткові години відсутності електроенергії:<br/>
      Підчерга 2.2 - 00:00 - 02:00</p>
      <hr />
      <p>За розпорядженням НЕК «Укренерго» 01.12.2026 р. Години відсутності електроенергії:</p>
      <p>Підчерга 1.1 – 06:00-08:00.</p>
    </div>
    """
    t0 = datetime(2026, 12, 3, 1, 5, tzinfo=KYIV_TZ)
    res = run_gpv_contour(
        tmp_path,
        cfg,
        slice_name="today",
        http_client=HttpClient(
            cfg.http,
            transport=UrlRouterTransport(
                {
                    cfg.sources.gpv_page: HttpResponse(200, gpv_html, {}, cfg.sources.gpv_page),
                    cfg.sources.news_list: HttpResponse(404, "", {}, cfg.sources.news_list),
                }
            ),
            clock=FixedClock(t0),
            sleep_fn=lambda _: None,
        ),
        clock=FixedClock(t0),
        save_raw=False,
    )
    assert res.unparsed_notice is None
    assert res.revision == 1
    assert res.status == "initial"
    st = read_json(tmp_path / "status" / "gpv-today.json")
    assert st is not None
    assert st["status"] == "ok"


def _build_12_subqueue_html(header: str, *, overrides: Mapping[str, str] | None = None) -> str:
    defaults = {
        "1.1": "01:00-05:00; 12:00-17:00; 21:00-24:00",
        "1.2": "03:00-07:00; 11:00-16:00; 19:00-23:00",
        "2.1": "00:00-01:00; 10:00-15:00; 18:00-22:00",
        "2.2": "06:00-10:00; 14:00-18:00; 23:00-24:00",
        "3.1": "08:00-13:00; 16:00-21:00",
        "3.2": "08:00-11:00; 15:00-20:00",
        "4.1": "11:00-14:00; 17:00-22:00",
        "4.2": "07:00-12:00; 15:00-19:00",
        "5.1": "00:00-03:00; 12:00-15:00; 18:00-22:00",
        "5.2": "10:00-14:00; 17:00-22:00",
        "6.1": "05:00-10:00; 13:00-17:00; 22:00-24:00",
        "6.2": "06:00-11:00; 14:00-18:00; 22:00-24:00",
    }
    if overrides:
        defaults.update(overrides)
    lines = "<br/>".join(f"Підчерга {sq} – {defaults[sq]}." for sq in SUBQUEUE_IDS)
    return f"{header}<p>{lines}</p>"


def test_gpv_edited_news_same_url_rescues_broken_gpv_page(tmp_path: Path) -> None:
    cfg = load_config(ROOT / "config.yaml")
    news_url = "https://hoe.com.ua/post/prognoz-gpv-na-17-grudnja.html"
    title_0915 = "Прогноз ГПВ на 17 грудня (ОНОВЛЕНО, 09:15)"
    title_1230 = "Прогноз ГПВ на 17 грудня (ОНОВЛЕНО, 12:30)"

    base_seg = _build_12_subqueue_html(
        "<p>За розпорядженням НЕК «Укренерго» 17.12.2026 р. будуть застосовані ГПВ.</p>"
        "<p>Години відсутності електроенергії:</p>"
    )
    seg_0915 = _build_12_subqueue_html(
        "<p>За розпорядженням НЕК «Укренерго» оновлено графік погодинних відключень (ГПВ) "
        "на 17.12.2026 р. (оновлено з 09:15).</p>"
        "<p>Додаткові години відсутності електроенергії:&nbsp;</p>",
        overrides={"6.1": "07:00-10:00; 13:00-17:00; 22:00-24:00"},
    )
    seg_1230 = _build_12_subqueue_html(
        "<p>За розпорядженням НЕК «Укренерго» оновлено графік погодинних відключень (ГПВ) "
        "на 17.12.2026 р. (оновлено з 12:30).</p>"
        "<p>Додаткові години відсутності електроенергії:&nbsp;</p>",
        overrides={
            "1.2": "06:00-08:00; 11:00-17:00; 19:00-23:00",
            "6.1": "07:00-10:00; 13:00-16:00; 22:00-24:00",
        },
    )
    broken_1230_stub = (
        "<p>За розпорядженням НЕК «Укренерго» оновлено графік погодинних відключень (ГПВ) "
        "на 17.12.2026 р. (оновлено з 12:30).</p>"
        "<p>Додаткові години відсутності електроенергії:&nbsp;</p>"
        "<p>&nbsp;</p>"
    )

    gpv_html_r1 = f'<div class="post">{seg_0915}<hr/>{base_seg}</div>'
    news_list_r1 = f"""
    <article class="item">
      <div class="heading"><a href="/post/prognoz-gpv-na-17-grudnja.html">{title_0915}</a></div>
      <div class="item-footer">16 Гру 2026</div>
    </article>
    """
    news_item_r1 = (
        '<div class="page-top"><span class="data-item">16 Гру 2026</span></div>'
        f'<div class="page-heading"><h1>{title_0915}</h1></div>'
        f'<div class="post">{seg_0915}<hr/>{base_seg}</div>'
    )

    # Run 1 (09:20): base + 09:15 in both sources -> clean dedup (revision 2).
    t1 = datetime(2026, 12, 17, 9, 20, tzinfo=KYIV_TZ)
    tr1 = UrlRouterTransport(
        {
            cfg.sources.gpv_page: HttpResponse(
                200, gpv_html_r1, {"etag": '"gpv-1"'}, cfg.sources.gpv_page
            ),
            cfg.sources.news_list: HttpResponse(
                200, news_list_r1, {"etag": '"nl-1"'}, cfg.sources.news_list
            ),
            news_url: HttpResponse(200, news_item_r1, {}, news_url),
        }
    )
    res1 = run_gpv_contour(
        tmp_path,
        cfg,
        slice_name="today",
        http_client=HttpClient(
            cfg.http, transport=tr1, clock=FixedClock(t1), sleep_fn=lambda _: None
        ),
        clock=FixedClock(t1),
        save_raw=False,
        quiet_noop=True,
    )
    assert res1.revision == 2
    assert res1.status == "updated"
    assert res1.unparsed_notice is None
    st1 = read_json(tmp_path / "status" / "gpv-today.json")
    assert st1 is not None
    assert st1["details"]["seen_news_urls"] == [news_url]
    assert st1["details"]["seen_news_titles"] == {news_url: title_0915}

    # Run 2 (12:35): gpv_page has broken empty 12:30 stub, while same news URL has full 12:30!
    gpv_html_r2 = f'<div class="post">{broken_1230_stub}<hr/>{seg_0915}<hr/>{base_seg}</div>'
    news_list_r2 = f"""
    <article class="item">
      <div class="heading"><a href="/post/prognoz-gpv-na-17-grudnja.html">{title_1230}</a></div>
      <div class="item-footer">16 Гру 2026</div>
    </article>
    """
    news_item_r2 = (
        '<div class="page-top"><span class="data-item">16 Гру 2026</span></div>'
        f'<div class="page-heading"><h1>{title_1230}</h1></div>'
        f'<div class="post">{seg_1230}<hr/>{seg_0915}<hr/>{base_seg}</div>'
    )
    t2 = datetime(2026, 12, 17, 12, 35, tzinfo=KYIV_TZ)
    tr2 = UrlRouterTransport(
        {
            cfg.sources.gpv_page: HttpResponse(
                200, gpv_html_r2, {"etag": '"gpv-2"'}, cfg.sources.gpv_page
            ),
            cfg.sources.news_list: HttpResponse(
                200, news_list_r2, {"etag": '"nl-2"'}, cfg.sources.news_list
            ),
            news_url: HttpResponse(200, news_item_r2, {}, news_url),
        }
    )
    res2 = run_gpv_contour(
        tmp_path,
        cfg,
        slice_name="today",
        http_client=HttpClient(
            cfg.http, transport=tr2, clock=FixedClock(t2), sleep_fn=lambda _: None
        ),
        clock=FixedClock(t2),
        save_raw=True,
        quiet_noop=True,
    )
    assert news_url in [u for u, _ in tr2.calls]
    assert res2.data_changed is True
    assert res2.revision == 3
    assert res2.unparsed_notice is None

    today_doc = read_json(tmp_path / "gpv" / "today.json")
    assert today_doc is not None
    _validate("gpv-slice.schema.json", today_doc)
    # 1.2 keeps cemented morning 03:00-07:00 (< 12:30) and extends 11:00-16:00 -> 11:00-17:00.
    assert today_doc["subqueues"]["1.2"]["intervals"] == [
        {"from": "03:00", "to": "07:00"},
        {"from": "11:00", "to": "17:00"},
        {"from": "19:00", "to": "23:00"},
    ]
    # 6.1 keeps cemented 05:00-10:00 (pre-09:15) and shortens 13:00-17:00 -> 13:00-16:00.
    assert today_doc["subqueues"]["6.1"]["intervals"] == [
        {"from": "05:00", "to": "10:00"},
        {"from": "13:00", "to": "16:00"},
        {"from": "22:00", "to": "24:00"},
    ]
    st2 = read_json(tmp_path / "status" / "gpv-today.json")
    assert st2 is not None
    assert st2["status"] == "ok"
    assert st2["details"]["seen_news_titles"] == {news_url: title_1230}

    # Run 3 (13:05): gpv_page still broken with same etag + same 12:30 news -> quiet no-op.
    t3 = datetime(2026, 12, 17, 13, 5, tzinfo=KYIV_TZ)
    tr3 = UrlRouterTransport(
        {
            cfg.sources.gpv_page: HttpResponse(
                200, gpv_html_r2, {"etag": '"gpv-2"'}, cfg.sources.gpv_page
            ),
            cfg.sources.news_list: HttpResponse(
                200, news_list_r2, {"etag": '"nl-2"'}, cfg.sources.news_list
            ),
            news_url: HttpResponse(200, news_item_r2, {}, news_url),
        }
    )
    res3 = run_gpv_contour(
        tmp_path,
        cfg,
        slice_name="today",
        http_client=HttpClient(
            cfg.http, transport=tr3, clock=FixedClock(t3), sleep_fn=lambda _: None
        ),
        clock=FixedClock(t3),
        save_raw=True,
        quiet_noop=True,
    )
    assert res3.data_changed is False
    assert res3.unparsed_notice is None
    assert res3.raw_files == ()
    st3 = read_json(tmp_path / "status" / "gpv-today.json")
    assert st3 is not None
    assert st3["last_checked_at"] == "2026-12-17T12:35:00+02:00"


def test_gpv_unrescued_broken_block_still_raises_attention(tmp_path: Path) -> None:
    cfg = load_config(ROOT / "config.yaml")
    broken_gpv_html = """
    <div class="post">
      <p>Оновлено графік (ГПВ) на 17.12.2026 р. (оновлено з 12:30).</p>
      <p>Додаткові години відсутності електроенергії:&nbsp;</p>
      <p>&nbsp;</p>
      <hr/>
      <p>За розпорядженням НЕК «Укренерго» 17.12.2026 р. Години відсутності електроенергії:</p>
      <p>Підчерга 1.1 – 12:00-17:00.</p>
    </div>
    """
    t0 = datetime(2026, 12, 17, 12, 35, tzinfo=KYIV_TZ)
    res = run_gpv_contour(
        tmp_path,
        cfg,
        slice_name="today",
        http_client=HttpClient(
            cfg.http,
            transport=UrlRouterTransport(
                {
                    cfg.sources.gpv_page: HttpResponse(
                        200, broken_gpv_html, {}, cfg.sources.gpv_page
                    ),
                    cfg.sources.news_list: HttpResponse(404, "", {}, cfg.sources.news_list),
                }
            ),
            clock=FixedClock(t0),
            sleep_fn=lambda _: None,
        ),
        clock=FixedClock(t0),
        save_raw=False,
    )
    assert res.unparsed_notice is not None
    st = read_json(tmp_path / "status" / "gpv-today.json")
    assert st is not None
    assert st["status"] == "attention"

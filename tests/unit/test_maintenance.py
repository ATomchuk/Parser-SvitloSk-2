"""End-to-end unit tests for hoe.com.ua technical/technological maintenance handling."""

from __future__ import annotations

import json
from collections.abc import Mapping, Sequence
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

from src.core.clock import KYIV_TZ, FixedClock
from src.core.community import CommunityIndex
from src.core.config import HttpConfig, load_config
from src.core.eventlist import run_outages_contour
from src.core.gpv.engine import run_gpv_contour
from src.core.http import (
    HttpClient,
    HttpResponse,
    classify_eventlist_html,
    detect_maintenance_reason,
    extract_maintenance_message,
)
from src.core.normalize import AddressNormalizer
from src.core.panel import render_panel_html
from src.core.status import ContourName, update_contour_status
from src.core.watchdog import (
    evaluate_all_contours,
    evaluate_contour_health,
    render_watchdog_markdown,
    sync_github_issues,
)
from src.runners.run_subqueues_sync import execute_subqueues_sync

ROOT = Path(__file__).resolve().parent.parent.parent

HOE_MAINTENANCE_HTML = """<!doctype html>
<html lang="uk">
<head><meta charset="utf-8"><title>АТ «Хмельницькобленерго»</title></head>
<body>
  <main class="card">
    <h1>ШАНОВНІ КОРИСТУВАЧІ!</h1>
    <p><strong>10 грудня 2026 року з 09:00 до 11:00</strong> на сайті АТ «Хмельницькобленерго»
    проводитимуться технологічні роботи. У цей час доступ до сервісів може бути тимчасово
    обмежений.</p>
    <p>Ми оновлюємо інфраструктуру, щоб сайт працював ще стабільніше та швидше.
    Дякуємо за розуміння та зачекайте, будь ласка, до завершення робіт.</p>
  </main>
</body>
</html>"""


class _QueueTransport:
    def __init__(self, responses: Sequence[HttpResponse]) -> None:
        self._responses = list(responses)
        self.calls: list[tuple[str, str]] = []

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
        del headers, data, params, timeout
        self.calls.append((method, url))
        return self._responses.pop(0)


class _FakeGitHubClient:
    def __init__(self) -> None:
        self.issues: dict[int, dict[str, Any]] = {}
        self.comments: dict[int, list[str]] = {}
        self._next = 1

    def list_open_issues(self, *, label: str) -> list[dict[str, Any]]:
        return [
            dict(issue)
            for issue in self.issues.values()
            if issue["state"] == "open" and label in issue["labels"]
        ]

    def create_issue(self, *, title: str, body: str, labels: Sequence[str]) -> int:
        num = self._next
        self._next += 1
        self.issues[num] = {
            "number": num,
            "title": title,
            "body": body,
            "labels": list(labels),
            "state": "open",
        }
        return num

    def update_issue(self, issue_number: int, *, title: str, body: str) -> None:
        self.issues[issue_number]["title"] = title
        self.issues[issue_number]["body"] = body

    def close_issue(self, issue_number: int, *, comment: str) -> None:
        self.comments.setdefault(issue_number, []).append(comment)
        self.issues[issue_number]["state"] = "closed"


def _http_cfg() -> HttpConfig:
    return HttpConfig(
        user_agent="Parser-SvitloSk2-Test/1.0",
        timeout_seconds=10,
        retries=3,
        backoff_factor=0.5,
        request_delay_ms=(0, 0),
        max_pages=5,
    )


def test_http_detects_hoe_maintenance_stub_without_retries_or_false_positives() -> None:
    sleeps: list[float] = []
    transport = _QueueTransport(
        [
            HttpResponse(
                status_code=200,
                text=HOE_MAINTENANCE_HTML,
                headers={"content-type": "text/html; charset=utf-8"},
                url="https://hoe.com.ua/page/pogodinni-vidkljuchennja",
            )
        ]
    )
    client = HttpClient(_http_cfg(), transport=transport, sleep_fn=sleeps.append)
    res = client.get("https://hoe.com.ua/page/pogodinni-vidkljuchennja")

    assert res.state == "maintenance"
    assert res.attempts == 1
    assert sleeps == []
    assert res.maintenance_reason == "maintenance_marker:технологічні роботи"
    assert res.maintenance_message is not None
    assert "технологічні роботи" in res.maintenance_message

    # Normal page mentioning "технологічні роботи" inside div.post must NOT trigger maintenance.
    normal_news = '<div class="post"><p>Планові технологічні роботи в мережі.</p></div>'
    assert detect_maintenance_reason(200, normal_news, {}) is None

    # 503 with maintenance text triggers maintenance immediately.
    assert detect_maintenance_reason(503, "<p>Сайт тимчасово недоступний</p>", {}) is not None
    # Plain transient 503 without Retry-After/markers stays retryable http_error.
    assert detect_maintenance_reason(503, "503 Service Unavailable", {}) is None

    # classify_eventlist_html also recognizes maintenance HTML directly.
    cfg = load_config(ROOT / "config.yaml")
    assert classify_eventlist_html(HOE_MAINTENANCE_HTML, cfg.selectors.eventlist) == "maintenance"
    msg = extract_maintenance_message(HOE_MAINTENANCE_HTML, max_length=60)
    assert msg is not None and len(msg) <= 60 and msg.endswith("…")


def test_eventlist_post_405_confirms_maintenance_via_get_probe(tmp_path: Path) -> None:
    cfg = load_config(ROOT / "config.yaml")
    now = datetime(2026, 12, 10, 9, 2, tzinfo=KYIV_TZ)
    transport = _QueueTransport(
        [
            HttpResponse(
                status_code=405,
                text="<html><head><title>405 Not Allowed</title></head></html>",
                headers={},
                url=cfg.sources.eventlist_endpoint,
            ),
            HttpResponse(
                status_code=200,
                text=HOE_MAINTENANCE_HTML,
                headers={},
                url=cfg.sources.shutdown_page,
            ),
        ]
    )
    client = HttpClient(_http_cfg(), transport=transport, sleep_fn=lambda _: None)
    community = CommunityIndex.from_file(ROOT / "data" / "reference" / "community-profile.json")
    normalizer = AddressNormalizer.from_files(
        community_index=community,
        rules_path=ROOT / "data" / "reference" / "address-rules.json",
        exclusions_path=ROOT / "data" / "reference" / "exclusions.json",
    )

    result = run_outages_contour(
        tmp_path,
        cfg,
        kind="emergency",
        community_index=community,
        normalizer=normalizer,
        http_client=client,
        clock=FixedClock(now),
    )

    assert result.source_state == "maintenance"
    assert transport.calls == [
        ("POST", cfg.sources.eventlist_endpoint),
        ("GET", cfg.sources.shutdown_page),
    ]
    st = json.loads((tmp_path / "status" / "emergency.json").read_text(encoding="utf-8"))
    assert st["status"] == "degraded"
    assert st["source_state"] == "maintenance"
    assert st["details"]["maintenance_since"] == "2026-12-10T09:02:00+02:00"
    assert "технологічні роботи" in st["details"]["maintenance_message"]


def test_gpv_maintenance_preserves_details_and_saves_single_diagnostic_raw(tmp_path: Path) -> None:
    cfg = load_config(ROOT / "config.yaml")
    t0 = datetime(2026, 12, 10, 8, 35, tzinfo=KYIV_TZ)
    t1 = datetime(2026, 12, 10, 9, 5, tzinfo=KYIV_TZ)
    t2 = datetime(2026, 12, 10, 9, 35, tzinfo=KYIV_TZ)

    update_contour_status(
        tmp_path,
        "gpv-today",
        schema_version="1.0",
        status="ok",
        source_state="ok",
        checked_at=t0,
        details={
            "target_date": "2026-12-10",
            "revision": 1,
            "slice_status": "initial",
            "seen_news_urls": ["https://hoe.com.ua/post/prognoz-gpv-na-10-grudnja.html"],
            "gpv_etag": '"etag-1"',
        },
    )

    transport = _QueueTransport(
        [
            HttpResponse(
                status_code=200,
                text=HOE_MAINTENANCE_HTML,
                headers={},
                url=cfg.sources.gpv_page,
            ),
            HttpResponse(
                status_code=200,
                text=HOE_MAINTENANCE_HTML,
                headers={},
                url=cfg.sources.gpv_page,
            ),
        ]
    )
    client = HttpClient(_http_cfg(), transport=transport, sleep_fn=lambda _: None)

    res1 = run_gpv_contour(
        tmp_path,
        cfg,
        slice_name="today",
        http_client=client,
        clock=FixedClock(t1),
        save_raw=True,
    )
    assert res1.source_state == "maintenance"
    assert len(res1.raw_files) == 1

    res2 = run_gpv_contour(
        tmp_path,
        cfg,
        slice_name="today",
        http_client=client,
        clock=FixedClock(t2),
        save_raw=True,
    )
    assert res2.source_state == "maintenance"
    assert res2.raw_files == ()

    st = json.loads((tmp_path / "status" / "gpv-today.json").read_text(encoding="utf-8"))
    assert st["status"] == "degraded"
    assert st["source_state"] == "maintenance"
    assert st["details"]["maintenance_since"] == "2026-12-10T09:05:00+02:00"
    assert st["details"]["gpv_etag"] == '"etag-1"'
    assert st["details"]["seen_news_urls"] == [
        "https://hoe.com.ua/post/prognoz-gpv-na-10-grudnja.html"
    ]


def test_subqueues_sync_maintenance_returns_soft_exit_11(tmp_path: Path) -> None:
    cfg = load_config(ROOT / "config.yaml")
    now = datetime(2026, 12, 10, 14, 48, tzinfo=KYIV_TZ)
    transport = _QueueTransport(
        [
            HttpResponse(
                status_code=200,
                text=HOE_MAINTENANCE_HTML,
                headers={},
                url=cfg.sources.gpv_page,
            )
        ]
    )
    client = HttpClient(_http_cfg(), transport=transport, sleep_fn=lambda _: None)

    outcome = execute_subqueues_sync(
        ROOT / "config.yaml",
        tmp_path,
        reference_dir=ROOT / "data" / "reference",
        clock=FixedClock(now),
        http_client=client,
    )

    assert outcome.exit_code == 11
    assert outcome.status == "degraded"
    assert outcome.source_state == "maintenance"
    st = json.loads((tmp_path / "status" / "subqueues-sync.json").read_text(encoding="utf-8"))
    assert st["status"] == "degraded"
    assert st["source_state"] == "maintenance"
    assert "maintenance_since" in st["details"]


def test_watchdog_maintenance_grace_aggregated_issue_and_recovery(tmp_path: Path) -> None:
    cfg = load_config(ROOT / "config.yaml")
    start = datetime(2026, 12, 10, 9, 5, tzinfo=KYIV_TZ)

    # Seed healthy baseline for all contours.
    all_contours: tuple[ContourName, ...] = (
        "rollover",
        "stats",
        "subqueues-sync",
        "emergency",
        "planned",
        "gpv-today",
        "gpv-tomorrow",
    )
    for contour in all_contours:
        update_contour_status(
            tmp_path,
            contour,
            schema_version="1.0",
            status="ok",
            source_state="ok" if contour not in {"rollover", "stats"} else None,
            checked_at=start,
            last_rollover_date=start.date() if contour == "rollover" else None,
        )

    # Move gpv-today & emergency into maintenance at 09:05.
    maint_contours: tuple[ContourName, ...] = ("gpv-today", "emergency")
    for contour in maint_contours:
        update_contour_status(
            tmp_path,
            contour,
            schema_version="1.0",
            status="degraded",
            source_state="maintenance",
            checked_at=start,
            error="Remote source under maintenance",
            details={"maintenance_message": "Технологічні роботи з 09:00 до 11:00"},
        )

    gh = _FakeGitHubClient()

    # 60 minutes in (< 120m threshold): no issue opened, markdown shows MAINT.
    t_60m = start + timedelta(minutes=60)
    rep_60 = evaluate_all_contours(tmp_path, cfg, clock=FixedClock(t_60m))
    assert all(r.healthy for r in rep_60)
    md = render_watchdog_markdown(rep_60, checked_at=t_60m)
    assert "| MAINT |" in md
    actions_60 = sync_github_issues(rep_60, gh, checked_at=t_60m)
    assert all(a.action == "noop" for a in actions_60)
    assert gh.issues == {}

    # 125 minutes in (>= 120m threshold): single aggregated Issue opened (not 2 per-contour Issues).
    t_125m = start + timedelta(minutes=125)
    rep_125 = evaluate_all_contours(tmp_path, cfg, clock=FixedClock(t_125m))
    gpv_rep = evaluate_contour_health(tmp_path, "gpv-today", cfg, now=t_125m)
    assert gpv_rep.healthy is False
    assert gpv_rep.reason == "source_maintenance:125m"

    actions_125 = sync_github_issues(rep_125, gh, checked_at=t_125m)
    assert len(gh.issues) == 1
    issue = gh.issues[1]
    assert issue["title"].startswith("[source] hoe.com.ua: технічні роботи")
    assert "gpv-today" in issue["title"] and "emergency" in issue["title"]
    assert "source-maintenance" in issue["labels"]
    assert "Технологічні роботи з 09:00 до 11:00" in issue["body"]
    assert any(a.contour == "source-maintenance" and a.action == "opened" for a in actions_125)

    # Recovery: contours return to ok -> aggregated Issue is automatically closed.
    t_ok = start + timedelta(minutes=150)
    for contour in maint_contours:
        update_contour_status(
            tmp_path,
            contour,
            schema_version="1.0",
            status="ok",
            source_state="ok",
            checked_at=t_ok,
        )
    rep_ok = evaluate_all_contours(tmp_path, cfg, clock=FixedClock(t_ok))
    actions_ok = sync_github_issues(rep_ok, gh, checked_at=t_ok)
    assert gh.issues[1]["state"] == "closed"
    assert any(a.contour == "source-maintenance" and a.action == "closed" for a in actions_ok)


def test_panel_renders_maintenance_banner_and_neutral_badge(tmp_path: Path) -> None:
    now = datetime(2026, 12, 10, 9, 35, tzinfo=KYIV_TZ)
    update_contour_status(
        tmp_path,
        "gpv-today",
        schema_version="1.0",
        status="ok",
        source_state="ok",
        checked_at=datetime(2026, 12, 10, 8, 35, tzinfo=KYIV_TZ),
    )
    update_contour_status(
        tmp_path,
        "gpv-today",
        schema_version="1.0",
        status="degraded",
        source_state="maintenance",
        checked_at=now,
        error="Remote source under maintenance",
        details={"maintenance_message": "10 грудня з 09:00 до 11:00 технологічні роботи"},
    )

    html = render_panel_html(tmp_path, generated_at=now)
    assert "banner-maint" in html
    assert "Технічні роботи на сайті АТ «Хмельницькобленерго» (hoe.com.ua)" in html
    assert "10 грудня з 09:00 до 11:00 технологічні роботи" in html
    assert "Техроботи джерела" in html
    assert "badge-maint" in html

    # If a fresher HTTP contour (e.g. emergency at 11:32) is already OK, suppress stale banner.
    update_contour_status(
        tmp_path,
        "emergency",
        schema_version="1.0",
        status="ok",
        source_state="ok",
        checked_at=datetime(2026, 12, 10, 11, 32, tzinfo=KYIV_TZ),
    )
    recovered_html = render_panel_html(
        tmp_path,
        generated_at=datetime(2026, 12, 10, 11, 35, tzinfo=KYIV_TZ),
    )
    assert '<aside class="banner-maint"' not in recovered_html


def test_http_detects_png_image_maintenance_stub_and_skips_image_assets(tmp_path: Path) -> None:
    png_bytes = b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDRfake-maintenance-banner"
    png_text = png_bytes.decode("latin1")
    cfg = load_config(ROOT / "config.yaml")

    assert (
        detect_maintenance_reason(
            200,
            png_text,
            {"content-type": "image/png"},
            content=png_bytes,
            url=cfg.sources.gpv_page,
        )
        == "maintenance_image_stub"
    )
    # Real image asset URLs must NOT be misclassified as maintenance stubs.
    assert (
        detect_maintenance_reason(
            200,
            png_text,
            {"content-type": "image/png"},
            content=png_bytes,
            url="https://hoe.com.ua/assets/banner.png",
        )
        is None
    )
    assert extract_maintenance_message(png_text) is None

    # End-to-end: GPV contour + Emergency (POST 405 -> GET PNG stub) classify as maintenance.
    transport = _QueueTransport(
        [
            HttpResponse(
                status_code=200,
                text=png_text,
                headers={"content-type": "image/png"},
                url=cfg.sources.gpv_page,
                content=png_bytes,
            ),
            HttpResponse(
                status_code=405,
                text="<html><head><title>405 Not Allowed</title></head></html>",
                headers={},
                url=cfg.sources.eventlist_endpoint,
            ),
            HttpResponse(
                status_code=200,
                text=png_text,
                headers={"content-type": "image/png"},
                url=cfg.sources.shutdown_page,
                content=png_bytes,
            ),
        ]
    )
    client = HttpClient(_http_cfg(), transport=transport, sleep_fn=lambda _: None)
    now = datetime(2026, 12, 13, 19, 35, tzinfo=KYIV_TZ)

    gpv_res = run_gpv_contour(
        tmp_path,
        cfg,
        slice_name="today",
        http_client=client,
        clock=FixedClock(now),
    )
    assert gpv_res.source_state == "maintenance"
    gpv_st = json.loads((tmp_path / "status" / "gpv-today.json").read_text(encoding="utf-8"))
    assert gpv_st["status"] == "degraded"
    assert gpv_st["source_state"] == "maintenance"
    assert "зображення-заглушка" in gpv_st["details"]["maintenance_message"]

    community = CommunityIndex.from_file(ROOT / "data" / "reference" / "community-profile.json")
    normalizer = AddressNormalizer.from_files(
        community_index=community,
        rules_path=ROOT / "data" / "reference" / "address-rules.json",
        exclusions_path=ROOT / "data" / "reference" / "exclusions.json",
    )
    em_res = run_outages_contour(
        tmp_path,
        cfg,
        kind="emergency",
        community_index=community,
        normalizer=normalizer,
        http_client=client,
        clock=FixedClock(now),
    )
    assert em_res.source_state == "maintenance"
    em_st = json.loads((tmp_path / "status" / "emergency.json").read_text(encoding="utf-8"))
    assert em_st["status"] == "degraded"
    assert em_st["source_state"] == "maintenance"
    assert "зображення-заглушка" in em_st["details"]["maintenance_message"]

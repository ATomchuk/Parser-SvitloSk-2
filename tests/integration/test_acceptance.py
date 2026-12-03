"""End-to-end acceptance tests for all core system invariants and CI contracts."""

from __future__ import annotations

import json
import shutil
import sys
from collections.abc import Mapping, Sequence
from datetime import datetime
from pathlib import Path
from typing import Any

import pytest
from jsonschema import Draft202012Validator, FormatChecker

from src.core.clock import KYIV_TZ, FixedClock
from src.core.community import CommunityIndex
from src.core.config import load_config
from src.core.eventlist import run_outages_contour
from src.core.gpv import SUBQUEUE_IDS
from src.core.gpv.engine import run_gpv_contour
from src.core.http import HttpClient, HttpResponse
from src.core.manifest import canonical_sha256
from src.core.normalize import AddressNormalizer
from src.core.panel import build_pages_site
from src.core.rollover import run_rollover
from src.core.status import update_contour_status
from src.core.storage import atomic_write_json, read_json
from src.core.watchdog import evaluate_all_contours, sync_github_issues
from tools import check_links, quality_metrics, replay_day, term_lint, term_render, validate_schemas

ROOT = Path(__file__).resolve().parent.parent.parent


class _RouteTransport:
    """Deterministic in-memory HTTP transport keyed by URL with fallback response."""

    def __init__(
        self,
        routes: Mapping[str, HttpResponse],
        *,
        default: HttpResponse | None = None,
    ) -> None:
        self._routes = dict(routes)
        self._default = default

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
        if url in self._routes:
            return self._routes[url]
        if self._default is not None:
            return self._default
        raise KeyError(f"Unmocked URL: {url}")


class _FakeGitHubIssues:
    """In-memory GitHub Issues client for acceptance testing."""

    def __init__(self) -> None:
        self.next_number = 100
        self.issues: dict[int, dict[str, Any]] = {}

    def list_open_issues(self, *, label: str) -> list[dict[str, Any]]:
        return [
            dict(issue)
            for issue in self.issues.values()
            if issue["state"] == "open" and label in issue["labels"]
        ]

    def create_issue(self, *, title: str, body: str, labels: Sequence[str]) -> int:
        num = self.next_number
        self.next_number += 1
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
        self.issues[issue_number]["state"] = "closed"
        self.issues[issue_number]["close_comment"] = comment


def _validate_schema(schema_filename: str, payload: Any) -> None:
    schema = json.loads((ROOT / "schemas" / schema_filename).read_text(encoding="utf-8"))
    Draft202012Validator(schema, format_checker=FormatChecker()).validate(payload)


def _outage_deps() -> tuple[Any, CommunityIndex, AddressNormalizer]:
    cfg = load_config(ROOT / "config.yaml")
    idx = CommunityIndex.from_file(ROOT / "data" / "reference" / "community-profile.json")
    norm = AddressNormalizer.from_files(
        community_index=idx,
        rules_path=ROOT / "data" / "reference" / "address-rules.json",
        exclusions_path=ROOT / "data" / "reference" / "exclusions.json",
    )
    return cfg, idx, norm


def _seed_healthy_status(data_dir: Path, ref_now: datetime) -> None:
    update_contour_status(
        data_dir,
        "rollover",
        schema_version="1.0",
        status="ok",
        source_state=None,
        checked_at=ref_now.replace(hour=0, minute=6),
        last_rollover_date=ref_now.date(),
        archived=[],
        advanced=[],
    )
    update_contour_status(
        data_dir,
        "stats",
        schema_version="1.0",
        status="ok",
        source_state=None,
        checked_at=ref_now.replace(hour=0, minute=6),
    )
    update_contour_status(
        data_dir,
        "subqueues-sync",
        schema_version="1.0",
        status="ok",
        source_state="ok",
        checked_at=ref_now,
    )
    for contour in ("emergency", "planned", "gpv-today", "gpv-tomorrow"):
        update_contour_status(
            data_dir,
            contour,
            schema_version="1.0",
            status="ok",
            source_state="ok",
            checked_at=ref_now,
        )


def test_acceptance_01_docs_schemas_and_links_valid(monkeypatch: pytest.MonkeyPatch) -> None:
    """Criterion 1: zero schema/reference contradictions and zero broken Markdown links."""
    monkeypatch.setattr(sys, "argv", ["validate_schemas.py"])
    assert validate_schemas.main() == 0

    monkeypatch.setattr(sys, "argv", ["check_links.py"])
    assert check_links.main() == 0


def test_acceptance_02_neighboring_communities_100pct_filtered(tmp_path: Path) -> None:
    """Criterion 2: 100% rejection of neighboring-community settlements on real + synthetic rows."""
    cfg, idx, norm = _outage_deps()
    planned_html = (
        ROOT / "tests" / "fixtures" / "raw" / "eventlist_planned_rem12_current" / "response.html"
    ).read_text(encoding="utf-8")
    synthetic_html = """
    <div class="table-responsive">
      <table><tbody>
        <tr class="street-row">
          <td>Планові роботи</td>
          <td>м. Красилів</td>
          <td>29.11.2026 08:00</td>
          <td><span>29.11.2026 09:00</span><span>29.11.2026 17:00</span></td>
          <td>
            <div class="street-item">
              <div class="street-name">вул. Центральна</div>
              <div class="street-houses">1, 2</div>
            </div>
          </td>
        </tr>
        <tr class="street-row">
          <td>Планові роботи</td>
          <td>смт. Антоніни, м. Старокостянтинів</td>
          <td>29.11.2026 08:00</td>
          <td><span>29.11.2026 09:00</span><span>29.11.2026 17:00</span></td>
          <td>
            <div class="street-item">
              <div class="street-name">вул. Миру</div>
              <div class="street-houses">10</div>
            </div>
          </td>
        </tr>
      </tbody></table>
    </div>
    """
    clock = FixedClock(datetime(2026, 11, 29, 12, 0, tzinfo=KYIV_TZ))
    for sub, html in (("real", planned_html), ("synthetic", synthetic_html)):
        sub_dir = tmp_path / sub
        client = HttpClient(
            cfg.http,
            transport=_RouteTransport(
                {
                    cfg.sources.eventlist_endpoint: HttpResponse(
                        200, html, {}, cfg.sources.eventlist_endpoint
                    )
                }
            ),
            clock=clock,
            sleep_fn=lambda _: None,
        )
        run_outages_contour(
            sub_dir,
            cfg,
            kind="planned",
            community_index=idx,
            normalizer=norm,
            http_client=client,
            clock=clock,
        )
        for slice_name in ("today.json", "tomorrow.json", "upcoming.json"):
            payload = read_json(sub_dir / "planned" / slice_name)
            assert isinstance(payload, dict)
            _validate_schema("address-slice.schema.json", payload)
            for event in payload["events"]:
                assert event["territory"]["community_id"] == cfg.community.community_id
                assert "Красилів" not in event["territory"]["settlement"]
                assert "Антоніни" not in event["territory"]["settlement"]


def test_acceptance_03_gpv_parsed_with_48_slots_and_replay_cli(tmp_path: Path) -> None:
    """Criterion 3: live GPV fixture + raw replay reconstruct 12x48 schema-valid schedules."""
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
    clock = FixedClock(datetime(2026, 11, 29, 9, 0, tzinfo=KYIV_TZ))
    run_gpv_contour(
        tmp_path,
        cfg,
        slice_name="today",
        http_client=HttpClient(
            cfg.http, transport=_RouteTransport(routes), clock=clock, sleep_fn=lambda _: None
        ),
        clock=clock,
    )

    live_today = read_json(tmp_path / "gpv" / "today.json")
    assert isinstance(live_today, dict)
    _validate_schema("gpv-slice.schema.json", live_today)
    assert set(live_today["subqueues"]) == set(SUBQUEUE_IDS)
    for sq in SUBQUEUE_IDS:
        assert len(live_today["subqueues"][sq]["grid_48"]) == 48

    replayed_out = tmp_path / "replayed.json"
    exit_code = replay_day.main(
        [
            "--config",
            str(ROOT / "config.yaml"),
            "--raw-dir",
            str(tmp_path / "operational" / "raw" / "2026-11-29"),
            "--date",
            "2026-11-29",
            "--slice",
            "today",
            "--output",
            str(replayed_out),
        ]
    )
    assert exit_code == 0
    replayed_payload = read_json(replayed_out)
    assert isinstance(replayed_payload, dict)
    _validate_schema("gpv-slice.schema.json", replayed_payload)
    assert replayed_payload["subqueues"] == live_today["subqueues"]
    assert replayed_payload["revision"] == live_today["revision"]


def test_acceptance_04_site_failure_preserves_live_data(tmp_path: Path) -> None:
    """Criterion 4: HTTP 403/503 or layout change preserves live slices and sets status=error."""
    cfg, idx, norm = _outage_deps()
    planned_html = (
        ROOT / "tests" / "fixtures" / "raw" / "eventlist_planned_rem12_current" / "response.html"
    ).read_text(encoding="utf-8")
    gpv_html = (ROOT / "tests" / "fixtures" / "raw" / "gpv_page" / "response.html").read_text(
        encoding="utf-8"
    )
    news_list_html = (
        ROOT / "tests" / "fixtures" / "raw" / "news_list" / "response.html"
    ).read_text(encoding="utf-8")
    news_item_html = (
        ROOT / "tests" / "fixtures" / "raw" / "news_gpv_item" / "response.html"
    ).read_text(encoding="utf-8")

    t0 = FixedClock(datetime(2026, 11, 29, 10, 0, tzinfo=KYIV_TZ))
    ok_routes = {
        cfg.sources.eventlist_endpoint: HttpResponse(
            200, planned_html, {}, cfg.sources.eventlist_endpoint
        ),
        cfg.sources.gpv_page: HttpResponse(200, gpv_html, {}, cfg.sources.gpv_page),
        cfg.sources.news_list: HttpResponse(200, news_list_html, {}, cfg.sources.news_list),
        "https://hoe.com.ua/post/prognoz-gpv-na-29-listopada.html": HttpResponse(
            200, news_item_html, {}, "https://hoe.com.ua/post/prognoz-gpv-na-29-listopada.html"
        ),
    }
    ok_client = HttpClient(
        cfg.http, transport=_RouteTransport(ok_routes), clock=t0, sleep_fn=lambda _: None
    )
    run_outages_contour(
        tmp_path,
        cfg,
        kind="planned",
        community_index=idx,
        normalizer=norm,
        http_client=ok_client,
        clock=t0,
    )
    run_gpv_contour(tmp_path, cfg, slice_name="today", http_client=ok_client, clock=t0)

    before_planned = canonical_sha256(read_json(tmp_path / "planned" / "today.json"))
    before_gpv = canonical_sha256(read_json(tmp_path / "gpv" / "today.json"))

    t1 = FixedClock(datetime(2026, 11, 29, 10, 30, tzinfo=KYIV_TZ))
    blocked_client = HttpClient(
        cfg.http,
        transport=_RouteTransport(
            {}, default=HttpResponse(403, "Forbidden / Turnstile", {}, "https://hoe.com.ua/")
        ),
        clock=t1,
        sleep_fn=lambda _: None,
    )
    res_planned = run_outages_contour(
        tmp_path,
        cfg,
        kind="planned",
        community_index=idx,
        normalizer=norm,
        http_client=blocked_client,
        clock=t1,
    )
    res_gpv = run_gpv_contour(
        tmp_path, cfg, slice_name="today", http_client=blocked_client, clock=t1
    )

    assert res_planned.source_state == "blocked"
    assert res_gpv.source_state == "blocked"
    assert canonical_sha256(read_json(tmp_path / "planned" / "today.json")) == before_planned
    assert canonical_sha256(read_json(tmp_path / "gpv" / "today.json")) == before_gpv

    planned_status = read_json(tmp_path / "status" / "planned.json")
    gpv_status = read_json(tmp_path / "status" / "gpv-today.json")
    assert isinstance(planned_status, dict) and planned_status["status"] == "error"
    assert isinstance(gpv_status, dict) and gpv_status["status"] == "error"


def test_acceptance_05_rollover_idempotence_and_catchup(tmp_path: Path) -> None:
    """Criterion 5: rollover promotes slices, archives D-1, is idempotent, supports catch-up."""
    cfg = load_config(ROOT / "config.yaml")
    day1 = FixedClock(datetime(2026, 11, 29, 0, 5, tzinfo=KYIV_TZ))
    first = run_rollover(tmp_path, cfg, clock=day1)
    assert first.rolled_over is True

    second = run_rollover(
        tmp_path, cfg, clock=FixedClock(datetime(2026, 11, 29, 12, 0, tzinfo=KYIV_TZ))
    )
    assert second.rolled_over is False

    # Skip a calendar day (catch-up from 2026-11-29 to 2026-12-01)
    catchup = run_rollover(
        tmp_path, cfg, clock=FixedClock(datetime(2026, 12, 1, 0, 5, tzinfo=KYIV_TZ))
    )
    assert catchup.rolled_over is True
    assert (tmp_path / "archive" / "gpv" / "2026-11-29.json").is_file()
    assert (tmp_path / "archive" / "gpv" / "2026-11-30.json").is_file()

    today_gpv = read_json(tmp_path / "gpv" / "today.json")
    assert isinstance(today_gpv, dict) and today_gpv["date"] == "2026-12-01"


def test_acceptance_06_watchdog_opens_and_closes_issue(tmp_path: Path) -> None:
    """Criterion 6: watchdog opens an Issue on stale contour and closes it after recovery."""
    cfg = load_config(ROOT / "config.yaml")
    stale_now = datetime(2026, 11, 30, 12, 0, tzinfo=KYIV_TZ)
    _seed_healthy_status(tmp_path, stale_now)
    update_contour_status(
        tmp_path,
        "emergency",
        schema_version="1.0",
        status="ok",
        source_state="empty",
        checked_at=datetime(2026, 11, 30, 8, 0, tzinfo=KYIV_TZ),
    )

    gh = _FakeGitHubIssues()
    stale_reports = evaluate_all_contours(tmp_path, cfg, clock=FixedClock(stale_now))
    opened = sync_github_issues(stale_reports, gh, checked_at=stale_now)
    assert [a for a in opened if a.action == "opened"]
    assert len(gh.list_open_issues(label="watchdog")) == 1

    update_contour_status(
        tmp_path,
        "emergency",
        schema_version="1.0",
        status="ok",
        source_state="empty",
        checked_at=stale_now,
    )
    healthy_reports = evaluate_all_contours(tmp_path, cfg, clock=FixedClock(stale_now))
    closed = sync_github_issues(healthy_reports, gh, checked_at=stale_now)
    assert any(a.contour == "emergency" and a.action == "closed" for a in closed)
    assert gh.list_open_issues(label="watchdog") == []


def test_acceptance_07_pages_panel_isolated_without_data_noise(tmp_path: Path) -> None:
    """Criterion 7: build_pages_site builds fresh HTML + data copy without mutating data_dir."""
    cfg = load_config(ROOT / "config.yaml")
    now = datetime(2026, 11, 30, 12, 0, tzinfo=KYIV_TZ)
    data_dir = tmp_path / "data"
    site_dir = tmp_path / "site"

    run_rollover(data_dir, cfg, clock=FixedClock(now))
    _seed_healthy_status(data_dir, now)
    data_before = {
        p.relative_to(data_dir).as_posix(): canonical_sha256(read_json(p))
        for p in sorted(data_dir.rglob("*.json"))
    }

    status_page = build_pages_site(data_dir, site_dir, generated_at=now)
    assert status_page.is_file()
    assert (site_dir / ".nojekyll").is_file()
    assert (site_dir / "index.html").is_file()
    assert (site_dir / "data" / "manifest.json").is_file()
    assert "Parser-SvitloSk 2" in status_page.read_text(encoding="utf-8")

    data_after = {
        p.relative_to(data_dir).as_posix(): canonical_sha256(read_json(p))
        for p in sorted(data_dir.rglob("*.json"))
    }
    assert data_after == data_before


def test_acceptance_08_manifest_hashes_and_quality_metrics(tmp_path: Path) -> None:
    """Criterion 8: manifest.json SHA-256 matches files and quality_metrics detects drift."""
    cfg, idx, norm = _outage_deps()
    planned_html = (
        ROOT / "tests" / "fixtures" / "raw" / "eventlist_planned_rem12_current" / "response.html"
    ).read_text(encoding="utf-8")
    clock = FixedClock(datetime(2026, 11, 29, 12, 0, tzinfo=KYIV_TZ))
    client = HttpClient(
        cfg.http,
        transport=_RouteTransport(
            {
                cfg.sources.eventlist_endpoint: HttpResponse(
                    200, planned_html, {}, cfg.sources.eventlist_endpoint
                )
            }
        ),
        clock=clock,
        sleep_fn=lambda _: None,
    )
    run_outages_contour(
        tmp_path,
        cfg,
        kind="planned",
        community_index=idx,
        normalizer=norm,
        http_client=client,
        clock=clock,
    )

    manifest = read_json(tmp_path / "manifest.json")
    assert isinstance(manifest, dict)
    _validate_schema("manifest.schema.json", manifest)

    summary_md = tmp_path / "metrics.md"
    assert quality_metrics.main(["--data-dir", str(tmp_path), "--summary-md", str(summary_md)]) == 0
    metrics = quality_metrics.compute_quality_metrics(tmp_path)
    assert metrics.manifest_datasets_checked >= 5
    assert metrics.manifest_hash_mismatches == ()
    assert metrics.total_address_events >= 1
    assert "Quality Metrics Summary" in summary_md.read_text(encoding="utf-8")

    # Tamper with planned/today.json -> manifest mismatch must fail CLI with exit code 1.
    today_payload = read_json(tmp_path / "planned" / "today.json")
    assert isinstance(today_payload, dict)
    today_payload["source_url"] = "https://hoe.com.ua/tampered"
    atomic_write_json(tmp_path / "planned" / "today.json", today_payload)
    assert quality_metrics.main(["--data-dir", str(tmp_path)]) == 1
    shutil.rmtree(tmp_path / "operational", ignore_errors=True)


def test_acceptance_09_terminology_sync(monkeypatch: pytest.MonkeyPatch) -> None:
    """Criterion 9: docs/schemas stay synchronized with terminology/terms.yaml."""
    monkeypatch.setattr(sys, "argv", ["term_lint.py"])
    assert term_lint.main() == 0

    monkeypatch.setattr(sys, "argv", ["term_render.py", "--check"])
    assert term_render.main() == 0

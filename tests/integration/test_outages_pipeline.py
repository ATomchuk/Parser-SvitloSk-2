"""Integration tests for full emergency and planned outage pipelines and CLI runners."""

from __future__ import annotations

import json
from collections.abc import Mapping
from datetime import datetime
from pathlib import Path
from typing import Any

import pytest
from jsonschema import Draft202012Validator, FormatChecker

from src.core.clock import KYIV_TZ, FixedClock
from src.core.community import CommunityIndex
from src.core.config import load_config
from src.core.eventlist import run_outages_contour
from src.core.http import HttpClient, HttpResponse
from src.core.normalize import AddressNormalizer
from src.core.storage import read_gzip_bytes, read_json
from src.runners import run_emergency, run_planned

ROOT = Path(__file__).resolve().parent.parent.parent


class SequenceTransport:
    """In-memory HttpTransport serving queued responses or errors."""

    def __init__(self, responses: list[HttpResponse]) -> None:
        self._responses = list(responses)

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
        return self._responses.pop(0)


def _validate(schema_name: str, payload: Any) -> None:
    schema = json.loads((ROOT / "schemas" / schema_name).read_text(encoding="utf-8"))
    Draft202012Validator(schema, format_checker=FormatChecker()).validate(payload)


def _deps() -> tuple[Any, CommunityIndex, AddressNormalizer]:
    cfg = load_config(ROOT / "config.yaml")
    idx = CommunityIndex.from_file(ROOT / "data" / "reference" / "community-profile.json")
    norm = AddressNormalizer.from_files(
        community_index=idx,
        rules_path=ROOT / "data" / "reference" / "address-rules.json",
        exclusions_path=ROOT / "data" / "reference" / "exclusions.json",
    )
    return cfg, idx, norm


def test_planned_pipeline_on_live_112_row_fixture(tmp_path: Path) -> None:
    cfg, idx, norm = _deps()
    planned_html = (
        ROOT / "tests" / "fixtures" / "raw" / "eventlist_planned_rem12_current" / "response.html"
    ).read_text(encoding="utf-8")

    clock = FixedClock(datetime(2026, 11, 29, 12, 0, tzinfo=KYIV_TZ))
    client = HttpClient(
        cfg.http,
        transport=SequenceTransport(
            [HttpResponse(200, planned_html, {}, cfg.sources.eventlist_endpoint)]
        ),
        clock=clock,
        sleep_fn=lambda _: None,
    )
    res = run_outages_contour(
        tmp_path,
        cfg,
        kind="planned",
        community_index=idx,
        normalizer=norm,
        http_client=client,
        clock=clock,
    )

    assert res.contour == "planned"
    assert res.source_state == "ok"
    assert res.data_changed is True
    assert res.events_count == 8
    assert res.unrecognized_count == 0
    assert len(res.raw_files) == 1
    raw_bytes = read_gzip_bytes(tmp_path / res.raw_files[0])
    assert raw_bytes is not None and len(raw_bytes) > 1000

    pl_today = read_json(tmp_path / "planned" / "today.json")
    pl_tm = read_json(tmp_path / "planned" / "tomorrow.json")
    pl_up = read_json(tmp_path / "planned" / "upcoming.json")
    pl_status = read_json(tmp_path / "status" / "planned.json")
    manifest = read_json(tmp_path / "manifest.json")

    assert pl_today is not None and pl_tm is not None and pl_up is not None
    assert pl_status is not None and manifest is not None
    _validate("address-slice.schema.json", pl_today)
    _validate("address-slice.schema.json", pl_tm)
    _validate("address-slice.schema.json", pl_up)
    _validate("status.schema.json", pl_status)
    _validate("manifest.schema.json", manifest)

    assert pl_today["summary"]["total_events"] == 1
    assert pl_tm["summary"]["total_events"] == 7
    assert pl_tm["events"][0]["territory"]["unit_type"] == "administrative_center"
    assert pl_up["date"] is None
    assert pl_up["horizon"] == {"from": "2026-12-01", "to": "2026-12-06"}
    assert manifest["datasets"]["planned/today"]["path"] == "data/planned/today.json"
    assert not (tmp_path / "status" / "unrecognized-addresses.json").exists()


def test_emergency_lifecycle_overdue_restored_unrecognized_and_failure_isolation(
    tmp_path: Path,
) -> None:
    cfg, idx, norm = _deps()

    cross_midnight_html = """
    <div class="events-wrapper">
      <table class="table-post-list table-shutdowns"><tbody>
        <tr>
          <td><p class="city">м. Старокостянтинів (Старокостянтинівська громада)</p></td>
          <td>Аварійні</td>
          <td>29.11.2026</td>
          <td><div class="stime">29.11.2026 <strong>22:00</strong></div></td>
          <td><div class="stime">30.11.2026 <strong>01:00</strong></div></td>
        </tr>
        <tr class="street">
          <td colspan="6">
            <p><strong>вул. Острозького</strong><span class="house">1, 3</span></p>
            <p><strong>вул. Тестова Нова</strong><span class="house">10</span></p>
          </td>
        </tr>
      </tbody></table>
    </div>
    """

    # Run 1 at 29.11 22:30 -> active in BOTH today & tomorrow; unknown street logged.
    t1 = datetime(2026, 11, 29, 22, 30, tzinfo=KYIV_TZ)
    res1 = run_outages_contour(
        tmp_path,
        cfg,
        kind="emergency",
        community_index=idx,
        normalizer=norm,
        http_client=HttpClient(
            cfg.http,
            transport=SequenceTransport(
                [HttpResponse(200, cross_midnight_html, {}, cfg.sources.eventlist_endpoint)]
            ),
            clock=FixedClock(t1),
            sleep_fn=lambda _: None,
        ),
        clock=FixedClock(t1),
    )
    assert res1.unrecognized_count == 1
    unrec = read_json(tmp_path / "status" / "unrecognized-addresses.json")
    assert unrec is not None
    _validate("unrecognized-addresses.schema.json", unrec)
    em_today_1 = read_json(tmp_path / "emergency" / "today.json")
    em_tm_1 = read_json(tmp_path / "emergency" / "tomorrow.json")
    assert em_today_1 is not None and em_tm_1 is not None
    assert em_today_1["summary"]["total_events"] == 1
    assert em_tm_1["summary"]["total_events"] == 1
    assert em_today_1["events"][0]["is_overdue"] is False

    # Run 2 on 30.11 at 01:40 (> 01:00 + 30m grace) -> rollover moves to D+1, is_overdue=True.
    t2 = datetime(2026, 11, 30, 1, 40, tzinfo=KYIV_TZ)
    res2 = run_outages_contour(
        tmp_path,
        cfg,
        kind="emergency",
        community_index=idx,
        normalizer=norm,
        http_client=HttpClient(
            cfg.http,
            transport=SequenceTransport(
                [HttpResponse(200, cross_midnight_html, {}, cfg.sources.eventlist_endpoint)]
            ),
            clock=FixedClock(t2),
            sleep_fn=lambda _: None,
        ),
        clock=FixedClock(t2),
    )
    assert res2.source_state == "ok"
    em_today_2 = read_json(tmp_path / "emergency" / "today.json")
    assert em_today_2 is not None
    _validate("address-slice.schema.json", em_today_2)
    assert em_today_2["events"][0]["state"] == "active"
    assert em_today_2["events"][0]["is_overdue"] is True

    # Run 3 at 02:00: empty ("Відключень не знайдено") past ends_at 01:00 -> completed.
    t3 = datetime(2026, 11, 30, 2, 0, tzinfo=KYIV_TZ)
    run_outages_contour(
        tmp_path,
        cfg,
        kind="emergency",
        community_index=idx,
        normalizer=norm,
        http_client=HttpClient(
            cfg.http,
            transport=SequenceTransport(
                [
                    HttpResponse(
                        200, "<div>Відключень не знайдено</div>", {}, cfg.sources.eventlist_endpoint
                    )
                ]
            ),
            clock=FixedClock(t3),
            sleep_fn=lambda _: None,
        ),
        clock=FixedClock(t3),
    )
    em_today_3 = read_json(tmp_path / "emergency" / "today.json")
    assert em_today_3 is not None
    _validate("address-slice.schema.json", em_today_3)
    assert em_today_3["events"][0]["state"] == "completed"
    assert em_today_3["events"][0]["is_overdue"] is False
    assert em_today_3["events"][0]["resolved_at"] == "2026-11-30T02:00:00+02:00"
    snapshot_bytes = (tmp_path / "emergency" / "today.json").read_bytes()

    # Run 4: source returns 403 blocked -> showcase untouched, consecutive_failures == 1.
    t4 = datetime(2026, 11, 30, 2, 30, tzinfo=KYIV_TZ)
    res4 = run_outages_contour(
        tmp_path,
        cfg,
        kind="emergency",
        community_index=idx,
        normalizer=norm,
        http_client=HttpClient(
            cfg.http,
            transport=SequenceTransport(
                [HttpResponse(403, "Forbidden", {}, cfg.sources.eventlist_endpoint)]
            ),
            clock=FixedClock(t4),
            sleep_fn=lambda _: None,
        ),
        clock=FixedClock(t4),
    )
    assert res4.source_state == "blocked"
    assert (tmp_path / "emergency" / "today.json").read_bytes() == snapshot_bytes
    st_em = read_json(tmp_path / "status" / "emergency.json")
    assert st_em is not None
    _validate("status.schema.json", st_em)
    assert st_em["status"] == "error"
    assert st_em["consecutive_failures"] == 1


def test_emergency_and_planned_cli_runners_smoke(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: Any,
) -> None:
    planned_html = (
        ROOT / "tests" / "fixtures" / "raw" / "eventlist_planned_rem12_current" / "response.html"
    ).read_text(encoding="utf-8")

    class StubClient(HttpClient):
        def __init__(self, *args: Any, **kwargs: Any) -> None:
            kwargs["transport"] = SequenceTransport(
                [HttpResponse(200, planned_html, {}, "https://hoe.com.ua/shutdown/eventlist")]
            )
            kwargs["sleep_fn"] = lambda _: None
            super().__init__(*args, **kwargs)

    monkeypatch.setattr("src.core.eventlist.HttpClient", StubClient)
    exit_pl = run_planned.main(
        [
            "--config",
            str(ROOT / "config.yaml"),
            "--data-dir",
            str(tmp_path / "pl"),
            "--reference-dir",
            str(ROOT / "data" / "reference"),
            "--no-save-raw",
        ]
    )
    assert exit_pl == 0
    pl_out = json.loads(capsys.readouterr().out)
    assert pl_out["contour"] == "planned"
    assert pl_out["events_count"] == 8

    class EmptyStubClient(HttpClient):
        def __init__(self, *args: Any, **kwargs: Any) -> None:
            kwargs["transport"] = SequenceTransport(
                [
                    HttpResponse(
                        200,
                        "<div>Відключень не знайдено</div>",
                        {},
                        "https://hoe.com.ua/shutdown/eventlist",
                    )
                ]
            )
            kwargs["sleep_fn"] = lambda _: None
            super().__init__(*args, **kwargs)

    monkeypatch.setattr("src.core.eventlist.HttpClient", EmptyStubClient)
    exit_em = run_emergency.main(
        [
            "--config",
            str(ROOT / "config.yaml"),
            "--data-dir",
            str(tmp_path / "em"),
            "--reference-dir",
            str(ROOT / "data" / "reference"),
        ]
    )
    assert exit_em == 0
    em_out = json.loads(capsys.readouterr().out)
    assert em_out["contour"] == "emergency"
    assert em_out["source_state"] == "empty"

"""Unit tests for tools/street_verifier (mapping, fetcher, adapters, matcher, reporter)."""

from __future__ import annotations

import json
from dataclasses import replace
from pathlib import Path
from typing import Any

from src.core.community import CommunityIndex
from tools.street_verifier.adapters.kadastrovakarta import parse_kadastrovakarta_html
from tools.street_verifier.adapters.postcode_in_ua import parse_postcode_in_ua_html
from tools.street_verifier.fetcher import PoliteFetcher
from tools.street_verifier.mapping import (
    DEFAULT_MAP_PATH,
    DEFAULT_OVERLAY_PATH,
    DEFAULT_PROFILE_PATH,
    load_sources_map,
    validate_sources_map,
)
from tools.street_verifier.matcher import XlsxStreetInfo, evaluate_settlement
from tools.street_verifier.models import FetchResult, SourceTarget
from tools.street_verifier.reporter import write_verification_artifacts

DUBYNA_ID = "UA68040390210094737"


class _FakeResp:
    def __init__(
        self,
        status_code: int,
        content: bytes,
        headers: dict[str, str] | None = None,
    ) -> None:
        self.status_code = status_code
        self.content = content
        self.headers = headers or {}


class _FakeSession:
    def __init__(self, responses: list[_FakeResp]) -> None:
        self._responses = list(responses)
        self.calls: list[str] = []

    def get(
        self,
        url: str,
        *,
        headers: dict[str, str] | None = None,
        timeout: int = 20,
    ) -> _FakeResp:
        del headers, timeout
        self.calls.append(url)
        return self._responses.pop(0)


def _dubyna_kadastrovakarta_html(katottg: str = DUBYNA_ID) -> bytes:
    html = f"""<!DOCTYPE html>
<html lang="uk"><head><meta charset="utf-8"><title>с. Дубина</title></head>
<body>
  <h1>Кадастрова карта с. Дубина</h1>
  <dl>
    <dt>Код КАТОТТГ</dt><dd>{katottg}</dd>
    <dt>Поштові індекси</dt><dd>31157</dd>
  </dl>
  <section>
    <h2>Вулиці с. Дубина (6)</h2>
    <ul>
      <li>вулиця Високогірна</li>
      <li>вулиця Кільцева</li>
      <li>вулиця Лісова</li>
      <li>вулиця Миру</li>
      <li>вулиця Підлісна</li>
      <li>вулиця Центральна</li>
    </ul>
  </section>
</body></html>"""
    return html.encode("utf-8")


def _dubyna_postcode_html(
    *,
    heading: str = "Поштовий індекс Дубина село (Старокостянтинівська ТГ), Хмельницький р-н",
    index: str = "31157",
) -> bytes:
    html = f"""<!DOCTYPE html>
<html lang="uk"><head>
<meta http-equiv="Content-Type" content="text/html; charset=windows-1251">
</head><body>
  <h1>{heading}</h1>
  <h2>Вулиці с. Дубина з поштовим індексом {index}</h2>
  <ul>
    <li class="letter"><b>К</b><span>Кільцева вул.<div>Буд.: 1-19</div></span></li>
    <li class="letter"><b>М</b><span>Миру вул.<div>Буд.: 1-30</div></span></li>
    <li class="letter"><b>П</b><span>Підлісна вул.<div>Буд.: 1-10</div></span></li>
    <li class="letter"><b>Ц</b><span>Центральна вул.<div>Буд.: 4-40</div></span></li>
  </ul>
</body></html>"""
    return html.encode("windows-1251")


def test_sources_map_validates_all_67_settlements_and_4_homonyms() -> None:
    entries = load_sources_map(DEFAULT_MAP_PATH)
    errors = validate_sources_map(
        entries,
        profile_path=DEFAULT_PROFILE_PATH,
        overlay_path=DEFAULT_OVERLAY_PATH,
    )
    assert errors == []
    assert len(entries) == 67
    amb = {e.display_name for e in entries if e.ambiguous_in_rem}
    assert amb == {"с. Дубина", "с. Залісся", "с. Писарівка", "с. Решнівка"}


def test_kadastrovakarta_adapter_states_and_normalization() -> None:
    target = SourceTarget(
        url="https://kadastrovakarta.com.ua/villages/.../dubyna",
        expected_katottg=DUBYNA_ID,
    )
    ok_res = parse_kadastrovakarta_html(
        FetchResult(
            source="kadastrovakarta",
            settlement_id=DUBYNA_ID,
            url=target.url,
            state="ok",
            html_bytes=_dubyna_kadastrovakarta_html(),
        ),
        target,
    )
    assert ok_res.state == "ok"
    assert ok_res.detected_katottg == DUBYNA_ID
    assert [r.canonical_street for r in ok_res.records] == [
        "вул. Високогірна",
        "вул. Кільцева",
        "вул. Лісова",
        "вул. Миру",
        "вул. Підлісна",
        "вул. Центральна",
    ]

    wrong = parse_kadastrovakarta_html(
        FetchResult(
            source="kadastrovakarta",
            settlement_id=DUBYNA_ID,
            url=target.url,
            state="ok",
            html_bytes=_dubyna_kadastrovakarta_html(katottg="UA68040000000000001"),
        ),
        target,
    )
    assert wrong.state == "wrong_settlement_match"

    changed = parse_kadastrovakarta_html(
        FetchResult(
            source="kadastrovakarta",
            settlement_id=DUBYNA_ID,
            url=target.url,
            state="ok",
            html_bytes=b"<html><body><h1>Broken</h1></body></html>",
        ),
        target,
    )
    assert changed.state == "layout_changed"

    blocked = parse_kadastrovakarta_html(
        FetchResult(
            source="kadastrovakarta",
            settlement_id=DUBYNA_ID,
            url=target.url,
            state="blocked",
            error_detail="WAF",
        ),
        target,
    )
    assert blocked.state == "blocked"


def test_postcode_in_ua_adapter_windows1251_and_guards() -> None:
    target = SourceTarget(
        url="https://postcode.in.ua/ua/codes/city/kb1",
        expected_index="31157",
        expected_region_hint="Старокостянтинівська ТГ",
    )
    ok_res = parse_postcode_in_ua_html(
        FetchResult(
            source="postcode_in_ua",
            settlement_id=DUBYNA_ID,
            url=target.url,
            state="ok",
            html_bytes=_dubyna_postcode_html(),
            encoding="windows-1251",
        ),
        target,
    )
    assert ok_res.state == "ok"
    assert ok_res.postal_indexes == ("31157",)
    assert [r.canonical_street for r in ok_res.records] == [
        "вул. Кільцева",
        "вул. Миру",
        "вул. Підлісна",
        "вул. Центральна",
    ]

    wrong_region = parse_postcode_in_ua_html(
        FetchResult(
            source="postcode_in_ua",
            settlement_id=DUBYNA_ID,
            url=target.url,
            state="ok",
            html_bytes=_dubyna_postcode_html(heading="Поштовий індекс Дубина (Красилівська ТГ)"),
            encoding="windows-1251",
        ),
        target,
    )
    assert wrong_region.state == "wrong_settlement_match"

    changed = parse_postcode_in_ua_html(
        FetchResult(
            source="postcode_in_ua",
            settlement_id=DUBYNA_ID,
            url=target.url,
            state="ok",
            html_bytes=(
                "<html><body><h1>Дубина Старокостянтинівська ТГ</h1>"
                "<h2>Вулиці с. Дубина</h2></body></html>"
            ).encode("windows-1251"),
            encoding="windows-1251",
        ),
        target,
    )
    assert changed.state == "layout_changed"


def test_polite_fetcher_cache_offline_and_waf_halt(tmp_path: Path) -> None:
    cache_dir = tmp_path / "cache"
    offline_fetcher = PoliteFetcher(cache_dir, offline=True)
    miss = offline_fetcher.fetch("kadastrovakarta", DUBYNA_ID, "https://kadastrovakarta.com.ua/x")
    assert miss.state == "cache_miss"

    # First live call hits WAF (403); second call to same domain is halted immediately
    session = _FakeSession(
        [
            _FakeResp(403, b"<html><title>Attention Required! | Cloudflare</title></html>"),
            _FakeResp(200, b"<html>should not be fetched</html>"),
        ]
    )
    live = PoliteFetcher(
        cache_dir,
        session=session,  # type: ignore[arg-type]
        sleep_fn=lambda _s: None,
    )
    r1 = live.fetch("kadastrovakarta", DUBYNA_ID, "https://kadastrovakarta.com.ua/a")
    assert r1.state == "blocked"
    r2 = live.fetch("kadastrovakarta", "UA68040390250049887", "https://kadastrovakarta.com.ua/b")
    assert r2.state == "blocked"
    assert len(session.calls) == 1

    # Cache hit works offline
    ok_session = _FakeSession([_FakeResp(200, _dubyna_kadastrovakarta_html())])
    cached_fetcher = PoliteFetcher(
        cache_dir / "ok",
        session=ok_session,  # type: ignore[arg-type]
        sleep_fn=lambda _s: None,
    )
    f1 = cached_fetcher.fetch("kadastrovakarta", DUBYNA_ID, "https://kadastrovakarta.com.ua/dubyna")
    assert f1.state == "ok" and not f1.from_cache
    f2 = PoliteFetcher(cache_dir / "ok", offline=True).fetch(
        "kadastrovakarta", DUBYNA_ID, "https://kadastrovakarta.com.ua/dubyna"
    )
    assert f2.state == "ok" and f2.from_cache


def test_dubyna_verdicts_and_text_only_report_artifacts(tmp_path: Path) -> None:
    profile = CommunityIndex.from_file(DEFAULT_PROFILE_PATH)
    dubyna = replace(profile.settlement_by_id[DUBYNA_ID], streets=())
    entries = {e.settlement_id: e for e in load_sources_map(DEFAULT_MAP_PATH)}
    cfg = entries[DUBYNA_ID]
    assert cfg.kadastrovakarta is not None
    assert cfg.postcode_in_ua is not None

    k_res = parse_kadastrovakarta_html(
        FetchResult(
            source="kadastrovakarta",
            settlement_id=DUBYNA_ID,
            url=cfg.kadastrovakarta.url,
            state="ok",
            html_bytes=_dubyna_kadastrovakarta_html(),
        ),
        cfg.kadastrovakarta,
    )
    p_res = parse_postcode_in_ua_html(
        FetchResult(
            source="postcode_in_ua",
            settlement_id=DUBYNA_ID,
            url=cfg.postcode_in_ua.url,
            state="ok",
            html_bytes=_dubyna_postcode_html(),
            encoding="windows-1251",
        ),
        cfg.postcode_in_ua,
    )
    xlsx_streets = {
        "вул. Високогірна": XlsxStreetInfo(
            "вул. Високогірна", rows=[101], sample_houses=["1", "2"]
        ),
        "вул. Лісова": XlsxStreetInfo("вул. Лісова", rows=[102], sample_houses=["3"]),
        "вул. Чужа": XlsxStreetInfo("вул. Чужа", rows=[103], sample_houses=["5"]),
    }

    report = evaluate_settlement(
        settlement=dubyna,
        config=cfg,
        kadastrovakarta_res=k_res,
        postcode_res=p_res,
        xlsx_streets=xlsx_streets,
    )
    by_street = {v.canonical_street: v for v in report.verdicts}
    for confirmed_name in ("вул. Кільцева", "вул. Миру", "вул. Підлісна", "вул. Центральна"):
        assert by_street[confirmed_name].verdict == "confirmed"
    for single_name in ("вул. Високогірна", "вул. Лісова"):
        assert by_street[single_name].verdict == "single_source"
        assert by_street[single_name].proposed_action == "review_add_to_profile"
    assert by_street["вул. Чужа"].verdict == "xlsx_only"
    assert by_street["вул. Чужа"].proposed_action == "add_to_exclusions"

    out = write_verification_artifacts(
        tmp_path / "out", [report], generated_at="2026-12-16T10:00:00+02:00"
    )
    assert all(p.is_file() for p in out.values())

    patch: dict[str, Any] = json.loads(out["patch_json"].read_text(encoding="utf-8"))
    serialized_patch = json.dumps(patch, ensure_ascii=False).lower()
    for forbidden in ("lat", "lon", "polygon", "geometry", "coordinates"):
        assert forbidden not in serialized_patch
    assert len(patch["add_to_community_profile"]) == 4
    first_street = patch["add_to_community_profile"][0]["street"]
    assert first_street["type"] == "вул."
    assert first_street["verification"] == "spatial_verified"
    assert len(patch["review_single_source_candidates"]) == 2
    assert len(patch["add_to_exclusions"]) == 1

"""Unit tests for subqueues XLSX discovery, URL encoding, ETag, and failure handling."""

from __future__ import annotations

from collections.abc import Callable, Mapping
from datetime import date, datetime
from pathlib import Path
from typing import Any

from src.core.clock import KYIV_TZ
from src.core.config import load_config
from src.core.http import HttpClient, HttpResponse, TransportError
from src.core.subqueues.fetch import (
    discover_xlsx_url,
    encode_xlsx_url,
    extract_reference_version,
    fetch_subqueues_xlsx,
)

ROOT = Path(__file__).resolve().parent.parent.parent
GPV_FIXTURE = ROOT / "tests" / "fixtures" / "raw" / "gpv_page" / "response.html"


class _MockTransport:
    def __init__(self, handler: Callable[[str, str, dict[str, str]], HttpResponse]) -> None:
        self._handler = handler
        self.calls: list[tuple[str, str, dict[str, str]]] = []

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
        del data, params, timeout
        hdrs = dict(headers or {})
        self.calls.append((method, url, hdrs))
        return self._handler(method, url, hdrs)


def test_discover_xlsx_url_from_real_gpv_fixture_and_percent_encode() -> None:
    html_text = GPV_FIXTURE.read_text(encoding="utf-8")
    discovered = discover_xlsx_url(html_text, base_url="https://hoe.com.ua")
    assert discovered is not None
    encoded_url, filename = discovered
    assert filename.endswith(".xlsx")
    assert "Старокостянтинів" in filename
    assert encoded_url.startswith("https://hoe.com.ua/")
    assert "%" in encoded_url
    assert ".pdf" not in encoded_url.lower()
    assert encode_xlsx_url(encoded_url) == encoded_url
    assert extract_reference_version(filename, fallback_date=date(2026, 12, 1)) == date(
        2026, 11, 23
    )


def test_extract_reference_version_variants_and_fallback() -> None:
    fallback = date(2026, 12, 3)
    assert extract_reference_version("file_2026-12-01.xlsx", fallback_date=fallback) == date(
        2026, 12, 1
    )
    assert extract_reference_version("file_01.12.2026.xlsx", fallback_date=fallback) == date(
        2026, 12, 1
    )
    assert extract_reference_version("file_no_date.xlsx", fallback_date=fallback) == fallback
    assert extract_reference_version("bad_99992026.xlsx", fallback_date=fallback) == fallback


def test_fetch_subqueues_xlsx_sends_referer_etag_and_handles_failures() -> None:
    cfg = load_config(ROOT / "config.yaml")
    now = datetime(2026, 12, 3, 14, 48, tzinfo=KYIV_TZ)
    gpv_html = GPV_FIXTURE.read_text(encoding="utf-8")

    # 1. Success 200 OK with Referer & ETag capture
    def _ok_handler(_m: str, url: str, hdrs: dict[str, str]) -> HttpResponse:
        if url == cfg.sources.gpv_page:
            return HttpResponse(status_code=200, text=gpv_html, headers={}, url=url)
        assert hdrs.get("Referer") == cfg.sources.gpv_page
        assert hdrs.get("If-None-Match") == '"v1"'
        return HttpResponse(
            status_code=200,
            text="",
            headers={"etag": '"v2"', "last-modified": "Thu, 03 Dec 2026 10:00:00 GMT"},
            url=url,
            content=b"PK\x03\x04dummy",
        )

    transport = _MockTransport(_ok_handler)
    client = HttpClient(cfg.http, transport=transport, sleep_fn=lambda _: None)
    res_ok = fetch_subqueues_xlsx(
        client,
        config=cfg,
        now=now,
        prev_etag='"v1"',
        prev_last_modified="Wed, 02 Dec 2026 10:00:00 GMT",
    )
    assert res_ok.source_state == "ok"
    assert res_ok.not_modified is False
    assert res_ok.xlsx_bytes == b"PK\x03\x04dummy"
    assert res_ok.etag == '"v2"'
    assert res_ok.reference_version == date(2026, 11, 23)
    assert len(transport.calls) == 2

    # 2. 304 Not Modified
    def _304_handler(_m: str, url: str, _hdrs: dict[str, str]) -> HttpResponse:
        if url == cfg.sources.gpv_page:
            return HttpResponse(status_code=200, text=gpv_html, headers={}, url=url)
        return HttpResponse(status_code=304, text="", headers={"etag": '"v2"'}, url=url)

    res_304 = fetch_subqueues_xlsx(
        HttpClient(cfg.http, transport=_MockTransport(_304_handler), sleep_fn=lambda _: None),
        config=cfg,
        now=now,
        prev_etag='"v2"',
    )
    assert res_304.source_state == "ok"
    assert res_304.not_modified is True

    # 3. 403 WAF -> blocked
    def _403_handler(_m: str, url: str, _hdrs: dict[str, str]) -> HttpResponse:
        if url == cfg.sources.gpv_page:
            return HttpResponse(status_code=200, text=gpv_html, headers={}, url=url)
        return HttpResponse(status_code=403, text="Forbidden", headers={}, url=url)

    res_403 = fetch_subqueues_xlsx(
        HttpClient(cfg.http, transport=_MockTransport(_403_handler), sleep_fn=lambda _: None),
        config=cfg,
        now=now,
    )
    assert res_403.source_state == "blocked"

    # 4. Network error -> http_error
    def _err_handler(_m: str, _url: str, _hdrs: dict[str, str]) -> HttpResponse:
        raise TransportError("connection reset")

    res_err = fetch_subqueues_xlsx(
        HttpClient(cfg.http, transport=_MockTransport(_err_handler), sleep_fn=lambda _: None),
        config=cfg,
        now=now,
    )
    assert res_err.source_state == "http_error"

    # 5. Missing link -> layout_changed
    res_layout = fetch_subqueues_xlsx(
        HttpClient(
            cfg.http,
            transport=_MockTransport(
                lambda _m, url, _h: HttpResponse(
                    status_code=200, text="<html></html>", headers={}, url=url
                )
            ),
            sleep_fn=lambda _: None,
        ),
        config=cfg,
        now=now,
    )
    assert res_layout.source_state == "layout_changed"

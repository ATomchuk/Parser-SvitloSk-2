"""Unit tests for polite HTTP client, Retry-After, block detection, and eventlist classification."""

from __future__ import annotations

import random
from collections.abc import Mapping
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from src.core.clock import KYIV_TZ, FixedClock
from src.core.config import HttpConfig, load_config
from src.core.http import (
    HttpClient,
    HttpResponse,
    TransportError,
    classify_eventlist_html,
    detect_block_reason,
    parse_retry_after,
)

ROOT = Path(__file__).resolve().parent.parent.parent


class FakeTransport:
    """Scripted HTTP transport returning responses or raising errors sequentially."""

    def __init__(self, script: list[HttpResponse | Exception]) -> None:
        self._script = list(script)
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
                "data": data,
                "params": params,
                "timeout": timeout,
            }
        )
        item = self._script.pop(0)
        if isinstance(item, Exception):
            raise item
        return item


def _http_cfg(retries: int = 3) -> HttpConfig:
    return HttpConfig(
        user_agent="TestAgent/1.0",
        timeout_seconds=10,
        retries=retries,
        backoff_factor=0.5,
        request_delay_ms=(350, 800),
        max_pages=50,
    )


def test_parse_retry_after_seconds_and_http_date() -> None:
    now = datetime(2026, 11, 29, 12, 0, 0, tzinfo=UTC)
    assert parse_retry_after("7", now=now) == 7.0
    assert parse_retry_after("0", now=now) == 0.0
    assert parse_retry_after("-5", now=now) == 0.0
    assert parse_retry_after("Sun, 29 Nov 2026 12:00:15 GMT", now=now) == 15.0
    assert parse_retry_after("Sun, 29 Nov 2026 11:59:00 GMT", now=now) == 0.0
    assert parse_retry_after("not-a-header", now=now) is None
    assert parse_retry_after(None, now=now) is None


def test_detect_block_reason_never_misses_waf_or_captcha() -> None:
    assert detect_block_reason(403, "Forbidden", {}) == "http_403"
    assert (
        detect_block_reason(503, "Loading", {"CF-Mitigated": "challenge"})
        == "cf_mitigated_challenge"
    )
    assert detect_block_reason(200, '<div class="cf-turnstile"></div>', {}) == (
        "challenge_marker:cf-turnstile"
    )
    assert detect_block_reason(200, "Підтвердьте, що ви не робот", {}) == (
        "challenge_marker:підтвердьте, що ви не робот"
    )
    assert detect_block_reason(200, "<html><body>Normal page</body></html>", {}) is None


def test_http_client_stops_immediately_on_block() -> None:
    sleeps: list[float] = []
    transport = FakeTransport(
        [
            HttpResponse(
                status_code=403,
                text="<html>Just a moment...</html>",
                headers={"cf-mitigated": "challenge"},
                url="https://hoe.com.ua/shutdown/all",
            )
        ]
    )
    client = HttpClient(
        _http_cfg(retries=3),
        transport=transport,
        clock=FixedClock(datetime(2026, 11, 29, 12, 0, tzinfo=KYIV_TZ)),
        sleep_fn=sleeps.append,
    )
    result = client.get("https://hoe.com.ua/shutdown/all")
    assert result.state == "blocked"
    assert result.attempts == 1
    assert sleeps == []


def test_http_client_retries_429_with_retry_after_then_succeeds() -> None:
    sleeps: list[float] = []
    transport = FakeTransport(
        [
            HttpResponse(
                status_code=429,
                text="Too Many Requests",
                headers={"Retry-After": "4"},
                url="https://hoe.com.ua/shutdown/eventlist",
            ),
            HttpResponse(
                status_code=200,
                text="<div>ok</div>",
                headers={},
                url="https://hoe.com.ua/shutdown/eventlist",
            ),
        ]
    )
    client = HttpClient(
        _http_cfg(retries=2),
        transport=transport,
        clock=FixedClock(datetime(2026, 11, 29, 12, 0, tzinfo=KYIV_TZ)),
        sleep_fn=sleeps.append,
    )
    result = client.post("https://hoe.com.ua/shutdown/eventlist", data={"remId": 12})
    assert result.state == "ok"
    assert result.attempts == 2
    assert sleeps == [4.0]
    assert transport.calls[0]["headers"]["User-Agent"] == "TestAgent/1.0"


def test_http_client_retries_503_and_transport_error_with_backoff() -> None:
    sleeps: list[float] = []
    transport = FakeTransport(
        [
            TransportError("connection reset"),
            HttpResponse(status_code=503, text="unavailable", headers={}, url="https://hoe.com.ua"),
            HttpResponse(status_code=503, text="unavailable", headers={}, url="https://hoe.com.ua"),
        ]
    )
    client = HttpClient(
        _http_cfg(retries=2),
        transport=transport,
        clock=FixedClock(datetime(2026, 11, 29, 12, 0, tzinfo=KYIV_TZ)),
        sleep_fn=sleeps.append,
    )
    result = client.get("https://hoe.com.ua")
    assert result.state == "http_error"
    assert result.attempts == 3
    assert sleeps == [0.5, 1.0]


def test_http_client_does_not_retry_404_and_polite_pause_in_range() -> None:
    sleeps: list[float] = []
    transport = FakeTransport(
        [HttpResponse(status_code=404, text="not found", headers={}, url="https://hoe.com.ua/404")]
    )
    client = HttpClient(
        _http_cfg(retries=3),
        transport=transport,
        sleep_fn=sleeps.append,
        rng=random.Random(42),
    )
    result = client.get("https://hoe.com.ua/404")
    assert result.state == "http_error"
    assert result.attempts == 1
    pause = client.polite_pause()
    assert 0.35 <= pause <= 0.80
    assert sleeps == [pause]


def test_classify_eventlist_html_distinguishes_not_selected_empty_and_valid() -> None:
    cfg = load_config(ROOT / "config.yaml")
    selectors = cfg.selectors.eventlist

    not_selected_html = (
        ROOT / "tests" / "fixtures" / "raw" / "eventlist_not_selected" / "response.html"
    ).read_text(encoding="utf-8")
    assert classify_eventlist_html(not_selected_html, selectors) == "layout_changed"

    empty_html = "<div class='events-wrapper'><p>Відключень не знайдено</p></div>"
    assert classify_eventlist_html(empty_html, selectors) == "empty"

    planned_html = (
        ROOT / "tests" / "fixtures" / "raw" / "eventlist_planned_rem12_current" / "response.html"
    ).read_text(encoding="utf-8")
    assert classify_eventlist_html(planned_html, selectors) == "ok"

    assert classify_eventlist_html("<div>unexpected markup</div>", selectors) == "layout_changed"
    assert classify_eventlist_html("   ", selectors) == "layout_changed"

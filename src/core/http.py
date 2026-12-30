"""Polite, injectable HTTP client and source-state classifier for hoe.com.ua."""

from __future__ import annotations

import random
import re
import time
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from datetime import UTC, datetime
from email.utils import parsedate_to_datetime
from typing import TYPE_CHECKING, Any, Literal, Protocol
from urllib.parse import urlsplit

import requests

from src.core.clock import Clock, SystemClock
from src.core.config import EventlistSelectorsConfig, HttpConfig
from src.core.html import (
    element_has_classes,
    extract_clean_text_lines,
    parse_html,
    select_elements,
)

if TYPE_CHECKING:
    from lxml.html import HtmlElement

SourceState = Literal["ok", "empty", "blocked", "layout_changed", "http_error", "maintenance"]

_RETRYABLE_STATUS_CODES = frozenset({429, 500, 502, 503, 504})

_BLOCK_BODY_MARKERS = (
    "cf-turnstile",
    "challenges.cloudflare.com",
    "just a moment...",
    "attention required! | cloudflare",
    "g-recaptcha",
    "hcaptcha",
    "verify you are human",
    "checking your browser before accessing",
    "підтвердьте, що ви не робот",
)

_MAINTENANCE_BODY_MARKERS = (
    "технологічні роботи",
    "технічні роботи",
    "технічне обслуговування",
    "регламентні роботи",
    "профілактичні роботи",
    "доступ до сервісів може бути тимчасово обмежений",
    "сайт тимчасово недоступний",
    "тимчасово не працює",
    "оновлюємо інфраструктуру",
    "зачекайте, будь ласка, до завершення робіт",
    "under maintenance",
    "scheduled maintenance",
    "site maintenance",
    "service temporarily unavailable",
)

_NORMAL_SITE_CONTENT_MARKERS = (
    'class="post"',
    "class='post'",
    "table-shutdowns",
    "events-wrapper",
    "відключень не знайдено",
    'class="item"',
    "class='item'",
)

_IMAGE_URL_EXTENSIONS = (".png", ".jpg", ".jpeg", ".webp", ".gif", ".svg", ".ico", ".bmp")
_IMAGE_MAGIC_PREFIXES = (b"\x89PNG\r\n\x1a\n", b"\xff\xd8\xff", b"GIF87a", b"GIF89a")
_IMAGE_MAINTENANCE_MESSAGE = (
    "На сайті АТ «Хмельницькобленерго» тривають технічні роботи (зображення-заглушка)."
)


class TransportError(OSError):
    """Raised when the underlying HTTP transport fails."""


@dataclass(frozen=True, slots=True)
class HttpResponse:
    """Normalized HTTP response returned by an HttpTransport."""

    status_code: int
    text: str
    headers: Mapping[str, str]
    url: str
    content: bytes = b""


@dataclass(frozen=True, slots=True)
class FetchResult:
    """Outcome of a single logical HTTP fetch with retries and block detection."""

    state: SourceState
    response: HttpResponse | None = None
    error: str | None = None
    attempts: int = 1
    blocked_reason: str | None = None
    maintenance_reason: str | None = None
    maintenance_message: str | None = None


class HttpTransport(Protocol):
    """Injectable transport abstraction for unit testing without network calls."""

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
        """Perform a synchronous HTTP request and return an HttpResponse."""


class RequestsTransport:
    """Production HTTP transport backed by requests.Session."""

    def __init__(self, session: requests.Session | None = None) -> None:
        self._session = session or requests.Session()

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
        try:
            resp = self._session.request(
                method=method,
                url=url,
                headers=headers,
                data=data,
                params=params,
                timeout=timeout,
            )
        except requests.RequestException as exc:
            raise TransportError(str(exc)) from exc

        resp.encoding = resp.encoding or "utf-8"
        return HttpResponse(
            status_code=resp.status_code,
            text=resp.text,
            headers={k.lower(): v for k, v in resp.headers.items()},
            url=str(resp.url),
            content=resp.content,
        )


def parse_retry_after(header_value: str | None, *, now: datetime | None = None) -> float | None:
    """Parse HTTP Retry-After header (seconds or HTTP-date) into non-negative seconds."""
    if not header_value:
        return None
    stripped = header_value.strip()
    if not stripped:
        return None
    if stripped.lstrip("+-").isdigit():
        seconds = int(stripped)
        return float(max(0, seconds))
    try:
        target = parsedate_to_datetime(stripped)
    except (TypeError, ValueError, IndexError):
        return None
    if target.tzinfo is None:
        target = target.replace(tzinfo=UTC)
    ref = now if now is not None else datetime.now(UTC)
    if ref.tzinfo is None:
        ref = ref.replace(tzinfo=UTC)
    delta = (target - ref).total_seconds()
    return max(0.0, delta)


def detect_block_reason(
    status_code: int,
    text: str,
    headers: Mapping[str, str],
) -> str | None:
    """Detect WAF, CAPTCHA, or Turnstile blocks without ever attempting bypass."""
    lower_headers = {k.lower(): v.lower() for k, v in headers.items()}
    if "cf-mitigated" in lower_headers and "challenge" in lower_headers["cf-mitigated"]:
        return "cf_mitigated_challenge"

    lowered = text.lower()
    for marker in _BLOCK_BODY_MARKERS:
        if marker in lowered:
            return f"challenge_marker:{marker}"

    if status_code == 403:
        return "http_403"
    return None


def _is_image_maintenance_stub(
    status_code: int,
    text: str,
    headers: Mapping[str, str],
    content: bytes,
    url: str,
) -> bool:
    if not (200 <= status_code < 300):
        return False
    if url:
        path = urlsplit(url).path.lower()
        if path.endswith(_IMAGE_URL_EXTENSIONS):
            return False
    lower_headers = {k.lower(): v for k, v in headers.items()}
    ct_raw = lower_headers.get("content-type", "")
    ct_mime = ct_raw.split(";")[0].strip().lower()
    if ct_mime.startswith("image/"):
        return True
    if content:
        if content.startswith(_IMAGE_MAGIC_PREFIXES):
            return True
        if len(content) >= 12 and content[:4] == b"RIFF" and content[8:12] == b"WEBP":
            return True
    return bool(text and text.startswith("\x89PNG"))


def detect_maintenance_reason(
    status_code: int,
    text: str,
    headers: Mapping[str, str],
    *,
    content: bytes = b"",
    url: str = "",
) -> str | None:
    """Detect planned/technical maintenance stub pages without false positives on full pages."""
    if _is_image_maintenance_stub(status_code, text, headers, content, url):
        return "maintenance_image_stub"

    lowered = text.lower() if text else ""
    has_normal_shell = any(marker in lowered for marker in _NORMAL_SITE_CONTENT_MARKERS)

    matched_marker: str | None = None
    for marker in _MAINTENANCE_BODY_MARKERS:
        if marker in lowered:
            matched_marker = marker
            break

    if status_code == 503:
        if matched_marker is not None:
            return f"maintenance_marker:{matched_marker}"
        lower_headers = {k.lower(): v for k, v in headers.items()}
        retry_after = parse_retry_after(lower_headers.get("retry-after"))
        if retry_after is not None and retry_after >= 60.0 and not has_normal_shell:
            return "http_503_retry_after"
        return None

    if 200 <= status_code < 300 and matched_marker is not None and not has_normal_shell:
        return f"maintenance_marker:{matched_marker}"
    return None


def extract_maintenance_message(html_text: str, *, max_length: int = 240) -> str | None:
    """Extract a concise human-readable text snippet from a maintenance HTML stub."""
    if not html_text or "\x00" in html_text or html_text.startswith("\x89PNG"):
        return None
    if not html_text.strip():
        return None
    try:
        doc = parse_html(html_text)
    except ValueError:
        return None
    lines = [line.strip() for line in extract_clean_text_lines(doc) if line.strip()]
    if not lines:
        return None
    joined = " ".join(lines)
    if len(joined) > max_length:
        return joined[: max_length - 1].rstrip() + "…"
    return joined


class HttpClient:
    """Polite HTTP client implementing retries, backoff, Retry-After, and block detection."""

    def __init__(
        self,
        config: HttpConfig,
        *,
        transport: HttpTransport | None = None,
        clock: Clock | None = None,
        sleep_fn: Callable[[float], None] = time.sleep,
        rng: random.Random | None = None,
    ) -> None:
        self._config = config
        self._transport: HttpTransport = transport or RequestsTransport()
        self._clock: Clock = clock or SystemClock()
        self._sleep = sleep_fn
        self._rng = rng or random.Random()

    def default_headers(self, extra: Mapping[str, str] | None = None) -> dict[str, str]:
        """Build polite default headers with identifying User-Agent."""
        headers = {
            "User-Agent": self._config.user_agent,
            "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
            "Accept-Language": "uk,uk-UA;q=0.9,en;q=0.8",
        }
        if extra:
            headers.update(extra)
        return headers

    def polite_pause(self) -> float:
        """Sleep for a jittered interval within config.request_delay_ms and return seconds."""
        low_ms, high_ms = self._config.request_delay_ms
        delay_sec = self._rng.uniform(low_ms / 1000.0, high_ms / 1000.0)
        if delay_sec > 0:
            self._sleep(delay_sec)
        return delay_sec

    def _compute_backoff(self, attempt_index: int, retry_after_header: str | None = None) -> float:
        parsed_ra = parse_retry_after(retry_after_header, now=self._clock.now())
        if parsed_ra is not None:
            return parsed_ra
        return float(self._config.backoff_factor * (2**attempt_index))

    def fetch(
        self,
        method: str,
        url: str,
        *,
        headers: Mapping[str, str] | None = None,
        data: Mapping[str, Any] | None = None,
        params: Mapping[str, Any] | None = None,
    ) -> FetchResult:
        """Execute an HTTP request with retry/backoff and immediate stop on blocks."""
        req_headers = self.default_headers(headers)
        max_attempts = 1 + self._config.retries
        last_error: str | None = None
        last_response: HttpResponse | None = None

        for attempt in range(max_attempts):
            try:
                response = self._transport.request(
                    method,
                    url,
                    headers=req_headers,
                    data=data,
                    params=params,
                    timeout=self._config.timeout_seconds,
                )
            except OSError as exc:
                last_error = f"transport_error: {exc}"
                if attempt + 1 < max_attempts:
                    delay = self._compute_backoff(attempt)
                    if delay > 0:
                        self._sleep(delay)
                    continue
                return FetchResult(
                    state="http_error",
                    response=None,
                    error=last_error,
                    attempts=attempt + 1,
                )

            last_response = response
            block_reason = detect_block_reason(
                response.status_code,
                response.text,
                response.headers,
            )
            if block_reason is not None:
                return FetchResult(
                    state="blocked",
                    response=response,
                    error=f"Blocked by remote source ({block_reason})",
                    attempts=attempt + 1,
                    blocked_reason=block_reason,
                )

            maint_reason = detect_maintenance_reason(
                response.status_code,
                response.text,
                response.headers,
                content=response.content,
                url=response.url or url,
            )
            if maint_reason is not None:
                maint_msg = (
                    _IMAGE_MAINTENANCE_MESSAGE
                    if maint_reason == "maintenance_image_stub"
                    else extract_maintenance_message(response.text)
                )
                return FetchResult(
                    state="maintenance",
                    response=response,
                    error=f"Remote source under maintenance ({maint_reason})",
                    attempts=attempt + 1,
                    maintenance_reason=maint_reason,
                    maintenance_message=maint_msg,
                )

            if 200 <= response.status_code < 300 or response.status_code == 304:
                return FetchResult(
                    state="ok",
                    response=response,
                    error=None,
                    attempts=attempt + 1,
                )

            last_error = f"http_status_{response.status_code}"
            if response.status_code in _RETRYABLE_STATUS_CODES and attempt + 1 < max_attempts:
                retry_after = response.headers.get("retry-after") or response.headers.get(
                    "Retry-After"
                )
                delay = self._compute_backoff(attempt, retry_after_header=retry_after)
                if delay > 0:
                    self._sleep(delay)
                continue

            return FetchResult(
                state="http_error",
                response=response,
                error=last_error,
                attempts=attempt + 1,
            )

        return FetchResult(
            state="http_error",
            response=last_response,
            error=last_error or "max_attempts_exhausted",
            attempts=max_attempts,
        )

    def get(
        self,
        url: str,
        *,
        headers: Mapping[str, str] | None = None,
        params: Mapping[str, Any] | None = None,
    ) -> FetchResult:
        """Perform a GET request."""
        return self.fetch("GET", url, headers=headers, params=params)

    def post(
        self,
        url: str,
        *,
        headers: Mapping[str, str] | None = None,
        data: Mapping[str, Any] | None = None,
    ) -> FetchResult:
        """Perform a POST request."""
        return self.fetch("POST", url, headers=headers, data=data)


_EVENTLIST_DATETIME_RE = re.compile(r"\b\d{2}\.\d{2}\.\d{4}\s+\d{2}:\d{2}\b")
_EVENTLIST_DATE_ONLY_RE = re.compile(r"^\d{2}\.\d{2}\.\d{4}$")
_BENIGN_EMPTY_END_VALUES = frozenset({"", "-", "–", "—", "н/д", "невідомо", "уточнюється"})


@dataclass(frozen=True, slots=True)
class EventlistColumnMap:
    """Column indices for eventlist outage table rows."""

    city: int
    work_type: int | None
    created: int | None
    starts: int
    ends: int
    from_header: bool


DEFAULT_EVENTLIST_COLUMNS = EventlistColumnMap(
    city=0,
    work_type=1,
    created=2,
    starts=3,
    ends=4,
    from_header=False,
)


def resolve_eventlist_columns(table: HtmlElement) -> EventlistColumnMap | None:
    """Resolve column indices from <thead> headers, with default fallback when headless."""
    thead_rows = table.xpath("./thead/tr")
    if not isinstance(thead_rows, list) or not thead_rows:
        thead_rows = table.xpath(".//thead/tr")
    if not isinstance(thead_rows, list) or not thead_rows:
        return DEFAULT_EVENTLIST_COLUMNS

    header_row = thead_rows[0]
    cells = [
        cell
        for cell in header_row
        if isinstance(cell.tag, str) and cell.tag.lower() in {"th", "td"}
    ]
    if not cells:
        return DEFAULT_EVENTLIST_COLUMNS

    mapping: dict[str, int] = {}
    for idx, cell in enumerate(cells):
        text = " ".join(extract_clean_text_lines(cell)).lower()
        role: str | None = None
        if "початку" in text or "початок" in text:
            role = "starts"
        elif "відновлення" in text or "завершення" in text or "закінчення" in text:
            role = "ends"
        elif "створення" in text or "дата запису" in text:
            role = "created"
        elif "вид робіт" in text or "тип робіт" in text or "тип відключ" in text:
            role = "work_type"
        elif "адреса" in text or "населен" in text:
            role = "city"

        if role is None:
            continue
        if role in mapping:
            return None
        mapping[role] = idx

    if not {"city", "starts", "ends"} <= mapping.keys():
        return None

    return EventlistColumnMap(
        city=mapping["city"],
        work_type=mapping.get("work_type"),
        created=mapping.get("created"),
        starts=mapping["starts"],
        ends=mapping["ends"],
        from_header=True,
    )


def _has_eventlist_row_layout_anomaly(
    doc: HtmlElement,
    selectors: EventlistSelectorsConfig,
    col_map: EventlistColumnMap,
) -> bool:
    """Detect column-shifted or non-datetime outage rows relative to resolved column map."""
    min_cols = max(col_map.city, col_map.starts, col_map.ends) + 1
    data_rows = 0
    valid_starts_rows = 0

    for row in select_elements(doc, selectors.tbody_rows):
        if element_has_classes(row, selectors.street_row_class):
            continue
        tds = [child for child in row if isinstance(child.tag, str) and child.tag.lower() == "td"]
        if len(tds) < min_cols:
            continue

        data_rows += 1
        starts_raw = " ".join(extract_clean_text_lines(tds[col_map.starts]))
        ends_raw = " ".join(extract_clean_text_lines(tds[col_map.ends]))
        created_raw = (
            " ".join(extract_clean_text_lines(tds[col_map.created]))
            if col_map.created is not None and col_map.created < len(tds)
            else ""
        )
        work_type_raw = (
            " ".join(extract_clean_text_lines(tds[col_map.work_type]))
            if col_map.work_type is not None and col_map.work_type < len(tds)
            else ""
        )

        if _EVENTLIST_DATETIME_RE.search(starts_raw):
            valid_starts_rows += 1

        if _EVENTLIST_DATETIME_RE.search(created_raw) is not None and (
            _EVENTLIST_DATE_ONLY_RE.match(work_type_raw.strip()) is not None
            or (
                ends_raw.strip().lower() not in _BENIGN_EMPTY_END_VALUES
                and _EVENTLIST_DATETIME_RE.search(ends_raw) is None
            )
        ):
            return True

    return data_rows > 0 and valid_starts_rows == 0


def classify_eventlist_html(html_text: str, selectors: EventlistSelectorsConfig) -> SourceState:
    """Classify HTML returned by POST /shutdown/eventlist.

    Explicitly distinguishes:
    - not_selected_marker ("виберіть потрібний РЕМ") -> layout_changed
    - no_events_marker ("Відключень не знайдено") -> empty
    - expected shutdown table / rows -> ok
    - missing table/markers or shifted/invalid column layout -> layout_changed
    """
    if not html_text or not html_text.strip():
        return "layout_changed"
    if detect_maintenance_reason(200, html_text, {}) is not None:
        return "maintenance"
    if selectors.not_selected_marker in html_text:
        return "layout_changed"
    if selectors.no_events_marker in html_text:
        return "empty"

    try:
        doc = parse_html(html_text)
    except ValueError:
        return "layout_changed"

    tables = select_elements(doc, selectors.table)
    if tables:
        col_map = resolve_eventlist_columns(tables[0])
        if col_map is None or _has_eventlist_row_layout_anomaly(doc, selectors, col_map):
            return "layout_changed"
        return "ok"
    return "layout_changed"

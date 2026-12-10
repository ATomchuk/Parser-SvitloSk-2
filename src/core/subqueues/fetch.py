"""Discovery and polite ETag/Referer-aware retrieval of the REM-12 subqueues XLSX."""

from __future__ import annotations

import posixpath
import re
from dataclasses import dataclass
from datetime import date, datetime
from urllib.parse import quote, unquote, urljoin, urlsplit, urlunsplit

from src.core.clock import ensure_aware
from src.core.config import AppConfig
from src.core.html import parse_html
from src.core.http import HttpClient, SourceState

_XLSX_ACCEPT = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet,*/*;q=0.8"

_DATE_PATTERNS: tuple[tuple[re.Pattern[str], str], ...] = (
    (re.compile(r"(?<!\d)(\d{2})(\d{2})(20\d{2})(?!\d)"), "dmy"),
    (re.compile(r"(?<!\d)(20\d{2})[-._](\d{2})[-._](\d{2})(?!\d)"), "ymd"),
    (re.compile(r"(?<!\d)(\d{2})[-._](\d{2})[-._](20\d{2})(?!\d)"), "dmy"),
    (re.compile(r"(?<!\d)(20\d{2})(\d{2})(\d{2})(?!\d)"), "ymd"),
)


@dataclass(frozen=True, slots=True)
class SubqueuesFetchResult:
    """Result of fetching the official REM-12 subqueues XLSX workbook."""

    source_state: SourceState
    not_modified: bool = False
    xlsx_bytes: bytes | None = None
    xlsx_url: str | None = None
    filename: str | None = None
    reference_version: date | None = None
    etag: str | None = None
    last_modified: str | None = None
    error: str | None = None
    maintenance_message: str | None = None


def encode_xlsx_url(url: str) -> str:
    """Percent-encode non-ASCII path segments in a URL without double-encoding."""
    parts = urlsplit(url.strip())
    decoded_path = unquote(parts.path)
    encoded_path = quote(decoded_path, safe="/-._~")
    return urlunsplit((parts.scheme, parts.netloc, encoded_path, parts.query, parts.fragment))


def extract_reference_version(filename_or_url: str, *, fallback_date: date) -> date:
    """Extract reference_version date (YYYY-MM-DD) from an XLSX filename or URL."""
    decoded = unquote(filename_or_url)
    name = posixpath.basename(urlsplit(decoded).path) or decoded
    for pattern, order in _DATE_PATTERNS:
        match = pattern.search(name)
        if match is None:
            continue
        g1, g2, g3 = int(match.group(1)), int(match.group(2)), int(match.group(3))
        year, month, day = (g1, g2, g3) if order == "ymd" else (g3, g2, g1)
        try:
            return date(year, month, day)
        except ValueError:
            continue
    return fallback_date


def discover_xlsx_url(
    gpv_html: str,
    *,
    base_url: str,
    target_marker: str = "старокостянтинів",
) -> tuple[str, str] | None:
    """Locate the target REM .xlsx link on the GPV page and return (encoded_url, filename)."""
    if not gpv_html or not gpv_html.strip():
        return None
    try:
        doc = parse_html(gpv_html)
    except ValueError:
        return None

    marker = target_marker.lower()
    for anchor in doc.xpath("//a[@href]"):
        raw_href = str(anchor.get("href") or "").strip()
        if not raw_href:
            continue
        full_url = urljoin(base_url, raw_href)
        decoded_path = unquote(urlsplit(full_url).path)
        if not decoded_path.lower().endswith(".xlsx"):
            continue
        link_text = re.sub(r"\s+", " ", "".join(anchor.itertext()).replace("\xa0", " ")).strip()
        if marker in decoded_path.lower() or marker in link_text.lower():
            filename = posixpath.basename(decoded_path)
            return encode_xlsx_url(full_url), filename
    return None


def fetch_subqueues_xlsx(
    client: HttpClient,
    *,
    config: AppConfig,
    now: datetime,
    prev_etag: str | None = None,
    prev_last_modified: str | None = None,
) -> SubqueuesFetchResult:
    """Fetch GPV page, discover target XLSX URL, and download bytes conditionally."""
    aware_now = ensure_aware(now)
    gpv_fetch = client.get(config.sources.gpv_page)
    if gpv_fetch.state != "ok" or gpv_fetch.response is None:
        return SubqueuesFetchResult(
            source_state=gpv_fetch.state,
            error=gpv_fetch.error or f"Failed to fetch GPV page ({gpv_fetch.state})",
            maintenance_message=gpv_fetch.maintenance_message,
        )

    discovered = discover_xlsx_url(gpv_fetch.response.text, base_url=config.sources.base_url)
    if discovered is None:
        return SubqueuesFetchResult(
            source_state="layout_changed",
            error="Could not find target .xlsx link on GPV page",
        )

    xlsx_url, filename = discovered
    ref_version = extract_reference_version(filename, fallback_date=aware_now.date())

    req_headers: dict[str, str] = {
        "Referer": config.sources.gpv_page,
        "Accept": _XLSX_ACCEPT,
    }
    if prev_etag:
        req_headers["If-None-Match"] = prev_etag
    if prev_last_modified:
        req_headers["If-Modified-Since"] = prev_last_modified

    file_fetch = client.get(xlsx_url, headers=req_headers)
    if file_fetch.state != "ok" or file_fetch.response is None:
        return SubqueuesFetchResult(
            source_state=file_fetch.state,
            xlsx_url=xlsx_url,
            filename=filename,
            reference_version=ref_version,
            error=file_fetch.error or f"Failed to fetch XLSX ({file_fetch.state})",
            maintenance_message=file_fetch.maintenance_message,
        )

    resp = file_fetch.response
    etag = resp.headers.get("etag") or prev_etag
    last_modified = resp.headers.get("last-modified") or prev_last_modified

    if resp.status_code == 304:
        return SubqueuesFetchResult(
            source_state="ok",
            not_modified=True,
            xlsx_url=xlsx_url,
            filename=filename,
            reference_version=ref_version,
            etag=etag,
            last_modified=last_modified,
        )

    return SubqueuesFetchResult(
        source_state="ok",
        not_modified=False,
        xlsx_bytes=resp.content,
        xlsx_url=xlsx_url,
        filename=filename,
        reference_version=ref_version,
        etag=etag,
        last_modified=last_modified,
    )

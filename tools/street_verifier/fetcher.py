"""Polite single-threaded HTTP fetcher with disk cache, rate limit, and WAF halt."""

from __future__ import annotations

import hashlib
import json
import random
import re
import time
from collections.abc import Callable
from datetime import datetime
from pathlib import Path
from typing import Any
from urllib.parse import urlparse
from zoneinfo import ZoneInfo

import requests

from tools.street_verifier.models import FetchResult

KYIV_TZ = ZoneInfo("Europe/Kyiv")
DEFAULT_USER_AGENT = (
    "Parser-SvitloSk2-StreetVerifier/0.1 "
    "(+https://github.com/ATomchuk/Parser-SvitloSk-2; offline street audit)"
)
_CHARSET_RE = re.compile(rb"charset\s*=\s*[\"']?([a-zA-Z0-9_-]+)", re.IGNORECASE)
_WAF_MARKERS: tuple[bytes, ...] = (
    b"cf-turnstile",
    b"challenge-platform",
    b"attention required! | cloudflare",
    b"just a moment...",
    b"g-recaptcha",
    b"hcaptcha",
    b"verify you are human",
)


def detect_html_encoding(raw_bytes: bytes, content_type: str | None = None) -> str:
    """Detect HTML character encoding from HTTP Content-Type or <meta charset>."""
    if content_type:
        m_ct = re.search(r"charset=([a-zA-Z0-9_-]+)", content_type, re.IGNORECASE)
        if m_ct:
            return m_ct.group(1).strip().lower()
    m_meta = _CHARSET_RE.search(raw_bytes[:4096])
    if m_meta:
        return m_meta.group(1).decode("ascii", errors="ignore").strip().lower()
    return "utf-8"


def is_waf_or_captcha_response(status_code: int | None, raw_bytes: bytes) -> bool:
    """Detect Cloudflare Turnstile, CAPTCHA, or 403 WAF blocks without attempting bypass."""
    if status_code in (403, 451):
        return True
    head = raw_bytes[:16384].lower()
    return any(marker in head for marker in _WAF_MARKERS)


class PoliteFetcher:
    """Disk-cached single-threaded HTTP fetcher obeying rate limits and WAF blocks."""

    def __init__(
        self,
        cache_dir: Path,
        *,
        offline: bool = False,
        refresh: bool = False,
        max_requests: int = 150,
        delay_range: tuple[float, float] = (1.2, 2.5),
        timeout_sec: int = 20,
        user_agent: str = DEFAULT_USER_AGENT,
        session: requests.Session | None = None,
        sleep_fn: Callable[[float], None] = time.sleep,
        rng: random.Random | None = None,
    ) -> None:
        self.cache_dir = cache_dir
        self.offline = offline
        self.refresh = refresh
        self.max_requests = max_requests
        self.delay_range = delay_range
        self.timeout_sec = timeout_sec
        self.user_agent = user_agent
        self._session = session or requests.Session()
        self._sleep = sleep_fn
        self._rng = rng or random.Random(42)
        self.requests_made = 0
        self.blocked_domains: set[str] = set()
        self._has_made_live_request = False

    def cache_paths(self, source: str, settlement_id: str) -> tuple[Path, Path]:
        src_dir = self.cache_dir / source
        return src_dir / f"{settlement_id}.html", src_dir / f"{settlement_id}.meta.json"

    def _read_cache(self, source: str, settlement_id: str, url: str) -> FetchResult | None:
        html_path, meta_path = self.cache_paths(source, settlement_id)
        if not html_path.exists():
            return None
        raw_bytes = html_path.read_bytes()
        meta: dict[str, Any] = {}
        if meta_path.exists():
            try:
                loaded = json.loads(meta_path.read_text(encoding="utf-8"))
                if isinstance(loaded, dict):
                    meta = loaded
            except (OSError, ValueError):
                meta = {}
        status_code = meta.get("status_code")
        enc = str(meta.get("encoding") or detect_html_encoding(raw_bytes))
        sha = str(meta.get("sha256") or hashlib.sha256(raw_bytes).hexdigest())
        fetched_at = str(meta["fetched_at"]) if meta.get("fetched_at") else None

        if is_waf_or_captcha_response(
            status_code if isinstance(status_code, int) else None, raw_bytes
        ):
            return FetchResult(
                source=source,
                settlement_id=settlement_id,
                url=url,
                state="blocked",
                html_bytes=raw_bytes,
                encoding=enc,
                status_code=status_code if isinstance(status_code, int) else None,
                sha256=sha,
                fetched_at=fetched_at,
                from_cache=True,
                error_detail="Cached response indicates WAF/CAPTCHA block",
            )
        if isinstance(status_code, int) and status_code >= 400:
            return FetchResult(
                source=source,
                settlement_id=settlement_id,
                url=url,
                state="http_error",
                html_bytes=raw_bytes,
                encoding=enc,
                status_code=status_code,
                sha256=sha,
                fetched_at=fetched_at,
                from_cache=True,
                error_detail=f"Cached HTTP {status_code}",
            )
        return FetchResult(
            source=source,
            settlement_id=settlement_id,
            url=url,
            state="ok",
            html_bytes=raw_bytes,
            encoding=enc,
            status_code=status_code if isinstance(status_code, int) else 200,
            sha256=sha,
            fetched_at=fetched_at,
            from_cache=True,
        )

    def _write_cache(
        self,
        source: str,
        settlement_id: str,
        url: str,
        raw_bytes: bytes,
        status_code: int,
        encoding: str,
    ) -> tuple[str, str]:
        html_path, meta_path = self.cache_paths(source, settlement_id)
        html_path.parent.mkdir(parents=True, exist_ok=True)
        html_path.write_bytes(raw_bytes)
        sha = hashlib.sha256(raw_bytes).hexdigest()
        fetched_at = datetime.now(KYIV_TZ).isoformat()
        meta = {
            "url": url,
            "fetched_at": fetched_at,
            "status_code": status_code,
            "encoding": encoding,
            "sha256": sha,
            "content_length": len(raw_bytes),
        }
        meta_path.write_text(
            json.dumps(meta, ensure_ascii=False, indent=2) + "\n",
            encoding="utf-8",
        )
        return sha, fetched_at

    def fetch(self, source: str, settlement_id: str, url: str) -> FetchResult:
        """Fetch URL from disk cache or live HTTP (single-threaded, polite)."""
        if not self.refresh:
            cached = self._read_cache(source, settlement_id, url)
            if cached is not None:
                return cached

        if self.offline:
            return FetchResult(
                source=source,
                settlement_id=settlement_id,
                url=url,
                state="cache_miss",
                error_detail="Offline mode and cache file not found",
            )

        domain = urlparse(url).netloc.lower()
        if domain in self.blocked_domains:
            return FetchResult(
                source=source,
                settlement_id=settlement_id,
                url=url,
                state="blocked",
                error_detail=f"Domain {domain} halted after prior WAF/CAPTCHA block",
            )

        if self.requests_made >= self.max_requests:
            return FetchResult(
                source=source,
                settlement_id=settlement_id,
                url=url,
                state="http_error",
                error_detail=f"Reached --max-requests limit ({self.max_requests})",
            )

        if self._has_made_live_request:
            lo, hi = self.delay_range
            if hi > 0:
                self._sleep(self._rng.uniform(lo, hi))

        self._has_made_live_request = True
        self.requests_made += 1

        try:
            resp = self._session.get(
                url,
                headers={"User-Agent": self.user_agent},
                timeout=self.timeout_sec,
            )
            if resp.status_code == 429:
                retry_raw = resp.headers.get("Retry-After", "")
                wait_sec = int(retry_raw) if retry_raw.isdigit() else 5
                wait_sec = max(1, min(wait_sec, 60))
                self._sleep(float(wait_sec))
                if self.requests_made < self.max_requests:
                    self.requests_made += 1
                    resp = self._session.get(
                        url,
                        headers={"User-Agent": self.user_agent},
                        timeout=self.timeout_sec,
                    )
        except requests.RequestException as exc:
            return FetchResult(
                source=source,
                settlement_id=settlement_id,
                url=url,
                state="http_error",
                error_detail=str(exc),
            )

        raw_bytes = resp.content
        encoding = detect_html_encoding(raw_bytes, resp.headers.get("Content-Type"))
        sha, fetched_at = self._write_cache(
            source, settlement_id, url, raw_bytes, resp.status_code, encoding
        )

        if is_waf_or_captcha_response(resp.status_code, raw_bytes):
            self.blocked_domains.add(domain)
            return FetchResult(
                source=source,
                settlement_id=settlement_id,
                url=url,
                state="blocked",
                html_bytes=raw_bytes,
                encoding=encoding,
                status_code=resp.status_code,
                sha256=sha,
                fetched_at=fetched_at,
                error_detail=f"Blocked by WAF/CAPTCHA (HTTP {resp.status_code})",
            )

        if resp.status_code >= 400:
            return FetchResult(
                source=source,
                settlement_id=settlement_id,
                url=url,
                state="http_error",
                html_bytes=raw_bytes,
                encoding=encoding,
                status_code=resp.status_code,
                sha256=sha,
                fetched_at=fetched_at,
                error_detail=f"HTTP {resp.status_code}",
            )

        return FetchResult(
            source=source,
            settlement_id=settlement_id,
            url=url,
            state="ok",
            html_bytes=raw_bytes,
            encoding=encoding,
            status_code=resp.status_code,
            sha256=sha,
            fetched_at=fetched_at,
        )

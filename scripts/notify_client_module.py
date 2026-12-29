"""Send updated GPV schedules (gpv/today, gpv/tomorrow) to SvitloSk-2 ingest-schedule."""

from __future__ import annotations

import argparse
import email.utils
import json
import os
import sys
import time
import urllib.error
import urllib.request
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

ALLOWED_KEYS: dict[str, tuple[str, str]] = {
    "gpv/today": ("gpv", "today.json"),
    "gpv/tomorrow": ("gpv", "tomorrow.json"),
}
MAX_PAYLOAD_BYTES = 1_048_576
MAX_RUN_ID_LEN = 128
REQUEST_TIMEOUT_SECONDS = 10.0
RETRY_BACKOFF_SECONDS: tuple[int, ...] = (10, 30, 90)
MAX_RETRY_AFTER_SECONDS = 90.0
NON_RETRYABLE_STATUSES = frozenset({400, 401, 409, 413, 422})

ENV_INGEST_URL = "SVITLOSK2_INGEST_URL"
ENV_INGEST_SECRET = "SVITLOSK2_INGEST_SECRET"


@dataclass(frozen=True)
class DeliveryResult:
    """Outcome of posting a schedule payload to ingest-schedule."""

    ok: bool
    status_code: int | None
    request_id: str | None
    error_code: str | None
    results: list[Any] | None
    attempts: int
    message: str


def validate_keys(keys: Sequence[str]) -> list[str]:
    """Validate that 1-2 unique keys belong to ALLOWED_KEYS."""
    if not keys:
        raise ValueError("At least one dataset key must be provided.")
    validated: list[str] = []
    seen: set[str] = set()
    allowed = ", ".join(sorted(ALLOWED_KEYS))
    for key in keys:
        if key not in ALLOWED_KEYS:
            raise ValueError(f"Unsupported dataset key: {key!r}; allowed: [{allowed}].")
        if key in seen:
            raise ValueError(f"Duplicate dataset key: {key!r}.")
        seen.add(key)
        validated.append(key)
    return validated


def _read_json_object(path: Path, label: str) -> dict[str, Any]:
    if not path.is_file():
        raise ValueError(f"{label} file not found: {path}")
    try:
        raw = path.read_text(encoding="utf-8")
        data = json.loads(raw)
    except (OSError, UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise ValueError(f"Failed to read {label} JSON ({path}): {exc}") from exc
    if not isinstance(data, dict):
        raise ValueError(f"{label} JSON must be an object: {path}")
    return data


def build_payload(
    data_dir: Path,
    keys: Sequence[str],
    *,
    run_id: str | None = None,
    sent_at: datetime | None = None,
) -> dict[str, Any]:
    """Build the ingest-schedule JSON payload from manifest.json and GPV slice files."""
    validated_keys = validate_keys(keys)
    now = sent_at if sent_at is not None else datetime.now(UTC)
    if now.tzinfo is None or now.utcoffset() is None:
        raise ValueError("sent_at must be timezone-aware.")
    sent_at_str = now.isoformat(timespec="seconds")

    resolved_run_id = (run_id or "").strip()
    if not resolved_run_id:
        resolved_run_id = f"local-{now.astimezone(UTC).strftime('%Y%m%dT%H%M%SZ')}"
    if len(resolved_run_id) > MAX_RUN_ID_LEN:
        raise ValueError(f"run_id exceeds maximum length of {MAX_RUN_ID_LEN} characters.")

    manifest = _read_json_object(data_dir / "manifest.json", "manifest")
    manifest_datasets = manifest.get("datasets")
    if not isinstance(manifest_datasets, dict):
        raise ValueError("manifest.json must contain a 'datasets' object.")

    items: list[dict[str, Any]] = []
    for key in validated_keys:
        manifest_entry = manifest_datasets.get(key)
        if not isinstance(manifest_entry, dict):
            raise ValueError(f"Missing manifest entry for dataset {key!r}.")

        content_path = data_dir.joinpath(*ALLOWED_KEYS[key])
        content = _read_json_object(content_path, f"dataset {key}")

        manifest_date = manifest_entry.get("date")
        content_date = content.get("date")
        if not isinstance(manifest_date, str) or not manifest_date:
            raise ValueError(f"Dataset {key!r} manifest.date must be a non-empty string.")
        if manifest_date != content_date:
            raise ValueError(
                f"Dataset {key!r} date mismatch: "
                f"manifest.date={manifest_date!r} != content.date={content_date!r}."
            )

        items.append(
            {
                "key": key,
                "manifest": manifest_entry,
                "content": content,
            }
        )

    return {
        "event": "datasets_updated",
        "sent_at": sent_at_str,
        "run_id": resolved_run_id,
        "datasets": items,
    }


def serialize_payload(payload: Mapping[str, Any]) -> bytes:
    """Serialize payload to compact UTF-8 JSON bytes and enforce the 1 MiB limit."""
    body = json.dumps(payload, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    if len(body) > MAX_PAYLOAD_BYTES:
        raise ValueError(
            f"Serialized payload size ({len(body)} bytes) "
            f"exceeds limit ({MAX_PAYLOAD_BYTES} bytes)."
        )
    return body


def _parse_retry_after(value: str | None, *, now: datetime | None = None) -> float | None:
    """Parse HTTP Retry-After header (seconds or HTTP-date), clamped to [0, 90]."""
    if value is None:
        return None
    stripped = value.strip()
    if not stripped:
        return None
    try:
        seconds = float(stripped)
    except ValueError:
        pass
    else:
        if seconds < 0:
            return None
        return min(seconds, MAX_RETRY_AFTER_SECONDS)

    try:
        target = email.utils.parsedate_to_datetime(stripped)
    except (TypeError, ValueError, IndexError):
        return None
    if target.tzinfo is None:
        target = target.replace(tzinfo=UTC)
    ref = now.astimezone(UTC) if now is not None else datetime.now(UTC)
    delta = (target.astimezone(UTC) - ref).total_seconds()
    return min(max(delta, 0.0), MAX_RETRY_AFTER_SECONDS)


def _redact_secret(text: str, secret: str) -> str:
    """Replace any occurrence of the secret token in text before logging."""
    if not secret:
        return text
    return text.replace(secret, "[REDACTED]")


def _extract_error_meta(raw_body: str) -> tuple[str | None, str | None]:
    """Extract (error_code, request_id) from a JSON error response body when present."""
    if not raw_body:
        return None, None
    try:
        parsed = json.loads(raw_body)
    except json.JSONDecodeError:
        return None, None
    if not isinstance(parsed, dict):
        return None, None

    raw_code = parsed.get("code")
    if not isinstance(raw_code, str) or not raw_code:
        raw_code = parsed.get("error")
    error_code = raw_code if isinstance(raw_code, str) and raw_code else None

    raw_request_id = parsed.get("requestId")
    if not isinstance(raw_request_id, str) or not raw_request_id:
        raw_request_id = parsed.get("request_id")
    request_id = raw_request_id if isinstance(raw_request_id, str) and raw_request_id else None

    return error_code, request_id


def _format_failure_message(
    prefix: str,
    *,
    status_code: int | None,
    error_code: str | None,
    request_id: str | None,
    attempts: int,
    secret: str,
) -> str:
    parts = [prefix]
    if status_code is not None:
        parts.append(f"status={status_code}")
    if error_code is not None:
        parts.append(f"code={error_code}")
    if request_id is not None:
        parts.append(f"requestId={request_id}")
    parts.append(f"attempts={attempts}")
    return _redact_secret(" ".join(parts), secret)


def _read_http_error_body(exc: urllib.error.HTTPError) -> str:
    try:
        data = exc.read()
    except OSError:
        return ""
    finally:
        exc.close()
    if isinstance(data, bytes):
        return data.decode("utf-8", errors="replace")
    return str(data)


def send_payload(
    url: str,
    secret: str,
    body: bytes,
    *,
    timeout: float = REQUEST_TIMEOUT_SECONDS,
    backoff_seconds: Sequence[int] = RETRY_BACKOFF_SECONDS,
    urlopen: Callable[..., Any] = urllib.request.urlopen,
    sleep: Callable[[float], None] = time.sleep,
) -> DeliveryResult:
    """POST payload to ingest-schedule with bounded retries on network, 429, and 5xx errors."""
    request = urllib.request.Request(
        url=url,
        data=body,
        headers={
            "Content-Type": "application/json; charset=utf-8",
            "x-ingest-secret": secret,
            "Accept": "application/json",
        },
        method="POST",
    )

    total_attempts = len(backoff_seconds) + 1
    for attempt_idx in range(total_attempts):
        attempt = attempt_idx + 1
        try:
            with urlopen(request, timeout=timeout) as response:
                status = int(getattr(response, "status", response.getcode()))
                raw_bytes = response.read()
        except urllib.error.HTTPError as exc:
            status = int(exc.code)
            retry_after_header = exc.headers.get("Retry-After") if exc.headers is not None else None
            raw_body = _read_http_error_body(exc)
            error_code, request_id = _extract_error_meta(raw_body)

            is_retryable = status == 429 or 500 <= status <= 599
            if is_retryable and attempt_idx < len(backoff_seconds):
                delay: float = float(backoff_seconds[attempt_idx])
                if status == 429:
                    parsed_delay = _parse_retry_after(retry_after_header)
                    if parsed_delay is not None:
                        delay = parsed_delay
                sleep(delay)
                continue

            if status in NON_RETRYABLE_STATUSES or not is_retryable:
                prefix = "Client module ingest failed (non-retryable)."
            else:
                prefix = "Client module ingest failed after retries."
            return DeliveryResult(
                ok=False,
                status_code=status,
                request_id=request_id,
                error_code=error_code,
                results=None,
                attempts=attempt,
                message=_format_failure_message(
                    prefix,
                    status_code=status,
                    error_code=error_code,
                    request_id=request_id,
                    attempts=attempt,
                    secret=secret,
                ),
            )
        except (urllib.error.URLError, TimeoutError, OSError) as exc:
            if attempt_idx < len(backoff_seconds):
                sleep(float(backoff_seconds[attempt_idx]))
                continue
            reason = exc.reason if isinstance(exc, urllib.error.URLError) else exc
            detail = _redact_secret(str(reason), secret)
            return DeliveryResult(
                ok=False,
                status_code=None,
                request_id=None,
                error_code="network_error",
                results=None,
                attempts=attempt,
                message=_redact_secret(
                    f"Client module ingest network failure after {attempt} attempts: {detail}",
                    secret,
                ),
            )

        raw_text = (
            raw_bytes.decode("utf-8", errors="replace")
            if isinstance(raw_bytes, bytes)
            else str(raw_bytes)
        )
        request_id = None
        results: list[Any] | None = None
        try:
            parsed = json.loads(raw_text) if raw_text else {}
        except json.JSONDecodeError:
            parsed = {}
        if isinstance(parsed, dict):
            raw_req_id = parsed.get("requestId")
            if not isinstance(raw_req_id, str) or not raw_req_id:
                raw_req_id = parsed.get("request_id")
            if isinstance(raw_req_id, str) and raw_req_id:
                request_id = raw_req_id
            raw_results = parsed.get("results")
            if isinstance(raw_results, list):
                results = raw_results

        summary_results = json.dumps(results if results is not None else [], ensure_ascii=False)
        message = _redact_secret(
            f"Client module ingest succeeded: status={status} "
            f"requestId={request_id or 'n/a'} results={summary_results}",
            secret,
        )
        return DeliveryResult(
            ok=True,
            status_code=status,
            request_id=request_id,
            error_code=None,
            results=results,
            attempts=attempt,
            message=message,
        )

    raise AssertionError("Unreachable retry loop termination.")


def _format_dry_run_summary(payload: Mapping[str, Any], body_size: int) -> str:
    datasets = payload.get("datasets", [])
    summaries: list[str] = []
    if isinstance(datasets, list):
        for item in datasets:
            if not isinstance(item, dict):
                continue
            key = item.get("key", "?")
            raw_manifest = item.get("manifest")
            manifest: Mapping[str, Any] = raw_manifest if isinstance(raw_manifest, dict) else {}
            raw_content = item.get("content")
            content: Mapping[str, Any] = raw_content if isinstance(raw_content, dict) else {}
            date_str = manifest.get("date") or content.get("date") or "?"
            revision = content.get("revision", "?")
            summaries.append(f"{key} (date={date_str}, revision={revision})")
    joined = ", ".join(summaries)
    return (
        f"Dry run: run_id={payload.get('run_id')} sent_at={payload.get('sent_at')} "
        f"bytes={body_size} datasets=[{joined}]"
    )


def parse_args(argv: Sequence[str] | None = None) -> argparse.Namespace:
    """Parse CLI arguments."""
    parser = argparse.ArgumentParser(
        description="Notify SvitloSk-2 client module (ingest-schedule) about updated GPV slices."
    )
    parser.add_argument(
        "--data-dir",
        type=Path,
        required=True,
        help="Path to the data directory containing manifest.json and gpv/*.json.",
    )
    parser.add_argument(
        "--keys",
        nargs="+",
        required=True,
        help="Dataset keys to send (allowed: gpv/today, gpv/tomorrow).",
    )
    parser.add_argument(
        "--run-id",
        type=str,
        default=None,
        help="Optional run identifier (up to 128 characters).",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Build and validate the payload without sending an HTTP request.",
    )
    return parser.parse_args(argv)


def main(
    argv: Sequence[str] | None = None,
    *,
    env: Mapping[str, str] | None = None,
    urlopen: Callable[..., Any] = urllib.request.urlopen,
    sleep: Callable[[float], None] = time.sleep,
) -> int:
    """CLI entrypoint returning process exit code."""
    args = parse_args(argv)
    try:
        validated_keys = validate_keys(args.keys)
    except ValueError as exc:
        print(f"::warning::{exc}")
        return 2

    if args.dry_run:
        try:
            payload = build_payload(args.data_dir, validated_keys, run_id=args.run_id)
            body = serialize_payload(payload)
        except ValueError as exc:
            print(f"::warning::{exc}")
            return 2
        print(_format_dry_run_summary(payload, len(body)))
        return 0

    source_env = env if env is not None else os.environ
    ingest_url = source_env.get(ENV_INGEST_URL, "").strip()
    ingest_secret = source_env.get(ENV_INGEST_SECRET, "").strip()

    if not ingest_url:
        print(f"{ENV_INGEST_URL} is not set; skipping client module notification.")
        return 0
    if not ingest_secret:
        print(f"{ENV_INGEST_SECRET} is not set; skipping client module notification.")
        return 0

    try:
        payload = build_payload(args.data_dir, validated_keys, run_id=args.run_id)
        body = serialize_payload(payload)
    except ValueError as exc:
        print(f"::warning::{_redact_secret(str(exc), ingest_secret)}")
        return 2

    result = send_payload(
        ingest_url,
        ingest_secret,
        body,
        urlopen=urlopen,
        sleep=sleep,
    )
    if result.ok:
        print(result.message)
        return 0

    print(f"::warning::{result.message}")
    return 1


if __name__ == "__main__":
    sys.exit(main())

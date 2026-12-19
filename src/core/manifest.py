"""Canonical JSON hashing and dataset manifest builder."""

from __future__ import annotations

import hashlib
import json
from collections.abc import Mapping
from datetime import datetime
from typing import Any

DATA_CONTRACT_MAJOR = 1
DATA_CONTRACT_MINOR = 0

_STATUS_MAP: dict[str, str] = {
    "ok": "ok",
    "initial": "ok",
    "updated": "ok",
    "waiting": "waiting",
    "stale": "stale",
    "expired": "stale",
    "canceled": "canceled",
    "error": "error",
}


def canonical_json_bytes(data: Any) -> bytes:
    """Serialize data to canonical compact UTF-8 JSON without trailing newline."""
    return json.dumps(
        data,
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=False,
    ).encode("utf-8")


def canonical_sha256(data: Any) -> str:
    """Compute lowercase SHA-256 hex digest of canonical JSON representation."""
    return hashlib.sha256(canonical_json_bytes(data)).hexdigest()


def normalize_manifest_status(status: str) -> str:
    """Map dataset or GPV slice status to allowed manifest status enum."""
    normalized = _STATUS_MAP.get(status)
    if normalized is None:
        allowed = ", ".join(sorted(_STATUS_MAP))
        raise ValueError(f"Unsupported slice status for manifest: {status!r}; allowed: [{allowed}]")
    return normalized


def build_manifest(
    datasets: Mapping[str, tuple[str, Mapping[str, Any]]],
    generated_at: datetime,
) -> dict[str, Any]:
    """Build data/manifest.json payload from (path, dataset_payload) entries."""
    if generated_at.tzinfo is None or generated_at.utcoffset() is None:
        raise ValueError("generated_at must be timezone-aware")

    entries: dict[str, dict[str, Any]] = {}
    for key in sorted(datasets):
        path, payload = datasets[key]
        entries[key] = {
            "path": path,
            "schema_version": str(payload.get("schema_version", "1.0")),
            "sha256": canonical_sha256(payload),
            "generated_at": str(payload["generated_at"]),
            "date": payload.get("date"),
            "status": normalize_manifest_status(str(payload["status"])),
        }

    return {
        "schema_version": "1.0",
        "data_contract": {
            "major": DATA_CONTRACT_MAJOR,
            "minor": DATA_CONTRACT_MINOR,
        },
        "generated_at": generated_at.isoformat(timespec="seconds"),
        "datasets": entries,
    }

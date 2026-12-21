"""Atomic file persistence, deterministic gzip archiving, and manifest refresh."""

from __future__ import annotations

import gzip
import json
import os
import tempfile
from collections.abc import Mapping
from datetime import datetime
from pathlib import Path
from typing import Any

from src.core.clock import ensure_aware
from src.core.manifest import build_manifest, canonical_json_bytes

SHOWCASE_DATASETS: tuple[tuple[str, str, tuple[str, str]], ...] = (
    ("emergency/today", "emergency", ("emergency", "today.json")),
    ("emergency/tomorrow", "emergency", ("emergency", "tomorrow.json")),
    ("planned/today", "planned", ("planned", "today.json")),
    ("planned/tomorrow", "planned", ("planned", "tomorrow.json")),
    ("planned/upcoming", "planned", ("planned", "upcoming.json")),
    ("gpv/today", "gpv", ("gpv", "today.json")),
    ("gpv/tomorrow", "gpv", ("gpv", "tomorrow.json")),
    ("stats/daily", "stats", ("stats", "daily.json")),
    ("stats/weekly", "stats", ("stats", "weekly.json")),
    ("stats/ops-weekly", "stats", ("stats", "ops-weekly.json")),
    ("subqueues/tree", "subqueues", ("subqueues", "tree.json")),
    ("subqueues/registry", "subqueues", ("subqueues", "registry.json")),
    ("subqueues/changes", "subqueues", ("subqueues", "changes.json")),
)


def atomic_write_bytes(path: Path, data: bytes) -> None:
    """Write bytes atomically via same-directory temp file, fsync, and os.replace."""
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(
        dir=path.parent,
        prefix=f".{path.name}.",
        suffix=".tmp",
    )
    tmp_path = Path(tmp_name)
    try:
        with os.fdopen(fd, "wb") as handle:
            handle.write(data)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(tmp_path, path)
    except BaseException:
        tmp_path.unlink(missing_ok=True)
        raise


def atomic_write_json(path: Path, payload: Any, *, indent: int = 2) -> None:
    """Serialize payload as UTF-8 LF JSON and write atomically."""
    encoded = (json.dumps(payload, indent=indent, ensure_ascii=False) + "\n").encode("utf-8")
    atomic_write_bytes(path, encoded)


def read_json(path: Path) -> Any | None:
    """Read and parse a UTF-8 JSON file, returning None if it does not exist."""
    if not path.is_file():
        return None
    return json.loads(path.read_text(encoding="utf-8"))


def _strip_ignored(payload: Mapping[str, Any], ignore_keys: frozenset[str]) -> dict[str, Any]:
    return {k: v for k, v in payload.items() if k not in ignore_keys}


def write_json_if_changed(
    path: Path,
    payload: Mapping[str, Any],
    *,
    ignore_keys: frozenset[str] = frozenset({"generated_at"}),
) -> bool:
    """Write JSON atomically only when semantic payload differs from existing file."""
    try:
        existing = read_json(path)
    except json.JSONDecodeError:
        existing = None
    if isinstance(existing, Mapping):
        prev_bytes = canonical_json_bytes(_strip_ignored(existing, ignore_keys))
        next_bytes = canonical_json_bytes(_strip_ignored(payload, ignore_keys))
        if prev_bytes == next_bytes:
            return False
    atomic_write_json(path, payload)
    return True


def write_gzip_bytes(path: Path, data: bytes) -> None:
    """Compress bytes deterministically (mtime=0) and write atomically."""
    compressed = gzip.compress(data, compresslevel=6, mtime=0)
    atomic_write_bytes(path, compressed)


def read_gzip_bytes(path: Path) -> bytes | None:
    """Decompress a .gz file, returning None if missing."""
    if not path.is_file():
        return None
    return gzip.decompress(path.read_bytes())


def write_gzip_json(path: Path, payload: Any, *, indent: int = 2) -> None:
    """Serialize JSON with UTF-8 LF and write atomically as deterministic gzip."""
    encoded = (json.dumps(payload, indent=indent, ensure_ascii=False) + "\n").encode("utf-8")
    write_gzip_bytes(path, encoded)


def read_gzip_json(path: Path) -> Any | None:
    """Read and parse a .json.gz file, returning None if missing."""
    raw = read_gzip_bytes(path)
    if raw is None:
        return None
    return json.loads(raw.decode("utf-8"))


def refresh_manifest(data_dir: Path, generated_at: datetime) -> dict[str, Any]:
    """Rebuild data/manifest.json from present showcase JSON files."""
    aware_now = ensure_aware(generated_at)
    datasets: dict[str, tuple[str, Mapping[str, Any]]] = {}
    for key, _dataset_kind, rel_parts in SHOWCASE_DATASETS:
        file_path = data_dir.joinpath(*rel_parts)
        payload = read_json(file_path)
        if isinstance(payload, Mapping):
            datasets[key] = (f"data/{'/'.join(rel_parts)}", payload)

    manifest = build_manifest(datasets, aware_now)
    manifest_path = data_dir / "manifest.json"
    write_json_if_changed(manifest_path, manifest, ignore_keys=frozenset({"generated_at"}))
    return manifest

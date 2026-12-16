"""Load, generate, and validate the 67-settlement sources-map.yaml configuration."""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any

import yaml

from tools.street_verifier.models import SettlementSourceConfig, SourceTarget

ROOT = Path(__file__).resolve().parent.parent.parent
DEFAULT_PROFILE_PATH = ROOT / "data" / "reference" / "community-profile.json"
DEFAULT_OVERLAY_PATH = (
    ROOT / "data" / "reference" / "subqueues_rules" / "settlement-overlay.json"
)
DEFAULT_MAP_PATH = Path(__file__).resolve().parent / "sources-map.yaml"

# KMU Resolution No. 55 (2010-01-27) transliteration table for Ukrainian -> Latin slugs
_KMU_FIRST_CHAR: dict[str, str] = {
    "є": "ye",
    "ї": "yi",
    "й": "y",
    "ю": "yu",
    "я": "ya",
}
_KMU_TABLE: dict[str, str] = {
    "а": "a",
    "б": "b",
    "в": "v",
    "г": "h",
    "ґ": "g",
    "д": "d",
    "е": "e",
    "є": "ie",
    "ж": "zh",
    "з": "z",
    "и": "y",
    "і": "i",
    "ї": "i",
    "й": "i",
    "к": "k",
    "л": "l",
    "м": "m",
    "н": "n",
    "о": "o",
    "п": "p",
    "р": "r",
    "с": "s",
    "т": "t",
    "у": "u",
    "ф": "f",
    "х": "kh",
    "ц": "ts",
    "ч": "ch",
    "ш": "sh",
    "щ": "shch",
    "ь": "",
    "ю": "iu",
    "я": "ia",
}


def transliterate_kmu2010(text: str) -> str:
    """Transliterate Ukrainian settlement name to a URL slug via KMU-2010 rules."""
    cleaned = text.strip().lower().replace("'", "").replace("’", "").replace("ʼ", "")
    words = re.split(r"[\s]+", cleaned)
    out_words: list[str] = []
    for word in words:
        parts = word.split("-")
        out_parts: list[str] = []
        for part in parts:
            if not part:
                continue
            chars: list[str] = []
            for idx, ch in enumerate(part):
                if idx == 0 and ch in _KMU_FIRST_CHAR:
                    chars.append(_KMU_FIRST_CHAR[ch])
                elif idx > 0 and ch == "г" and part[idx - 1] == "з":
                    chars.append("gh")
                elif ch in _KMU_TABLE:
                    chars.append(_KMU_TABLE[ch])
                elif ch.isascii() and ch.isalnum():
                    chars.append(ch)
            out_parts.append("".join(chars))
        out_words.append("-".join(p for p in out_parts if p))
    return "-".join(w for w in out_words if w)


def _iter_profile_settlements(profile_data: dict[str, Any]) -> list[dict[str, Any]]:
    settlements: list[dict[str, Any]] = [profile_data["administrative_center"]]
    for okrug in profile_data.get("starostynski_okruhy", []):
        ok_id = okrug.get("okrug_id")
        for s in okrug.get("settlements", []):
            item = dict(s)
            item["_okrug_id"] = ok_id
            settlements.append(item)
    return settlements


def _parse_source_target(raw: Any) -> SourceTarget | None:
    if not isinstance(raw, dict) or not raw.get("url"):
        return None
    return SourceTarget(
        url=str(raw["url"]),
        expected_katottg=(
            str(raw["expected_katottg"]) if raw.get("expected_katottg") else None
        ),
        expected_index=str(raw["expected_index"]) if raw.get("expected_index") else None,
        expected_region_hint=(
            str(raw["expected_region_hint"]) if raw.get("expected_region_hint") else None
        ),
    )


def load_sources_map(map_path: Path = DEFAULT_MAP_PATH) -> list[SettlementSourceConfig]:
    """Load settlement source mapping from YAML."""
    raw = yaml.safe_load(map_path.read_text(encoding="utf-8"))
    if not isinstance(raw, list):
        raise ValueError(f"Expected YAML list in {map_path}")

    entries: list[SettlementSourceConfig] = []
    for item in raw:
        if not isinstance(item, dict):
            raise ValueError(f"Invalid mapping item in {map_path}: {item!r}")
        sources = item.get("sources") or {}
        entries.append(
            SettlementSourceConfig(
                settlement_id=str(item["settlement_id"]),
                display_name=str(item["display_name"]),
                okrug_id=str(item["okrug_id"]) if item.get("okrug_id") else None,
                ambiguous_in_rem=bool(item.get("ambiguous_in_rem", False)),
                kadastrovakarta=_parse_source_target(sources.get("kadastrovakarta")),
                postcode_in_ua=_parse_source_target(sources.get("postcode_in_ua")),
            )
        )
    return entries


def validate_sources_map(
    entries: list[SettlementSourceConfig],
    *,
    profile_path: Path = DEFAULT_PROFILE_PATH,
    overlay_path: Path = DEFAULT_OVERLAY_PATH,
) -> list[str]:
    """Validate 67/67 coverage, uniqueness, KATOTTG anchors, and homonym flags."""
    errors: list[str] = []
    profile_data = json.loads(profile_path.read_text(encoding="utf-8"))
    overlay_data = json.loads(overlay_path.read_text(encoding="utf-8"))

    profile_settlements = _iter_profile_settlements(profile_data)
    expected_ids = {str(s["settlement_id"]) for s in profile_settlements}
    ambiguous_ids = {
        str(item["settlement_id"])
        for item in overlay_data.get("settlements", [])
        if item.get("ambiguous_in_rem") is True
    }

    seen_ids: set[str] = set()
    for entry in entries:
        sid = entry.settlement_id
        if sid in seen_ids:
            errors.append(f"Duplicate settlement_id: {sid}")
        seen_ids.add(sid)
        if entry.kadastrovakarta is None:
            errors.append(f"Missing kadastrovakarta source for {sid} ({entry.display_name})")
        elif entry.kadastrovakarta.expected_katottg != sid:
            errors.append(
                f"expected_katottg mismatch for {sid}: {entry.kadastrovakarta.expected_katottg!r}"
            )
        if entry.postcode_in_ua is None:
            errors.append(f"Missing postcode_in_ua source for {sid} ({entry.display_name})")
        elif not entry.postcode_in_ua.expected_region_hint:
            errors.append(f"Missing expected_region_hint for {sid} ({entry.display_name})")

        expected_amb = sid in ambiguous_ids
        if entry.ambiguous_in_rem != expected_amb:
            errors.append(
                f"ambiguous_in_rem mismatch for {sid}: {entry.ambiguous_in_rem} != {expected_amb}"
            )

    if len(entries) != 67:
        errors.append(f"Expected 67 settlements, got {len(entries)}")
    missing = sorted(expected_ids - seen_ids)
    extra = sorted(seen_ids - expected_ids)
    if missing:
        errors.append(f"Missing settlements from map: {missing}")
    if extra:
        errors.append(f"Unknown settlements in map: {extra}")
    return errors


def build_sources_map_data(
    *,
    profile_path: Path = DEFAULT_PROFILE_PATH,
    overlay_path: Path = DEFAULT_OVERLAY_PATH,
    kadastrovakarta_urls: dict[str, str] | None = None,
    postcode_urls: dict[str, str] | None = None,
) -> list[dict[str, Any]]:
    """Build YAML-serializable 67-settlement sources-map structure."""
    profile_data = json.loads(profile_path.read_text(encoding="utf-8"))
    overlay_data = json.loads(overlay_path.read_text(encoding="utf-8"))
    ambiguous_ids = {
        str(item["settlement_id"])
        for item in overlay_data.get("settlements", [])
        if item.get("ambiguous_in_rem") is True
    }
    k_overrides = kadastrovakarta_urls or {}
    p_overrides = postcode_urls or {}

    rows: list[dict[str, Any]] = []
    for s in _iter_profile_settlements(profile_data):
        sid = str(s["settlement_id"])
        name = str(s["name"])
        prefix = str(s["prefix"])
        display_name = f"{prefix} {name}"
        okrug_id = s.get("_okrug_id")
        is_city = s.get("unit_type") == "administrative_center" or prefix == "м."
        slug = transliterate_kmu2010(name)
        default_k_url = (
            f"https://kadastrovakarta.com.ua/{'cities' if is_city else 'villages'}"
            f"/khmelnytska/khmelnytskyy/starokostyantynivska/{slug}"
        )
        k_url = k_overrides.get(display_name, default_k_url)

        sources: dict[str, Any] = {
            "kadastrovakarta": {
                "url": k_url,
                "expected_katottg": sid,
            }
        }
        p_url = p_overrides.get(name) or p_overrides.get(display_name)
        if p_url:
            sources["postcode_in_ua"] = {
                "url": p_url,
                "expected_region_hint": "Старокостянтинівська ТГ",
            }
        rows.append(
            {
                "settlement_id": sid,
                "display_name": display_name,
                "okrug_id": okrug_id,
                "ambiguous_in_rem": sid in ambiguous_ids,
                "sources": sources,
            }
        )
    return rows

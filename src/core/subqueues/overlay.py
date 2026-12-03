"""Base + Overlay reference loader and deterministic rules hashing for subqueues."""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from src.core.community import CommunityIndex
from src.core.houses import HouseRules
from src.core.manifest import canonical_json_bytes
from src.core.normalize import AddressNormalizer


@dataclass(frozen=True, slots=True)
class SettlementOverlayEntry:
    """Manual REM disambiguation policy for a community settlement."""

    settlement_id: str
    display_name: str
    ambiguous_in_rem: bool
    note: str = ""


@dataclass(frozen=True, slots=True)
class SubqueuesOverlay:
    """Combined Base + Overlay ruleset loaded from main/data/reference."""

    community_index: CommunityIndex
    normalizer: AddressNormalizer
    house_rules: HouseRules
    settlement_overlay: dict[str, SettlementOverlayEntry]
    rules_sha256: str

    def is_ambiguous_in_rem(self, settlement_id: str) -> bool:
        """Return True if the settlement shares a name with foreign settlements in REM-12."""
        entry = self.settlement_overlay.get(settlement_id)
        return entry.ambiguous_in_rem if entry is not None else False

    @classmethod
    def from_directories(cls, reference_dir: Path, overlay_dir: Path) -> SubqueuesOverlay:
        """Load Base and Overlay JSON files and verify 67/67 settlement coverage."""
        profile_path = reference_dir / "community-profile.json"
        rules_path = reference_dir / "address-rules.json"
        exclusions_path = reference_dir / "exclusions.json"
        settlement_overlay_path = overlay_dir / "settlement-overlay.json"
        house_rules_path = overlay_dir / "house-rules.json"

        profile_data = _load_json_dict(profile_path)
        address_rules_data = _load_json_dict(rules_path)
        exclusions_data = _load_json_dict(exclusions_path)
        overlay_data = _load_json_dict(settlement_overlay_path)
        house_rules_data = _load_json_dict(house_rules_path)

        community_index = CommunityIndex.from_dict(profile_data)
        normalizer = AddressNormalizer.from_dicts(
            community_index=community_index,
            rules_data=address_rules_data,
            exclusions_data=exclusions_data,
        )
        house_rules = HouseRules.from_dict(house_rules_data)

        settlements_map: dict[str, SettlementOverlayEntry] = {}
        for item in overlay_data.get("settlements", []):
            sid = str(item["settlement_id"])
            settlements_map[sid] = SettlementOverlayEntry(
                settlement_id=sid,
                display_name=str(item["display_name"]),
                ambiguous_in_rem=bool(item.get("ambiguous_in_rem", False)),
                note=str(item.get("note", "")),
            )

        missing_ids = sorted(set(community_index.settlement_by_id) - set(settlements_map))
        if missing_ids:
            raise ValueError(
                f"settlement-overlay.json missing community settlement_ids: {missing_ids}"
            )

        rules_bundle = {
            "community_profile": profile_data,
            "address_rules": address_rules_data,
            "exclusions": exclusions_data,
            "settlement_overlay": overlay_data,
            "house_rules": house_rules_data,
        }
        rules_sha256 = hashlib.sha256(canonical_json_bytes(rules_bundle)).hexdigest()

        return cls(
            community_index=community_index,
            normalizer=normalizer,
            house_rules=house_rules,
            settlement_overlay=settlements_map,
            rules_sha256=rules_sha256,
        )


def _load_json_dict(path: Path) -> dict[str, Any]:
    if not path.is_file():
        raise FileNotFoundError(f"Required subqueues reference file not found: {path}")
    loaded = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(loaded, dict):
        raise ValueError(f"Expected JSON object in {path}")
    return loaded

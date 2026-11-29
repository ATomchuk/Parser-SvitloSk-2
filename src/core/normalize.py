"""Editorial exclusions, address rules, house normalization, and provenance."""

from __future__ import annotations

import json
import re
import unicodedata
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from src.core.community import (
    CommunityIndex,
    canonicalize_street_prefix,
    normalize_lookup_text,
)

_TECH_HOUSE_TOKEN_RE = re.compile(
    r"\b(?:оп\.?\s*\d+(?:/\d+)?|опора\s*\d+(?:/\d+)?)\b",
    re.IGNORECASE,
)

# Suffix letter after leading digits (e.g. "12-а", "12 a", "10 і", "9а/1")
# Negative lookahead avoids touching building markers like "93 к.5".
_LETTER_SUFFIX_RE = re.compile(
    r"^(\d+)[\s-]*([a-zа-яєіїґ])(?!\s*\.)(?=$|/)",
    re.IGNORECASE,
)
_AMBIGUOUS_RANGE_RE = re.compile(r"^\d+\s*-\s*\d+$")
_NAT_SORT_TOKEN_RE = re.compile(r"(\d+)")

_LATIN_TO_CYR_UPPER: dict[str, str] = {
    "A": "А",
    "B": "В",
    "C": "С",
    "E": "Е",
    "H": "Н",
    "I": "І",
    "K": "К",
    "M": "М",
    "O": "О",
    "P": "Р",
    "T": "Т",
    "X": "Х",
}


@dataclass(frozen=True, slots=True)
class EditorialRule:
    rule_id: str
    settlement_id: str | None
    rule_type: str
    source_text: str
    target_text: str
    note: str = ""


@dataclass(frozen=True, slots=True)
class Transformation:
    rule: str
    from_value: str | None
    to_value: str | None

    def to_dict(self) -> dict[str, str | None]:
        return {
            "rule": self.rule,
            "from": self.from_value,
            "to": self.to_value,
        }


@dataclass(frozen=True, slots=True)
class NormalizedAddress:
    street: str
    houses: tuple[str, ...]
    houses_display: str
    address_status: str
    raw_street: str | None
    transformations: tuple[Transformation, ...]

    def to_dict(self) -> dict[str, Any]:
        return {
            "street": self.street,
            "houses": list(self.houses),
            "houses_display": self.houses_display,
            "address_status": self.address_status,
            "raw_street": self.raw_street,
            "transformations": [t.to_dict() for t in self.transformations],
        }


def _clean_house_letter(letter: str) -> str:
    up = letter.upper()
    return _LATIN_TO_CYR_UPPER.get(up, up)


def _natural_sort_key(house: str) -> tuple[tuple[int, int | str], ...]:
    parts = _NAT_SORT_TOKEN_RE.split(house)
    key: list[tuple[int, int | str]] = []
    for part in parts:
        if not part:
            continue
        if part.isdigit():
            key.append((0, int(part)))
        else:
            key.append((1, part.lower()))
    return tuple(key)


def normalize_houses(raw_houses: str) -> tuple[list[str], str, bool]:
    """Normalize REM house list string into (houses, houses_display, has_ambiguous_range)."""
    if not raw_houses or not raw_houses.strip():
        return [], "", False

    text = unicodedata.normalize("NFC", raw_houses)
    text = re.sub(r"[’ʼ‘`]", "'", text)
    text = re.sub(r"[—–−]", "-", text)
    text = _TECH_HOUSE_TOKEN_RE.sub("", text)

    seen: set[str] = set()
    normalized: list[str] = []
    has_ambiguous_range = False

    for chunk in re.split(r"[,;]+", text):
        token = re.sub(r"\s+", " ", chunk).strip()
        if not token:
            continue
        if _AMBIGUOUS_RANGE_RE.match(token):
            compact_range = re.sub(r"\s*-\s*", "-", token)
            has_ambiguous_range = True
            item = compact_range
        else:
            item = _LETTER_SUFFIX_RE.sub(
                lambda m: f"{m.group(1)}{_clean_house_letter(m.group(2))}",
                token,
            )
            item = re.sub(r"\s*/\s*", "/", item)

        if item and item not in seen:
            seen.add(item)
            normalized.append(item)

    normalized.sort(key=_natural_sort_key)
    return normalized, ", ".join(normalized), has_ambiguous_range


class AddressNormalizer:
    """Applies exclusions -> editorial rules -> community index -> house normalization."""

    def __init__(
        self,
        *,
        community_index: CommunityIndex,
        rules: list[EditorialRule],
        global_exclusion_patterns: list[str],
        by_settlement_exclusions: dict[str, list[str]],
    ) -> None:
        self.community_index = community_index
        self._global_exclusions = [re.compile(p, re.IGNORECASE) for p in global_exclusion_patterns]
        self._by_settlement_exclusions: dict[str, list[re.Pattern[str]]] = {
            sid: [re.compile(p, re.IGNORECASE) for p in pats]
            for sid, pats in by_settlement_exclusions.items()
        }

        self._move_rules: dict[tuple[str | None, str], EditorialRule] = {}
        self._rename_rules: dict[tuple[str | None, str], EditorialRule] = {}
        for rule in rules:
            key = (rule.settlement_id, normalize_lookup_text(rule.source_text))
            if rule.rule_type == "move_to_settlement":
                self._move_rules[key] = rule
            elif rule.rule_type == "rename":
                self._rename_rules[key] = rule

    @classmethod
    def from_dicts(
        cls,
        *,
        community_index: CommunityIndex,
        rules_data: dict[str, Any],
        exclusions_data: dict[str, Any],
    ) -> AddressNormalizer:
        rules = [
            EditorialRule(
                rule_id=str(r["id"]),
                settlement_id=r.get("settlement_id"),
                rule_type=str(r["type"]),
                source_text=str(r["from"]),
                target_text=str(r["to"]),
                note=str(r.get("note", "")),
            )
            for r in rules_data.get("rules", [])
        ]
        by_settlement = {
            str(item["settlement_id"]): [str(p) for p in item["patterns"]]
            for item in exclusions_data.get("by_settlement", [])
        }
        return cls(
            community_index=community_index,
            rules=rules,
            global_exclusion_patterns=[str(p) for p in exclusions_data.get("global_patterns", [])],
            by_settlement_exclusions=by_settlement,
        )

    @classmethod
    def from_files(
        cls,
        *,
        community_index: CommunityIndex,
        rules_path: Path,
        exclusions_path: Path,
    ) -> AddressNormalizer:
        rules_data = json.loads(rules_path.read_text(encoding="utf-8"))
        exclusions_data = json.loads(exclusions_path.read_text(encoding="utf-8"))
        return cls.from_dicts(
            community_index=community_index,
            rules_data=rules_data,
            exclusions_data=exclusions_data,
        )

    def is_excluded(self, settlement_id: str, raw_street: str) -> bool:
        cleaned = re.sub(r"\s+", " ", unicodedata.normalize("NFC", raw_street)).strip()
        if not cleaned:
            return True
        if any(pat.search(cleaned) for pat in self._global_exclusions):
            return True
        return any(
            pat.search(cleaned) for pat in self._by_settlement_exclusions.get(settlement_id, [])
        )

    def _resolve_target_settlement(self, target: str) -> str:
        if target in self.community_index.settlement_by_id:
            return target
        matched = self.community_index.match_settlement(target)
        if matched is not None:
            return matched.settlement_id
        raise ValueError(f"Unknown target settlement in move_to_settlement rule: {target!r}")

    def normalize_address(
        self,
        settlement_id: str,
        raw_street: str,
        raw_houses: str = "",
    ) -> tuple[str, NormalizedAddress] | None:
        """Clean and verify a raw street + houses row. Returns None if excluded."""
        orig_clean = re.sub(
            r"\s+",
            " ",
            unicodedata.normalize("NFC", raw_street),
        ).strip()
        if self.is_excluded(settlement_id, orig_clean):
            return None

        target_settlement_id = settlement_id
        candidate_street = orig_clean
        transformations: list[Transformation] = []
        moved = False

        # 1. Check move_to_settlement rule (exact or prefixed)
        cand_key = normalize_lookup_text(candidate_street)
        move_rule = self._move_rules.get((settlement_id, cand_key)) or self._move_rules.get(
            (None, cand_key)
        )
        if move_rule is not None:
            new_sid = self._resolve_target_settlement(move_rule.target_text)
            if new_sid != target_settlement_id:
                transformations.append(
                    Transformation(
                        rule="move_to_settlement",
                        from_value=target_settlement_id,
                        to_value=new_sid,
                    )
                )
                target_settlement_id = new_sid
                moved = True
                if self.is_excluded(target_settlement_id, candidate_street):
                    return None

        # 2. Check rename rule (in target settlement or global)
        rename_key = normalize_lookup_text(candidate_street)
        rename_rule = self._rename_rules.get(
            (target_settlement_id, rename_key)
        ) or self._rename_rules.get((None, rename_key))
        if rename_rule is not None:
            transformations.append(
                Transformation(
                    rule="rename",
                    from_value=candidate_street,
                    to_value=rename_rule.target_text,
                )
            )
            candidate_street = rename_rule.target_text

        # 3. Houses normalization
        houses, houses_display, has_ambiguous_range = normalize_houses(raw_houses)

        # 4. Community street verification
        record = self.community_index.match_street(target_settlement_id, candidate_street)
        if record is not None:
            canonical_street = record.full_name
            if moved:
                address_status = "moved"
            elif has_ambiguous_range:
                address_status = "ambiguous_range"
            else:
                address_status = "verified"
        else:
            canonical_street = canonicalize_street_prefix(candidate_street)
            address_status = "unverified_street"

        raw_street_out = orig_clean if orig_clean != canonical_street else None

        return target_settlement_id, NormalizedAddress(
            street=canonical_street,
            houses=tuple(houses),
            houses_display=houses_display,
            address_status=address_status,
            raw_street=raw_street_out,
            transformations=tuple(transformations),
        )

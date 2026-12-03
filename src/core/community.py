"""In-memory community profile index and territorial matching."""

from __future__ import annotations

import json
import re
import unicodedata
from dataclasses import dataclass
from pathlib import Path
from typing import Any

_PREFIX_PATTERNS: list[tuple[re.Pattern[str], str]] = [
    (re.compile(r"^(?:вулиця\s+|вул\.\s*|вул\s+)", re.IGNORECASE), "вул."),
    (re.compile(r"^(?:провулок\s+|пров\.\s*|пров\s+|пр-к\s+)", re.IGNORECASE), "пров."),
    (re.compile(r"^(?:проспект\s+|просп\.\s*|просп\s+|пр-т\s+|пр\.\s*)", re.IGNORECASE), "просп."),
    (re.compile(r"^(?:площа\s+|пл\.\s*|пл\s+|майдан\s+)", re.IGNORECASE), "пл."),
    (re.compile(r"^(?:бульвар|б-р)\s+", re.IGNORECASE), "б-р"),
    (re.compile(r"^(?:набережна\s+|наб\.\s*|наб\s+)", re.IGNORECASE), "наб."),
    (re.compile(r"^(?:тупик\s+|туп\.\s*|туп\s+)", re.IGNORECASE), "туп."),
    (re.compile(r"^(?:шосе)\s+", re.IGNORECASE), "шосе"),
    (re.compile(r"^(?:алея)\s+", re.IGNORECASE), "алея"),
    (re.compile(r"^(?:урочище)\s+", re.IGNORECASE), "урочище"),
]

_CITY_TAG_RE = re.compile(r"^(.*?)\(([^()]+)\)\s*$")
_SETTLEMENT_PREFIX_RE = re.compile(
    r"^(?:місто|село|селище|смт|м\.|с\.|с-ще)\s+",
    re.IGNORECASE,
)


def normalize_lookup_text(text: str) -> str:
    """Normalize Ukrainian text for deterministic dictionary lookups."""
    s = unicodedata.normalize("NFC", text)
    s = re.sub(r"[’ʼ‘`]", "'", s)
    s = re.sub(r"[—–−]", "-", s)
    s = s.replace("ё", "е").replace("Ё", "Е")
    s = re.sub(r"\s+", " ", s).strip().lower()
    return s


def canonicalize_street_prefix(text: str) -> str:
    """Clean punctuation/whitespace and standardize common street type prefixes."""
    s = unicodedata.normalize("NFC", text)
    s = re.sub(r"[’ʼ‘`]", "'", s)
    s = re.sub(r"[—–−]", "-", s)
    s = s.replace("ё", "е").replace("Ё", "Е")
    s = re.sub(r"\s+", " ", s).strip()
    for pat, abbr in _PREFIX_PATTERNS:
        m = pat.match(s)
        if m:
            rest = s[m.end() :].strip()
            return f"{abbr} {rest}" if rest else abbr
    return s


def parse_city_cell(raw_city: str) -> tuple[str, str | None]:
    """Split '<p class=\"city\">' text into (settlement_text, optional community_tag)."""
    cleaned = re.sub(r"\s+", " ", unicodedata.normalize("NFC", raw_city)).strip()
    m = _CITY_TAG_RE.match(cleaned)
    if m:
        return m.group(1).strip(), m.group(2).strip()
    return cleaned, None


@dataclass(frozen=True, slots=True)
class StreetRecord:
    street_type: str
    name: str
    full_name: str
    verification: str
    sources: tuple[str, ...]
    raw_variants: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class SettlementRecord:
    settlement_id: str
    settlement_type: str
    prefix: str
    name: str
    unit_type: str
    okrug_id: str | None
    okrug_name: str | None
    aliases: tuple[str, ...]
    streets: tuple[StreetRecord, ...]

    @property
    def display_name(self) -> str:
        return f"{self.prefix} {self.name}"

    def to_territory_dict(self, community_id: str) -> dict[str, Any]:
        return {
            "community_id": community_id,
            "unit_type": self.unit_type,
            "okrug_id": self.okrug_id,
            "okrug_name": self.okrug_name,
            "settlement_id": self.settlement_id,
            "settlement": self.display_name,
        }


class CommunityIndex:
    """Fast O(1) lookup index over community-profile.json."""

    def __init__(
        self,
        *,
        community_id: str,
        community_name: str,
        oblenergo_rem_id: int,
        oblenergo_community_tag: str,
        settlements: list[SettlementRecord],
    ) -> None:
        self.community_id = community_id
        self.community_name = community_name
        self.oblenergo_rem_id = oblenergo_rem_id
        self.oblenergo_community_tag = oblenergo_community_tag
        self._normalized_tag = normalize_lookup_text(oblenergo_community_tag)

        self.settlement_by_id: dict[str, SettlementRecord] = {}
        self.settlement_by_alias: dict[str, SettlementRecord] = {}
        self.streets_by_settlement_key: dict[tuple[str, str], StreetRecord] = {}
        bare_candidates: dict[tuple[str, str], list[StreetRecord]] = {}

        for settlement in settlements:
            sid = settlement.settlement_id
            self.settlement_by_id[sid] = settlement

            alias_keys = {
                normalize_lookup_text(settlement.name),
                normalize_lookup_text(settlement.display_name),
                *(normalize_lookup_text(a) for a in settlement.aliases),
            }
            for akey in alias_keys:
                if akey:
                    self.settlement_by_alias[akey] = settlement

            for street in settlement.streets:
                keys = {
                    normalize_lookup_text(street.full_name),
                    *(normalize_lookup_text(v) for v in street.raw_variants),
                }
                for key in keys:
                    if key:
                        self.streets_by_settlement_key[(sid, key)] = street

                bare_key = normalize_lookup_text(street.name)
                if bare_key:
                    bare_candidates.setdefault((sid, bare_key), []).append(street)

        # Register bare street names (without type prefix) only when unambiguous in settlement
        for (sid, bare_key), matches in bare_candidates.items():
            if len(matches) == 1 and (sid, bare_key) not in self.streets_by_settlement_key:
                self.streets_by_settlement_key[(sid, bare_key)] = matches[0]

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> CommunityIndex:
        community = data["community"]
        settlements: list[SettlementRecord] = []

        def _parse_settlement(
            raw: dict[str, Any],
            *,
            unit_type: str,
            okrug_id: str | None,
            okrug_name: str | None,
        ) -> SettlementRecord:
            streets = tuple(
                StreetRecord(
                    street_type=str(st["type"]),
                    name=str(st["name"]),
                    full_name=str(st["full_name"]),
                    verification=str(st["verification"]),
                    sources=tuple(str(s) for s in st["sources"]),
                    raw_variants=tuple(str(v) for v in st["raw_variants"]),
                )
                for st in raw.get("streets", [])
            )
            return SettlementRecord(
                settlement_id=str(raw["settlement_id"]),
                settlement_type=str(raw["type"]),
                prefix=str(raw["prefix"]),
                name=str(raw["name"]),
                unit_type=unit_type,
                okrug_id=okrug_id,
                okrug_name=okrug_name,
                aliases=tuple(str(a) for a in raw.get("aliases", [])),
                streets=streets,
            )

        settlements.append(
            _parse_settlement(
                data["administrative_center"],
                unit_type="administrative_center",
                okrug_id=None,
                okrug_name=None,
            )
        )
        for okrug in data.get("starostynski_okruhy", []):
            ok_id = str(okrug["okrug_id"])
            ok_name = str(okrug["name"])
            for raw_s in okrug.get("settlements", []):
                settlements.append(
                    _parse_settlement(
                        raw_s,
                        unit_type="starostynskyi_okrug",
                        okrug_id=ok_id,
                        okrug_name=ok_name,
                    )
                )

        return cls(
            community_id=str(community["community_id"]),
            community_name=str(community["name"]),
            oblenergo_rem_id=int(community["oblenergo_rem_id"]),
            oblenergo_community_tag=str(community["oblenergo_community_tag"]),
            settlements=settlements,
        )

    @classmethod
    def from_file(cls, path: Path) -> CommunityIndex:
        data = json.loads(path.read_text(encoding="utf-8"))
        return cls.from_dict(data)

    def match_settlement(self, raw_city: str) -> SettlementRecord | None:
        """Match raw source city cell to a community settlement, rejecting other communities."""
        settlement_text, tag = parse_city_cell(raw_city)
        if tag is not None and normalize_lookup_text(tag) != self._normalized_tag:
            return None

        key = normalize_lookup_text(settlement_text)
        found = self.settlement_by_alias.get(key)
        if found is not None:
            return found

        stripped = _SETTLEMENT_PREFIX_RE.sub("", key).strip()
        if stripped != key:
            return self.settlement_by_alias.get(stripped)
        return None

    def match_street(self, settlement_id: str, street_text: str) -> StreetRecord | None:
        """Lookup street within a verified settlement_id."""
        direct_key = normalize_lookup_text(street_text)
        hit = self.streets_by_settlement_key.get((settlement_id, direct_key))
        if hit is not None:
            return hit

        prefixed_key = normalize_lookup_text(canonicalize_street_prefix(street_text))
        if prefixed_key != direct_key:
            return self.streets_by_settlement_key.get((settlement_id, prefixed_key))
        return None

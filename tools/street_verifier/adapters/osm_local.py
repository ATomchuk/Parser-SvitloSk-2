"""Offline adapter reading previously verified OSM/official sources from community-profile.json."""

from __future__ import annotations

from src.core.community import SettlementRecord
from tools.street_verifier.adapters.base import normalize_external_street
from tools.street_verifier.models import ExternalStreetRecord

_OFFICIAL_TAGS = frozenset({"city_council", "katottg", "nais_26"})


def load_osm_local_streets(
    settlement: SettlementRecord,
) -> tuple[tuple[ExternalStreetRecord, ...], dict[str, set[str]]]:
    """Return OSM and official source markers already recorded in community-profile.json.

    Avoids hitting Overpass API by reusing existing provenance in community-profile.json.
    """
    osm_records: list[ExternalStreetRecord] = []
    official_by_canonical: dict[str, set[str]] = {}

    for street in settlement.streets:
        src_set = {s.strip().lower() for s in street.sources if s.strip()}
        stype, sname, canonical = normalize_external_street(street.full_name)
        if "osm" in src_set:
            osm_records.append(
                ExternalStreetRecord(
                    source="osm",
                    raw_street=street.full_name,
                    street_type=stype,
                    street_name=sname,
                    canonical_street=canonical,
                    metadata={"from_profile": True},
                )
            )
        official_hits = src_set & _OFFICIAL_TAGS
        if official_hits:
            official_by_canonical.setdefault(canonical, set()).update(official_hits)

    return tuple(osm_records), official_by_canonical

"""Street normalization, 3-level matching, and verdict voting logic."""

from __future__ import annotations

import json
from collections.abc import Mapping
from dataclasses import dataclass, field
from difflib import SequenceMatcher
from pathlib import Path

from src.core.community import (
    CommunityIndex,
    SettlementRecord,
    normalize_lookup_text,
)
from src.core.houses import split_house_tokens
from src.core.normalize import AddressNormalizer
from src.core.subqueues.xlsx import parse_xlsx_file
from tools.street_verifier.adapters.base import normalize_external_street
from tools.street_verifier.adapters.osm_local import load_osm_local_streets
from tools.street_verifier.models import (
    AdapterParseResult,
    ExternalStreetRecord,
    SettlementReport,
    SettlementSourceConfig,
    SourceMatchEvidence,
    SourceState,
    StreetVerdict,
    VerdictType,
)

_OFFICIAL_SOURCES = frozenset({"city_council", "katottg", "nais_26"})


@dataclass(slots=True)
class XlsxStreetInfo:
    """Aggregated XLSX occurrences for one canonical street within a settlement."""

    canonical_street: str
    raw_streets: set[str] = field(default_factory=set)
    rows: list[int] = field(default_factory=list)
    sample_houses: list[str] = field(default_factory=list)
    houses_set: set[str] = field(default_factory=set)
    in_exclusions: bool = False


def _levenshtein(a: str, b: str) -> int:
    if a == b:
        return 0
    if not a:
        return len(b)
    if not b:
        return len(a)
    prev = list(range(len(b) + 1))
    for i, ca in enumerate(a, start=1):
        curr = [i]
        for j, cb in enumerate(b, start=1):
            cost = 0 if ca == cb else 1
            curr.append(min(curr[-1] + 1, prev[j] + 1, prev[j - 1] + cost))
        prev = curr
    return prev[-1]


def load_address_normalizer(
    *,
    profile_path: Path,
    address_rules_path: Path,
    exclusions_path: Path,
) -> tuple[CommunityIndex, AddressNormalizer]:
    """Build CommunityIndex and AddressNormalizer from repository reference files."""
    community_index = CommunityIndex.from_file(profile_path)
    rules_data = json.loads(address_rules_path.read_text(encoding="utf-8"))
    exclusions_data = json.loads(exclusions_path.read_text(encoding="utf-8"))
    normalizer = AddressNormalizer.from_dicts(
        community_index=community_index,
        rules_data=rules_data,
        exclusions_data=exclusions_data,
    )
    return community_index, normalizer


def extract_xlsx_streets(
    xlsx_path: Path,
    normalizer: AddressNormalizer,
) -> dict[str, dict[str, XlsxStreetInfo]]:
    """Parse REM XLSX and group streets by target settlement_id and canonical street."""
    doc = parse_xlsx_file(xlsx_path)
    grouped: dict[str, dict[str, XlsxStreetInfo]] = {}

    for row in doc.rows:
        s_rec = normalizer.community_index.match_settlement(row.settlement)
        if s_rec is None:
            continue
        norm_res = normalizer.normalize_address(s_rec.settlement_id, row.street, "")
        if norm_res is None:
            target_sid = s_rec.settlement_id
            _, _, canonical = normalize_external_street(row.street)
            in_excl = True
        else:
            target_sid, norm_addr = norm_res
            _, _, canonical = normalize_external_street(norm_addr.street)
            in_excl = False

        if not canonical:
            continue

        by_street = grouped.setdefault(target_sid, {})
        info = by_street.get(canonical)
        if info is None:
            info = XlsxStreetInfo(canonical_street=canonical, in_exclusions=in_excl)
            by_street[canonical] = info
        info.raw_streets.add(row.street)
        if row.row_number not in info.rows:
            info.rows.append(row.row_number)
        info.in_exclusions = info.in_exclusions or in_excl

        for tok in split_house_tokens(row.houses_raw):
            info.houses_set.add(tok.lower())
            if tok not in info.sample_houses and len(info.sample_houses) < 8:
                info.sample_houses.append(tok)

    return grouped


def match_street_against_records(
    street_type: str,
    street_name: str,
    records: tuple[ExternalStreetRecord, ...],
    *,
    source: str,
    url: str | None = None,
) -> SourceMatchEvidence:
    """Apply 3-level matching (exact -> name_only -> fuzzy_candidate hint)."""
    target_name_key = normalize_lookup_text(street_name)
    target_type_key = street_type.strip().lower()

    # Level 1: exact (canonical_type, lookup_key(name))
    for rec in records:
        if (
            rec.street_type.strip().lower() == target_type_key
            and normalize_lookup_text(rec.street_name) == target_name_key
        ):
            return SourceMatchEvidence(
                source=source,
                matched=True,
                match_level="exact",
                matched_raw=rec.raw_street,
                canonical_matched=rec.canonical_street,
                fuzzy_score=1.0,
                url=url,
            )

    # Level 2: name_only (same street name with differing or missing type)
    for rec in records:
        if normalize_lookup_text(rec.street_name) == target_name_key:
            return SourceMatchEvidence(
                source=source,
                matched=True,
                match_level="name_only",
                matched_raw=rec.raw_street,
                canonical_matched=rec.canonical_street,
                fuzzy_score=1.0,
                url=url,
            )

    # Level 3: fuzzy_candidate (hint only, never counts as confirmed)
    best_rec: ExternalStreetRecord | None = None
    best_ratio = 0.0
    for rec in records:
        cand_key = normalize_lookup_text(rec.street_name)
        if not cand_key or not target_name_key:
            continue
        dist = _levenshtein(target_name_key, cand_key)
        ratio = SequenceMatcher(None, target_name_key, cand_key).ratio()
        if (dist <= 1 or ratio >= 0.90) and ratio > best_ratio:
            best_ratio = ratio
            best_rec = rec

    if best_rec is not None:
        return SourceMatchEvidence(
            source=source,
            matched=False,
            match_level="fuzzy_candidate",
            matched_raw=best_rec.raw_street,
            canonical_matched=best_rec.canonical_street,
            fuzzy_score=round(best_ratio, 3),
            url=url,
        )

    return SourceMatchEvidence(source=source, matched=False, match_level="none", url=url)


def _detect_renamed_candidates(
    verdicts: list[StreetVerdict],
    xlsx_streets: Mapping[str, XlsxStreetInfo],
) -> list[StreetVerdict]:
    """Link profile_only streets to unconfirmed xlsx_only streets with overlapping houses."""
    profile_only_idx = [
        i for i, v in enumerate(verdicts) if v.verdict == "profile_only"
    ]
    xlsx_candidates = [
        v
        for v in verdicts
        if v.verdict in ("xlsx_only", "single_source") and v.in_xlsx and not v.in_profile
    ]
    if not profile_only_idx or not xlsx_candidates:
        return verdicts

    updated = list(verdicts)
    for idx in profile_only_idx:
        pv = updated[idx]
        p_name = normalize_lookup_text(pv.street_name)
        best_target: str | None = None
        best_score = 0.0
        for xv in xlsx_candidates:
            x_info = xlsx_streets.get(xv.canonical_street)
            x_name = normalize_lookup_text(xv.street_name)
            sim = SequenceMatcher(None, p_name, x_name).ratio()
            # Heuristic: high name similarity or shared house tokens if available
            has_houses = bool(x_info and x_info.houses_set)
            if sim >= 0.72 and has_houses and sim > best_score:
                best_score = sim
                best_target = xv.canonical_street
        if best_target is not None:
            updated[idx] = StreetVerdict(
                settlement_id=pv.settlement_id,
                display_name=pv.display_name,
                canonical_street=pv.canonical_street,
                street_type=pv.street_type,
                street_name=pv.street_name,
                in_profile=pv.in_profile,
                in_xlsx=pv.in_xlsx,
                in_exclusions=pv.in_exclusions,
                ambiguous_in_rem=pv.ambiguous_in_rem,
                verdict="renamed_candidate",
                confirmed_sources=pv.confirmed_sources,
                evidences=pv.evidences,
                xlsx_sample_houses=pv.xlsx_sample_houses,
                xlsx_rows=pv.xlsx_rows,
                proposed_action="check_rename_rule",
                note=(
                    f"Можливе перейменування: {pv.canonical_street} -> {best_target} "
                    "(перевірити для address-rules.json)"
                ),
                rename_candidate_target=best_target,
            )
    return updated


def evaluate_settlement(
    *,
    settlement: SettlementRecord,
    config: SettlementSourceConfig,
    kadastrovakarta_res: AdapterParseResult | None,
    postcode_res: AdapterParseResult | None,
    xlsx_streets: Mapping[str, XlsxStreetInfo] | None = None,
    foreign_streets: frozenset[str] = frozenset(),
) -> SettlementReport:
    """Evaluate all streets of one settlement across profile, XLSX, and external sources."""
    osm_records, official_by_canonical = load_osm_local_streets(settlement)
    xlsx_map = xlsx_streets or {}

    source_states: dict[str, SourceState] = {
        "kadastrovakarta": kadastrovakarta_res.state if kadastrovakarta_res else "not_configured",
        "postcode_in_ua": postcode_res.state if postcode_res else "not_configured",
        "osm": "ok",
    }
    source_urls: dict[str, str] = {}
    if config.kadastrovakarta is not None:
        source_urls["kadastrovakarta"] = config.kadastrovakarta.url
    if config.postcode_in_ua is not None:
        source_urls["postcode_in_ua"] = config.postcode_in_ua.url

    k_records = (
        kadastrovakarta_res.records
        if kadastrovakarta_res and kadastrovakarta_res.state == "ok"
        else ()
    )
    p_records = (
        postcode_res.records if postcode_res and postcode_res.state == "ok" else ()
    )

    profile_canonicals: dict[str, str] = {}
    for st in settlement.streets:
        _, _, canon = normalize_external_street(st.full_name)
        if canon:
            profile_canonicals[canon] = st.full_name

    all_canonicals: set[str] = set(profile_canonicals) | set(xlsx_map)
    for rec in k_records:
        all_canonicals.add(rec.canonical_street)
    for rec in p_records:
        all_canonicals.add(rec.canonical_street)

    verdicts: list[StreetVerdict] = []
    for canonical in sorted(all_canonicals, key=lambda s: s.lower()):
        stype, sname, _ = normalize_external_street(canonical)
        in_profile = canonical in profile_canonicals
        x_info = xlsx_map.get(canonical)
        in_xlsx = x_info is not None
        in_exclusions = bool(x_info and x_info.in_exclusions)

        ev_k = match_street_against_records(
            stype,
            sname,
            k_records,
            source="kadastrovakarta",
            url=source_urls.get("kadastrovakarta"),
        )
        ev_p = match_street_against_records(
            stype,
            sname,
            p_records,
            source="postcode_in_ua",
            url=source_urls.get("postcode_in_ua"),
        )
        ev_osm = match_street_against_records(
            stype,
            sname,
            osm_records,
            source="osm",
            url=None,
        )
        evidences = (ev_k, ev_p, ev_osm)

        confirmed_sources: list[str] = []
        notes: list[str] = []
        for ev in evidences:
            if ev.matched:
                confirmed_sources.append(ev.source)
                if ev.match_level == "name_only":
                    notes.append(f"{ev.source}: збіг назви без типу ({ev.matched_raw})")
            elif ev.match_level == "fuzzy_candidate":
                notes.append(
                    f"{ev.source}: нечіткий кандидат {ev.matched_raw!r} (score={ev.fuzzy_score})"
                )

        official_hits = sorted(official_by_canonical.get(canonical, set()))
        for off in official_hits:
            if off not in confirmed_sources:
                confirmed_sources.append(off)

        has_official = bool(set(confirmed_sources) & _OFFICIAL_SOURCES)
        n_conf = len(confirmed_sources)

        verdict: VerdictType
        proposed_action = "none"
        if n_conf >= 2 or has_official:
            verdict = "confirmed"
            if not in_profile and not in_exclusions:
                proposed_action = "add_to_profile"
        elif n_conf == 1:
            verdict = "single_source"
            if not in_profile and not in_exclusions:
                proposed_action = "review_add_to_profile"
        elif canonical in foreign_streets or (
            normalize_lookup_text(sname) in {normalize_lookup_text(f) for f in foreign_streets}
        ):
            verdict = "foreign"
            if not in_exclusions and in_xlsx:
                proposed_action = "add_to_exclusions"
        elif in_xlsx and not in_profile:
            verdict = "xlsx_only"
            if in_exclusions:
                proposed_action = "already_excluded"
            elif config.ambiguous_in_rem:
                proposed_action = "add_to_exclusions"
            else:
                proposed_action = "manual_check"
        else:
            verdict = "profile_only"
            proposed_action = "audit_profile_entry"

        verdicts.append(
            StreetVerdict(
                settlement_id=settlement.settlement_id,
                display_name=settlement.display_name,
                canonical_street=canonical,
                street_type=stype,
                street_name=sname,
                in_profile=in_profile,
                in_xlsx=in_xlsx,
                in_exclusions=in_exclusions,
                ambiguous_in_rem=config.ambiguous_in_rem,
                verdict=verdict,
                confirmed_sources=tuple(confirmed_sources),
                evidences=evidences,
                xlsx_sample_houses=tuple(x_info.sample_houses) if x_info else (),
                xlsx_rows=tuple(x_info.rows) if x_info else (),
                proposed_action=proposed_action,
                note="; ".join(notes),
            )
        )

    verdicts = _detect_renamed_candidates(verdicts, xlsx_map)

    summary: dict[str, int] = {
        "total": len(verdicts),
        "confirmed": 0,
        "single_source": 0,
        "xlsx_only": 0,
        "profile_only": 0,
        "foreign": 0,
        "renamed_candidate": 0,
    }
    for v in verdicts:
        summary[v.verdict] = summary.get(v.verdict, 0) + 1

    return SettlementReport(
        settlement_id=settlement.settlement_id,
        display_name=settlement.display_name,
        okrug_id=settlement.okrug_id,
        okrug_name=settlement.okrug_name,
        ambiguous_in_rem=config.ambiguous_in_rem,
        source_states=source_states,
        source_urls=source_urls,
        verdicts=tuple(verdicts),
        summary=summary,
    )

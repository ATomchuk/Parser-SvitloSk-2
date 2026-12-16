"""Typed domain models for the offline street verification pipeline."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Literal

SourceState = Literal[
    "ok",
    "blocked",
    "layout_changed",
    "wrong_settlement_match",
    "http_error",
    "not_configured",
    "cache_miss",
]

MatchLevel = Literal["exact", "name_only", "fuzzy_candidate", "none"]

VerdictType = Literal[
    "confirmed",
    "single_source",
    "xlsx_only",
    "profile_only",
    "foreign",
    "renamed_candidate",
]


@dataclass(frozen=True, slots=True)
class SourceTarget:
    """Configured external source URL and identity anchors for a settlement."""

    url: str
    expected_katottg: str | None = None
    expected_index: str | None = None
    expected_region_hint: str | None = None


@dataclass(frozen=True, slots=True)
class SettlementSourceConfig:
    """Mapping entry for one settlement in sources-map.yaml."""

    settlement_id: str
    display_name: str
    okrug_id: str | None
    ambiguous_in_rem: bool
    kadastrovakarta: SourceTarget | None = None
    postcode_in_ua: SourceTarget | None = None


@dataclass(frozen=True, slots=True)
class FetchResult:
    """Result of fetching or reading cached HTML for a single (source, settlement_id)."""

    source: str
    settlement_id: str
    url: str
    state: SourceState
    html_bytes: bytes = b""
    encoding: str = "utf-8"
    status_code: int | None = None
    sha256: str | None = None
    fetched_at: str | None = None
    from_cache: bool = False
    error_detail: str | None = None


@dataclass(frozen=True, slots=True)
class ExternalStreetRecord:
    """One street parsed from an external source adapter."""

    source: str
    raw_street: str
    street_type: str
    street_name: str
    canonical_street: str
    houses_range: str | None = None
    metadata: dict[str, Any] = field(default_factory=dict)


@dataclass(frozen=True, slots=True)
class AdapterParseResult:
    """Structured output of a source HTML adapter."""

    source: str
    settlement_id: str
    url: str
    state: SourceState
    records: tuple[ExternalStreetRecord, ...] = ()
    detected_katottg: str | None = None
    detected_region: str | None = None
    postal_indexes: tuple[str, ...] = ()
    detail: str | None = None


@dataclass(frozen=True, slots=True)
class SourceMatchEvidence:
    """Match status of a candidate street against one source."""

    source: str
    matched: bool
    match_level: MatchLevel
    matched_raw: str | None = None
    canonical_matched: str | None = None
    fuzzy_score: float | None = None
    url: str | None = None


@dataclass(frozen=True, slots=True)
class StreetVerdict:
    """Final per-street verification verdict across all sources and XLSX."""

    settlement_id: str
    display_name: str
    canonical_street: str
    street_type: str
    street_name: str
    in_profile: bool
    in_xlsx: bool
    in_exclusions: bool
    ambiguous_in_rem: bool
    verdict: VerdictType
    confirmed_sources: tuple[str, ...]
    evidences: tuple[SourceMatchEvidence, ...]
    xlsx_sample_houses: tuple[str, ...] = ()
    xlsx_rows: tuple[int, ...] = ()
    proposed_action: str = "none"
    note: str = ""
    rename_candidate_target: str | None = None


@dataclass(frozen=True, slots=True)
class SettlementReport:
    """Aggregated verification report for one settlement."""

    settlement_id: str
    display_name: str
    okrug_id: str | None
    okrug_name: str | None
    ambiguous_in_rem: bool
    source_states: dict[str, SourceState]
    source_urls: dict[str, str]
    verdicts: tuple[StreetVerdict, ...]
    summary: dict[str, int]

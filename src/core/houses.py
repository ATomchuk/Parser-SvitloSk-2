"""Unified house token classifier and normalizer for subqueues and outage parsers."""

from __future__ import annotations

import json
import re
import unicodedata
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Literal

HouseKind = Literal["house", "house_frac", "block", "entrance", "apartment"]
HouseDisposition = Literal["clean", "excluded", "review"]

HOUSE_KINDS: tuple[HouseKind, ...] = ("house", "house_frac", "block", "entrance", "apartment")

_DEFAULT_NON_RESIDENTIAL_KEYWORDS: tuple[str, ...] = (
    "костел",
    "дача",
    "бойлерна",
    "кіоск",
    "магазин",
    "склад",
    "церква",
    "школа",
    "лікарня",
    "клуб",
    "ферма",
    "млин",
    "азс",
    "кафе",
    "бар",
    "аптека",
    "банк",
    "офіс",
    "сто",
    "мийка",
    "підстанція",
    "насосна",
    "котельня",
    "водонапірна",
)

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

_NAT_SORT_TOKEN_RE = re.compile(r"(\d+)")
_TECH_HOUSE_TOKEN_RE = re.compile(
    r"\(\s*(?:оп\.?\s*\d+(?:/\d+)?|опора\s*\d+(?:/\d+)?)\s*\)"
    r"|\b(?:оп\.?\s*\d+(?:/\d+)?|опора\s*\d+(?:/\d+)?)\b",
    re.IGNORECASE,
)

# Excluded patterns
_POLE_RE = re.compile(r"(?:^|[\s(])(?:оп\.?\s*\d|опора\s*\d)", re.IGNORECASE)
_ROAD_KM_RE = re.compile(
    r"(?:\bкм\.?(?:\s|$|\+|\d)|\d+\s*км|^ПК\s*\d|^\d+\+\d+$|^[А-ЯІЇЄҐA-Z]-\d{2}$)",
    re.IGNORECASE,
)
_GARAGE_RE = re.compile(r"гараж|(?:^|[\s\d/])гар\.?(?:\s|$|\d)", re.IGNORECASE)
_BOX_RE = re.compile(r"бокс", re.IGNORECASE)
_PREMISES_RE = re.compile(r"(?:^|[\s\d/])(?:прим\.?|пр\.?\s*\d|підв\.?|підвал)", re.IGNORECASE)
_PAREN_WORDS_RE = re.compile(r"\([^)]*[А-ЯІЇЄҐа-яіїєґA-Za-z][^)]*\)")

# Review patterns
_DOUBLE_SLASH_RE = re.compile(r"\d+\s*[/\\]\s*\d+\s*[/\\]\s*\d+")
_AMBIGUOUS_RANGE_RE = re.compile(r"^\d+\s*-\s*\d+$")
_COMPLEX_BLOCK_RE = re.compile(
    r"(?:бл(?:ок)?\.?|б\.?)\s*\d*\s*/\s*(?:бл(?:ок)?\.?|б\.?)\s*\d*",
    re.IGNORECASE,
)
_UNNUMBERED_RE = re.compile(r"б\s*/\s*н", re.IGNORECASE)
_MISSING_HOUSE_NUM_RE = re.compile(
    r"^(?:блок|бл\.?|б\.)\s*[А-ЯІЇЄҐA-Zа-яіїєґa-z\d]+",
    re.IGNORECASE,
)
_PAREN_NUMBER_RE = re.compile(r"^\d+(?:\s*[/\\]\s*\d+)?\s*\(\s*\d+\s*\)$")
_TRAILING_DASH_RE = re.compile(r"^\d+(?:/\d+)?\s*-$")
_SINGLE_LETTER_RE = re.compile(r"^[А-ЯІЇЄҐа-яіїєґA-Za-z]$")

# Clean residential patterns
_BASE_SUFFIX = (
    r"(?P<num>\d+)"
    r"(?:-?(?P<nlet>[А-ЯІЇЄҐA-Zа-яіїєґa-z])(?=\s|$|[/\\-]))?"
    r"(?:\s*[/\\]\s*(?P<den>\d+)"
    r"(?:-?(?P<dlet>[А-ЯІЇЄҐA-Zа-яіїєґa-z])(?=\s|$|-))?)?"
)
_APARTMENT_RE = re.compile(
    rf"^{_BASE_SUFFIX}\s*кв\.?\s*(?P<apt>\d+[А-ЯІЇЄҐA-Zа-яіїєґa-z]?)$",
    re.IGNORECASE,
)
_ENTRANCE_RE = re.compile(
    rf"^{_BASE_SUFFIX}\s*під\.?\s*(?P<ent>\d+)$",
    re.IGNORECASE,
)
_CORPUS_RE = re.compile(
    rf"^{_BASE_SUFFIX}\s*(?:корп\.?|к\.)\s*(?P<corp>\d+[А-ЯІЇЄҐA-Zа-яіїєґa-z]?)$",
    re.IGNORECASE,
)
_BARE_BLOCK_RE = re.compile(rf"^{_BASE_SUFFIX}[\s-]*блок$", re.IGNORECASE)
_BLOCK_RE = re.compile(
    rf"^{_BASE_SUFFIX}[\s-]*"
    r"(?:"
    r"(?:блок|бл\.?)\s*(?P<blk_main>\d+(?:/\d+)?|[А-ЯІЇЄҐA-Zа-яіїєґa-z]{1,2})"
    r"|"
    r"(?:б\.|б(?=\s*(?:\d|[\d/]+)))\s*(?P<blk_short>\d+(?:/\d+)?|[А-ЯІЇЄҐA-Zа-яіїєґa-z])"
    r")$",
    re.IGNORECASE,
)
_HOUSE_FRAC_RE = re.compile(
    r"^(?P<num>\d+)(?:[\s-]*(?P<nlet>[А-ЯІЇЄҐA-Zа-яіїєґa-z]))?"
    r"\s*[/\\]\s*"
    r"(?P<den>\d+)(?:[\s-]*(?P<dlet>[А-ЯІЇЄҐA-Zа-яіїєґa-z]))?$"
)
_HOUSE_SIMPLE_RE = re.compile(r"^(?P<num>\d+)(?:[\s/-]*(?P<let>[А-ЯІЇЄҐA-Zа-яіїєґa-z]))?$")
_BARE_BLOCK_ONLY_RE = re.compile(
    r"^(?:блок|бл\.?|б\.?)\s*\d+[А-ЯІЇЄҐа-яіїєґA-Za-z]?$",
    re.IGNORECASE,
)


@dataclass(frozen=True, slots=True)
class CleanOverride:
    """Contextual rule overriding a token (e.g. '31 (1)') as a clean residential unit."""

    settlement_id: str | None
    canonical_street: str | None
    token: str
    kind: HouseKind
    house_key: str
    base_house: str


@dataclass(frozen=True, slots=True)
class ReviewOverride:
    """Contextual rule routing a token (e.g. '47 (1)') to manual review with a domain reason."""

    settlement_id: str | None
    canonical_street: str | None
    token: str
    reason: str


@dataclass(frozen=True, slots=True)
class ExcludeOverride:
    """Contextual rule excluding a token (e.g. '41 п.3') as non-residential with a reason."""

    settlement_id: str | None
    canonical_street: str | None
    token: str
    reason: str


@dataclass(frozen=True, slots=True)
class HouseRules:
    """Overlay configuration driving contextual house classification and exclusions."""

    clean_overrides: dict[tuple[str | None, str | None, str], CleanOverride] = field(
        default_factory=dict
    )
    review_overrides: dict[tuple[str | None, str | None, str], ReviewOverride] = field(
        default_factory=dict
    )
    exclude_overrides: dict[tuple[str | None, str | None, str], ExcludeOverride] = field(
        default_factory=dict
    )
    non_residential_keywords: tuple[str, ...] = _DEFAULT_NON_RESIDENTIAL_KEYWORDS
    _keyword_re: re.Pattern[str] = field(init=False, repr=False, compare=False)

    def __post_init__(self) -> None:
        if self.non_residential_keywords:
            escaped = "|".join(re.escape(kw) for kw in self.non_residential_keywords)
            pat = re.compile(rf"(?:^|[\s(])(?:{escaped})(?:\b|[\s).,]|$)", re.IGNORECASE)
        else:
            pat = re.compile(r"a^")
        object.__setattr__(self, "_keyword_re", pat)

    @classmethod
    def default(cls) -> HouseRules:
        """Return default house rules without contextual overrides."""
        return cls()

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> HouseRules:
        """Construct HouseRules from parsed JSON overlay mapping."""
        clean_map: dict[tuple[str | None, str | None, str], CleanOverride] = {}
        for item in data.get("contextual_clean_overrides", []):
            tok = _clean_raw_token(str(item["token"]))
            override = CleanOverride(
                settlement_id=str(item["settlement_id"]) if item.get("settlement_id") else None,
                canonical_street=(
                    str(item["canonical_street"]) if item.get("canonical_street") else None
                ),
                token=tok,
                kind=item["kind"],
                house_key=str(item["house_key"]),
                base_house=str(item["base_house"]),
            )
            clean_map[(override.settlement_id, override.canonical_street, tok)] = override

        review_map: dict[tuple[str | None, str | None, str], ReviewOverride] = {}
        for item in data.get("contextual_review_overrides", []):
            tok = _clean_raw_token(str(item["token"]))
            rev = ReviewOverride(
                settlement_id=str(item["settlement_id"]) if item.get("settlement_id") else None,
                canonical_street=(
                    str(item["canonical_street"]) if item.get("canonical_street") else None
                ),
                token=tok,
                reason=str(item["reason"]),
            )
            review_map[(rev.settlement_id, rev.canonical_street, tok)] = rev

        exclude_map: dict[tuple[str | None, str | None, str], ExcludeOverride] = {}
        for item in data.get("contextual_exclude_overrides", []):
            tok = _clean_raw_token(str(item["token"]))
            excl = ExcludeOverride(
                settlement_id=str(item["settlement_id"]) if item.get("settlement_id") else None,
                canonical_street=(
                    str(item["canonical_street"]) if item.get("canonical_street") else None
                ),
                token=tok,
                reason=str(item["reason"]),
            )
            exclude_map[(excl.settlement_id, excl.canonical_street, tok)] = excl

        raw_keywords = data.get("non_residential_keywords", list(_DEFAULT_NON_RESIDENTIAL_KEYWORDS))
        keywords = tuple(str(k).strip().lower() for k in raw_keywords if str(k).strip())
        return cls(
            clean_overrides=clean_map,
            review_overrides=review_map,
            exclude_overrides=exclude_map,
            non_residential_keywords=keywords,
        )

    @classmethod
    def from_file(cls, path: Path) -> HouseRules:
        """Load HouseRules from JSON file using UTF-8."""
        loaded = json.loads(path.read_text(encoding="utf-8"))
        if not isinstance(loaded, dict):
            raise ValueError(f"Expected JSON object in {path}")
        return cls.from_dict(loaded)


@dataclass(frozen=True, slots=True)
class HouseClassification:
    """Structured result of classifying a single house token."""

    disposition: HouseDisposition
    raw_house: str
    kind: HouseKind | None = None
    house_key: str | None = None
    base_house: str | None = None
    reason: str | None = None


def _clean_raw_token(raw_token: str) -> str:
    text = unicodedata.normalize("NFC", raw_token)
    text = re.sub(r"[’ʼ‘`]", "'", text)
    text = re.sub(r"[—–−]", "-", text)
    return re.sub(r"\s+", " ", text).strip()


def clean_house_letter(letter: str) -> str:
    """Normalize a single Cyrillic/Latin lookalike house letter to uppercase Cyrillic."""
    up = letter.upper()
    return _LATIN_TO_CYR_UPPER.get(up, up)


def _format_block_suffix(suffix: str) -> str:
    cleaned = suffix.strip()
    if cleaned.isdigit() or "/" in cleaned:
        return cleaned
    if len(cleaned) == 1:
        return clean_house_letter(cleaned)
    return clean_house_letter(cleaned[0]) + cleaned[1:].lower()


def _format_base_from_match(match: re.Match[str]) -> str:
    num = match.group("num")
    nlet = match.group("nlet")
    den = match.group("den")
    dlet = match.group("dlet")
    left = f"{num}{clean_house_letter(nlet)}" if nlet else num
    if den is None:
        return left
    right = f"{den}{clean_house_letter(dlet)}" if dlet else den
    return f"{left}/{right}"


def natural_sort_key(house: str) -> tuple[tuple[int, int | str], ...]:
    """Natural alphanumeric sort key for display house tokens."""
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


def _lookup_contextual(
    mapping: dict[tuple[str | None, str | None, str], Any],
    settlement_id: str | None,
    canonical_street: str | None,
    token: str,
) -> Any:
    for key in (
        (settlement_id, canonical_street, token),
        (None, canonical_street, token),
        (settlement_id, None, token),
        (None, None, token),
    ):
        if key in mapping:
            return mapping[key]
    return None


def classify_house_token(
    raw_token: str,
    *,
    rules: HouseRules | None = None,
    settlement_id: str | None = None,
    canonical_street: str | None = None,
) -> HouseClassification:
    """Classify and normalize a single house token into clean, excluded, or review."""
    cleaned = _clean_raw_token(raw_token)
    if not cleaned:
        return HouseClassification(disposition="review", raw_house="", reason="empty_token")

    active_rules = rules if rules is not None else HouseRules.default()

    clean_hit = _lookup_contextual(
        active_rules.clean_overrides, settlement_id, canonical_street, cleaned
    )
    if clean_hit is not None:
        return HouseClassification(
            disposition="clean",
            raw_house=cleaned,
            kind=clean_hit.kind,
            house_key=clean_hit.house_key,
            base_house=clean_hit.base_house,
        )

    review_hit = _lookup_contextual(
        active_rules.review_overrides, settlement_id, canonical_street, cleaned
    )
    if review_hit is not None:
        return HouseClassification(
            disposition="review",
            raw_house=cleaned,
            reason=review_hit.reason,
        )

    exclude_hit = _lookup_contextual(
        active_rules.exclude_overrides, settlement_id, canonical_street, cleaned
    )
    if exclude_hit is not None:
        return HouseClassification(
            disposition="excluded",
            raw_house=cleaned,
            reason=exclude_hit.reason,
        )

    # 1. Excluded non-residential tokens
    if _POLE_RE.search(cleaned):
        return HouseClassification(disposition="excluded", raw_house=cleaned, reason="pole")
    if _ROAD_KM_RE.search(cleaned):
        return HouseClassification(disposition="excluded", raw_house=cleaned, reason="road_km")
    if _GARAGE_RE.search(cleaned):
        return HouseClassification(disposition="excluded", raw_house=cleaned, reason="garage")
    if _BOX_RE.search(cleaned):
        return HouseClassification(disposition="excluded", raw_house=cleaned, reason="box")
    if _PREMISES_RE.search(cleaned):
        return HouseClassification(disposition="excluded", raw_house=cleaned, reason="premises")
    if _PAREN_WORDS_RE.search(cleaned) or active_rules._keyword_re.search(cleaned):
        return HouseClassification(
            disposition="excluded", raw_house=cleaned, reason="non_residential"
        )

    # 2. Manual-review anomalies (never guessed)
    if _DOUBLE_SLASH_RE.search(cleaned):
        return HouseClassification(disposition="review", raw_house=cleaned, reason="double_slash")
    if _AMBIGUOUS_RANGE_RE.match(cleaned):
        return HouseClassification(
            disposition="review", raw_house=cleaned, reason="ambiguous_range"
        )
    if _COMPLEX_BLOCK_RE.search(cleaned):
        return HouseClassification(disposition="review", raw_house=cleaned, reason="complex_block")
    if _UNNUMBERED_RE.search(cleaned):
        return HouseClassification(
            disposition="review", raw_house=cleaned, reason="unnumbered_token"
        )
    if _MISSING_HOUSE_NUM_RE.match(cleaned):
        return HouseClassification(
            disposition="review", raw_house=cleaned, reason="missing_house_number"
        )
    if _PAREN_NUMBER_RE.match(cleaned):
        return HouseClassification(
            disposition="review",
            raw_house=cleaned,
            reason="ambiguous_parenthesized_section",
        )
    if _TRAILING_DASH_RE.match(cleaned) or _SINGLE_LETTER_RE.match(cleaned):
        return HouseClassification(
            disposition="review", raw_house=cleaned, reason="malformed_token"
        )

    # 3. Five canonical residential classes
    apt_match = _APARTMENT_RE.match(cleaned)
    if apt_match is not None:
        base = _format_base_from_match(apt_match)
        apt_raw = apt_match.group("apt")
        apt_fmt = (
            apt_raw[:-1] + clean_house_letter(apt_raw[-1]) if apt_raw[-1].isalpha() else apt_raw
        )
        return HouseClassification(
            disposition="clean",
            raw_house=cleaned,
            kind="apartment",
            house_key=f"{base} кв.{apt_fmt}",
            base_house=base,
        )

    ent_match = _ENTRANCE_RE.match(cleaned)
    if ent_match is not None:
        base = _format_base_from_match(ent_match)
        ent_num = ent_match.group("ent")
        return HouseClassification(
            disposition="clean",
            raw_house=cleaned,
            kind="entrance",
            house_key=f"{base} під.{ent_num}",
            base_house=base,
        )

    corp_match = _CORPUS_RE.match(cleaned)
    if corp_match is not None:
        base = _format_base_from_match(corp_match)
        corp_raw = corp_match.group("corp")
        corp_fmt = (
            corp_raw[:-1] + clean_house_letter(corp_raw[-1]) if corp_raw[-1].isalpha() else corp_raw
        )
        return HouseClassification(
            disposition="clean",
            raw_house=cleaned,
            kind="block",
            house_key=f"{base} к.{corp_fmt}",
            base_house=base,
        )

    bare_blk_match = _BARE_BLOCK_RE.match(cleaned)
    if bare_blk_match is not None:
        base = _format_base_from_match(bare_blk_match)
        return HouseClassification(
            disposition="clean",
            raw_house=cleaned,
            kind="block",
            house_key=f"{base} блок",
            base_house=base,
        )

    blk_match = _BLOCK_RE.match(cleaned)
    if blk_match is not None:
        base = _format_base_from_match(blk_match)
        blk_val = blk_match.group("blk_main") or blk_match.group("blk_short")
        return HouseClassification(
            disposition="clean",
            raw_house=cleaned,
            kind="block",
            house_key=f"{base} блок {_format_block_suffix(blk_val)}",
            base_house=base,
        )

    frac_match = _HOUSE_FRAC_RE.match(cleaned)
    if frac_match is not None:
        num = frac_match.group("num")
        nlet = frac_match.group("nlet")
        den = frac_match.group("den")
        dlet = frac_match.group("dlet")
        left = f"{num}{clean_house_letter(nlet)}" if nlet else num
        right = f"{den}{clean_house_letter(dlet)}" if dlet else den
        house_key = f"{left}/{right}"
        return HouseClassification(
            disposition="clean",
            raw_house=cleaned,
            kind="house_frac",
            house_key=house_key,
            base_house=house_key,
        )

    house_match = _HOUSE_SIMPLE_RE.match(cleaned)
    if house_match is not None:
        num = house_match.group("num")
        let = house_match.group("let")
        house_key = f"{num}{clean_house_letter(let)}" if let else num
        return HouseClassification(
            disposition="clean",
            raw_house=cleaned,
            kind="house",
            house_key=house_key,
            base_house=house_key,
        )

    return HouseClassification(disposition="review", raw_house=cleaned, reason="unclassified_token")


def _is_clean_base_house_token(token: str) -> bool:
    return bool(_HOUSE_SIMPLE_RE.match(token) or _HOUSE_FRAC_RE.match(token))


def split_house_tokens(raw_houses: str) -> list[str]:
    """Split a comma/semicolon house list, merging orphaned 'house, block' pairs."""
    if not raw_houses or not raw_houses.strip():
        return []

    result: list[str] = []
    for chunk in re.split(r"[,;]+", raw_houses):
        token = _clean_raw_token(chunk)
        if not token:
            continue
        if (
            result
            and _BARE_BLOCK_ONLY_RE.match(token)
            and _is_clean_base_house_token(result[-1])
        ):
            result[-1] = f"{result[-1]} {token}"
        else:
            result.append(token)
    return result


def normalize_houses(
    raw_houses: str,
    *,
    rules: HouseRules | None = None,
    settlement_id: str | None = None,
    canonical_street: str | None = None,
) -> tuple[list[str], str, bool]:
    """Normalize a REM house list string preserving full objectivity and ambiguous ranges."""
    if not raw_houses or not raw_houses.strip():
        return [], "", False

    text = unicodedata.normalize("NFC", raw_houses)
    text = re.sub(r"[’ʼ‘`]", "'", text)
    text = re.sub(r"[—–−]", "-", text)
    text = _TECH_HOUSE_TOKEN_RE.sub("", text)

    seen: set[str] = set()
    normalized: list[str] = []
    has_ambiguous_range = False

    for token in split_house_tokens(text):
        classified = classify_house_token(
            token,
            rules=rules,
            settlement_id=settlement_id,
            canonical_street=canonical_street,
        )
        if classified.disposition == "clean" and classified.house_key is not None:
            item = classified.house_key
        elif classified.reason == "ambiguous_range":
            has_ambiguous_range = True
            item = re.sub(r"\s*-\s*", "-", token)
        else:
            item = re.sub(r"\s*/\s*", "/", token)

        if item and item not in seen:
            seen.add(item)
            normalized.append(item)

    normalized.sort(key=natural_sort_key)
    return normalized, ", ".join(normalized), has_ambiguous_range

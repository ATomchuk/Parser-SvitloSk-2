"""Unit and Hypothesis property tests for unified house classifier and overlay files."""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

from src.core.community import CommunityIndex
from src.core.houses import HouseRules, classify_house_token, normalize_houses, split_house_tokens

ROOT = Path(__file__).resolve().parent.parent.parent
HOUSE_RULES_PATH = ROOT / "data" / "reference" / "subqueues_rules" / "house-rules.json"
SETTLEMENT_OVERLAY_PATH = (
    ROOT / "data" / "reference" / "subqueues_rules" / "settlement-overlay.json"
)
PROFILE_PATH = ROOT / "data" / "reference" / "community-profile.json"
CITY_ID = "UA68040390010084208"


def _rules() -> HouseRules:
    return HouseRules.from_file(HOUSE_RULES_PATH)


@pytest.mark.parametrize(
    ("raw_token", "expected_kind", "expected_key", "expected_base"),
    [
        # 1. house
        ("28", "house", "28", "28"),
        ("12А", "house", "12А", "12А"),
        ("12-а", "house", "12А", "12А"),
        ("12 a", "house", "12А", "12А"),
        ("1 В", "house", "1В", "1В"),
        ("20/а", "house", "20А", "20А"),
        ("93/а", "house", "93А", "93А"),
        ("1-Н", "house", "1Н", "1Н"),
        # 2. house_frac
        ("28/1", "house_frac", "28/1", "28/1"),
        ("46 /1", "house_frac", "46/1", "46/1"),
        ("5\\4", "house_frac", "5/4", "5/4"),
        ("34\\1", "house_frac", "34/1", "34/1"),
        ("1/148а", "house_frac", "1/148А", "1/148А"),
        ("2/12-А", "house_frac", "2/12А", "2/12А"),
        ("9а/1", "house_frac", "9А/1", "9А/1"),
        ("1/0", "house_frac", "1/0", "1/0"),
        # 3. block (various REM notations unified)
        ("28 блок 62", "block", "28 блок 62", "28"),
        ("2 б.4", "block", "2 блок 4", "2"),
        ("2 бл.2", "block", "2 блок 2", "2"),
        ("2 блок 3", "block", "2 блок 3", "2"),
        ("1/1 бл 10", "block", "1/1 блок 10", "1/1"),
        ("1/1 бл.А", "block", "1/1 блок А", "1/1"),
        ("1/137 б 2", "block", "1/137 блок 2", "1/137"),
        ("15 б 1", "block", "15 блок 1", "15"),
        ("15 бл.2/4", "block", "15 блок 2/4", "15"),
        ("2-блок1", "block", "2 блок 1", "2"),
        ("22 Б5", "block", "22 блок 5", "22"),
        ("3/2 блок1", "block", "3/2 блок 1", "3/2"),
        ("32блок 5", "block", "32 блок 5", "32"),
        ("35 б1", "block", "35 блок 1", "35"),
        ("45бл17", "block", "45 блок 17", "45"),
        ("8а блок 1", "block", "8А блок 1", "8А"),
        ("8 блок", "block", "8 блок", "8"),
        ("8 блок А", "block", "8 блок А", "8"),
        ("8 блокА", "block", "8 блок А", "8"),
        ("8 блок Б", "block", "8 блок Б", "8"),
        ("8 блок Бб", "block", "8 блок Бб", "8"),
        ("8 блок В", "block", "8 блок В", "8"),
        ("8 блокВ", "block", "8 блок В", "8"),
        ("20 бл.Б", "block", "20 блок Б", "20"),
        ("13 к.12", "block", "13 к.12", "13"),
        ("93 к.5", "block", "93 к.5", "93"),
        # 4. entrance
        ("5/6 під.1", "entrance", "5/6 під.1", "5/6"),
        ("5/6 під.2", "entrance", "5/6 під.2", "5/6"),
        # 5. apartment
        ("28 кв.2", "apartment", "28 кв.2", "28"),
        ("1/3 кв.2", "apartment", "1/3 кв.2", "1/3"),
        ("37кв 14", "apartment", "37 кв.14", "37"),
    ],
)
def test_classify_clean_residential_tokens(
    raw_token: str,
    expected_kind: str,
    expected_key: str,
    expected_base: str,
) -> None:
    res = classify_house_token(raw_token, rules=_rules())
    assert res.disposition == "clean"
    assert res.kind == expected_kind
    assert res.house_key == expected_key
    assert res.base_house == expected_base
    assert res.raw_house == raw_token.strip()


@pytest.mark.parametrize(
    ("raw_token", "expected_reason"),
    [
        ("оп.54", "pole"),
        ("оп.1/3", "pole"),
        ("145 (оп.5)", "pole"),
        ("опора 5", "pole"),
        ("12 км", "road_km"),
        ("132 км.+22", "road_km"),
        ("301км+430м", "road_km"),
        ("140+255", "road_km"),
        ("ПК24+80", "road_km"),
        ("Н-03", "road_km"),
        ("45 гар.", "garage"),
        ("4гараж", "garage"),
        ("20/6гараж", "garage"),
        ("11гар", "garage"),
        ("14гар", "garage"),
        ("28 бокс 2", "box"),
        ("9 бокс1", "box"),
        ("66 бокс 1/", "box"),
        ("3 пр.1", "premises"),
        ("1/31 пр9", "premises"),
        ("68 пр1/1", "premises"),
        ("1/1 прим.3", "premises"),
        ("прим.", "premises"),
        ("підв.", "premises"),
        ("підвал", "premises"),
        ("1 (костел)", "non_residential"),
        ("5 дача", "non_residential"),
        ("(бойлерна)", "non_residential"),
        ("кіоск", "non_residential"),
        ("магазин", "non_residential"),
    ],
)
def test_classify_excluded_tokens(raw_token: str, expected_reason: str) -> None:
    res = classify_house_token(raw_token, rules=_rules())
    assert res.disposition == "excluded"
    assert res.reason == expected_reason
    assert res.kind is None
    assert res.house_key is None


@pytest.mark.parametrize(
    ("raw_token", "expected_reason"),
    [
        ("1/1/144", "double_slash"),
        ("45-9", "ambiguous_range"),
        ("1-8", "ambiguous_range"),
        ("78-б4/бл7", "complex_block"),
        ("78-бл 4/б8", "complex_block"),
        ("1б/н", "unnumbered_token"),
        ("б.1", "missing_house_number"),
        ("бл.14", "missing_house_number"),
        ("47 (1)", "ambiguous_parenthesized_section"),
        ("4-", "malformed_token"),
        ("46-", "malformed_token"),
        ("б", "malformed_token"),
        ("8 масив 8", "unclassified_token"),
        ("квад.7буд2", "unclassified_token"),
    ],
)
def test_classify_review_tokens(raw_token: str, expected_reason: str) -> None:
    res = classify_house_token(raw_token, rules=_rules())
    assert res.disposition == "review"
    assert res.reason == expected_reason
    assert res.kind is None


def test_contextual_house_rules_for_essenska_and_zahysnykiv() -> None:
    rules = _rules()
    for n in range(1, 6):
        tok = f"31 ({n})"
        essenska = classify_house_token(
            tok,
            rules=rules,
            settlement_id=CITY_ID,
            canonical_street="вул. Ессенська",
        )
        assert essenska.disposition == "clean"
        assert essenska.kind == "block"
        assert essenska.house_key == tok
        assert essenska.base_house == "31"

        other_street = classify_house_token(
            tok,
            rules=rules,
            settlement_id=CITY_ID,
            canonical_street="вул. Миру",
        )
        assert other_street.disposition == "review"

    hospital = classify_house_token(
        "47 (1)",
        rules=rules,
        settlement_id=CITY_ID,
        canonical_street="вул. Захисників України",
    )
    assert hospital.disposition == "review"
    assert hospital.reason == "hospital_territory_section"

    for tok in ("41 п.3", "41 п.9"):
        excl = classify_house_token(
            tok,
            rules=rules,
            settlement_id=CITY_ID,
            canonical_street="вул. Франка",
        )
        assert excl.disposition == "excluded"
        assert excl.reason == "premises"


def test_settlement_overlay_covers_67_settlements_and_4_homonyms() -> None:
    profile = CommunityIndex.from_file(PROFILE_PATH)
    overlay = json.loads(SETTLEMENT_OVERLAY_PATH.read_text(encoding="utf-8"))
    items = overlay["settlements"]
    assert len(items) == 67
    overlay_ids = {item["settlement_id"] for item in items}
    assert overlay_ids == set(profile.settlement_by_id)

    ambiguous_names = {item["display_name"] for item in items if item["ambiguous_in_rem"] is True}
    assert ambiguous_names == {"с. Залісся", "с. Писарівка", "с. Решнівка", "с. Дубина"}


@given(
    num=st.integers(min_value=1, max_value=500),
    let=st.sampled_from(["", "А", "а", "Б", "В", "A", "B", "C"]),
    suffix=st.sampled_from(["", " кв.3", " під.1", " б.4", " блок 2", " к.5"]),
)
@settings(max_examples=80)
def test_property_clean_classification_is_idempotent(num: int, let: str, suffix: str) -> None:
    token = f"{num}{let}{suffix}"
    first = classify_house_token(token)
    assert first.disposition == "clean"
    assert first.house_key is not None
    second = classify_house_token(first.house_key)
    assert second.disposition == "clean"
    assert second.house_key == first.house_key
    assert second.kind == first.kind


@given(raw_text=st.text(max_size=40))
@settings(max_examples=100)
def test_property_classifier_never_crashes(raw_text: str) -> None:
    res = classify_house_token(raw_text)
    assert res.disposition in ("clean", "excluded", "review")


def test_split_house_tokens_merges_comma_separated_block_safely() -> None:
    assert split_house_tokens("13,б.1") == ["13 б.1"]
    cls_single = classify_house_token(split_house_tokens("13,б.1")[0], rules=_rules())
    assert cls_single.disposition == "clean"
    assert cls_single.kind == "block"
    assert cls_single.house_key == "13 блок 1"
    assert cls_single.base_house == "13"

    assert split_house_tokens("13, б.1, 14") == ["13 б.1", "14"]
    assert split_house_tokens("13/1, б.2") == ["13/1 б.2"]

    # Orphan block at start or after non-base tokens must NOT be merged
    assert split_house_tokens("бл 1, 2") == ["бл 1", "2"]
    orphan = classify_house_token("бл 1", rules=_rules())
    assert orphan.disposition == "review"
    assert orphan.reason == "missing_house_number"

    # Chained block tokens must NOT guess attachment to the first house
    assert split_house_tokens("13 бл.1, б.2") == ["13 бл.1", "б.2"]
    assert split_house_tokens("13, б.1, б.2") == ["13 б.1", "б.2"]
    assert classify_house_token("б.2", rules=_rules()).reason == "missing_house_number"

    # Range and pole must NOT absorb a following block token
    assert split_house_tokens("45-9, б.1") == ["45-9", "б.1"]
    assert split_house_tokens("оп.12, б.1") == ["оп.12", "б.1"]

    # normalize_houses integrates split_house_tokens and is idempotent
    items1, disp1, amb1 = normalize_houses("13, б.1, 14", rules=_rules())
    assert items1 == ["13 блок 1", "14"]
    assert disp1 == "13 блок 1, 14"
    assert amb1 is False
    items2, disp2, amb2 = normalize_houses(disp1, rules=_rules())
    assert (items2, disp2, amb2) == (items1, disp1, amb1)

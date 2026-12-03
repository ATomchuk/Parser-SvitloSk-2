"""Unit and live-fixture tests for AddressNormalizer and house normalization."""

from __future__ import annotations

from pathlib import Path

import pytest
from lxml import html as lh

from src.core.community import CommunityIndex
from src.core.normalize import AddressNormalizer, normalize_houses

ROOT = Path(__file__).resolve().parent.parent.parent
PROFILE_PATH = ROOT / "data" / "reference" / "community-profile.json"
RULES_PATH = ROOT / "data" / "reference" / "address-rules.json"
EXCLUSIONS_PATH = ROOT / "data" / "reference" / "exclusions.json"
PLANNED_FIXTURE = (
    ROOT / "tests" / "fixtures" / "raw" / "eventlist_planned_rem12_current" / "response.html"
)
CITY_ID = "UA68040390010084208"


def _make_normalizer() -> AddressNormalizer:
    index = CommunityIndex.from_file(PROFILE_PATH)
    return AddressNormalizer.from_files(
        community_index=index,
        rules_path=RULES_PATH,
        exclusions_path=EXCLUSIONS_PATH,
    )


@pytest.mark.parametrize(
    ("raw", "expected_houses", "expected_display", "expected_ambig"),
    [
        ("", [], "", False),
        (
            "12-а, 12a, 2, 10, 1, 19/2",
            ["1", "2", "10", "12А", "19/2"],
            "1, 2, 10, 12А, 19/2",
            False,
        ),
        ("33-В, 1-Н, 10 і, 9а/1", ["1Н", "9А/1", "10І", "33В"], "1Н, 9А/1, 10І, 33В", False),
        (
            "93 к.5, 1/1 бл.4, оп.2, опора 5",
            ["1/1 блок 4", "93 к.5"],
            "1/1 блок 4, 93 к.5",
            False,
        ),
        (
            "2 б.4, 37кв 14, 5\\4, 5/6 під.1",
            ["2 блок 4", "5/4", "5/6 під.1", "37 кв.14"],
            "2 блок 4, 5/4, 5/6 під.1, 37 кв.14",
            False,
        ),
        ("1-8, 10, 45-9", ["1-8", "10", "45-9"], "1-8, 10, 45-9", True),
    ],
)
def test_normalize_houses_cases(
    raw: str,
    expected_houses: list[str],
    expected_display: str,
    expected_ambig: bool,
) -> None:
    houses, display, ambig = normalize_houses(raw)
    assert houses == expected_houses
    assert display == expected_display
    assert ambig is expected_ambig


@pytest.mark.parametrize(
    "tech_street",
    [
        "КТП-124",
        "ТП-45",
        "оп. 15",
        "вул. автодорога (Городище-Рівне-Старокостянтинів) - Попівці",
        "вул. автодорога місцевого значення С 231-422/11-25",
        "За межами населених пунктів",
        "Ділянка ПК-4",
    ],
)
def test_global_exclusions_filter_technical_entries(tech_street: str) -> None:
    norm = _make_normalizer()
    assert norm.normalize_address(CITY_ID, tech_street, "1, 2") is None


def test_settlement_specific_exclusion_and_word_boundary_safety() -> None:
    norm = _make_normalizer()
    # Ferm'ska is excluded in Starokostiantyniv city, not globally
    assert norm.normalize_address(CITY_ID, "вул. Фермська", "1") is None
    assert norm.normalize_address("UA68040390130030445", "вул. Фермська", "1") is not None

    # Word-boundary guard: surnames/words containing "оп" must NOT be dropped
    res = norm.normalize_address(CITY_ID, "вул. Острозького", "1, 2")
    assert res is not None
    res_stepova = norm.normalize_address(CITY_ID, "вул. Степова", "5")
    assert res_stepova is not None


def test_editorial_rename_and_provenance() -> None:
    norm = _make_normalizer()
    res = norm.normalize_address(CITY_ID, "б. Острозького", "12-а, 2")
    assert res is not None
    sid, addr = res
    assert sid == CITY_ID
    assert addr.street == "вул. Острозького"
    assert addr.houses == ("2", "12А")
    assert addr.address_status == "verified"
    assert addr.raw_street == "б. Острозького"
    assert len(addr.transformations) == 1
    assert addr.transformations[0].rule == "rename"


def test_stage0_address_rules_and_novyky_separation() -> None:
    norm = _make_normalizer()
    for variant in ("бул.Острозького", "бул. Острозького"):
        res = norm.normalize_address(CITY_ID, variant, "22")
        assert res is not None
        _, addr = res
        assert addr.street == "вул. Острозького"
        assert addr.address_status == "verified"

    popivtsi = norm.normalize_address("UA68040390540018842", "урочищеНовики, №1", "6")
    assert popivtsi is not None
    assert popivtsi[1].street == "урочище Новики"
    assert popivtsi[1].address_status == "verified"

    city_novyky = norm.normalize_address(CITY_ID, "вул. Новики", "1, 2")
    assert city_novyky is not None
    assert city_novyky[1].street == "вул. Новики"
    assert city_novyky[1].address_status == "verified"


def test_move_to_settlement_rule() -> None:
    index = CommunityIndex.from_file(PROFILE_PATH)
    target_rec = index.match_settlement("с. Григорівка (Старокостянтинівська громада)")
    assert target_rec is not None
    target_sid = target_rec.settlement_id
    target_street = target_rec.streets[0].full_name
    norm = AddressNormalizer.from_dicts(
        community_index=index,
        rules_data={
            "rules": [
                {
                    "id": "test-move",
                    "settlement_id": CITY_ID,
                    "type": "move_to_settlement",
                    "from": target_street,
                    "to": target_sid,
                }
            ]
        },
        exclusions_data={"global_patterns": [], "by_settlement": []},
    )
    res = norm.normalize_address(CITY_ID, target_street, "1")
    assert res is not None
    sid, addr = res
    assert sid == target_sid
    assert addr.address_status == "moved"
    assert addr.transformations[0].rule == "move_to_settlement"


def test_unverified_street_is_preserved_not_dropped() -> None:
    norm = _make_normalizer()
    res = norm.normalize_address(CITY_ID, "вулиця Нова Невідома", "3, 1")
    assert res is not None
    _, addr = res
    assert addr.street == "вул. Нова Невідома"
    assert addr.houses == ("1", "3")
    assert addr.address_status == "unverified_street"


def test_live_rem12_fixture_starokostiantyniv_streets_resolution() -> None:
    norm = _make_normalizer()
    doc = lh.fromstring(PLANNED_FIXTURE.read_text(encoding="utf-8"))
    trs = doc.xpath("//table//tbody/tr")

    total_non_excluded = 0
    verified_count = 0
    excluded_streets: list[str] = []
    unverified_streets: list[tuple[str, str]] = []

    for i, tr in enumerate(trs):
        if (tr.get("class") or "") == "street":
            continue
        raw_city = " ".join(tr.xpath(".//p[contains(@class, 'city')]")[0].itertext()).strip()
        settlement = norm.community_index.match_settlement(raw_city)
        if settlement is None:
            continue
        street_row = trs[i + 1]
        for p in street_row.xpath("./td/p"):
            raw_street = " ".join(p.xpath("./strong")[0].itertext()).strip()
            raw_houses = " ".join(
                p.xpath("./span[contains(@class, 'house')]")[0].itertext()
            ).strip()
            res = norm.normalize_address(settlement.settlement_id, raw_street, raw_houses)
            if res is None:
                excluded_streets.append(raw_street)
                continue
            total_non_excluded += 1
            _, addr = res
            if addr.address_status in ("verified", "ambiguous_range", "moved"):
                verified_count += 1
            else:
                unverified_streets.append((settlement.display_name, raw_street))

    assert len(excluded_streets) == 2
    assert all("автодорога" in s.lower() for s in excluded_streets)
    assert total_non_excluded > 0
    match_ratio = verified_count / total_non_excluded
    assert match_ratio >= 0.90, (
        f"Low match ratio {match_ratio:.2%}; unverified={unverified_streets}"
    )

"""Unit and live-fixture tests for CommunityIndex and community-profile.json."""

from __future__ import annotations

import json
from pathlib import Path

from lxml import html as lh

from src.core.community import CommunityIndex, parse_city_cell

ROOT = Path(__file__).resolve().parent.parent.parent
PROFILE_PATH = ROOT / "data" / "reference" / "community-profile.json"
PLANNED_FIXTURE = (
    ROOT / "tests" / "fixtures" / "raw" / "eventlist_planned_rem12_current" / "response.html"
)


def test_community_profile_contains_exact_67_settlements() -> None:
    data = json.loads(PROFILE_PATH.read_text(encoding="utf-8"))
    index = CommunityIndex.from_dict(data)

    assert index.community_id == "UA68040390000011141"
    assert index.oblenergo_rem_id == 12
    assert len(data["starostynski_okruhy"]) == 22
    assert len(index.settlement_by_id) == 67

    city = index.settlement_by_id["UA68040390010084208"]
    assert city.display_name == "м. Старокостянтинів"
    assert city.unit_type == "administrative_center"
    assert len(city.streets) > 100


def test_pershotravneve_alias_resolves_to_berezivka() -> None:
    index = CommunityIndex.from_file(PROFILE_PATH)
    s1 = index.match_settlement("с. Першотравневе (Старокостянтинівська громада)")
    s2 = index.match_settlement("с. Березівка")
    assert s1 is not None
    assert s2 is not None
    assert s1.settlement_id == "UA68040390500019596"
    assert s1.settlement_id == s2.settlement_id
    assert s1.display_name == "с. Березівка"


def test_parse_city_cell_and_rejects_other_communities() -> None:
    assert parse_city_cell("м. Старокостянтинів (Старокостянтинівська громада)") == (
        "м. Старокостянтинів",
        "Старокостянтинівська громада",
    )
    index = CommunityIndex.from_file(PROFILE_PATH)
    assert index.match_settlement("м. Красилів (Красилівська громада)") is None
    assert index.match_settlement("с. Баглайки (Красилівська громада)") is None
    # Same village name in another community must be rejected!
    assert index.match_settlement("с. Григорівка (Красилівська громада)") is None


def test_live_rem12_fixture_100_percent_community_filtering() -> None:
    index = CommunityIndex.from_file(PROFILE_PATH)
    doc = lh.fromstring(PLANNED_FIXTURE.read_text(encoding="utf-8"))
    header_rows = [
        tr for tr in doc.xpath("//table//tbody/tr") if (tr.get("class") or "") != "street"
    ]
    assert len(header_rows) == 112

    matched = []
    rejected = []
    for tr in header_rows:
        city_el = tr.xpath(".//p[contains(@class, 'city')]")[0]
        raw_city = " ".join(city_el.itertext()).strip()
        rec = index.match_settlement(raw_city)
        if rec is None:
            rejected.append(raw_city)
        else:
            matched.append((raw_city, rec))

    assert len(matched) == 8
    assert len(rejected) == 104
    assert all("Старокостянтинівська громада" in raw for raw, _ in matched)
    assert all("Старокостянтинівська громада" not in raw for raw in rejected)

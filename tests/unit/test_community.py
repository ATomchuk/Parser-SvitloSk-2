"""Unit and live-fixture tests for CommunityIndex and community-profile.json."""

from __future__ import annotations

import json
from pathlib import Path

from lxml import html as lh

from src.core.community import CommunityIndex, canonicalize_street_prefix, parse_city_cell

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


def test_stage0_street_prefixes_and_profile_fixes() -> None:
    assert canonicalize_street_prefix("алея Хохтіф") == "алея Хохтіф"
    assert canonicalize_street_prefix("урочище Новики") == "урочище Новики"
    assert canonicalize_street_prefix("вул.Богдана") == "вул. Богдана"
    # Boulevards do not exist in the community; typos "бул."/"б." are not auto-mapped to "б-р"
    assert canonicalize_street_prefix("бул.Острозького") == "бул.Острозького"
    assert canonicalize_street_prefix("б. Острозького") == "б. Острозького"

    index = CommunityIndex.from_file(PROFILE_PATH)
    city_id = "UA68040390010084208"
    krasnosilka_id = "UA68040390320027104"
    popivtsi_id = "UA68040390540018842"

    # алея Хохтіф (canonical without "вул.", alias preserves legacy string)
    for raw in ("алея Хохтіф", "вул. алея Хохтіф"):
        rec = index.match_street(city_id, raw)
        assert rec is not None and rec.full_name == "алея Хохтіф"

    # вул. Кріпосний вал (trailing dot removed, legacy preserved in raw_variants)
    for raw in ("вул. Кріпосний вал", "вул. Кріпосний вал."):
        rec = index.match_street(city_id, raw)
        assert rec is not None and rec.full_name == "вул. Кріпосний вал"

    # с. Красносілка: owner-verified street
    kras = index.match_street(krasnosilka_id, "вул. Красносільська")
    assert kras is not None and kras.full_name == "вул. Красносільська"

    # Option B: с. Попівці | урочище Новики is residential and distinct from
    # м. Старокостянтинів | вул. Новики
    for raw in ("урочище Новики", "урочище Новики, №1", "урочищеНовики, №1"):
        rec = index.match_street(popivtsi_id, raw)
        assert rec is not None and rec.full_name == "урочище Новики"
    city_novyky = index.match_street(city_id, "вул. Новики")
    assert city_novyky is not None and city_novyky.full_name == "вул. Новики"

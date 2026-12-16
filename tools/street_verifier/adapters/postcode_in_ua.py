"""HTML adapter for postcode.in.ua settlement pages."""

from __future__ import annotations

import re

from tools.street_verifier.adapters.base import normalize_external_street, parse_html_document
from tools.street_verifier.models import (
    AdapterParseResult,
    ExternalStreetRecord,
    FetchResult,
    SourceTarget,
)

_INDEX_RE = re.compile(r"\b\d{5}\b")


def parse_postcode_in_ua_html(
    fetch_res: FetchResult,
    target: SourceTarget,
) -> AdapterParseResult:
    """Parse streets and verify community/region hint from postcode.in.ua HTML."""
    if fetch_res.state != "ok":
        return AdapterParseResult(
            source="postcode_in_ua",
            settlement_id=fetch_res.settlement_id,
            url=fetch_res.url,
            state=fetch_res.state,
            detail=fetch_res.error_detail,
        )

    if not fetch_res.html_bytes.strip():
        return AdapterParseResult(
            source="postcode_in_ua",
            settlement_id=fetch_res.settlement_id,
            url=fetch_res.url,
            state="layout_changed",
            detail="Empty HTML body",
        )

    try:
        doc = parse_html_document(fetch_res.html_bytes, fetch_res.encoding)
    except Exception as exc:  # pragma: no cover - defensive lxml parse guard
        return AdapterParseResult(
            source="postcode_in_ua",
            settlement_id=fetch_res.settlement_id,
            url=fetch_res.url,
            state="layout_changed",
            detail=f"HTML parse failure: {exc}",
        )

    h1_texts = [" ".join(el.text_content().split()) for el in doc.xpath("//h1")]
    if not h1_texts:
        return AdapterParseResult(
            source="postcode_in_ua",
            settlement_id=fetch_res.settlement_id,
            url=fetch_res.url,
            state="layout_changed",
            detail="Missing <h1> heading on postcode.in.ua page",
        )

    h1_joined = " | ".join(h1_texts)
    page_head_text = " ".join(
        [
            " ".join(el.text_content().split())
            for el in doc.xpath(
                "//h1|//h2|//div[contains(@class,'bread')]|//p[position()<=3]"
            )
        ]
    )

    if target.expected_region_hint:
        hint_lower = target.expected_region_hint.lower()
        # Allow both abbreviated "... ТГ" and full "... територіальна громада"
        expanded_hint = hint_lower.replace(" тг", " територіальна громада")
        haystack = f"{h1_joined} {page_head_text}".lower()
        if hint_lower not in haystack and expanded_hint not in haystack:
            return AdapterParseResult(
                source="postcode_in_ua",
                settlement_id=fetch_res.settlement_id,
                url=fetch_res.url,
                state="wrong_settlement_match",
                detected_region=h1_joined,
                detail=(
                    f"Expected region hint {target.expected_region_hint!r} "
                    f"not found in {h1_joined!r}"
                ),
            )

    indexes: list[str] = []
    for h2 in doc.xpath("//h2"):
        txt = " ".join(h2.text_content().split())
        if "індекс" in txt.lower():
            for idx in _INDEX_RE.findall(txt):
                if idx not in indexes:
                    indexes.append(idx)

    if target.expected_index and indexes and target.expected_index not in indexes:
        return AdapterParseResult(
            source="postcode_in_ua",
            settlement_id=fetch_res.settlement_id,
            url=fetch_res.url,
            state="wrong_settlement_match",
            detected_region=h1_joined,
            postal_indexes=tuple(indexes),
            detail=f"Expected index {target.expected_index}, got {indexes}",
        )

    street_uls = doc.xpath('//ul[.//li[contains(@class, "letter")]]')
    records: list[ExternalStreetRecord] = []
    seen_canonical: set[str] = set()

    for ul in street_uls:
        for li in ul.xpath("./li"):
            span_els = li.xpath("./span")
            if not span_els:
                continue
            span = span_els[0]
            # Direct text nodes of <span> hold the street name; nested <div> holds "Буд.: ..."
            raw_street = " ".join(" ".join(span.xpath("./text()")).split())
            if not raw_street:
                continue
            houses_div = " ".join(" ".join(span.xpath("./div//text()")).split())
            houses_range = houses_div.replace("Буд.:", "").strip() if houses_div else None

            stype, sname, canonical = normalize_external_street(raw_street)
            if not canonical or canonical in seen_canonical:
                continue
            seen_canonical.add(canonical)
            records.append(
                ExternalStreetRecord(
                    source="postcode_in_ua",
                    raw_street=raw_street,
                    street_type=stype,
                    street_name=sname,
                    canonical_street=canonical,
                    houses_range=houses_range or None,
                    metadata={"postal_indexes": indexes},
                )
            )

    # Guard against layout change when page claims streets exist ("Вулиці ...")
    has_street_heading = any(
        "вулиці" in " ".join(h2.text_content().split()).lower() for h2 in doc.xpath("//h2")
    )
    if has_street_heading and not records:
        return AdapterParseResult(
            source="postcode_in_ua",
            settlement_id=fetch_res.settlement_id,
            url=fetch_res.url,
            state="layout_changed",
            detected_region=h1_joined,
            postal_indexes=tuple(indexes),
            detail="Found streets heading but parsed 0 street items",
        )

    return AdapterParseResult(
        source="postcode_in_ua",
        settlement_id=fetch_res.settlement_id,
        url=fetch_res.url,
        state="ok",
        records=tuple(records),
        detected_region=h1_joined,
        postal_indexes=tuple(indexes),
    )

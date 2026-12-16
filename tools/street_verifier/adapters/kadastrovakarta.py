"""HTML adapter for kadastrovakarta.com.ua settlement pages."""

from __future__ import annotations

import re

from tools.street_verifier.adapters.base import normalize_external_street, parse_html_document
from tools.street_verifier.models import (
    AdapterParseResult,
    ExternalStreetRecord,
    FetchResult,
    SourceTarget,
)

_KATOTTG_RE = re.compile(r"UA\d{17}")
_INDEX_RE = re.compile(r"\b\d{5}\b")


def parse_kadastrovakarta_html(
    fetch_res: FetchResult,
    target: SourceTarget,
) -> AdapterParseResult:
    """Parse streets and verify expected KATOTTG from kadastrovakarta.com.ua HTML."""
    if fetch_res.state != "ok":
        return AdapterParseResult(
            source="kadastrovakarta",
            settlement_id=fetch_res.settlement_id,
            url=fetch_res.url,
            state=fetch_res.state,
            detail=fetch_res.error_detail,
        )

    if not fetch_res.html_bytes.strip():
        return AdapterParseResult(
            source="kadastrovakarta",
            settlement_id=fetch_res.settlement_id,
            url=fetch_res.url,
            state="layout_changed",
            detail="Empty HTML body",
        )

    try:
        doc = parse_html_document(fetch_res.html_bytes, fetch_res.encoding)
    except Exception as exc:  # pragma: no cover - defensive lxml parse guard
        return AdapterParseResult(
            source="kadastrovakarta",
            settlement_id=fetch_res.settlement_id,
            url=fetch_res.url,
            state="layout_changed",
            detail=f"HTML parse failure: {exc}",
        )

    h1_texts = [" ".join(el.text_content().split()) for el in doc.xpath("//h1")]
    if not h1_texts:
        return AdapterParseResult(
            source="kadastrovakarta",
            settlement_id=fetch_res.settlement_id,
            url=fetch_res.url,
            state="layout_changed",
            detail="Missing <h1> heading on kadastrovakarta page",
        )

    detected_katottg: str | None = None
    postal_indexes: list[str] = []
    for dt in doc.xpath("//dt"):
        label = " ".join(dt.text_content().split())
        dd = dt.xpath("following-sibling::dd[1]")
        val = " ".join(dd[0].text_content().split()) if dd else ""
        if "КАТОТТГ" in label:
            m = _KATOTTG_RE.search(val)
            if m:
                detected_katottg = m.group(0)
        elif "Поштові індекси" in label:
            postal_indexes.extend(_INDEX_RE.findall(val))

    if detected_katottg is None:
        return AdapterParseResult(
            source="kadastrovakarta",
            settlement_id=fetch_res.settlement_id,
            url=fetch_res.url,
            state="layout_changed",
            detail="Missing Код КАТОТТГ <dt>/<dd> block",
        )

    if target.expected_katottg and detected_katottg != target.expected_katottg:
        return AdapterParseResult(
            source="kadastrovakarta",
            settlement_id=fetch_res.settlement_id,
            url=fetch_res.url,
            state="wrong_settlement_match",
            detected_katottg=detected_katottg,
            postal_indexes=tuple(postal_indexes),
            detail=(
                f"Expected KATOTTG {target.expected_katottg}, got {detected_katottg}"
            ),
        )

    records: list[ExternalStreetRecord] = []
    seen_canonical: set[str] = set()
    for h2 in doc.xpath("//h2"):
        h2_txt = " ".join(h2.text_content().split())
        if not h2_txt.startswith("Вулиці "):
            continue
        parent = h2.getparent()
        if parent is None:
            continue
        for li in parent.xpath(".//li"):
            raw_street = " ".join(li.text_content().split())
            if not raw_street:
                continue
            stype, sname, canonical = normalize_external_street(raw_street)
            if not canonical or canonical in seen_canonical:
                continue
            seen_canonical.add(canonical)
            records.append(
                ExternalStreetRecord(
                    source="kadastrovakarta",
                    raw_street=raw_street,
                    street_type=stype,
                    street_name=sname,
                    canonical_street=canonical,
                    metadata={"katottg": detected_katottg},
                )
            )

    return AdapterParseResult(
        source="kadastrovakarta",
        settlement_id=fetch_res.settlement_id,
        url=fetch_res.url,
        state="ok",
        records=tuple(records),
        detected_katottg=detected_katottg,
        postal_indexes=tuple(postal_indexes),
    )

"""Generate report.json, report.md, proposed-profile.patch.json, and SOURCES snippet."""

from __future__ import annotations

import json
from dataclasses import asdict
from datetime import datetime
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

from tools.street_verifier.models import SettlementReport, StreetVerdict

KYIV_TZ = ZoneInfo("Europe/Kyiv")


def _verdict_to_dict(v: StreetVerdict) -> dict[str, Any]:
    return {
        "settlement_id": v.settlement_id,
        "display_name": v.display_name,
        "canonical_street": v.canonical_street,
        "street_type": v.street_type,
        "street_name": v.street_name,
        "in_profile": v.in_profile,
        "in_xlsx": v.in_xlsx,
        "in_exclusions": v.in_exclusions,
        "ambiguous_in_rem": v.ambiguous_in_rem,
        "verdict": v.verdict,
        "confirmed_sources": list(v.confirmed_sources),
        "evidences": [asdict(ev) for ev in v.evidences],
        "xlsx_sample_houses": list(v.xlsx_sample_houses),
        "xlsx_rows": list(v.xlsx_rows),
        "proposed_action": v.proposed_action,
        "note": v.note,
        "rename_candidate_target": v.rename_candidate_target,
    }


def build_report_payload(
    reports: list[SettlementReport],
    *,
    xlsx_path: Path | None = None,
    generated_at: str | None = None,
) -> dict[str, Any]:
    """Assemble full JSON-serializable report across evaluated settlements."""
    ts = generated_at or datetime.now(KYIV_TZ).isoformat()
    totals = {
        "settlements_evaluated": len(reports),
        "ambiguous_settlements": sum(1 for r in reports if r.ambiguous_in_rem),
        "streets_total": sum(r.summary["total"] for r in reports),
        "confirmed": sum(r.summary["confirmed"] for r in reports),
        "single_source": sum(r.summary["single_source"] for r in reports),
        "xlsx_only": sum(r.summary["xlsx_only"] for r in reports),
        "profile_only": sum(r.summary["profile_only"] for r in reports),
        "foreign": sum(r.summary["foreign"] for r in reports),
        "renamed_candidate": sum(r.summary["renamed_candidate"] for r in reports),
    }

    source_health: dict[str, dict[str, int]] = {}
    for rep in reports:
        for src, state in rep.source_states.items():
            bucket = source_health.setdefault(src, {})
            bucket[state] = bucket.get(state, 0) + 1

    ambiguous_items: list[dict[str, Any]] = []
    new_in_xlsx_items: list[dict[str, Any]] = []
    for rep in reports:
        for v in rep.verdicts:
            if v.ambiguous_in_rem and v.in_xlsx and not v.in_profile:
                ambiguous_items.append(_verdict_to_dict(v))
            elif (
                (not v.ambiguous_in_rem)
                and v.in_xlsx
                and not v.in_profile
                and not v.in_exclusions
            ):
                new_in_xlsx_items.append(_verdict_to_dict(v))

    return {
        "schema_version": "1.0",
        "generated_at": ts,
        "xlsx_source": str(xlsx_path) if xlsx_path else None,
        "totals": totals,
        "source_health": source_health,
        "ambiguous_in_rem_review": ambiguous_items,
        "new_streets_in_xlsx": new_in_xlsx_items,
        "settlements": [
            {
                "settlement_id": r.settlement_id,
                "display_name": r.display_name,
                "okrug_id": r.okrug_id,
                "okrug_name": r.okrug_name,
                "ambiguous_in_rem": r.ambiguous_in_rem,
                "source_states": dict(r.source_states),
                "source_urls": dict(r.source_urls),
                "summary": dict(r.summary),
                "verdicts": [_verdict_to_dict(v) for v in r.verdicts],
            }
            for r in reports
        ],
    }


def build_proposed_patch(reports: list[SettlementReport]) -> dict[str, Any]:
    """Generate text-only proposed patch for community-profile.json and exclusions.json.

    Strictly omits coordinates, geometry, and polygons per AGENTS.md invariant.
    """
    add_to_profile: list[dict[str, Any]] = []
    add_to_exclusions: list[dict[str, Any]] = []
    review_candidates: list[dict[str, Any]] = []

    for rep in reports:
        for v in rep.verdicts:
            if v.in_profile or v.in_exclusions:
                continue
            if v.proposed_action == "add_to_profile":
                add_to_profile.append(
                    {
                        "settlement_id": v.settlement_id,
                        "display_name": v.display_name,
                        "street": {
                            "type": v.street_type or "вул.",
                            "name": v.street_name,
                            "full_name": v.canonical_street,
                            "verification": "spatial_verified",
                            "sources": list(v.confirmed_sources),
                            "raw_variants": [],
                        },
                        "evidence_urls": {
                            ev.source: ev.url
                            for ev in v.evidences
                            if ev.matched and ev.url
                        },
                    }
                )
            elif v.proposed_action == "review_add_to_profile":
                review_candidates.append(
                    {
                        "settlement_id": v.settlement_id,
                        "display_name": v.display_name,
                        "canonical_street": v.canonical_street,
                        "verdict": v.verdict,
                        "confirmed_sources": list(v.confirmed_sources),
                        "xlsx_rows": list(v.xlsx_rows),
                        "xlsx_sample_houses": list(v.xlsx_sample_houses),
                        "evidence_urls": {
                            ev.source: ev.url
                            for ev in v.evidences
                            if ev.matched and ev.url
                        },
                    }
                )
            elif v.proposed_action == "add_to_exclusions" and v.in_xlsx:
                add_to_exclusions.append(
                    {
                        "settlement_id": v.settlement_id,
                        "display_name": v.display_name,
                        "canonical_street": v.canonical_street,
                        "verdict": v.verdict,
                        "xlsx_rows": list(v.xlsx_rows),
                        "xlsx_sample_houses": list(v.xlsx_sample_houses),
                        "source_urls": dict(rep.source_urls),
                    }
                )

    return {
        "schema_version": "1.0",
        "note": "Text-only proposal for owner review; never auto-applied.",
        "add_to_community_profile": add_to_profile,
        "review_single_source_candidates": review_candidates,
        "add_to_exclusions": add_to_exclusions,
    }


def render_markdown_report(payload: dict[str, Any]) -> str:
    """Render human-readable Markdown report grouped by okrug and settlement."""
    totals = payload["totals"]
    lines: list[str] = [
        "# Звіт звірки вулиць громади (`street-verify`)",
        "",
        f"- **Згенеровано:** `{payload['generated_at']}`",
        f"- **XLSX джерело:** `{payload.get('xlsx_source') or 'не вказано'}`",
        f"- **Опрацьовано н.п.:** `{totals['settlements_evaluated']}` "
        f"(сіл-тезок: `{totals['ambiguous_settlements']}`)",
        f"- **Усього вулиць/кандидатів:** `{totals['streets_total']}` · "
        f"`confirmed`: **{totals['confirmed']}** · "
        f"`single_source`: **{totals['single_source']}** · "
        f"`xlsx_only`: **{totals['xlsx_only']}** · "
        f"`profile_only`: **{totals['profile_only']}** · "
        f"`foreign`: **{totals['foreign']}** · "
        f"`renamed_candidate`: **{totals['renamed_candidate']}**",
        "",
        "## Стани джерел",
        "",
        "| Джерело | Стани |",
        "|---|---|",
    ]
    for src, states in sorted(payload["source_health"].items()):
        summary_str = ", ".join(f"`{k}`: {v}" for k, v in sorted(states.items()))
        lines.append(f"| `{src}` | {summary_str} |")

    amb_items = payload.get("ambiguous_in_rem_review", [])
    lines.extend(["", f"## Розбір сіл-тезок (`ambiguous_in_rem`: {len(amb_items)})", ""])
    if amb_items:
        lines.extend(
            [
                "| Н.п. | Вулиця | Вердикт | Джерела | Рядки XLSX | Будинки | Дія |",
                "|---|---|---|---|---|---|---|",
            ]
        )
        for it in amb_items:
            srcs = ", ".join(it["confirmed_sources"]) or "—"
            rows = ", ".join(str(r) for r in it["xlsx_rows"]) or "—"
            houses = ", ".join(it["xlsx_sample_houses"][:4]) or "—"
            lines.append(
                f"| {it['display_name']} | `{it['canonical_street']}` | "
                f"`{it['verdict']}` | {srcs} | {rows} | {houses} | `{it['proposed_action']}` |"
            )
    else:
        lines.append("Немає нерозподілених вулиць для сіл-тезок у вибірці.")

    new_items = payload.get("new_streets_in_xlsx", [])
    lines.extend(["", f"## Нові вулиці з XLSX поза профілем ({len(new_items)})", ""])
    if new_items:
        for it in new_items:
            srcs = ", ".join(it["confirmed_sources"]) or "немає"
            lines.append(
                f"- **{it['display_name']}** — `{it['canonical_street']}`: "
                f"`{it['verdict']}` (джерела: {srcs}, дія: `{it['proposed_action']}`)"
            )
    else:
        lines.append("Нових неврахованих вулиць у вибірці немає.")

    lines.extend(["", "## Деталізація за населеними пунктами", ""])
    # Group by okrug_name
    by_okrug: dict[str, list[dict[str, Any]]] = {}
    for s in payload["settlements"]:
        key = s.get("okrug_name") or "Адміністративний центр"
        by_okrug.setdefault(key, []).append(s)

    for okrug_name, items in by_okrug.items():
        lines.append(f"### {okrug_name}")
        lines.append("")
        for s in items:
            tag = " *(село-тезка)*" if s["ambiguous_in_rem"] else ""
            st_summary = ", ".join(f"`{k}`={v}" for k, v in s["source_states"].items())
            urls = " · ".join(f"[{k}]({u})" for k, u in s["source_urls"].items())
            sm = s["summary"]
            lines.append(
                f"- **{s['display_name']}** (`{s['settlement_id']}`){tag} — "
                f"confirmed: {sm['confirmed']}, single_source: {sm['single_source']}, "
                f"xlsx_only: {sm['xlsx_only']}, profile_only: {sm['profile_only']} · "
                f"джерела: {st_summary}"
            )
            if urls:
                lines.append(f"  Посилання: {urls}")
        lines.append("")

    return "\n".join(lines).rstrip() + "\n"


def render_sources_snippet(payload: dict[str, Any]) -> str:
    """Render a Provenance block template ready for tools/profile_builder/SOURCES.md."""
    ts = payload["generated_at"][:10]
    totals = payload["totals"]
    return (
        "## Зовнішня звірка вулиць (`street_verifier`)\n\n"
        f"- **Дата прогону:** `{ts}`\n"
        "- **Джерела:**\n"
        "  - `kadastrovakarta`: `https://kadastrovakarta.com.ua/.../starokostyantynivska/<slug>` "
        "(дані КАТОТТГ + OSM)\n"
        "  - `postcode_in_ua`: `https://postcode.in.ua/ua/codes/city/<code>` "
        "(довідник поштових індексів, `Старокостянтинівська ТГ`)\n"
        f"- **Опрацьовано н.п.:** `{totals['settlements_evaluated']}`\n"
        f"- **Підсумки:** `confirmed={totals['confirmed']}`, "
        f"`single_source={totals['single_source']}`, "
        f"`xlsx_only={totals['xlsx_only']}`, `profile_only={totals['profile_only']}`\n"
        "- **ToS / Гігієна:** `robots.txt` перевірено; кеш HTML зберігається локально у "
        "`tmp/street_verify/cache/` (в `.gitignore`); у `community-profile.json` потрапляють "
        "лише текстові назви та теги `sources` без координат і полігонів.\n"
    )


def write_verification_artifacts(
    output_dir: Path,
    reports: list[SettlementReport],
    *,
    xlsx_path: Path | None = None,
    generated_at: str | None = None,
) -> dict[str, Path]:
    """Write report.json, report.md, proposed-profile.patch.json, and SOURCES_SNIPPET.md."""
    output_dir.mkdir(parents=True, exist_ok=True)
    payload = build_report_payload(reports, xlsx_path=xlsx_path, generated_at=generated_at)
    patch = build_proposed_patch(reports)
    md = render_markdown_report(payload)
    snippet = render_sources_snippet(payload)

    report_json_path = output_dir / "report.json"
    report_md_path = output_dir / "report.md"
    patch_path = output_dir / "proposed-profile.patch.json"
    snippet_path = output_dir / "SOURCES_SNIPPET.md"

    report_json_path.write_bytes(
        (json.dumps(payload, ensure_ascii=False, indent=2) + "\n")
        .replace("\r\n", "\n")
        .encode("utf-8")
    )
    patch_path.write_bytes(
        (json.dumps(patch, ensure_ascii=False, indent=2) + "\n")
        .replace("\r\n", "\n")
        .encode("utf-8")
    )
    report_md_path.write_bytes(md.replace("\r\n", "\n").encode("utf-8"))
    snippet_path.write_bytes(snippet.replace("\r\n", "\n").encode("utf-8"))

    return {
        "report_json": report_json_path,
        "report_md": report_md_path,
        "patch_json": patch_path,
        "sources_snippet": snippet_path,
    }

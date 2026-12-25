"""Dual-radar GPV collector, revision state machine, replay, and contour runner."""

from __future__ import annotations

import copy
import json
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Any, Literal
from urllib.parse import urljoin
from zoneinfo import ZoneInfo

from src.core.clock import KYIV_TZ, Clock, SystemClock, ensure_aware, format_iso
from src.core.config import AppConfig, GpvSelectorsConfig, NewsSelectorsConfig, load_config
from src.core.display import refresh_display_channel
from src.core.gpv.grammar import (
    ALL_LIGHT_GRID_48,
    SUBQUEUE_IDS,
    ParsedGpvBlock,
    bind_date,
    extract_gpv_segments,
    extract_news_post_lines,
    grid_to_intervals,
    intervals_to_grid,
    parse_gpv_block,
    parse_news_date,
)
from src.core.gpv.modes import apply_block
from src.core.html import extract_clean_text_lines, parse_html, select_elements
from src.core.http import HttpClient, SourceState
from src.core.rollover import build_empty_gpv_slice, ensure_rollover
from src.core.status import StatusLevel, update_contour_status
from src.core.storage import read_json, refresh_manifest, write_gzip_bytes, write_json_if_changed


@dataclass(frozen=True, slots=True)
class NewsLink:
    """Metadata of a GPV-relevant news item discovered on /post/novini-kompaniji."""

    url: str
    title: str
    pub_date: date | None


@dataclass(frozen=True, slots=True)
class GpvRunResult:
    """Outcome summary returned by run_gpv_contour."""

    contour: Literal["gpv-today", "gpv-tomorrow"]
    target_date: date
    source_state: SourceState
    status: str
    revision: int
    data_changed: bool
    unparsed_notice: str | None = None
    raw_files: tuple[str, ...] = ()
    error: str | None = None


def parse_news_list(
    html_text: str,
    selectors: NewsSelectorsConfig,
    base_url: str,
) -> list[NewsLink]:
    """Extract GPV-related news article links from the company news feed."""
    doc = parse_html(html_text)
    links: list[NewsLink] = []
    for card in select_elements(doc, selectors.item_card):
        anchor_els = select_elements(card, selectors.item_link)
        if not anchor_els:
            continue
        href = anchor_els[0].attrib.get("href", "").strip()
        if not href:
            continue
        title = " ".join(extract_clean_text_lines(anchor_els[0]))
        lowered = title.lower()
        if "гпв" not in lowered and "погодинн" not in lowered:
            continue
        date_els = select_elements(card, selectors.item_date)
        date_text = " ".join(extract_clean_text_lines(date_els[0])) if date_els else ""
        links.append(
            NewsLink(
                url=urljoin(base_url, href),
                title=title,
                pub_date=parse_news_date(date_text),
            )
        )
    return links


def _extract_existing_grids(existing_slice: Mapping[str, Any] | None) -> dict[str, str]:
    grids = {sq: ALL_LIGHT_GRID_48 for sq in SUBQUEUE_IDS}
    if not isinstance(existing_slice, Mapping):
        return grids
    raw_sq = existing_slice.get("subqueues")
    if not isinstance(raw_sq, Mapping):
        return grids
    for sq in SUBQUEUE_IDS:
        entry = raw_sq.get(sq)
        if isinstance(entry, Mapping) and isinstance(entry.get("grid_48"), str):
            grid = entry["grid_48"]
            if len(grid) == 48 and all(ch in ("0", "1") for ch in grid):
                grids[sq] = grid
                continue
        if isinstance(entry, Mapping) and isinstance(entry.get("intervals"), list):
            pairs = [
                (str(it["from"]), str(it["to"]))
                for it in entry["intervals"]
                if isinstance(it, Mapping) and "from" in it and "to" in it
            ]
            if pairs:
                grids[sq] = intervals_to_grid(pairs)
    return grids


def _gpv_html_has_unparsed(
    gpv_html: str | None,
    *,
    target_date: date,
    reference_date: date,
    selectors: GpvSelectorsConfig,
) -> bool:
    """Return True if gpv_html contains any unparsed segment relevant to target_date."""
    if not gpv_html:
        return False
    for seg_lines in extract_gpv_segments(gpv_html, selectors):
        block = parse_gpv_block(seg_lines, reference_date=reference_date)
        if block.mode is None and (
            block.target_date == target_date
            or (block.target_date is None and target_date == reference_date)
        ):
            return True
    return False


def collect_blocks_from_sources(
    gpv_html: str | None,
    news_pages: Sequence[tuple[str, date | None, str | None]],
    *,
    target_date: date,
    reference_date: date,
    selectors: GpvSelectorsConfig,
    news_selectors: NewsSelectorsConfig | None = None,
) -> tuple[list[ParsedGpvBlock], list[str]]:
    """Collect chronological, hash-deduplicated GPV blocks matching target_date."""
    candidates: list[ParsedGpvBlock] = []
    raw_unparsed: list[tuple[date | None, str | None, str]] = []
    seen_hashes: set[str] = set()

    if gpv_html:
        raw_segments = extract_gpv_segments(gpv_html, selectors)
        for seg_lines in reversed(raw_segments):
            block = parse_gpv_block(seg_lines, reference_date=reference_date)
            if block.mode is None:
                if block.target_date == target_date or (
                    block.target_date is None and target_date == reference_date
                ):
                    raw_unparsed.append(
                        (
                            block.target_date,
                            block.update_time,
                            block.unparsed_reason or "Unparsed GPV block",
                        )
                    )
                continue
            if block.target_date == target_date and block.block_hash not in seen_hashes:
                seen_hashes.add(block.block_hash)
                candidates.append(block)

    for news_html, list_pub_date, title_hint in news_pages:
        eff_pub_date = list_pub_date
        eff_title = title_hint
        if news_selectors is not None:
            doc = parse_html(news_html)
            if eff_pub_date is None:
                d_els = select_elements(doc, news_selectors.detail_date)
                if d_els:
                    eff_pub_date = parse_news_date(" ".join(extract_clean_text_lines(d_els[0])))
            if eff_title is None:
                t_els = select_elements(doc, news_selectors.detail_title)
                if t_els:
                    eff_title = " ".join(extract_clean_text_lines(t_els[0]))

        news_segments = extract_gpv_segments(news_html, selectors)
        if not news_segments:
            body_lines = extract_news_post_lines(news_html, selectors)
            news_segments = [body_lines] if body_lines else []

        allow_title_update_time = len(news_segments) == 1
        for seg_lines in reversed(news_segments):
            block = parse_gpv_block(
                seg_lines,
                reference_date=reference_date,
                news_pub_date=eff_pub_date,
                title_hint=eff_title,
                allow_title_update_time=allow_title_update_time,
            )
            if block.mode is None:
                hint_date = (
                    bind_date(
                        eff_title,
                        reference_date=reference_date,
                        news_pub_date=eff_pub_date,
                    )
                    if eff_title
                    else None
                )
                if block.target_date == target_date or hint_date == target_date:
                    raw_unparsed.append(
                        (
                            block.target_date or hint_date,
                            block.update_time,
                            block.unparsed_reason or "Unparsed news GPV block",
                        )
                    )
                continue
            if block.target_date == target_date and block.block_hash not in seen_hashes:
                seen_hashes.add(block.block_hash)
                candidates.append(block)

    valid_date_times: set[tuple[date, str]] = {
        (b.target_date, b.update_time)
        for b in candidates
        if b.target_date is not None and b.update_time is not None
    }
    unparsed_notices = [
        reason
        for u_date, u_time, reason in raw_unparsed
        if not (u_date is not None and u_time is not None and (u_date, u_time) in valid_date_times)
    ]

    return candidates, unparsed_notices


def apply_gpv_blocks(
    existing_slice: Mapping[str, Any] | None,
    blocks: Sequence[ParsedGpvBlock],
    *,
    slice_name: Literal["today", "tomorrow"],
    target_date: date,
    now: datetime,
    source_url: str,
    schema_version: str = "1.0",
    tz: ZoneInfo = KYIV_TZ,
) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    """Apply chronological ParsedGpvBlock items onto an existing or waiting GPV slice."""
    aware_now = ensure_aware(now, tz)
    now_iso = format_iso(aware_now, tz)

    if (
        isinstance(existing_slice, Mapping)
        and existing_slice.get("date") == target_date.isoformat()
    ):
        current_grids = _extract_existing_grids(existing_slice)
        revision = int(existing_slice.get("revision", 0))
        status = str(existing_slice.get("status", "waiting"))
        revisions_summary = [
            copy.deepcopy(dict(item))
            for item in existing_slice.get("revisions_summary", [])
            if isinstance(item, Mapping)
        ]
        latest_changed = [
            str(x) for x in existing_slice.get("changed_subqueues", []) if isinstance(x, str)
        ]
    else:
        base = build_empty_gpv_slice(
            slice_name,
            target_date=target_date,
            generated_at=aware_now,
            source_url=source_url,
            schema_version=schema_version,
            status="waiting",
        )
        current_grids = _extract_existing_grids(base)
        revision = 0
        status = "waiting"
        revisions_summary = []
        latest_changed = []

    applied_hashes = {
        str(entry["block_hash"])
        for entry in revisions_summary
        if isinstance(entry.get("block_hash"), str)
    }
    new_revisions: list[dict[str, Any]] = []
    unparsed_notes: list[str] = []

    for block in blocks:
        if block.target_date != target_date:
            continue
        if block.block_hash in applied_hashes:
            continue
        if block.mode is None:
            unparsed_notes.append(block.unparsed_reason or "Unparsed GPV block")
            continue

        next_grids, changed_sq, apply_err, is_canceled = apply_block(
            current_grids,
            block,
            slice_name=slice_name,
        )
        if apply_err is not None:
            unparsed_notes.append(apply_err)
            continue

        current_grids = next_grids
        applied_hashes.add(block.block_hash)
        revision += 1
        if is_canceled:
            status = "canceled"
        elif revision == 1 and status == "waiting":
            status = "initial"
        else:
            status = "updated"
        latest_changed = list(changed_sq)

        rev_entry: dict[str, Any] = {
            "revision": revision,
            "at": now_iso,
            "mode": block.mode,
            "changed_subqueues": changed_sq,
            "evidence_text": block.evidence_text,
            "block_hash": block.block_hash,
        }
        revisions_summary.append(rev_entry)
        new_revisions.append(rev_entry)

    payload: dict[str, Any] = {
        "schema_version": schema_version,
        "dataset": "gpv",
        "slice": slice_name,
        "date": target_date.isoformat(),
        "status": status,
        "revision": revision,
        "generated_at": now_iso,
        "source_url": source_url,
        "subqueues": {
            sq: {
                "intervals": grid_to_intervals(current_grids[sq]),
                "grid_48": current_grids[sq],
            }
            for sq in SUBQUEUE_IDS
        },
    }
    if latest_changed or revisions_summary:
        payload["changed_subqueues"] = latest_changed
    if revisions_summary:
        payload["revisions_summary"] = revisions_summary
    if unparsed_notes:
        payload["unparsed_notice"] = "; ".join(unparsed_notes)

    return payload, new_revisions


def replay_gpv_day(
    blocks: Sequence[ParsedGpvBlock | tuple[ParsedGpvBlock, Literal["today", "tomorrow"]]],
    *,
    slice_name: Literal["today", "tomorrow"],
    target_date: date,
    now: datetime,
    source_url: str,
    schema_version: str = "1.0",
    tz: ZoneInfo = KYIV_TZ,
) -> dict[str, Any]:
    """Deterministically reconstruct a GPV slice across chronological tomorrow/today steps."""
    state: dict[str, Any] | None = None
    for item in blocks:
        if isinstance(item, tuple):
            block, step_slice = item
        else:
            block, step_slice = item, slice_name
        state, _ = apply_gpv_blocks(
            state,
            [block],
            slice_name=step_slice,
            target_date=target_date,
            now=now,
            source_url=source_url,
            schema_version=schema_version,
            tz=tz,
        )
    if state is None:
        state, _ = apply_gpv_blocks(
            None,
            [],
            slice_name=slice_name,
            target_date=target_date,
            now=now,
            source_url=source_url,
            schema_version=schema_version,
            tz=tz,
        )
    state["slice"] = slice_name
    return state


def run_gpv_contour(
    data_dir: Path,
    config: AppConfig,
    *,
    slice_name: Literal["today", "tomorrow"],
    http_client: HttpClient,
    clock: Clock | None = None,
    save_raw: bool = True,
    quiet_noop: bool = False,
    run_id: str | None = None,
    trigger: str | None = None,
) -> GpvRunResult:
    """Execute dual-radar GPV fetch, state update, archiving, and status write."""
    tz = ZoneInfo(config.project.timezone)
    active_clock = clock or SystemClock(tz=tz)
    now = ensure_aware(active_clock.now(), tz)
    today = now.date()
    target_date = today if slice_name == "today" else today + timedelta(days=1)
    contour: Literal["gpv-today", "gpv-tomorrow"] = (
        "gpv-today" if slice_name == "today" else "gpv-tomorrow"
    )

    ensure_rollover(data_dir, config, clock=active_clock)

    prev_status = read_json(data_dir / "status" / f"{contour}.json")
    prev_details: Mapping[str, Any] = (
        prev_status["details"]
        if isinstance(prev_status, Mapping) and isinstance(prev_status.get("details"), Mapping)
        else {}
    )
    raw_prev_ss = prev_status.get("source_state") if isinstance(prev_status, Mapping) else None
    prev_source_state: SourceState = "empty" if raw_prev_ss == "empty" else "ok"
    same_target_date = prev_details.get("target_date") == target_date.isoformat()
    raw_seen_urls = prev_details.get("seen_news_urls") if same_target_date else None
    seen_news_urls: set[str] = (
        {u for u in raw_seen_urls if isinstance(u, str) and u}
        if isinstance(raw_seen_urls, list)
        else set()
    )
    raw_seen_titles = prev_details.get("seen_news_titles") if same_target_date else None
    seen_news_titles: dict[str, str] = (
        {
            k: v
            for k, v in raw_seen_titles.items()
            if isinstance(k, str) and isinstance(v, str) and k and v
        }
        if isinstance(raw_seen_titles, Mapping)
        else {}
    )
    prev_gpv_etag = (
        prev_details.get("gpv_etag")
        if same_target_date and isinstance(prev_details.get("gpv_etag"), str)
        else None
    )
    prev_gpv_lm = (
        prev_details.get("gpv_last_modified")
        if same_target_date and isinstance(prev_details.get("gpv_last_modified"), str)
        else None
    )
    prev_nl_etag = (
        prev_details.get("news_list_etag")
        if same_target_date and isinstance(prev_details.get("news_list_etag"), str)
        else None
    )
    prev_nl_lm = (
        prev_details.get("news_list_last_modified")
        if same_target_date and isinstance(prev_details.get("news_list_last_modified"), str)
        else None
    )

    gpv_headers: dict[str, str] = {}
    if prev_gpv_etag:
        gpv_headers["If-None-Match"] = prev_gpv_etag
    if prev_gpv_lm:
        gpv_headers["If-Modified-Since"] = prev_gpv_lm

    gpv_fetch = http_client.get(config.sources.gpv_page, headers=gpv_headers or None)
    if gpv_fetch.state != "ok" or gpv_fetch.response is None:
        status_level: StatusLevel = "error" if gpv_fetch.state == "blocked" else "degraded"
        preserved_details: dict[str, Any] = {
            k: v
            for k, v in prev_details.items()
            if k not in {"maintenance_since", "maintenance_message"}
        }
        if gpv_fetch.state == "maintenance" and gpv_fetch.maintenance_message:
            preserved_details["maintenance_message"] = gpv_fetch.maintenance_message
        raw_diag: list[str] = []
        if (
            save_raw
            and gpv_fetch.state == "maintenance"
            and raw_prev_ss != "maintenance"
            and gpv_fetch.response is not None
        ):
            raw_dir = data_dir / "operational" / "raw" / today.isoformat()
            stamp = now.strftime("%H%M%S")
            diag_file = raw_dir / f"{contour}_{stamp}_maintenance.html.gz"
            diag_bytes = gpv_fetch.response.content or gpv_fetch.response.text.encode("utf-8")
            write_gzip_bytes(diag_file, diag_bytes)
            raw_diag.append(diag_file.relative_to(data_dir).as_posix())
        update_contour_status(
            data_dir,
            contour,
            schema_version=config.project.schema_version,
            status=status_level,
            source_state=gpv_fetch.state,
            checked_at=now,
            data_changed=False,
            error=gpv_fetch.error,
            details=preserved_details or None,
            record_telemetry=True,
            run_id=run_id,
            trigger=trigger,
        )
        existing_slice = read_json(data_dir / "gpv" / f"{slice_name}.json")
        return GpvRunResult(
            contour=contour,
            target_date=target_date,
            source_state=gpv_fetch.state,
            status=str(existing_slice.get("status", "waiting"))
            if isinstance(existing_slice, Mapping)
            else "waiting",
            revision=int(existing_slice.get("revision", 0))
            if isinstance(existing_slice, Mapping)
            else 0,
            data_changed=False,
            raw_files=tuple(raw_diag),
            error=gpv_fetch.error,
        )

    gpv_resp = gpv_fetch.response
    gpv_etag = gpv_resp.headers.get("etag") or prev_gpv_etag
    gpv_last_modified = gpv_resp.headers.get("last-modified") or prev_gpv_lm
    gpv_not_modified = gpv_resp.status_code == 304
    gpv_html: str | None = None
    raw_captures: list[tuple[str, bytes]] = []

    if not gpv_not_modified:
        gpv_html = gpv_resp.text
        try:
            gpv_doc = parse_html(gpv_html)
            has_post = bool(select_elements(gpv_doc, config.selectors.gpv.post_container))
        except ValueError:
            has_post = False

        if not has_post:
            err_msg = f"Missing post container '{config.selectors.gpv.post_container}' on gpv_page"
            preserved_layout_details: dict[str, Any] = {
                k: v
                for k, v in prev_details.items()
                if k not in {"maintenance_since", "maintenance_message"}
            }
            raw_diag_layout: list[str] = []
            if save_raw and raw_prev_ss != "layout_changed":
                raw_dir = data_dir / "operational" / "raw" / today.isoformat()
                stamp = now.strftime("%H%M%S")
                diag_file = raw_dir / f"{contour}_{stamp}_layout_changed.html.gz"
                diag_bytes = gpv_resp.content or gpv_html.encode("utf-8")
                write_gzip_bytes(diag_file, diag_bytes)
                raw_diag_layout.append(diag_file.relative_to(data_dir).as_posix())
            update_contour_status(
                data_dir,
                contour,
                schema_version=config.project.schema_version,
                status="error",
                source_state="layout_changed",
                checked_at=now,
                data_changed=False,
                error=err_msg,
                details=preserved_layout_details or None,
                record_telemetry=True,
                run_id=run_id,
                trigger=trigger,
            )
            existing_slice = read_json(data_dir / "gpv" / f"{slice_name}.json")
            return GpvRunResult(
                contour=contour,
                target_date=target_date,
                source_state="layout_changed",
                status=str(existing_slice.get("status", "waiting"))
                if isinstance(existing_slice, Mapping)
                else "waiting",
                revision=int(existing_slice.get("revision", 0))
                if isinstance(existing_slice, Mapping)
                else 0,
                data_changed=False,
                raw_files=tuple(raw_diag_layout),
                error=err_msg,
            )
        raw_captures.append(("gpv_page", gpv_resp.content or gpv_html.encode("utf-8")))

    gpv_has_unparsed = _gpv_html_has_unparsed(
        gpv_html,
        target_date=target_date,
        reference_date=today,
        selectors=config.selectors.gpv,
    )

    # Secondary radar: check company news feed for articles matching target_date.
    news_headers: dict[str, str] = {}
    if not gpv_has_unparsed:
        if prev_nl_etag:
            news_headers["If-None-Match"] = prev_nl_etag
        if prev_nl_lm:
            news_headers["If-Modified-Since"] = prev_nl_lm

    news_pages: list[tuple[str, date | None, str | None]] = []
    newly_fetched_news_urls: set[str] = set()
    fetched_news_titles: dict[str, str] = {}
    news_list_etag = prev_nl_etag
    news_list_last_modified = prev_nl_lm

    news_list_fetch = http_client.get(config.sources.news_list, headers=news_headers or None)
    if news_list_fetch.state == "ok" and news_list_fetch.response is not None:
        nl_resp = news_list_fetch.response
        news_list_etag = nl_resp.headers.get("etag") or news_list_etag
        news_list_last_modified = nl_resp.headers.get("last-modified") or news_list_last_modified
        if nl_resp.status_code != 304:
            raw_captures.append(
                (
                    "news_list",
                    nl_resp.content or nl_resp.text.encode("utf-8"),
                )
            )
            try:
                news_links = parse_news_list(
                    nl_resp.text,
                    config.selectors.news,
                    config.sources.base_url,
                )
            except ValueError:
                news_links = []

            matched_links = [
                link
                for link in news_links
                if bind_date(link.title, reference_date=today, news_pub_date=link.pub_date)
                == target_date
            ]
            # News list is newest-first; fetch up to 3 oldest-first,
            # re-fetching edited titles or when gpv_page has unparsed stubs.
            for idx, link in enumerate(reversed(matched_links[:3]), start=1):
                should_fetch = (
                    link.url not in seen_news_urls
                    or seen_news_titles.get(link.url) != link.title
                    or gpv_has_unparsed
                )
                if not should_fetch:
                    continue
                http_client.polite_pause()
                item_fetch = http_client.get(link.url)
                if item_fetch.state == "ok" and item_fetch.response is not None:
                    raw_captures.append(
                        (
                            f"news_item_{idx}",
                            item_fetch.response.content or item_fetch.response.text.encode("utf-8"),
                        )
                    )
                    news_pages.append((item_fetch.response.text, link.pub_date, link.title))
                    newly_fetched_news_urls.add(link.url)
                    fetched_news_titles[link.url] = link.title

    blocks, unparsed_notices = collect_blocks_from_sources(
        gpv_html,
        news_pages,
        target_date=target_date,
        reference_date=today,
        selectors=config.selectors.gpv,
        news_selectors=config.selectors.news,
    )

    slice_path = data_dir / "gpv" / f"{slice_name}.json"
    existing_slice = read_json(slice_path)
    updated_slice, new_revisions = apply_gpv_blocks(
        existing_slice if isinstance(existing_slice, Mapping) else None,
        blocks,
        slice_name=slice_name,
        target_date=target_date,
        now=now,
        source_url=config.sources.gpv_page,
        schema_version=config.project.schema_version,
        tz=tz,
    )

    if (
        gpv_not_modified
        and isinstance(existing_slice, Mapping)
        and isinstance(existing_slice.get("unparsed_notice"), str)
        and not updated_slice.get("unparsed_notice")
    ):
        updated_slice["unparsed_notice"] = existing_slice["unparsed_notice"]

    if unparsed_notices:
        combined = "; ".join(
            dict.fromkeys(
                [
                    *(
                        [str(updated_slice["unparsed_notice"])]
                        if updated_slice.get("unparsed_notice")
                        else []
                    ),
                    *unparsed_notices,
                ]
            )
        )
        updated_slice["unparsed_notice"] = combined

    changed = write_json_if_changed(slice_path, updated_slice)
    if changed or not (data_dir / "manifest.json").is_file():
        refresh_display_channel(data_dir, now, current_contour_ok=contour)
        refresh_manifest(data_dir, now)

    raw_paths: list[str] = []
    if save_raw:
        stamp = now.strftime("%H%M%S")
        if raw_captures and (not quiet_noop or changed or bool(unparsed_notices)):
            raw_dir = data_dir / "operational" / "raw" / today.isoformat()
            for label, payload_bytes in raw_captures:
                raw_file = raw_dir / f"{contour}_{stamp}_{label}.html.gz"
                write_gzip_bytes(raw_file, payload_bytes)
                raw_paths.append(raw_file.relative_to(data_dir).as_posix())

        if new_revisions:
            rev_dir = data_dir / "operational" / "revisions" / target_date.isoformat()
            rev_file = rev_dir / f"{contour}_{stamp}_r{updated_slice['revision']}.jsonl.gz"
            jsonl_bytes = (
                "\n".join(json.dumps(item, ensure_ascii=False) for item in new_revisions) + "\n"
            ).encode("utf-8")
            write_gzip_bytes(rev_file, jsonl_bytes)
            raw_paths.append(rev_file.relative_to(data_dir).as_posix())

    final_notice = (
        str(updated_slice["unparsed_notice"])
        if isinstance(updated_slice.get("unparsed_notice"), str)
        else None
    )
    if blocks:
        out_source_state: SourceState = "ok"
    elif gpv_not_modified:
        out_source_state = prev_source_state
    else:
        out_source_state = "empty"

    merged_seen_titles = dict(sorted({**seen_news_titles, **fetched_news_titles}.items()))
    out_status: StatusLevel = "attention" if final_notice else "ok"
    details_payload: dict[str, Any] = {
        "target_date": target_date.isoformat(),
        "revision": updated_slice["revision"],
        "slice_status": updated_slice["status"],
        "seen_news_urls": sorted(seen_news_urls | newly_fetched_news_urls),
        "seen_news_titles": merged_seen_titles,
    }
    if gpv_etag:
        details_payload["gpv_etag"] = gpv_etag
    if gpv_last_modified:
        details_payload["gpv_last_modified"] = gpv_last_modified
    if news_list_etag:
        details_payload["news_list_etag"] = news_list_etag
    if news_list_last_modified:
        details_payload["news_list_last_modified"] = news_list_last_modified

    etag_updated = (gpv_etag is not None and gpv_etag != prev_gpv_etag) or (
        news_list_etag is not None and news_list_etag != prev_nl_etag
    )
    news_cache_changed = bool(newly_fetched_news_urls - seen_news_urls) or any(
        seen_news_titles.get(u) != t for u, t in fetched_news_titles.items()
    )
    update_contour_status(
        data_dir,
        contour,
        schema_version=config.project.schema_version,
        status=out_status,
        source_state=out_source_state,
        checked_at=now,
        data_changed=changed,
        error=final_notice,
        details=details_payload,
        record_telemetry=True,
        skip_write_if_unchanged=quiet_noop and not news_cache_changed and not etag_updated,
        run_id=run_id,
        trigger=trigger,
    )

    return GpvRunResult(
        contour=contour,
        target_date=target_date,
        source_state=out_source_state,
        status=str(updated_slice["status"]),
        revision=int(updated_slice["revision"]),
        data_changed=changed,
        unparsed_notice=final_notice,
        raw_files=tuple(raw_paths),
        error=None,
    )


def execute_gpv_from_paths(
    config_path: Path,
    data_dir: Path,
    *,
    slice_name: Literal["today", "tomorrow"],
    save_raw: bool = True,
    quiet_noop: bool = False,
    run_id: str | None = None,
    trigger: str | None = None,
    http_client: HttpClient | None = None,
    clock: Clock | None = None,
) -> GpvRunResult:
    """Load config and execute GPV contour."""
    config = load_config(config_path)
    tz = ZoneInfo(config.project.timezone)
    active_clock = clock or SystemClock(tz=tz)
    client = http_client or HttpClient(config.http, clock=active_clock)
    return run_gpv_contour(
        data_dir,
        config,
        slice_name=slice_name,
        http_client=client,
        clock=active_clock,
        save_raw=save_raw,
        quiet_noop=quiet_noop,
        run_id=run_id,
        trigger=trigger,
    )

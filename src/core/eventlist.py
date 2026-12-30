"""HTML parser, stateless HTTP pagination, and outage pipeline runner for hoe.com.ua."""

from __future__ import annotations

import hashlib
import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Any, Literal
from zoneinfo import ZoneInfo

from src.core.clock import KYIV_TZ, Clock, SystemClock, ensure_aware
from src.core.community import CommunityIndex, SettlementRecord
from src.core.config import AppConfig, EventlistSelectorsConfig, load_config
from src.core.display import refresh_display_channel
from src.core.html import (
    block_sha256,
    element_has_classes,
    extract_clean_text_lines,
    parse_html,
    select_elements,
)
from src.core.http import (
    DEFAULT_EVENTLIST_COLUMNS,
    HttpClient,
    SourceState,
    classify_eventlist_html,
    extract_maintenance_message,
    resolve_eventlist_columns,
)
from src.core.identity import (
    ObservedEvent,
    _merge_address_lists,
    build_address_slice,
    reconcile_events,
)
from src.core.normalize import AddressNormalizer
from src.core.rollover import ensure_rollover, filter_events_for_day, filter_events_for_horizon
from src.core.status import (
    StatusLevel,
    UnrecognizedObservation,
    update_contour_status,
    update_unrecognized_addresses,
)
from src.core.storage import read_json, refresh_manifest, write_gzip_bytes, write_json_if_changed

_HOE_DATETIME_RE = re.compile(r"(\d{2})\.(\d{2})\.(\d{4})\s+(\d{2}):(\d{2})")
_CITY_TRAILING_TAG_RE = re.compile(r"^(.*?)(\([^()]+\))\s*$")


@dataclass(frozen=True, slots=True)
class RawStreetItem:
    """Single street + houses entry extracted from an event's <tr class='street'>."""

    raw_street: str
    raw_houses: str


@dataclass(frozen=True, slots=True)
class RawOutageRow:
    """Single parsed logical outage row paired from <tr> + <tr class='street'>."""

    raw_city: str
    work_type_label: str
    created_raw: str | None
    starts_at: datetime
    ends_at: datetime | None
    streets: tuple[RawStreetItem, ...]
    source_row_key: str


@dataclass(frozen=True, slots=True)
class EventlistFetchOutcome:
    """Result of stateless paginated POST fetching from /shutdown/eventlist."""

    state: SourceState
    rows: tuple[RawOutageRow, ...]
    raw_pages: tuple[bytes, ...]
    error: str | None = None
    pages_fetched: int = 0
    maintenance_message: str | None = None


@dataclass(frozen=True, slots=True)
class ContourRunResult:
    """Outcome summary returned by run_outages_contour."""

    contour: Literal["emergency", "planned"]
    source_state: SourceState
    data_changed: bool
    events_count: int
    unrecognized_count: int
    raw_files: tuple[str, ...] = ()
    error: str | None = None


def format_daterange(start_date: date, end_date: date) -> str:
    """Format DateRange parameter expected by hoe.com.ua POST /shutdown/eventlist."""
    return f"{start_date:%d.%m.%Y} - {end_date:%d.%m.%Y}"


def parse_hoe_datetime(raw_text: str, tz: ZoneInfo = KYIV_TZ) -> datetime | None:
    """Parse 'DD.MM.YYYY HH:MM' into an aware datetime in tz, or None if blank/invalid."""
    match = _HOE_DATETIME_RE.search(raw_text)
    if match is None:
        return None
    day, month, year, hour, minute = (int(group) for group in match.groups())
    try:
        return datetime(year, month, day, hour, minute, tzinfo=tz)
    except ValueError:
        return None


def split_city_entries(raw_city: str) -> list[str]:
    """Split multi-settlement city cell while preserving any trailing community tag."""
    cleaned = re.sub(r"\s+", " ", raw_city).strip()
    if not cleaned:
        return []
    tag_match = _CITY_TRAILING_TAG_RE.match(cleaned)
    body = tag_match.group(1).strip() if tag_match else cleaned
    tag = f" {tag_match.group(2).strip()}" if tag_match else ""
    parts = [part.strip() for part in re.split(r"[,;]+", body) if part.strip()]
    if len(parts) <= 1:
        return [cleaned]
    return [f"{part}{tag}" if tag and "(" not in part else part for part in parts]


def parse_eventlist_table(
    html_text: str,
    selectors: EventlistSelectorsConfig,
    *,
    tz: ZoneInfo = KYIV_TZ,
) -> list[RawOutageRow]:
    """Parse paired <tr> + <tr class='street'> outage rows from eventlist HTML."""
    doc = parse_html(html_text)
    tables = select_elements(doc, selectors.table)
    if tables:
        col_map = resolve_eventlist_columns(tables[0])
        if col_map is None:
            return []
    else:
        col_map = DEFAULT_EVENTLIST_COLUMNS
    min_cols = max(col_map.city, col_map.starts, col_map.ends) + 1
    rows = select_elements(doc, selectors.tbody_rows)
    parsed: list[RawOutageRow] = []

    idx = 0
    while idx < len(rows):
        header_row = rows[idx]
        if element_has_classes(header_row, selectors.street_row_class):
            idx += 1
            continue

        tds = [
            child
            for child in header_row
            if isinstance(child.tag, str) and child.tag.lower() == "td"
        ]
        if len(tds) < min_cols:
            idx += 1
            continue

        street_row = (
            rows[idx + 1]
            if idx + 1 < len(rows)
            and element_has_classes(rows[idx + 1], selectors.street_row_class)
            else None
        )
        idx += 2 if street_row is not None else 1

        city_nodes = select_elements(header_row, selectors.city)
        raw_city = (
            " ".join(extract_clean_text_lines(city_nodes[0]))
            if city_nodes
            else " ".join(extract_clean_text_lines(tds[col_map.city]))
        )
        work_type_label = (
            " ".join(extract_clean_text_lines(tds[col_map.work_type]))
            if col_map.work_type is not None and col_map.work_type < len(tds)
            else ""
        )
        created_raw = (
            (" ".join(extract_clean_text_lines(tds[col_map.created])) or None)
            if col_map.created is not None and col_map.created < len(tds)
            else None
        )
        starts_raw = " ".join(extract_clean_text_lines(tds[col_map.starts]))
        ends_raw = " ".join(extract_clean_text_lines(tds[col_map.ends]))

        starts_at = parse_hoe_datetime(starts_raw, tz=tz)
        if starts_at is None:
            continue
        ends_at = parse_hoe_datetime(ends_raw, tz=tz) if ends_raw else None

        streets: list[RawStreetItem] = []
        if street_row is not None:
            for item_el in select_elements(street_row, selectors.street_item):
                name_els = select_elements(item_el, selectors.street_name)
                houses_els = select_elements(item_el, selectors.street_houses)
                street_text = (
                    " ".join(extract_clean_text_lines(name_els[0]))
                    if name_els
                    else " ".join(extract_clean_text_lines(item_el))
                )
                houses_text = (
                    " ".join(extract_clean_text_lines(houses_els[0])) if houses_els else ""
                )
                if street_text:
                    streets.append(RawStreetItem(raw_street=street_text, raw_houses=houses_text))

        street_sig = ",".join(sorted(s.raw_street for s in streets))
        end_sig = ends_at.isoformat() if ends_at is not None else ""
        source_row_key = "|".join(
            [
                work_type_label,
                raw_city,
                created_raw or "",
                starts_at.isoformat(),
                end_sig,
                street_sig,
            ]
        )
        parsed.append(
            RawOutageRow(
                raw_city=raw_city,
                work_type_label=work_type_label,
                created_raw=created_raw,
                starts_at=starts_at,
                ends_at=ends_at,
                streets=tuple(streets),
                source_row_key=source_row_key,
            )
        )

    return parsed


def extract_max_page(html_text: str, selectors: EventlistSelectorsConfig) -> int:
    """Inspect .pagination a[data-page] elements and return highest page number >= 1."""
    doc = parse_html(html_text)
    max_page = 1
    for link in select_elements(doc, selectors.pagination_links):
        raw_page = link.attrib.get("data-page", "").strip()
        if raw_page.isdigit():
            max_page = max(max_page, int(raw_page))
    return max_page


def fetch_eventlist(
    client: HttpClient,
    config: AppConfig,
    *,
    kind: Literal["emergency", "planned"],
    date_from: date,
    date_to: date,
    tz: ZoneInfo = KYIV_TZ,
) -> EventlistFetchOutcome:
    """Perform stateless paginated POST fetches against /shutdown/eventlist."""
    type_id = (
        config.sources.type_ids.emergency
        if kind == "emergency"
        else config.sources.type_ids.planned
    )
    daterange = format_daterange(date_from, date_to)
    headers = {
        "X-Requested-With": "XMLHttpRequest",
        "Referer": config.sources.shutdown_page,
    }

    all_rows: list[RawOutageRow] = []
    raw_pages: list[bytes] = []
    seen_hashes: set[str] = set()
    max_target_pages = 1

    for page in range(1, config.http.max_pages + 1):
        if page > 1 and page > max_target_pages:
            break
        if page > 1:
            client.polite_pause()

        result = client.post(
            config.sources.eventlist_endpoint,
            headers=headers,
            data={
                "TypeId": type_id,
                "RemId": config.community.rem_id,
                "DateRange": daterange,
                "PageNumber": page,
            },
        )
        if result.state != "ok" or result.response is None:
            if (
                result.state == "http_error"
                and result.response is not None
                and result.response.status_code == 405
            ):
                probe = client.get(config.sources.shutdown_page)
                if probe.state == "maintenance":
                    return EventlistFetchOutcome(
                        state="maintenance",
                        rows=(),
                        raw_pages=(),
                        error=probe.error,
                        pages_fetched=page,
                        maintenance_message=probe.maintenance_message,
                    )
            return EventlistFetchOutcome(
                state=result.state,
                rows=(),
                raw_pages=(),
                error=result.error,
                pages_fetched=page,
                maintenance_message=result.maintenance_message,
            )

        html_text = result.response.text
        page_state = classify_eventlist_html(html_text, config.selectors.eventlist)
        if page_state in {"layout_changed", "blocked", "http_error", "maintenance"}:
            return EventlistFetchOutcome(
                state=page_state,
                rows=(),
                raw_pages=(),
                error=(
                    "Remote source under maintenance"
                    if page_state == "maintenance"
                    else f"Unexpected eventlist page state '{page_state}' on page {page}"
                ),
                pages_fetched=page,
                maintenance_message=(
                    extract_maintenance_message(html_text) if page_state == "maintenance" else None
                ),
            )

        raw_bytes = result.response.content or html_text.encode("utf-8")
        if page_state == "empty":
            if page == 1:
                raw_pages.append(raw_bytes)
                return EventlistFetchOutcome(
                    state="empty",
                    rows=(),
                    raw_pages=tuple(raw_pages),
                    error=None,
                    pages_fetched=1,
                )
            break

        page_hash = block_sha256(extract_clean_text_lines(parse_html(html_text)))
        if page_hash in seen_hashes:
            break
        seen_hashes.add(page_hash)
        raw_pages.append(raw_bytes)

        page_rows = parse_eventlist_table(html_text, config.selectors.eventlist, tz=tz)
        all_rows.extend(page_rows)

        if page == 1:
            max_target_pages = min(
                extract_max_page(html_text, config.selectors.eventlist),
                config.http.max_pages,
            )
            if max_target_pages <= 1:
                break

    return EventlistFetchOutcome(
        state="ok",
        rows=tuple(all_rows),
        raw_pages=tuple(raw_pages),
        error=None,
        pages_fetched=len(raw_pages),
    )


def build_observed_events(
    rows: Sequence[RawOutageRow],
    *,
    kind: Literal["emergency", "planned"],
    community_index: CommunityIndex,
    normalizer: AddressNormalizer,
) -> tuple[list[ObservedEvent], list[UnrecognizedObservation]]:
    """Filter raw rows to target community, normalize addresses, and split multi-settlement rows."""
    observed: list[ObservedEvent] = []
    unrecognized: list[UnrecognizedObservation] = []

    for row in rows:
        city_entries = split_city_entries(row.raw_city)
        matched_settlements: list[SettlementRecord] = []
        seen_sids: set[str] = set()
        for entry in city_entries:
            settlement = community_index.match_settlement(entry)
            if settlement is not None and settlement.settlement_id not in seen_sids:
                seen_sids.add(settlement.settlement_id)
                matched_settlements.append(settlement)

        if not matched_settlements:
            continue

        row_events: list[tuple[str, list[dict[str, Any]]]] = []
        for settlement in matched_settlements:
            by_target_sid: dict[str, list[dict[str, Any]]] = {}
            had_raw_streets = bool(row.streets)

            for raw_st in row.streets:
                norm_result = normalizer.normalize_address(
                    settlement.settlement_id,
                    raw_st.raw_street,
                    raw_st.raw_houses,
                )
                if norm_result is None:
                    continue
                target_sid, norm_addr = norm_result
                target_settlement = community_index.settlement_by_id[target_sid]
                if norm_addr.address_status == "unverified_street":
                    unrecognized.append(
                        UnrecognizedObservation(
                            settlement_id=target_sid,
                            settlement=target_settlement.display_name,
                            raw_street=raw_st.raw_street,
                            houses=norm_addr.houses,
                        )
                    )
                by_target_sid.setdefault(target_sid, []).append(norm_addr.to_dict())

            if not had_raw_streets:
                by_target_sid.setdefault(settlement.settlement_id, [])

            for target_sid, addr_list in by_target_sid.items():
                merged = _merge_address_lists([addr_list]) if addr_list else []
                row_events.append((target_sid, merged))

        if not row_events:
            continue

        shared_group_id: str | None = None
        if len(row_events) >= 2:
            group_digest = hashlib.sha1(row.source_row_key.encode("utf-8")).hexdigest()[:8]
            shared_group_id = f"grp-{group_digest}"

        for target_sid, merged_addrs in row_events:
            target_settlement = community_index.settlement_by_id[target_sid]
            observed.append(
                ObservedEvent(
                    kind=kind,
                    work_type_label=row.work_type_label,
                    created_at_source=row.created_raw,
                    starts_at=row.starts_at,
                    ends_at=row.ends_at,
                    territory=target_settlement.to_territory_dict(community_index.community_id),
                    addresses=tuple(merged_addrs),
                    group_id=shared_group_id,
                )
            )

    return observed, unrecognized


def _collect_previous_events(
    data_dir: Path,
    kind: Literal["emergency", "planned"],
) -> list[Mapping[str, Any]]:
    slices: tuple[str, ...] = ("today.json", "tomorrow.json")
    if kind == "planned":
        slices = ("today.json", "tomorrow.json", "upcoming.json")
    pooled: list[Mapping[str, Any]] = []
    for rel_name in slices:
        payload = read_json(data_dir / kind / rel_name)
        if isinstance(payload, Mapping):
            raw_events = payload.get("events", [])
            if isinstance(raw_events, list):
                pooled.extend(ev for ev in raw_events if isinstance(ev, Mapping))
    return pooled


def run_outages_contour(
    data_dir: Path,
    config: AppConfig,
    *,
    kind: Literal["emergency", "planned"],
    community_index: CommunityIndex,
    normalizer: AddressNormalizer,
    http_client: HttpClient,
    clock: Clock | None = None,
    save_raw: bool = True,
    quiet_noop: bool = False,
    heartbeat_minutes: int | None = None,
    run_id: str | None = None,
    trigger: str | None = None,
) -> ContourRunResult:
    """Execute full outage pipeline for emergency or planned contour."""
    tz = ZoneInfo(config.project.timezone)
    active_clock = clock or SystemClock(tz=tz)
    now = ensure_aware(active_clock.now(), tz)
    today = now.date()

    ensure_rollover(data_dir, config, clock=active_clock)

    horizon_days = 1 if kind == "emergency" else config.outages.planned_horizon_days
    outcome = fetch_eventlist(
        http_client,
        config,
        kind=kind,
        date_from=today,
        date_to=today + timedelta(days=horizon_days),
        tz=tz,
    )

    if outcome.state in {"blocked", "layout_changed", "http_error", "maintenance"}:
        status_level: StatusLevel = (
            "error" if outcome.state in {"blocked", "layout_changed"} else "degraded"
        )
        err_details: dict[str, Any] = {"pages_fetched": outcome.pages_fetched}
        if outcome.maintenance_message:
            err_details["maintenance_message"] = outcome.maintenance_message
        update_contour_status(
            data_dir,
            kind,
            schema_version=config.project.schema_version,
            status=status_level,
            source_state=outcome.state,
            checked_at=now,
            data_changed=False,
            error=outcome.error,
            details=err_details,
            record_telemetry=True,
            run_id=run_id,
            trigger=trigger,
        )
        return ContourRunResult(
            contour=kind,
            source_state=outcome.state,
            data_changed=False,
            events_count=0,
            unrecognized_count=0,
            error=outcome.error,
        )

    observed_events, unrecognized = build_observed_events(
        outcome.rows,
        kind=kind,
        community_index=community_index,
        normalizer=normalizer,
    )
    if unrecognized:
        update_unrecognized_addresses(
            data_dir,
            unrecognized,
            schema_version=config.project.schema_version,
            updated_at=now,
        )

    previous_events = _collect_previous_events(data_dir, kind)
    reconciled = reconcile_events(
        previous_events,
        observed_events,
        kind=kind,
        now=now,
        identity_config=config.outages.identity,
        overdue_grace_minutes=config.outages.overdue_grace_minutes,
        tz=tz,
    )

    tomorrow = today + timedelta(days=1)
    source_url = config.sources.shutdown_page
    schema_version = config.project.schema_version

    today_events = filter_events_for_day(reconciled, today, tz, include_open_ended_carryover=True)
    tomorrow_events = filter_events_for_day(
        reconciled, tomorrow, tz, include_open_ended_carryover=False
    )

    changed = False
    today_payload = build_address_slice(
        kind,
        "today",
        events=today_events,
        target_date=today,
        horizon=None,
        generated_at=now,
        source_url=source_url,
        schema_version=schema_version,
        status="ok",
    )
    tomorrow_payload = build_address_slice(
        kind,
        "tomorrow",
        events=tomorrow_events,
        target_date=tomorrow,
        horizon=None,
        generated_at=now,
        source_url=source_url,
        schema_version=schema_version,
        status="ok",
    )

    if write_json_if_changed(data_dir / kind / "today.json", today_payload):
        changed = True
    if write_json_if_changed(data_dir / kind / "tomorrow.json", tomorrow_payload):
        changed = True

    if kind == "planned":
        horizon_from = today + timedelta(days=2)
        horizon_to = today + timedelta(days=config.outages.planned_horizon_days)
        upcoming_events = filter_events_for_horizon(reconciled, horizon_from, horizon_to, tz)
        upcoming_payload = build_address_slice(
            "planned",
            "upcoming",
            events=upcoming_events,
            target_date=None,
            horizon=(horizon_from, horizon_to),
            generated_at=now,
            source_url=source_url,
            schema_version=schema_version,
            status="ok",
        )
        if write_json_if_changed(data_dir / "planned" / "upcoming.json", upcoming_payload):
            changed = True

    raw_paths: list[str] = []
    if save_raw and outcome.raw_pages and (not quiet_noop or changed or bool(unrecognized)):
        raw_dir = data_dir / "operational" / "raw" / today.isoformat()
        stamp = now.strftime("%H%M%S")
        for page_idx, raw_bytes in enumerate(outcome.raw_pages, start=1):
            raw_file = raw_dir / f"{kind}_{stamp}_p{page_idx}.html.gz"
            write_gzip_bytes(raw_file, raw_bytes)
            raw_paths.append(raw_file.relative_to(data_dir).as_posix())

    if changed or not (data_dir / "manifest.json").is_file():
        refresh_display_channel(data_dir, now, current_contour_ok=kind)
        refresh_manifest(data_dir, now)

    update_contour_status(
        data_dir,
        kind,
        schema_version=schema_version,
        status="ok",
        source_state=outcome.state,
        checked_at=now,
        data_changed=changed,
        details={
            "pages_fetched": outcome.pages_fetched,
            "events_count": len(observed_events),
            "unrecognized_count": len(unrecognized),
        },
        record_telemetry=True,
        skip_write_if_unchanged=quiet_noop,
        heartbeat_minutes=heartbeat_minutes,
        run_id=run_id,
        trigger=trigger,
    )

    return ContourRunResult(
        contour=kind,
        source_state=outcome.state,
        data_changed=changed,
        events_count=len(observed_events),
        unrecognized_count=len(unrecognized),
        raw_files=tuple(raw_paths),
        error=None,
    )


def execute_contour_from_paths(
    config_path: Path,
    data_dir: Path,
    reference_dir: Path,
    *,
    kind: Literal["emergency", "planned"],
    save_raw: bool = True,
    quiet_noop: bool = False,
    heartbeat_minutes: int | None = None,
    run_id: str | None = None,
    trigger: str | None = None,
    http_client: HttpClient | None = None,
    clock: Clock | None = None,
) -> ContourRunResult:
    """Load config and reference dictionaries from disk and execute outage contour."""
    config = load_config(config_path)
    tz = ZoneInfo(config.project.timezone)
    active_clock = clock or SystemClock(tz=tz)
    community_index = CommunityIndex.from_file(reference_dir / "community-profile.json")
    normalizer = AddressNormalizer.from_files(
        community_index=community_index,
        rules_path=reference_dir / "address-rules.json",
        exclusions_path=reference_dir / "exclusions.json",
    )
    client = http_client or HttpClient(config.http, clock=active_clock)
    return run_outages_contour(
        data_dir,
        config,
        kind=kind,
        community_index=community_index,
        normalizer=normalizer,
        http_client=client,
        clock=active_clock,
        save_raw=save_raw,
        quiet_noop=quiet_noop,
        heartbeat_minutes=heartbeat_minutes,
        run_id=run_id,
        trigger=trigger,
    )

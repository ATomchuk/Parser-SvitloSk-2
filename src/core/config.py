"""Typed application configuration loader for config.yaml."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

import yaml


class ConfigError(ValueError):
    """Raised when config.yaml is missing, malformed, or fails validation."""


@dataclass(frozen=True, slots=True)
class ProjectConfig:
    schema_version: str
    timezone: str


@dataclass(frozen=True, slots=True)
class CommunityConfig:
    community_id: str
    name: str
    rem_id: int
    community_tag: str


@dataclass(frozen=True, slots=True)
class HttpConfig:
    user_agent: str
    timeout_seconds: int
    retries: int
    backoff_factor: float
    request_delay_ms: tuple[int, int]
    max_pages: int


@dataclass(frozen=True, slots=True)
class TypeIdsConfig:
    emergency: int
    planned: int


@dataclass(frozen=True, slots=True)
class SourcesConfig:
    base_url: str
    shutdown_page: str
    eventlist_endpoint: str
    gpv_page: str
    news_list: str
    type_ids: TypeIdsConfig


@dataclass(frozen=True, slots=True)
class EventlistSelectorsConfig:
    wrapper: str
    table: str
    tbody_rows: str
    street_row_class: str
    city: str
    stime: str
    street_item: str
    street_name: str
    street_houses: str
    pagination_links: str
    not_selected_marker: str
    no_events_marker: str


@dataclass(frozen=True, slots=True)
class GpvSelectorsConfig:
    post_container: str
    segment_separator: str
    valid_markers: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class NewsSelectorsConfig:
    item_card: str
    item_link: str
    item_date: str
    detail_date: str
    detail_title: str
    detail_body: str


@dataclass(frozen=True, slots=True)
class SelectorsConfig:
    eventlist: EventlistSelectorsConfig
    gpv: GpvSelectorsConfig
    news: NewsSelectorsConfig


@dataclass(frozen=True, slots=True)
class IdentityConfig:
    jaccard_threshold: float
    start_delta_minutes: int


@dataclass(frozen=True, slots=True)
class OutagesConfig:
    planned_horizon_days: int
    overdue_grace_minutes: int
    identity: IdentityConfig


@dataclass(frozen=True, slots=True)
class RetentionConfig:
    operational_days: int
    archive_days: int
    stats_days: int = 35
    stats_weekly_weeks: int = 12
    stats_monthly_months: int = 14
    monthly_completion_grace_days: int = 7
    subqueues_changes_days: int = 30
    subqueues_archive_days: int = 35


@dataclass(frozen=True, slots=True)
class StatsConfig:
    weekly_recompute_weeks: int = 4


@dataclass(frozen=True, slots=True)
class SubqueuesGuardsConfig:
    min_addresses_ratio_vs_prev: float = 0.90
    max_vanished_streets_ratio: float = 0.01
    max_churn_ratio: float = 0.30
    max_review_ratio: float = 0.05


@dataclass(frozen=True, slots=True)
class SubqueuesConfig:
    timeout_seconds: int = 30
    retries: int = 3
    max_compressed_bytes: int = 8 * 1024 * 1024
    max_uncompressed_bytes: int = 40 * 1024 * 1024
    max_zip_entries: int = 500
    overlay_dir: str = "data/reference/subqueues_rules"
    guards: SubqueuesGuardsConfig = field(default_factory=SubqueuesGuardsConfig)


@dataclass(frozen=True, slots=True)
class EmergencyWatchdogConfig:
    day_window: tuple[str, str]
    day_interval_minutes: int
    day_grace_minutes: int
    night_runs: tuple[str, ...]
    night_grace_minutes: int


@dataclass(frozen=True, slots=True)
class PlannedWatchdogConfig:
    scheduled_runs: tuple[str, ...]
    grace_minutes: int


@dataclass(frozen=True, slots=True)
class GpvTodayWatchdogConfig:
    window: tuple[str, str]
    interval_minutes: int
    grace_minutes: int


@dataclass(frozen=True, slots=True)
class GpvTomorrowWatchdogConfig:
    early_window: tuple[str, str]
    early_interval_minutes: int
    late_window: tuple[str, str]
    late_interval_minutes: int
    grace_minutes: int


@dataclass(frozen=True, slots=True)
class RolloverWatchdogConfig:
    scheduled_run: str
    grace_minutes: int


@dataclass(frozen=True, slots=True)
class StatsWatchdogConfig:
    scheduled_run: str = "00:03"
    grace_minutes: int = 120


@dataclass(frozen=True, slots=True)
class SubqueuesSyncWatchdogConfig:
    scheduled_runs: tuple[str, ...] = ("05:48", "14:48")
    grace_minutes: int = 60


@dataclass(frozen=True, slots=True)
class WatchdogConfig:
    emergency: EmergencyWatchdogConfig
    planned: PlannedWatchdogConfig
    gpv_today: GpvTodayWatchdogConfig
    gpv_tomorrow: GpvTomorrowWatchdogConfig
    rollover: RolloverWatchdogConfig
    stats: StatsWatchdogConfig = field(default_factory=StatsWatchdogConfig)
    subqueues_sync: SubqueuesSyncWatchdogConfig = field(default_factory=SubqueuesSyncWatchdogConfig)
    maintenance_alert_after_minutes: int = 120


@dataclass(frozen=True, slots=True)
class AppConfig:
    project: ProjectConfig
    community: CommunityConfig
    http: HttpConfig
    sources: SourcesConfig
    selectors: SelectorsConfig
    outages: OutagesConfig
    retention: RetentionConfig
    watchdog: WatchdogConfig
    stats: StatsConfig = field(default_factory=StatsConfig)
    subqueues: SubqueuesConfig = field(default_factory=SubqueuesConfig)


def _require_mapping(parent: Mapping[str, Any], key: str) -> Mapping[str, Any]:
    val = parent.get(key)
    if not isinstance(val, Mapping):
        raise ConfigError(f"Expected mapping for '{key}'")
    return val


def _require_str(parent: Mapping[str, Any], key: str) -> str:
    val = parent.get(key)
    if not isinstance(val, str) or not val:
        raise ConfigError(f"Expected non-empty string for '{key}'")
    return val


def _require_int(parent: Mapping[str, Any], key: str, *, minimum: int = 0) -> int:
    val = parent.get(key)
    if isinstance(val, bool) or not isinstance(val, int) or val < minimum:
        raise ConfigError(f"Expected integer >= {minimum} for '{key}', got {val!r}")
    return val


def _optional_int(parent: Mapping[str, Any], key: str, default: int, *, minimum: int = 0) -> int:
    if key not in parent:
        return default
    return _require_int(parent, key, minimum=minimum)


def _optional_float_ratio(parent: Mapping[str, Any], key: str, default: float) -> float:
    if key not in parent:
        return default
    ratio = _require_float(parent, key, minimum=0.0)
    if ratio > 1.0:
        raise ConfigError(f"Expected {key} <= 1.0, got {ratio}")
    return ratio


def _require_float(parent: Mapping[str, Any], key: str, *, minimum: float = 0.0) -> float:
    val = parent.get(key)
    if isinstance(val, bool) or not isinstance(val, (int, float)) or float(val) < minimum:
        raise ConfigError(f"Expected number >= {minimum} for '{key}', got {val!r}")
    return float(val)


def _require_str_tuple(
    parent: Mapping[str, Any], key: str, *, length: int | None = None
) -> tuple[str, ...]:
    val = parent.get(key)
    if not isinstance(val, list) or not all(isinstance(item, str) and item for item in val):
        raise ConfigError(f"Expected list of non-empty strings for '{key}'")
    if length is not None and len(val) != length:
        raise ConfigError(f"Expected {length} items for '{key}', got {len(val)}")
    return tuple(val)


def _require_str_pair(parent: Mapping[str, Any], key: str) -> tuple[str, str]:
    pair = _require_str_tuple(parent, key, length=2)
    return (pair[0], pair[1])


def _require_int_pair(parent: Mapping[str, Any], key: str) -> tuple[int, int]:
    val = parent.get(key)
    if (
        not isinstance(val, list)
        or len(val) != 2
        or any(isinstance(x, bool) or not isinstance(x, int) for x in val)
    ):
        raise ConfigError(f"Expected pair of integers for '{key}'")
    low, high = val[0], val[1]
    if low < 0 or high < low:
        raise ConfigError(f"Expected 0 <= low <= high for '{key}', got {val!r}")
    return (low, high)


def load_config(path: Path) -> AppConfig:
    """Load and validate AppConfig from a YAML file using UTF-8."""
    if not path.is_file():
        raise ConfigError(f"Config file not found: {path}")
    raw = yaml.safe_load(path.read_text(encoding="utf-8"))
    if not isinstance(raw, Mapping):
        raise ConfigError("Root of config.yaml must be a YAML mapping")

    project_raw = _require_mapping(raw, "project")
    timezone_name = _require_str(project_raw, "timezone")
    try:
        ZoneInfo(timezone_name)
    except ZoneInfoNotFoundError as exc:
        raise ConfigError(f"Unknown timezone in config: {timezone_name}") from exc
    project = ProjectConfig(
        schema_version=_require_str(project_raw, "schema_version"),
        timezone=timezone_name,
    )

    community_raw = _require_mapping(raw, "community")
    community = CommunityConfig(
        community_id=_require_str(community_raw, "community_id"),
        name=_require_str(community_raw, "name"),
        rem_id=_require_int(community_raw, "rem_id", minimum=1),
        community_tag=_require_str(community_raw, "community_tag"),
    )

    http_raw = _require_mapping(raw, "http")
    http = HttpConfig(
        user_agent=_require_str(http_raw, "user_agent"),
        timeout_seconds=_require_int(http_raw, "timeout_seconds", minimum=1),
        retries=_require_int(http_raw, "retries", minimum=0),
        backoff_factor=_require_float(http_raw, "backoff_factor", minimum=0.0),
        request_delay_ms=_require_int_pair(http_raw, "request_delay_ms"),
        max_pages=_require_int(http_raw, "max_pages", minimum=1),
    )

    sources_raw = _require_mapping(raw, "sources")
    type_ids_raw = _require_mapping(sources_raw, "type_ids")
    sources = SourcesConfig(
        base_url=_require_str(sources_raw, "base_url"),
        shutdown_page=_require_str(sources_raw, "shutdown_page"),
        eventlist_endpoint=_require_str(sources_raw, "eventlist_endpoint"),
        gpv_page=_require_str(sources_raw, "gpv_page"),
        news_list=_require_str(sources_raw, "news_list"),
        type_ids=TypeIdsConfig(
            emergency=_require_int(type_ids_raw, "emergency", minimum=1),
            planned=_require_int(type_ids_raw, "planned", minimum=1),
        ),
    )

    selectors_raw = _require_mapping(raw, "selectors")
    ev_raw = _require_mapping(selectors_raw, "eventlist")
    gpv_raw = _require_mapping(selectors_raw, "gpv")
    news_raw = _require_mapping(selectors_raw, "news")
    selectors = SelectorsConfig(
        eventlist=EventlistSelectorsConfig(
            wrapper=_require_str(ev_raw, "wrapper"),
            table=_require_str(ev_raw, "table"),
            tbody_rows=_require_str(ev_raw, "tbody_rows"),
            street_row_class=_require_str(ev_raw, "street_row_class"),
            city=_require_str(ev_raw, "city"),
            stime=_require_str(ev_raw, "stime"),
            street_item=_require_str(ev_raw, "street_item"),
            street_name=_require_str(ev_raw, "street_name"),
            street_houses=_require_str(ev_raw, "street_houses"),
            pagination_links=_require_str(ev_raw, "pagination_links"),
            not_selected_marker=_require_str(ev_raw, "not_selected_marker"),
            no_events_marker=_require_str(ev_raw, "no_events_marker"),
        ),
        gpv=GpvSelectorsConfig(
            post_container=_require_str(gpv_raw, "post_container"),
            segment_separator=_require_str(gpv_raw, "segment_separator"),
            valid_markers=_require_str_tuple(gpv_raw, "valid_markers"),
        ),
        news=NewsSelectorsConfig(
            item_card=_require_str(news_raw, "item_card"),
            item_link=_require_str(news_raw, "item_link"),
            item_date=_require_str(news_raw, "item_date"),
            detail_date=_require_str(news_raw, "detail_date"),
            detail_title=_require_str(news_raw, "detail_title"),
            detail_body=_require_str(news_raw, "detail_body"),
        ),
    )

    outages_raw = _require_mapping(raw, "outages")
    identity_raw = _require_mapping(outages_raw, "identity")
    jaccard = _require_float(identity_raw, "jaccard_threshold", minimum=0.0)
    if jaccard > 1.0:
        raise ConfigError(f"Expected jaccard_threshold <= 1.0, got {jaccard}")
    outages = OutagesConfig(
        planned_horizon_days=_require_int(outages_raw, "planned_horizon_days", minimum=1),
        overdue_grace_minutes=_require_int(outages_raw, "overdue_grace_minutes", minimum=0),
        identity=IdentityConfig(
            jaccard_threshold=jaccard,
            start_delta_minutes=_require_int(identity_raw, "start_delta_minutes", minimum=0),
        ),
    )

    retention_raw = _require_mapping(raw, "retention")
    retention = RetentionConfig(
        operational_days=_require_int(retention_raw, "operational_days", minimum=1),
        archive_days=_require_int(retention_raw, "archive_days", minimum=1),
        stats_days=_optional_int(retention_raw, "stats_days", 35, minimum=1),
        stats_weekly_weeks=_optional_int(retention_raw, "stats_weekly_weeks", 12, minimum=1),
        stats_monthly_months=_optional_int(retention_raw, "stats_monthly_months", 14, minimum=1),
        monthly_completion_grace_days=_optional_int(
            retention_raw, "monthly_completion_grace_days", 7, minimum=0
        ),
        subqueues_changes_days=_optional_int(
            retention_raw, "subqueues_changes_days", 30, minimum=1
        ),
        subqueues_archive_days=_optional_int(
            retention_raw, "subqueues_archive_days", 35, minimum=1
        ),
    )

    stats_raw = _require_mapping(raw, "stats") if "stats" in raw else {}
    stats_cfg = StatsConfig(
        weekly_recompute_weeks=_optional_int(stats_raw, "weekly_recompute_weeks", 4, minimum=1)
    )

    sq_raw = _require_mapping(raw, "subqueues") if "subqueues" in raw else {}
    sq_guards_raw = _require_mapping(sq_raw, "guards") if "guards" in sq_raw else {}
    subqueues_cfg = SubqueuesConfig(
        timeout_seconds=_optional_int(sq_raw, "timeout_seconds", 30, minimum=1),
        retries=_optional_int(sq_raw, "retries", 3, minimum=0),
        max_compressed_bytes=_optional_int(
            sq_raw, "max_compressed_bytes", 8 * 1024 * 1024, minimum=1
        ),
        max_uncompressed_bytes=_optional_int(
            sq_raw, "max_uncompressed_bytes", 40 * 1024 * 1024, minimum=1
        ),
        max_zip_entries=_optional_int(sq_raw, "max_zip_entries", 500, minimum=1),
        overlay_dir=(
            _require_str(sq_raw, "overlay_dir")
            if "overlay_dir" in sq_raw
            else "data/reference/subqueues_rules"
        ),
        guards=SubqueuesGuardsConfig(
            min_addresses_ratio_vs_prev=_optional_float_ratio(
                sq_guards_raw, "min_addresses_ratio_vs_prev", 0.90
            ),
            max_vanished_streets_ratio=_optional_float_ratio(
                sq_guards_raw, "max_vanished_streets_ratio", 0.01
            ),
            max_churn_ratio=_optional_float_ratio(sq_guards_raw, "max_churn_ratio", 0.30),
            max_review_ratio=_optional_float_ratio(sq_guards_raw, "max_review_ratio", 0.05),
        ),
    )

    wd_raw = _require_mapping(raw, "watchdog")
    wd_em_raw = _require_mapping(wd_raw, "emergency")
    wd_pl_raw = _require_mapping(wd_raw, "planned")
    wd_gt_raw = _require_mapping(wd_raw, "gpv-today")
    wd_gtm_raw = _require_mapping(wd_raw, "gpv-tomorrow")
    wd_ro_raw = _require_mapping(wd_raw, "rollover")
    wd_st_raw = _require_mapping(wd_raw, "stats") if "stats" in wd_raw else {}
    wd_sq_raw = _require_mapping(wd_raw, "subqueues-sync") if "subqueues-sync" in wd_raw else {}
    watchdog = WatchdogConfig(
        emergency=EmergencyWatchdogConfig(
            day_window=_require_str_pair(wd_em_raw, "day_window"),
            day_interval_minutes=_require_int(wd_em_raw, "day_interval_minutes", minimum=1),
            day_grace_minutes=_require_int(wd_em_raw, "day_grace_minutes", minimum=0),
            night_runs=_require_str_tuple(wd_em_raw, "night_runs"),
            night_grace_minutes=_require_int(wd_em_raw, "night_grace_minutes", minimum=0),
        ),
        planned=PlannedWatchdogConfig(
            scheduled_runs=_require_str_tuple(wd_pl_raw, "scheduled_runs"),
            grace_minutes=_require_int(wd_pl_raw, "grace_minutes", minimum=0),
        ),
        gpv_today=GpvTodayWatchdogConfig(
            window=_require_str_pair(wd_gt_raw, "window"),
            interval_minutes=_require_int(wd_gt_raw, "interval_minutes", minimum=1),
            grace_minutes=_require_int(wd_gt_raw, "grace_minutes", minimum=0),
        ),
        gpv_tomorrow=GpvTomorrowWatchdogConfig(
            early_window=_require_str_pair(wd_gtm_raw, "early_window"),
            early_interval_minutes=_require_int(wd_gtm_raw, "early_interval_minutes", minimum=1),
            late_window=_require_str_pair(wd_gtm_raw, "late_window"),
            late_interval_minutes=_require_int(wd_gtm_raw, "late_interval_minutes", minimum=1),
            grace_minutes=_require_int(wd_gtm_raw, "grace_minutes", minimum=0),
        ),
        rollover=RolloverWatchdogConfig(
            scheduled_run=_require_str(wd_ro_raw, "scheduled_run"),
            grace_minutes=_require_int(wd_ro_raw, "grace_minutes", minimum=0),
        ),
        stats=StatsWatchdogConfig(
            scheduled_run=_require_str(wd_st_raw, "scheduled_run")
            if "scheduled_run" in wd_st_raw
            else "00:03",
            grace_minutes=_optional_int(wd_st_raw, "grace_minutes", 120, minimum=0),
        ),
        subqueues_sync=SubqueuesSyncWatchdogConfig(
            scheduled_runs=_require_str_tuple(wd_sq_raw, "scheduled_runs")
            if "scheduled_runs" in wd_sq_raw
            else ("05:48", "14:48"),
            grace_minutes=_optional_int(wd_sq_raw, "grace_minutes", 60, minimum=0),
        ),
        maintenance_alert_after_minutes=_optional_int(
            wd_raw, "maintenance_alert_after_minutes", 120, minimum=0
        ),
    )

    return AppConfig(
        project=project,
        community=community,
        http=http,
        sources=sources,
        selectors=selectors,
        outages=outages,
        retention=retention,
        watchdog=watchdog,
        stats=stats_cfg,
        subqueues=subqueues_cfg,
    )

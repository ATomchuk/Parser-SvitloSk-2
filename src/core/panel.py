"""Static HTML control panel generator for GitHub Pages (status/index.html)."""

from __future__ import annotations

import html
import shutil
from collections.abc import Mapping, Sequence
from datetime import datetime
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

from src.core.clock import SystemClock, ensure_aware, format_iso
from src.core.config import load_config
from src.core.constants import ALL_LIGHT_GRID_48, SUBQUEUE_IDS
from src.core.manifest import canonical_json_bytes
from src.core.storage import atomic_write_bytes, read_json

_CONTOUR_ORDER: tuple[str, ...] = (
    "gpv-today",
    "gpv-tomorrow",
    "emergency",
    "planned",
    "rollover",
    "stats",
    "subqueues-sync",
)

_STATUS_LABELS: dict[str, tuple[str, str]] = {
    "ok": ("OK", "badge-ok"),
    "degraded": ("Затримка", "badge-warn"),
    "attention": ("Увага", "badge-attn"),
    "error": ("Помилка джерела", "badge-err"),
}

_GPV_STATUS_LABELS: dict[str, str] = {
    "waiting": "Очікується",
    "initial": "Опубліковано",
    "updated": "Оновлено",
    "canceled": "Скасовано",
    "expired": "Архівовано",
}

_COPY_DIRS: tuple[str, ...] = (
    "emergency",
    "planned",
    "gpv",
    "display",
    "stats",
    "subqueues",
    "status",
    "reference",
    "archive",
)


def _esc(val: Any) -> str:
    return html.escape(str(val), quote=True)


def _read_mapping(path: Path) -> Mapping[str, Any]:
    raw = read_json(path)
    return raw if isinstance(raw, Mapping) else {}


def _parse_iso_dt(value: Any) -> datetime | None:
    if not isinstance(value, str) or not value:
        return None
    try:
        return ensure_aware(datetime.fromisoformat(value))
    except ValueError:
        return None


def _render_maintenance_banner(data_dir: Path) -> str:
    statuses: dict[str, Mapping[str, Any]] = {
        contour: _read_mapping(data_dir / "status" / f"{contour}.json")
        for contour in _CONTOUR_ORDER
    }

    latest_http_ok_dt: datetime | None = None
    for st in statuses.values():
        if st.get("status") == "ok" and st.get("source_state") in {"ok", "empty"}:
            ok_dt = _parse_iso_dt(st.get("last_success_at") or st.get("last_checked_at"))
            if ok_dt is not None and (latest_http_ok_dt is None or ok_dt > latest_http_ok_dt):
                latest_http_ok_dt = ok_dt

    affected: list[str] = []
    since_values: list[str] = []
    success_values: list[str] = []
    maint_message: str | None = None

    for contour in _CONTOUR_ORDER:
        st = statuses[contour]
        if st.get("source_state") != "maintenance":
            continue
        checked_dt = _parse_iso_dt(st.get("last_checked_at"))
        if (
            latest_http_ok_dt is not None
            and checked_dt is not None
            and checked_dt < latest_http_ok_dt
        ):
            continue
        affected.append(contour)
        last_ok = st.get("last_success_at")
        if isinstance(last_ok, str) and last_ok:
            success_values.append(last_ok)
        details = st.get("details")
        if isinstance(details, Mapping):
            since = details.get("maintenance_since")
            if isinstance(since, str) and since:
                since_values.append(since)
            msg = details.get("maintenance_message")
            if maint_message is None and isinstance(msg, str) and msg:
                maint_message = msg

    if not affected:
        return ""

    affected_txt = ", ".join(f"<code>{_esc(c)}</code>" for c in affected)
    since_txt = f" · Початок: <code>{_esc(min(since_values))}</code>" if since_values else ""
    last_ok_txt = (
        f" · Останнє успішне оновлення: <code>{_esc(max(success_values))}</code>"
        if success_values
        else ""
    )
    msg_html = (
        f'<div class="banner-quote">Повідомлення джерела: «{_esc(maint_message)}»</div>'
        if maint_message
        else ""
    )
    return (
        '<aside class="banner-maint" role="status">'
        "<strong>Технічні роботи на сайті АТ «Хмельницькобленерго» (hoe.com.ua)</strong>"
        "<p>Система Parser-SvitloSk 2 працює штатно — показано останні збережені актуальні дані. "
        "Оновлення відновиться автоматично після завершення робіт.</p>"
        f"{msg_html}"
        f'<div class="meta">Зачеплені контури: {affected_txt}{since_txt}{last_ok_txt}</div>'
        "</aside>"
    )


def _render_traffic_lights(data_dir: Path) -> str:
    cards: list[str] = []
    for contour in _CONTOUR_ORDER:
        st = _read_mapping(data_dir / "status" / f"{contour}.json")
        raw_status = str(st.get("status", "attention"))
        raw_src_state = st.get("source_state")
        is_maint = raw_src_state == "maintenance"
        if is_maint:
            label, badge_cls = ("Техроботи джерела", "badge-maint")
        else:
            label, badge_cls = _STATUS_LABELS.get(raw_status, (raw_status, "badge-warn"))
        checked = _esc(st.get("last_checked_at") or "—")
        changed = _esc(st.get("last_data_change_at") or "—")
        src_state = _esc(raw_src_state or "—")
        failures = int(st.get("consecutive_failures") or 0)
        if is_maint:
            last_ok = _esc(st.get("last_success_at") or "—")
            err_html = f'<div class="meta">Останній успіх: <code>{last_ok}</code></div>'
        else:
            err = st.get("last_error")
            err_html = f'<div class="meta err">{_esc(err)}</div>' if err else ""
        cards.append(
            '<article class="card">'
            f'<div class="card-head"><strong>{_esc(contour)}</strong>'
            f'<span class="badge {badge_cls}">{_esc(label)}</span></div>'
            f'<div class="meta">Перевірка: <code>{checked}</code></div>'
            f'<div class="meta">Зміна даних: <code>{changed}</code></div>'
            f'<div class="meta">Джерело: <code>{src_state}</code> · Відмов: <b>{failures}</b></div>'
            f"{err_html}"
            "</article>"
        )
    return (
        '<section><h2>1. Світлофор контурів</h2><div class="grid-5">'
        + "".join(cards)
        + "</div></section>"
    )


def _render_capsules(grid_48: str) -> str:
    safe_grid = grid_48 if len(grid_48) == 48 else ALL_LIGHT_GRID_48
    bits: list[str] = []
    for idx, ch in enumerate(safe_grid):
        hour = idx // 2
        minute = "00" if idx % 2 == 0 else "30"
        cls = "c-on" if ch == "1" else "c-off"
        title = f"{hour:02d}:{minute} — {'Світло є' if ch == '1' else 'Відключення'}"
        bits.append(f'<span class="cap {cls}" title="{_esc(title)}"></span>')
    return '<div class="caps">' + "".join(bits) + "</div>"


def _render_gpv_section(data_dir: Path) -> str:
    gpv_today = _read_mapping(data_dir / "gpv" / "today.json")
    gpv_tm = _read_mapping(data_dir / "gpv" / "tomorrow.json")

    today_date = _esc(gpv_today.get("date") or "—")
    today_status = str(gpv_today.get("status", "waiting"))
    today_rev = int(gpv_today.get("revision") or 0)
    changed_today = {str(x) for x in gpv_today.get("changed_subqueues", []) if isinstance(x, str)}

    rows: list[str] = []
    sq_map = gpv_today.get("subqueues")
    sq_dict = sq_map if isinstance(sq_map, Mapping) else {}
    for sq in SUBQUEUE_IDS:
        entry = sq_dict.get(sq)
        entry_map = entry if isinstance(entry, Mapping) else {}
        grid_48 = str(entry_map.get("grid_48") or ALL_LIGHT_GRID_48)
        intervals = entry_map.get("intervals") or []
        iv_txt = (
            ", ".join(
                f"{_esc(it['from'])}–{_esc(it['to'])}"
                for it in intervals
                if isinstance(it, Mapping)
            )
            or "Без відключень"
        )
        mark = ' <span class="badge badge-attn">змінено</span>' if sq in changed_today else ""
        rows.append(
            f"<tr><td><b>{_esc(sq)}</b>{mark}</td>"
            f"<td>{_render_capsules(grid_48)}</td>"
            f"<td><code>{iv_txt}</code></td></tr>"
        )

    tm_status_raw = str(gpv_tm.get("status", "waiting"))
    tm_rev = int(gpv_tm.get("revision") or 0)
    tm_date = _esc(gpv_tm.get("date") or "—")
    tm_label_status = _GPV_STATUS_LABELS.get(tm_status_raw, tm_status_raw)
    tm_label = (
        f"Очікується ({tm_date})"
        if tm_status_raw == "waiting"
        else f"Знайдено, редакція №{tm_rev} ({tm_label_status}, {tm_date})"
    )
    tm_changed = [str(x) for x in gpv_tm.get("changed_subqueues", []) if isinstance(x, str)]
    tm_changed_txt = ", ".join(_esc(x) for x in tm_changed) if tm_changed else "—"
    td_label = _esc(_GPV_STATUS_LABELS.get(today_status, today_status))

    return (
        "<section>"
        "<h2>2. Стан ГПВ (12 × 48 капсул)</h2>"
        f'<p class="meta">Сьогодні (<code>{today_date}</code>): '
        f"<b>{td_label}</b>, редакція №{today_rev} · "
        f"Завтра: <b>{_esc(tm_label)}</b> (змінені підчерги: <code>{tm_changed_txt}</code>)</p>"
        '<div class="table-wrap"><table>'
        "<thead><tr><th>Підчерга</th><th>Шкала 00:00–24:00 (зелений = світло)</th>"
        "<th>Інтервали відсутності</th></tr></thead>"
        f"<tbody>{''.join(rows)}</tbody>"
        "</table></div>"
        "</section>"
    )


def _render_outages_section(data_dir: Path) -> str:
    slice_specs = (
        ("emergency", "today", "Аварійні — Сьогодні"),
        ("emergency", "tomorrow", "Аварійні — Завтра"),
        ("planned", "today", "Планові — Сьогодні"),
        ("planned", "tomorrow", "Планові — Завтра"),
        ("planned", "upcoming", "Планові — D+2..D+7"),
    )
    summary_cards: list[str] = []
    group_counts: dict[tuple[str, str], int] = {}
    overdue_count = 0

    for ds, sl, title in slice_specs:
        payload = _read_mapping(data_dir / ds / f"{sl}.json")
        summary = payload.get("summary")
        sm = summary if isinstance(summary, Mapping) else {}
        total = int(sm.get("total_events") or 0)
        active = int(sm.get("active_or_upcoming") or 0)
        settlements = int(sm.get("affected_settlements") or 0)
        summary_cards.append(
            '<article class="card">'
            f"<strong>{_esc(title)}</strong>"
            f'<div class="meta">Усього: <b>{total}</b> · Активні/майбутні: <b>{active}</b></div>'
            f'<div class="meta">Населених пунктів: <b>{settlements}</b></div>'
            "</article>"
        )
        for ev in payload.get("events", []) if isinstance(payload.get("events"), Sequence) else []:
            if not isinstance(ev, Mapping):
                continue
            if ev.get("is_overdue"):
                overdue_count += 1
            terr = ev.get("territory")
            if isinstance(terr, Mapping):
                unit_label = (
                    "Адміністративний центр"
                    if terr.get("unit_type") == "administrative_center"
                    else str(terr.get("okrug_name") or "Старостинський округ")
                )
                settlement_name = str(terr.get("settlement") or "—")
                group_counts[(unit_label, settlement_name)] = (
                    group_counts.get((unit_label, settlement_name), 0) + 1
                )

    group_rows = [
        f"<tr><td>{_esc(unit)}</td><td>{_esc(settlement)}</td><td><b>{cnt}</b></td></tr>"
        for (unit, settlement), cnt in sorted(group_counts.items())
    ]
    group_html = (
        '<div class="table-wrap"><table><thead><tr><th>Округ / Центр</th>'
        "<th>Населений пункт</th><th>Подій</th></tr></thead>"
        f"<tbody>{''.join(group_rows)}</tbody></table></div>"
        if group_rows
        else '<p class="meta">Активних або запланованих подій у громаді наразі не зафіксовано.</p>'
    )
    overdue_note = (
        f'<p class="err">Прострочених активних подій (is_overdue): <b>{overdue_count}</b></p>'
        if overdue_count
        else ""
    )
    return (
        "<section>"
        "<h2>3. Зведення адресних подій</h2>"
        f'<div class="grid-5">{"".join(summary_cards)}</div>'
        f"{overdue_note}"
        f"{group_html}"
        "</section>"
    )


def _render_editor_attention(data_dir: Path) -> str:
    items_html: list[str] = []

    for sl in ("today", "tomorrow"):
        gpv_payload = _read_mapping(data_dir / "gpv" / f"{sl}.json")
        notice = gpv_payload.get("unparsed_notice")
        if notice:
            items_html.append(f"<li><b>GPV ({_esc(sl)}) unparsed_notice:</b> {_esc(notice)}</li>")

    for ds, sl in (
        ("emergency", "today"),
        ("planned", "today"),
        ("planned", "tomorrow"),
        ("planned", "upcoming"),
    ):
        payload = _read_mapping(data_dir / ds / f"{sl}.json")
        for ev in payload.get("events", []) if isinstance(payload.get("events"), Sequence) else []:
            if not isinstance(ev, Mapping):
                continue
            terr = ev.get("territory")
            stl = terr.get("settlement", "—") if isinstance(terr, Mapping) else "—"
            for addr in (
                ev.get("addresses", []) if isinstance(ev.get("addresses"), Sequence) else []
            ):
                if not isinstance(addr, Mapping):
                    continue
                status = str(addr.get("address_status", ""))
                if status in {"unverified_street", "ambiguous_range"}:
                    street_escaped = _esc(addr.get("street", ""))
                    houses_escaped = _esc(addr.get("houses_display", ""))
                    items_html.append(
                        f"<li><b>{_esc(status)}</b> ({_esc(stl)}): "
                        f"<code>{street_escaped}</code> — {houses_escaped}</li>"
                    )

    unrec = _read_mapping(data_dir / "status" / "unrecognized-addresses.json")
    for row in unrec.get("items", []) if isinstance(unrec.get("items"), Sequence) else []:
        if not isinstance(row, Mapping):
            continue
        houses = ", ".join(str(h) for h in row.get("example_houses", []))
        items_html.append(
            f"<li><b>Невідома вулиця</b> ({_esc(row.get('settlement', ''))}): "
            f"<code>{_esc(row.get('raw_street', ''))}</code> "
            f"(буд. {_esc(houses or '—')}, повторень: {int(row.get('occurrences') or 1)})</li>"
        )

    sq_review = _read_mapping(data_dir / "status" / "subqueues-review.json")
    sq_rev_items = sq_review.get("items", [])
    for row in sq_rev_items[:15] if isinstance(sq_rev_items, Sequence) else []:
        if not isinstance(row, Mapping):
            continue
        samples = ", ".join(str(h) for h in row.get("sample_houses", []))
        items_html.append(
            f"<li><b>subqueues ({_esc(row.get('reason', 'review'))})</b> "
            f"({_esc(row.get('settlement', ''))}): "
            f"<code>{_esc(row.get('raw_street', ''))}</code>"
            + (f" — <code>{_esc(samples)}</code>" if samples else "")
            + "</li>"
        )

    body = (
        "<ul>" + "".join(items_html[:40]) + "</ul>"
        if items_html
        else '<p class="meta">Нерозпізнаних вулиць, діапазонів чи помилок ГПВ немає.</p>'
    )
    return f"<section><h2>4. Блок уваги редактора</h2>{body}</section>"


def _render_changelog_and_links(data_dir: Path, *, data_prefix: str) -> str:
    entries: list[tuple[str, str]] = []
    for sl in ("today", "tomorrow"):
        gpv_payload = _read_mapping(data_dir / "gpv" / f"{sl}.json")
        for rev in (
            gpv_payload.get("revisions_summary", [])
            if isinstance(gpv_payload.get("revisions_summary"), Sequence)
            else []
        ):
            if isinstance(rev, Mapping):
                at = str(rev.get("at", ""))
                desc = f"[gpv/{sl}] ред. №{rev.get('revision')} ({rev.get('mode')})"
                entries.append((at, desc))

    for ds, sl in (("emergency", "today"), ("planned", "today"), ("planned", "tomorrow")):
        payload = _read_mapping(data_dir / ds / f"{sl}.json")
        for ev in payload.get("events", []) if isinstance(payload.get("events"), Sequence) else []:
            if not isinstance(ev, Mapping):
                continue
            terr = ev.get("territory")
            stl = str(terr.get("settlement", "")) if isinstance(terr, Mapping) else ""
            for ch in ev.get("changes", []) if isinstance(ev.get("changes"), Sequence) else []:
                if isinstance(ch, Mapping):
                    at = str(ch.get("at", ""))
                    desc = f"[{ds}/{sl}] {stl}: {ch.get('type')} ({ev.get('event_id', '')})"
                    entries.append((at, desc))

    entries.sort(key=lambda pair: pair[0], reverse=True)
    log_html = (
        "<ul>"
        + "".join(f"<li><code>{_esc(at)}</code> — {_esc(desc)}</li>" for at, desc in entries[:20])
        + "</ul>"
        if entries
        else '<p class="meta">Змін у поточних вітринах поки не зафіксовано.</p>'
    )

    links = (
        ("manifest.json", f"{data_prefix}/manifest.json"),
        ("gpv/today.json", f"{data_prefix}/gpv/today.json"),
        ("gpv/tomorrow.json", f"{data_prefix}/gpv/tomorrow.json"),
        *(
            (("display/today.json", f"{data_prefix}/display/today.json"),)
            if (data_dir / "display" / "today.json").is_file()
            else ()
        ),
        *(
            (("display/tomorrow.json", f"{data_prefix}/display/tomorrow.json"),)
            if (data_dir / "display" / "tomorrow.json").is_file()
            else ()
        ),
        *(
            (("display/summary.json", f"{data_prefix}/display/summary.json"),)
            if (data_dir / "display" / "summary.json").is_file()
            else ()
        ),
        ("emergency/today.json", f"{data_prefix}/emergency/today.json"),
        ("planned/today.json", f"{data_prefix}/planned/today.json"),
        ("planned/tomorrow.json", f"{data_prefix}/planned/tomorrow.json"),
        ("planned/upcoming.json", f"{data_prefix}/planned/upcoming.json"),
        ("stats/daily.json", f"{data_prefix}/stats/daily.json"),
        ("stats/weekly.json", f"{data_prefix}/stats/weekly.json"),
        *(
            (("stats/monthly.json", f"{data_prefix}/stats/monthly.json"),)
            if (data_dir / "stats" / "monthly.json").is_file()
            else ()
        ),
        ("subqueues/tree.json", f"{data_prefix}/subqueues/tree.json"),
        ("subqueues/registry.json", f"{data_prefix}/subqueues/registry.json"),
        ("subqueues/changes.json", f"{data_prefix}/subqueues/changes.json"),
        ("status/subqueues-review.json", f"{data_prefix}/status/subqueues-review.json"),
        ("reference/community-profile.json", f"{data_prefix}/reference/community-profile.json"),
    )
    links_html = " · ".join(
        f'<a href="{_esc(href)}"><code>{_esc(label)}</code></a>' for label, href in links
    )
    return (
        "<section>"
        "<h2>7. Журнал останніх змін і JSON-контракти</h2>"
        f"{log_html}"
        f'<p class="meta">Прямі посилання на JSON: {links_html}</p>'
        "</section>"
    )


def _render_stats_section(data_dir: Path, *, data_prefix: str) -> str:
    daily = _read_mapping(data_dir / "stats" / "daily.json")
    weekly = _read_mapping(data_dir / "stats" / "weekly.json")
    monthly = _read_mapping(data_dir / "stats" / "monthly.json")
    ops_weekly = _read_mapping(data_dir / "stats" / "ops-weekly.json")

    def _section_summary(payload: Mapping[str, Any], key: str) -> str:
        sec = payload.get(key)
        if isinstance(sec, Mapping) and isinstance(sec.get("summary_text"), str):
            return _esc(sec["summary_text"])
        return "—"

    def _unmatched_note(payload: Mapping[str, Any]) -> str:
        comb = payload.get("combined")
        if not isinstance(comb, Mapping):
            return ""
        unm_list = comb.get("unmatched_by_street")
        unm_count = comb.get("unmatched_event_houses")
        if isinstance(unm_list, list) and unm_list:
            return (
                f'<div class="meta"><b>Незіставлено (<code>ST-9</code>):</b> '
                f"{_esc(unm_count or 0)} буд. у {_esc(len(unm_list))} вул.</div>"
            )
        return ""

    d_date = _esc(daily.get("date") or "очікування")
    d_status = _esc(daily.get("status") or "—")
    d_card = (
        '<article class="card">'
        '<div class="card-head"><strong>Добова статистика (D-1)</strong>'
        f'<span class="meta"><code>{d_date}</code> · <code>{d_status}</code></span></div>'
        f'<div class="meta"><b>Аварійні:</b> {_section_summary(daily, "emergency")}</div>'
        f'<div class="meta"><b>Планові:</b> {_section_summary(daily, "planned")}</div>'
        f'<div class="meta"><b>ГПВ:</b> {_section_summary(daily, "gpv")}</div>'
        f"{_unmatched_note(daily)}"
        f'<div class="meta"><a href="{_esc(data_prefix)}/stats/daily.json">'
        "<code>stats/daily.json</code></a></div>"
        "</article>"
    )

    raw_period = weekly.get("period")
    period: Mapping[str, Any] = raw_period if isinstance(raw_period, Mapping) else {}
    w_id = _esc(weekly.get("iso_week") or "очікування")
    w_from = _esc(period.get("from") or "—")
    w_to = _esc(period.get("to") or "—")
    w_cov = _esc(period.get("covered_days") if period.get("covered_days") is not None else 0)
    ops_line = ""
    if ops_weekly:
        ops_sum = _esc(ops_weekly.get("summary_text") or "—")
        ops_line = (
            f'<div class="meta"><b>Операції (<code>ST-11</code>):</b> {ops_sum} · '
            f'<a href="{_esc(data_prefix)}/stats/ops-weekly.json">'
            "<code>stats/ops-weekly.json</code></a></div>"
        )
    w_card = (
        '<article class="card">'
        '<div class="card-head"><strong>Тижнева статистика (Пн–Нд)</strong>'
        f'<span class="meta"><code>{w_id}</code> ({w_from} .. {w_to}, {w_cov}/7 діб)</span></div>'
        f'<div class="meta"><b>Аварійні:</b> {_section_summary(weekly, "emergency")}</div>'
        f'<div class="meta"><b>Планові:</b> {_section_summary(weekly, "planned")}</div>'
        f'<div class="meta"><b>ГПВ:</b> {_section_summary(weekly, "gpv")}</div>'
        f"{_unmatched_note(weekly)}"
        f"{ops_line}"
        f'<div class="meta"><a href="{_esc(data_prefix)}/stats/weekly.json">'
        "<code>stats/weekly.json</code></a></div>"
        "</article>"
    )

    m_card = ""
    if monthly:
        m_raw_period = monthly.get("period")
        m_period: Mapping[str, Any] = m_raw_period if isinstance(m_raw_period, Mapping) else {}
        m_id = _esc(monthly.get("month") or "очікування")
        m_from = _esc(m_period.get("from") or "—")
        m_to = _esc(m_period.get("to") or "—")
        m_cov = _esc(
            m_period.get("covered_days") if m_period.get("covered_days") is not None else 0
        )
        m_exp = _esc(m_period.get("expected_days") or "—")
        m_card = (
            '<article class="card">'
            '<div class="card-head"><strong>Місячна статистика</strong>'
            f'<span class="meta"><code>{m_id}</code> ({m_from} .. {m_to}, '
            f"{m_cov}/{m_exp} діб)</span></div>"
            f'<div class="meta"><b>Аварійні:</b> {_section_summary(monthly, "emergency")}</div>'
            f'<div class="meta"><b>Планові:</b> {_section_summary(monthly, "planned")}</div>'
            f'<div class="meta"><b>ГПВ:</b> {_section_summary(monthly, "gpv")}</div>'
            f"{_unmatched_note(monthly)}"
            f'<div class="meta"><a href="{_esc(data_prefix)}/stats/monthly.json">'
            "<code>stats/monthly.json</code></a></div>"
            "</article>"
        )

    return (
        "<section>"
        "<h2>5. Аналітика відключень</h2>"
        f'<div class="grid-5">{d_card}{w_card}{m_card}</div>'
        "</section>"
    )


def _render_subqueues_section(data_dir: Path, *, data_prefix: str) -> str:
    tree = _read_mapping(data_dir / "subqueues" / "tree.json")
    registry = _read_mapping(data_dir / "subqueues" / "registry.json")
    changes = _read_mapping(data_dir / "subqueues" / "changes.json")
    sync_status = _read_mapping(data_dir / "status" / "subqueues-sync.json")

    details_raw = sync_status.get("details")
    details: Mapping[str, Any] = details_raw if isinstance(details_raw, Mapping) else {}
    t_counts_raw = tree.get("counts")
    t_counts: Mapping[str, Any] = t_counts_raw if isinstance(t_counts_raw, Mapping) else {}
    r_counts_raw = registry.get("counts")
    r_counts: Mapping[str, Any] = r_counts_raw if isinstance(r_counts_raw, Mapping) else {}

    ref_ver = _esc(tree.get("reference_version") or details.get("reference_version") or "—")
    age_val = details.get("age_days")
    age_txt = _esc(f"{age_val} дн." if age_val is not None else "—")
    settlements = _esc(t_counts.get("settlements") if "settlements" in t_counts else "—")
    streets = _esc(t_counts.get("streets") if "streets" in t_counts else "—")
    addresses = _esc(t_counts.get("addresses") if "addresses" in t_counts else "—")
    multi_sq = _esc(r_counts.get("multi_subqueue") if "multi_subqueue" in r_counts else "—")
    new_streets = _esc(details.get("new_streets_count") or 0)
    deferred = _esc(details.get("ambiguous_deferred_count") or 0)

    dir_card = (
        '<article class="card">'
        '<div class="card-head"><strong>Довідник адрес і підчерг</strong>'
        f'<span class="meta"><code>{ref_ver}</code> · вік: {age_txt}</span></div>'
        f'<div class="meta">Покриття: <b>{settlements}</b> н.п. · '
        f"Вулиць: <b>{streets}</b> · Адрес: <b>{addresses}</b></div>"
        f'<div class="meta">'
        '<span title="Будинки з живленням від 2+ ліній: світло відсутнє, '
        'якщо знеструмлена хоча б одна з підчерг">'
        f"Мультипідчергових: <b>{multi_sq}</b></span> · "
        f"Нових вулиць: <b>{new_streets}</b> · Відкладено (тезки): <b>{deferred}</b></div>"
        f'<div class="meta"><a href="{_esc(data_prefix)}/subqueues/tree.json">'
        "<code>subqueues/tree.json</code></a> · "
        f'<a href="{_esc(data_prefix)}/subqueues/registry.json">'
        "<code>subqueues/registry.json</code></a></div>"
        "</article>"
    )

    c_sum_raw = changes.get("summary")
    c_sum: Mapping[str, Any] = c_sum_raw if isinstance(c_sum_raw, Mapping) else {}
    c_latest = _esc(changes.get("latest_reference_version") or "—")
    c_total = _esc(c_sum.get("total_events") or 0)
    c_sq = _esc(c_sum.get("subqueue_changed") or 0)
    c_add = _esc(c_sum.get("added") or 0)
    c_rem = _esc(c_sum.get("removed") or 0)
    c_ren = _esc(c_sum.get("street_renamed") or 0)

    raw_items = changes.get("items")
    recent_lines: list[str] = []
    if isinstance(raw_items, Sequence):
        for ch in list(reversed(list(raw_items)))[:8]:
            if not isinstance(ch, Mapping):
                continue
            recent_lines.append(
                f"<li><code>{_esc(ch.get('reference_version', ''))}</code> "
                f"<b>{_esc(ch.get('change_type', ''))}</b> — "
                f"{_esc(ch.get('settlement', ''))}, {_esc(ch.get('street', ''))}, "
                f"буд. {_esc(ch.get('house', ''))}</li>"
            )
    recent_html = (
        f"<ul>{''.join(recent_lines)}</ul>"
        if recent_lines
        else '<div class="meta">Зафіксованих змін підчерг за останні 30 днів немає.</div>'
    )

    raw_mc = c_sum.get("mass_changes")
    mc_parts: list[str] = []
    if isinstance(raw_mc, Sequence) and not isinstance(raw_mc, (str, bytes)):
        for m in raw_mc:
            if not isinstance(m, Mapping):
                continue
            m_name = _esc(m.get("settlement", ""))
            m_cnt = m.get("changed_count", 0)
            m_tot = m.get("total_addresses")
            m_ratio = _esc(f"{m_cnt}/{m_tot}" if m_tot else f"{m_cnt}")
            m_old = _esc(",".join(str(x) for x in (m.get("old_subqueues") or ())))
            m_new = _esc(",".join(str(x) for x in (m.get("new_subqueues") or ())))
            m_ref = _esc(m.get("reference_version", ""))
            mc_parts.append(
                f'<span title="Хвиля {m_ref}"><b>{m_name}</b> ({m_ratio}: {m_old} → {m_new})</span>'
            )
    mass_html = (
        f'<div class="meta mass-banner">Масові зміни (30 дн.): {" · ".join(mc_parts)}</div>'
        if mc_parts
        else ""
    )

    changes_card = (
        '<article class="card">'
        '<div class="card-head"><strong>Останні зміни довідника</strong>'
        f'<span class="meta">хвиля: <code>{c_latest}</code> · усього: <b>{c_total}</b></span>'
        "</div>"
        f'<div class="meta">Зміна підчерги: <b>{c_sq}</b> · Додано: <b>{c_add}</b> · '
        f"Вилучено: <b>{c_rem}</b> · Перейменувань вулиць: <b>{c_ren}</b></div>"
        f"{mass_html}"
        f"{recent_html}"
        f'<div class="meta"><a href="{_esc(data_prefix)}/subqueues/changes.json">'
        "<code>subqueues/changes.json</code></a></div>"
        "</article>"
    )

    return (
        "<section>"
        "<h2>6. Довідник підчерг (<code>subqueues</code>)</h2>"
        f'<div class="grid-5">{dir_card}{changes_card}</div>'
        "</section>"
    )


def render_panel_html(
    data_dir: Path,
    *,
    generated_at: datetime,
    data_prefix: str = "../data",
) -> str:
    """Render standalone Ukrainian status panel HTML5 document for GitHub Pages."""
    aware_now = ensure_aware(generated_at)
    gen_iso = format_iso(aware_now)
    manifest = _read_mapping(data_dir / "manifest.json")
    manifest_iso = _esc(manifest.get("generated_at") or gen_iso)

    sections = "\n".join(
        part
        for part in [
            _render_maintenance_banner(data_dir),
            _render_traffic_lights(data_dir),
            _render_gpv_section(data_dir),
            _render_outages_section(data_dir),
            _render_editor_attention(data_dir),
            _render_stats_section(data_dir, data_prefix=data_prefix),
            _render_subqueues_section(data_dir, data_prefix=data_prefix),
            _render_changelog_and_links(data_dir, data_prefix=data_prefix),
        ]
        if part
    )

    return f"""<!doctype html>
<html lang="uk">
<head>
  <meta charset="utf-8" />
  <meta name="viewport" content="width=device-width, initial-scale=1" />
  <title>Parser-SvitloSk 2 — Панель моніторингу та стану даних</title>
  <style>
    :root {{
      --bg: #0f172a; --card: #1e293b; --fg: #e2e8f0; --muted: #94a3b8; --border: #334155;
      --ok: #16a34a; --warn: #ca8a04; --attn: #ea580c; --err: #dc2626; --accent: #38bdf8;
    }}
    * {{ box-sizing: border-box; }}
    body {{
      margin: 0; font: 14px/1.5 system-ui, -apple-system, sans-serif;
      background: var(--bg); color: var(--fg);
    }}
    main {{ max-width: 1200px; margin: 0 auto; padding: 24px 16px 48px; }}
    h1 {{ margin: 0 0 6px; font-size: 1.5rem; }}
    h2 {{
      margin: 28px 0 12px; font-size: 1.15rem;
      border-bottom: 1px solid var(--border); padding-bottom: 6px;
    }}
    a {{ color: var(--accent); text-decoration: none; }}
    a:hover {{ text-decoration: underline; }}
    code {{ font-family: ui-monospace, SFMono-Regular, Menlo, monospace; font-size: 0.9em; }}
    .meta {{ color: var(--muted); font-size: 0.9em; margin: 4px 0; }}
    .err {{ color: #fca5a5; }}
    .grid-5 {{
      display: grid; grid-template-columns: repeat(auto-fit, minmax(210px, 1fr)); gap: 12px;
    }}
    .card {{
      background: var(--card); border: 1px solid var(--border); border-radius: 8px; padding: 12px;
    }}
    .card-head {{
      display: flex; justify-content: space-between; align-items: center;
      margin-bottom: 6px; gap: 8px;
    }}
    .badge {{
      display: inline-block; padding: 2px 8px; border-radius: 999px;
      font-size: 0.78em; font-weight: 600; color: #fff;
    }}
    .badge-ok {{ background: var(--ok); }}
    .badge-warn {{ background: var(--warn); }}
    .badge-attn {{ background: var(--attn); }}
    .badge-err {{ background: var(--err); }}
    .badge-maint {{ background: #0284c7; }}
    .banner-maint {{
      margin: 16px 0 8px; padding: 14px 16px; border-radius: 8px;
      background: #0c2d48; border: 1px solid #0284c7; color: #e0f2fe;
    }}
    .banner-maint p {{ margin: 6px 0; }}
    .banner-quote {{
      margin: 8px 0; padding: 8px 12px; border-left: 3px solid #38bdf8;
      background: rgba(15, 23, 42, 0.45); font-size: 0.92em; color: #bae6fd;
    }}
    .mass-banner {{
      margin: 8px 0; padding: 8px 10px; border-radius: 6px;
      background: rgba(202, 138, 4, 0.14); border: 1px solid rgba(202, 138, 4, 0.45);
      color: #fef08a; line-height: 1.5;
    }}
    .table-wrap {{ overflow-x: auto; }}
    table {{
      width: 100%; border-collapse: collapse; background: var(--card);
      border: 1px solid var(--border); border-radius: 8px; overflow: hidden;
    }}
    th, td {{
      text-align: left; padding: 8px 10px; border-bottom: 1px solid var(--border);
      vertical-align: middle;
    }}
    th {{ background: #162032; font-weight: 600; color: var(--muted); }}
    .caps {{
      display: grid; grid-template-columns: repeat(48, minmax(4px, 1fr));
      gap: 1px; min-width: 240px;
    }}
    .cap {{ height: 14px; border-radius: 2px; }}
    .c-on {{ background: #22c55e; }}
    .c-off {{ background: #f97316; }}
    footer {{
      margin-top: 32px; padding-top: 12px; border-top: 1px solid var(--border);
      color: var(--muted); font-size: 0.85em;
    }}
  </style>
</head>
<body>
<main>
  <header>
    <h1>Parser-SvitloSk 2 — Старокостянтинівська громада</h1>
    <p class="meta">
      Згенеровано: <code>{_esc(gen_iso)}</code> · Маніфест: <code>{manifest_iso}</code>
    </p>
  </header>
  {sections}
  <footer>
    Джерела: АТ «Хмельницькобленерго» (hoe.com.ua), КАТОТТГ, НАІС, OpenStreetMap (ODbL).
    Дані публікуються на умовах CC BY 4.0 «як є»; код — MIT.
  </footer>
</main>
</body>
</html>
"""


def build_pages_site(
    data_dir: Path,
    output_dir: Path,
    *,
    generated_at: datetime,
) -> Path:
    """Build static GitHub Pages output directory with status/index.html and JSON showcase."""
    aware_now = ensure_aware(generated_at)
    if output_dir.exists():
        shutil.rmtree(output_dir)
    output_dir.mkdir(parents=True, exist_ok=True)

    atomic_write_bytes(output_dir / ".nojekyll", b"")
    status_html = render_panel_html(data_dir, generated_at=aware_now, data_prefix="../data").encode(
        "utf-8"
    )
    root_html = render_panel_html(data_dir, generated_at=aware_now, data_prefix="data").encode(
        "utf-8"
    )

    atomic_write_bytes(output_dir / "status" / "index.html", status_html)
    atomic_write_bytes(output_dir / "index.html", root_html)

    site_data = output_dir / "data"
    site_data.mkdir(parents=True, exist_ok=True)
    manifest_src = data_dir / "manifest.json"
    if manifest_src.is_file():
        shutil.copy2(manifest_src, site_data / "manifest.json")

    for subdir in _COPY_DIRS:
        src_path = data_dir / subdir
        if src_path.is_dir():
            ignore = shutil.ignore_patterns("state.json") if subdir == "subqueues" else None
            shutil.copytree(src_path, site_data / subdir, dirs_exist_ok=True, ignore=ignore)
            if subdir == "subqueues":
                # P1-9: minify large subqueues showcase files in the Pages artifact.
                for large_name in ("registry.json", "tree.json", "changes.json"):
                    target_file = site_data / "subqueues" / large_name
                    if target_file.is_file():
                        parsed = read_json(target_file)
                        if parsed is not None:
                            atomic_write_bytes(target_file, canonical_json_bytes(parsed))
            elif subdir == "display":
                # Minify display channel files in the Pages artifact while keeping data/ readable.
                for display_name in ("today.json", "tomorrow.json", "summary.json"):
                    target_file = site_data / "display" / display_name
                    if target_file.is_file():
                        parsed = read_json(target_file)
                        if parsed is not None:
                            atomic_write_bytes(target_file, canonical_json_bytes(parsed))

    return output_dir / "status" / "index.html"


def execute_panel_build_from_paths(
    config_path: Path,
    data_dir: Path,
    output_dir: Path,
) -> dict[str, Any]:
    """Load config timezone, build static Pages site, and return metadata summary."""
    config = load_config(config_path)
    tz = ZoneInfo(config.project.timezone)
    now = SystemClock(tz=tz).now()
    status_page = build_pages_site(data_dir, output_dir, generated_at=now)
    return {
        "generated_at": format_iso(now, tz),
        "output_dir": output_dir.as_posix(),
        "status_page": status_page.as_posix(),
        "has_manifest": (output_dir / "data" / "manifest.json").is_file(),
    }

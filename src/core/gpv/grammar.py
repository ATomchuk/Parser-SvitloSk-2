"""Formal GPV grammar, 48-slot grid algebra, and Ukrainian date binding."""

from __future__ import annotations

import hashlib
import json
import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import date, timedelta
from typing import Literal

from src.core.config import GpvSelectorsConfig
from src.core.constants import ALL_LIGHT_GRID_48 as ALL_LIGHT_GRID_48
from src.core.constants import SUBQUEUE_IDS as SUBQUEUE_IDS
from src.core.html import (
    extract_clean_text_lines,
    parse_html,
    segment_text_lines,
    select_elements,
    split_by_hr,
)

_SUBQUEUE_SET = frozenset(SUBQUEUE_IDS)

GpvMode = Literal["base_schedule", "delta_addition", "intraday_override", "text_command"]

_GENITIVE_MONTHS: dict[str, int] = {
    "січня": 1,
    "лютого": 2,
    "березня": 3,
    "квітня": 4,
    "травня": 5,
    "червня": 6,
    "липня": 7,
    "серпня": 8,
    "вересня": 9,
    "жовтня": 10,
    "листопада": 11,
    "грудня": 12,
}

_ABBREV_MONTHS: dict[str, int] = {
    "січ": 1,
    "лют": 2,
    "бер": 3,
    "кві": 4,
    "тра": 5,
    "чер": 6,
    "лип": 7,
    "сер": 8,
    "вер": 9,
    "жов": 10,
    "лис": 11,
    "гру": 12,
}

_CLOCK_RE = re.compile(r"^(\d{1,2}):(\d{2})$")
_EXPLICIT_DATE_RE = re.compile(r"\b(\d{1,2})\.(\d{2})\.(\d{4})\b")
_TEXTUAL_DATE_RE = re.compile(
    r"\b(\d{1,2})\s+(січня|лютого|березня|квітня|травня|червня|липня|серпня|вересня|жовтня|листопада|грудня)\b",
    re.IGNORECASE,
)
_NEWS_DATE_RE = re.compile(
    r"\b(\d{1,2})\s+([а-яєіїґ]{3})\w*\s+(\d{4})\b",
    re.IGNORECASE,
)

_SUBQUEUE_LINE_RE = re.compile(r"^\s*Підчерга\s+([1-6]\.[12])[.,]?\s*[–—-]\s*(.+)$", re.IGNORECASE)
_INTERVAL_RE = re.compile(r"(\d{1,2}:\d{2})\s*[–—-]\s*(\d{1,2}:\d{2})")
_NO_OUTAGE_RE = re.compile(
    r"без\s+відключень|вимкнень\s+немає|не\s+вимикається|без\s+обмежень|відключень\s+немає",
    re.IGNORECASE,
)
_DELTA_HEADER_RE = re.compile(r"Додатков[іа]?\s+годин[иа]\s+відсутності", re.IGNORECASE)
_UPDATE_STAMP_PATTERNS: tuple[re.Pattern[str], ...] = (
    re.compile(r"\(оновлено[^)]*?(\d{1,2}:\d{2})[^)]*\)", re.IGNORECASE),
    re.compile(r"\(з\s*(\d{1,2}:\d{2})[^)]*\)", re.IGNORECASE),
    re.compile(r"\((\d{1,2}:\d{2})\)"),
)
_GLOBAL_CANCEL_RE = re.compile(
    r"скасовано|не\s+застосовуватимуться|відключень\s+не\s+планується",
    re.IGNORECASE,
)
_EFFECTIVE_FROM_RE = re.compile(r"\bз\s*(\d{1,2}:\d{2})\b", re.IGNORECASE)
_SHORT_CMD_SQ_RE = re.compile(r"підчерг[аиу]?\s+([1-6]\.[12])", re.IGNORECASE)
_SHORT_CMD_RANGE_RE = re.compile(
    r"(?:з\s*(\d{1,2}:\d{2})\s*до\s*(\d{1,2}:\d{2})|(\d{1,2}:\d{2})\s*[–—-]\s*(\d{1,2}:\d{2}))",
    re.IGNORECASE,
)
_RESTORE_WORD_RE = re.compile(r"заживлен|відновлен|скасован", re.IGNORECASE)
_OUTAGE_WORD_RE = re.compile(r"знеструмлен|відключен", re.IGNORECASE)


@dataclass(frozen=True, slots=True)
class TextCommandAction:
    """Structured action parsed from a short textual GPV modification notice."""

    action: Literal["cancel_all", "restore_subqueue", "outage_subqueue"]
    effective_time: str | None = None
    subqueues: tuple[str, ...] = ()
    intervals: tuple[tuple[str, str], ...] = ()


@dataclass(frozen=True, slots=True)
class ParsedGpvBlock:
    """Normalized structural representation of a single GPV text block."""

    target_date: date | None
    mode: GpvMode | None
    update_time: str | None
    subqueues: Mapping[str, tuple[tuple[str, str], ...]]
    text_command_action: TextCommandAction | None
    evidence_text: str
    block_hash: str
    unparsed_reason: str | None = None


def _normalize_clock(clock_str: str) -> str:
    match = _CLOCK_RE.match(clock_str.strip())
    if match is None:
        raise ValueError(f"Invalid clock format: {clock_str!r}")
    hour = int(match.group(1))
    minute = int(match.group(2))
    if hour > 24 or minute >= 60 or (hour == 24 and minute != 0):
        raise ValueError(f"Out-of-range clock value: {clock_str!r}")
    return f"{hour:02d}:{minute:02d}"


def clock_to_slot(clock_str: str, *, is_end: bool = False) -> int:
    """Convert HH:MM wall-clock string on 30-min grid into slot index 0..48."""
    normalized = _normalize_clock(clock_str)
    hour, minute = (int(p) for p in normalized.split(":"))
    if hour == 24 and minute == 0:
        return 48
    if hour == 0 and minute == 0 and is_end:
        return 48
    if minute not in (0, 30):
        raise ValueError(f"Clock must align to 30-minute boundary, got {clock_str!r}")
    return hour * 2 + (1 if minute == 30 else 0)


def clock_to_effective_slot(clock_str: str) -> int:
    """Map arbitrary HH:MM timestamp to first capsule slot starting at or after HH:MM."""
    normalized = _normalize_clock(clock_str)
    hour, minute = (int(p) for p in normalized.split(":"))
    if hour == 24:
        return 48
    return min(48, (hour * 60 + minute + 29) // 30)


def slot_to_clock(slot: int) -> str:
    """Convert 30-minute capsule index 0..48 back to HH:MM (48 -> '24:00')."""
    if not 0 <= slot <= 48:
        raise ValueError(f"Slot out of range 0..48: {slot}")
    if slot == 48:
        return "24:00"
    return f"{slot // 2:02d}:{(slot % 2) * 30:02d}"


def intervals_to_grid(intervals: Sequence[tuple[str, str]]) -> str:
    """Build 48-char grid ('1'=light, '0'=outage) from interval pairs."""
    slots = ["1"] * 48
    for raw_from, raw_to in intervals:
        start_slot = clock_to_slot(raw_from, is_end=False)
        end_slot = clock_to_slot(raw_to, is_end=True)
        if end_slot <= start_slot:
            raise ValueError(f"Interval must have from < to, got {raw_from!r}-{raw_to!r}")
        for idx in range(start_slot, end_slot):
            slots[idx] = "0"
    return "".join(slots)


def grid_to_intervals(grid_48: str) -> list[dict[str, str]]:
    """Derive sorted non-overlapping outage intervals from a 48-char grid string."""
    if len(grid_48) != 48 or any(ch not in ("0", "1") for ch in grid_48):
        raise ValueError(f"grid_48 must be 48 chars of '0'/'1', got {grid_48!r}")
    intervals: list[dict[str, str]] = []
    idx = 0
    while idx < 48:
        if grid_48[idx] == "0":
            start = idx
            while idx < 48 and grid_48[idx] == "0":
                idx += 1
            intervals.append({"from": slot_to_clock(start), "to": slot_to_clock(idx)})
        else:
            idx += 1
    return intervals


def validate_grid_and_intervals(
    grid_48: str,
    intervals: Sequence[Mapping[str, str]],
) -> bool:
    """Verify exact bijection between 48-char grid and interval objects."""
    try:
        derived = grid_to_intervals(grid_48)
    except ValueError:
        return False
    return derived == [{"from": it["from"], "to": it["to"]} for it in intervals]


def parse_news_date(text: str) -> date | None:
    """Parse hoe.com.ua news date such as '28 Лис 2026' (tolerating view counters)."""
    for match in _NEWS_DATE_RE.finditer(text):
        day = int(match.group(1))
        month_prefix = match.group(2).lower()
        year = int(match.group(3))
        month = _ABBREV_MONTHS.get(month_prefix)
        if month is None:
            continue
        try:
            return date(year, month, day)
        except ValueError:
            continue
    return None


def bind_date(
    text: str,
    *,
    reference_date: date,
    news_pub_date: date | None = None,
) -> date | None:
    """Bind GPV block text to a calendar date (explicit year first, then [anchor-14, anchor+8])."""
    explicit_dates: list[date] = []
    for match in _EXPLICIT_DATE_RE.finditer(text):
        day, month, year = (int(part) for part in match.groups())
        try:
            explicit_dates.append(date(year, month, day))
        except ValueError:
            continue
    if explicit_dates:
        return explicit_dates[0]

    text_match = _TEXTUAL_DATE_RE.search(text)
    if text_match is None:
        return None
    day = int(text_match.group(1))
    month = _GENITIVE_MONTHS[text_match.group(2).lower()]
    anchor = news_pub_date or reference_date
    win_start = anchor - timedelta(days=14)
    win_end = anchor + timedelta(days=8)

    candidates: list[date] = []
    for year in (anchor.year - 1, anchor.year, anchor.year + 1):
        try:
            cand = date(year, month, day)
        except ValueError:
            continue
        if win_start <= cand <= win_end:
            candidates.append(cand)

    if len(candidates) == 1:
        return candidates[0]
    return None


def _extract_update_time(text: str) -> str | None:
    for pat in _UPDATE_STAMP_PATTERNS:
        match = pat.search(text)
        if match is not None:
            return _normalize_clock(match.group(1))
    return None


def _segment_is_relevant(lines: Sequence[str], valid_markers: Sequence[str]) -> bool:
    joined = "\n".join(lines)
    if any(marker in joined for marker in valid_markers):
        return True
    return bool(_GLOBAL_CANCEL_RE.search(joined))


def extract_gpv_segments(html_text: str, selectors: GpvSelectorsConfig) -> list[list[str]]:
    """Extract candidate GPV text segments from a page's post container."""
    doc = parse_html(html_text)
    posts = select_elements(doc, selectors.post_container)
    if not posts:
        return []
    segments: list[list[str]] = []
    for seg in split_by_hr(posts[0]):
        lines = segment_text_lines(seg)
        if lines and _segment_is_relevant(lines, selectors.valid_markers):
            segments.append(lines)
    return segments


def _extract_single_text_segment(html_text: str, selectors: GpvSelectorsConfig) -> list[str]:
    doc = parse_html(html_text)
    posts = select_elements(doc, selectors.post_container)
    if not posts:
        return []
    return extract_clean_text_lines(posts[0])


def _canonical_block_hash(
    *,
    target_date: date | None,
    mode: GpvMode | None,
    update_time: str | None,
    subqueues: Mapping[str, tuple[tuple[str, str], ...]],
    text_command_action: TextCommandAction | None,
    evidence_text: str,
) -> str:
    if mode is None:
        raw_sig = f"unparsed|{target_date.isoformat() if target_date else ''}|{evidence_text}"
        return hashlib.sha256(raw_sig.encode("utf-8")).hexdigest()

    cmd_payload: dict[str, object] | None = None
    if text_command_action is not None:
        cmd_payload = {
            "action": text_command_action.action,
            "effective_time": text_command_action.effective_time,
            "subqueues": list(text_command_action.subqueues),
            "intervals": [list(pair) for pair in text_command_action.intervals],
        }

    structural = {
        "target_date": target_date.isoformat() if target_date else None,
        "mode": mode,
        "update_time": update_time,
        "subqueues": {
            sq: [list(pair) for pair in pairs] for sq, pairs in sorted(subqueues.items())
        },
        "command": cmd_payload,
    }
    encoded = json.dumps(structural, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    return hashlib.sha256(encoded.encode("utf-8")).hexdigest()


def parse_gpv_block(
    lines: Sequence[str],
    *,
    reference_date: date,
    news_pub_date: date | None = None,
    title_hint: str | None = None,
    allow_title_update_time: bool = True,
) -> ParsedGpvBlock:
    """Parse cleaned GPV text lines into a classified, structurally hashed block."""
    clean_lines = [line.strip() for line in lines if line and line.strip()]
    evidence_text = "\n".join(clean_lines)[:500]
    header_search_text = f"{title_hint}\n" if title_hint else ""

    subqueues: dict[str, tuple[tuple[str, str], ...]] = {}
    header_lines: list[str] = []
    parse_errors: list[str] = []

    for line in clean_lines:
        sq_match = _SUBQUEUE_LINE_RE.match(line)
        if sq_match is None:
            if not subqueues:
                header_lines.append(line)
            continue

        sq_id = sq_match.group(1)
        if sq_id not in _SUBQUEUE_SET:
            parse_errors.append(f"Unknown subqueue id {sq_id!r}")
            continue
        rhs = sq_match.group(2).strip().rstrip(".")
        if _NO_OUTAGE_RE.search(rhs):
            subqueues[sq_id] = ()
            continue

        raw_pairs = _INTERVAL_RE.findall(rhs)
        if not raw_pairs:
            parse_errors.append(f"No time intervals found for subqueue {sq_id}: {rhs!r}")
            continue
        parsed_pairs: list[tuple[str, str]] = []
        for raw_from, raw_to in raw_pairs:
            try:
                norm_from = _normalize_clock(raw_from)
                norm_to = (
                    "24:00" if _normalize_clock(raw_to) == "00:00" else _normalize_clock(raw_to)
                )
                s_slot = clock_to_slot(norm_from, is_end=False)
                e_slot = clock_to_slot(norm_to, is_end=True)
            except ValueError as exc:
                parse_errors.append(f"Invalid interval {raw_from}-{raw_to} for {sq_id}: {exc}")
                continue
            if e_slot <= s_slot:
                parse_errors.append(f"Inverted interval {raw_from}-{raw_to} for {sq_id}")
                continue
            parsed_pairs.append((slot_to_clock(s_slot), slot_to_clock(e_slot)))
        if parsed_pairs:
            subqueues[sq_id] = tuple(parsed_pairs)

    own_header_blob = "\n".join(header_lines if header_lines else clean_lines)
    header_blob = header_search_text + own_header_blob
    target_date = bind_date(
        own_header_blob,
        reference_date=reference_date,
        news_pub_date=news_pub_date,
    )
    if target_date is None and header_search_text:
        target_date = bind_date(
            header_blob,
            reference_date=reference_date,
            news_pub_date=news_pub_date,
        )
    if target_date is None:
        # Fallback: scan full block lines in case date appeared below subqueues.
        target_date = bind_date(
            header_search_text + "\n".join(clean_lines),
            reference_date=reference_date,
            news_pub_date=news_pub_date,
        )

    update_time = _extract_update_time(own_header_blob)
    if update_time is None and title_hint and allow_title_update_time:
        update_time = _extract_update_time(title_hint)

    if parse_errors:
        reason = "; ".join(parse_errors)
        return ParsedGpvBlock(
            target_date=target_date,
            mode=None,
            update_time=update_time,
            subqueues={},
            text_command_action=None,
            evidence_text=evidence_text,
            block_hash=_canonical_block_hash(
                target_date=target_date,
                mode=None,
                update_time=update_time,
                subqueues={},
                text_command_action=None,
                evidence_text=evidence_text,
            ),
            unparsed_reason=reason,
        )

    if target_date is None:
        return ParsedGpvBlock(
            target_date=None,
            mode=None,
            update_time=update_time,
            subqueues=subqueues,
            text_command_action=None,
            evidence_text=evidence_text,
            block_hash=_canonical_block_hash(
                target_date=None,
                mode=None,
                update_time=update_time,
                subqueues=subqueues,
                text_command_action=None,
                evidence_text=evidence_text,
            ),
            unparsed_reason="Could not bind GPV block to a calendar date",
        )

    mode: GpvMode | None = None
    text_cmd: TextCommandAction | None = None
    unparsed_reason: str | None = None

    if subqueues:
        is_full_schedule_override = len(subqueues) == len(SUBQUEUE_IDS) and update_time is not None
        if _DELTA_HEADER_RE.search(own_header_blob) and not is_full_schedule_override:
            mode = "delta_addition"
        elif update_time is not None:
            mode = "intraday_override"
        else:
            mode = "base_schedule"
    else:
        full_text = header_search_text + "\n".join(clean_lines)
        sq_cmd_match = _SHORT_CMD_SQ_RE.search(full_text)
        range_match = _SHORT_CMD_RANGE_RE.search(full_text)
        if sq_cmd_match and range_match:
            raw_from = range_match.group(1) or range_match.group(3)
            raw_to = range_match.group(2) or range_match.group(4)
            is_restore = bool(_RESTORE_WORD_RE.search(full_text))
            is_outage = bool(_OUTAGE_WORD_RE.search(full_text))
            if is_restore and not is_outage:
                action_kind: Literal["restore_subqueue", "outage_subqueue"] = "restore_subqueue"
            elif is_outage and not is_restore:
                action_kind = "outage_subqueue"
            else:
                unparsed_reason = f"Ambiguous directional command: {evidence_text}"
                return ParsedGpvBlock(
                    target_date=target_date,
                    mode=None,
                    update_time=update_time,
                    subqueues={},
                    text_command_action=None,
                    evidence_text=evidence_text,
                    block_hash=_canonical_block_hash(
                        target_date=target_date,
                        mode=None,
                        update_time=update_time,
                        subqueues={},
                        text_command_action=None,
                        evidence_text=evidence_text,
                    ),
                    unparsed_reason=unparsed_reason,
                )
            try:
                norm_from = _normalize_clock(raw_from)
                norm_to = (
                    "24:00" if _normalize_clock(raw_to) == "00:00" else _normalize_clock(raw_to)
                )
                s_slot = clock_to_slot(norm_from, is_end=False)
                e_slot = clock_to_slot(norm_to, is_end=True)
                if e_slot <= s_slot:
                    raise ValueError("end <= start")
            except ValueError as exc:
                return ParsedGpvBlock(
                    target_date=target_date,
                    mode=None,
                    update_time=update_time,
                    subqueues={},
                    text_command_action=None,
                    evidence_text=evidence_text,
                    block_hash=_canonical_block_hash(
                        target_date=target_date,
                        mode=None,
                        update_time=update_time,
                        subqueues={},
                        text_command_action=None,
                        evidence_text=evidence_text,
                    ),
                    unparsed_reason=f"Invalid interval in text command: {exc}",
                )
            mode = "text_command"
            text_cmd = TextCommandAction(
                action=action_kind,
                effective_time=update_time,
                subqueues=(sq_cmd_match.group(1),),
                intervals=((slot_to_clock(s_slot), slot_to_clock(e_slot)),),
            )
        elif _GLOBAL_CANCEL_RE.search(full_text):
            from_match = _EFFECTIVE_FROM_RE.search(full_text)
            eff = _normalize_clock(from_match.group(1)) if from_match else update_time
            mode = "text_command"
            text_cmd = TextCommandAction(action="cancel_all", effective_time=eff)
        else:
            unparsed_reason = "GPV block has no valid subqueues or recognized command"

    block_hash = _canonical_block_hash(
        target_date=target_date,
        mode=mode,
        update_time=update_time,
        subqueues=subqueues,
        text_command_action=text_cmd,
        evidence_text=evidence_text,
    )
    return ParsedGpvBlock(
        target_date=target_date,
        mode=mode,
        update_time=update_time,
        subqueues=subqueues,
        text_command_action=text_cmd,
        evidence_text=evidence_text,
        block_hash=block_hash,
        unparsed_reason=unparsed_reason,
    )


def extract_news_post_lines(html_text: str, selectors: GpvSelectorsConfig) -> list[str]:
    """Extract clean text lines from a single news detail post container."""
    return _extract_single_text_segment(html_text, selectors)

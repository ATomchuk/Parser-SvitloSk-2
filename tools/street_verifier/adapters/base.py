"""Shared street parsing & normalization helpers for external HTML adapters."""

from __future__ import annotations

import re
import unicodedata

from lxml import html as lh

from src.core.community import canonicalize_street_prefix

# Suffix forms used on postcode.in.ua (e.g. "Кільцева вул.", "Польовий пров.")
_SUFFIX_TYPE_RE = re.compile(
    r"^(?P<name>.+?)\s+(?P<stype>"
    r"вул\.?|вулиця|пров\.?|провулок|пр-к|"
    r"просп\.?|проспект|пр-т|"
    r"пл\.?|площа|майдан|"
    r"б-р|бульвар|наб\.?|набережна|туп\.?|тупик|шосе|алея|урочище"
    r")$",
    re.IGNORECASE,
)

_CANONICAL_PREFIX_RE = re.compile(
    r"^(вул\.|пров\.|просп\.|пл\.|б-р|наб\.|туп\.|шосе|алея|урочище)\s+(.+)$",
    re.IGNORECASE,
)


def normalize_external_street(raw_street: str) -> tuple[str, str, str]:
    """Normalize prefix/suffix street notation to (type, name, canonical_street)."""
    text = unicodedata.normalize("NFC", raw_street)
    text = re.sub(r"[’ʼ‘`]", "'", text)
    text = re.sub(r"[—–−]", "-", text)
    text = text.replace("ё", "е").replace("Ё", "Е")
    text = re.sub(r"\s+", " ", text).strip()

    if not text:
        return "", "", ""

    prefixed = canonicalize_street_prefix(text)
    m_pref = _CANONICAL_PREFIX_RE.match(prefixed)
    if m_pref:
        stype = m_pref.group(1)
        sname = m_pref.group(2).strip()
        return stype, sname, f"{stype} {sname}"

    m_suf = _SUFFIX_TYPE_RE.match(text)
    if m_suf:
        raw_name = m_suf.group("name").strip()
        raw_type = m_suf.group("stype").strip()
        reordered = canonicalize_street_prefix(f"{raw_type} {raw_name}")
        m_reord = _CANONICAL_PREFIX_RE.match(reordered)
        if m_reord:
            stype = m_reord.group(1)
            sname = m_reord.group(2).strip()
            return stype, sname, f"{stype} {sname}"

    return "", text, text


def parse_html_document(raw_bytes: bytes, encoding: str = "utf-8") -> lh.HtmlElement:
    """Decode HTML bytes safely and parse into an lxml HtmlElement."""
    text = raw_bytes.decode(encoding, errors="replace")
    return lh.fromstring(text)

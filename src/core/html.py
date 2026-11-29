"""HTML parsing and text extraction helpers built on lxml."""

from __future__ import annotations

import hashlib
import re
from collections.abc import Sequence

from lxml import html as lxml_html
from lxml.html import HtmlElement

_BLOCK_TAGS = frozenset(
    {
        "address",
        "article",
        "aside",
        "blockquote",
        "br",
        "dd",
        "div",
        "dl",
        "dt",
        "figcaption",
        "figure",
        "footer",
        "h1",
        "h2",
        "h3",
        "h4",
        "h5",
        "h6",
        "header",
        "hr",
        "li",
        "main",
        "nav",
        "ol",
        "p",
        "pre",
        "section",
        "table",
        "tbody",
        "td",
        "tfoot",
        "th",
        "thead",
        "tr",
        "ul",
    }
)
_SKIP_TAGS = frozenset({"script", "style", "noscript", "template"})
_WS_RE = re.compile(r"[ \t\r\f\v]+")


def parse_html(text: str) -> HtmlElement:
    """Parse an HTML string or fragment into an lxml HtmlElement."""
    if not text or not text.strip():
        raise ValueError("Cannot parse empty HTML input")
    return lxml_html.fromstring(text)


def _clean_fragment(raw: str | None) -> str:
    if not raw:
        return ""
    return raw.replace("\xa0", " ").replace("\u200b", "").replace("\ufeff", "")


def _append_text(chunks: list[str], raw: str | None) -> None:
    cleaned = _clean_fragment(raw)
    if cleaned:
        chunks.append(cleaned)


def _collect_text(node: HtmlElement, chunks: list[str]) -> None:
    tag = node.tag.lower() if isinstance(node.tag, str) else ""
    if tag in _SKIP_TAGS:
        return
    if tag == "br":
        chunks.append("\n")
        return

    is_block = tag in _BLOCK_TAGS
    if is_block:
        chunks.append("\n")

    _append_text(chunks, node.text)
    for child in node:
        if isinstance(child.tag, str):
            _collect_text(child, chunks)
        _append_text(chunks, child.tail)

    if is_block:
        chunks.append("\n")


def extract_clean_text_lines(element: HtmlElement) -> list[str]:
    """Extract normalized non-empty lines from an HTML element without mutating it."""
    chunks: list[str] = []
    _collect_text(element, chunks)
    joined = "".join(chunks)
    lines: list[str] = []
    for raw_line in joined.splitlines():
        normalized = _WS_RE.sub(" ", raw_line).strip()
        if normalized:
            lines.append(normalized)
    return lines


def split_by_hr(container: HtmlElement) -> list[list[HtmlElement]]:
    """Split direct child elements of container into segments separated by <hr>."""
    segments: list[list[HtmlElement]] = [[]]
    for child in container:
        if isinstance(child.tag, str) and child.tag.lower() == "hr":
            segments.append([])
        else:
            segments[-1].append(child)
    return segments


def segment_text_lines(segment: Sequence[HtmlElement]) -> list[str]:
    """Extract clean non-empty text lines across all elements of an HR segment."""
    lines: list[str] = []
    for elem in segment:
        lines.extend(extract_clean_text_lines(elem))
    return lines


def block_sha256(lines_or_text: str | Sequence[str]) -> str:
    """Compute SHA-256 hex digest for canonicalized text lines."""
    if isinstance(lines_or_text, str):
        raw_lines = lines_or_text.splitlines()
    else:
        raw_lines = list(lines_or_text)
    normalized_lines = [
        _WS_RE.sub(" ", _clean_fragment(line)).strip()
        for line in raw_lines
        if line and line.strip()
    ]
    payload = "\n".join(item for item in normalized_lines if item).encode("utf-8")
    return hashlib.sha256(payload).hexdigest()


def element_has_classes(element: HtmlElement, *classes: str) -> bool:
    """Check whether element carries all specified CSS classes."""
    raw = element.attrib.get("class", "")
    present = set(raw.split())
    return all(cls in present for cls in classes)


def find_by_tag_and_classes(root: HtmlElement, selector: str) -> list[HtmlElement]:
    """Match a simple 'tag.cls1.cls2' CSS selector without requiring cssselect."""
    parts = [part for part in selector.strip().split(".") if part]
    if not parts:
        return []
    if selector.strip().startswith("."):
        tag = "*"
        classes = parts
    else:
        tag = parts[0]
        classes = parts[1:]
    candidates = root.iter() if tag == "*" else root.iter(tag)
    return [
        el
        for el in candidates
        if isinstance(el.tag, str) and (not classes or element_has_classes(el, *classes))
    ]

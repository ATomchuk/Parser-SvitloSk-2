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
_ATTR_RE = re.compile(r"""\[([a-zA-Z_][\w-]*)(?:\s*=\s*(?:"([^"]*)"|'([^']*)'|([^\]]*)))?\]""")
_TAG_RE = re.compile(r"^([a-zA-Z_*][\w-]*)")
_MODIFIER_RE = re.compile(r"([#.])([a-zA-Z_][\w-]*)")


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


def _xpath_literal(value: str) -> str:
    if "'" not in value:
        return f"'{value}'"
    if '"' not in value:
        return f'"{value}"'
    parts = value.split("'")
    joined = ', "\'", '.join(f"'{p}'" for p in parts)
    return f"concat({joined})"


def _compound_css_to_xpath_step(segment: str) -> str:
    remaining = segment.strip()
    if not remaining:
        raise ValueError("Empty CSS selector segment")

    predicates: list[str] = []

    def _collect_attr(match: re.Match[str]) -> str:
        attr_name = match.group(1)
        val = match.group(2) if match.group(2) is not None else match.group(3)
        if val is None and match.group(4) is not None:
            val = match.group(4).strip()
        if val is None:
            predicates.append(f"@{attr_name}")
        else:
            predicates.append(f"@{attr_name}={_xpath_literal(val)}")
        return ""

    without_attrs = _ATTR_RE.sub(_collect_attr, remaining)
    tag_match = _TAG_RE.match(without_attrs)
    if tag_match:
        tag = tag_match.group(1)
        tail = without_attrs[tag_match.end() :]
    else:
        tag = "*"
        tail = without_attrs

    pos = 0
    for mod in _MODIFIER_RE.finditer(tail):
        if mod.start() != pos:
            raise ValueError(f"Unsupported CSS selector syntax in {segment!r}")
        kind, ident = mod.group(1), mod.group(2)
        if kind == "#":
            predicates.append(f"@id={_xpath_literal(ident)}")
        else:
            predicates.append(f"contains(concat(' ', normalize-space(@class), ' '), ' {ident} ')")
        pos = mod.end()

    if pos != len(tail):
        raise ValueError(f"Unsupported CSS selector syntax in {segment!r}")

    if predicates:
        return f"{tag}[{' and '.join(predicates)}]"
    return tag


def css_to_xpath(selector: str) -> str:
    """Convert a supported CSS selector subset into a descendant XPath expression."""
    branches = [part.strip() for part in selector.split(",") if part.strip()]
    if not branches:
        raise ValueError(f"Empty CSS selector: {selector!r}")

    xpath_branches: list[str] = []
    for branch in branches:
        tokens = branch.replace(">", " > ").split()
        parts: list[str] = []
        axis = "descendant-or-self::"
        for tok in tokens:
            if tok == ">":
                if not parts:
                    raise ValueError(f"Unexpected leading '>' in selector {selector!r}")
                axis = "/"
                continue
            step = _compound_css_to_xpath_step(tok)
            parts.append(f"{axis}{step}")
            axis = "//"
        if axis == "/" or not parts:
            raise ValueError(f"Unexpected trailing '>' in selector {selector!r}")
        xpath_branches.append("".join(parts))

    return " | ".join(xpath_branches)


def select_elements(root: HtmlElement, selector: str) -> list[HtmlElement]:
    """Query HtmlElement descendants using a CSS selector subset without cssselect."""
    xpath_expr = css_to_xpath(selector)
    matched = root.xpath(xpath_expr)
    if not isinstance(matched, list):
        return []
    return [el for el in matched if isinstance(el, HtmlElement)]


def find_by_tag_and_classes(root: HtmlElement, selector: str) -> list[HtmlElement]:
    """Match a simple or nested CSS selector without requiring cssselect."""
    return select_elements(root, selector)

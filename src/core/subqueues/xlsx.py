"""Safe OOXML (.xlsx) reader implemented purely on stdlib zipfile and lxml.etree."""

from __future__ import annotations

import io
import posixpath
import re
import zipfile
from dataclasses import dataclass
from pathlib import Path

from lxml import etree

from src.core.constants import SUBQUEUE_IDS

DEFAULT_MAX_COMPRESSED_BYTES = 8 * 1024 * 1024
DEFAULT_MAX_UNCOMPRESSED_BYTES = 40 * 1024 * 1024
DEFAULT_MAX_ZIP_ENTRIES = 500
_READ_CHUNK_BYTES = 65536

_EXPECTED_HEADERS = (
    "населений пункт",
    "вулиця",
    "список будинків",
    "черга/підчерга",
)
_VALID_SUBQUEUE_SET: frozenset[str] = frozenset(SUBQUEUE_IDS)

_CELL_REF_RE = re.compile(r"^([A-Z]+)(\d+)$")
_SUBQUEUE_CELL_RE = re.compile(r"^\s*([1-6]\.[12])\.?\s*підчерга\s*$", re.IGNORECASE)
_INTEGER_FLOAT_RE = re.compile(r"^\d+\.0+$")
_FORBIDDEN_XML_DECL_RE = re.compile(rb"<!(?:DOCTYPE|ENTITY)\b", re.IGNORECASE)
_HTML_PREFIX_RE = re.compile(rb"^\s*(?:<!doctype\s+html|<html\b)", re.IGNORECASE)


class XlsxError(ValueError):
    """Base error for subqueues XLSX parsing failures."""


class XlsxLayoutError(XlsxError):
    """Raised when the source container, sheet layout, or cells violate expected structure."""


class XlsxSecurityError(XlsxLayoutError):
    """Raised when archive compression limits or unsafe XML constructs are violated."""


class XlsxEmptyError(XlsxError):
    """Raised when the workbook header is valid but zero data rows exist."""


@dataclass(frozen=True, slots=True)
class XlsxRow:
    """Single parsed data row from the REM subqueues worksheet."""

    row_number: int
    settlement: str
    street: str
    houses_raw: str
    subqueue: str
    raw_subqueue: str


@dataclass(frozen=True, slots=True)
class XlsxDocument:
    """Parsed XLSX workbook payload."""

    sheet_name: str
    title: str
    header_row: int
    rows: tuple[XlsxRow, ...]
    total_rows_seen: int


@dataclass(slots=True)
class _ByteBudget:
    limit: int
    used: int = 0

    def consume(self, count: int) -> None:
        self.used += count
        if self.used > self.limit:
            raise XlsxSecurityError(
                f"Uncompressed XML size exceeds limit ({self.used} > {self.limit} bytes)"
            )


def _local_name(tag: object) -> str:
    if not isinstance(tag, str):
        return ""
    if "}" in tag:
        return tag.rsplit("}", 1)[1]
    return tag


def _collapse_ws(text: str) -> str:
    return re.sub(r"\s+", " ", text).strip()


def _parse_xml_safe(xml_bytes: bytes, *, member_name: str) -> etree._Element:
    if _FORBIDDEN_XML_DECL_RE.search(xml_bytes):
        raise XlsxSecurityError(f"Forbidden DOCTYPE/ENTITY declaration in {member_name}")
    parser = etree.XMLParser(
        resolve_entities=False,
        no_network=True,
        dtd_validation=False,
        load_dtd=False,
        huge_tree=False,
    )
    try:
        return etree.fromstring(xml_bytes, parser=parser)
    except etree.XMLSyntaxError as exc:
        raise XlsxLayoutError(f"Malformed XML in {member_name}: {exc}") from exc


def _read_member_limited(
    zf: zipfile.ZipFile,
    members: dict[str, zipfile.ZipInfo],
    member_name: str,
    budget: _ByteBudget,
) -> bytes:
    info = members.get(member_name)
    if info is None:
        raise XlsxLayoutError(f"Missing required OOXML entry: {member_name}")
    if info.file_size > budget.limit - budget.used:
        raise XlsxSecurityError(
            f"Entry {member_name} declared size {info.file_size} exceeds remaining budget"
        )
    buf = io.BytesIO()
    with zf.open(info, "r") as stream:
        while True:
            chunk = stream.read(_READ_CHUNK_BYTES)
            if not chunk:
                break
            budget.consume(len(chunk))
            buf.write(chunk)
    return buf.getvalue()


def _resolve_target_sheet_path(
    workbook_root: etree._Element,
    rels_root: etree._Element,
) -> tuple[str, str]:
    first_sheet_name = ""
    first_rid = ""
    for elem in workbook_root.iter():
        if _local_name(elem.tag) == "sheet":
            first_sheet_name = str(elem.get("name") or "").strip()
            for attr_key, attr_val in elem.attrib.items():
                if _local_name(attr_key) == "id" or attr_key.endswith("}id") or attr_key == "id":
                    first_rid = str(attr_val)
                    break
            break

    if not first_sheet_name or not first_rid:
        raise XlsxLayoutError("Workbook does not declare a primary worksheet relationship")

    rel_target = ""
    for elem in rels_root.iter():
        if _local_name(elem.tag) == "Relationship" and elem.get("Id") == first_rid:
            rel_target = str(elem.get("Target") or "").strip()
            break

    if not rel_target:
        raise XlsxLayoutError(f"Missing worksheet relationship target for id={first_rid!r}")

    normalized = (
        posixpath.normpath(rel_target.lstrip("/"))
        if rel_target.startswith("/")
        else posixpath.normpath(posixpath.join("xl", rel_target))
    )
    if normalized.startswith("..") or "/../" in normalized or not normalized.endswith(".xml"):
        raise XlsxLayoutError(f"Unsafe or invalid worksheet target path: {rel_target!r}")
    return first_sheet_name, normalized


def _collect_text_excluding_rph(elem: etree._Element) -> str:
    parts: list[str] = []
    for child in elem:
        name = _local_name(child.tag)
        if name == "rPh":
            continue
        if name == "t":
            parts.append(child.text or "")
        else:
            parts.append(_collect_text_excluding_rph(child))
    return "".join(parts)


def _parse_shared_strings(root: etree._Element) -> list[str]:
    strings: list[str] = []
    for child in root:
        if _local_name(child.tag) == "si":
            strings.append(_collect_text_excluding_rph(child))
    return strings


def _extract_cell_text(cell: etree._Element, shared_strings: list[str]) -> str:
    cell_type = cell.get("t")
    if cell_type == "s":
        v_elem = next((c for c in cell if _local_name(c.tag) == "v"), None)
        if v_elem is None or v_elem.text is None:
            raise XlsxLayoutError(
                f"Shared string cell {cell.get('r')!r} has missing string index <v>"
            )
        try:
            idx = int(v_elem.text.strip())
        except ValueError as exc:
            raise XlsxLayoutError(
                f"Invalid shared string index {v_elem.text!r} at {cell.get('r')!r}"
            ) from exc
        if idx < 0 or idx >= len(shared_strings):
            raise XlsxLayoutError(f"Shared string index out of range ({idx}) at {cell.get('r')!r}")
        return shared_strings[idx]

    if cell_type == "inlineStr":
        is_elem = next((c for c in cell if _local_name(c.tag) == "is"), None)
        if is_elem is None:
            return ""
        return _collect_text_excluding_rph(is_elem)

    v_elem = next((c for c in cell if _local_name(c.tag) == "v"), None)
    if v_elem is None or v_elem.text is None:
        return ""
    raw = str(v_elem.text).strip()
    if not raw:
        return ""
    if (cell_type is None or cell_type == "n") and _INTEGER_FLOAT_RE.match(raw):
        return raw.split(".", 1)[0]
    return raw


def _parse_sheet_rows(
    sheet_root: etree._Element,
    shared_strings: list[str],
) -> tuple[dict[int, dict[str, str]], int]:
    rows_by_num: dict[int, dict[str, str]] = {}
    sheet_data = next((c for c in sheet_root if _local_name(c.tag) == "sheetData"), None)
    if sheet_data is None:
        raise XlsxLayoutError("Worksheet missing <sheetData> element")

    total_rows = 0
    for idx, row_elem in enumerate(sheet_data, start=1):
        if _local_name(row_elem.tag) != "row":
            continue
        total_rows += 1
        row_r_attr = row_elem.get("r")
        if row_r_attr is not None:
            try:
                row_num = int(row_r_attr)
            except ValueError as exc:
                raise XlsxLayoutError(f"Invalid row index r={row_r_attr!r}") from exc
        else:
            row_num = idx

        row_cells: dict[str, str] = {}
        for cell_elem in row_elem:
            if _local_name(cell_elem.tag) != "c":
                continue
            ref = cell_elem.get("r")
            if not ref:
                raise XlsxLayoutError(
                    f"Cell missing required sparse coordinate 'r' in row {row_num}"
                )
            ref_match = _CELL_REF_RE.match(ref)
            if ref_match is None:
                raise XlsxLayoutError(f"Malformed cell reference {ref!r} in row {row_num}")
            col_letters, ref_row_str = ref_match.group(1), ref_match.group(2)
            if int(ref_row_str) != row_num:
                raise XlsxLayoutError(
                    f"Cell coordinate {ref!r} does not match parent row {row_num}"
                )
            row_cells[col_letters] = _extract_cell_text(cell_elem, shared_strings)

        rows_by_num[row_num] = row_cells

    return rows_by_num, total_rows


def parse_xlsx_bytes(
    raw_bytes: bytes,
    *,
    max_compressed_bytes: int = DEFAULT_MAX_COMPRESSED_BYTES,
    max_uncompressed_bytes: int = DEFAULT_MAX_UNCOMPRESSED_BYTES,
    max_zip_entries: int = DEFAULT_MAX_ZIP_ENTRIES,
) -> XlsxDocument:
    """Safely validate and extract subqueues rows from raw .xlsx bytes."""
    if not raw_bytes:
        raise XlsxLayoutError("Empty XLSX payload")
    if len(raw_bytes) > max_compressed_bytes:
        raise XlsxSecurityError(
            f"Compressed XLSX size exceeds limit ({len(raw_bytes)} > {max_compressed_bytes} bytes)"
        )
    if raw_bytes.startswith(b"\xd0\xcf\x11\xe0"):
        raise XlsxLayoutError("Legacy binary .xls (OLE2) format is not supported; expected .xlsx")
    if _HTML_PREFIX_RE.match(raw_bytes[:512]):
        raise XlsxLayoutError("Received HTML document instead of .xlsx archive")

    try:
        zf = zipfile.ZipFile(io.BytesIO(raw_bytes), mode="r")
    except zipfile.BadZipFile as exc:
        raise XlsxLayoutError(f"Payload is not a valid ZIP/.xlsx container: {exc}") from exc

    with zf:
        infos = zf.infolist()
        if len(infos) > max_zip_entries:
            raise XlsxSecurityError(
                f"ZIP archive entry count exceeds limit ({len(infos)} > {max_zip_entries})"
            )
        members = {info.filename: info for info in infos}
        budget = _ByteBudget(limit=max_uncompressed_bytes)

        if "mimetype" in members:
            mime = _read_member_limited(zf, members, "mimetype", budget)
            if b"opendocument" in mime.lower():
                raise XlsxLayoutError("OpenDocument (.ods) format is not supported; expected .xlsx")

        if "xl/workbook.xml" not in members or "xl/_rels/workbook.xml.rels" not in members:
            raise XlsxLayoutError("ZIP container is missing required OOXML workbook files")

        workbook_xml = _read_member_limited(zf, members, "xl/workbook.xml", budget)
        rels_xml = _read_member_limited(zf, members, "xl/_rels/workbook.xml.rels", budget)

        workbook_root = _parse_xml_safe(workbook_xml, member_name="xl/workbook.xml")
        rels_root = _parse_xml_safe(rels_xml, member_name="xl/_rels/workbook.xml.rels")
        sheet_name, sheet_path = _resolve_target_sheet_path(workbook_root, rels_root)

        shared_strings: list[str] = []
        if "xl/sharedStrings.xml" in members:
            ss_xml = _read_member_limited(zf, members, "xl/sharedStrings.xml", budget)
            ss_root = _parse_xml_safe(ss_xml, member_name="xl/sharedStrings.xml")
            shared_strings = _parse_shared_strings(ss_root)

        sheet_xml = _read_member_limited(zf, members, sheet_path, budget)
        sheet_root = _parse_xml_safe(sheet_xml, member_name=sheet_path)

    rows_by_num, total_rows_seen = _parse_sheet_rows(sheet_root, shared_strings)
    if not rows_by_num:
        raise XlsxEmptyError("Worksheet contains no rows")

    sorted_row_nums = sorted(rows_by_num)
    header_row: int | None = None
    for row_num in sorted_row_nums[:10]:
        cells = rows_by_num[row_num]
        cols = tuple(_collapse_ws(cells.get(col, "")).lower() for col in ("A", "B", "C", "D"))
        if cols == _EXPECTED_HEADERS:
            header_row = row_num
            break

    if header_row is None:
        raise XlsxLayoutError(
            "Expected XLSX header row ('Населений пункт' | 'Вулиця' | "
            "'Список будинків' | 'Черга/підчерга') not found"
        )

    title = ""
    for row_num in sorted_row_nums:
        if row_num >= header_row:
            break
        for col in ("A", "B", "C", "D"):
            candidate = _collapse_ws(rows_by_num[row_num].get(col, ""))
            if candidate:
                title = candidate
                break
        if title:
            break

    parsed_rows: list[XlsxRow] = []
    for row_num in sorted_row_nums:
        if row_num <= header_row:
            continue
        cells = rows_by_num[row_num]
        settlement = _collapse_ws(cells.get("A", ""))
        street = _collapse_ws(cells.get("B", ""))
        houses_raw = _collapse_ws(cells.get("C", ""))
        raw_subqueue = _collapse_ws(cells.get("D", ""))

        if not settlement and not street and not houses_raw and not raw_subqueue:
            continue

        if not settlement or not street or not raw_subqueue:
            raise XlsxLayoutError(
                f"Row {row_num} has missing required columns "
                f"(A={settlement!r}, B={street!r}, D={raw_subqueue!r})"
            )

        subqueue_match = _SUBQUEUE_CELL_RE.match(raw_subqueue)
        if subqueue_match is None or subqueue_match.group(1) not in _VALID_SUBQUEUE_SET:
            raise XlsxLayoutError(
                f"Invalid subqueue value {raw_subqueue!r} in column D at row {row_num}"
            )
        subqueue = subqueue_match.group(1)

        parsed_rows.append(
            XlsxRow(
                row_number=row_num,
                settlement=settlement,
                street=street,
                houses_raw=houses_raw,
                subqueue=subqueue,
                raw_subqueue=raw_subqueue,
            )
        )

    if not parsed_rows:
        raise XlsxEmptyError("Worksheet header is present but no data rows exist")

    return XlsxDocument(
        sheet_name=sheet_name,
        title=title,
        header_row=header_row,
        rows=tuple(parsed_rows),
        total_rows_seen=total_rows_seen,
    )


def parse_xlsx_file(
    path: Path,
    *,
    max_compressed_bytes: int = DEFAULT_MAX_COMPRESSED_BYTES,
    max_uncompressed_bytes: int = DEFAULT_MAX_UNCOMPRESSED_BYTES,
    max_zip_entries: int = DEFAULT_MAX_ZIP_ENTRIES,
) -> XlsxDocument:
    """Read and parse a local .xlsx file on disk."""
    if not path.is_file():
        raise XlsxLayoutError(f"XLSX file not found: {path}")
    file_size = path.stat().st_size
    if file_size > max_compressed_bytes:
        raise XlsxSecurityError(
            f"Compressed XLSX size exceeds limit ({file_size} > {max_compressed_bytes} bytes)"
        )
    raw = path.read_bytes()
    return parse_xlsx_bytes(
        raw,
        max_compressed_bytes=max_compressed_bytes,
        max_uncompressed_bytes=max_uncompressed_bytes,
        max_zip_entries=max_zip_entries,
    )

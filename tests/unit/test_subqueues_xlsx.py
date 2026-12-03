"""Unit and security tests for the pure OOXML (.xlsx) subqueues reader."""

from __future__ import annotations

import io
import zipfile
from dataclasses import dataclass
from pathlib import Path
from typing import Any
from xml.sax.saxutils import escape

import pytest

from src.core.subqueues import (
    XlsxEmptyError,
    XlsxLayoutError,
    XlsxSecurityError,
    parse_xlsx_bytes,
    parse_xlsx_file,
)

_NS_MAIN = "http://schemas.openxmlformats.org/spreadsheetml/2006/main"
_NS_REL = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"


@dataclass(frozen=True, slots=True)
class SyntheticCell:
    """Explicit cell specification for synthetic OOXML test workbooks."""

    ref: str
    cell_type: str | None
    value: str
    missing_v: bool = False
    rich_text: tuple[str, ...] = ()


def _build_synthetic_xlsx(
    rows: list[tuple[int, list[SyntheticCell]]],
    *,
    shared_strings: list[str] | None = None,
    rich_shared_strings: list[tuple[tuple[str, ...], str | None]] | None = None,
    sheet_name: str = "Аркуш1",
    target_path: str = "worksheets/sheet1.xml",
    extra_entries: dict[str, bytes] | None = None,
    workbook_xml_override: bytes | None = None,
    include_shared_strings: bool = True,
    compress_type: int = zipfile.ZIP_DEFLATED,
) -> bytes:
    """Assemble a minimal valid .xlsx archive in memory using stdlib zipfile."""
    buf = io.BytesIO()
    ss_list = list(shared_strings or [])

    with zipfile.ZipFile(buf, "w", compression=compress_type) as zf:
        zf.writestr(
            "[Content_Types].xml",
            (
                '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
                '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
                '<Default Extension="rels" '
                'ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
                '<Default Extension="xml" ContentType="application/xml"/>'
                '<Override PartName="/xl/workbook.xml" '
                'ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet.main+xml"/>'
                f'<Override PartName="/xl/{target_path.lstrip("/")}" '
                'ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.worksheet+xml"/>'
                '<Override PartName="/xl/sharedStrings.xml" '
                'ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.sharedStrings+xml"/>'
                "</Types>"
            ).encode(),
        )
        zf.writestr(
            "_rels/.rels",
            (
                b'<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
                b'<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
                b'<Relationship Id="rId1" '
                b'Type="http://schemas.openxmlformats.org/officeDocument/'
                b'2006/relationships/officeDocument" '
                b'Target="xl/workbook.xml"/>'
                b"</Relationships>"
            ),
        )
        zf.writestr(
            "xl/workbook.xml",
            workbook_xml_override
            if workbook_xml_override is not None
            else (
                '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
                f'<workbook xmlns="{_NS_MAIN}" xmlns:r="{_NS_REL}">'
                "<sheets>"
                f'<sheet name="{escape(sheet_name)}" sheetId="1" r:id="rId1"/>'
                "</sheets>"
                "</workbook>"
            ).encode(),
        )
        zf.writestr(
            "xl/_rels/workbook.xml.rels",
            (
                '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
                '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
                '<Relationship Id="rId1" '
                'Type="http://schemas.openxmlformats.org/officeDocument/'
                '2006/relationships/worksheet" '
                f'Target="{escape(target_path)}"/>'
                "</Relationships>"
            ).encode(),
        )

        if include_shared_strings:
            si_xml_parts: list[str] = []
            for text in ss_list:
                si_xml_parts.append(f'<si><t xml:space="preserve">{escape(text)}</t></si>')
            for runs, phonetic in rich_shared_strings or []:
                run_xml = "".join(
                    f'<r><t xml:space="preserve">{escape(part)}</t></r>' for part in runs
                )
                rph_xml = f'<rPh sb="0" eb="1"><t>{escape(phonetic)}</t></rPh>' if phonetic else ""
                si_xml_parts.append(f"<si>{run_xml}{rph_xml}</si>")
            zf.writestr(
                "xl/sharedStrings.xml",
                (
                    '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
                    f'<sst xmlns="{_NS_MAIN}">{"".join(si_xml_parts)}</sst>'
                ).encode(),
            )

        row_xml_parts: list[str] = []
        for row_num, cells in rows:
            cell_xml_parts: list[str] = []
            for cell in cells:
                r_attr = f' r="{escape(cell.ref)}"' if cell.ref else ""
                t_attr = f' t="{escape(cell.cell_type)}"' if cell.cell_type is not None else ""
                if cell.cell_type == "inlineStr":
                    if cell.rich_text:
                        runs_xml = "".join(
                            f"<r><t>{escape(part)}</t></r>" for part in cell.rich_text
                        )
                        body = f"<is>{runs_xml}</is>"
                    else:
                        body = f"<is><t>{escape(cell.value)}</t></is>"
                elif cell.missing_v:
                    body = ""
                else:
                    body = f"<v>{escape(cell.value)}</v>"
                cell_xml_parts.append(f"<c{r_attr}{t_attr}>{body}</c>")
            row_xml_parts.append(f'<row r="{row_num}">{"".join(cell_xml_parts)}</row>')

        sheet_member = (
            target_path.lstrip("/") if target_path.startswith("/") else f"xl/{target_path}"
        )
        zf.writestr(
            sheet_member,
            (
                '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
                f'<worksheet xmlns="{_NS_MAIN}">'
                f"<sheetData>{''.join(row_xml_parts)}</sheetData>"
                "</worksheet>"
            ).encode(),
        )

        for name, data in (extra_entries or {}).items():
            zf.writestr(name, data)

    return buf.getvalue()


def _header_rows() -> list[tuple[int, list[SyntheticCell]]]:
    return [
        (
            1,
            [
                SyntheticCell("A1", "s", "0"),
                SyntheticCell("B1", None, "", missing_v=True),
            ],
        ),
        (2, [SyntheticCell("C2", None, "", missing_v=True)]),
        (
            3,
            [
                SyntheticCell("A3", "s", "1"),
                SyntheticCell("B3", "s", "2"),
                SyntheticCell("C3", "s", "3"),
                SyntheticCell("D3", "s", "4"),
            ],
        ),
    ]


def _base_shared_strings() -> list[str]:
    return [
        "Старокостянтинівський РЕМ",
        "Населений пункт",
        "Вулиця",
        "Список будинків",
        "Черга/підчерга",
    ]


def test_parse_xlsx_supports_all_cell_types_and_sparse_cells(tmp_path: Path) -> None:
    ss = _base_shared_strings() + [
        "м. Старокостянтинів",
        "вул. Ессенська",
        "2 б.4, 28",
        "3.2. підчерга",
        "4.1. підчерга",
    ]
    rows = _header_rows() + [
        # Sparse order: D4 before A4, C4 omitted? Keep empty C5 as sparse omitted cell
        (
            4,
            [
                SyntheticCell("D4", "s", "8"),
                SyntheticCell("B4", "s", "6"),
                SyntheticCell("A4", "s", "5"),
                SyntheticCell("C4", "s", "7"),
            ],
        ),
        # Numeric <v> without t="s" + inlineStr + rich string excluding phonetic rPh
        (
            5,
            [
                SyntheticCell("A5", "inlineStr", "с. Залісся"),
                SyntheticCell("B5", "s", "10"),
                SyntheticCell("C5", None, "22.0"),
                SyntheticCell("D5", "str", "4.1. підчерга"),
            ],
        ),
        # Sparse row where C6 is omitted (street without house numbers)
        (
            6,
            [
                SyntheticCell("A6", "s", "5"),
                SyntheticCell("B6", "inlineStr", "вул. Нова"),
                SyntheticCell("D6", "s", "9"),
            ],
        ),
        # Blank row should be skipped
        (7, []),
    ]
    payload = _build_synthetic_xlsx(
        rows,
        shared_strings=ss,
        rich_shared_strings=[(("вул. ", "Садова"), "PHONETIC_IGNORE")],
    )
    doc = parse_xlsx_bytes(payload)
    assert doc.sheet_name == "Аркуш1"
    assert doc.title == "Старокостянтинівський РЕМ"
    assert doc.header_row == 3
    assert len(doc.rows) == 3

    assert doc.rows[0].row_number == 4
    assert doc.rows[0].settlement == "м. Старокостянтинів"
    assert doc.rows[0].street == "вул. Ессенська"
    assert doc.rows[0].houses_raw == "2 б.4, 28"
    assert doc.rows[0].subqueue == "3.2"

    assert doc.rows[1].settlement == "с. Залісся"
    assert doc.rows[1].street == "вул. Садова"
    assert doc.rows[1].houses_raw == "22"
    assert doc.rows[1].subqueue == "4.1"

    assert doc.rows[2].houses_raw == ""
    assert doc.rows[2].subqueue == "4.1"

    xlsx_path = tmp_path / "sample.xlsx"
    xlsx_path.write_bytes(payload)
    doc_from_file = parse_xlsx_file(xlsx_path)
    assert doc_from_file == doc


@pytest.mark.parametrize(
    "bad_payload",
    [
        b"<html><body>Access Denied</body></html>",
        b"  <!DOCTYPE html><html><title>403</title></html>",
        b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1legacy-xls",
        b"not a zip archive at all",
    ],
)
def test_rejects_non_xlsx_or_html_payloads(bad_payload: bytes) -> None:
    with pytest.raises(XlsxLayoutError):
        parse_xlsx_bytes(bad_payload)


def test_rejects_ods_container_and_missing_workbook() -> None:
    ods_buf = io.BytesIO()
    with zipfile.ZipFile(ods_buf, "w") as zf:
        zf.writestr("mimetype", b"application/vnd.oasis.opendocument.spreadsheet")
        zf.writestr("content.xml", b"<office:document-content/>")
    with pytest.raises(XlsxLayoutError, match="OpenDocument"):
        parse_xlsx_bytes(ods_buf.getvalue())

    plain_zip = io.BytesIO()
    with zipfile.ZipFile(plain_zip, "w") as zf:
        zf.writestr("hello.txt", b"world")
    with pytest.raises(XlsxLayoutError, match="missing required OOXML"):
        parse_xlsx_bytes(plain_zip.getvalue())


def test_rejects_missing_cell_r_attribute() -> None:
    ss = _base_shared_strings() + ["м. Старокостянтинів", "вул. Миру", "1", "1.1. підчерга"]
    rows = _header_rows() + [
        (
            4,
            [
                SyntheticCell("A4", "s", "5"),
                SyntheticCell("", "s", "6"),
                SyntheticCell("C4", "s", "7"),
                SyntheticCell("D4", "s", "8"),
            ],
        )
    ]
    payload = _build_synthetic_xlsx(rows, shared_strings=ss)
    with pytest.raises(XlsxLayoutError, match="sparse coordinate 'r'"):
        parse_xlsx_bytes(payload)


def test_rejects_bad_header_or_invalid_subqueue() -> None:
    bad_headers = _build_synthetic_xlsx(
        [
            (
                1,
                [
                    SyntheticCell("A1", "inlineStr", "ColA"),
                    SyntheticCell("B1", "inlineStr", "ColB"),
                    SyntheticCell("C1", "inlineStr", "ColC"),
                    SyntheticCell("D1", "inlineStr", "ColD"),
                ],
            ),
            (
                2,
                [
                    SyntheticCell("A2", "inlineStr", "a"),
                    SyntheticCell("B2", "inlineStr", "b"),
                    SyntheticCell("C2", "inlineStr", "1"),
                    SyntheticCell("D2", "inlineStr", "1.1. підчерга"),
                ],
            ),
        ],
        include_shared_strings=False,
    )
    with pytest.raises(XlsxLayoutError, match="header row"):
        parse_xlsx_bytes(bad_headers)

    ss = _base_shared_strings() + ["м. Старокостянтинів", "вул. Миру", "1", "7.1. підчерга"]
    bad_subq = _build_synthetic_xlsx(
        _header_rows()
        + [
            (
                4,
                [
                    SyntheticCell("A4", "s", "5"),
                    SyntheticCell("B4", "s", "6"),
                    SyntheticCell("C4", "s", "7"),
                    SyntheticCell("D4", "s", "8"),
                ],
            )
        ],
        shared_strings=ss,
    )
    with pytest.raises(XlsxLayoutError, match="Invalid subqueue"):
        parse_xlsx_bytes(bad_subq)


def test_header_without_data_rows_raises_empty_error() -> None:
    empty_data = _build_synthetic_xlsx(_header_rows(), shared_strings=_base_shared_strings())
    with pytest.raises(XlsxEmptyError):
        parse_xlsx_bytes(empty_data)


def test_security_limits_zip_bomb_entry_count_and_xxe() -> None:
    # 1. Compressed size limit
    small_payload = _build_synthetic_xlsx(_header_rows(), shared_strings=_base_shared_strings())
    with pytest.raises(XlsxSecurityError, match="Compressed XLSX size"):
        parse_xlsx_bytes(small_payload, max_compressed_bytes=100)

    # 2. Highly compressible XML bomb exceeding max_uncompressed_bytes
    big_strings = _base_shared_strings() + ["X" * 2000 for _ in range(30)]
    bomb_payload = _build_synthetic_xlsx(
        _header_rows()
        + [
            (
                4,
                [
                    SyntheticCell("A4", "inlineStr", "м. Старокостянтинів"),
                    SyntheticCell("B4", "inlineStr", "вул. Миру"),
                    SyntheticCell("C4", "inlineStr", "1"),
                    SyntheticCell("D4", "inlineStr", "1.1. підчерга"),
                ],
            )
        ],
        shared_strings=big_strings,
    )
    with pytest.raises(XlsxSecurityError, match="Uncompressed|exceeds remaining budget"):
        parse_xlsx_bytes(bomb_payload, max_uncompressed_bytes=8192)

    # 3. Excessive ZIP entry count
    many_entries: dict[str, Any] = {f"xl/media/pad_{i}.txt": b"0" for i in range(25)}
    with pytest.raises(XlsxSecurityError, match="entry count"):
        parse_xlsx_bytes(
            _build_synthetic_xlsx(
                _header_rows(), shared_strings=_base_shared_strings(), extra_entries=many_entries
            ),
            max_zip_entries=10,
        )

    # 4. XXE DOCTYPE / ENTITY injection inside XML member
    xxe_payload = _build_synthetic_xlsx(
        _header_rows(),
        shared_strings=_base_shared_strings(),
        workbook_xml_override=(
            b'<?xml version="1.0"?>'
            b'<!DOCTYPE foo [<!ENTITY xxe SYSTEM "file:///etc/passwd">]>'
            b"<workbook/>"
        ),
    )
    with pytest.raises(XlsxSecurityError, match="DOCTYPE/ENTITY"):
        parse_xlsx_bytes(xxe_payload)

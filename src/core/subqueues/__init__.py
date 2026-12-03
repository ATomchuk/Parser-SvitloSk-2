"""Subqueues domain modules for parsing and maintaining address-to-subqueue mappings."""

from src.core.subqueues.engine import (
    StreetIdCollisionError,
    SubqueuesBuildResult,
    bootstrap_state_from_registry,
    build_subqueues_sync,
    derive_street_id,
)
from src.core.subqueues.fetch import (
    SubqueuesFetchResult,
    discover_xlsx_url,
    encode_xlsx_url,
    extract_reference_version,
    fetch_subqueues_xlsx,
)
from src.core.subqueues.overlay import SettlementOverlayEntry, SubqueuesOverlay
from src.core.subqueues.serialize import SubqueuesWriteResult, write_subqueues_outputs
from src.core.subqueues.xlsx import (
    DEFAULT_MAX_COMPRESSED_BYTES,
    DEFAULT_MAX_UNCOMPRESSED_BYTES,
    DEFAULT_MAX_ZIP_ENTRIES,
    XlsxDocument,
    XlsxEmptyError,
    XlsxError,
    XlsxLayoutError,
    XlsxRow,
    XlsxSecurityError,
    parse_xlsx_bytes,
    parse_xlsx_file,
)

__all__ = [
    "DEFAULT_MAX_COMPRESSED_BYTES",
    "DEFAULT_MAX_UNCOMPRESSED_BYTES",
    "DEFAULT_MAX_ZIP_ENTRIES",
    "SettlementOverlayEntry",
    "StreetIdCollisionError",
    "SubqueuesBuildResult",
    "SubqueuesFetchResult",
    "SubqueuesOverlay",
    "SubqueuesWriteResult",
    "XlsxDocument",
    "XlsxEmptyError",
    "XlsxError",
    "XlsxLayoutError",
    "XlsxRow",
    "XlsxSecurityError",
    "bootstrap_state_from_registry",
    "build_subqueues_sync",
    "derive_street_id",
    "discover_xlsx_url",
    "encode_xlsx_url",
    "extract_reference_version",
    "fetch_subqueues_xlsx",
    "parse_xlsx_bytes",
    "parse_xlsx_file",
    "write_subqueues_outputs",
]

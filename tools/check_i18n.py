"""Structural checks for the bilingual documentation layer (uk source, en derived)."""

from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
CFG_PATH = ROOT / "po4a.cfg"
EN_DIR = ROOT / "docs" / "en"
MARKER = "informative translation"
PREVAILS = "Ukrainian version prevails"


def _pairs() -> list[tuple[Path, Path]]:
    """Return (uk_source, en_target) pairs declared in po4a.cfg."""
    pairs: list[tuple[Path, Path]] = []
    for raw_line in CFG_PATH.read_text(encoding="utf-8").splitlines():
        line = raw_line.strip()
        if not line.startswith("[type:"):
            continue
        parts = line.split()
        if len(parts) < 4:
            continue
        source = parts[2]
        target = parts[3]
        if not target.startswith("$lang:"):
            continue
        pairs.append((ROOT / source, ROOT / target.removeprefix("$lang:")))
    return pairs


def _check_target(source: Path, target: Path) -> list[str]:
    errors: list[str] = []
    if not source.is_file():
        errors.append(f"missing Ukrainian source: {source.relative_to(ROOT)}")
    if not target.is_file():
        errors.append(f"missing English translation: {target.relative_to(ROOT)}")
        return errors

    text = target.read_text(encoding="utf-8")
    head = "\n".join(text.splitlines()[:10])
    if MARKER not in head.lower():
        errors.append(f"{target.relative_to(ROOT)}: missing '{MARKER}' header marker")
    if PREVAILS not in head:
        errors.append(f"{target.relative_to(ROOT)}: missing '{PREVAILS}' note")
    if f"../{source.name}" not in head:
        errors.append(f"{target.relative_to(ROOT)}: header does not link the Ukrainian source")
    for placeholder in ("TODO", "FIXME", "msgstr"):
        if placeholder in text:
            errors.append(f"{target.relative_to(ROOT)}: unresolved placeholder {placeholder!r}")
    return errors


def main() -> int:
    if not CFG_PATH.is_file():
        print(f"ERROR: missing {CFG_PATH.relative_to(ROOT)}", file=sys.stderr)
        return 1

    pairs = _pairs()
    if not pairs:
        print("ERROR: po4a.cfg declares no documentation pairs", file=sys.stderr)
        return 1

    errors: list[str] = []
    for source, target in pairs:
        errors.extend(_check_target(source, target))

    declared_targets = {target.name for _, target in pairs}
    if EN_DIR.is_dir():
        for en_file in sorted(EN_DIR.glob("*.md")):
            if en_file.name != "README.md" and en_file.name not in declared_targets:
                errors.append(f"{en_file.relative_to(ROOT)}: not declared in po4a.cfg")

    if errors:
        for error in errors:
            print(f"ERROR: {error}", file=sys.stderr)
        return 1

    print(
        f"OK: i18n structure passed ({len(pairs)} translated document(s); "
        "uk authoritative, en informative)"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

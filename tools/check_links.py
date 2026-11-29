"""Check relative Markdown links across the repository."""

from __future__ import annotations

import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SKIP_DIRS = {".venv", ".git", "__pycache__", ".pytest_cache", ".mypy_cache", ".ruff_cache"}
IGNORED_SCHEMES = (
    "http://",
    "https://",
    "mailto:",
    "#",
    "customization://",
    "conversation://",
    "file://",
)


def find_broken_links(root: Path = ROOT) -> list[tuple[Path, str]]:
    broken: list[tuple[Path, str]] = []
    md_files = sorted(
        p for p in root.rglob("*.md") if not any(part in SKIP_DIRS for part in p.parts)
    )
    for md_path in md_files:
        raw = md_path.read_text(encoding="utf-8")
        stripped = re.sub(r"```.*?```", "", raw, flags=re.DOTALL)
        for match in re.finditer(r"\[[^\]]+\]\(([^)]+)\)", stripped):
            target = match.group(1).strip()
            if target.startswith(IGNORED_SCHEMES):
                continue
            rel = target.split("#", 1)[0]
            if not rel:
                continue
            resolved = (md_path.parent / rel).resolve()
            if not resolved.exists():
                broken.append((md_path.relative_to(root), target))
    return broken


def main() -> int:
    md_count = len(
        [p for p in ROOT.rglob("*.md") if not any(part in SKIP_DIRS for part in p.parts)]
    )
    broken = find_broken_links(ROOT)
    if broken:
        for path, target in broken:
            print(f"ERROR: Broken link in {path}: {target}", file=sys.stderr)
        return 1
    print(f"OK: checked {md_count} Markdown files, 0 broken relative links")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

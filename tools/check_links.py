"""Check relative Markdown links across the repository."""

from __future__ import annotations

import re
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SKIP_DIRS = {
    ".venv",
    ".git",
    "__pycache__",
    ".pytest_cache",
    ".mypy_cache",
    ".ruff_cache",
    "local-inspector",
    "tmp",
}
IGNORED_SCHEMES = (
    "http://",
    "https://",
    "mailto:",
    "#",
    "customization://",
    "conversation://",
    "file://",
)


def _git_ignored_paths(root: Path, rel_paths: set[str]) -> set[str]:
    if not rel_paths or not (root / ".git").exists():
        return set()
    try:
        proc = subprocess.run(
            ["git", "-C", str(root), "check-ignore", "--stdin"],
            input="\n".join(sorted(rel_paths)) + "\n",
            capture_output=True,
            text=True,
            encoding="utf-8",
            check=False,
        )
    except OSError:
        return set()
    if proc.returncode not in (0, 1):
        return set()
    return {line.strip() for line in proc.stdout.splitlines() if line.strip()}


def _iter_scannable_md_files(root: Path) -> list[Path]:
    raw_files = sorted(
        p for p in root.rglob("*.md") if not any(part in SKIP_DIRS for part in p.parts)
    )
    rel_map = {p.relative_to(root).as_posix(): p for p in raw_files}
    ignored = _git_ignored_paths(root, set(rel_map))
    return [path for rel, path in rel_map.items() if rel not in ignored]


def find_broken_links(root: Path = ROOT) -> list[tuple[Path, str]]:
    broken: list[tuple[Path, str]] = []
    root_resolved = root.resolve()
    md_files = _iter_scannable_md_files(root)

    candidate_links: list[tuple[Path, str, Path, str | None]] = []
    target_rels: set[str] = set()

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
            try:
                rel_to_root = resolved.relative_to(root_resolved).as_posix()
            except ValueError:
                rel_to_root = None
            if rel_to_root is not None:
                target_rels.add(rel_to_root)
            candidate_links.append((md_path, target, resolved, rel_to_root))

    ignored_targets = _git_ignored_paths(root, target_rels)
    for md_path, target, resolved, rel_to_root in candidate_links:
        if rel_to_root is None or not resolved.exists() or rel_to_root in ignored_targets:
            broken.append((md_path.relative_to(root), target))

    return broken


def main() -> int:
    md_files = _iter_scannable_md_files(ROOT)
    broken = find_broken_links(ROOT)
    if broken:
        for path, target in broken:
            print(f"ERROR: Broken or gitignored link in {path}: {target}", file=sys.stderr)
        return 1
    print(f"OK: checked {len(md_files)} Markdown files, 0 broken relative links")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

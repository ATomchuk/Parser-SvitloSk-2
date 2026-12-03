"""Render docs/14-terminology.md deterministically from terminology/terms.yaml."""

from __future__ import annotations

import argparse
import difflib
import sys
from pathlib import Path
from typing import Any

import yaml

ROOT = Path(__file__).resolve().parent.parent
TERMS_PATH = ROOT / "terminology" / "terms.yaml"
OUT_PATH = ROOT / "docs" / "14-terminology.md"


def _fmt_aliases(term: dict[str, Any]) -> str:
    aliases = term.get("aliases_uk") or []
    if not aliases:
        return "—"
    return ", ".join(f"*{a}*" for a in aliases)


def _id_cell(term: dict[str, Any]) -> str:
    cell = f"`{term['id']}`"
    if term.get("status") == "proposed":
        cell += " *(proposed)*"
    return cell


def render_markdown(registry: dict[str, Any]) -> str:
    terms: list[dict[str, Any]] = registry["terms"]
    updated_at = str(registry["updated_at"])

    processes = [t for t in terms if t["kind"] == "process"]
    domains = [t for t in terms if t["kind"] == "domain"]
    fields = [t for t in terms if t["kind"] == "field"]
    deprecated_fields = [t for t in fields if t.get("status") == "deprecated"]
    enums = [t for t in terms if t["kind"] == "enum_set"]
    datasets = [t for t in terms if t["kind"] == "dataset"]

    lines: list[str] = [
        "# 14. Термінологія та правила найменування",
        "",
        (f"> Актуально · Оновлено: {updated_at} · Джерело істини: `terminology/terms.yaml`"),
        "",
        "Цей довідник **сформований** з машинного реєстру `terminology/terms.yaml`.",
        "Його генерує `tools/term_render.py`.",
        "Він фіксує канонічні українські та англійські назви, визначення й аліаси.",
        (
            "Правила найменування — у "
            "[`terminology/naming-rules.md`](../terminology/naming-rules.md)."
        ),
        "",
        "**Ключове правило:** `id` — незмінний ASCII-ключ. "
        "Перекладається лише `uk`/`en`, ніколи `id`.",
        "",
        "Терміни зі статусом `proposed` — **заплановані** контракти (`docs/17`); "
        "вони не діють до створення відповідних схем і коду.",
        "",
        "---",
        "",
        "## 1. Навіщо це потрібно",
        "",
        "- Запобігає дрейфу назв між документацією, кодом, схемами та шляхами даних.",
        "- Дає стабільні ключі для майбутньої двомовної специфікації (uk/en).",
        "- Дозволяє автоматично перевіряти вживання термінів у CI (`tools/term_lint.py`).",
        "",
        "Поточні зафіксовані рішення:",
        "",
        "- зовнішній ID контуру — `kebab-case` (`gpv-today`), "
        "код — `snake_case` (`run_gpv_today`);",
        "- `event_uid` — незмінний первинний ID; `event_id` — поточний канонічний ID;",
        "- `street` у виході = `full_name` профілю (повна назва з типом);",
        "- `last_checked_at` — канонічне поле; `source_checked_at` — deprecated.",
        "",
        "---",
        "",
        "## 2. Процеси та контури",
        "",
        "| ID | Українською | English | Код | Дані |",
        "|---|---|---|---|---|",
    ]

    for proc in processes:
        code_ref = ", ".join(proc.get("code_refs") or []) or "—"
        data_ref = ", ".join(proc.get("data_paths") or []) or "—"
        code_cell = f"`{code_ref}`" if code_ref != "—" else "—"
        lines.append(
            f"| {_id_cell(proc)} | {proc['uk']} | {proc['en']} | {code_cell} | {data_ref} |"
        )

    lines.extend(
        [
            "",
            "---",
            "",
            "## 3. Доменні терміни",
            "",
            "| ID | Українською | English | Визначення | Аліаси |",
            "|---|---|---|---|---|",
        ]
    )

    for dom in domains:
        lines.append(
            f"| {_id_cell(dom)} | {dom['uk']} | {dom['en']} | "
            f"{dom['definition_uk']} | {_fmt_aliases(dom)} |"
        )

    lines.extend(
        [
            "",
            "---",
            "",
            "## 4. Поля даних",
            "",
            "| ID | Українською | English | Визначення |",
            "|---|---|---|---|",
        ]
    )

    for fld in fields:
        lines.append(f"| {_id_cell(fld)} | {fld['uk']} | {fld['en']} | {fld['definition_uk']} |")

    if deprecated_fields:
        lines.extend(
            [
                "",
                "### 4.1. Застарілі позначення",
                "",
                "| ID | Українською | Заміна | Примітка |",
                "|---|---|---|---|",
            ]
        )
        for dep in deprecated_fields:
            rep = dep.get("replaced_by") or "—"
            note = dep.get("notes") or "—"
            lines.append(f"| `{dep['id']}` | {dep['uk']} | `{rep}` | {note} |")

    lines.extend(
        [
            "",
            "---",
            "",
            "## 5. Enum-набори",
            "",
            (
                "Значення enum **не перекладаються** в даних; українська колонка — "
                "лише для відображення."
            ),
        ]
    )

    for enum_item in enums:
        lines.extend(
            [
                "",
                f"### {_id_cell(enum_item)} — {enum_item['uk']} / {enum_item['en']}",
                "",
                str(enum_item["definition_uk"]),
                "",
                "| Значення | Українською | English |",
                "|---|---|---|",
            ]
        )
        for val in enum_item["values"]:
            lines.append(f"| `{val['value']}` | {val['uk']} | {val['en']} |")

    lines.extend(
        [
            "",
            "---",
            "",
            "## 6. Набори даних",
            "",
            "| ID | Українською | English | Шляхи |",
            "|---|---|---|---|",
        ]
    )

    for ds in datasets:
        paths = ", ".join(ds.get("data_paths") or []) or "—"
        lines.append(f"| {_id_cell(ds)} | {ds['uk']} | {ds['en']} | {paths} |")

    lines.extend(
        [
            "",
            "---",
            "",
            "## 7. Як змінити термінологію",
            "",
            "1. Змінити `terminology/terms.yaml` (єдине джерело істини).",
            "2. Оновити цей файл генератором (`python tools/term_render.py --write`).",
            "3. Оновити документи, схеми й код, які використовують термін.",
            "4. Для застарілого терміна — `status: deprecated` + `replaced_by`, а не видалення.",
            "5. Прогнати `python tools/term_lint.py`.",
            "",
            "---",
            "",
            "## 8. Підготовка до двомовної специфікації",
            "",
            "Зараз документи ведуться українською. "
            "Реєстр уже містить англійські назви й визначення,",
            "тому в майбутньому переклад не потребуватиме перейменувань у коді чи даних.",
            "",
            "Рекомендований конвеєр (окремий етап, не зараз):",
            "",
            "```text",
            "docs/*.md  →  po4a/gettext (.pot)  →  uk.po / en.po  →  docs/uk/*.md, docs/en/*.md",
            "```",
            "",
            "Не перекладаються: `id`, enum-значення, ключі JSON, шляхи, назви процесів.",
            "",
        ]
    )

    return "\n".join(lines)


def main() -> int:
    parser = argparse.ArgumentParser(description="Render or check docs/14-terminology.md")
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--write", action="store_true", help="Write docs/14-terminology.md")
    mode.add_argument(
        "--check", action="store_true", help="Verify docs/14-terminology.md is up to date"
    )
    args = parser.parse_args()

    registry = yaml.safe_load(TERMS_PATH.read_text(encoding="utf-8"))
    rendered = render_markdown(registry)

    if args.write:
        OUT_PATH.write_text(rendered, encoding="utf-8", newline="\n")
        print(f"OK: rendered {OUT_PATH.relative_to(ROOT)}")
        return 0

    existing = OUT_PATH.read_text(encoding="utf-8")
    if existing == rendered:
        print(f"OK: {OUT_PATH.relative_to(ROOT)} is up to date")
        return 0

    diff = "".join(
        difflib.unified_diff(
            existing.splitlines(keepends=True),
            rendered.splitlines(keepends=True),
            fromfile=str(OUT_PATH.relative_to(ROOT)),
            tofile="rendered",
        )
    )
    print(
        "ERROR: docs/14-terminology.md is out of sync with terminology/terms.yaml:", file=sys.stderr
    )
    print(diff, file=sys.stderr)
    return 1


if __name__ == "__main__":
    raise SystemExit(main())

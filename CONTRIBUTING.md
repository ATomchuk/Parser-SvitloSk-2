# Внесок у проєкт (Contributing)

Дякуємо за інтерес до **Parser-SvitloSk 2**! Перед початком роботи ознайомтеся з межами проєкту в [`docs/01-charter-and-scope.md`](docs/01-charter-and-scope.md), правилами безпеки в [`SECURITY.md`](SECURITY.md) і контрактами в [`schemas/`](schemas/README.md).

## Середовище розробки

- Python **3.12** (`requires-python = ">=3.12,<3.13"`), керування через **`uv`**.
- Бойові залежності мінімальні: `requests`, `lxml`, `PyYAML`, `tzdata`. Браузерна автоматизація та виклики LLM у бойовому рантаймі заборонені.
- Усі файли зберігаються в **UTF-8** із кінцями рядків **LF (`\n`)**.

```bash
uv sync --extra dev
```

На Windows запускайте інструменти через `.venv\Scripts\python.exe` (або `.venv\Scripts\pytest.exe`, `.venv\Scripts\ruff.exe`, `.venv\Scripts\mypy.exe`).

## Нормативні контракти та архітектура

1. Схеми [`schemas/`](schemas/README.md) (JSON Schema Draft 2020-12) мають найвищий пріоритет.
2. Термінологія, enum-и й ідентифікатори процесів зафіксовані в [`terminology/terms.yaml`](terminology/terms.yaml) і [`terminology/naming-rules.md`](terminology/naming-rules.md).
3. Чисте ядро `src/core/` не викликає напряму `datetime.now()`, `sys.argv` чи мережеві клієнти — час (`Europe/Kyiv`) і HTTP-транспорт інжектуються.
4. Ротацією зрізів керує виключно `run_daily_rollover`; інші runner-и викликають `ensure_rollover()` на старті.
5. Збій джерела (`http_error`, `blocked`, `layout_changed`) ніколи не перезаписує валідні JSON-зрізи — оновлюється лише статус контуру.
6. Заборонено обходити CAPTCHA або WAF; HTTP-запити до першоджерела виконуються з ідентифікаційним `User-Agent`, паузами пагінації (`300–1000` мс) і повагою до `Retry-After`.

## Обов'язкові перевірки перед Pull Request

```bash
ruff check src tools tests
ruff format --check src tools tests
mypy src tools
python tools/validate_schemas.py
python tools/term_lint.py
python tools/term_render.py --check
python tools/check_links.py
pytest -v --cov=src
```

Усі перевірки мають завершуватися з кодом `0`, без порушень схем, термінології та битих посилань.

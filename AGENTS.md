# Parser-SvitloSk 2 — Правила та інваріанти для агентів

## Середовище та інструменти
- Версія Python: **3.12** (`requires-python = ">=3.12,<3.13"`), керування через **`uv`**.
- На Windows виконувати Python, pytest, ruff та mypy через `.venv\Scripts\python.exe` (ніколи системний Python 3.14).
- Усі файли читати й записувати строго з `encoding="utf-8"` та кінцями рядків LF (`\n`).
- Залежності бойового рантайму мінімальні: `requests`, `lxml`, `PyYAML`, `tzdata`. Браузери (Playwright/Selenium) та виклики LLM у бойовому рантаймі заборонені.

## Нормативні джерела істини
1. Контракти даних: [`schemas/*.schema.json`](schemas/README.md) (JSON Schema Draft 2020-12) мають найвищий пріоритет при розбіжностях.
2. Термінологія, enum-и, ідентифікатори процесів і полів: [`terminology/terms.yaml`](terminology/terms.yaml) + [`terminology/naming-rules.md`](terminology/naming-rules.md).
3. Межі проєкту й архітектурні рішення: [`docs/01-charter-and-scope.md`](docs/01-charter-and-scope.md) та [`docs/adr/0001-architecture-and-owner-decisions.md`](docs/adr/0001-architecture-and-owner-decisions.md).
4. Будь-яка зміна схеми або enum-а вимагає синхронного оновлення `terminology/terms.yaml`, `docs/07-data-contracts.md` та `docs/14-terminology.md`.

## Архітектурні інваріанти коду
- **Чисте ядро (`src/core/`):** жодних `datetime.now()`, `sys.argv` чи прямих мережевих викликів усередині доменної логіки — час (`Europe/Kyiv`) і HTTP-транспорт інжектуються.
- **Збій сайту ≠ «відключень немає»:** стани `http_error`, `blocked`, `layout_changed` ніколи не очищують і не перезаписують валідні JSON-зрізи вітрини; змінюється лише статус відповідного контуру (`data/status/<contour>.json`).
- **Атомарний запис і канонічний SHA-256:** запис через тимчасовий файл + `os.replace`; `sha256` у `manifest.json` обчислюється від канонічного JSON (`sort_keys=True`, `separators=(",", ":")`, `ensure_ascii=False`, без кінцевого `\n`).
- **Єдиний власник ротації:** лише `run_daily_rollover` зсуває зрізи (`tomorrow → today`, `upcoming → tomorrow` за фільтром `D+1`) та архівує `D-1`; інші runner-и лише викликають `ensure_rollover()` на старті.
- **Гілки Git:** код, документація й тести живуть у `main`; автоматичні дані, статуси та архіви публікуються ботом у гілку `data` (`concurrency.group: data-branch`). `operational/runs/*.jsonl` — артефакти GitHub Actions.

## Етика та безпека
- Ніколи не обходити, не зламувати й не розв'язувати CAPTCHA, Cloudflare Turnstile або WAF-блокування. При виявленні блокування фіксувати `source_state = "blocked"` і переходити на узгоджений fallback.
- Запити до `hoe.com.ua` виконуються ввічливо: ідентифікаційний `User-Agent`, паузи між сторінками пагінації (`300–1000 мс`), `max_pages` запобіжник, повага до `Retry-After`.
- У `community-profile.json` зберігаються лише текстові назви, ID КАТОТТГ і прапорці верифікації — координати та полігони OSM не комітяться.

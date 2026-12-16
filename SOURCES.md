# Джерела даних профілю громади (`SOURCES.md`)

> Оновлено: 2026-12-16 · Профіль: `UA68040390000011141` (67 н.п.)

Відповідно до принципу **«Важка кузня → Легкий кристал»** ([`docs/03`](docs/03-community-profile.md) §4.1) та **ADR-008**:
- багатомегабайтні сирі дампи та геометрія OSM використовуються лише офлайн у `tools/profile_builder/`;
- у `data/reference/community-profile.json` зберігаються лише текстові назви, коди КАТОТТГ і статус верифікації;
- жодні координати чи полігони в репозиторій не комітяться.

| Джерело | URL | Дата | SHA-256 | Ліцензія | Обсяг |
|---|---|---|---|---|---|
| КАТОТТГ (JSON-конвертація) | `https://raw.githubusercontent.com/kaminarifox/katottg-json/main/katottg.json` | 2026-11-29 | `1685fae83a876e011da6d80c9fb0f7b029e8ddd52754148fa45a586bf29741a7` | Відкриті дані України (Мінрозвитку / GitHub mirror) | 67 |
| OpenStreetMap Nominatim (полігон громади та адмінцентру) | `https://nominatim.openstreetmap.org/search` | 2026-11-29 | `b2c3a213a65e723839637ef5980b1431978a3a576d10a2c388d556a79d161384` | ODbL 1.0 (© OpenStreetMap contributors; геометрія не зберігається) | 3 межові об'єкти |
| АТ «Хмельницькобленерго» (довідник вулиць /settlements і /streets) | `https://hoe.com.ua/shutdown/queue` | 2026-11-29 | `c2b293f023adc5cb726ed95d1fb6812ff2bc77a145ea2cadaf4d00f199178b10` | Публічні дані АТ «Хмельницькобленерго» | 67/67 н.п., 918 вулиць |
| АТ «Хмельницькобленерго» (XLSX «Черги на відключення», Старокостянтинівський РЕМ №12) | `https://hoe.com.ua/Content/Uploads/GPV6/xls/…` (посилання на `/page/pogodinni-vidkljuchennja`) | 2026-11-23 (версія файла) | `3e1098b3f7907c809bb1f11bdd5371b09aae4620f8228e900dfb6e4b7e835abf` | Публічні дані; атрибуція, метадані `docProps` не публікуються | 3 607 рядків, 67/67 н.п. |
| Кадастрова карта `kadastrovakarta.com.ua` (звірка `street_verifier`) | `https://kadastrovakarta.com.ua/.../starokostyantynivska/<slug>` | 2026-12-16 | офлайн-кеш (`tmp/street_verify/cache/`, не комітиться) | Публічні дані (КАТОТТГ + OSM); без геометрії та HTML-зліпків | 67/67 н.п. (текстові назви) |
| Довідник поштових індексів `postcode.in.ua` (звірка `street_verifier`) | `https://postcode.in.ua/ua/codes/city/<code>` | 2026-12-16 | офлайн-кеш (`tmp/street_verify/cache/`, не комітиться) | Публічні дані (`Старокостянтинівська ТГ`); без HTML-зліпків | 67/67 н.п. (текстові назви) |

> **XLSX-джерело:** сирий файл ніколи не комітиться (містить `cp:lastModifiedBy` у `docProps`); локальна перевірка — `tmp/subqueues_audit/` (ігнорується). Публікуються лише адресні токени ([ADR-009](docs/adr/0001-architecture-and-owner-decisions.md), [docs/11](docs/11-security-licensing-ethics.md) §1.3).

> Примітка: масовий збір вулиць через Overpass API можна запускати опційно прапорцем `--with-overpass`, а офіційний словник НАІС (Реєстр №26 `26-EX_XML_ATU.xml`) — підключати додатково при локальному оновленні довідника.

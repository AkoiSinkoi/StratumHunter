# Stratum Hunter — архитектура, алгоритмы и карта проверки

**Версия:** desktop 0.1.0, server 0.2.0
**Состояние:** срез кода после этапа 7 (ветка `TheFirstProjED_NC`), Qt — единственная оболочка, Tk удалён. `pytest` — 919 тестов, Qt self-test — 21/21. `mypy` в текущем окружении не установлен; счётчик файлов под mypy здесь не приводится.
**Назначение документа:** дать внешней модели (или человеку) достаточно точное описание системы, чтобы найти логические разрывы, проверить математику и предложить другие алгоритмы. Это не пользовательская инструкция; она лежит рядом с `desktop/README.md` и `README.md`.

> Все числа в приложении — гипотезы с вероятностной шкалой, а не гарантия находки. Ни один модуль не читает память игры, не внедряется в процесс и не изменяет клиент: только журналы, публичные API и наложение поверх окна.

---

## 1. Задача и границы

Найти в галактике Elite Dangerous планеты, на которых встречается **Stratum Tectonicas** (биологический вид, требующий посадки и сканирования), и построить удобный маршрут для проверки гипотез.

Система отвечает на два вопроса:

1. **Куда лететь:** какие десять систем вокруг старта стоит посетить и в каком порядке (облёт). Доменный коридор `start → end` остаётся запасным путём для источников без радиального поиска.
2. **Что проверять в системе:** какие планеты вероятнее всего несут стратум, в каком порядке их смотреть?

Ограничения по замыслу:

* **стартовая** система обязана быть дальше 3000 св. лет от Sol; найденные системы ближе этого радиуса тоже отбрасываются (правило продукта, `bubble_warning` и `min_sol_distance`);
* используются только публичные данные (Spansh API, локальный дамп Spansh, журналы игры, Inara на сервере);
* в desktop нет PostgreSQL: либо Spansh API, либо локальный SQLite, собранный из дампа;
* проценты не калиброваны, пока модель не обучена; приор честно подписан как приор.

---

## 2. Карта репозитория и компонентов

```text
StratumHunter/                  корень репозитория
├── server/                     FastAPI, PostgreSQL, pre-training, Inara push
│   ├── app/
│   │   ├── api/routes/         galaxy.py, routing.py, auth.py, push.py
│   │   ├── db/                 repository.py, spansh_repository.py,
│   │   │                       schema.sql, loaders/spansh.py
│   │   ├── models/             Pydantic request/response
│   │   ├── pretraining/        propose.py, cli.py, store.py, journal.py,
│   │   │                       rules.py, report.py, models.py
│   │   ├── services/           spansh.py, spansh_galaxy.py, inara.py, security.py
│   │   └── config.py, main.py
│   ├── scripts/phase0_gate.py  приёмочный замер latency + кандидатов
│   └── tests/
├── desktop/                    standalone Windows EXE (PySide6 + PyInstaller)
│   ├── stratum_desktop/        домен без UI
│   │   ├── planner.py          маршрут, коридор, кандидаты, топ-10
│   │   ├── model.py            признаки, приор, IRLS, CV, отчёт
│   │   ├── filter.py           статический предикат (гейт) и tier
│   │   ├── galaxy.py           ApiGalaxy / SqliteGalaxy + дисковый кеш
│   │   ├── importer.py         Spansh dump → SQLite
│   │   ├── learning.py         наблюдения → метки, слияние отчётов
│   │   ├── state.py            AppPaths, ModelStore, refit
│   │   ├── settings.py         Settings.coerce, SettingsStore
│   │   ├── theme.py            палитры dark/light + контраст
│   │   ├── bubble.py           правило 3000 св. лет от Солнца
│   │   ├── fake_galaxy.py      детерминированная галактика для self-test
│   │   ├── ships.py            реестр кораблей без Tk
│   │   └── data/               seed_positives.jsonl (204 находки)
│   ├── stratum_qt/             Qt-оболочка
│   │   ├── __main__.py         CLI, --selftest, --version, error.log
│   │   ├── window.py           окно, рейл, верхняя панель, семь страниц
│   │   ├── runtime.py          StratumRuntime: Spansh, журнал, модель, хранилища
│   │   ├── route_page.py       маршрут, результаты, топ-10, CSV
│   │   ├── neutron_page.py     нейтронный маршрут
│   │   ├── terraform_page.py   поиск терраформируемых тел
│   │   ├── colonization_page.py колонии и станции якоря
│   │   ├── stats_page.py       сессия по `stats.json`
│   │   ├── training_page.py    отчёт по модели, публикация, противоречия
│   │   ├── settings_page.py    источник, диапазоны, тема, журнал, сервисы
│   │   ├── body_card.py        немодальная карточка тела
│   │   ├── services_dialog.py  немодальное окно доступности сервисов
│   │   ├── selftest.py         21 проверка, встроенная в EXE
│   │   └── theme.py            QSS и палитра
│   ├── tests/                  919 pytest
│   ├── tools/make_seed.py      сборка seed из датасета находок
│   ├── build_exe.ps1           pytest + PyInstaller + self-test EXE
│   └── README.md
├── client/, shared/            заготовки следующих фаз
└── docs/
    ├── deploy.md               PostgreSQL, миграции, uvicorn
    ├── phase0.md               критерии приёмки, живая проверка Spansh
    ├── pretraining.md          петля propose → fly → ingest → fit
    ├── pretraining_batch_01.md готовый вылет: 10 систем, 19 планет
    └── architecture.md         этот документ
```

### 2.1 Компоненты desktop

| Модуль | Ответственность | Не делает |
|---|---|---|
| `stratum_qt/window.py` | окно, рейл, верхняя панель, семь страниц, пересборка оболочки при смене темы | не считает маршрут и не хранит веса |
| `stratum_qt/runtime.py` | единый `StratumRuntime`: Spansh/журнал/настройки/модель, фоновые задачи, сигналы в UI | не рисует виджеты |
| `stratum_qt/*_page.py` | страницы и их локальное состояние | не пишут файлы напрямую |
| `stratum_qt/body_card.py`, `services_dialog.py` | немодальные карточка тела и окно сервисов | не меняют маршрут и настройки |
| `stratum_qt/theme.py` | QSS, палитра, применение темы | не хранит настройки |
| `stratum_qt/selftest.py` | 21 проверка на fake-галактике, без сети и без записи в профиль | не заменяет pytest |
| `filter.py` | статический гейт кандидата и `tier` | не оценивает вероятность |
| `galaxy.py` | `find_system`, `systems_within`, `bodies`; `search_bodies` только у Spansh API; кеш ответов на диск | не фильтрует биологию |
| `planner.py` | облёт `plan_system_tour`, жадный коридор, сбор кандидатов, `jumps`, топ-10 | не обучает модель |
| `model.py` | 17 признаков, `PriorScorer`, `LogisticScorer`, IRLS + ridge, grouped CV, AUC/Brier, текстовый отчёт | не решает, куда лететь |
| `learning.py` | превращение отчётов «найдено N» в метки, слияние по системе | не подбирает гиперпараметры |
| `state.py` | пути `%APPDATA%\StratumHunter`, загрузка/сохранение `model.json`, `refit` | не содержит UI |
| `settings.py` | `Settings` + устойчивый `coerce` каждого поля, атомарная запись | не валидирует данные галактики |
| `importer.py` | потоковый разбор `.json/.jsonl/.gz/.bz2` в SQLite | не качает дамп |
| `theme.py` | две палитры, `contrast_ratio`, `get_theme` | не хранит настройки |
| `bubble.py` | `MIN_TARGET_DISTANCE_FROM_SOL` и `bubble_warning` | не строит маршрут |
| `fake_galaxy.py` | детерминированная галактика для self-test и тестов | не ходит в сеть |

### 2.2 Компоненты server

| Модуль | Ответственность |
|---|---|
| `api/routes/galaxy.py` | `GET /systems`, `GET /systems/{id64}`, `GET /bodies`, `GET /candidates` (до 100 system_ids) |
| `api/routes/routing.py` | `POST /route`, `GET /route/{job_id}` — прокси Spansh Galaxy Plotter, не собственный планировщик |
| `api/routes/auth.py` | `POST /auth` — JWT по API-ключу |
| `api/routes/push.py` | `POST /push/inara` — пакетная отправка находок в Inara |
| `db/repository.py` | асинхронный psycopg-репозиторий к PostgreSQL |
| `db/spansh_repository.py` | тот же интерфейс `GalaxyRepository`, но данные on-demand из Spansh |
| `db/loaders/spansh.py` | потоковая загрузка дампа в `systems`/`bodies`/`neutron_graph` |
| `pretraining/propose.py` | поиск систем в оболочке вокруг Sol, компактный кластер, полётный лист |
| `pretraining/cli.py` | подкоманды `propose`, `ingest`, `ingest-journal`, `fit`, `stats` |
| `pretraining/journal.py` | разбор журналов Elite Dangerous в наблюдения |
| `pretraining/store.py` | JSONL-хранилище наблюдений pre-training |
| `pretraining/rules.py` | сетка порогов T/g/P, Wilson 95%, `Metrics`, `fit` |
| `scripts/phase0_gate.py` | acceptance: p95 latency и число кандидатов из `v_stratum_candidates` |

Переключение бэкенда: `STRATUM_GALAXY_BACKEND=postgres|spansh`. Desktop **не ходит** через сервер: он обращается к Spansh напрямую или к своему SQLite. Это сделано, чтобы EXE работал без развёрнутого сервера. Страницы с радиальным поиском (`search_bodies`) требуют Spansh API; SQLite остаётся снимком для импорта и доменных запросов.

```mermaid
flowchart LR
    subgraph Desktop["Desktop EXE (PySide6)"]
        UI["stratum_qt<br/>окно, страницы, runtime"]
        PL["planner.py"]
        MO["model.py"]
        FI["filter.py"]
        GA["galaxy.py"]
        LE["learning.py + state.py"]
        IM["importer.py"]
    end
    SP["Spansh API"]
    DUMP["Spansh dump<br/>json.gz"]
    DB[("SQLite<br/>spansh.db")]
    FILES[("Файлы профиля<br/>settings, observations, model, cache")]
    subgraph Server["Server (опционально)"]
        API["FastAPI"]
        PG[("PostgreSQL")]
        SPS["Spansh / Inara"]
    end
    UI --> PL
    PL --> GA
    PL --> MO
    PL --> FI
    MO --> FI
    UI --> LE
    UI --> IM
    IM --> DB
    GA --> SP
    GA --> DB
    GA --> FILES
    LE --> FILES
    API --> PG
    API --> SPS
```

### 2.3 UI-структура desktop

Семь страниц в левом рейле: **Маршрут**, **Нейтрон**, **Терраформ**, **Колонии**, **Статистика**, **Обучение**, **Настройки** (`IconRail.ENTRIES` в `chrome.py`). Страницы делят один `StratumRuntime`; ниже — подробности маршрута, остальные страницы используют те же карточки, таблицы и формы.

**Маршрут.** Поля: начальная система, дистанция прыжка (по умолчанию 20 св. лет). Кнопки «Рассчитать», «Отмена»; сортировка в шапке результатов (четыре режима: порядок облёта, сначала много планет, сначала близко к старту, сначала вероятные системы). Внутри — две таблицы и вкладка проверочной остановки.

| Таблица | Столбцы | Смысл |
|---|---|---|
| Системы | `№`, `Система`, `От старта`, `Прыжков`, `Планет`, `Лучшая планета`, `T`, `g`, `P`, `Атмосфера`, `До прибытия`, `Вероятность`, `Топ-10`, `Найдено` | `Вероятность` = `system_probability = 1 - Π(1-p_i)`, то есть «хотя бы одна находка в системе». `T/g/P/Атмосфера/До прибытия` относятся к **лучшей планете** системы, а не ко всей системе |
| Топ-10 планет | `№`, `Система`, `Планета`, `Вероятность`, `Класс`, `T`, `g`, `P`, `Атмосфера`, `До прибытия`, `Прыжков` | Глобальный топ-10 по вероятности тела; `Класс` = `высокий`/`обычный`, акцентирована колонка вероятности |

Столбец `Найдено` редактируемый: число найденных стратумов в системе, `0` — осмотрели и пусто, пусто — не проверяли. Введённые значения хранятся в `RoutePage._confirmations` по `id64` и переживают пересортировку, смену темы и восстановление состояния. Внизу — «Экспорт CSV», «Скопировать топ-10», «Карточка тела», «Проверить дообучение» и статусная строка с моделью (приор или обученная).

**Экспорт CSV** пишет **все** оценённые планеты маршрута, не только топ-10: разделитель `;`, кодировка UTF-8 с BOM, столбцы `Система`, `От старта`, `Прыжков`, `Планета`, `T`, `g`, `P`, `Атмосфера`, `Вероятность`, `Класс`, `До прибытия`, `Место в топ-10` (0 — не в топе). Строки отсортированы по вероятности тела.

**Остальные страницы.** «Нейтрон» — форма и таблица прыжков; «Терраформ» — поиск тел и выбор; «Колонии» — ветка, правила и станции якоря; «Статистика» — сессия из `stats.json`; «Обучение» — режим, готовность, отчёт, смещение, противоречия и публикация; «Настройки» — источник, поиск, диапазоны, тема, журнал и статусы сервисов.

Тема применяется через `stratum_qt/theme.py` и QSS; при смене `MainWindow._build_shell` пересобирает оболочку, сохраняя текущую страницу, введённые числа и уже посчитанные результаты.

---

## 3. Потоки выполнения

### 3.1 Расчёт маршрута-облёта

```mermaid
sequenceDiagram
    participant U as Пользователь
    participant A as MainWindow (UI thread)
    participant W as QThreadPool worker
    participant G as galaxy.py
    participant P as planner.py
    participant S as model.py
    U->>A: «Рассчитать»
    A->>A: runtime.settings + проверки
    A->>A: clear_results("Идёт расчёт...")
    A->>W: submit(runtime.start_route)
    W->>G: open_galaxy(...)
    W->>G: find_system(start)
    W->>W: bubble_warning(start)
    alt источник умеет search_bodies
        W->>P: plan_system_tour(g, start, jump, scorer, ...)
    else доменный коридор (fallback)
        W->>P: plan_route(g, start, settings.end_system, jump, corridor)
    end
    W->>P: top_planets(results, 10)
    W->>A: signals(plan, results, picks, note)
    A->>A: page slot on the UI thread
    A->>U: таблица систем + топ-10 + статус модели
```

Важные контракты потока:

* сеть и диск — только в worker; Qt-виджеты трогает только UI-поток;
* `runtime.busy` блокирует повторный расчёт, импорт, «Проверить дообучение» и сброс модели;
* UI не вводит конечную систему: облёт идёт вокруг старта; ветка `plan_route` остаётся доменной и требует `settings.end_system`;
* ошибка или отмена вызывают `clear_results`, поэтому старая таблица не выдаётся за новую (аудит 2.8);
* страница получает результат через сигнал runtime и обновляет таблицы в одном слоте; self-test и смена темы идут через тот же путь.

### 3.2 Обучение по журналу и планам

```mermaid
flowchart TD
    P["_poll_journal: новые строки журнала"] --> F["FeedbackStore.ingest: прилёты, ScanOrganic, DSS/SAASignalsFound"]
    F --> L["label_history + apply_labels: positive / negative / unknown / censored"]
    L --> S["FeedbackStore.save: feedback.jsonl, schema v2"]
    R["Маршрут показан"] --> N["snapshot_plans: замороженные extract_features и features_version"]
    N --> M["FeedbackStore.merge: plan_id по содержимому"]
    M --> S
    B["«Обучить модель»"] --> D["build_feedback_dataset + seed_training_rows"]
    D --> H["split_time_holdout: целые системы, 25% датированных строк"]
    H --> G{"Brier лучше > 1e-4,<br/>AUC не ниже -0.02,<br/>ECE не выше +0.03?"}
    G -- да --> O["ModelStore.publish: model.json + models/vNNNN.json"]
    G -- нет --> K["отказ с причиной, активная модель не меняется"]
    O --> RS["_rescore: пересчёт планет и топ-10"]
    K --> RP["_refresh_report"]
    RS --> RP
```

Ручные числа в колонке «Найдено» больше не метки: они пишутся в `observations.jsonl` только как статистика покрытия, а обучение идёт по размеченным визитам журнала и замороженным векторам плана. Поэтому пустая таблица не блокирует журнальное дообучение. Кнопка «Откатить модель» возвращает опубликованную версию из `models/` и пишет запись в `model-rollbacks.jsonl`; «Сбросить обучение» удаляет активный `model.json` и возвращает приор.

---

## 4. Данные

### 4.1 PostgreSQL (server, production)

Файл: `server/app/db/schema.sql`, одна транзакция, `schema_migrations(version)`.

| Таблица | Ключевые поля | Назначение |
|---|---|---|
| `systems` | PK `system_id64 BIGINT`; `name`, `x/y/z DOUBLE PRECISION`, `allegiance`, `government`, `primary_economy`, `secondary_economy`, `security`, `population`, `body_count`, `main_star_subtype`, `main_star_spectral_class`, `updated_at`, `ingested_at` | все системы с координатами |
| `bodies` | PK `body_id64`; FK `system_id64` (CASCADE); `body_id`, `name`, `type`, `sub_type`, `is_landable`, `gravity`, `surface_temperature`, `surface_pressure`, `atmosphere_type`, `distance_to_arrival`, `main_star`, `spectral_class`, `luminosity`, `solar_masses`, `solar_radius`, `earth_masses`, `radius`, `volcanism_type`, `terraforming_state`, `reserve_level`, `was_discovered`, `was_mapped`, `was_footfalled`, `footfall_source`, `updated_at`, `ingested_at`; UNIQUE `(system_id64, body_id)` | планеты; `was_footfalled` — признак «уже посещалась» |
| `neutron_graph` | PK `(from_system_id64, to_system_id64)`; `distance_ly`, `boost_type` (`neutron`/`white_dwarf`), `is_scoopable`, `created_at` | граф нейтронных бустов для будущего планировщика |
| `users` | PK `user_id UUID`; `username UNIQUE`, `password_hash`, `inara_api_key_encrypted BYTEA`, `inara_key_nonce BYTEA` | приватные данные; UUID генерирует приложение |
| `api_keys` | PK `key_id UUID`; FK `user_id` (CASCADE); `key_hash UNIQUE`, `scopes TEXT[]`, `revoked_at` | хеши API-ключей |
| `ingest_runs` | PK `run_id UUID`; `source_path`, `mode`, `status running/completed/failed`, `started_at`, `finished_at`, `records_read`, `systems_written`, `bodies_written`, `bodies_skipped`, `last_system_id64`, `error` | журнал загрузок дампа |

Индексы: `systems_name_idx(name)`, `systems_coords_idx(x,y,z)`, `bodies_system_idx(system_id64)`, `neutron_graph_to_idx(to_system_id64)`, `api_keys_user_idx(user_id)`, `ingest_runs_status_idx(status, started_at DESC)`.

Два **частичных** индекса повторяют предикат (и добавляют `type='Planet'`, `was_footfalled IS NOT TRUE`):

```sql
bodies_stratum_candidate_idx (system_id64)
  WHERE is_landable IS TRUE AND type = 'Planet'
    AND sub_type = 'High metal content world'
    AND atmosphere_type IN ('Thin Ammonia','Thin Carbon dioxide','Thin Sulphur dioxide')
    AND gravity BETWEEN 0.05 AND 0.61
    AND surface_temperature > 165 AND surface_temperature <= 240
    AND surface_pressure < 0.10
    AND was_footfalled IS NOT TRUE
```

`bodies_stratum_high_confidence_idx` — тот же предикат с `gravity BETWEEN 0.15 AND 0.45` и `surface_temperature <= 200`.

`v_stratum_candidates` — тот же WHERE, плюс `system_name`, координаты, `main_star_subtype`, `main_star_spectral_class` и вычисляемый `stratum_tier` (`high`, если `0.15 <= g <= 0.45 AND T <= 200`, иначе `standard`). **NULL `was_footfalled` включается**: сервер не может доказать, что планета не посещена. Вариант `high` в view **не** требует `P > 0`, тогда как desktop `tier` требует; расхождение — GAP-25.

### 4.2 SQLite (desktop, локальный дамп)

Файл: `desktop/stratum_desktop/importer.py`, `SCHEMA`:

```sql
CREATE TABLE systems (
    id64  INTEGER PRIMARY KEY,
    name  TEXT NOT NULL,
    x REAL NOT NULL, y REAL NOT NULL, z REAL NOT NULL
);
CREATE TABLE bodies (
    id64 INTEGER PRIMARY KEY,
    system_id64 INTEGER NOT NULL,
    name TEXT NOT NULL,
    subtype TEXT, atmosphere TEXT,
    gravity REAL, temperature REAL, pressure REAL,
    is_landable INTEGER NOT NULL DEFAULT 1,
    distance_to_arrival REAL, radius REAL, earth_masses REAL,
    volcanism TEXT, tidally_locked INTEGER, terraformable INTEGER,
    semi_major_axis REAL
);
CREATE INDEX systems_xyz   ON systems (x, y, z);
CREATE INDEX systems_name  ON systems (name COLLATE NOCASE);
CREATE INDEX bodies_system ON bodies (system_id64);
```

Импорт: `PRAGMA journal_mode=OFF`, `synchronous=OFF` (база одноразовая, скорость важнее журнала), потоковое чтение `.json`, `.jsonl`, `.gz`, `.bz2`. В `bodies` попадают только **landable HMC-планеты**; атмосфера, T, g и P могут быть `NULL` — предикат применяется при чтении, поэтому база остаётся пригодной, даже если правило поменяется. `SqliteGalaxy.bodies()` отдаёт этот суженный набор, а `collect_candidates` повторно применяет предикат (защита от старой базы).

### 4.3 Файлы профиля (`%APPDATA%\StratumHunter`, переопределяется `STRATUM_DATA_DIR`)

| Файл | Формат | Содержимое |
|---|---|---|
| `settings.json` | JSON-объект, UTF-8 без BOM при записи, чтение `utf-8-sig` | `schema_version`, `source` (`api`/`database`), `database_path`, `jump_range`, `corridor_ly`, `min_probability`, `max_systems`, `base_url`, `start_system`, `end_system`, `theme` |
| `observations.jsonl` | JSONL, по строке на систему | `schema_version`, `system_id64`, `system_name`, `found`, `bodies[]`, `probabilities[]`, `observed_at`, `scorer_kind` (`prior`/`learned`) |
| `model.json` | JSON-объект | `schema_version`, `kind="learned"`, `feature_names[17]`, `weights[17]`, `metrics{n_positives,n_negatives,auc,brier,baseline_auc,groups}`, `trained_at`, `calibration` |
| `cache/` | JSON + метаданные | ответы Spansh; ключ — хеш запроса; TTL и версия формата внутри записи |

Запись `settings.json` и `model.json` — через временный файл и `Path.replace` (атомарно). `observations.jsonl` переписывается целиком после слияния.

Все три артефакта несут `schema_version` (текущая — 1, `schema.py`). Файл без поля читается как версия 0: раскладка та же, поэтому миграция только ставит маркер, а следующая запись сохраняет текущий номер. Файл с версией **новее** текущей не интерпретируется: настройки откатываются к значениям по умолчанию с предупреждением, модель — к приору с предупреждением, строки журнала пропускаются, но остаются в файле дословно, чтобы `replace()` их не стёр. Миграции — явные шаги в `schema.py::_MIGRATIONS` по версии, из которой шаг читает; терпимость читателя к двум раскладкам сразу не допускается.

---

## 5. Алгоритмы

### 5.1 Статический предикат (гейт)

`filter.py`; копия серверного правила, специально продублирована, чтобы EXE не зависел от пакета сервера.

```text
subtype        = "High metal content world"  (без учёта регистра, _ и пробелы нормализуются)
atmosphere     ∈ {Thin Ammonia, Thin Carbon dioxide, Thin Sulphur dioxide}
gravity        ∈ [0.05, 0.61]           (включительно)
temperature    ∈ (165.0, 240.0]         (165 строго больше, 240 включительно)
pressure       ∈ [0.0, 0.10)            (0 включён, 0.10 строго меньше)
```

Дополнительно: `is_candidate` возвращает `False`, если `gravity`, `temperature` или `pressure` равны `None`.

`tier`:
* `high` — предикат пройден **и** `temperature <= 200.0`, `0.15 <= gravity <= 0.45`, `0.0 < pressure < 0.10`;
* `standard` — предикат пройден, но не `high`;
* `none` — предикат не пройден.

Порог 165/200/0.15–0.45 получен из 208 сырых подтверждённых находок (204 из них вошли в seed, см. `docs/seed-provenance.md`) как «самое узкое окно с recall > 85 %» (комментарий в `filter.py`). Это **выбранное правило**, а не обученная граница: desktop его не двигает; серверный pre-training пересматривает сетку отдельно.

### 5.2 Вектор признаков

`model.py::extract_features`, ровно 17 чисел в фиксированном порядке. Порядок — часть формата `model.json`: менять нельзя, можно только дописывать в конец (при несовпадении `feature_names` модель игнорируется).

| # | Имя | Формула | Комментарий |
|---|---|---|---|
| 0 | `bias` | `1.0` | свободный член |
| 1 | `log_g` | `log10(g)`, при `g <= 0` → `-1.5` | |
| 2 | `log_p` | `log10(max(P, 1e-6))` | 0 атм → `-6` |
| 3 | `t_centre` | `(T - 200) / 40` | линейный центр |
| 4 | `t_hot` | `max(0, T - 200) / 40` | «горячее» плечо |
| 5 | `t_cold` | `max(0, 165 - T) / 40` | «холодное» плечо |
| 6 | `atm_ammonia` | `1`, если атмосфера ровно `Thin Ammonia` | one-hot |
| 7 | `atm_co2` | `1`, если `Thin Carbon dioxide` | one-hot |
| 8 | `atm_so2` | `1`, если `Thin Sulphur dioxide` | one-hot |
| 9 | `atm_other` | `1 - (6+7+8)` | четвёртая «категория» |
| 10 | `log_radius` | `log10(radius_km / 1000)`, иначе `0` | км → тыс. км |
| 11 | `has_radius` | `1`, если радиус известен и > 0 | флаг пропуска |
| 12 | `log_mass` | `log10(max(earth_masses, 1e-6))`, иначе `0` | |
| 13 | `has_mass` | `1`, если масса известна и > 0 | |
| 14 | `tidal_lock` | `1`, если `tidally_locked is True` | |
| 15 | `has_volcanism` | `1`, если `volcanism` непусто и не `"no volcanism"` | |
| 16 | `terraformed` | `1`, если `terraformable is True` | |

Все признаки известны **до** визита: ни сканов, ни биологии, ни стоимости карт. Это сознательное ограничение против утечки ответа.

Известное следствие: `atm_ammonia + atm_co2 + atm_so2 + atm_other = 1` в точности равно `bias`; `t_centre`, `t_hot`, `t_cold` линейно зависимы. В обучающей выборке, где все строки — кандидаты внутри гейта, `atm_other ≡ 0` и `t_cold ≡ 0`, так что два веса фактически всегда нулевые. Ridge снимает неразрешимость, но отдельные веса не интерпретируются как важность. Это проверяемый пункт (GAP-06).

### 5.3 Приор (`PriorScorer`)

Используется на свежей установке и после сброса. Не калиброван; в интерфейсе подписан «приор».

```text
если атмосфера не из трёх разрешённых          → 0.01
если g, T или P отсутствуют                     → 0.01

t_score = membership(T;  175, 200;  158, 248)
g_score = membership(g; 0.15, 0.45; 0.03, 0.64)
p_score = membership(P;  0.0, 0.05; -0.001, 0.112)
score   = 0.45*t_score + 0.35*g_score + 0.20*p_score

если предикат пройден → min(0.92, 0.02 + 0.90*score)
иначе                 → min(0.019, 0.002 + 0.02*score)
```

`membership(x; low, high, soft_low, soft_high)`: `1` внутри `[low, high]`; линейный спад до `0` на `soft_low`/`soft_high`; `0` за ними.

Инвариант: **любая** планета вне гейта строго ниже **любой** планеты внутри гейта (`max 0.019 < min 0.02`). Приор задаёт только порядок; «2 %» — это нижняя граница шкалы, а не измеренная частота.

### 5.4 Логистическая регрессия (`LogisticScorer`)

Модель: `p(x) = sigmoid(w·x + b)`, где `bias` — признак 0, поэтому отдельного `b` нет.

Ridge-регуляризация `λ = DEFAULT_L2 = 2.0`; bias **не штрафуется** (в матрице Гессе к диагонали [0] добавляется `1e-9` только для обратимости). Обучение — IRLS (Ньютон–Рафсон):

```text
η_i = w·x_i,  p_i = sigmoid(η_i),  W_ii = max(p_i(1-p_i), 1e-6)
H = Xᵀ W X + λ I'          (I' — единичная матрица без штрафа bias)
∇ = Xᵀ (y - p) - λ w'      (w' — веса без bias)
w ← w + H⁻¹ ∇
```

Пол `1e-6` у `p(1-p)` — численная страховка от нулевой кривизны; на сходимость это не влияет, потому что останавливает обучение штрафованное правдоподобие ниже, а не норма шага.

Критерий остановки — **штрафованное** отрицательное логарифмическое правдоподобие:

```text
objective(w) = Σ_i [log(1+exp(η_i)) - y_i·η_i] + 0.5·λ·Σ_{j≥1} w_j²
```

`max_iter=200`, `tolerance=1e-9` (относительное улучшение `<= tolerance·max(1, |previous|)`). Отказ опубликовать модель, если:

* `objective` на шаге вырос более чем на `1e-6` → «обучение расходится»;
* за 200 шагов нет сходимости;
* все веса по модулю `< 1e-9` (модель выдаёт 0.5 везде);
* линейная система вырождена (`|pivot| < 1e-12`);
* в весах `NaN`/`inf`;
* меньше `MIN_POSITIVES = 30` положительных или `MIN_NEGATIVES = 12` отрицательных строк.

Причина отказа возвращается в `FitResult.reason` и показывается пользователю; старые веса при этом **не перезаписываются** (`state.refit` сохраняет модель только при `scorer is not None`). После успешного фита отдельный слой калибровки (5.6) может заменить публикуемые проценты; сами веса при этом не меняются.

### 5.5 Кросс-валидация и метрики

`grouped_oof(rows, folds=5)` возвращает отложенные предсказания, `grouped_cv` — агрегаты по ним:

* группы — `system_id64` (или CRC32 от имени, если id нет); сортируются, номер группы `i % 5` задаёт фолд;
* строки одной системы никогда не попадают одновременно в train и test;
* если в обучающем фолде нет одного из классов, тестовые строки этого фолда получают `p=0.5`;
* метрики считаются по склеенным out-of-fold предсказаниям всех строк: ROC AUC (ничьи — 0.5), Brier и ECE по 5 бинам;
* `baseline_auc` — AUC приора на **тех же** строках (приор не обучается, поэтому это не утечка, но и не out-of-fold: сравнение асимметрично, см. GAP-10);
* CV запускается только при `>= 3` группах, хотя бы одной положительной строке и `>= 12` отрицательных; в контексте `fit` это всегда после порогов 30/12, поэтому на практике ограничивают группы и отрицательные; иначе `auc=None`.

`report()` печатает метрики, число меток, предупреждения и правила разметки. Модель публикуется даже если её OOF AUC ниже приора — порога «не хуже baseline» в desktop нет (GAP-09).

### 5.6 Калибровка (Platt, отложенная выборка)

Калибровка — отдельный артефакт рядом с весами (`model.json` → `calibration`) со своей версией `CALIBRATION_VERSION = 1`, отпечатком выборки `sample` и датой `fitted_at`. Её потеря не ломает модель: при неизвестной версии файла слой отбрасывается, модель остаётся, а `report()` пишет, что калибровка отброшена.

```text
p_raw = sigmoid(w·x)
p_cal = sigmoid(slope · logit(p_raw) + intercept)
```

`slope`/`intercept` подбираются двухпараметрическим IRLS на **out-of-fold** предсказаниях `grouped_oof` (те же 5 групп по системам, что и в CV): каждая строка оценена моделью, которая её не видела. Калибровка публикуется только если:

* в отложенной выборке `>= CALIBRATION_MIN_ROWS = 60` строк и `>= CALIBRATION_MIN_POSITIVES = 20` находок;
* IRLS сошёлся и `slope > 0`;
* Brier на отложенной выборке улучшился больше чем на `CALIBRATION_MIN_IMPROVEMENT = 1e-4`.

Иначе проценты остаются сырыми, а `metrics.calibration_note` объясняет отказ («мало строк», «наклон не положительный», «Brier не улучшился»). Сравнение Brier до/после идёт на одном и том же OOF-наборе, поэтому улучшение слегка оптимистично; отчёт называет размер выборки и отпечаток, а не выдаёт число за независимый holdout.

`reliability_bins` строит 5 равных интервалов по предсказанной вероятности (`count`, `positives`, `mean_predicted`, `observed`), `expected_calibration_error` считает взвешенное среднее `|observed − mean_predicted|`. Бины и ECE до/после хранятся в `Calibration` и печатаются в `report()`.

В UI три состояния подписи: приор (не калиброван), модель без калибровки (проценты — ранг), модель с калибровкой `vN` (вероятность на N отложенных телах, ECE). Приор по-прежнему не калибруется — GAP-07.

---

## 6. Планировщик и ранжирование

**Что строит UI.** Страница «Маршрут» вызывает `plan_system_tour`: это облёт
`TOUR_SYSTEMS = 10` систем вокруг старта, а не коридор до заданной цели.

* Кольца шириной `RING_JUMPS = 2` прыжка открываются от текущего якоря; если
  систем меньше десяти, якорь переезжает в самую дальнюю новую систему. Ход
  ограничен `_MAX_RINGS = 8`, `_MAX_SEARCH_PAGES = 60` и
  `TOUR_TIME_BUDGET = 60` секундами на проход; `ask_more` может продлить проход.
* Система читается один раз: повторное кольцо не даёт ей вернуться в пул с
  другим списком тел. Старт остановкой не считается; тела из `footfalled` и
  `analysed`, а также системы ближе `min_sol_distance` отбрасываются.
* `rank_systems` с `RouteCost` сортирует по ожидаемым находкам на единицу
  перелёта: `expected_finds / (1 + jump_weight·jumps + arrival_weight·Σls/1000)`.
  Без `RouteCost` остаётся историческая сортировка по сумме вероятностей.
* `tour_order` строит порядок nearest neighbour и полирует его 2-opt по оценке
  прыжков; финальные ноги пересчитываются `_leg_jumps` по реальной карте.
  `plan.tour = True`, `plan.end` — последняя остановка.

Коридор `plan_route` (§6.1–6.4) остаётся доменным запасным путём для источников
без `search_bodies`, скриптов и старых сценариев; в Qt поле конечной системы не
выводится. Топ-10 (§6.5) общий для облёта и коридора.

### 6.1 Построение маршрута (`plan_route`)

Вход: `start`, `end`, `jump_range`, `corridor` (по умолчанию = `jump_range`), `max_hops=200`.

1. Если `start.id64 == end.id64` — один хоп, `jumps=0`, примечание «системы совпадают».
2. `total_ly` = **прямое** расстояние start→end (не длина ломаной).
3. Жадный шаг: пока расстояние от текущей вершины до цели `> jump_range`:
   * запросить `systems_within(here, jump_range*1.02)` (2 % слака только для запроса — компенсация округления в дампе);
   * отбросить посещённые и всё, что дальше `jump_range + 1e-9` (сам прыжок обязан влезать);
   * если достижимых нет — `PlannerError` («увеличьте дистанцию прыжка»);
   * выбрать систему с минимумом `(расстояние до цели, расстояние от here)`;
   * если выбор не приближает к цели — добавить примечание об обходе;
   * добавить хоп, запомнить посещённую.
4. Когда до цели осталось `<= jump_range`, цикл прерывается; если последняя вершина не цель, цель добавляется отдельным хопом.
5. `plan.total_jumps = Σ hop.jumps`; стартовый хоп нулевой, каждая нога жадного марша — один прыжок.

Свойства: каждый хоп, включая финальный, не длиннее `jump_range`; маршрут может быть длиннее прямого расстояния и может обходить препятствия. Жадный выбор **не оптимален** по числу прыжков и не учитывает нейтронные бусты (GAP-12).

### 6.2 Коридор (`_corridor_systems`)

1. Ломаная маршрута сэмплируется точками с шагом `corridor/2` (плюс старт и финиш); вокруг каждого сэмпла запрашиваются системы в радиусе `corridor * 1.15` — слак только для запроса, точный фильтр ниже его срезает.
2. Дедупликация по `id64` (неположительные id отбрасываются).
3. Точный фильтр: расстояние до **ломаной** `<= corridor`.
4. Сортировка по длине дуги вдоль ломаной (`_polyline_metrics`), затем по расстоянию от старта.
5. Если коридор пуст — берётся сам путь. Иначе к нему добавляются хопы, которых в коридоре не оказалось (иначе исчезли бы системы, через которые всё равно надо лететь), и список пересортировывается по дуге.

Следствие: порядок в таблице совпадает с порядком полёта; система у дальней waypoint и на изгибе не теряется, а система у хорды, но далеко от фактической траектории, в выборку не попадает. `jumps` при этом считается по ломаной.

### 6.3 Сбор кандидатов (`collect_candidates`)

```text
systems = _sample_systems(plan, max_systems)   # app передаёт 200
если список усечён → примечание
для каждой системы:
    bodies = galaxy.bodies(id)              # ошибка → примечание, continue
    для каждой планеты:
        если не is_candidate(...) → пропустить
        p = scorer.probability(body)
        если p < min_probability → пропустить
        tier = predicate.tier(...)
    если список пуст → систему не показывать
    отсортировать планеты по -p
    jumps = _jumps_to(plan.hops, позиция системы)
results.sort(key=(-system_probability, -expected_finds))
```

`_sample_systems` — бюджет **вдоль** маршрута, а не срез начала: системы делятся по длине дуги на голову и хвост (последние 20 % маршрута), хвост получает половину бюджета (`_TAIL_SHARE`), остальное равномерно распределяется по голове. Если в одной группе систем меньше квоты, освободившийся бюджет уходит в другую. Внутри группы выборка равномерная, крайние системы (старт и финиш) сохраняются.

`SystemCandidates`:

```text
system_probability = 1 - Π_i (1 - p_i)     # допущение независимости
expected_finds     = Σ_i p_i
best               = планета с максимальным p (первая после сортировки)
```

`min_probability` применяется **до** `system_probability`, поэтому смысл величины меняется: это «вероятность, что в системе есть хотя бы одна планета, прошедшая порог», а не безусловная вероятность находки (GAP-08).

### 6.4 Прыжки (`_jumps_to`)

Точка проецируется на полилинию хопов; берутся ближайший сегмент `i` и доля `t` вдоль него. Затем:

```text
reached = Σ jumps[0..i]                              # прыжки до начала сегмента
0, если t <= 1e-9                                     # ровно в вершине
reached + min(jumps[i+1], ceil(t * jumps[i+1]))       # внутри ноги
```

`Hop.jumps` — число обычных прыжков между waypoint: у жадного марша всегда `1`, у нейтронной ноги — сколько вернул источник маршрута (3–13). Поэтому доля длинной ноги масштабируется её собственным числом прыжков, а не считается одним прыжком.

Свойства: старт — `0`; система на первой ноге — `1`; waypoint — точное значение (`reached`); конечная вершина — `Σ hop.jumps` = `plan.total_jumps`. Для системы в коридоре это «сколько прыжков до точки проекции», приближение, а не номер хопа.

### 6.5 Топ-10 (`top_planets`)

Все планеты всех систем складываются в один список и сортируются:

```text
(-probability, body.distance_to_arrival or +inf, system.name)
```

Берутся первые 10, `rank` = 1..10. Маршрутная стоимость (прыжки, отклонение от курса, суммарное время) в сортировку **не входит** — это short-list «что проверить в первую очередь», а не оптимальный порядок остановок (GAP-13).

В таблице систем подсвечивается строка, содержащая планету с **минимальным** `rank` (лучшая позиция), а не худшая (аудит 1.2).

---

## 7. Петля обучения desktop (L-1…L-4)

### 7.1 Доказательства из журнала

Журнал читается только через `JournalReader`/`read_snapshot`: приложение не открывает процессы игры, не читает память, не инжектит ввод и не перехватывает трафик. В `Saved Games` ничего не пишется. `_poll_journal` периодически забирает новые строки, а `FeedbackStore.ingest` превращает их в `VisitObservation`: `Location`, `FSDJump` и `CarrierJump` задают визит; `ScanOrganic` с `ScanType == "Analyse"` — единственное доказательство целевого вида; `SAAScanComplete` отмечает завершённый DSS, `SAASignalsFound` даёт список родов.

Визит связывается с планом по `plan_id`. План выбирается только среди тех, что уже существовали к моменту прилёта; если подходящего плана нет, `plan_id` остаётся пустым, а не подставляется более поздний план. Ручные числа в колонке «Найдено» остаются статистикой покрытия в `observations.jsonl`: они не создают меток и не обязаны быть заполнены для обучения.

### 7.2 Метки

```text
ScanOrganic Analyse целевого вида            → positive
DSS завершён, роды известны, список пуст     → unknown
DSS завершён, роды известны, Stratum нет     → negative
план-кандидат, которого журнал не касался    → censored
тело без имени                               → excluded
```

Отрицательная метка ставится только при завершённом DSS и явном непустом списке родов без `Stratum`; пропущенное тело не становится нулём. Метки сливаются по `(system_id64, body_name)` с приоритетом `positive > negative > unknown > censored > excluded`; противоречие сохраняется в `surprises` и не затирается молча. `LABEL_VERSION = 1` хранится в каждой метке; строка с сохранённой чужой непустой версией при сборке датасета пропускается и считается в отчёте.

Группа строки — `system_id64`, поэтому все планеты одной системы попадают в один фолд. Seed-находки (`seed_positives.jsonl`, 204 строки) всегда `label=1`; ни одна из них не используется как отрицательная.

### 7.3 Планы и замороженные признаки

При показе маршрута `snapshot_plans` сохраняет по одному `PlanSnapshot` на систему: `created_at`, `objective`, `model_version` и вектор `extract_features(body)` каждого кандидата. `plan_id` считается по содержимому, поэтому перезапуск и повторный показ не меняют уже принятое решение. Вектор фиксируется до визита: пересчёт из сегодняшней галактики подглядывал бы в ответ.

`features_version` входит в план и в артефакт модели. `build_feedback_dataset` берёт только `positive`/`negative` с планом, кандидатом и актуальной версией признаков; строки без метки, плана, кандидата, признаков или с чужой версией считаются в отчёте пропусков. Старые планы без признаков не восстанавливаются задним числом.

### 7.4 Time holdout и публикация

`split_time_holdout` сортирует целые системы по последнему наблюдению и переносит самые новые в тест, пока не наберётся 25% **датированных** строк, минимум 3 системы и 12 строк с обоими классами. Seed-строки без даты всегда остаются в train и не участвуют в расчёте 25%. Хотя бы одна датированная система должна остаться в train: разбиение, забирающее все живые системы в тест, отклоняется, поэтому на практике нужно минимум 4 живые системы. Кандидат обучается только на train, предыдущая модель оценивается на тех же test-строках.

Публикация проходит, только если на holdout Brier улучшился больше чем на `1e-4`, AUC не упал больше чем на `0.02`, а ECE не вырос больше чем на `0.03`. Иначе возвращается отказ с числами и причиной, а активная модель не меняется. После прохождения порога модель дообучается на всех строках, получает `dataset_hash`, `reason`, `holdout`-метрики и `features_version`; `ModelStore.publish` пишет активный `model.json` и неизменяемую копию `models/vNNNN.json`.

Rollback выбирает максимальную опубликованную версию, отличную от активной, восстанавливает её в `model.json` и добавляет в `model-rollbacks.jsonl` версии, хеши и Brier/AUC для анализа регрессий. Вторая кнопка отката может вернуть более новую версию из архива.

### 7.5 Карточка прибытия и разбор противоречий (L-4)

`arrival.py` собирает `ArrivalSummary` по последнему визиту в текущую систему. План берётся по `visit.plan_id`, а если он пуст — только среди планов, существовавших на `visit.arrived_at`; более поздний план не подставляется. Сводка считает, сколько тел план предлагал, какое было лучшим, сколько тел покрыто DSS, сколько находок и противоречий. Карточка живёт внутри `Card` на странице маршрута, не открывает модальное окно и даёт кнопки «Разобрать» и «Не сейчас»; отказ скрывает её до следующего визита.

`reviews.py` хранит вердикт командира отдельно от свидетельств: `surprise-reviews.jsonl` append-only, последняя строка для ключа побеждает. Разборы: `unreviewed`, `model_error`, `rule_error`, `stale_data`, `player_skipped`, `bad_evidence`. В следующий датасет попадают только первые три; остальные строки исключаются и считаются в `DatasetReport.skipped_reviewed`. Любой разбор снимает уже подготовленного, но ещё не опубликованного кандидата.

`stratum_qt/training_page.py` показывает «Дообучение», «Смещение» и «Противоречия» во вкладках внутри `Card`. «Проверить дообучение» только заполняет `_pending_publication`/`_pending_dataset`; `model.json` пишется после явного «Применить» и подтверждения. `stratum_qt/body_card.py` через `label_for` показывает метку тела и собранные доказательства, ничего не записывая.

### 7.6 Текущие ограничения

Меток пока мало: 204 seed-положительных и почти нет широких отрицательных, поэтому первый честный holdout требует как минимум четырёх живых систем с датированными визитами. Живой тур за пределами пузыря и проверки `Loadout`/`SAASignalsFound` требуют сессии командира на другой машине. Интерфейс L-4 закрыт; активный отбор L-5 остаётся впереди.

---

## 8. Серверный pre-training

Цель — не обучать ту же логистическую регрессию, а **проверить сам гейт** на полевых данных и собрать датасет.

1. **propose** (`pretraining/propose.py`): поиск в Spansh landable HMC с тонкими аммиаком/CO₂/SO₂ в оболочке вокруг Sol (по умолчанию 3000–3400 св. лет); локальное повторное применение предиката (Spansh молча игнорирует незнакомые ключи); выбор самого плотного кластера ~150 св. лет, чтобы вылет был одной компактной петлёй; отбрасывание систем, где ближайший кандидат дальше `--max-arrival` ls; сортировка по числу кандидатов и времени supercruise; полётный лист + JSON.
2. **fly**: commander читает панель планеты (атмосфера, g, T, P, биология/сигналы), пишет наблюдения.
3. **ingest** (`pretraining/cli.py ingest` / `ingest-journal`, хранение — `store.py`, разбор журналов — `journal.py`): род `Stratum` в `genuses` = подтверждённая находка; отсутствие рода = **не** отрицательная метка, а «не проверено»; журналы игры дополняют датасет.
4. **fit** (`pretraining/rules.py`): сетка порогов по T/g/P; варианты с `recall >= 0.90` ранжируются по F1, затем по precision; метрики печатаются с **Wilson 95 %** интервалами. Всё печатается как гипотеза с явной неопределённостью. Важно: обещание докстринга «интервал precision выше baseline» код не проверяет — это GAP-21.

Готовый batch 01 (`docs/pretraining_batch_01.md`): 10 систем, 19 планет, 3003–3028 св. лет от Sol, фильтр 0.15–0.45 g / 165–200 K / P < 0.1 атм. Предназначен для домашней машины: живая проверка Inara/EDSM/Spansh из текущего окружения блокируется (403/503).

---

## 9. Инварианты

Проверяемые утверждения; если после правки хоть один перестал выполняться — это регрессия.

| ID | Инвариант |
|---|---|
| INV-01 | Предикат desktop (`filter.py`) и серверные `v_stratum_candidates`/загрузчик используют одни пороги и названия атмосфер. SQLite-импортёр **не** применяет гейт: он сохраняет все landable HMC, а окно T/g/P проверяется позже в `collect_candidates`. Сервер дополнительно требует `type='Planet'`, `is_landable IS TRUE` и `was_footfalled IS NOT TRUE`; desktop полагается на то, что источник уже отдал только landable-тела. |
| INV-02 | Приор вне гейта строго ниже приора внутри гейта: `max(out) = 0.019 < min(in) = 0.02`. |
| INV-03 | Порядок `FEATURE_NAMES` неизменен; `model.json` с другим порядком/длиной не загружается. |
| INV-04 | Все 17 признаков известны до визита; ни один не зависит от сканов, биологии или карт. |
| INV-05 | Модель не публикуется при несходимости, расхождении, вырожденной матрице, нулевых весах или нехватке меток; прежние веса сохраняются. |
| INV-06 | Любая вероятность строго в (0, 1): sigmoid; приор — 0.002…0.92. |
| INV-07 | `min_probability` применяется к каждой планете до `system_probability`, топ-10 и экспорта. |
| INV-08 | `jumps(start)=0`, `jumps(end)=plan.total_jumps`; на waypoint значение точное, внутри ноги — доля её `Hop.jumps`; для вершин маршрута значение не убывает. |
| INV-09 | Каждая нога, включая финальную, `<= jump_range + 1e-9`; `total_ly` — прямое расстояние, а не сумма ног. |
| INV-10 | В журнале не больше одной записи на систему; повторный отчёт заменяет предыдущий. |
| INV-11 | Введённые числа не теряются при сортировке таблицы и при смене темы (пересборка окна). |
| INV-12 | Старт ближе или равен 3000 св. лет от Sol отклоняется в worker, а не только в UI. |
| INV-13 | Контраст текста к фону ячейки: dark 9.34, light 16.67 (WCAG AA требует ≥ 4.5). |
| INV-14 | Ни один виджет не задаёт цвет hex-строкой; только `Theme`. |
| INV-15 | Повреждённый `settings.json` не мешает запуску: поля коэрцятся по отдельности, проблемы показываются. |
| INV-16 | Seed-находки никогда не становятся отрицательными; отсутствие рода в дампе — не отрицательная метка. |
| INV-17 | Локальная SQLite открывается только `mode=ro`; приложение в неё не пишет. |
| INV-18 | Сеть и диск — только в worker-потоке; UI обновляется на главном потоке через очередь. |
| INV-19 | `plan.total_jumps == Σ hop.jumps`; нулевая нога (старт) стоит `0`, реальная — не меньше `1`; жадный марш даёт `1` на ногу. |
| INV-20 | Бюджет систем `max_systems` не срезает маршрут: в выборке есть финиш (если хвост не пуст), `len(sample) <= max_systems`, порядок вдоль маршрута сохранён. |
| INV-21 | Калибровка версионирована, хранит отпечаток выборки и применяется только к out-of-fold предсказаниям; публикуется лишь при положительном наклоне и улучшении Brier, иначе модель остаётся без неё, а отчёт называет причину. |
| INV-22 | `schema_version` есть в `settings.json`, `model.json` и каждой строке `observations.jsonl`; файл с версией новее текущей не интерпретируется, отказ виден в предупреждениях, а строки журнала с чужой версией переживают `replace()`. |

---

## 10. Известные разрывы, допущения и риски

Severity: **H** — влияет на выводы или решения; **M** — заметно, но есть обход; **L** — косметика/край.

| ID | Sev | Разрыв | Почему важно и что проверить |
|---|---|---|---|
| GAP-01 | H | Seed и пороги гейта выведены на 208 сырых подтверждённых находках (204 в seed) из уже посещённых систем; подтверждённых отрицательных в датасете нет | Вероятности не калиброваны, precision гейта завышен на «удобных» системах. Нужен независимый holdout и отрицательные из случайных систем |
| GAP-02 | H | Признаки только планетные: нет класса звезды, возраста, металличности, региона, расстояния от пузыря | Если распространённость зависит от региона, модель приписывает региональный эффект планетным признакам. Проверить spatial block CV |
| GAP-03 | M | Первый фит: 204 seed-положительных из одних систем + отрицательные из одной системы пользователя | Классы разделяются по источнику, OOF AUC завышен. Нужны отрицательные из многих систем и проверка learning curve |
| GAP-04 | M | Положительные метки top-found выбираются по вероятностям самой модели/приора; остальные планеты системы не получают метку | Самоисполняющееся пророчество; информация об «отсутствии» теряется. Проверить, меняются ли метки при переобучении |
| GAP-05 | M | `system_probability` предполагает независимость планет | Внутрисистемная корреляция (общая звезда/возраст) не учтена, «хотя бы одна» завышена. Сравнить с бета-биномиальной/иерархической моделью |
| GAP-06 | M | Дамми-ловушка: 4 атмосферных one-hot + bias; `t_centre/t_hot/t_cold` линейно зависимы | Веса не интерпретируемы; ridge распределяет вклад произвольно. Проверить sum-to-zero кодирование и стабильность весов по бутстрапу |
| GAP-07 | M | Приор не калиброван, шкала 2–92 % условна | Пользователь может читать «60 %» как частоту. Модельная калибровка закрыта в P0-5 (Platt на OOF); для приора нужен reliability diagram на полевых данных |
| GAP-08 | M | `min_probability` меняет смысл `system_probability` (условная на порог), топ-10 и экспорт работают с отфильтрованным набором | Системы с разным числом прошедших планет сравниваются некорректно. Проверить, не лучше ли фильтровать после агрегации |
| GAP-09 | M | В desktop нет правила продвижения: модель публикуется, даже если OOF AUC ниже приора | Пользователь получает худшую модель без предупреждения, кроме двух чисел. Нужен порог/автооткат |
| GAP-10 | L | `baseline_auc` приора — in-sample, AUC модели — out-of-fold; `fit_logistic` в CV игнорирует флаг сходимости | Сравнение не строго like-for-like; разошедшиеся фолды могут портить OOF. Проверить на симуляции |
| GAP-11 | M | Desktop не хранит `was_footfalled/discovered/mapped` | Маршрут может вести на уже изученную планету; сервер такие тела исключает. Добавить поля в `Body` и фильтр |
| GAP-12 | M | Жадный маршрут не оптимален, нет нейтронного буста, `max_hops=200` | Может пропустить короткий путь и коридор. Проверить Dijkstra/A* на графе прыжков |
| GAP-13 | M | Топ-10 не учитывает стоимость перелёта и не решает порядок остановок | «Лучшая планета» может быть в стороне; это не TSP с призами. Проверить orienteering/VRP-постановку |
| GAP-14 | L | Коридор упорядочен вдоль прямой start–end, а не вдоль ломаной | Для изогнутого маршрута порядок таблицы и `jumps` расходятся |
| GAP-15 | — | ~~Отброс дальнего конца бюджета систем~~ закрыт в P0-4 | Раньше `plan.systems[:max_systems]` терял конец маршрута; теперь бюджет делится вдоль маршрута, хвост получает половину, финиш сохраняется |
| GAP-16 | M | API-режим: максимум `10 × 100 = 1000` систем на запрос радиуса; fallback через `/bodies/search` с `is_main_star` даёт по одной звезде на систему (это все системы), а `bodies()` делает один `/system/{id}` плюс отдельный `/body/{id}` на каждую HMC-планету — N+1 запросов | Маршрут может быть неполным, а расчёт 200 систем в API-режиме упирается в сеть; кеш 7 суток смягчает только повторный расчёт |
| GAP-17 | M | UI запрещает `found > числа показанных кандидатов` | Находка на планете вне гейта не записывается, хотя она — самый ценный контрпример к гейту |
| GAP-18 | L | `total_ly` — прямое расстояние, а не длина маршрута | Пользователь может принять его за километраж перелёта |
| GAP-19 | L | Кеш Spansh живёт 7 суток | Данные о «свежести» системы могут быть устаревшими до недели |
| GAP-20 | — | PostgreSQL-схема, загрузка дампа, `phase0_gate`, живой Inara/EDSM и полный дамп Spansh не проверены в этом окружении | Это не дефект кода, а незакрытая приёмка; на домашней машине нужно прогнать `schema.sql`, импорт и gate |
| GAP-21 | M | Докстринг `pretraining/rules.py` обещает рекомендацию только при Wilson-интервале precision выше baseline, но `fit`/`sweep` этого не проверяют: побеждает лучший F1 среди вариантов с `recall >= 0.90` | Правило может быть рекомендовано с precision CI, перекрывающим baseline. Проверить на синтетике и добавить формальный порог |
| GAP-22 | L | При отсутствии `system_id64` группа строки — CRC32 от имени планеты, а не системы | Планеты одной системы попадут в разные фолды, и grouped CV протечёт. Проверить `from_dict` старых журналов |
| GAP-23 | L | Подпись под таблицами говорит «вероятность — оценка модели», но в таблице систем показана `system_probability = 1 - Π(1-p_i)`, а `T/g/P` — лучшей планеты; в топ-10 — вероятность тела | Пользователь может прочитать 87 % как шанс конкретной планеты. Подписи стоит разделить: «шанс системы» и «шанс планеты» |
| GAP-24 | M | `RouteTab._found_text` не очищается при новом расчёте: `clear_results` убирает строки, но словарь остаётся, и для системы, снова попавшей в маршрут, старое число вернётся в поле | Можно невольно отправить в обучение счётчик с прошлого маршрута. Нужен явный сброс или подтверждение при новом расчёте |
| GAP-25 | L | `tier=high` определён по-разному: desktop дополнительно требует `P > 0`, серверный `v_stratum_candidates` — нет | При `P = 0` сервер покажет `high`, а desktop `standard`. Свести предикаты в один тест-вектор |
| GAP-26 | L | Реальных миграций пока нет: версии 0 и 1 совпадают по раскладке, `_MIGRATIONS` пуст | Первое изменение полей `settings.json`/`model.json`/строки журнала должно добавить шаг миграции и тест на файл предыдущей версии, иначе старые данные молча получат новый номер |

Отдельно: `system_probability`, `expected_finds` и топ-10 — три разных ответа на три разных вопроса. Их нельзя смешивать в одном рейтинге без явного решения, что максимизируется: шанс найти хоть что-то, ожидаемое число находок или стоимость находки на прыжок.

---

## 11. Что проверить внешней модели

Ниже — конкретные задания, а не общие пожелания. Для каждого пункта ожидаемый результат: «подтверждено / ошибка / недоказано» с ссылкой на файл и строку.

### A. Математика модели

1. **Q1.** Проверить знаки и размерность `∇` и `H` в `_irls`: `H = XᵀWX + λI'`, `∇ = Xᵀ(y-p) - λw'`. Совпадает ли это с градиентом `objective` из §5.4 с точностью до знака?
2. **Q2.** Корректен ли пропуск штрафа bias (`I'[0][0] = 1e-9`, `w'` без bias)? Не делает ли это модель неидентифицируемой при константном сдвиге?
3. **Q3.** Достаточно ли критерия `|Δobjective| <= tol·max(1,|prev|)` для Ньютона на сильно коррелированных признаках? Сравнить с проверкой `||∇||∞`.
4. **Q4.** Не может ли IRLS «прыгнуть» в область с `p_i` ровно 0/1 и получить `W_ii=0`, сингулярный `H`, после чего `_solve` вернёт `None`? Оценить на синтетике с разделимыми классами.
5. **Q5.** Проверить утверждение «ridge делает решение единственным при точной коллинеарности»: `H` с `λI'` обратима, но обусловленность может быть плохой. Оценить число обусловленности на реальных строках.
6. **Q6.** Сравнить логистическую регрессию с альтернативами: gradient boosting с monotonic constraints, иерархическая байесовская логистика (partial pooling по системам/регионам), occupancy model с вероятностью обнаружения. Какая модель даёт лучший out-of-fold log loss при 204 положительных?
7. **Q7.** Проверить калибровку: reliability diagram, Platt scaling, isotonic regression на holdout. Как меняется Brier и ECE?
8. **Q8.** Проверить, не полезнее ли заменить `t_centre/t_hot/t_cold` на сплайны с penalty и sum-to-zero кодирование атмосфер. Улучшает ли это стабильность весов?

### B. Статистика и валидация

9. **Q9.** Корректна ли группировка `grouped_cv` по `system_id64`? Может ли утечка остаться через общие признаки системы (координаты, звезда) — их в признаках нет, но labels коррелированы.
10. **Q10.** Оценить смещение AUC при стратегии «фолд без класса → 0.5». Сравнить с исключением таких фолдов и с macro-AUC.
11. **Q11.** Проверить асимметрию `baseline_auc` (in-sample приор) vs OOF модели: построить бутстрап-интервалы и решить, можно ли сравнивать напрямую.
12. **Q12.** Оценить мощность: при 204 positives / 12 negatives какой минимальный эффект ловится? Достаточны ли пороги 30/12? Сделать power analysis и learning curve.
13. **Q13.** Проверить seed на дубликаты и на «слишком лёгкие» системы: не переобучается ли модель на конкретные имена/регионы.
14. **Q14.** Предложить spatial block CV (по галактическим регионам/ячейкам 500–1000 св. лет) и сравнить с system CV.
15. **Q15.** Для серверной сетки порогов: проверить множественные сравнения (сотни комбинаций T/g/P), нужна ли поправка или permutation test; корректен ли Wilson при малых n.
16. **Q16.** Заявленное правило «Wilson lower > baseline» код не применяет (GAP-21). Каким должен быть формальный порог продвижения: нижняя граница precision CI, байесовский Beta-интервал или сравнение F1 с бутстрапом? Оценить консервативность на сетке.

### C. Данные и признаки

17. **Q17.** Проверить отсутствие утечки после визита: все 17 признаков берутся из pre-visit полей? Сверить с `Body.from_spansh` и импортёром.
18. **Q18.** Проверить единицы: `radius` в км (делится на 1000), `earth_masses`, `surface_pressure` в атм, `surface_temperature` в K. Нет ли где-то радиуса в метрах или давления в Па?
19. **Q19.** Проверить обработку пропусков: `log_g=-1.5`, `log_p=-6`, `has_radius/has_mass`; не создаёт ли это ложный сигнал «планета без данных = плохая».
20. **Q20.** Проверить нормализацию атмосфер: `_`→пробел, регистр, лишние пробелы. Что будет с `Thin Carbon Dioxide` и `thin carbon dioxide`?
21. **Q21.** Проверить `terraformed` и `volcanism`: `terraformable=True` при `terraforming_state="Terraformable"`; `volcanism_type` может быть `"No Volcanism"` в другом регистре.
22. **Q22.** Добавить системные признаки (класс/субкласс звезды, возраст, металличность, населённость, расстояние от Sol) и проверить прирост OOF log loss. Если прирост есть — GAP-02 подтверждён.
23. **Q23.** Проверить GAP-11: добавить `was_footfalled` в `Body` и фильтр; оценить, сколько кандидатов отсеивается на реальном дампе.
24. **Q24.** Проверить GAP-17: разрешить `found` больше числа кандидатов и сохранять такие наблюдения как «находка вне гейта»; как это влияет на обучение?

### D. Планировщик

25. **Q25.** Сравнить жадный маршрут с Dijkstra/A* на графе прыжков (стоимость = число прыжков) и с маршрутом по нейтронным бустам. Насколько жадный хуже по числу прыжков?
26. **Q26.** ~~Закрыт в P0-2: коридор считается по ломаной, а не по прямой; тесты на изгиб.~~
27. **Q27.** ~~Закрыт в P0-3: `_jumps_to` масштабирует долю ноги её `Hop.jumps`; тесты на вершины и длинные ноги.~~
28. **Q28.** ~~Закрыт в P0-4: бюджет делится на голову и хвост (последние 20 % маршрута), конец маршрута сохраняется; тест длинного маршрута.~~
29. **Q29.** Поставить задачу «топ-10 с учётом перелёта» как orienteering problem (максимизировать ожидаемые находки при бюджете прыжков) и сравнить с текущим ranking.
30. **Q30.** Проверить API-режим на реальном Spansh: paging, 1000-системный предел, fallback, корректность координат и `id64`.

### E. Продуктовые контракты

31. **Q31.** Проверить, что старт ≤ 3000 св. лет от Sol отклоняется и в UI, и в worker, и что сообщение объясняет причину.
32. **Q32.** Проверить, что введённые числа выживают сортировку и смену темы, но **не** переносятся молча на новый маршрут (GAP-24); что `clear_results` не оставляет старых значений для систем, снова попавших в список.
33. **Q33.** Проверить, что все проценты подписаны: «приор» или «обученная модель», с метриками и предупреждением о self-labelled метках, и что системная вероятность `1-Π(1-p)` не выдаётся за вероятность тела (GAP-23).
34. **Q34.** Проверить отказы: отрицательное число, дробь, `found > кандидатов`, пустая система, база без пути, повреждённый `settings.json` — везде ли сообщение, а не молчание.
35. **Q35.** Проверить CSV: экспортируется вся таблица, а не только топ-10; сортировка по вероятности; `rank=0` для не-топовых.
36. **Q36.** Проверить тему: контраст ≥ 4.5 для всех пар текст/фон, включая disabled и выделение; нет hex вне `theme.py`.

### F. Данные, которые нужно получить

37. **Q37.** Прогнать batch 01 (10 систем, 19 планет) на домашней машине, записать фактические находки и отрицательные; сравнить с прогнозом приора.
38. **Q38.** Собрать не менее 50 систем с проверенными нулями из разных регионов; повторить fit и посмотреть, меняется ли AUC/калибровка.
39. **Q39.** Проверить гейт на независимой выборке: precision/recall с Wilson-интервалами; сравнить с текущими 85 % recall.
40. **Q40.** Проверить полный дамп Spansh: сколько кандидатов в радиусе 3000–3400 св. лет, совпадает ли с API-режимом.
41. **Q41.** Прогнать `phase0_gate.py` на реальном PostgreSQL: p95 latency и число кандидатов; зафиксировать результат.
42. **Q42.** Проверить Inara push и EDSM на живых ключах; убедиться, что ошибки не глотаются.
43. **Q43.** Измерить, сколько времени занимает расчёт 200 систем в API-режиме и в SQLite; где узкое место.
44. **Q44.** Проверить поведение при отмене: поток завершается, `_busy` снимается, таблица очищается, кнопки снова активны.
45. **Q45.** Проверить сборку EXE на чистой машине без Python: запускается ли, находит ли `seed_positives.jsonl`, пишет ли в `%APPDATA%`.
46. **Q46.** Сверить на одном наборе пограничных тел (T = 165, 200, 240; g = 0.05, 0.15, 0.45, 0.61; P = 0, 0.0999, 0.1; `NULL`-флаги) desktop `is_candidate`/`tier`, SQLite-импортёр и серверный `v_stratum_candidates`. Объяснить каждое расхождение, включая `tier=high` при `P = 0` (GAP-25).

---

## 12. Воспроизведение и контрольные числа

Окружение: Windows, Python 3.14.7, PySide6 6.12.0, PyInstaller 6.22.3.

```powershell
cd desktop
.\.venv\Scripts\python.exe -m pytest                 # 919 passed
.\.venv\Scripts\python.exe -m stratum_qt --selftest  # PASS (21/21)
powershell.exe -NoProfile -ExecutionPolicy Bypass -File .\build_exe.ps1 `
    -Python .\.venv\Scripts\python.exe
```

`mypy` в текущем окружении не установлен; строка проверки типов не входит в
обязательный прогон. Упакованный `dist\StratumHunter.exe --selftest` даёт тот же
`PASS (21/21)`. Сборка 2026-11-26: 51.26 МБ, SHA256
`CCC2F893EEE5035A713A6998324FE829A02B8F15AB361152648066254D7E66F2`.

Проверки, которые в этом окружении **не** выполнялись: применение `schema.sql` к PostgreSQL, импорт полного дампа (~119 ГБ), `phase0_gate.py`. Живой Spansh проверен 2026-11-25 на страницах «Маршрут», «Нейтрон», «Терраформ» и «Колонии», но не исчерпывающе: редкие ошибки API, лимиты и платные сервисы не воспроизводились.

Контрольные значения:

* seed: 204 строки (`seed_positives.jsonl`); исходный датасет проекта — 208 подтверждённых находок, четыре записи отсеяны фильтрами `make_seed.py` (подробно: `docs/seed-provenance.md`, машинный паспорт — `desktop/stratum_desktop/data/seed_provenance.json`);
* `MIN_POSITIVES=30`, `MIN_NEGATIVES=12`, `DEFAULT_L2=2.0`;
* self-test: 21 пункт, включая отказ старта в пузыре, отказ отрицательного числа, CSV, переключение темы и сохранение чисел;
* тесты: 919;
* UI-1: тёмная тема повторяет live-дашборд (тёплый уголь, кремовый текст, оранжевые акценты), карточки разделов, зебра таблиц; переключение темы перерисовывает окно целиком.

---

## 13. Глоссарий

| Термин | Значение |
|---|---|
| Stratum Tectonicas | биологический вид; для подтверждения нужна посадка и сканирование |
| HMC | high metal content world, тип планеты |
| Гейт / предикат | статический фильтр T/g/P/атмосферы; решает, кого вообще оценивать |
| Tier | `high` — узкое подокно 165–200 K, 0.15–0.45 g; `standard` — остальной гейт |
| Приор | эвристическая оценка без обученных весов; не калибрована |
| Seed | 204 подтверждённые находки, встроенные в EXE как положительный класс |
| Наблюдение | отчёт «в системе найдено N» с планетами и их вероятностями |
| Self-labelled | метка, выбранная по ранжированию уже обученной модели |
| `system_probability` | `1-Π(1-p)` при допущении независимости планет |
| `expected_finds` | сумма вероятностей планет системы |
| Коридор | полоса вокруг маршрута, в которой собираются системы |
| `jumps` | число прыжков до системы по проекции на полилинию маршрута |
| Footfall | признак «планета уже посещалась»; в desktop не учитывается |
| Supercruise | полёт внутри системы; влияет на время, но не на прыжки |
| Wilson 95 % | интервал для биномиальной доли; используется в серверном pre-training |
| Batch 01 | готовый вылет: 10 систем, 19 планет, 3003–3028 св. лет от Sol |

---

## 14. Итог для проверяющего

Если нужно выбрать **три** проверки с максимальной отдачей:

1. **Калибровка и продвижение** (Q7, Q11, Q12, GAP-01/07/09): честно ли сравнивать модель с приором и что видит пользователь, когда модель хуже.
2. **Смещение меток** (Q13, Q24, GAP-03/04/17): могут ли self-labelled positives и отброшенные «пустые» планеты сделать AUC красивым, но бесполезным.
3. **Планировщик как оптимизация** (Q25, Q27, Q29, GAP-12/13): жадный маршрут и топ-10 — это эвристики; насколько они далеки от оптимального маршрута с призами.

Всё остальное — либо уже закрытые пункты аудита, либо вопросы данных, которые нельзя решить без вылета и реального PostgreSQL.




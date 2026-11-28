# Stratum Hunter

A Windows desktop tool for **Elite Dangerous: Odyssey** that plans a route of
systems worth visiting and ranks the planets in them by how likely they are to
carry **Stratum Tectonicas**.

It is a single-file PySide6 application. There is no server to run, no database
to create and nothing to download before the first route: the app talks to the
public Spansh API, reads your own Elite Dangerous journal files (read-only) and
trains a small logistic model on the find counts you type in after a trip.

The app only reads journal files and public APIs. It does not read game memory,
inject input, automate hotkeys or touch the game's files.

## What it does

* **Builds a tour, not just a corridor.** From a start system it opens rings of
  two jumps' width, keeps the systems that hold landable high-metal-content
  worlds with a thin CO₂ / SO₂ / NH₃ atmosphere, and picks the ten best stops
  around the start. Ring after ring is searched outward until ten stops exist or
  the search budget runs out.
* **Ranks planets, not just systems.** Every candidate body gets a probability
  from either a hand-built prior or a model trained on your own labels. A
  separate top-10 view ranks the ten best bodies of the whole tour.
* **Refuses the bubble.** A start closer than 3000 light years from Sol is
  rejected with an explanation instead of producing a weak route.
* **Learns from the journal.** Scans, DSS results and `ScanOrganic Analyse`
  events become positive, negative or `unknown` labels; a candidate model is
  published only behind an explicit confirmation and a time holdout.
* **Shows honestly empty states.** Missing data reads as "no data", never as a
  dash or a demo number. The offline demo adapters are used only when a page is
  opened without a live runtime.

## The seven pages

| Page | What it does |
| --- | --- |
| **Маршрут** (Route) | Start system with autocompletion and a jump-range field, `Рассчитать` / `Отмена`. A ring gauge shows tour progress: the number is always drawn as `N%` (so `0%` stays `0%`, never a dash), the status word under it is `В ПУТИ` for 1–99% and `ГОТОВО` at 100%, and there is no status word at 0%. The next system is copied to the clipboard. Cards: ship (hull, range, fuel), Seed envelopes (204 positives), Results with three tabs — `Системы`, `Топ-10 планет`, `Проверочная остановка` — plus sorting, `Экспорт CSV`, `Скопировать топ-10`, `Карточка тела` (button or double-click) and `Проверить дообучение`. An arrival card appears when the journal reports a new visit and offers `Разобрать` / `Не сейчас`. |
| **Нейтрон** (Neutron) | Start and destination system, jump range, `Использовать нейтронные звёзды`. Totals and a jump table built from the Spansh generic plotter. Jump range is validated locally (1–200 ly) before a job is queued. |
| **Терраформ** (Terraform) | Radius search over the game's own `terraforming_state` flag: start system, radius, result limit, body subtype, landing filter and a local arrival-distance ceiling. Body list with selection. |
| **Колонии** (Colonization) | Claimable systems inside the game's 15 ly rule: anchor system, result limit, branch extension (`Продолжить ветку` / `Новая ветка`), claim rules, anchor stations and candidates. A hop over 15 ly is refused by the domain object, not by the screen. |
| **Статистика** (Stats) | Current session, credits earned (`За сессию`, `Первая находка ×5`, `За 30 дней`, `Лучший день`), the 30-day series from `observations.jsonl`, the per-stratum price and `Новая сессия`. |
| **Обучение** (Training) | Model mode and readiness, three tabs — `Дообучение`, `Смещение`, `Противоречия`. `Пересчитать отчёт`, `Сбросить модель`, `Откатить модель`, `Файл наблюдений…`, the `IPS-веса (P2)` switch and the gated `Применить` button. Apply stays disabled because of a data gate (fewer than 20 labels, empty holdout), not because of a stub. |
| **Настройки** (Settings) | The real persisted `settings.json`: source (Spansh API or local SQLite), search defaults, workspace mode, neutron, colonization, data, interface/theme, narration, game journal and terraform sections. `Сохранить настройки`, `Статусы сервисов…`, `Найти автоматически`, `Перечитать`. The narration card picks one of two pre-recorded voices (Дмитрий / Светлана); nothing is synthesised at runtime, so the game session never waits for a network call. |

Application window title: `Stratum Hunter 0.1.0` (the version comes from
`stratum_desktop.__version__`). There is one window, one runtime and one shared
`SettingsStore`; a theme change rebuilds the shell while keeping the current
page, typed numbers and calculated results.

## Requirements

Verified on this machine:

* Windows;
* Python **3.14.7** (`desktop\.venv`);
* PySide6 **6.12.0**, httpx **0.28.1**;
* pytest **9.2.0**, PyInstaller **6.22.3** (development tools, not runtime).

`desktop\requirements.txt` lists only the runtime dependencies (`httpx`,
`PySide6`); `pytest`, `mypy` and PyInstaller are installed separately.

## Run from source

```powershell
cd desktop
py -3.14 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt pytest
.\.venv\Scripts\python.exe -m stratum_qt --selftest   # PASS (21/21), exit 0
.\.venv\Scripts\python.exe -m stratum_qt              # the window
```

`python run_desktop.py` (also from `desktop`) is the same entry point; it exists
because `stratum_qt/__main__.py` uses package-relative imports and therefore
cannot be handed to PyInstaller as a plain script. `python run_qt.py` works from
the repository root, because it inserts `desktop` into `sys.path` first.

`cd desktop` matters: from the repository root `python -m stratum_qt` fails with
`No module named stratum_qt`.

`--selftest` builds the whole window offscreen, walks a synthetic route through
the deterministic fake galaxy, fits the model on synthetic labels and switches
both themes. It writes a report and returns an exit code instead of showing a
window, which is what makes the packaged EXE checkable. Same flags on the
packaged binary:

```powershell
.\dist\StratumHunter.exe --selftest --selftest-report .\selftest.txt
```

Other flags: `--version` (prints `0.1.0`). A crash is appended with its full
traceback to `error.log` in the data directory before the error dialog appears.

## Build the EXE

```powershell
cd desktop
powershell.exe -NoProfile -ExecutionPolicy Bypass -File .\build_exe.ps1 `
    -Python .\.venv\Scripts\python.exe
```

The script runs `pytest`, then PyInstaller (`--onefile --windowed`, seed data
bundled, `tkinter` and `_tkinter` excluded), then the packaged `--selftest` and
fails the build on any non-zero exit. `-SkipTests` skips the pytest step only.

`desktop\dist\` is in `.gitignore`, so the binary is rebuilt, never committed.

> **The `dist\StratumHunter.exe` currently in this working tree is stale.**
> It is 18.37 MB, dated 2026-11-18, SHA256
> `624B548E09E6C19B2681035D1B263F1F3AAF257FE6DD87A2CA80FC8E67C403E5`, and the
> `dist\selftest-final.txt` next to it reports `PASS (18/18)` — a pre-Qt (Tk)
> build with 18 checks instead of the current 21. Rebuild it with
> `build_exe.ps1` before handing it to anyone. See `HANDOFF.md` §1 and §4.

## Where the data lives

Everything the app writes goes into one directory, `%APPDATA%\StratumHunter` on
Windows (falling back to `~\.stratumhunter` elsewhere). `STRATUM_DATA_DIR`
overrides the location; the tests and `--selftest` rely on that, so neither ever
touches your real profile.

| Path | Contents |
| --- | --- |
| `settings.json` | what the settings page shows; read as `utf-8-sig`, written atomically through a temp file; a malformed file never prevents startup — every field is coerced separately and problems are reported as warnings |
| `model.json` | the active model: `feature_names`, `weights`, metrics, calibration block |
| `models/` | immutable copies of published model versions, so the active file can be rolled back |
| `model-rollbacks.jsonl` | append-only log of rollbacks (versions, hashes, Brier/AUC) |
| `observations.jsonl` | one line per system whose find count was entered |
| `feedback.jsonl` | journal-backed labelling history (schema v2) |
| `surprise-reviews.jsonl` | append-only verdicts on contradictions |
| `stats.json` | session counters and the per-stratum price |
| `ships.json` | hulls discovered in the journal, on top of the built-in roster |
| `cache/` | Spansh responses (default TTL 7 days), so a repeated route is instant |
| `error.log` | tracebacks from unhandled exceptions |

The whole directory can be backed up or deleted; the app recreates it. On this
machine it currently holds only `settings.json`, `cache\` and `error.log`, which
is expected: no trip has been replayed here, so no labels, no `model.json` and
no `stats.json` exist yet.

## Journal access is read-only

This is a hard rule, not a preference:

* the app **never writes into the game folder**. Journals are opened in binary
  read mode (`"rb"`), and the feedback and review stores refuse outright to
  write to a path inside `Saved Games` — the domain raises an error rather than
  silently relocating;
* everything the app produces lands in `%APPDATA%\StratumHunter`, never next to
  the journal;
* the empty journal directory in settings means "use the standard `Saved Games`
  location" — the game writes there, and OneDrive can move that folder out of
  the profile, so the setting exists for that case. `Найти автоматически`
  probes the standard places;
* DSS scanning stays manual. The app reads the results the commander produced;
  it does not scan for you, and "number of signals after FSS" is deliberately
  not a feature.

## Tests and self-test

```powershell
cd desktop
.\.venv\Scripts\python.exe -m pytest
.\.venv\Scripts\python.exe -m stratum_qt --selftest
$env:QT_QPA_PLATFORM = "offscreen"
.\.venv\Scripts\python.exe -m pytest tests\test_qt_pages.py
```

* `pytest` — **922 tests** across `desktop\tests` (41 files); expected result
  `922 passed`, exit 0.
* `python -m stratum_qt --selftest` — **PASS (21/21)**, exit 0.
* `tests\test_qt_pages.py` — 39 of those tests; window tests get a temporary
  `STRATUM_DATA_DIR`, a temporary `SettingsStore` and an empty journal reader,
  so they never open your real profile.

`QT_QPA_PLATFORM=offscreen` is fine for tests but renders glyphs as tofu — for a
visual screenshot use the native Windows platform plugin.

`mypy` is **not installed** in `desktop\.venv`, even though
`desktop\pyproject.toml` configures it under `[tool.mypy]`. Type checking has not
been run since the Qt rewrite, so treat it as unruns, not as passing.

## Repository layout

```text
StratumHunter/                       repository root
├── desktop/                         the shipped product
│   ├── stratum_desktop/             domain, no UI (33 modules)
│   │   ├── galaxy.py                Spansh API client, SQLite backend, disk cache
│   │   ├── planner.py               tour, corridor, candidate collection, top-10
│   │   ├── filter.py                the static candidate predicate and tier
│   │   ├── model.py                 features, prior, IRLS logistic fit, CV, report
│   │   ├── learning.py              observations -> training labels
│   │   ├── journal.py               incremental JournalReader, parser, autodiscovery
│   │   ├── feedback.py              journal evidence, plan snapshots, feedback.jsonl
│   │   ├── labeling.py              labels, coverage, LABEL_VERSION
│   │   ├── publication.py           dataset, time holdout, readiness, thresholds
│   │   ├── state.py                 AppPaths, ModelStore, publish and rollback
│   │   ├── active.py                verification stop, uncertainty
│   │   ├── bias.py                  propensity and the IPS report
│   │   ├── reviews.py               surprise-reviews.jsonl, six resolutions
│   │   ├── settings.py              Settings, SettingsStore, data directory
│   │   ├── theme.py                 palettes and contrast, shared by Qt and tests
│   │   ├── bubble.py                the 3000 ly rule around Sol
│   │   ├── fake_galaxy.py           deterministic galaxy for the self-test
│   │   ├── ships.py                 hull roster, no Tk
│   │   ├── neutron.py, terraform.py, colonization.py, arrival.py, ...
│   │   └── data/
│   │       ├── seed_positives.jsonl 204 confirmed finds
│   │       ├── rule_pack.json       the versioned branch rule pack
│   │       └── seed_provenance.json provenance passport of the seed
│   ├── stratum_qt/                  PySide6 shell (24 modules)
│   │   ├── __main__.py              CLI: --selftest, --selftest-report, --version
│   │   ├── window.py                main window, PAGES, shared StratumRuntime
│   │   ├── runtime.py               StratumRuntime: Spansh, journal, jobs, stores
│   │   ├── job_page.py              shared progress/failed/cancel scaffolding
│   │   ├── route_page.py            the accepted template page
│   │   ├── neutron_page.py, terraform_page.py, colonization_page.py
│   │   ├── stats_page.py, training_page.py, settings_page.py
│   │   ├── body_card.py             non-modal body card
│   │   ├── services_dialog.py       non-modal service availability window
│   │   ├── data.py                  offline snapshot and ship options for tests
│   │   ├── demo.py                  offline adapters, only for runtime=None
│   │   ├── chrome.py, widgets.py, cards.py, models.py, forms.py
│   │   ├── page_shell.py            PageScroll: two columns above 1100 px
│   │   ├── theme.py                 palette and QSS
│   │   └── selftest.py              21 checks, bundled into the EXE
│   ├── tests/                       pytest suite (41 files, 922 tests)
│   ├── tools/
│   │   ├── make_seed.py             build the seed from the finds dataset
│   │   └── route_accuracy_report.py build the route accuracy report
│   ├── build_exe.ps1                pytest + PyInstaller + packaged self-test
│   ├── conftest.py                  puts desktop/ on sys.path for pytest
│   ├── pyproject.toml               package metadata, pytest and mypy config
│   ├── requirements.txt             httpx + PySide6
│   ├── run_desktop.py               entry point used by PyInstaller
│   ├── run_qt.py                    launcher that works from the repo root
│   └── README.md                    the desktop user guide (Russian)
├── docs/
│   ├── architecture.md              architecture, algorithms, invariants, gaps
│   ├── ui-composition.md            page composition and the Qt migration record
│   ├── roadmap.md                   stage status
│   ├── learning-loop.md             the feedback loop and label rules
│   ├── live-analysis.md             findings of the live tour
│   ├── mode-stage1-plan.md          modes M-1..M-5
│   ├── seed-provenance.md           where the 204 seed finds came from
│   ├── center-route.md/.json        the route to Sagittarius A*
│   ├── stage-1-route.md/.json       stage 2 route sheets
│   ├── route-accuracy.html          static route accuracy report
│   └── adr/                         0001-modular-monolith.md, 0002-multi-mode-workspaces.md
├── server/                          legacy galaxy API (not used by the app)
├── client/                          placeholder from the server phase
├── shared/                          placeholder from the server phase
├── sandbox/singularity/             unrelated research sandbox
├── HANDOFF.md                       resume point, environment notes, file map
└── README.md                        this file
```

## Legacy / not active

These trees are **not** part of the shipped product and are not built or tested
by the desktop commands above. They are kept so the layout stays honest about
where the project came from.

| Path | What it is | Status |
| --- | --- | --- |
| `server/` | An earlier server-side design: FastAPI app, PostgreSQL schema, a streaming loader for the Spansh `galaxy.json.gz` dump, a JWT/API-key layer, an Inara push endpoint and a `pretraining/` loop (`server/app/pretraining/`, v0.2.0 in `server/pyproject.toml`). It has its own `server/tests` and `server/scripts/phase0_gate.py`. | **Not used by the desktop app.** The app talks to Spansh directly and imports nothing from `server/`; its acceptance items (a real PostgreSQL load, `phase0_gate.py`, live Inara/EDSM) were never closed here. `docs/deploy.md`, `docs/phase0.md` and `docs/pretraining.md` document this tree, not the EXE. |
| `client/` | A placeholder README left over from that design ("journal parser, local SQLite state, API client and the in-game overlay", "intentionally not implemented in phase 0"). | Stub. The journal parser, SQLite state and UI all shipped in `desktop/` instead. |
| `shared/` | A single `__init__.py` whose docstring calls itself "shared constants and models used by server and client". | Empty stub; nothing imports it. |
| `sandbox/singularity/` | A separate research sandbox about what the limit of applicability of a classical description means in GR. Its own README says it does not belong to Stratum Hunter. | Unrelated, self-contained, imports nothing from the other trees. |

The old root README used to describe a "phase 0.2" with a PostgreSQL schema, a
`galaxy.json.gz` loader and FastAPI endpoints, and claimed that "phases 1..6 are
not implemented yet". That described the `server/` branch. The desktop app is
what exists: the tour planner, the model, the journal loop and the seven pages
all live in `desktop/`.

## Verification status of this document

Everything above about the desktop app was checked on this working tree on
2026-11-27: Python, PySide6, httpx, pytest and PyInstaller versions were read
from `desktop\.venv`; `python -m stratum_qt --version` and
`python -m stratum_qt --selftest` were executed; the test count came from
`pytest --collect-only`; the `dist\` binary was inspected with `Get-Item` and
`Get-FileHash`; every path in the layout tree was listed on disk.

Two things are deliberately *not* claimed: the full test suite was **not run**
for this documentation pass (other work was touching the tree at the same time),
and the `dist\` binary was **not** run. `HANDOFF.md` tracks the remaining
unverified item — starting the rebuilt EXE on a machine without Python.

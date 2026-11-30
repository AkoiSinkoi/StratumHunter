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

## The pages

Six of the eight are offered by the rail; two are built and tested but hidden by
default, because they are not finished (see below). The **Интерфейс** card in
settings has a `Показывать незавершённые страницы` switch that offers them
anyway: hiding a page with no way to reach it makes the reason invisible and the
work unverifiable, so the build keeps them behind a setting instead of removing
them.

| Page | What it does |
| --- | --- |
| **Маршрут** (Route) | Start system with autocompletion and a jump-range field, `Рассчитать` / `Отмена`. A ring gauge shows tour progress: the number is always drawn as `N%` (so `0%` stays `0%`, never a dash), the status word under it is `В ПУТИ` for 1–99% and `ГОТОВО` at 100%, and there is no status word at 0%. The current stop follows the journal: when a jump lands on the next system of the route, the page advances by itself and copies the following system to the clipboard, so nothing has to be typed into the galaxy map. A jump to a route system that is not adjacent moves there without claiming the next stop, and a jump off the route changes nothing. Cards: ship (hull, range, fuel), Seed envelopes (204 positives), Results with three tabs — `Системы`, `Топ-10 планет`, `Проверочная остановка` — plus sorting, `Экспорт CSV`, `Скопировать топ-10`, `Карточка тела` (button or double-click) and `Проверить дообучение`. An arrival card appears when the journal reports a new visit and offers `Разобрать` / `Не сейчас`. |
| **Нейтрон** (Neutron) | Start and destination system, jump range, `Использовать нейтронные звёзды`. Totals and a jump table built from the Spansh generic plotter. Jump range is validated locally (1–200 ly) before a job is queued. |
| **Терраформ** (Terraform) | Radius search over the game's own `terraforming_state` flag: start system, radius, result limit, body subtype, landing filter and a local arrival-distance ceiling. Body list with selection. |
| **Колонии** (Colonization) — **hidden** | Claimable systems inside the game's 15 ly rule: anchor system, result limit, branch extension (`Продолжить ветку` / `Новая ветка`), claim rules, anchor stations and candidates. A hop over 15 ly is refused by the domain object, not by the screen. Hidden because the logistics block cannot state a tonnage: the market rows in the data carry no supply or demand, and inventing one would be worse than leaving the page out. |
| **Добыча** (Mining) — **hidden** | Two modes. *Rings* lists what Spansh says each ring holds, by mineral, so a `MetalRich` ring can be chosen for Monazite before the jump. *Surface* counts planetary mining locations per body and says plainly that the mineral inside is unknown until the commander lands. A third card reports the commander's own limpet readings: how often a core follows a core, and how many limpets each ring cost per core found. Hidden because only the ring mode is exact; the surface mode reports a count and nothing more. |
| **Статистика** (Stats) | Current session, credits earned (`За сессию`, `Первая находка ×5`, `За 30 дней`, `Лучший день`), the 30-day series from `observations.jsonl`, the per-stratum price and `Новая сессия`. |
| **Обучение** (Training) | Model mode and readiness, three tabs — `Дообучение`, `Смещение`, `Противоречия`. `Пересчитать отчёт`, `Сбросить модель`, `Откатить модель`, `Файл наблюдений…`, the `IPS-веса (P2)` switch and the gated `Применить` button. Apply is disabled until a candidate passes the time holdout; it is not a stub. |
| **Настройки** (Settings) | The real persisted `settings.json`: source (Spansh API or local SQLite), search defaults, workspace mode, neutron, colonization, data, interface/theme, game journal, terraform and updates. `Сохранить настройки`, `Статусы сервисов…`, `Найти автоматически`, `Перечитать`, plus `Проверить обновления` / `Скачать и установить`. |

Application window title: `Stratum Hunter 0.2.9` (the version comes from
`stratum_desktop.__version__`). There is one window, one runtime and one shared
`SettingsStore`; a theme change rebuilds the shell while keeping the current
page, typed numbers and calculated results.

## What does not work yet

Named here rather than left to be discovered, because a public README should not
promise what the build does not do:

- **The tour falls back to the commander's own scans.** On the frontier the
  catalogue holds no bodies at all: a system where the commander scanned 35
  worlds answers `/bodies/search` with zero rows, so a route built from Spansh
  finds no candidates and reports nothing. The journal already carries every
  figure the gate needs, so when the catalogue comes back empty the tour scores
  the scanned bodies instead and says so. Two unit bugs surfaced when this was
  first wired up and are fixed: the journal writes `High metal content body`
  where the catalogue writes `world`, and `SurfaceGravity` arrives in m/s² while
  every window is in g.
- **A core asteroid cannot be predicted before the limpet.** The game writes
  `MotherlodeMaterial` only in `ProspectedAsteroid`, the event the prospector
  limpet produces; the pulse wave analyser writes nothing at all. Checked against
  422 journals and six community projects: no legal channel publishes it earlier.
  What the build does instead is measured, not guessed: it counts how often a
  core follows a core in the commander's own journals (54.2 % of neighbouring
  pairs against 28.2 % expected under permutation, p < 0.01) and how many
  limpets each ring cost per core found. `tools/core_dataset.py` exists to build
  the labelled screen dataset that a future detector would need — it is a
  collector, not a detector.
- **Two pages are hidden, not finished.** `Колонии` and `Добыча` exist, compile
  and are covered by tests, but the rail does not offer them: the colonisation
  logistics cannot state a tonnage and the mining surface mode cannot name a
  mineral. Set `MainWindow.HIDE_INCOMPLETE = False` to see them while working on
  them.
- **Narration is inert.** The settings card offers a voice and 44 recorded
  phrases (two voices) ship inside the EXE, but nothing plays them:
  `narrator.py` and `player.py` do not exist. The choice is saved and has no
  effect.
- **First-footfall detection is indirect.** EDDN does not publish
  `WasFootfalled` — the field exists only in the local journal — so the tour
  filters on what can be proven instead: a detailed scan already in the
  catalogue, a biology sample submitted to the codex, and the commander's own
  journal history. A body where somebody landed without scanning still looks
  free.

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

Other flags: `--version` (prints `0.2.9`). A crash is appended with its full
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

The build stamps the commit it came from into the executable, and the settings
card shows it (version and build). That is what the updater compares: a
hand-written version number alone cannot tell two builds of the same version apart. A
build made with uncommitted changes says `dirty`, so a stamped build is never
mistaken for a released one.

## Updating

The repository is public, so the app needs no token. **Настройки → Обновления**
offers `Проверить обновления` (reads the newest GitHub release) and
`Скачать и установить` (downloads the released `.exe`, verifies its size and the
SHA256 the release publishes, then replaces itself and restarts).

The swap needs a frozen build: Windows locks a running executable, so a small
detached helper waits for the process to exit, moves the new file over the old
one and starts it again. Running from source refuses the swap instead of
overwriting `python.exe`.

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

* `pytest` — **1102 tests** across `desktop\tests` (52 files); expected result
  `1102 passed`, exit 0.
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
│   ├── tests/                       pytest suite (52 files, 1102 tests)
│   ├── tools/
│   │   ├── make_seed.py             build the seed from the finds dataset
│   │   ├── route_accuracy_report.py build the route accuracy report
│   │   └── core_dataset.py          label screen frames with journal cores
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
│   ├── external-data-sources.md     why each outside source exists
│   ├── mode-stage1-plan.md          modes M-1..M-5
│   ├── seed-provenance.md           where the 204 seed finds came from
│   ├── pretraining.md               the Spansh genus corpus
│   ├── deploy.md, phase0.md         the legacy server tree
│   └── adr/                         0001-modular-monolith.md, 0002-multi-mode-workspaces.md,
│                                    0003-spansh-genus-labels.md, 0004-voice-narrator.md
├── server/                          legacy galaxy API (not used by the app)
├── client/                          placeholder from the server phase
├── shared/                          placeholder from the server phase
└── README.md                        this file
```

## What is not in this repository

Working notes that used to live here were moved to the **private** repository
`AkoiSinkoi/StratumHunter-private` on 2026-11-29 and cut from this repository's
history with `git filter-repo`. They are not linked: from a public README a link
to a private repository is a 404 for everyone.

| Document | Why it is private |
|---|---|
| `HANDOFF.md` | machine state, drive layout, profile paths |
| `docs/live-analysis.md` | the commander's own tours, with system coordinates |
| `docs/center-route`, `docs/stage-1-route`, `docs/stage-2-route`, `docs/tour-*` | route sheets and tour results |
| `docs/route-accuracy.html` and its `-facts`/`-status` scripts | built from those tours |
| `docs/todo.md`, `docs/open-issues.md` | live work state |
| `docs/edsm-traffic.md`, `docs/eddn-odyssey.md`, `docs/model-vs-prior.md`, `docs/signature-logic-review.md`, `docs/neutrondancer-review.md`, `docs/srvsurvey-review.md` | research notes tied to those tours |
| `transfer/` | a setup pack containing absolute paths of the owner's machine |
| `sandbox/singularity/` | unrelated research sandbox, not part of the product |

`.gitignore` lists every one of them, so a stray copy cannot drift back in.


## Legacy / not active

These trees are **not** part of the shipped product and are not built or tested
by the desktop commands above. They are kept so the layout stays honest about
where the project came from.

| Path | What it is | Status |
| --- | --- | --- |
| `server/` | An earlier server-side design: FastAPI app, PostgreSQL schema, a streaming loader for the Spansh `galaxy.json.gz` dump, a JWT/API-key layer, an Inara push endpoint and a `pretraining/` loop (`server/app/pretraining/`, v0.2.0 in `server/pyproject.toml`). It has its own `server/tests` and `server/scripts/phase0_gate.py`. | **Not used by the desktop app.** The app talks to Spansh directly and imports nothing from `server/`; its acceptance items (a real PostgreSQL load, `phase0_gate.py`, live Inara/EDSM) were never closed here. `docs/deploy.md`, `docs/phase0.md` and `docs/pretraining.md` document this tree, not the EXE. |
| `client/` | A placeholder README left over from that design ("journal parser, local SQLite state, API client and the in-game overlay", "intentionally not implemented in phase 0"). | Stub. The journal parser, SQLite state and UI all shipped in `desktop/` instead. |
| `shared/` | A single `__init__.py` whose docstring calls itself "shared constants and models used by server and client". | Empty stub; nothing imports it. |

The old root README used to describe a "phase 0.2" with a PostgreSQL schema, a
`galaxy.json.gz` loader and FastAPI endpoints, and claimed that "phases 1..6 are
not implemented yet". That described the `server/` branch. The desktop app is
what exists: the tour planner, the model, the journal loop and the eight pages
all live in `desktop/` — six of them offered, two hidden until they are finished.

## Verification status of this document

Everything above about the desktop app was checked on this working tree on
2026-11-29: Python, PySide6, httpx, pytest and PyInstaller versions were read
from `desktop\.venv`; `python -m stratum_qt --version` and
`python -m stratum_qt --selftest` were executed; the test count came from
`pytest --collect-only`; the `dist\` binary was rebuilt with `build_exe.ps1`,
inspected with `Get-FileHash`, and its packaged `--selftest` was run.

The one item still not verified: starting the built EXE on a machine **without**
Python.

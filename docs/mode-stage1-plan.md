# Первый этап: `ModeSpec` и нейтронный режим

**Дата**: 2026-11-18
**Статус**: closed; M-1…M-5 выполнены; Tk снят на этапе 7
**Связанные документы**: `docs/adr/0002-multi-mode-workspaces.md`,
`docs/roadmap.md`, `docs/learning-loop.md`, `HANDOFF.md`

> **Историческая записка.** План писался под Tk. M-1…M-5 перенесены в Qt на
> этапах паритета, Tk-модули удалены на этапе 7. Актуальные страницы —
> `desktop/stratum_qt/neutron_page.py`, `terraform_page.py`,
> `colonization_page.py`, `settings_page.py`.

## 1. Цель

Ввести в приложение понятие режима и довести до рабочего состояния один новый
режим — нейтронный маршрут. Stratum при этом остаётся ровно таким, какой он
сейчас: те же поля, те же правила, те же тесты.

Этап считается успешным, если:

- режим хранится в настройках и переключается без перезапуска;
- у нейтронного режима есть свой экран, свои поля и своя таблица;
- нейтроны можно включить и выключить, и это меняет маршрут;
- цель маршрута — минимум прыжков; отдельной «быстрой» цели нет;
- Terraform и Colonization присутствуют в реестре; Terraform с M-4 открывает
  рабочий поиск тел, Colonization с M-5 — поиск свободных систем, ветку и
  честную логистику, а не пустой экран и не выдуманные результаты;
- настройки режима сохраняются и читаются после перезапуска;
- Stratum не меняет поведение и не получает нейтронных правил.

## 2. Что не входит в нейтронную часть

- Реальная цепочка колонизации, порты, товары и логистика.
- Полный `Loadout` из журнала и точная модель FSD.
- Извлечение общего `RouteShell` из `tabs_route.py`.

Реальный поиск терраформируемых планет был отдельной задачей M-4 и закрыт
2026-11-18; нейтронный экран его не касается.
- Пересборка EXE.
- Новый профиль импорта локальной базы.
- Инъекции FSD, флот-носитель, несколько целей, промежуточные точки.
- Петля дообучения на журнальных метках — отдельный этап L в
  `docs/learning-loop.md`.

`RouteShell` остаётся целью архитектуры, но на этом этапе опасен: перенос
40 КБ рабочего `tabs_route.py` ради одного нового экрана даст больше риска,
чем пользы. Нейтронная вкладка сразу строится по той же грамматике `Card` и
переиспользует `ScrollTable`, `ProgressLine`, `SuggestEntry`; общий каркас
выделяется, когда появится третий маршрутный экран.

## 3. Исходное состояние

- `desktop/stratum_desktop/app.py` — реестр страниц `_pages`, воркер маршрута,
  очередь `_queue`, `_collect_settings`, `_restore_form`, `_set_busy`,
  `_rebuild_ui`.
- `desktop/stratum_desktop/settings.py` — плоский `Settings`, безопасный
  `coerce`, `SettingsStore`.
- `desktop/stratum_desktop/schema.py` — версия 1, миграций ещё нет.
- `desktop/stratum_desktop/tabs_route.py` — экран Stratum и таблицы.
- `desktop/stratum_desktop/galaxy.py` — `ApiGalaxy.plot_route` (простой
  `/api/route`) и `find_system`.
- `desktop/stratum_desktop/journal.py` — `Loadout` уже даёт `MaxJumpRange`,
  `FuelCapacity`, `FuelLevel`, `MaxFuel`; полного набора FSD-параметров нет.
- `desktop/stratum_desktop/widgets.py` — `Card`, `ScrollTable`, `ProgressLine`,
  `SuggestEntry`, `CardTabs`.
- P1-2 зелёный: 573 теста, `mypy stratum_desktop` чистый, `--selftest` 18/18.

## 4. Решения этапа

### 4.1. `modes.py`: чистый реестр

Новый модуль `desktop/stratum_desktop/modes.py` не импортирует Tk, httpx и
`app.py`.

```python
ModeKey = Literal["stratum", "neutron", "terraform", "colonization"]
Objective = Literal["min_jumps"]

@dataclass(frozen=True, slots=True)
class RouteOptions:
    use_neutron: bool = True
    objective: Objective = "min_jumps"
    range_ly: float = 20.0
    efficiency: int | None = None
    use_injections: bool = False

@dataclass(frozen=True, slots=True)
class ModeSpec:
    key: ModeKey
    title: str
    page: str
    needs_destination: bool
    needs_ship: bool
    uses_route_options: bool
    settings_section: str

MODE_SPECS: dict[ModeKey, ModeSpec] = {...}
```

Значения:

| `key` | `title` | `page` | `needs_destination` | `uses_route_options` |
|---|---|---|---|---|
| `stratum` | Stratum | `route` | нет | нет |
| `neutron` | Нейтронный маршрут | `neutron` | да | да |
| `terraform` | Терраформируемые | `terraform` | нет | нет |
| `colonization` | Колонизация | `colonization` | нет | нет |

`mode_spec(value)` принимает любое значение из JSON: известный ключ возвращает
`ModeSpec`, неизвестный — `stratum` и текст проблемы. Это единственное место,
где решается, что считать режимом.

`RouteOptions.__post_init__` проверяет:

- `range_ly` — конечное число `> 0`;
- `objective` — только `min_jumps`;
- `efficiency` — либо `None`, либо `0..100`;
- `use_injections` в первом этапе всегда `False` (поле есть, UI его не
  показывает).

`profile_for_range(range_ly)` живёт не в `modes.py`, а в `neutron.py`: это
модель корабля, а не реестр режимов.

### 4.2. Настройки и схема

В `Settings` добавляются поля:

```python
mode: str = "stratum"
neutron_start_system: str = ""
neutron_end_system: str = ""
neutron_jump_range: float = 20.0
neutron_use_neutron: bool = True
neutron_objective: str = "min_jumps"
neutron_use_injections: bool = False
```

Почему не переиспользовать `jump_range` и `start_system`:

- `jump_range` уже принадлежит Stratum; менять его из нейтронного экрана
  значит менять чужой режим;
- `start_system`/`end_system` — поля Stratum, где цель пока декоративная;
- у нейтронного маршрута цель обязательна, и её нельзя терять при
  переключении режима.

`Settings.coerce`:

- `mode` проверяется через `mode_spec`; неизвестное значение — warning и
  `stratum`;
- `neutron_jump_range` — число `1..200`;
- `neutron_objective` — только `min_jumps`, иначе warning и значение по
  умолчанию;
- `neutron_use_neutron`/`neutron_use_injections` — строгие bool; строка
  `"true"` не должна молча становиться `True`.

`schema.py`:

- `CURRENT_SCHEMA_VERSION = 2`;
- `_MIGRATIONS[1]` заполняет новые поля:
  `mode="stratum"`, `neutron_jump_range=payload.get("jump_range", 20.0)`,
  `neutron_use_neutron=True`, `neutron_objective="min_jumps"`,
  `neutron_use_injections=False`, стартовые системы пустые;
- старый файл `schema_version: 1` читается, следующий `save` пишет 2;
- файл с `schema_version: 3` по-прежнему отказывается читаться.

Тест миграции обязателен: старый `settings.json` с `jump_range: 78` должен
получить `neutron_jump_range: 78`, а не 20.

### 4.3. Модель корабля

`neutron.py` содержит `ShipProfile` и `profile_for_range`:

```python
@dataclass(frozen=True, slots=True)
class ShipProfile:
    fuel_power: float = 2.5
    fuel_multiplier: float = 0.012
    optimal_mass: float = 1600.0
    base_mass: float = 400.0
    tank_size: float = 32.0
    internal_tank_size: float = 0.63
    reserve_size: float = 0.5
    max_fuel_per_jump: float = 8.0
    range_boost: float = 0.0
    cargo: int = 0
    supercharge_multiplier: float = 4.0
```

Калибровка проверена живьём на Sol → VY Canis Majoris:

| `optimal_mass` | Первый прыжок |
|---:|---:|
| 1200 | 37,5 св. лет |
| 1600 | 49,6 св. лет |
| 2400 | 74,3 св. лет |
| 3200 | 99,5 св. лет |

Зависимость практически линейная, поэтому:

```python
REFERENCE_RANGE = 49.6
REFERENCE_OPTIMAL_MASS = 1600.0

def profile_for_range(range_ly: float) -> ShipProfile:
    mass = REFERENCE_OPTIMAL_MASS * (range_ly / REFERENCE_RANGE)
    return ShipProfile(optimal_mass=mass)
```

Это не «настоящий» FSD, а предсказуемая модель «дальность + множитель»:
пользователь задаёт свою максимальную дальность, плоттер получает корабль,
который в среднем прыгает примерно на неё. Тест фиксирует допуск: первый
прыжок для 50 и 78 св. лет отличается от запрошенного не более чем на 10 %.
Когда появится `Loadout`, `profile_for_range` заменяется точным профилем, а
`RouteOptions` не меняется.

### 4.4. `galaxy.py`: только точный плоттер

Добавляется метод:

```python
def generic_route(
    self,
    source: int,
    destination: int,
    ship: ShipProfile,
    options: RouteOptions,
    *,
    cancel: object | None = None,
    timeout: float = 600.0,
    poll_interval: float = 2.0,
) -> dict[str, Any] | None:
    ...
```

Контракт:

- `POST {base_url}/generic/route`, `data=` (форма, не JSON);
- поля: `source`, `destination` (id64), `use_supercharge` (`1`/`0`),
  `is_supercharged=0`, `use_injections=0`, `use_injections_when_required=0`,
  `exclude_secondary=0`, `refuel_every_scoopable=1`, `fuel_power`,
  `fuel_multiplier`, `optimal_mass`, `base_mass`, `tank_size`,
  `internal_tank_size`, `reserve_size`, `max_fuel_per_jump`, `range_boost`,
  `ship_build=""`, `max_time=0`, `cargo=0`, `algorithm=optimistic`,
  `supercharge_multiplier=4`, `injection_multiplier=2`;
- `job` из ответа; опрос `GET /results/{job}`;
- успех — `payload["result"]` — словарь с `jumps`; метод возвращает этот
  словарь, разбор делает `neutron.py`;
- отмена — `None`;
- таймаут — `GalaxyError` с текстом, сколько ждали;
- `status in {"error", "failed"}` — `GalaxyError` с `state` или внятным
  текстом;
- HTTP-ошибка — `GalaxyError`, **без** молчаливого перехода на простой
  маршрут;
- кэш `DiskCache` категории `generic_route`; ключ включает id64 старта и
  цели, `use_neutron`, `range_ly`, версию профиля и `objective`.

`plot_route` остаётся для Stratum. В его docstring добавляется правка:
`supercharge` уходит в `use_supercharge`, но простой плоттер этот параметр
игнорирует; для нейтронного режима использовать `generic_route`.

### 4.5. `neutron.py`: разбор и модель результата

```python
@dataclass(frozen=True, slots=True)
class NeutronJump:
    system: SystemRef
    distance_ly: float
    distance_left_ly: float
    fuel_in_tank: float
    fuel_used: float
    has_neutron: bool
    is_scoopable: bool
    must_refuel: bool
    must_inject: bool

@dataclass(frozen=True, slots=True)
class NeutronRoute:
    start: SystemRef
    end: SystemRef
    jumps: tuple[NeutronJump, ...]
    total_ly: float
    total_jumps: int
    neutron_count: int
    refuel_count: int
```

`route_from_payload(payload, destination_id64)`:

- берёт `payload["jumps"]`, требует минимум 2 записи;
- первая запись — старт; число прыжков — `len(jumps) - 1`;
- строки без `id64`, `name`, `x/y/z` пропускаются, но если после этого
  осталось меньше двух — ошибка;
- последняя запись должна иметь `id64 == destination_id64`, иначе
  `NeutronRouteError("Spansh вернул маршрут не до цели")`;
- `total_ly` — сумма `distance` (старт даёт 0);
- `neutron_count` — число `has_neutron`, `refuel_count` — `must_refuel`;
- `must_inject` в первом этапе только отображается, но `use_injections=0`,
  поэтому ожидается `False`; если `True` — это повод показать предупреждение,
  а не молча игнорировать.

### 4.6. `tabs_neutron.py`: экран

Вкладка `NeutronTab` строится по той же грамматике, что `RouteTab`:

1. **Карточка «Нейтронный маршрут»**
   - `Предупреждение`: «Цель обязательна; маршрут строится от старта до цели».
   - Старт — `SuggestEntry` с подсказками систем.
   - Цель — `SuggestEntry` с подсказками.
   - «Дистанция прыжка, св. лет» — поле.
   - «Использовать нейтронные звёзды» — `Checkbutton`.
   - «Цель: минимум прыжков» — read-only label (без выбора «быстрый»).
   - Кнопки «Рассчитать» и «Отмена».
   - `ProgressLine` под кнопками.
2. **Карточка «Итог»**
   - прыжков, св. лет, нейтронов, заправок, время ожидания;
   - при пустом результате — «Маршрут не рассчитан».
3. **Карточка «Прыжки»**
   - `ScrollTable` с колонками:
     `№`, `Система`, `Прыжок, св. лет`, `Осталось, св. лет`,
     `Топливо в баке`, `Нейтрон`, `Заправка`, `Инъекция`;
   - высота 360; нейтронные строки подсвечиваются;
   - двойной клик не нужен: карточки тела здесь нет.

Поля ввода и таблицы — только внутри `Card`. Шапка окна остаётся навигацией.

Методы:

```python
start_system() -> str
end_system() -> str
jump_range() -> float
use_neutron() -> bool
apply(settings: Settings) -> None
set_busy(busy: bool) -> None
set_status(text: str) -> None
set_progress(fraction: float | None, text: str) -> None
show_route(route: NeutronRoute) -> None
clear_route(text: str) -> None
```

`jump_range()` бросает `ValueError` с текстом «Дистанция прыжка должна быть
числом больше нуля», а не возвращает `0`.

### 4.7. Страница настроек

На странице настроек появляются две новые карточки; существующие карточки не
переставляются.

1. **«Режим»**
   - четыре `Radiobutton` в стиле `Card.TRadiobutton`;
   - выбранный режим сразу сохраняется и открывает свою страницу;
   - у `terraform` стоит приписка «поиск тел по terraforming_state», у
     `colonization` — «свободные системы в 15 св. годах»; заглушек больше нет.
2. **«Нейтронный маршрут»**
   - `use_neutron` (по умолчанию включено);
   - `jump_range` (по умолчанию наследует Stratum при миграции);
   - objective — read-only «Минимум прыжков»;
   - примечание: «Дальность и нейтроны можно менять и на экране режима».

Владение значениями:

- `SettingsTab` хранит **значения по умолчанию** для следующего запуска;
- `NeutronTab` хранит **текущий расчёт**;
- `_restore_form` применяет настройки к обеим вкладкам;
- `_on_neutron_calculate` копирует текущие значения `NeutronTab` в
  `Settings` и сохраняет их, чтобы следующий запуск начался с них;
- `_collect_settings` для Stratum **не читает** нейтронную вкладку, поэтому
  опечатка в нейтронном поле не блокирует расчёт Stratum;
- `_on_close` пытается сохранить текущие нейтронные значения, но при
  `ValueError` оставляет прежние.

### 4.8. `app.py`

- `current_page` инициализируется из `mode_spec(self.settings.mode).page`.
- `_pages` получает:
  `neutron` — `NeutronTab`, `terraform` — `TerraformTab`,
  `colonization` — `ColonizationTab`.
- `_page_titles` и системное меню получают новые пункты:
  «Нейтронный маршрут», «Терраформируемые», «Колонизация».
- `_collect_settings`:
  - `settings.mode` берётся у `SettingsTab`;
  - поля `neutron_*` по умолчанию — у `SettingsTab`;
  - при активной нейтронной вкладке текущие значения `NeutronTab`
    перекрывают их.
- `_restore_form`:
  - `settings_tab.apply(settings)`;
  - `route_tab` — как сейчас;
  - `neutron_tab.apply(settings)`.
- `_on_neutron_calculate`:
  - если `_busy` — выход;
  - `settings = self._collect_settings()`;
  - если `source == "database"` — `messagebox.showerror`:
    «Нейтронный маршрут строится только через Spansh API; локальная база
    для него не подходит»;
  - старт/цель не пустые и не совпадают;
  - `find_system` для обеих; если не найдена — ошибка с именем;
  - `NeutronTab.jump_range()` и `use_neutron()`;
  - `ship = profile_for_range(range_ly)`;
  - `options = RouteOptions(use_neutron=..., objective="min_jumps",
    range_ly=...)`;
  - `_cancel.clear()`, `_set_busy(True)`, `_run_started = time.monotonic()`;
  - поток: `ApiGalaxy.generic_route`, затем `route_from_payload`;
  - результат — `_post("neutron_results", route)`;
  - `GalaxyError`/`NeutronRouteError` — `_post("neutron_error", text)`;
  - отмена — `_post("neutron_cancelled", None)`;
  - `finally` — `_post("neutron_finished", None)`.
- `_drain_queue` получает отдельные kinds:
  - `neutron_progress` — `(fraction, text)` в `NeutronTab`;
  - `neutron_results` — `self.neutron_route = route; neutron_tab.show_route`;
  - `neutron_error` — `_set_busy(False)`, `neutron_tab.clear_route`,
    `messagebox.showerror("Нейтронный маршрут", text)`; **не** чистит
    таблицу Stratum;
  - `neutron_cancelled` — `_set_busy(False)`, `clear_route("Расчёт отменён")`;
  - `neutron_finished` — `_set_busy(False)`.
- `_on_cancel` дополнительно ставит статус «Отменяется...» в `NeutronTab`.
- `_set_busy` дополнительно вызывает `neutron_tab.set_busy(busy)`.
- `_tick_elapsed` обновляет прогресс нейтронной вкладки, если она активна.
- `_rebuild_ui` сохраняет `self.neutron_route` и после пересборки снова
  показывает его на `NeutronTab`; иначе переключение темы стирает результат.
- `_on_close` сохраняет текущий режим и нейтронные значения.

Отдельные kinds важны: существующий `error`/`cancelled` чистит таблицу
Stratum и показывает ошибку в его статусе; нейтронная ошибка не должна
трогать чужой экран.

### 4.9. Colonization (M-5) и экран Terraform (M-4)

Colonization больше не заглушка: M-5 добавил `colonization.py` (правило
претензии, обход страниц, `Branch`, сводка станций), `galaxy.colonization_systems`
и `galaxy.stations_in_system`, `tabs_colonization.py` (форма, ветка, итог,
карточка системы и логистики, таблица, правила) и карточку «Колонизация» в
настройках.

Правила режима:

- радиус фиксирован правилом игры: 15 св. лет между системами ветки;
- кандидат: население 0, нет `is_colonised`, нет `is_being_colonised`, нет
  `needs_permit`, есть хотя бы одно тело; якорь исключается;
- система с постоянным портом по умолчанию скрыта, галочка показывает её, но
  это не новая претензия;
- «Новая ветка» начинает цепочку в указанной системе; «Продолжить ветку»
  добавляет выбранную систему к цепочке и ищет уже от неё. Отдельный контакт
  колонизации в новой системе не требуется: станции там ещё нет.

Spansh фильтрует `/systems/search` только по расстоянию, остальные проверки
применяются локально. `/stations/search` получает точный `system_id64`. Если у
якоря есть площадка строительства с рыночными строками, карточка показывает
список требуемых товаров; `demand`/`supply` у этих строк равны нулю, поэтому
тоннаж не рассчитывается и не выдумывается. Без площадки или без ответа
станций карточка честно говорит, что логистика недоступна.

Terraform больше не заглушка: M-4 добавил `terraform.py` (запрос и правила
обхода), `galaxy.terraform_page` (`POST /api/bodies/search` с
`terraforming_state = "Terraformable"`) и `tabs_terraform.py` (форма, таблица,
карточка тела). По умолчанию результат — только `Terraformable`; посадка и
подтип не фильтруются, это опциональные настройки. Локальная база режиму не
подходит: она хранит только landable HMC; Colonization тоже требует API,
потому что локальная база не знает население, флаги и станции.

## 5. Порядок работ

1. `modes.py` + `tests/test_modes.py`.
2. `schema.py` + `settings.py` + `tests/test_settings.py`.
3. `neutron.py` + `tests/test_neutron.py`.
4. `galaxy.generic_route` + `tests/test_generic_route.py`.
5. `tabs_neutron.py` + `tests/test_neutron_tab.py`.
6. `tabs_settings.py`: карточки «Режим» и «Нейтронный маршрут».
7. `tabs_placeholder.py` + страницы заглушек.
8. `app.py`: страницы, режим, воркер, очередь, busy, rebuild, close.
9. `tests/test_ui_pages.py`: обновить ожидаемый набор страниц, добавить
   переключение режима.
10. `pytest`, `mypy stratum_desktop`, `--selftest`, ручной прогон.
11. Обновить `HANDOFF.md` и `docs/roadmap.md`; EXE не пересобирать.

## 6. Тесты

### `tests/test_modes.py`

- все четыре ключа есть в `MODE_SPECS`, страницы уникальны;
- `mode_spec("neutron").page == "neutron"`;
- `mode_spec("unknown")` возвращает `stratum` и проблему;
- `RouteOptions` принимает `min_jumps`, отвергает `fastest`, `0`, `nan`;
- `profile_for_range(49.6) == 1600` с допуском;
- `profile_for_range` монотонен: 78 > 50 > 20;
- `profile_for_range` ограничивает диапазон 1..200 или бросает `ValueError`.

### `tests/test_settings.py`

- старый v1-файл с `jump_range: 78` мигрирует в v2;
- `mode` сохраняется и читается;
- неизвестный `mode` даёт warning и `stratum`;
- `neutron_jump_range: "много"` даёт warning и 20;
- `neutron_use_neutron: "true"` не становится `True`;
- `save` пишет `schema_version: 2`;
- `schema_version: 3` отвергается.

### `tests/test_generic_route.py`

На фейковом клиенте, без сети:

- форма содержит `use_supercharge=1` при `use_neutron=True` и `0` при
  `False`;
- `source` и `destination` — id64, не имена;
- `algorithm=optimistic`, `supercharge_multiplier=4`;
- успешный ответ возвращает `result`;
- отмена возвращает `None`;
- таймаут и `status=error` бросают `GalaxyError`;
- кэш повторного запроса не делает второй `POST`.

### `tests/test_neutron.py`

- минимальный payload из трёх записей даёт 2 прыжка;
- первая запись — старт, `total_ly` не считает её;
- последняя запись не та цель — `NeutronRouteError`;
- пустой `jumps`, строки без координат, `len < 2` — ошибка;
- `neutron_count`/`refuel_count` считаются по флагам;
- `must_inject=True` не теряется.

### `tests/test_neutron_tab.py`

- поля старта/цели/дальности/нейтронов существуют и лежат в `Card`;
- `apply(Settings(...))` заполняет поля;
- `jump_range()` отвергает `"abc"` и `0`;
- `show_route` строит строки таблицы;
- пустой маршрут показывает «Маршрут не рассчитан»;
- `set_busy(True)` выключает «Рассчитать» и включает «Отмена».

### `tests/test_ui_pages.py`

- `_pages` содержит `route`, `neutron`, `terraform`, `colonization`,
  `stats`, `settings`, `training`;
- при `mode="neutron"` стартует нейтронная страница;
- переключение режима в настройках открывает нужную страницу и сохраняет
  `settings.mode`;
- переключение на `terraform`/`colonization` открывает рабочую форму, а не
  пустоту;
- `_set_busy(True)` выключает нейтронную кнопку;
- ошибка нейтронного воркера не чистит таблицу Stratum.

### `tests/test_colonization_search.py`

- запрос `/systems/search` содержит `reference_system` и
  `distance: {max: 15.0}`;
- поля `population`, `is_colonised`, `is_being_colonised`, `needs_permit`,
  `body_count` разбираются, отсутствующий флаг читается как `false`;
- система с населением, флагом колонизации, permit или без тел не проходит
  локальную проверку;
- обход страниц останавливается на лимите, на пределе просмотра и на пустой
  странице; отмена бросает `ColonizationCancelled`;
- `Branch` не принимает прыжок дальше 15 св. лет и повтор системы;
- `station_summary` отделяет постоянные порты, площадку строительства и
  рыночные строки, не выдумывая тоннаж.

### `tests/test_colonization_tab.py`

- форма содержит старт, лимит и галочку «скрыть занятые»;
- `show_result` строит строки и итог, `clear_result` оставляет ветку;
- `reset_branch` забывает цепочку;
- «Продолжить ветку» активна только после выбора строки и валидного прыжка;
- логистика без площадки строительства честно говорит «недоступна»;
- выбор строки не стирает логистику якоря.

### `tests/test_terraform_search.py` и `tests/test_terraform_tab.py`

- запрос `/bodies/search` содержит `Terraformable` и радиус вокруг старта;
- локальный потолок `distance_to_arrival` применяется после страницы;
- лимит результата и предел просмотра не теряются;
- форма, таблица и карточка выбранного тела показывают только реальные поля.

## 7. Ручная приёмка

1. Запустить из исходников, не EXE.
2. Убедиться, что при `mode=stratum` открывается прежний «Маршрут» и расчёт
   Stratum не изменился.
3. «Настройки» → «Режим» → «Нейтронный маршрут»: страница открывается,
   выбранный режим сохранён.
4. Ввести `Sol` → `VY Canis Majoris`, дальность 50:
   - нейтроны включены: около 19 прыжков;
   - нейтроны выключены: около 38 прыжков;
   - таблица показывает нейтроны/заправки, итог совпадает с числом строк.
5. Нажать «Отмена» на длинном маршруте: статус «Расчёт отменён», таблица
   очищена, кнопки снова доступны.
6. Ввести несуществующую цель: ошибка с именем системы, без падения.
7. Переключить источник на локальную базу и нажать «Рассчитать» в нейтронном
   режиме: отказ с объяснением, что нужен Spansh API.
8. Перезапустить приложение: режим, старт, цель, дальность и нейтроны на
   месте.
9. Переключить тему на нейтронной странице: результат не исчезает.
10. Открыть `terraform`: форма поиска, таблица и карточка выбранного тела;
    по умолчанию только `Terraformable`, без выдуманных строк.
11. Открыть `colonization`, ввести `Sol`, нажать «Новая ветка»: таблица
    свободных систем в 15 св. годах, у каждой есть тела и нет населения.
12. Выбрать систему и нажать «Продолжить ветку»: следующая таблица построена
    уже от неё; отмена или ошибка не стирают уже собранную цепочку.
13. Проверить логистику: без площадки строительства карточка говорит
    «недоступна»; с площадкой показывает список товаров, но не тоннаж.

## 8. Критерии готовности

- `pytest -q` зелёный, число тестов не меньше 856; старые тесты не переписаны
  под новое поведение без причины.
- `mypy stratum_desktop` чистый.
- `python -m stratum_desktop --selftest --selftest-report` PASS.
- Ручная приёмка выше пройдена.
- EXE не входил в этап; отдельная пересборка выполнена 2026-11-18.
- В `settings.json` после первого сохранения `schema_version: 2`.
- Stratum-маршрут на том же наборе данных даёт прежние числа.

## 9. Риски и как их снимать

| Риск | Снятие |
|---|---|
| Синтетический FSD даёт не ту дальность | тест на первый прыжок ±10 %; калибровка по записанным ответам |
| Долгий job Spansh (20 000+ св. лет) | таймаут 600 с, отмена, прогресс «Spansh строит маршрут» |
| Ошибка нейтронов чистит Stratum | отдельные kinds `neutron_*`, тест на это |
| Опечатка в нейтронном поле блокирует Stratum | `_collect_settings` для Stratum не читает `NeutronTab` |
| Переключение темы теряет результат | `self.neutron_route` и повторный `show_route` в `_rebuild_ui` |
| Дублирование полей в настройках и на экране | «настройки = значения по умолчанию», «экран = текущий расчёт»; синхронизация при `apply` и расчёте |
| Заглушки выглядят как рабочая функция | рабочих заглушек не осталось; Terraform и Colonization показывают только реальные ответы Spansh |
| Логистика выдумывает тоннаж | у строк площадки `demand`/`supply` равны нулю, поэтому показывается только список товаров; без площадки — честный отказ |
| Ветка продолжается от произвольной системы | `Branch` принимает только выбранную строку, проверяет 15 св. лет и повтор системы |
| Простой `plot_route` снова начнут использовать для нейтронов | docstring и тест: нейтронный режим вызывает только `generic_route` |

## 10. Что дальше

После зелёного первого этапа:

- ~~P1-3: расширенные атмосферы и связанные фильтры~~ (закрыт 2026-11-18:
  шесть веток в gate, расширенные три включаются настройкой);
- ~~Terraform: страница поиска, карточка тела, фильтры~~ (закрыт 2026-11-18:
  `/api/bodies/search` по `terraforming_state`, локальный фильтр дальности
  прибытия, лимит результата и предел просмотра);
- ~~Colonization: поиск свободных систем, две операции ветки, честная
  логистика~~ (закрыт 2026-11-18: `/api/systems/search` по расстоянию 15 св.
  лет, локальные проверки претензии, `/api/stations/search` по точному
  `system_id64`, `Branch` и карточка логистики);
- `RouteShell`: выделение общего каркаса, когда появится третий маршрутный
  экран;
- `REL-1`: self-test на чистой машине (EXE пересобран 2026-11-18, локальный
  упакованный self-test — PASS 18/18).

## 11. Статус выполнения

На 2026-11-18 M-1…M-5 и P1-3 закрыты: реестр режимов и схема 2, нейтронный
экран на `/api/generic/route`, поиск терраформируемых тел через
`/api/bodies/search`, поиск свободных систем и ветка колонизации через
`/api/systems/search` и `/api/stations/search`, расширенные атмосферы как
опция. `pytest` — 873 теста, `mypy stratum_desktop` чистый на 45 файлах,
`--selftest` — PASS 18/18; серверные тесты — 92, `mypy app` чистый на 35
файлах. Stratum не менялся. EXE пересобран 2026-11-18 из коммита `2d73ac7`;
упакованный `--selftest` — PASS 18/18, проверка на чистой машине ещё впереди.

Живая приёмка Spansh и ручной прогон пунктов 1–13 остаются за командором: на
этой машине нет игровой папки. API-проба M-5 выполнена: вокруг Sol в 15 св.
годах 51 система, 14 площадок строительства; у площадок есть рыночные строки,
но `demand`/`supply` равны нулю, поэтому тоннаж не считается.

"""The Colonisation page: claimable systems within the game's 15 ly rule.

The branch is a real :class:`Branch`, so a hop over 15 ly is refused by the
domain object rather than by the screen.  The search rows are the labelled
offline demo; the local claim predicate, hide-occupied switch and branch
extension are the same code the Tk tab uses.
"""

from __future__ import annotations

from PySide6.QtCore import QTimer, Qt, Signal
from PySide6.QtWidgets import (
    QCompleter,
    QGridLayout,
    QLabel,
    QLineEdit,
    QVBoxLayout,
    QWidget,
)

from stratum_desktop.colonization import (
    COLONY_RANGE_LY,
    DEFAULT_LIMIT,
    MAX_LIMIT,
    Branch,
    station_summary,
)
from stratum_desktop.galaxy import SystemHit

from .demo import (
    SYSTEM_NAMES,
    colonization_result,
    demo_stations,
    system,
)
from .forms import (
    action_row,
    body_text,
    checkbox,
    field,
    ghost_button,
    note,
    primary_button,
)
from .models import Column, DataTable
from .page_shell import PageScroll
from .widgets import Badge, GlassCard, StatTile, ThinProgress

SYSTEM_COLUMNS: list[Column] = [
    Column("Система", 200),
    Column("От якоря, св. лет", 125, Qt.AlignCenter),
    Column("Тел", 55, Qt.AlignCenter),
    Column("Станций", 72, Qt.AlignCenter),
    Column("Постоянных портов", 128, Qt.AlignCenter),
    Column("Контактов", 82, Qt.AlignCenter),
    Column("Население", 90, Qt.AlignCenter),
    Column("Статус", 140),
]


def _system_state(hit: SystemHit) -> str:
    if hit.needs_permit:
        return "нужен пропуск"
    if hit.is_being_colonised:
        return "в колонизации"
    if hit.is_colonised:
        return "колонизирована"
    if hit.population > 0:
        return "населена"
    if hit.body_count <= 0:
        return "нет тел"
    if hit.permanent_station_count > 0:
        return "постоянный порт"
    return "свободна"


def _system_detail(hit: SystemHit) -> str:
    return (
        f"{hit.system.name}\n"
        f"От якоря: {hit.distance:.1f} св. лет\n"
        f"Тел: {hit.body_count}\n"
        f"Станций: {hit.station_count} "
        f"(постоянных: {hit.permanent_station_count})\n"
        f"Контактов колонизации: {hit.colonisation_contacts}\n"
        f"Площадок строительства: {hit.construction_depots}\n"
        f"Население: {hit.population}\n"
        f"Статус: {_system_state(hit)}"
    )


def _logistics_text(anchor_name: str, stations_page) -> str:
    summary = station_summary(stations_page.hits)
    total = stations_page.total
    shown = len(stations_page.hits)
    head = (
        f"Станции {anchor_name}: показано {shown}"
        + (f" из {total}" if total is not None and total > shown else "")
        + f"; постоянных портов: {summary.permanent_count}; "
        f"контактов колонизации: {summary.contact_count}; площадок "
        f"строительства: {summary.depot_count}."
    )
    if not stations_page.hits:
        return (
            head
            + " Для новой ветки это нормально: первая станция ещё не построена."
        )
    lines = [head]
    for depot in summary.logistics:
        names = ", ".join(entry.commodity for entry in depot.commodities[:6])
        lines.append(
            f"Склад «{depot.station.name}»: {names or 'список пуст'}. "
            "Спрос и запас на этих строках нулевые: список — требование, "
            "а не тоннаж."
        )
    if not summary.logistics:
        lines.append("Складов строительства среди станций якоря нет.")
    return "\n".join(lines)


class ColonizationPage(QWidget):
    """Claimable systems around one anchor (offline demo data)."""

    notified = Signal(str)

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._branch: Branch | None = None
        self._anchor = None
        self._result = None
        self._hits: list[SystemHit] = []
        self._selected: SystemHit | None = None
        self._pending = None
        self._calc_value = 0
        self._timer = QTimer(self)
        self._timer.setInterval(24)
        self._timer.timeout.connect(self._tick)

        shell = PageScroll(self)
        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.addWidget(shell)
        self.shell = shell

        shell.add_left(self._build_form())
        shell.add_left(self._build_branch())
        shell.add_left(self._build_rules())
        shell.add_right(self._build_totals())
        shell.add_right(self._build_detail())
        shell.add_right(self._build_logistics())
        shell.add_full(self._build_results())
        shell.seal()

        anchor = system("Sol", id64=9_400_001)
        result = colonization_result(anchor, hide_occupied=True)
        self._apply(result, Branch.start(anchor))

    # ----------------------------------------------------------------- build

    def _build_form(self) -> GlassCard:
        card = GlassCard()
        card.add_header("Колония", badge=Badge("демо"))

        self.start_edit = QLineEdit("Sol")
        self.start_edit.setPlaceholderText("Начальная система ветки")
        completer = QCompleter(SYSTEM_NAMES, self)
        completer.setCaseSensitivity(Qt.CaseInsensitive)
        completer.setFilterMode(Qt.MatchContains)
        self.start_edit.setCompleter(completer)
        self._completer = completer

        self.limit_edit = QLineEdit(str(DEFAULT_LIMIT))
        self.limit_edit.setAlignment(Qt.AlignRight)
        self.limit_edit.setFixedWidth(80)
        self.hide_check = checkbox(
            "Скрывать системы с постоянным портом", True
        )

        card.body.addWidget(field("Начальная система", self.start_edit))
        card.body.addWidget(
            field("Лимит результатов", self.limit_edit)
        )
        card.body.addWidget(self.hide_check)
        card.body.addWidget(
            note(
                f"Офлайн-демонстрация: системы строятся из демо-набора. "
                f"Правило {COLONY_RANGE_LY:g} св. лет и проверка кандидата — "
                "настоящие: население 0, нет флага колонизации, нет пропуска, "
                "есть тела."
            )
        )

        self.cancel_button = ghost_button("Отмена")
        self.cancel_button.setEnabled(False)
        self.continue_button = ghost_button("Продолжить ветку")
        self.new_button = primary_button("Новая ветка", width=118)
        card.body.addWidget(
            action_row(self.new_button, self.cancel_button, self.continue_button)
        )

        self.progress = ThinProgress()
        card.body.addWidget(self.progress)
        self.status = QLabel("")
        self.status.setObjectName("Buffer")
        self.status.setWordWrap(True)
        card.body.addWidget(self.status)

        self.new_button.clicked.connect(self._new_branch)
        self.continue_button.clicked.connect(self._continue_branch)
        self.cancel_button.clicked.connect(self._cancel)
        self.start_edit.returnPressed.connect(self._new_branch)
        self.limit_edit.returnPressed.connect(self._new_branch)
        self.hide_check.stateChanged.connect(self._hide_changed)
        return card

    def _build_branch(self) -> GlassCard:
        card = GlassCard()
        card.add_header("Ветка")
        self.branch_label = body_text("Ветка не начата")
        card.body.addWidget(self.branch_label)
        card.body.addWidget(
            note(
                "Продолжение идёт только от последней системы ветки. "
                "Цепочка не может замкнуться или превысить 15 св. лет."
            )
        )
        return card

    def _build_rules(self) -> GlassCard:
        card = GlassCard()
        card.add_header("Правила")
        card.body.addWidget(
            body_text(
                "1. Новая ветка начинается с одной системы.\n"
                "2. Каждый следующий прыжок — не больше 15 св. лет от "
                "последней станции.\n"
                "3. Кандидат: население 0, нет флага колонизации, нет "
                "требования пропуска, есть хотя бы одно тело.\n"
                "4. Системы с постоянным портом — не новая претензия, "
                "поэтому по умолчанию скрыты."
            )
        )
        return card

    def _build_totals(self) -> GlassCard:
        card = GlassCard()
        card.add_header("Итог")
        grid = QGridLayout()
        grid.setContentsMargins(0, 0, 0, 0)
        grid.setHorizontalSpacing(18)
        grid.setVerticalSpacing(14)
        self.found_tile = StatTile("Найдено", "—")
        self.scanned_tile = StatTile("Просмотрено", "—")
        self.branch_tile = StatTile("В ветке", "—")
        grid.addWidget(self.found_tile, 0, 0)
        grid.addWidget(self.scanned_tile, 0, 1)
        grid.addWidget(self.branch_tile, 1, 0)
        card.body.addLayout(grid)
        self.totals_note = body_text("")
        card.body.addWidget(self.totals_note)
        return card

    def _build_detail(self) -> GlassCard:
        card = GlassCard()
        card.add_header("Выбранная система")
        self.detail = body_text("Выберите систему в таблице.")
        card.body.addWidget(self.detail)
        return card

    def _build_logistics(self) -> GlassCard:
        card = GlassCard()
        card.add_header("Станции якоря")
        self.logistics = body_text("Станции не запрошены.")
        card.body.addWidget(self.logistics)
        return card

    def _build_results(self) -> GlassCard:
        card = GlassCard()
        self.count_label = QLabel("")
        self.count_label.setObjectName("Muted")
        card.add_header("Кандидаты", right=self.count_label)
        self.table = DataTable()
        self.table.setMinimumHeight(320)
        card.body.addWidget(self.table)
        self.empty = note("Кандидатов нет. Снимите скрытие портов или смените якорь.")
        card.body.addWidget(self.empty)
        self.table.clicked.connect(self._select_row)
        return card

    # ---------------------------------------------------------------- actions

    def _read_limit(self) -> int | None:
        try:
            limit = int(self.limit_edit.text().strip())
        except ValueError:
            self.notified.emit(
                f"Лимит результатов должен быть целым числом от 1 до {MAX_LIMIT}"
            )
            return None
        if not 1 <= limit <= MAX_LIMIT:
            self.notified.emit(
                f"Лимит результатов должен быть целым числом от 1 до {MAX_LIMIT}"
            )
            return None
        return limit

    def _new_branch(self) -> None:
        if self._timer.isActive():
            return
        name = self.start_edit.text().strip()
        if not name:
            self.notified.emit("Укажите начальную систему колонизации")
            return
        limit = self._read_limit()
        if limit is None:
            return
        anchor = system(name, id64=9_400_000 + len(name))
        branch = Branch.start(anchor)
        result = colonization_result(
            anchor,
            hide_occupied=self.hide_check.isChecked(),
            limit=limit,
        )
        self._start(result, branch)
        self.start_edit.setText(anchor.name)

    def _continue_branch(self) -> None:
        if self._timer.isActive():
            return
        if self._branch is None:
            self.notified.emit("Сначала начните ветку")
            return
        if self._selected is None:
            self.notified.emit("Выберите систему в таблице")
            return
        try:
            branch = self._branch.extend(self._selected.system)
        except ValueError as exc:
            self.notified.emit(str(exc))
            return
        limit = self._read_limit()
        if limit is None:
            return
        result = colonization_result(
            branch.last,
            hide_occupied=self.hide_check.isChecked(),
            limit=limit,
        )
        self._start(result, branch)

    def _start(self, result, branch: Branch) -> None:
        self._pending = (result, branch)
        self._calc_value = 0
        self._set_busy(True)
        self.progress.set_progress(0, "Поиск систем колонизации… демо")
        self._timer.start()

    def _tick(self) -> None:
        self._calc_value = min(100, self._calc_value + 10)
        self.progress.set_progress(
            self._calc_value, "Поиск систем колонизации… демо"
        )
        if self._calc_value < 100:
            return
        self._timer.stop()
        pending = self._pending
        self._pending = None
        self._set_busy(False)
        if pending is None:
            return
        result, branch = pending
        self._apply(result, branch)
        if result.empty:
            self.notified.emit("Кандидатов нет")
        else:
            self.notified.emit(
                f"Ветка: {branch.label()} · найдено {len(result.hits)}"
            )

    def _cancel(self) -> None:
        if not self._timer.isActive():
            return
        self._timer.stop()
        self._pending = None
        self._set_busy(False)
        self.status.setText("Поиск отменён")
        self.notified.emit("Поиск отменён")

    def _hide_changed(self, *_args) -> None:
        if self._anchor is None or self._branch is None or self._timer.isActive():
            return
        limit = self._read_limit()
        if limit is None:
            return
        result = colonization_result(
            self._anchor,
            hide_occupied=self.hide_check.isChecked(),
            limit=limit,
        )
        self._apply(result, self._branch)

    def _set_busy(self, busy: bool) -> None:
        for widget in (
            self.start_edit,
            self.limit_edit,
            self.hide_check,
            self.new_button,
            self.continue_button,
        ):
            widget.setEnabled(not busy)
        self.cancel_button.setEnabled(busy)
        if not busy:
            self.progress.stop()

    # ------------------------------------------------------------------ state

    @property
    def branch(self) -> Branch | None:
        return self._branch

    @property
    def result(self):
        return self._result

    def _apply(self, result, branch: Branch) -> None:
        self._result = result
        self._branch = branch
        self._anchor = branch.last
        self._hits = list(result.hits)
        self._selected = None
        self.branch_label.setText(
            f"{branch.label()}\nДлина ветки: {branch.length} · "
            f"якорь: {branch.last.name}"
        )
        self.branch_tile.set_value(str(branch.length))
        self.detail.setText("Выберите систему в таблице.")

        rows = [
            [
                hit.system.name,
                f"{hit.distance:.1f}",
                str(hit.body_count),
                str(hit.station_count),
                str(hit.permanent_station_count),
                str(hit.colonisation_contacts),
                str(hit.population),
                _system_state(hit),
            ]
            for hit in self._hits
        ]
        self.table.set_spec(SYSTEM_COLUMNS, rows, accent_columns={7})
        self.table.stretch_section(0)
        self.table.stretch_section(7)
        self.count_label.setText(f"{len(rows)} систем")
        self.empty.setVisible(not rows)
        self.found_tile.set_value(str(len(rows)))
        self.scanned_tile.set_value(str(result.scanned))
        self.totals_note.setText(
            f"Якорь: {result.query.anchor.name} · радиус "
            f"{result.query.radius_ly:g} св. лет · "
            f"порты {'скрыты' if result.query.hide_occupied else 'показаны'}"
        )

        stations = demo_stations(self._anchor)
        self.logistics.setText(_logistics_text(self._anchor.name, stations))
        self.status.setText(
            f"Демо-поиск: {len(rows)} систем из {result.scanned} просмотренных"
        )
        self.progress.stop()

    def _select_row(self, index) -> None:
        row = index.row()
        if 0 <= row < len(self._hits):
            self._selected = self._hits[row]
            self.detail.setText(_system_detail(self._selected))
            self.logistics.setText(
                _logistics_text(
                    self._selected.system.name,
                    demo_stations(self._selected.system),
                )
            )


__all__ = ["ColonizationPage", "SYSTEM_COLUMNS"]

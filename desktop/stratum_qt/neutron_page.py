"""The Neutron page: a plotter form, totals and the jump table.

The layout follows the accepted Route page: inputs on the left, totals on the
right, the wide jump table under both columns.  Until the Qt spike owns a live
Spansh client, the plotter is the labelled demo from :mod:`demo`; the form
still validates exactly like the Tk tab so the two cannot disagree about what a
valid jump range is.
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

from stratum_desktop.neutron import profile_for_range

from .demo import SYSTEM_NAMES, neutron_route
from .forms import action_row, body_text, checkbox, field, ghost_button, note, pair, primary_button
from .models import Column, DataTable
from .page_shell import PageScroll
from .widgets import Badge, GlassCard, StatTile, ThinProgress

JUMP_COLUMNS: list[Column] = [
    Column("№", 44, Qt.AlignCenter),
    Column("Система", 240),
    Column("Прыжок, св. лет", 110, Qt.AlignCenter),
    Column("Осталось, св. лет", 120, Qt.AlignCenter),
    Column("Топливо в баке", 110, Qt.AlignCenter),
    Column("Нейтрон", 76, Qt.AlignCenter),
    Column("Заправка", 82, Qt.AlignCenter),
    Column("Инъекция", 82, Qt.AlignCenter),
]


def _yes(value: bool) -> str:
    return "да" if value else "—"


class NeutronPage(QWidget):
    """Neutron route plotter (offline demo data)."""

    notified = Signal(str)

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._route = None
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
        shell.add_right(self._build_totals())
        shell.add_full(self._build_results())
        shell.seal()

        self._apply(neutron_route("Sol", "VY Canis Majoris", 50.0))

    # ----------------------------------------------------------------- build

    def _build_form(self) -> GlassCard:
        card = GlassCard()
        card.add_header("Нейтронный маршрут", badge=Badge("демо"))

        self.start_edit = QLineEdit("Sol")
        self.start_edit.setPlaceholderText("Начальная система")
        self.end_edit = QLineEdit("VY Canis Majoris")
        self.end_edit.setPlaceholderText("Конечная система")
        self.jump_edit = QLineEdit("50,0")
        self.jump_edit.setFixedWidth(74)
        self.jump_edit.setAlignment(Qt.AlignRight)
        self.neutron_check = checkbox("Использовать нейтронные звёзды", True)

        completer = QCompleter(SYSTEM_NAMES, self)
        completer.setCaseSensitivity(Qt.CaseInsensitive)
        completer.setFilterMode(Qt.MatchContains)
        self.start_edit.setCompleter(completer)
        self.end_edit.setCompleter(completer)
        self._completer = completer

        card.body.addWidget(
            pair(
                field("Начальная система", self.start_edit),
                field("Конечная система", self.end_edit),
            )
        )
        card.body.addWidget(
            field("Дистанция прыжка", self.jump_edit, suffix="св. лет")
        )
        card.body.addWidget(self.neutron_check)
        card.body.addWidget(
            note(
                "Офлайн-демонстрация: маршрут строится из демо-точек, "
                "Spansh не вызывается. Дистанция проверяется по тем же "
                "границам 1–200 св. лет, что и в Tk."
            )
        )

        self.cancel_button = ghost_button("Отмена")
        self.cancel_button.setEnabled(False)
        self.calculate_button = primary_button("Рассчитать")
        card.body.addWidget(
            action_row(self.calculate_button, self.cancel_button)
        )

        self.progress = ThinProgress()
        card.body.addWidget(self.progress)
        self.status = QLabel("Демонстрационный маршрут загружен")
        self.status.setObjectName("Buffer")
        self.status.setWordWrap(True)
        card.body.addWidget(self.status)

        self.calculate_button.clicked.connect(self._calculate)
        self.cancel_button.clicked.connect(self._cancel)
        self.start_edit.returnPressed.connect(self._calculate)
        self.end_edit.returnPressed.connect(self._calculate)
        self.jump_edit.returnPressed.connect(self._calculate)
        return card

    def _build_totals(self) -> GlassCard:
        card = GlassCard()
        card.add_header("Итог")
        grid = QGridLayout()
        grid.setContentsMargins(0, 0, 0, 0)
        grid.setHorizontalSpacing(18)
        grid.setVerticalSpacing(14)
        self.jumps_tile = StatTile("Прыжков", "—")
        self.ly_tile = StatTile("Св. лет", "—")
        self.neutron_tile = StatTile("Нейтронов", "—")
        self.refuel_tile = StatTile("Заправок", "—")
        grid.addWidget(self.jumps_tile, 0, 0)
        grid.addWidget(self.neutron_tile, 0, 1)
        grid.addWidget(self.ly_tile, 1, 0)
        grid.addWidget(self.refuel_tile, 1, 1)
        card.body.addLayout(grid)

        self.route_note = body_text("Маршрут не рассчитан")
        card.body.addWidget(self.route_note)
        card.body.addWidget(
            note(
                "Счётчики считаются по точкам маршрута: первая точка — старт, "
                "она не входит в число прыжков."
            )
        )
        self.warning = QLabel("")
        self.warning.setObjectName("Muted")
        self.warning.setWordWrap(True)
        self.warning.setStyleSheet("color: #fbbf24;")
        self.warning.hide()
        card.body.addWidget(self.warning)
        return card

    def _build_results(self) -> GlassCard:
        card = GlassCard()
        self.count_label = QLabel("")
        self.count_label.setObjectName("Muted")
        card.add_header("Прыжки", right=self.count_label)
        self.table = DataTable()
        self.table.setMinimumHeight(330)
        card.body.addWidget(self.table)
        self.empty = note("Маршрут не рассчитан. Нажмите «Рассчитать».")
        card.body.addWidget(self.empty)
        return card

    # ---------------------------------------------------------------- actions

    def _calculate(self) -> None:
        if self._timer.isActive():
            return
        start = self.start_edit.text().strip()
        end = self.end_edit.text().strip()
        if not start:
            self.notified.emit("Укажите начальную систему")
            return
        if not end:
            self.notified.emit("Укажите конечную систему")
            return
        if start.casefold() == end.casefold():
            self.notified.emit("Начальная и конечная системы совпадают")
            return
        try:
            jump_range = float(self.jump_edit.text().replace(",", "."))
        except ValueError:
            self.notified.emit("Дистанция прыжка должна быть числом")
            return
        try:
            profile_for_range(jump_range)
        except ValueError as exc:
            self.notified.emit(str(exc))
            return

        self._pending = neutron_route(
            start,
            end,
            jump_range,
            use_neutron=self.neutron_check.isChecked(),
        )
        self._calc_value = 0
        self._set_busy(True)
        self.progress.set_progress(0, "Расчёт маршрута… демо")
        self._timer.start()

    def _tick(self) -> None:
        self._calc_value = min(100, self._calc_value + 10)
        self.progress.set_progress(self._calc_value, "Расчёт маршрута… демо")
        if self._calc_value < 100:
            return
        self._timer.stop()
        pending = self._pending
        self._pending = None
        self._set_busy(False)
        if pending is not None:
            self._apply(pending)
            self.notified.emit(
                f"Демо-маршрут: {pending.total_jumps} прыжков, "
                f"{pending.total_ly:.0f} св. лет"
            )

    def _cancel(self) -> None:
        if not self._timer.isActive():
            return
        self._timer.stop()
        self._pending = None
        self._set_busy(False)
        self.status.setText("Расчёт отменён")
        self.notified.emit("Расчёт отменён")

    def _set_busy(self, busy: bool) -> None:
        for widget in (self.start_edit, self.end_edit, self.jump_edit, self.neutron_check):
            widget.setEnabled(not busy)
        self.calculate_button.setEnabled(not busy)
        self.cancel_button.setEnabled(busy)
        if not busy:
            self.progress.stop()

    # ------------------------------------------------------------------ state

    @property
    def route(self):
        return self._route

    def _apply(self, route) -> None:
        self._route = route
        self.jumps_tile.set_value(str(route.total_jumps))
        self.ly_tile.set_value(f"{route.total_ly:.0f}")
        self.neutron_tile.set_value(str(route.neutron_count))
        self.refuel_tile.set_value(str(route.refuel_count))
        self.route_note.setText(f"{route.start.name} → {route.end.name}")

        rows = [
            [
                str(index + 1),
                jump.system.name,
                f"{jump.distance_ly:.1f}",
                f"{jump.distance_left_ly:.1f}",
                f"{jump.fuel_in_tank:.1f}",
                _yes(jump.has_neutron),
                _yes(jump.must_refuel),
                _yes(jump.must_inject),
            ]
            for index, jump in enumerate(route.jumps)
        ]
        self.table.set_spec(JUMP_COLUMNS, rows, accent_columns={5})
        self.table.stretch_section(1)
        self.count_label.setText(
            f"{len(route.jumps)} точек · {route.total_jumps} прыжков"
        )
        self.empty.setVisible(not rows)
        if route.injection_warning:
            self.warning.setText(
                "Плоттер потребовал инъекции, хотя режим их не включает. "
                "Проверьте дистанцию прыжка."
            )
            self.warning.show()
        else:
            self.warning.hide()
        self.status.setText(
            f"Демо-маршрут: {route.total_jumps} прыжков, "
            f"{route.total_ly:.0f} св. лет"
        )
        self.progress.stop()


__all__ = ["JUMP_COLUMNS", "NeutronPage"]

"""The Neutron page: a plotter form, totals and the jump table.

The layout follows the accepted Route page: inputs on the left, totals on the
right, the wide jump table under both columns.  The plotter runs through the
live :class:`StratumRuntime`, which resolves both endpoints and calls the same
Spansh generic route the Tk tab uses; validation stays local so an invalid jump
range is refused before a job is queued.
"""

from __future__ import annotations

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (
    QGridLayout,
    QLabel,
    QLineEdit,
    QVBoxLayout,
    QWidget,
)

from stratum_desktop.neutron import profile_for_range

from .forms import action_row, body_text, checkbox, field, ghost_button, note, pair, primary_button
from .models import Column, DataTable
from .page_shell import PageScroll
from .runtime import NeutronOutcome, StratumRuntime
from .widgets import GlassCard, NO_DATA, StatTile, ThinProgress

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
    """Neutron route plotter on the live Spansh source."""

    notified = Signal(str)

    def __init__(
        self,
        runtime: StratumRuntime,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self._runtime = runtime
        self._route = None

        shell = PageScroll(self)
        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.addWidget(shell)
        self.shell = shell

        shell.add_left(self._build_form())
        shell.add_right(self._build_totals())
        shell.add_full(self._build_results())
        shell.seal()

        settings = runtime.settings
        self.start_edit.setText(settings.neutron_start_system)
        self.end_edit.setText(settings.neutron_end_system)
        self.jump_edit.setText(f"{settings.neutron_jump_range:g}")
        self.neutron_check.setChecked(settings.neutron_use_neutron)

        runtime.neutron_ready.connect(self._on_ready)
        runtime.neutron_failed.connect(self._on_failed)
        runtime.neutron_cancelled.connect(self._on_cancelled)
        runtime.neutron_progress.connect(self._on_progress)
        runtime.busy_changed.connect(self._set_busy)

    # ----------------------------------------------------------------- build

    def _build_form(self) -> GlassCard:
        card = GlassCard()
        card.add_header("Нейтронный маршрут")

        self.start_edit = QLineEdit()
        self.start_edit.setPlaceholderText("Начальная система")
        self.end_edit = QLineEdit()
        self.end_edit.setPlaceholderText("Конечная система")
        self.jump_edit = QLineEdit()
        self.jump_edit.setFixedWidth(74)
        self.jump_edit.setAlignment(Qt.AlignRight)
        self.neutron_check = checkbox("Использовать нейтронные звёзды", True)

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
                "Маршрут строит Spansh по точной модели корабля.  Дистанция "
                "прыжка проверяется по тем же границам, что и в Tk; первая "
                "точка — старт, она не входит в число прыжков."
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
        self.status = QLabel("Маршрут не рассчитан")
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
        self.jumps_tile = StatTile("Прыжков", NO_DATA)
        self.ly_tile = StatTile("Св. лет", NO_DATA)
        self.neutron_tile = StatTile("Нейтронов", NO_DATA)
        self.refuel_tile = StatTile("Заправок", NO_DATA)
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
        self.table.set_spec(JUMP_COLUMNS, [])
        card.body.addWidget(self.table)
        self.empty = note("Маршрут не рассчитан. Нажмите «Рассчитать».")
        card.body.addWidget(self.empty)
        return card

    # ---------------------------------------------------------------- actions

    def _calculate(self) -> None:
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

        self.status.setText("Идёт расчёт...")
        self.progress.start("Соединение со Spansh…")
        if not self._runtime.start_neutron(
            start,
            end,
            jump_range,
            self.neutron_check.isChecked(),
        ):
            self.progress.stop()

    def _cancel(self) -> None:
        self._runtime.cancel()

    def _set_busy(self, busy: bool) -> None:
        for widget in (
            self.start_edit,
            self.end_edit,
            self.jump_edit,
            self.neutron_check,
        ):
            widget.setEnabled(not busy)
        self.calculate_button.setEnabled(not busy)
        self.cancel_button.setEnabled(busy)
        if not busy:
            self.progress.stop()

    # ------------------------------------------------------------------ state

    @property
    def route(self):
        return self._route

    def theme_state(self) -> dict[str, object]:
        return {
            "start": self.start_edit.text(),
            "end": self.end_edit.text(),
            "jump": self.jump_edit.text(),
            "neutron": self.neutron_check.isChecked(),
            "route": self._route,
            "status": self.status.text(),
        }

    def restore_theme_state(self, state: dict[str, object]) -> None:
        self.start_edit.setText(str(state["start"]))
        self.end_edit.setText(str(state["end"]))
        self.jump_edit.setText(str(state["jump"]))
        self.neutron_check.setChecked(bool(state["neutron"]))
        route = state["route"]
        if route is not None:
            self._apply(route)
        self.status.setText(str(state["status"]))

    def _on_progress(self, fraction, text: str) -> None:
        self.progress.start(text)
        percent = 0 if fraction is None else int(max(0.0, min(1.0, fraction)) * 100)
        self.progress.set_progress(percent, text)
        self.status.setText(text)

    def _on_ready(self, outcome: NeutronOutcome) -> None:
        self._apply(outcome.route)
        self.notified.emit(
            f"Маршрут: {outcome.route.total_jumps} прыжков, "
            f"{outcome.route.total_ly:.0f} св. лет"
        )

    def _on_failed(self, message: str) -> None:
        self.status.setText(f"Ошибка: {message}")
        self.progress.stop()
        self.notified.emit(message)

    def _on_cancelled(self) -> None:
        self.status.setText("Расчёт отменён")
        self.progress.stop()
        self.notified.emit("Расчёт отменён")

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
            f"Маршрут рассчитан: {route.total_jumps} прыжков, "
            f"{route.total_ly:.0f} св. лет"
        )
        self.progress.stop()


__all__ = ["JUMP_COLUMNS", "NeutronPage"]

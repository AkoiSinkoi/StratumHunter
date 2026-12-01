"""The Neutron page: a plotter form, totals and the jump table.

The layout follows the accepted Route page: inputs on the left, totals on the
right, the wide jump table under both columns.  The plotter runs through the
live :class:`StratumRuntime`, which resolves both endpoints and calls the same
Spansh generic route the Tk tab uses; validation stays local so an invalid jump
range is refused before a job is queued.
"""

from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QGridLayout,
    QLabel,
    QLineEdit,
    QVBoxLayout,
    QWidget,
)

from stratum_desktop.neutron import profile_for_range

from .forms import action_row, body_text, checkbox, field, note, pair, primary_button
from .job_page import JobPage
from .models import Column, DataTable
from .page_shell import PageScroll
from .runtime import NeutronOutcome, StratumRuntime
from .widgets import GlassCard, NO_DATA, StatTile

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


class NeutronPage(JobPage):
    """Neutron route plotter on the live Spansh source."""

    STATUS_RUNNING = "Идёт расчёт..."
    STATUS_CANCELLED = "Расчёт отменён"

    def __init__(
        self,
        runtime: StratumRuntime,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(runtime, parent, initial_status="Маршрут не рассчитан")
        self._route = None
        #: The fuel verdict for the current route; see ``_apply``.
        self._fuel = None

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

        self._bind_job(
            ready=runtime.neutron_ready,
            failed=runtime.neutron_failed,
            cancelled=runtime.neutron_cancelled,
            progress=runtime.neutron_progress,
            busy=runtime.busy_changed,
        )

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

        self.calculate_button = primary_button("Рассчитать")
        card.body.addWidget(
            action_row(self.calculate_button, self.cancel_button)
        )

        card.body.addWidget(self.progress)
        card.body.addWidget(self.status)

        self.calculate_button.clicked.connect(self._calculate)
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
        self.table.stretch_section(1)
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

        self._begin_job()
        if not self._runtime.start_neutron(
            start,
            end,
            jump_range,
            self.neutron_check.isChecked(),
        ):
            self._job_declined()

    def job_primary(self):
        return self.calculate_button

    def job_controls(self) -> tuple[QWidget, ...]:
        return (
            self.start_edit,
            self.end_edit,
            self.jump_edit,
            self.neutron_check,
        )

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
            # The fuel verdict is part of the result, not a transient hint: a
            # theme switch that dropped it would show a flyable-looking route
            # that cannot actually be flown.
            "fuel": self._fuel,
            "status": self.status.text(),
        }

    def restore_theme_state(self, state: dict[str, object]) -> None:
        self.start_edit.setText(str(state["start"]))
        self.end_edit.setText(str(state["end"]))
        self.jump_edit.setText(str(state["jump"]))
        self.neutron_check.setChecked(bool(state["neutron"]))
        route = state["route"]
        if route is not None:
            self._apply(route, state.get("fuel"))
        self.status.setText(str(state["status"]))

    def _on_ready(self, outcome: NeutronOutcome) -> None:
        fuel = getattr(outcome, "fuel", None)
        self._apply(outcome.route, fuel)
        message = (
            f"Маршрут: {outcome.route.total_jumps} прыжков, "
            f"{outcome.route.total_ly:.0f} св. лет"
        )
        if fuel is not None and not fuel.safe:
            # A route that cannot be flown is the first thing to say: the count
            # of jumps is meaningless if the ship strands halfway.
            message = f"{fuel.problems[0]}. {message}"
        self.notified.emit(message)

    def _apply(self, route, fuel=None) -> None:
        self._route = route
        self._fuel = fuel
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
        self.table.set_rows(rows, accent_columns={5})
        self.count_label.setText(
            f"{len(route.jumps)} точек · {route.total_jumps} прыжков"
        )
        self.empty.setVisible(not rows)
        if fuel is not None and not fuel.safe:
            # The route says "refuel here" at a star that cannot be scooped, so
            # the ship would strand.  This outranks the injection note: it is a
            # route that cannot be flown at all.
            self.warning.setText(
                "; ".join(fuel.problems)
                + ". Маршрут в этом виде невыполним: выберите другой режим "
                "или уменьшите дистанцию прыжка."
            )
            self.warning.show()
        elif fuel is not None and fuel.warnings:
            self.warning.setText("; ".join(fuel.warnings))
            self.warning.show()
        elif route.injection_warning:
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

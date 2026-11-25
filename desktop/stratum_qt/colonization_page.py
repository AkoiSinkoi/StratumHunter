"""The Colonisation page: claimable systems within the game's 15 ly rule.

The branch is a real :class:`Branch`, so a hop over 15 ly is refused by the
domain object rather than by the screen.  The candidates and the anchor's
stations come from Spansh through :class:`StratumRuntime`; the local claim
predicate, hide-occupied switch and branch extension are the same code the Tk
tab uses.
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

from stratum_desktop.colonization import (
    COLONY_RANGE_LY,
    DEFAULT_LIMIT,
    MAX_LIMIT,
    station_summary,
)
from stratum_desktop.galaxy import Station, SystemHit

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
from .runtime import ColonizationOutcome, StratumRuntime
from .widgets import GlassCard, NO_DATA, StatTile, ThinProgress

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


def _logistics_text(
    anchor_name: str,
    stations: tuple[Station, ...] | list[Station],
    total: int | None = None,
    error: str = "",
) -> str:
    if error:
        return f"Станции якоря не загружены: {error}"
    summary = station_summary(stations)
    shown = len(stations)
    head = (
        f"Станции {anchor_name}: показано {shown}"
        + (f" из {total}" if total is not None and total > shown else "")
        + f"; постоянных портов: {summary.permanent_count}; "
        f"контактов колонизации: {summary.contact_count}; площадок "
        f"строительства: {summary.depot_count}."
    )
    if not stations:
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
    """Claimable systems around one anchor on the live Spansh source."""

    notified = Signal(str)

    def __init__(
        self,
        runtime: StratumRuntime,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self._runtime = runtime
        self._branch = None
        self._anchor = None
        self._result = None
        self._hits: list[SystemHit] = []
        self._selected: SystemHit | None = None
        self._stations: tuple[Station, ...] = ()
        self._station_total: int | None = None
        self._station_note = ""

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

        settings = runtime.settings
        self.start_edit.setText(settings.colonization_start_system)
        self.limit_edit.setText(str(settings.colonization_limit))
        self.hide_check.setChecked(settings.colonization_hide_occupied)
        self._sync_continue()

        runtime.colonization_ready.connect(self._on_ready)
        runtime.colonization_failed.connect(self._on_failed)
        runtime.colonization_cancelled.connect(self._on_cancelled)
        runtime.colonization_progress.connect(self._on_progress)
        runtime.busy_changed.connect(self._set_busy)

    # ----------------------------------------------------------------- build

    def _build_form(self) -> GlassCard:
        card = GlassCard()
        card.add_header("Колония")

        self.start_edit = QLineEdit()
        self.start_edit.setPlaceholderText("Начальная система ветки")
        self.limit_edit = QLineEdit()
        self.limit_edit.setAlignment(Qt.AlignRight)
        self.limit_edit.setFixedWidth(80)
        self.hide_check = checkbox(
            "Скрывать системы с постоянным портом", True
        )

        card.body.addWidget(field("Начальная система", self.start_edit))
        card.body.addWidget(field("Лимит результатов", self.limit_edit))
        card.body.addWidget(self.hide_check)
        card.body.addWidget(
            note(
                f"Правило {COLONY_RANGE_LY:g} св. лет и проверка кандидата — "
                "настоящие: население 0, нет флага колонизации, нет пропуска, "
                "есть тела. Spansh отдаёт строки, фильтр применяется локально."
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
        self.status = QLabel("Поиск не выполнялся")
        self.status.setObjectName("Buffer")
        self.status.setWordWrap(True)
        card.body.addWidget(self.status)

        self.new_button.clicked.connect(self._new_branch)
        self.continue_button.clicked.connect(self._continue_branch)
        self.cancel_button.clicked.connect(self._cancel)
        self.start_edit.returnPressed.connect(self._new_branch)
        self.limit_edit.returnPressed.connect(self._new_branch)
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
        self.found_tile = StatTile("Найдено", NO_DATA)
        self.scanned_tile = StatTile("Просмотрено", NO_DATA)
        self.branch_tile = StatTile("В ветке", NO_DATA)
        grid.addWidget(self.found_tile, 0, 0)
        grid.addWidget(self.scanned_tile, 0, 1)
        grid.addWidget(self.branch_tile, 1, 0)
        card.body.addLayout(grid)
        self.totals_note = body_text("Поиск не выполнялся")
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
        self.table.set_spec(SYSTEM_COLUMNS, [])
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
        name = self.start_edit.text().strip()
        if not name:
            self.notified.emit("Укажите начальную систему колонизации")
            return
        limit = self._read_limit()
        if limit is None:
            return
        self.status.setText("Идёт поиск...")
        self.progress.start("Соединение со Spansh…")
        if not self._runtime.start_colonization(
            name, limit, self.hide_check.isChecked()
        ):
            self.progress.stop()

    def _continue_branch(self) -> None:
        if self._branch is None:
            self.notified.emit("Сначала начните ветку")
            return
        if self._selected is None:
            self.notified.emit("Выберите систему в таблице")
            return
        limit = self._read_limit()
        if limit is None:
            return
        self.status.setText("Идёт поиск...")
        self.progress.start("Соединение со Spansh…")
        if not self._runtime.start_colonization(
            self._branch.last.name,
            limit,
            self.hide_check.isChecked(),
            branch=self._branch,
            extend_to=self._selected.system,
        ):
            self.progress.stop()

    def _cancel(self) -> None:
        self._runtime.cancel()

    def _sync_continue(self) -> None:
        self.continue_button.setEnabled(
            self._branch is not None and self._selected is not None
        )

    def _set_busy(self, busy: bool) -> None:
        for widget in (
            self.start_edit,
            self.limit_edit,
            self.hide_check,
            self.new_button,
        ):
            widget.setEnabled(not busy)
        self.cancel_button.setEnabled(busy)
        if busy:
            self.continue_button.setEnabled(False)
        else:
            self._sync_continue()
        if not busy:
            self.progress.stop()

    # ------------------------------------------------------------------ state

    @property
    def branch(self):
        return self._branch

    @property
    def result(self):
        return self._result

    def theme_state(self) -> dict[str, object]:
        return {
            "start": self.start_edit.text(),
            "limit": self.limit_edit.text(),
            "hide": self.hide_check.isChecked(),
            "result": self._result,
            "branch": self._branch,
            "stations": self._stations_payload(),
            "status": self.status.text(),
            "detail": self.detail.text(),
        }

    def _stations_payload(
        self,
    ) -> tuple[tuple[Station, ...], int | None, str]:
        # The station tuple is already on the page's last application; keep it
        # alongside the total and note so the rebuild does not fetch again.
        return (self._stations, self._station_total, self._station_note)

    def restore_theme_state(self, state: dict[str, object]) -> None:
        self.start_edit.setText(str(state["start"]))
        self.limit_edit.setText(str(state["limit"]))
        self.hide_check.setChecked(bool(state["hide"]))
        payload = state["stations"]
        stations, total, note = payload  # type: ignore[misc]
        result = state["result"]
        branch = state["branch"]
        if result is not None and branch is not None:
            self._apply(result, branch, tuple(stations), total, str(note))
        self.status.setText(str(state["status"]))
        self.detail.setText(str(state["detail"]))

    def _on_progress(self, fraction, text: str) -> None:
        self.progress.start(text)
        percent = 0 if fraction is None else int(max(0.0, min(1.0, fraction)) * 100)
        self.progress.set_progress(percent, text)
        self.status.setText(text)

    def _on_ready(self, outcome: ColonizationOutcome) -> None:
        self._apply(
            outcome.result,
            outcome.branch,
            outcome.stations,
            outcome.station_total,
            outcome.station_note,
        )
        if outcome.result.empty:
            self.notified.emit("Кандидатов нет")
        else:
            self.notified.emit(
                f"Ветка: {outcome.branch.label()} · "
                f"найдено {len(outcome.result.hits)}"
            )

    def _on_failed(self, message: str) -> None:
        self.status.setText(f"Ошибка: {message}")
        self.progress.stop()
        self.notified.emit(message)

    def _on_cancelled(self) -> None:
        self.status.setText("Поиск отменён")
        self.progress.stop()
        self.notified.emit("Поиск отменён")

    def _apply(
        self,
        result,
        branch,
        stations: tuple[Station, ...],
        station_total: int | None,
        station_note: str,
    ) -> None:
        self._result = result
        self._branch = branch
        self._anchor = branch.last
        self._hits = list(result.hits)
        self._selected = None
        self._stations = tuple(stations)
        self._station_total = station_total
        self._station_note = station_note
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
        total_note = (
            f" · всего {result.total}" if result.total is not None else ""
        )
        self.totals_note.setText(
            f"Якорь: {result.query.anchor.name} · радиус "
            f"{result.query.radius_ly:g} св. лет · "
            f"порты {'скрыты' if result.query.hide_occupied else 'показаны'}"
            f"{total_note}"
        )

        self.logistics.setText(
            _logistics_text(
                self._anchor.name,
                stations,
                station_total,
                station_note,
            )
        )
        if result.empty:
            self.status.setText(
                f"Кандидатов нет: {result.scanned} строк просмотрено. "
                "Снимите скрытие постоянных портов или смените якорь."
            )
        else:
            self.status.setText(
                f"Найдено систем: {len(rows)} из {result.scanned} просмотренных"
            )
        self.progress.stop()
        self._sync_continue()

    def _select_row(self, index) -> None:
        row = index.row()
        if 0 <= row < len(self._hits):
            self._selected = self._hits[row]
            self.detail.setText(_system_detail(self._selected))
            self._sync_continue()


__all__ = ["ColonizationPage", "SYSTEM_COLUMNS"]

"""The Terraform page: a radius search over the game's own terraform flag.

The form, totals and body table mirror the Tk tab.  ``collect_terraform_hits``
walks Spansh pages through :class:`StratumRuntime`, so the result limit, the
scan ceiling and the local arrival filter are the same ones the Tk worker uses.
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

from stratum_desktop.terraform import (
    LANDABLE_ANY,
    LANDABLE_CHOICES,
    MAX_LIMIT,
    MAX_RADIUS_LY,
    SUBTYPES,
)

from .forms import action_row, body_text, field, ghost_button, note, pair, primary_button
from .models import Column, DataTable
from .page_shell import PageScroll
from .runtime import StratumRuntime, TerraformOutcome
from .widgets import GlassCard, NO_DATA, StatTile, ThinProgress

_ANY_SUBTYPE = "Любой"
_LANDABLE_BY_LABEL = {label: value for label, value in LANDABLE_CHOICES}
_LANDABLE_LABELS = {value: label for label, value in LANDABLE_CHOICES}

BODY_COLUMNS: list[Column] = [
    Column("Система", 145),
    Column("Тело", 155),
    Column("Подтип", 165),
    Column("Атмосфера", 135),
    Column("Посадка", 66, Qt.AlignCenter),
    Column("Гравитация, g", 86, Qt.AlignCenter),
    Column("Темп., K", 74, Qt.AlignCenter),
    Column("Давление, атм", 88, Qt.AlignCenter),
    Column("Прибытие, св. с", 98, Qt.AlignCenter),
    Column("От старта, св. лет", 125, Qt.AlignCenter),
]


def _number(value: float | None, digits: int = 1) -> str:
    return "—" if value is None else f"{value:.{digits}f}"


def _body_detail(hit) -> str:
    body = hit.body
    return (
        f"{body.name} — {hit.system.name}\n"
        f"Подтип: {body.subtype or '—'}\n"
        f"Атмосфера: {body.atmosphere or '—'}\n"
        f"Посадка: {'да' if body.is_landable else 'нет'}\n"
        f"Гравитация: {_number(body.gravity, 2)} g\n"
        f"Температура: {_number(body.temperature, 0)} K\n"
        f"Давление: {_number(body.pressure, 3)} атм\n"
        f"До прибытия: {_number(body.distance_to_arrival, 0)} св. с\n"
        f"От старта: {hit.distance:.1f} св. лет\n"
        f"Радиус: {_number(body.radius, 0)} км · "
        f"Масса: {_number(body.earth_masses, 2)} M⊕\n"
        f"Вулканизм: {body.volcanism or '—'}"
    )


class TerraformPage(QWidget):
    """Radius search over terraformable bodies on the live Spansh source."""

    notified = Signal(str)

    def __init__(
        self,
        runtime: StratumRuntime,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self._runtime = runtime
        self._result = None
        self._hits: list = []

        shell = PageScroll(self)
        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.addWidget(shell)
        self.shell = shell

        shell.add_left(self._build_form())
        shell.add_right(self._build_totals())
        shell.add_right(self._build_detail())
        shell.add_full(self._build_results())
        shell.seal()

        settings = runtime.settings
        self.start_edit.setText(settings.terraform_start_system)
        self.radius_edit.setText(f"{settings.terraform_radius_ly:g}")
        self.limit_edit.setText(str(settings.terraform_limit))
        subtype = settings.terraform_subtype
        self.subtype_select.setCurrentIndex(
            self.subtype_select.findText(subtype)
            if subtype and self.subtype_select.findText(subtype) >= 0
            else 0
        )
        landable_label = _LANDABLE_LABELS.get(settings.terraform_landable)
        if landable_label:
            self.landable_select.setCurrentText(landable_label)
        if settings.terraform_max_arrival_ls > 0:
            self.arrival_edit.setText(f"{settings.terraform_max_arrival_ls:g}")

        runtime.terraform_ready.connect(self._on_ready)
        runtime.terraform_failed.connect(self._on_failed)
        runtime.terraform_cancelled.connect(self._on_cancelled)
        runtime.terraform_progress.connect(self._on_progress)
        runtime.busy_changed.connect(self._set_busy)

    # ----------------------------------------------------------------- build

    def _build_form(self) -> GlassCard:
        card = GlassCard()
        card.add_header("Терраформируемые")

        self.start_edit = QLineEdit()
        self.start_edit.setPlaceholderText("Стартовая система")
        self.radius_edit = QLineEdit()
        self.radius_edit.setAlignment(Qt.AlignRight)
        self.limit_edit = QLineEdit()
        self.limit_edit.setAlignment(Qt.AlignRight)
        self.subtype_select = _combo([_ANY_SUBTYPE, *SUBTYPES])
        self.landable_select = _combo([label for label, _ in LANDABLE_CHOICES])
        self.arrival_edit = QLineEdit()
        self.arrival_edit.setPlaceholderText("без ограничения")
        self.arrival_edit.setAlignment(Qt.AlignRight)

        card.body.addWidget(field("Стартовая система", self.start_edit))
        card.body.addWidget(
            pair(
                field("Радиус поиска", self.radius_edit, suffix="св. лет"),
                field("Лимит результатов", self.limit_edit),
            )
        )
        card.body.addWidget(field("Подтип тела", self.subtype_select))
        card.body.addWidget(field("Посадка", self.landable_select))
        card.body.addWidget(
            field("Дальность прибытия", self.arrival_edit, suffix="св. с")
        )
        card.body.addWidget(
            note(
                "Spansh ищет по статусу Terraformable; подтип, посадка и "
                "дальность прибытия проверяются локально на тех же строках. "
                "Дальность прибытия — фильтр экрана, сервер её не ограничивает."
            )
        )

        self.cancel_button = ghost_button("Отмена")
        self.cancel_button.setEnabled(False)
        self.search_button = primary_button("Искать")
        card.body.addWidget(action_row(self.search_button, self.cancel_button))

        self.progress = ThinProgress()
        card.body.addWidget(self.progress)
        self.status = QLabel("Поиск не выполнялся")
        self.status.setObjectName("Buffer")
        self.status.setWordWrap(True)
        card.body.addWidget(self.status)

        self.search_button.clicked.connect(self._search)
        self.cancel_button.clicked.connect(self._cancel)
        self.start_edit.returnPressed.connect(self._search)
        self.radius_edit.returnPressed.connect(self._search)
        self.limit_edit.returnPressed.connect(self._search)
        self.arrival_edit.returnPressed.connect(self._search)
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
        self.radius_tile = StatTile("Радиус", NO_DATA)
        grid.addWidget(self.found_tile, 0, 0)
        grid.addWidget(self.scanned_tile, 0, 1)
        grid.addWidget(self.radius_tile, 1, 0)
        card.body.addLayout(grid)
        self.totals_note = body_text("Поиск не выполнялся")
        card.body.addWidget(self.totals_note)
        card.body.addWidget(
            note(
                "«Просмотрено» — сколько строк пришло от Spansh, а не сколько "
                "тел подошло. Лимит результата и потолок просмотра "
                "показываются честно."
            )
        )
        return card

    def _build_detail(self) -> GlassCard:
        card = GlassCard()
        card.add_header("Тело")
        self.detail = body_text(
            "Выберите тело в таблице, чтобы увидеть его параметры."
        )
        card.body.addWidget(self.detail)
        return card

    def _build_results(self) -> GlassCard:
        card = GlassCard()
        self.count_label = QLabel("")
        self.count_label.setObjectName("Muted")
        card.add_header("Результаты", right=self.count_label)
        self.table = DataTable()
        self.table.setMinimumHeight(340)
        self.table.set_spec(BODY_COLUMNS, [])
        card.body.addWidget(self.table)
        self.empty = note("Ничего не найдено. Измените радиус или фильтры.")
        card.body.addWidget(self.empty)
        self.table.clicked.connect(self._select_row)
        return card

    # ---------------------------------------------------------------- actions

    def _search(self) -> None:
        start = self.start_edit.text().strip()
        if not start:
            self.notified.emit("Укажите стартовую систему")
            return
        try:
            radius = float(self.radius_edit.text().replace(",", "."))
        except ValueError:
            self.notified.emit("Радиус поиска должен быть числом больше нуля")
            return
        if radius <= 0:
            self.notified.emit("Радиус поиска должен быть числом больше нуля")
            return
        if radius > MAX_RADIUS_LY:
            self.notified.emit(
                f"Радиус поиска не должен превышать {MAX_RADIUS_LY:g} св. лет"
            )
            return
        try:
            limit = int(self.limit_edit.text().strip())
        except ValueError:
            self.notified.emit(
                f"Лимит результатов должен быть целым числом от 1 до {MAX_LIMIT}"
            )
            return
        if not 1 <= limit <= MAX_LIMIT:
            self.notified.emit(
                f"Лимит результатов должен быть целым числом от 1 до {MAX_LIMIT}"
            )
            return
        arrival_text = self.arrival_edit.text().strip().replace(",", ".")
        arrival: float | None = None
        if arrival_text:
            try:
                arrival = float(arrival_text)
            except ValueError:
                self.notified.emit(
                    "Дальность прибытия должна быть числом больше нуля или пустой"
                )
                return
            if arrival <= 0:
                self.notified.emit(
                    "Дальность прибытия должна быть числом больше нуля или пустой"
                )
                return

        subtype = self.subtype_select.currentText()
        if subtype == _ANY_SUBTYPE:
            subtype = ""
        landable = _LANDABLE_BY_LABEL.get(
            self.landable_select.currentText(), LANDABLE_ANY
        )

        self.status.setText("Идёт поиск...")
        self.progress.start("Соединение со Spansh…")
        if not self._runtime.start_terraform(
            start,
            radius,
            limit,
            subtype=subtype,
            landable=landable,
            max_arrival_ls=arrival,
        ):
            self.progress.stop()

    def _cancel(self) -> None:
        self._runtime.cancel()

    def _set_busy(self, busy: bool) -> None:
        for widget in (
            self.start_edit,
            self.radius_edit,
            self.limit_edit,
            self.subtype_select,
            self.landable_select,
            self.arrival_edit,
        ):
            widget.setEnabled(not busy)
        self.search_button.setEnabled(not busy)
        self.cancel_button.setEnabled(busy)
        if not busy:
            self.progress.stop()

    # ------------------------------------------------------------------ state

    @property
    def result(self):
        return self._result

    def theme_state(self) -> dict[str, object]:
        return {
            "start": self.start_edit.text(),
            "radius": self.radius_edit.text(),
            "limit": self.limit_edit.text(),
            "subtype": self.subtype_select.currentText(),
            "landable": self.landable_select.currentText(),
            "arrival": self.arrival_edit.text(),
            "result": self._result,
            "status": self.status.text(),
            "detail": self.detail.text(),
        }

    def restore_theme_state(self, state: dict[str, object]) -> None:
        self.start_edit.setText(str(state["start"]))
        self.radius_edit.setText(str(state["radius"]))
        self.limit_edit.setText(str(state["limit"]))
        subtype = self.subtype_select.findText(str(state["subtype"]))
        self.subtype_select.setCurrentIndex(subtype if subtype >= 0 else 0)
        landable = self.landable_select.findText(str(state["landable"]))
        self.landable_select.setCurrentIndex(landable if landable >= 0 else 0)
        self.arrival_edit.setText(str(state["arrival"]))
        result = state["result"]
        if result is not None:
            self._apply(result)
        self.status.setText(str(state["status"]))
        self.detail.setText(str(state["detail"]))

    def _on_progress(self, fraction, text: str) -> None:
        self.progress.start(text)
        percent = 0 if fraction is None else int(max(0.0, min(1.0, fraction)) * 100)
        self.progress.set_progress(percent, text)
        self.status.setText(text)

    def _on_ready(self, outcome: TerraformOutcome) -> None:
        self._apply(outcome.result)
        if outcome.result.empty:
            self.notified.emit("Ничего не найдено")
        else:
            self.notified.emit(f"Найдено тел: {len(outcome.result.hits)}")

    def _on_failed(self, message: str) -> None:
        self.status.setText(f"Ошибка: {message}")
        self.progress.stop()
        self.notified.emit(message)

    def _on_cancelled(self) -> None:
        self.status.setText("Поиск отменён")
        self.progress.stop()
        self.notified.emit("Поиск отменён")

    def _apply(self, result) -> None:
        self._result = result
        self._hits = list(result.hits)
        rows = [
            [
                hit.system.name,
                hit.body.name,
                hit.body.subtype or "—",
                hit.body.atmosphere or "—",
                "да" if hit.body.is_landable else "нет",
                _number(hit.body.gravity, 2),
                _number(hit.body.temperature, 0),
                _number(hit.body.pressure, 3),
                _number(hit.body.distance_to_arrival, 0),
                f"{hit.distance:.1f}",
            ]
            for hit in self._hits
        ]
        self.table.set_spec(BODY_COLUMNS, rows, accent_columns={4})
        self.count_label.setText(f"{len(rows)} тел")
        self.empty.setVisible(not rows)
        self.found_tile.set_value(str(len(rows)))
        self.scanned_tile.set_value(str(result.scanned))
        self.radius_tile.set_value(f"{result.query.radius_ly:g}")

        parts = [
            f"{result.query.reference.name} · радиус "
            f"{result.query.radius_ly:g} св. лет",
            f"подтип: {result.query.subtype or 'любой'}",
            f"посадка: {result.query.landable}",
        ]
        if result.query.max_arrival_ls is not None:
            parts.append(f"прибытие ≤ {result.query.max_arrival_ls:g} св. с")
        if result.limit_reached:
            parts.append(f"достигнут лимит {result.query.limit}")
        if result.scan_limited:
            parts.append("достигнут потолок просмотра")
        self.totals_note.setText(" · ".join(parts))
        if rows:
            self.detail.setText(
                "Выберите тело в таблице, чтобы увидеть его параметры."
            )
            self.status.setText(
                f"Найдено тел: {len(rows)} из {result.scanned} просмотренных"
            )
        else:
            self.detail.setText("Подходящих тел нет.")
            self.status.setText("Ничего не найдено")
        self.progress.stop()

    def _select_row(self, index) -> None:
        row = index.row()
        if 0 <= row < len(self._hits):
            self.detail.setText(_body_detail(self._hits[row]))


def _combo(items: list[str]):
    from .widgets import SelectField

    field_widget = SelectField()
    field_widget.addItems(items)
    return field_widget


__all__ = ["BODY_COLUMNS", "TerraformPage"]

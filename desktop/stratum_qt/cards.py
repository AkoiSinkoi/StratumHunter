"""The three side cards: ship, seed envelopes and results."""

from __future__ import annotations

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (
    QFrame,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QSizePolicy,
    QStackedWidget,
    QVBoxLayout,
    QWidget,
)

from stratum_desktop.learning import SeedEnvelopeSummary
from stratum_desktop.ships import fuel_text, jump_text

from .data import DEFAULT_SHIP, SHIP_OPTIONS, RouteSnapshot, ShipOption
from .models import (
    PLANET_COLUMNS,
    SORT_OPTIONS,
    SYSTEM_COLUMNS,
    DataTable,
    ordered_results,
    planet_rows,
    system_rows,
)
from .theme import BODY, DISPLAY, PALETTE, rgba
from .widgets import Badge, GlassCard, SelectField, ShipEmblem, StatTile


class ShipCard(GlassCard):
    ship_changed = Signal(str)

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.add_header("Корабль", badge=Badge("из журнала", "ok"))
        self._ship: ShipOption = DEFAULT_SHIP

        identity = QHBoxLayout()
        identity.setContentsMargins(0, 0, 0, 0)
        identity.setSpacing(12)
        self._emblem = ShipEmblem(self._ship.profile)
        identity.addWidget(self._emblem, alignment=Qt.AlignTop)
        names = QVBoxLayout()
        names.setContentsMargins(0, 2, 0, 0)
        names.setSpacing(2)
        self._name = QLabel(self._ship.profile.name)
        self._name.setStyleSheet(
            f"font-family: '{DISPLAY}'; font-size: 16pt; font-weight: 700;"
            f" color: {PALETTE.text_fg};"
        )
        self._role = QLabel(self._ship.profile.role)
        self._role.setObjectName("Muted")
        names.addWidget(self._name)
        names.addWidget(self._role)
        names.addStretch(1)
        identity.addLayout(names, stretch=1)
        self.body.addLayout(identity)

        stats = QHBoxLayout()
        stats.setContentsMargins(0, 4, 0, 0)
        stats.setSpacing(16)
        self._jump = StatTile("Дальность", jump_text(self._ship.jump_range))
        self._fuel = StatTile(
            "Топливо", fuel_text(self._ship.fuel, self._ship.fuel_capacity)
        )
        stats.addWidget(self._jump)
        stats.addWidget(self._fuel)
        self.body.addLayout(stats)

        self._selector = SelectField()
        for option in SHIP_OPTIONS:
            self._selector.addItem(option.label, option.key)
        self._selector.setCurrentIndex(0)
        self._selector.changed.connect(self._on_selected)
        self.body.addWidget(self._selector)
        self.body.addStretch(1)

    def _on_selected(self, index: int) -> None:
        key = self._selector.itemData(index)
        for option in SHIP_OPTIONS:
            if option.key == key:
                self.set_ship(option)
                self.ship_changed.emit(option.key)
                return

    def set_ship(self, option: ShipOption) -> None:
        self._ship = option
        self._emblem.set_profile(option.profile)
        self._name.setText(option.profile.name)
        self._role.setText(option.profile.role)
        self._jump.set_value(jump_text(option.jump_range))
        self._fuel.set_value(fuel_text(option.fuel, option.fuel_capacity))
        index = self._selector.findData(option.key)
        if index >= 0 and index != self._selector.currentIndex():
            self._selector.blockSignals(True)
            self._selector.setCurrentIndex(index)
            self._selector.blockSignals(False)


class SeedRow(QFrame):
    def __init__(
        self,
        values: tuple[str, str, str, str, str],
        *,
        alternate: bool,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        if alternate:
            self.setStyleSheet(
                f"QFrame {{ background: {rgba(PALETTE.row_alt_bg, 120)};"
                " border: none; border-radius: 4px; }"
            )
        row = QHBoxLayout(self)
        row.setContentsMargins(7, 2, 7, 2)
        row.setSpacing(8)
        widths = (0, 30, 82, 62, 70)
        for index, text in enumerate(values):
            label = QLabel(text)
            label.setStyleSheet(
                f"color: {PALETTE.accent_fg if index == 1 else PALETTE.text_fg};"
                f" font-family: '{DISPLAY if index else BODY}';"
                f" font-size: 8.5pt;"
                f" font-weight: {'700' if index == 1 else '400'};"
                " background: transparent; border: none;"
            )
            label.setAlignment(Qt.AlignRight | Qt.AlignVCenter if index else Qt.AlignLeft | Qt.AlignVCenter)
            if widths[index]:
                label.setFixedWidth(widths[index])
            if index == 0:
                label.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Preferred)
            row.addWidget(label)


class SeedCard(GlassCard):
    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.add_header("Seed-конверты")
        self._summary = QLabel("")
        self._summary.setObjectName("Muted")
        self._summary.setWordWrap(True)
        self.body.addWidget(self._summary)
        self._table = QWidget()
        self._table_layout = QVBoxLayout(self._table)
        self._table_layout.setContentsMargins(0, 2, 0, 0)
        self._table_layout.setSpacing(2)
        self.body.addWidget(self._table)
        self.body.addStretch(1)
        self._rows: list[QWidget] = []

    def set_summary(self, summary: SeedEnvelopeSummary) -> None:
        while self._table_layout.count():
            item = self._table_layout.takeAt(0)
            widget = item.widget()
            if widget is not None:
                widget.deleteLater()
        self._rows.clear()

        if summary.total:
            self._summary.setText(
                f"{summary.total} находки · max T {summary.max_temperature:.1f} K"
                f" · выше {summary.soft_ceiling:g} K: {summary.above_soft_ceiling}"
            )
        else:
            self._summary.setText("Нет данных аудита.")

        header = QHBoxLayout()
        header.setContentsMargins(7, 0, 7, 0)
        header.setSpacing(8)
        titles = ("ВЕТКА", "N", "T, K", "G", "P, АТМ")
        widths = (0, 30, 82, 62, 70)
        for index, text in enumerate(titles):
            label = QLabel(text)
            label.setObjectName("Caption")
            label.setStyleSheet(
                f"color: {PALETTE.muted_fg}; font-family: '{DISPLAY}';"
                " font-size: 7pt; font-weight: 700; letter-spacing: 0.8px;"
            )
            label.setAlignment(Qt.AlignRight | Qt.AlignVCenter if index else Qt.AlignLeft | Qt.AlignVCenter)
            if widths[index]:
                label.setFixedWidth(widths[index])
            if index == 0:
                label.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Preferred)
            header.addWidget(label)
        header_widget = QWidget()
        header_widget.setLayout(header)
        self._table_layout.addWidget(header_widget)
        self._rows.append(header_widget)
        divider = QFrame()
        divider.setFixedHeight(1)
        divider.setStyleSheet(f"background: {rgba(PALETTE.border_fg, 150)};")
        self._table_layout.addWidget(divider)
        self._rows.append(divider)

        for index, atmosphere in enumerate(sorted(summary.envelopes)):
            item = summary.envelopes[atmosphere]
            values = (
                atmosphere,
                str(int(item["count"])),
                f"{float(item['min_temperature']):.0f}–{float(item['max_temperature']):.0f}",
                f"{float(item['min_gravity']):.2f}–{float(item['max_gravity']):.2f}",
                f"{float(item['min_pressure']):.3f}–{float(item['max_pressure']):.3f}",
            )
            row = SeedRow(values, alternate=bool(index % 2))
            self._table_layout.addWidget(row)
            self._rows.append(row)


class ResultsCard(GlassCard):
    copy_requested = Signal()
    export_requested = Signal()
    train_requested = Signal()
    planet_activated = Signal(int)

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._snapshot: RouteSnapshot | None = None
        #: What the commander typed in the "Найдено" column, keyed by system
        #: id64 so a re-sort, a tab switch or a recalculation does not lose it.
        self._found_counts: dict[int, str] = {}
        self._system_ids: list[int] = []

        sort_wrap = QWidget()
        sort_row = QHBoxLayout(sort_wrap)
        sort_row.setContentsMargins(0, 0, 0, 0)
        sort_row.setSpacing(6)
        caption = QLabel("СОРТИРОВКА")
        caption.setObjectName("Caption")
        sort_row.addWidget(caption)
        self._sort = SelectField()
        self._sort.addItems(list(SORT_OPTIONS))
        self._sort.setFixedWidth(222)
        self._sort.changed.connect(lambda _index: self._render_systems())
        sort_row.addWidget(self._sort)
        self.add_header("Результаты", right=sort_wrap)

        from .chrome import SegmentedControl

        self._tabs = SegmentedControl(
            ["Системы", "Топ-10 планет", "Проверочная остановка"]
        )
        self.body.addWidget(self._tabs)
        self._stack = QStackedWidget()
        self._stack.setFixedHeight(330)
        self._tabs.changed.connect(self._stack.setCurrentIndex)

        self._systems = DataTable()
        self._planets = DataTable()
        self._planets.doubleClicked.connect(
            lambda index: self.planet_activated.emit(index.row())
        )
        self._stack.addWidget(self._systems)
        self._stack.addWidget(self._planets)
        empty = QWidget()
        empty_row = QVBoxLayout(empty)
        empty_row.setContentsMargins(0, 0, 0, 0)
        empty_row.addStretch(1)
        note = QLabel("Проверочная остановка появится после расчёта.")
        note.setObjectName("Muted")
        note.setAlignment(Qt.AlignCenter)
        empty_row.addWidget(note)
        empty_row.addStretch(1)
        self._stack.addWidget(empty)
        self.body.addWidget(self._stack)

        actions = QHBoxLayout()
        actions.setContentsMargins(0, 2, 0, 0)
        actions.setSpacing(9)
        self._export = QPushButton("Экспорт CSV")
        self._export.setObjectName("Primary")
        self._export.setCursor(Qt.PointingHandCursor)
        self._export.clicked.connect(lambda: self.export_requested.emit())
        self._copy = QPushButton("Скопировать топ-10")
        self._copy.setCursor(Qt.PointingHandCursor)
        self._copy.clicked.connect(lambda: self.copy_requested.emit())
        self._train = QPushButton("Проверить дообучение")
        self._train.setObjectName("Ghost")
        self._train.setCursor(Qt.PointingHandCursor)
        self._train.clicked.connect(lambda: self.train_requested.emit())
        actions.addWidget(self._export)
        actions.addWidget(self._copy)
        actions.addWidget(self._train)
        actions.addStretch(1)
        self.body.addLayout(actions)

    def set_snapshot(self, snapshot: RouteSnapshot) -> None:
        self._snapshot = snapshot
        self._render_systems()
        self._render_planets()

    def _mode(self) -> str:
        return SORT_OPTIONS.get(self._sort.currentText(), "tour")

    def _render_systems(self) -> None:
        if self._snapshot is None:
            return
        mode = self._mode()
        rows, accent = system_rows(self._snapshot, mode)
        listed = ordered_results(self._snapshot, mode)
        self._system_ids = [item.system.id64 for item in listed]
        for row, item in zip(rows, listed):
            row[13] = self._found_counts.get(item.system.id64, row[13])
        model = self._systems.set_spec(
            SYSTEM_COLUMNS,
            rows,
            editable_columns={13},
            accent_columns=accent,
        )
        model.dataChanged.connect(self._on_system_data_changed)

    def _on_system_data_changed(
        self,
        top_left,
        _bottom_right,
        _roles=None,
    ) -> None:
        if top_left.column() != 13:
            return
        model = self._systems.model()
        if model is None:
            return
        row = top_left.row()
        if 0 <= row < len(self._system_ids):
            value = model.data(top_left, Qt.DisplayRole)
            self._found_counts[self._system_ids[row]] = (
                "" if value is None else str(value)
            )

    def rows_for_export(self) -> list[list[str]]:
        """System rows in the current sort order, with the typed find counts."""
        if self._snapshot is None:
            return []
        mode = self._mode()
        rows, _accent = system_rows(self._snapshot, mode)
        listed = ordered_results(self._snapshot, mode)
        for row, item in zip(rows, listed):
            row[13] = self._found_counts.get(item.system.id64, row[13])
        return rows

    def _render_planets(self) -> None:
        if self._snapshot is None:
            return
        rows, accent = planet_rows(self._snapshot)
        self._planets.set_spec(PLANET_COLUMNS, rows, accent_columns=accent)

    def picks_count(self) -> int:
        return len(self._snapshot.picks) if self._snapshot else 0


__all__ = ["ResultsCard", "SeedCard", "ShipCard"]

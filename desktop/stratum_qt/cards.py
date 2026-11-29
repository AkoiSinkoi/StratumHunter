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
from stratum_desktop.planner import SystemCandidates
from stratum_desktop.ships import fuel_text, jump_text

from .data import DEFAULT_SHIP, SHIP_OPTIONS, RouteSnapshot, ShipOption
from .models import (
    PLANET_COLUMNS,
    SORT_OPTIONS,
    SYSTEM_COLUMNS,
    Column,
    DataTable,
    body_rows_for_export,
    ordered_results,
    planet_rows,
    system_rows,
)
from .theme import BODY, DISPLAY, PALETTE, rgba
from .widgets import Badge, GlassCard, SelectField, ShipEmblem, StatTile

#: Index of the editable "Найдено" column in ``SYSTEM_COLUMNS``.
#: Kept as a name so adding a column cannot silently move the edit target.
_FOUND_COLUMN = 13

VERIFICATION_COLUMNS: list[Column] = [
    Column("Планета", 210),
    Column("Оценка", 95, Qt.AlignCenter),
    Column("Приор", 80, Qt.AlignCenter),
    Column("Расхождение", 100, Qt.AlignCenter),
    Column("Почему проверить", 430),
]


def _parse_count(text: str) -> int | None:
    """``"3"``, ``"3.0"`` and ``"3,0"`` all mean 3; anything else means ``None``."""
    cleaned = text.replace("\u00a0", "").replace(" ", "").replace(",", ".")
    try:
        value = float(cleaned)
    except ValueError:
        return None
    if not value.is_integer():
        return None
    return int(value)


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
        self._options: tuple[ShipOption, ...] = SHIP_OPTIONS
        for option in self._options:
            self._selector.addItem(option.label, option.key)
        self._selector.setCurrentIndex(0)
        self._selector.changed.connect(self._on_selected)
        self.body.addWidget(self._selector)
        self.body.addStretch(1)

    def set_options(self, options: list[ShipOption] | tuple[ShipOption, ...]) -> None:
        """Replace the manual hull list with the live roster."""
        current = self._selector.currentData()
        self._options = tuple(options)
        self._selector.blockSignals(True)
        self._selector.clear()
        for option in self._options:
            self._selector.addItem(option.label, option.key)
        if current is not None:
            index = self._selector.findData(current)
            if index >= 0:
                self._selector.setCurrentIndex(index)
        self._selector.blockSignals(False)

    def _on_selected(self, index: int) -> None:
        key = self._selector.itemData(index)
        for option in self._options:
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
        self._fuel.set_value(
            fuel_text(
                option.fuel,
                option.fuel_capacity,
                on_foot=getattr(option, "on_foot", False),
                vehicle=getattr(option, "vehicle", ""),
            )
        )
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
    traffic_requested = Signal()
    body_requested = Signal()
    planet_activated = Signal(int)

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._snapshot: RouteSnapshot | None = None
        self._training_mode = False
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
        verification = QWidget()
        verification_row = QVBoxLayout(verification)
        verification_row.setContentsMargins(0, 2, 0, 0)
        verification_row.setSpacing(6)
        self._verification_hint = QLabel("Расчёт не выполнялся.")
        self._verification_hint.setObjectName("Muted")
        self._verification_hint.setWordWrap(True)
        verification_row.addWidget(self._verification_hint)
        self._verification = DataTable()
        self._systems_model = self._systems.set_spec(
            SYSTEM_COLUMNS,
            [],
            editable_columns={_FOUND_COLUMN},
            accent_columns={11, 12},
        )
        self._systems_model.dataChanged.connect(self._on_system_data_changed)
        self._planets.set_spec(PLANET_COLUMNS, [], accent_columns={3})
        self._verification.set_spec(VERIFICATION_COLUMNS, [])
        self._verification.stretch_section(4)
        verification_row.addWidget(self._verification, stretch=1)
        self._stack.addWidget(verification)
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
        self._body = QPushButton("Карточка тела")
        self._body.setObjectName("Ghost")
        self._body.setCursor(Qt.PointingHandCursor)
        self._body.setEnabled(False)
        self._body.clicked.connect(lambda: self.body_requested.emit())
        self._train = QPushButton("Проверить дообучение")
        self._train.setObjectName("Ghost")
        self._train.setCursor(Qt.PointingHandCursor)
        self._train.clicked.connect(lambda: self.train_requested.emit())
        # Visits cost one EDSM request per system, about a second each, so this
        # is an explicit action rather than part of the calculation.
        self._traffic = QPushButton("Проверить визиты")
        self._traffic.setObjectName("Ghost")
        self._traffic.setCursor(Qt.PointingHandCursor)
        self._traffic.setToolTip(
            "Спросить EDSM, сколько командиров заходило в эти системы. "
            "0 визитов — вероятно, first footfall ещё свободен. "
            "Около секунды на систему."
        )
        self._traffic.clicked.connect(lambda: self.traffic_requested.emit())
        actions.addWidget(self._export)
        actions.addWidget(self._copy)
        actions.addWidget(self._body)
        actions.addWidget(self._train)
        actions.addWidget(self._traffic)
        actions.addStretch(1)
        self.body.addLayout(actions)

    def set_snapshot(self, snapshot: RouteSnapshot) -> None:
        self._snapshot = snapshot
        self._training_mode = snapshot.training_mode
        self._body.setEnabled(bool(snapshot.picks))
        self._render_systems()
        self._render_planets()
        self._render_verification()

    def set_training_mode(self, enabled: bool) -> None:
        """Re-render the L-5 tab after the switch moved on the Training page."""
        self._training_mode = bool(enabled)
        self._render_verification()

    def theme_state(self) -> dict[str, object]:
        """Viewer state that belongs to the user, not to the route data."""
        return {
            "found_counts": dict(self._found_counts),
            "sort": self._sort.currentText(),
            "tab": self._tabs._group.checkedId(),
        }

    def restore_theme_state(self, state: dict[str, object]) -> None:
        self._found_counts = dict(state["found_counts"])  # type: ignore[arg-type]
        self._sort.blockSignals(True)
        index = self._sort.findText(str(state["sort"]))
        self._sort.setCurrentIndex(index if index >= 0 else 0)
        self._sort.blockSignals(False)
        tab = int(state["tab"])  # type: ignore[arg-type]
        tab = max(0, min(tab, self._stack.count() - 1))
        self._tabs.set_current(tab)
        self._stack.setCurrentIndex(tab)
        self._render_systems()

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
            row[_FOUND_COLUMN] = self._found_counts.get(
                item.system.id64, row[_FOUND_COLUMN]
            )
        self._systems.set_rows(rows, accent_columns=accent)

    def _on_system_data_changed(
        self,
        top_left,
        _bottom_right,
        _roles=None,
    ) -> None:
        if top_left.column() != _FOUND_COLUMN:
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

    def entries(
        self,
        confirmations: dict[int, tuple[int, tuple[str, ...]]] | None = None,
    ) -> list[tuple[SystemCandidates, int]]:
        """``(system, found_count)`` for every row with a manual or journal count."""
        if self._snapshot is None:
            return []
        confirmed_map = confirmations or {}
        found: list[tuple[SystemCandidates, int]] = []
        for system in ordered_results(self._snapshot, self._mode()):
            key = system.system.id64
            text = self._found_counts.get(key, "").strip()
            confirmed = confirmed_map.get(key, (0, ()))[0]
            if not text:
                if confirmed > 0:
                    found.append((system, confirmed))
                continue
            count = _parse_count(text)
            if count is None:
                raise ValueError(
                    f"{system.system.name}: «{text}» — не целое число"
                )
            if count < 0:
                raise ValueError(
                    f"{system.system.name}: «{text}» — количество находок "
                    "не может быть отрицательным"
                )
            if count > len(system.bodies):
                raise ValueError(
                    f"{system.system.name}: «{text}» больше, чем кандидатов "
                    f"в системе ({len(system.bodies)})"
                )
            found.append((system, count))
        return found

    def clear_entries(self) -> None:
        self._found_counts.clear()
        self._render_systems()

    def rows_for_export(self) -> list[list[str]]:
        """Every scored body, in the Tk export order (probability first)."""
        if self._snapshot is None:
            return []
        return body_rows_for_export(self._snapshot)

    def _render_planets(self) -> None:
        if self._snapshot is None:
            return
        rows, accent = planet_rows(self._snapshot)
        self._planets.set_rows(rows, accent_columns=accent)

    def _render_verification(self) -> None:
        stop = (
            self._snapshot.plan.verification
            if self._snapshot is not None and self._training_mode
            else None
        )
        if self._snapshot is None:
            self._verification_hint.setText("Расчёт не выполнялся.")
        elif not self._training_mode:
            self._verification_hint.setText(
                "Режим обучения выключен. Включите его на странице "
                "«Обучение», чтобы получать проверочные остановки."
            )
        elif stop is None:
            self._verification_hint.setText(
                "Проверочная остановка не выбрана: вне основного маршрута нет "
                "системы с достаточно сильным сигналом."
            )
        else:
            self._verification_hint.setText(
                f"{stop.system.name}: {len(stop.bodies)} тел(а) вне основного "
                "маршрута. Основной маршрут не изменён; это дополнительная "
                "проверка для обучения."
            )

        rows: list[list[str]] = []
        warn: set[int] = set()
        if stop is not None:
            for item in stop.bodies:
                if item.near_threshold:
                    warn.add(len(rows))
                rows.append(
                    [
                        item.body_name,
                        f"{item.probability:.0%}",
                        f"{item.prior:.0%}",
                        (
                            f"{item.divergence:.0%}"
                            if item.divergence >= 0.001
                            else "—"
                        ),
                        " · ".join(item.reasons) or "нет отдельного сигнала",
                    ]
                )
        self._verification.set_rows(rows, warn_rows=warn)

    def picks_count(self) -> int:
        return len(self._snapshot.picks) if self._snapshot else 0


__all__ = ["ResultsCard", "SeedCard", "ShipCard", "VERIFICATION_COLUMNS"]

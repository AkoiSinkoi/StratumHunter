"""The Route page: the composition chosen as the PySide6 template."""

from __future__ import annotations

import csv
from pathlib import Path

from PySide6.QtCore import QRectF, QTimer, Qt, Signal
from PySide6.QtGui import QGuiApplication, QPainter, QPainterPath
from PySide6.QtWidgets import (
    QBoxLayout,
    QCompleter,
    QFileDialog,
    QFrame,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPushButton,
    QScrollArea,
    QVBoxLayout,
    QWidget,
)

from stratum_desktop.planner import PlannerError, RouteProgress, route_progress

from .cards import ResultsCard, SeedCard, ShipCard
from .data import SHIP_OPTIONS, RouteSnapshot, build_snapshot
from .models import SYSTEM_COLUMNS
from .widgets import GlassCard, RingGauge, SelectField, ThinProgress


class RouteCard(GlassCard):
    calculate_clicked = Signal()
    cancel_clicked = Signal()
    system_changed = Signal(int)

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.add_header("Маршрут")
        self._snapshot: RouteSnapshot | None = None

        form = QHBoxLayout()
        form.setContentsMargins(0, 2, 0, 0)
        form.setSpacing(12)
        self.start_edit = QLineEdit("Test 0")
        self.start_edit.setPlaceholderText("Начальная система")
        self.start_edit.setMinimumWidth(220)
        self.jump_edit = QLineEdit("15.0")
        self.jump_edit.setFixedWidth(62)
        self.jump_edit.setAlignment(Qt.AlignRight)
        form.addWidget(self._field("Начальная система", self.start_edit), stretch=1)
        form.addWidget(
            self._field("Дистанция прыжка", self.jump_edit, suffix="св. лет"),
            stretch=0,
        )
        self.body.addLayout(form)

        actions = QHBoxLayout()
        actions.setContentsMargins(0, 0, 0, 0)
        actions.setSpacing(8)
        actions.addStretch(1)
        self.cancel_button = QPushButton("Отмена")
        self.cancel_button.setObjectName("Ghost")
        self.cancel_button.setCursor(Qt.PointingHandCursor)
        self.cancel_button.setEnabled(False)
        self.calculate_button = QPushButton("Рассчитать")
        self.calculate_button.setObjectName("Primary")
        self.calculate_button.setCursor(Qt.PointingHandCursor)
        self.calculate_button.setMinimumWidth(128)
        actions.addWidget(self.cancel_button)
        actions.addWidget(self.calculate_button)
        self.body.addLayout(actions)

        from .widgets import Divider

        self.body.addWidget(Divider())

        progress = QHBoxLayout()
        progress.setContentsMargins(0, 0, 24, 0)
        progress.setSpacing(18)
        left = QVBoxLayout()
        left.setContentsMargins(0, 0, 0, 0)
        left.setSpacing(4)
        caption = QLabel("СЕЙЧАС В")
        caption.setObjectName("Caption")
        left.addWidget(caption)
        self.system_select = SelectField()
        self.system_select.setMinimumWidth(170)
        self.system_select.setMaximumWidth(340)
        self.system_select.setEnabled(False)
        left.addWidget(self.system_select, alignment=Qt.AlignLeft)
        self.summary = QLabel("Маршрут не рассчитан")
        self.summary.setObjectName("RouteLine")
        self.summary.setWordWrap(True)
        left.addWidget(self.summary)
        self.stats = QLabel("")
        self.stats.setObjectName("Muted")
        self.stats.setWordWrap(True)
        left.addWidget(self.stats)
        self.buffer = QLabel("")
        self.buffer.setObjectName("Buffer")
        self.buffer.setWordWrap(True)
        left.addWidget(self.buffer)
        left.addStretch(1)
        progress.addLayout(left, stretch=1)
        self.ring = RingGauge()
        self.ring.display_changed.connect(self._ring_display_changed)
        progress.addWidget(self.ring, alignment=Qt.AlignVCenter | Qt.AlignRight)
        self.body.addLayout(progress)

        self.progress = ThinProgress()
        self.body.addWidget(self.progress)
        self.body.addStretch(1)

        completer = QCompleter(self)
        completer.setCaseSensitivity(Qt.CaseInsensitive)
        completer.setFilterMode(Qt.MatchContains)
        self.start_edit.setCompleter(completer)
        self._completer = completer

        self.calculate_button.clicked.connect(
            lambda: self.calculate_clicked.emit()
        )
        self.cancel_button.clicked.connect(lambda: self.cancel_clicked.emit())
        self.start_edit.returnPressed.connect(self.calculate_clicked)
        self.jump_edit.returnPressed.connect(self.calculate_clicked)
        self.system_select.changed.connect(self._on_select)

    @staticmethod
    def _field(
        caption: str,
        widget: QWidget,
        *,
        suffix: str | None = None,
    ) -> QWidget:
        box = QWidget()
        column = QVBoxLayout(box)
        column.setContentsMargins(0, 0, 0, 0)
        column.setSpacing(3)
        label = QLabel(caption.upper())
        label.setObjectName("Caption")
        column.addWidget(label)
        row = QHBoxLayout()
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(6)
        row.addWidget(widget, stretch=1)
        if suffix:
            suffix_label = QLabel(suffix)
            suffix_label.setObjectName("Muted")
            row.addWidget(suffix_label)
        column.addLayout(row)
        return box

    def set_system_names(self, names: list[str]) -> None:
        self._completer.setModel(None)
        from PySide6.QtCore import QStringListModel

        self._completer.setModel(QStringListModel(names, self._completer))

    def set_plan(self, snapshot: RouteSnapshot, leg: int = 0) -> None:
        self._snapshot = snapshot
        self.start_edit.setText(snapshot.start)
        self.jump_edit.setText(f"{snapshot.jump_range:.1f}")
        self.system_select.blockSignals(True)
        self.system_select.clear()
        self.system_select.addItems(snapshot.systems)
        self.system_select.setEnabled(bool(snapshot.systems))
        self.system_select.setCurrentIndex(max(0, min(leg, len(snapshot.systems) - 1)))
        self.system_select.blockSignals(False)
        self.cancel_button.setEnabled(False)
        self.calculate_button.setEnabled(True)
        self.show_leg(leg)

    def set_empty(self) -> None:
        self._snapshot = None
        self.system_select.blockSignals(True)
        self.system_select.clear()
        self.system_select.setEnabled(False)
        self.system_select.blockSignals(False)
        self.summary.setText("Маршрут не рассчитан")
        self.stats.clear()
        self.buffer.clear()
        self.ring.set_value(0)
        self.cancel_button.setEnabled(False)
        self.calculate_button.setEnabled(True)
        self.progress.stop()

    def show_leg(self, leg: int) -> None:
        if self._snapshot is None:
            return
        hops = self._snapshot.plan.hops
        legs = max(0, len(hops) - 1)
        index = max(0, min(leg, legs))
        progress: RouteProgress = route_progress(self._snapshot.plan, index)
        current = hops[index].system.name
        next_name = hops[index + 1].system.name if index + 1 < len(hops) else ""
        self.system_select.blockSignals(True)
        self.system_select.setCurrentIndex(index)
        self.system_select.blockSignals(False)
        self.ring.set_value(progress.percent)
        if next_name:
            self.summary.setText(f"{current} → {next_name} · {index} из {legs}")
            self.buffer.setText(f"В буфере: {next_name}")
        else:
            self.summary.setText(f"{current} · финиш")
            self.buffer.setText("Финиш маршрута")
        self.stats.setText(
            f"{progress.covered_ly:.0f} св. лет позади · "
            f"{progress.remaining_ly:.0f} впереди"
        )

    def set_calculating(self, running: bool) -> None:
        self.calculate_button.setEnabled(not running)
        self.cancel_button.setEnabled(running)
        self.start_edit.setEnabled(not running)
        self.jump_edit.setEnabled(not running)
        self.system_select.setEnabled(not running and self._snapshot is not None)
        if running:
            self.progress.start()
        else:
            self.progress.stop()

    def _on_select(self, index: int) -> None:
        if self._snapshot is not None:
            self.system_changed.emit(index)

    def set_jump_range(self, value: float) -> None:
        self.jump_edit.setText(f"{value:.1f}")

    def _ring_display_changed(self, _value: float) -> None:
        self.update()

    def paint_ambient(self, painter: QPainter, path: QPainterPath) -> None:
        ring = getattr(self, "ring", None)
        if ring is None:
            return
        glow = ring.glow_layer()
        if glow is None:
            return
        source = ring.glow_rect()
        top_left = ring.mapTo(self, source.topLeft().toPoint())
        target = QRectF(
            float(top_left.x()),
            float(top_left.y()),
            source.width(),
            source.height(),
        )
        painter.save()
        painter.setClipPath(path)
        painter.drawImage(target, glow)
        painter.restore()


class RoutePage(QWidget):
    """Scrollable dashboard page: route left, ship/seed right, results below."""

    notified = Signal(str)
    BREAKPOINT = 1100

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._snapshot = build_snapshot()
        self._leg = 0
        self._stacked = False
        self._calc_timer = QTimer(self)
        self._calc_timer.setInterval(26)
        self._calc_timer.timeout.connect(self._calc_tick)
        self._calc_value = 0
        self._pending: RouteSnapshot | None = None

        scroll = QScrollArea(self)
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.NoFrame)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        content = QWidget()
        outer = QVBoxLayout(content)
        outer.setContentsMargins(16, 14, 16, 18)
        outer.setSpacing(14)

        self._columns = QBoxLayout(QBoxLayout.LeftToRight)
        self._columns.setContentsMargins(0, 0, 0, 0)
        self._columns.setSpacing(14)
        self.route_card = RouteCard()
        self._columns.addWidget(self.route_card, stretch=3)

        right = QWidget()
        right_column = QVBoxLayout(right)
        right_column.setContentsMargins(0, 0, 0, 0)
        right_column.setSpacing(14)
        self.ship_card = ShipCard()
        self.seed_card = SeedCard()
        right_column.addWidget(self.ship_card)
        right_column.addWidget(self.seed_card)
        right_column.addStretch(1)
        self._right = right
        self._columns.addWidget(right, stretch=2)
        outer.addLayout(self._columns)

        self.results = ResultsCard()
        outer.addWidget(self.results)
        outer.addStretch(1)
        scroll.setWidget(content)
        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.addWidget(scroll)

        self.route_card.calculate_clicked.connect(self._calculate)
        self.route_card.cancel_clicked.connect(self._cancel)
        self.route_card.system_changed.connect(self._system_changed)
        self.ship_card.ship_changed.connect(self._ship_changed)
        self.results.copy_requested.connect(self._copy_top)
        self.results.export_requested.connect(self._export)
        self.results.train_requested.connect(
            lambda: self.notified.emit("Дообучение в спайке не подключено")
        )
        self.results.planet_activated.connect(self._planet_activated)

        self.ship_card.set_ship(self._snapshot.ship)
        self.seed_card.set_summary(self._snapshot.seed)
        self.results.set_snapshot(self._snapshot)
        self.route_card.set_system_names(self._snapshot.systems)
        self.route_card.set_plan(self._snapshot, 0)
        self._copy_next(announce=False)

    # ------------------------------------------------------------------ data

    @property
    def snapshot(self) -> RouteSnapshot:
        return self._snapshot

    @property
    def leg(self) -> int:
        return self._leg

    def _apply_snapshot(self, snapshot: RouteSnapshot) -> None:
        # The ship selector is outside the route form, so a recalculation must
        # not silently snap it back to the default profile.
        selected_ship = (
            self._snapshot.ship if self._snapshot is not None else snapshot.ship
        )
        self._snapshot = snapshot
        self._snapshot.ship = selected_ship
        self._leg = 0
        self.route_card.set_plan(snapshot, 0)
        self.seed_card.set_summary(snapshot.seed)
        self.results.set_snapshot(snapshot)
        self._copy_next(announce=False)

    def _next_name(self, leg: int) -> str:
        hops = self._snapshot.plan.hops
        if leg + 1 < len(hops):
            return hops[leg + 1].system.name
        return ""

    def _copy_next(self, *, announce: bool) -> None:
        if self._snapshot is None:
            return
        next_name = self._next_name(self._leg)
        if next_name:
            QGuiApplication.clipboard().setText(next_name)
            if announce:
                self.notified.emit(f"Скопировано: {next_name}")
        elif announce:
            self.notified.emit("Финиш маршрута: копировать нечего")

    def _system_changed(self, index: int) -> None:
        if self._snapshot is None:
            return
        self._leg = max(0, min(index, len(self._snapshot.plan.hops) - 1))
        self.route_card.show_leg(self._leg)
        self._copy_next(announce=True)

    # --------------------------------------------------------------- actions

    def _calculate(self) -> None:
        if self._calc_timer.isActive():
            return
        start = self.route_card.start_edit.text().strip()
        try:
            jump = float(self.route_card.jump_edit.text().replace(",", "."))
        except ValueError:
            self.notified.emit("Дистанция прыжка должна быть числом")
            return
        if jump <= 0:
            self.notified.emit("Дистанция прыжка должна быть больше нуля")
            return
        try:
            pending = build_snapshot(jump, start_name=start)
        except (ValueError, RuntimeError, PlannerError) as exc:
            self.notified.emit(str(exc))
            return
        self._pending = pending
        self._calc_value = 0
        self.route_card.set_calculating(True)
        self.route_card.progress.set_progress(0, "Расчёт маршрута…")
        self._calc_timer.start()

    def _calc_tick(self) -> None:
        self._calc_value = min(100, self._calc_value + 9)
        self.route_card.progress.set_progress(
            self._calc_value, "Расчёт маршрута…"
        )
        if self._calc_value < 100:
            return
        self._calc_timer.stop()
        pending = self._pending
        self._pending = None
        self.route_card.set_calculating(False)
        if pending is not None:
            self._apply_snapshot(pending)
            self.notified.emit(
                f"Маршрут: {pending.plan.total_jumps} прыжков, "
                f"{pending.plan.total_ly:.0f} св. лет"
            )

    def _cancel(self) -> None:
        if not self._calc_timer.isActive():
            return
        self._calc_timer.stop()
        self._pending = None
        self.route_card.set_calculating(False)
        self.notified.emit("Расчёт отменён")

    def _ship_changed(self, key: str) -> None:
        for option in SHIP_OPTIONS:
            if option.key == key:
                self._snapshot.ship = option
                self.route_card.set_jump_range(option.jump_range)
                self.notified.emit(
                    f"Корабль: {option.profile.name} · "
                    f"{option.jump_range:.1f} св. лет"
                )
                return

    def _copy_top(self) -> None:
        picks = self._snapshot.picks
        if not picks:
            self.notified.emit("Нет планет для копирования")
            return
        lines = [
            f"{pick.rank}. {pick.body.name} — {pick.system.name} · "
            f"{pick.probability:.0%}"
            for pick in picks
        ]
        QGuiApplication.clipboard().setText("\n".join(lines))
        self.notified.emit(f"Топ-{len(picks)} скопирован в буфер")
        self.route_card.buffer.setText(f"В буфере: топ-{len(picks)} планет")

    def _export(self) -> None:
        path, _filter = QFileDialog.getSaveFileName(
            self,
            "Экспорт результатов",
            "stratum-route.csv",
            "CSV (*.csv)",
        )
        if not path:
            return
        rows = self.results.rows_for_export()
        try:
            with Path(path).open("w", encoding="utf-8-sig", newline="") as handle:
                writer = csv.writer(handle, delimiter=";")
                writer.writerow([column.title for column in SYSTEM_COLUMNS])
                writer.writerows(rows)
        except OSError as exc:
            self.notified.emit(f"Не удалось сохранить: {exc}")
            return
        self.notified.emit(f"CSV сохранён: {Path(path).name}")

    def _planet_activated(self, index: int) -> None:
        picks = self._snapshot.picks
        if 0 <= index < len(picks):
            pick = picks[index]
            self.notified.emit(
                f"Карточка тела (перенос в Qt ожидает): "
                f"{pick.body.name} · {pick.system.name}"
            )

    # ------------------------------------------------------------ responsive

    def resizeEvent(self, event) -> None:  # noqa: ANN001 - Qt override
        super().resizeEvent(event)
        host = self.window()
        width = host.width() if host is not self else self.width()
        stacked = width < self.BREAKPOINT
        if stacked == self._stacked:
            return
        self._stacked = stacked
        if stacked:
            self._columns.setDirection(QBoxLayout.TopToBottom)
            self._columns.setStretch(0, 0)
            self._columns.setStretch(1, 0)
        else:
            self._columns.setDirection(QBoxLayout.LeftToRight)
            self._columns.setStretch(0, 3)
            self._columns.setStretch(1, 2)


__all__ = ["RouteCard", "RoutePage"]

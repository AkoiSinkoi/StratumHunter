"""The Route page: the composition chosen as the PySide6 template."""

from __future__ import annotations

import csv
from dataclasses import replace
from pathlib import Path

from PySide6.QtCore import QRectF, QTimer, Qt, Signal
from PySide6.QtGui import QGuiApplication, QPainter, QPainterPath
from PySide6.QtWidgets import (
    QCompleter,
    QFileDialog,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from stratum_desktop.arrival import ArrivalSummary
from stratum_desktop.model import LogisticScorer
from stratum_desktop.planner import PlannerError, RouteProgress, route_progress

from .body_card import BodyCardDialog
from .cards import ResultsCard, SeedCard, ShipCard
from .data import SHIP_OPTIONS, RouteSnapshot, ShipOption, build_snapshot
from .forms import field
from .job_page import progress_percent
from .models import CSV_COLUMNS
from .page_shell import PageScroll
from .runtime import RouteOutcome, ShipChoice, StratumRuntime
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
        form.addWidget(field("Начальная система", self.start_edit), stretch=1)
        form.addWidget(
            field("Дистанция прыжка", self.jump_edit, suffix="св. лет"),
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
        self.journal = QLabel("Журнал: ожидание…")
        self.journal.setObjectName("Muted")
        self.journal.setWordWrap(True)
        self.body.addWidget(self.journal)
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

    def set_journal_status(self, text: str) -> None:
        self.journal.setText(text)

    def set_start_system(self, name: str) -> None:
        if name and not self.start_edit.text().strip():
            self.start_edit.setText(name)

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


class ArrivalCard(GlassCard):
    """The L-4 card: what the plan expected and what the journal saw."""

    review_requested = Signal(object)
    dismiss_requested = Signal(object)

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._summary: ArrivalSummary | None = None
        self.add_header("Прибытие")
        note = QLabel(
            "Что было в плане до прилёта и что успел увидеть журнал."
        )
        note.setObjectName("Muted")
        note.setWordWrap(True)
        self.body.addWidget(note)

        self._title = QLabel("")
        self._title.setObjectName("Value")
        self.body.addWidget(self._title)

        self._detail = QLabel("")
        self._detail.setObjectName("Muted")
        self._detail.setWordWrap(True)
        self.body.addWidget(self._detail)

        actions = QHBoxLayout()
        actions.setContentsMargins(0, 2, 0, 0)
        actions.setSpacing(9)
        review = QPushButton("Разобрать")
        review.setObjectName("Primary")
        review.setCursor(Qt.PointingHandCursor)
        review.clicked.connect(self._review)
        dismiss = QPushButton("Не сейчас")
        dismiss.setObjectName("Ghost")
        dismiss.setCursor(Qt.PointingHandCursor)
        dismiss.clicked.connect(self._dismiss)
        actions.addWidget(review)
        actions.addWidget(dismiss)
        actions.addStretch(1)
        self.body.addLayout(actions)
        self.setVisible(False)

    def set_summary(self, summary: ArrivalSummary) -> None:
        self._summary = summary
        self._title.setText(summary.system_name or "Текущая система")
        parts: list[str] = []
        if summary.planned:
            best = (
                f" · лучшее {summary.best_body} {summary.best_probability:.0%}"
                if summary.best_body and summary.best_probability is not None
                else ""
            )
            parts.append(f"План на прилёт: {summary.planned} тел{best}")
        elif summary.plan_missing:
            parts.append("Плана на прилёт не было")
        else:
            parts.append("План: —")
        parts.append(f"DSS: {summary.dss}")
        parts.append(f"Находки: {summary.finds}")
        if summary.positives or summary.negatives or summary.unknown:
            parts.append(
                f"метки +{summary.positives} / −{summary.negatives} / "
                f"?{summary.unknown}"
            )
        if summary.contradictions:
            parts.append(f"противоречий: {summary.contradictions}")
        if summary.advice:
            shown = summary.advice[:6]
            text = "FSS: " + "; ".join(item.text for item in shown)
            hidden = len(summary.advice) - len(shown)
            if hidden:
                text += f"; ещё {hidden}"
            parts.append(text)
        if summary.note:
            parts.append(summary.note)
        self._detail.setText(" · ".join(parts))
        self.setVisible(True)

    def clear(self) -> None:
        self._summary = None
        self._title.clear()
        self._detail.clear()
        self.setVisible(False)

    def _review(self) -> None:
        if self._summary is not None:
            self.review_requested.emit(self._summary)

    def _dismiss(self) -> None:
        if self._summary is not None:
            self.dismiss_requested.emit(self._summary)


class RoutePage(QWidget):
    """Scrollable dashboard page: route left, ship/seed right, results below."""

    notified = Signal(str)
    review_requested = Signal()

    def __init__(
        self,
        parent: QWidget | None = None,
        *,
        runtime: StratumRuntime | None = None,
    ) -> None:
        super().__init__(parent)
        self._runtime = runtime
        self._journal_system = ""
        self._body_dialog: BodyCardDialog | None = None
        self._body_picks_key: tuple[tuple[int, int], ...] = ()
        self._confirmations: dict[int, tuple[int, tuple[str, ...]]] = {}
        self._snapshot = build_snapshot() if runtime is None else None
        self._leg = 0
        self._calc_timer = QTimer(self)
        self._calc_timer.setInterval(26)
        self._calc_timer.timeout.connect(self._calc_tick)
        self._calc_value = 0
        self._pending: RouteSnapshot | None = None

        shell = PageScroll(self)
        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.addWidget(shell)
        self.shell = shell

        self.route_card = RouteCard()
        self.ship_card = ShipCard()
        self.seed_card = SeedCard()
        self.arrival = ArrivalCard()
        self.results = ResultsCard()
        shell.add_left(self.route_card)
        shell.add_right(self.ship_card)
        shell.add_right(self.seed_card)
        shell.add_full(self.arrival)
        shell.add_full(self.results)
        shell.seal()

        self.route_card.calculate_clicked.connect(self._calculate)
        self.route_card.cancel_clicked.connect(self._cancel)
        self.route_card.system_changed.connect(self._system_changed)
        self.ship_card.ship_changed.connect(self._ship_changed)
        self.results.copy_requested.connect(self._copy_top)
        self.results.export_requested.connect(self._export)
        self.results.train_requested.connect(self._learn)
        self.results.traffic_requested.connect(self._check_traffic)
        self.results.body_requested.connect(self._on_body_card)
        self.results.planet_activated.connect(self._planet_activated)
        self.arrival.review_requested.connect(self._review_arrival)
        self.arrival.dismiss_requested.connect(self._dismiss_arrival)

        if runtime is None:
            self.ship_card.set_ship(self._snapshot.ship)
            self.seed_card.set_summary(self._snapshot.seed)
            self.results.set_snapshot(self._snapshot)
            self.route_card.set_system_names(self._snapshot.systems)
            self.route_card.set_plan(self._snapshot, 0)
            self._copy_next(announce=False)
        else:
            self._connect_runtime(runtime)
            self._boot_live(runtime)

    # ----------------------------------------------------------- live wiring

    def _connect_runtime(self, runtime: StratumRuntime) -> None:
        runtime.journal_ready.connect(self._on_journal)
        runtime.route_ready.connect(self._on_route_ready)
        runtime.route_failed.connect(self._on_route_failed)
        runtime.route_cancelled.connect(self._on_route_cancelled)
        runtime.route_progress.connect(self._on_route_progress)
        runtime.busy_changed.connect(self._on_busy)
        runtime.ship_state.connect(self._on_ship_state)
        runtime.settings_changed.connect(self._on_settings_changed)
        runtime.confirmations_ready.connect(self._on_confirmations)
        runtime.results_rescored.connect(self._on_results_rescored)
        runtime.arrival_ready.connect(self._on_arrival)

    def _boot_live(self, runtime: StratumRuntime) -> None:
        options = [self._as_option(choice) for choice in runtime.ship_choices()]
        self.ship_card.set_options(options)
        self.ship_card.set_ship(self._as_option(runtime.current_ship()))
        self.seed_card.set_summary(runtime.seed_summary)
        self.route_card.set_empty()
        journal = runtime.journal_snapshot
        if journal is not None and journal.system:
            self.route_card.start_edit.setText(journal.system)
            self._journal_system = journal.system
        elif runtime.settings.start_system:
            self.route_card.start_edit.setText(runtime.settings.start_system)
        else:
            self.route_card.start_edit.clear()
        jump = runtime.journal_jump_range() or runtime.settings.jump_range
        self.route_card.set_jump_range(jump)
        self._on_arrival(runtime.arrival_summary)

    @staticmethod
    def _as_option(choice: ShipChoice) -> ShipOption:
        return ShipOption(
            key=choice.key,
            profile=choice.profile,
            jump_range=choice.jump_range,
            fuel=choice.fuel if choice.fuel is not None else 0.0,
            fuel_capacity=(
                choice.fuel_capacity
                if choice.fuel_capacity is not None
                else 0.0
            ),
        )



    # ------------------------------------------------------------------ data

    @property
    def snapshot(self) -> RouteSnapshot | None:
        return self._snapshot

    @property
    def leg(self) -> int:
        return self._leg

    def theme_state(self) -> dict[str, object]:
        """Everything the route page must keep across a palette rebuild."""
        return {
            "start": self.route_card.start_edit.text(),
            "jump": self.route_card.jump_edit.text(),
            "snapshot": self._snapshot,
            "leg": self._leg,
            "journal_system": self._journal_system,
            "confirmations": dict(self._confirmations),
            "summary": self.route_card.summary.text(),
            "stats": self.route_card.stats.text(),
            "buffer": self.route_card.buffer.text(),
            "journal": self.route_card.journal.text(),
            "results": self.results.theme_state(),
        }

    def restore_theme_state(self, state: dict[str, object]) -> None:
        snapshot = state["snapshot"]
        self._snapshot = snapshot if isinstance(snapshot, RouteSnapshot) else None
        self._leg = int(state["leg"])  # type: ignore[arg-type]
        self._journal_system = str(state["journal_system"])
        self._confirmations = dict(state["confirmations"])  # type: ignore[arg-type]
        if self._snapshot is not None:
            self.route_card.set_system_names(self._snapshot.systems)
            self.route_card.set_plan(self._snapshot, self._leg)
            self.seed_card.set_summary(self._snapshot.seed)
            self.ship_card.set_ship(self._snapshot.ship)
            self.results.set_snapshot(self._snapshot)
        else:
            self.route_card.set_empty()
        self.results.restore_theme_state(state["results"])  # type: ignore[arg-type]
        self.route_card.start_edit.setText(str(state["start"]))
        self.route_card.jump_edit.setText(str(state["jump"]))
        self.route_card.summary.setText(str(state["summary"]))
        self.route_card.stats.setText(str(state["stats"]))
        self.route_card.buffer.setText(str(state["buffer"]))
        self.route_card.journal.setText(str(state["journal"]))
        if self._snapshot is None:
            self.route_card.ring.set_value(0)
            self._copy_next(announce=False)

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

    # ------------------------------------------------------------ live data

    def _on_journal(self, update) -> None:  # noqa: ANN001 - JournalUpdate
        self.route_card.set_journal_status(update.status)
        journal = update.result.snapshot
        if journal is not None and journal.system:
            typed = self.route_card.start_edit.text().strip()
            if not typed or typed == self._journal_system:
                self.route_card.start_edit.setText(journal.system)
            self._journal_system = journal.system
            # The commander has just jumped: follow the plan instead of asking
            # them to move the selector by hand.  The journal is the authority
            # on where they are, so the leg comes from it, not from a guess.
            self._follow_journal(journal.system)
        if update.jump_range:
            self.route_card.set_jump_range(update.jump_range)
        if update.ship is not None:
            self._on_ship_state(update.ship)

    def _follow_journal(self, system_name: str) -> None:
        """Move the tour to the leg the journal says we are on.

        Three cases matter, and each is deliberately quiet:

        * the system is the next stop and the leg is exactly one further --
          advance and copy the following system, which is the whole point;
        * the system is on the route but not adjacent (a manual detour, or a
          stop skipped) -- move to it without announcing a copy, because the
          buffer would then hold a system the commander never planned to jump
          to next;
        * the system is not on the route at all -- do nothing.  Recalculating
          from a system the plan does not cover is the planner's job, not a
          side effect of a jump.
        """
        if self._snapshot is None:
            return
        hops = self._snapshot.plan.hops
        names = [hop.system.name for hop in hops]
        wanted = (system_name or "").strip().casefold()
        if not wanted:
            return
        index = next(
            (position for position, name in enumerate(names) if name.casefold() == wanted),
            None,
        )
        if index is None or index == self._leg:
            return
        previous = self._leg
        self._leg = index
        self.route_card.show_leg(index)
        if index == previous + 1 and index + 1 < len(hops):
            # The ordinary jump: the next stop is now the target.
            self._copy_next(announce=True)
            return
        self.notified.emit(
            f"Маршрут: переключено на {hops[index].system.name} "
            f"({index} из {len(hops) - 1})"
        )

    def _on_settings_changed(self, settings) -> None:  # noqa: ANN001 - Settings
        runtime = self._runtime
        if runtime is None:
            return
        if runtime.journal_jump_range() is None:
            self.route_card.set_jump_range(settings.jump_range)
        if self._body_dialog is not None:
            self._body_dialog.set_include_optional(
                settings.extended_atmospheres
            )
        if self._snapshot is not None:
            self._snapshot.training_mode = settings.training_mode
        self.results.set_training_mode(settings.training_mode)

    def _on_arrival(self, summary: ArrivalSummary | None) -> None:
        if summary is None:
            self.arrival.clear()
        else:
            self.arrival.set_summary(summary)

    def _review_arrival(self, _summary: ArrivalSummary) -> None:
        self.review_requested.emit()

    def _dismiss_arrival(self, summary: ArrivalSummary) -> None:
        runtime = self._runtime
        if runtime is not None:
            runtime.dismiss_arrival(summary)

    def _on_confirmations(
        self, confirmations: dict[int, tuple[int, tuple[str, ...]]]
    ) -> None:
        self._confirmations = dict(confirmations)

    def _check_traffic(self) -> None:
        """Ask EDSM how busy the planned systems have been.

        EDSM allows about one request a second, so this is slow by design and
        runs only on the finished route, never during the calculation.  A
        quiet system means the first-footfall bonus is probably still free.
        """
        runtime = self._runtime
        if runtime is None:
            self.notified.emit("Визиты доступны только с живым runtime")
            return
        if not self._snapshot or not self._snapshot.results:
            self.notified.emit("Сначала рассчитайте маршрут")
            return
        self.notified.emit(
            "Опрашиваю EDSM: около секунды на систему, подождите…"
        )
        # Qt paints the toast only after this slot returns, so let the event
        # loop breathe before the blocking lookups.
        QTimer.singleShot(0, self._run_traffic)

    def _run_traffic(self) -> None:
        runtime = self._runtime
        if runtime is None:
            return
        answered = runtime.enrich_traffic()
        if self._snapshot is not None:
            self._snapshot = replace(self._snapshot, results=runtime.results)
        self._on_results_rescored(
            RouteOutcome(
                plan=runtime.plan,
                results=runtime.results,
                picks=runtime.picks,
            )
        )
        if answered == 0:
            self.notified.emit(
                "Визиты: EDSM не ответил. Колонка «Визиты» остаётся пустой."
            )

    def _learn(self) -> None:
        runtime = self._runtime
        if runtime is None:
            self.notified.emit("Дообучение доступно только с живым runtime")
            return
        try:
            entries = self.results.entries(self._confirmations)
        except ValueError as exc:
            self.notified.emit(str(exc))
            return
        runtime.learn(entries)
        self.notified.emit(
            "Проверка дообучения запущена: смотрите страницу «Обучение»"
        )

    def _on_results_rescored(self, outcome: RouteOutcome) -> None:
        runtime = self._runtime
        if runtime is None or self._snapshot is None:
            return
        names = [hop.system.name for hop in outcome.plan.hops]
        snapshot = RouteSnapshot(
            plan=outcome.plan,
            results=outcome.results,
            picks=outcome.picks,
            seed=runtime.seed_summary,
            systems=names,
            ship=self._snapshot.ship,
            jump_range=self._snapshot.jump_range,
            notes=[outcome.note] if outcome.note else [],
            training_mode=runtime.settings.training_mode,
        )
        self._snapshot = snapshot
        self.results.set_snapshot(snapshot)
        self.route_card.set_system_names(names)
        self._copy_next(announce=False)
        self.notified.emit("Модель применена: проценты пересчитаны")

    def _on_ship_state(self, choice: ShipChoice) -> None:
        runtime = self._runtime
        if runtime is None:
            return
        self.ship_card.set_options(
            [self._as_option(item) for item in runtime.ship_choices()]
        )
        option = self._as_option(choice)
        self.ship_card.set_ship(option)
        if self._snapshot is not None:
            self._snapshot.ship = option

    def _on_route_progress(self, fraction, text: str) -> None:
        self.route_card.progress.start(text)
        self.route_card.progress.set_progress(progress_percent(fraction), text)

    def _on_busy(self, busy: bool) -> None:
        self.route_card.set_calculating(busy)
        if not busy:
            self.route_card.progress.stop()

    def _jump_value(self) -> float:
        try:
            return float(self.route_card.jump_edit.text().replace(",", "."))
        except ValueError:
            return self._runtime.settings.jump_range if self._runtime else 0.0

    def _on_route_ready(self, outcome: RouteOutcome) -> None:
        runtime = self._runtime
        if runtime is None:
            return
        names = [hop.system.name for hop in outcome.plan.hops]
        snapshot = RouteSnapshot(
            plan=outcome.plan,
            results=outcome.results,
            picks=outcome.picks,
            seed=runtime.seed_summary,
            systems=names,
            ship=self._as_option(runtime.current_ship()),
            jump_range=self._jump_value(),
            notes=[outcome.note] if outcome.note else [],
            training_mode=runtime.settings.training_mode,
        )
        self._apply_snapshot(snapshot)
        self.route_card.set_system_names(names)
        self.route_card.set_start_system(outcome.plan.start.name)
        self.route_card.progress.set_progress(100, "Готово")
        model_note = (
            "обученная модель"
            if isinstance(runtime.scorer, LogisticScorer)
            else "приор, без обучения"
        )
        plan = outcome.plan
        if plan.tour:
            base = (
                f"Облёт {len(plan.systems)} систем от {plan.start.name}: "
                f"{plan.total_jumps} прыжков, {plan.total_ly:.0f} св. лет. "
                f"Модель: {model_note}."
            )
        else:
            base = (
                f"{plan.start.name} → {plan.end.name}: {plan.total_jumps} "
                f"прыжков, {plan.total_ly:.0f} св. лет. Модель: {model_note}."
            )
        status = outcome.note or base
        if plan.verification is not None:
            status += (
                f" Проверочная остановка: {plan.verification.system.name} — "
                "вне основного маршрута."
            )
        self.route_card.summary.setText(status)
        self.notified.emit(status)

    def _on_route_failed(self, message: str) -> None:
        self.route_card.progress.stop()
        self.route_card.set_calculating(False)
        self.route_card.summary.setText(message)
        self.notified.emit(message)

    def _on_route_cancelled(self) -> None:
        self.route_card.progress.stop()
        self.route_card.set_calculating(False)
        self.notified.emit("Расчёт отменён")

    def _next_name(self, leg: int) -> str:
        if self._snapshot is None:
            return ""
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
        if self._runtime is not None:
            if not self._runtime.start_route(start, jump):
                return
            self.route_card.set_calculating(True)
            self.route_card.progress.start("Соединение с источником данных…")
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
        if self._runtime is not None:
            self._runtime.cancel()
            return
        if not self._calc_timer.isActive():
            return
        self._calc_timer.stop()
        self._pending = None
        self.route_card.set_calculating(False)
        self.notified.emit("Расчёт отменён")

    def _ship_changed(self, key: str) -> None:
        if self._runtime is not None:
            self._runtime.pick_ship(key)
            option = self._as_option(self._runtime.current_ship())
            self.notified.emit(
                f"Корабль: {option.profile.name} · "
                f"{option.jump_range:.1f} св. лет"
            )
            return
        for option in SHIP_OPTIONS:
            if option.key == key:
                if self._snapshot is not None:
                    self._snapshot.ship = option
                self.route_card.set_jump_range(option.jump_range)
                self.notified.emit(
                    f"Корабль: {option.profile.name} · "
                    f"{option.jump_range:.1f} св. лет"
                )
                return

    def _copy_top(self) -> None:
        picks = self._snapshot.picks if self._snapshot is not None else []
        if not picks:
            self.notified.emit("Нет планет для копирования")
            return
        lines = [
            f"{pick.rank}. {pick.system.name} — {pick.body.name} — "
            f"{pick.probability:.0%}"
            for pick in picks
        ]
        QGuiApplication.clipboard().setText("\n".join(lines))
        self.notified.emit(f"Топ-{len(picks)} скопирован в буфер обмена")

    def _export(self) -> None:
        if self._snapshot is None or not self._snapshot.results:
            self.notified.emit("Сначала рассчитайте маршрут")
            return
        rows = self.results.rows_for_export()
        if not rows:
            self.notified.emit(
                "В результатах нет ни одной планеты-кандидата: "
                "экспортировать нечего."
            )
            return
        path, _filter = QFileDialog.getSaveFileName(
            self,
            "Экспорт результатов",
            "stratum_route.csv",
            "CSV (*.csv)",
        )
        if not path:
            return
        try:
            with Path(path).open("w", encoding="utf-8-sig", newline="") as handle:
                writer = csv.writer(handle, delimiter=";")
                writer.writerow([column.title for column in CSV_COLUMNS])
                writer.writerows(rows)
        except OSError as exc:
            self.notified.emit(f"Не удалось сохранить: {exc}")
            return
        self.notified.emit(
            f"Сохранено планет: {len(rows)} "
            f"(вся таблица, не только топ-10): {path}"
        )

    def _on_body_card(self) -> None:
        self.open_body_card()

    def open_body_card(self, pick=None) -> None:  # noqa: ANN001 - PlanetPick
        """Open or raise the card for ``pick`` without touching the tables."""
        runtime = self._runtime
        if runtime is None:
            self.notified.emit(
                "Карточка тела доступна только в живом приложении."
            )
            return
        if runtime.rule_pack is None:
            detail = runtime.rule_pack_error or "набор правил не загружен"
            self.notified.emit(f"Карточка тела недоступна: {detail}")
            return
        picks = list(self._snapshot.picks) if self._snapshot is not None else []
        target = pick if pick is not None else (picks[0] if picks else None)
        if target is None:
            self.notified.emit(
                "Сначала рассчитайте маршрут: карточке нужна планета."
            )
            return

        key = tuple((item.rank, item.body.id64) for item in picks)
        dialog = self._body_dialog
        if dialog is not None and self._body_picks_key != key:
            dialog.close()
            dialog = None
            self._body_dialog = None
        if dialog is None:
            dialog = BodyCardDialog(
                self,
                pack=runtime.rule_pack,
                picks=picks,
                selected=target,
                include_optional=runtime.settings.extended_atmospheres,
                label_for=runtime.label_for_pick,
            )
            self._body_dialog = dialog
            self._body_picks_key = key
        else:
            dialog.set_include_optional(runtime.settings.extended_atmospheres)
            dialog.select_pick(target)
        dialog.show()
        dialog.raise_()
        dialog.activateWindow()

    def _planet_activated(self, index: int) -> None:
        picks = self._snapshot.picks if self._snapshot is not None else []
        if 0 <= index < len(picks):
            self.open_body_card(picks[index])


__all__ = ["RouteCard", "RoutePage"]

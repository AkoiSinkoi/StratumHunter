"""The Stats page: the current session, credits and the 30-day series.

Live numbers come from ``runtime.stats_ready``: ``stats.json`` for the session
and ``observations.jsonl`` for the daily series.  Editing the per-stratum price
goes back through ``StatsStore``, so the arithmetic stays in the domain's
``earned_credits`` / ``format_credits`` rather than a second calculator here.
Without a runtime the page keeps its labelled demo snapshot for the Qt tests.
"""

from __future__ import annotations

from dataclasses import replace
from datetime import date

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (
    QGridLayout,
    QLabel,
    QLineEdit,
    QVBoxLayout,
    QWidget,
)

from stratum_desktop.stats import (
    CREDITS_PER_STRATUM,
    MAX_CREDITS_PER_STRATUM,
    StatsSnapshot,
    format_credits,
)

from .demo import stats_snapshot
from .forms import action_row, body_text, field, ghost_button, note, primary_button
from .models import Column, DataTable
from .page_shell import PageScroll
from .runtime import StratumRuntime
from .widgets import Badge, GlassCard, NO_DATA, StatTile

DAY_COLUMNS: list[Column] = [
    Column("Дата", 130),
    Column("Находок", 100, Qt.AlignCenter),
    Column("Систем", 100, Qt.AlignCenter),
    Column("Кредиты", 180, Qt.AlignCenter),
]


def _pretty_day(value: str) -> str:
    try:
        return date.fromisoformat(value).strftime("%d.%m.%Y")
    except ValueError:
        return value


class StatsPage(QWidget):
    """Session and daily statistics from ``stats.json`` and the journal."""

    notified = Signal(str)

    def __init__(
        self,
        parent: QWidget | None = None,
        *,
        runtime: StratumRuntime | None = None,
    ) -> None:
        super().__init__(parent)
        self._runtime = runtime
        self._snapshot: StatsSnapshot = stats_snapshot()
        #: What the store last told us the price is; a focused edit is compared
        #: against this so a finished edit is committed, not silently reverted.
        self._shown_credits: int | None = None

        shell = PageScroll(self)
        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.addWidget(shell)
        self.shell = shell

        shell.add_left(self._build_session())
        shell.add_right(self._build_credits())
        shell.add_full(self._build_days())
        shell.seal()

        if runtime is None:
            self._apply(self._snapshot)
        else:
            self._live_boot(runtime)

    def _live_boot(self, runtime: StratumRuntime) -> None:
        self._badge.setText("stats.json")
        self._demo_note.setText(
            "Сессия начинается при запуске приложения; подтверждённые "
            "журналом находки считаются отдельно от ручных отчётов."
        )
        runtime.stats_ready.connect(self._apply)
        runtime.refresh_stats()

    # ----------------------------------------------------------------- build

    def _build_session(self) -> GlassCard:
        card = GlassCard()
        self._badge = Badge("демо")
        card.add_header("Текущая сессия", badge=self._badge)

        caption = QLabel("НАХОДОК ЗА СЕССИЮ")
        caption.setObjectName("Caption")
        card.body.addWidget(caption)
        self.session_value = QLabel("0")
        self.session_value.setStyleSheet(
            "font-family: 'Segoe UI Variable Display', 'Segoe UI';"
            "font-size: 30pt; font-weight: 700;"
        )
        card.body.addWidget(self.session_value)
        self.session_detail = body_text("Сессия ещё не начата")
        card.body.addWidget(self.session_detail)
        self.journal_detail = note(
            "Журнал: подтверждённых находок пока нет"
        )
        card.body.addWidget(self.journal_detail)

        self.refresh_button = primary_button("Обновить")
        self.new_session_button = ghost_button("Новая сессия")
        card.body.addWidget(
            action_row(self.refresh_button, self.new_session_button)
        )
        self._demo_note = note(
            "Демонстрационные данные. В полном приложении эта карточка читает "
            "observations.jsonl и stats.json; изолированный предпросмотр "
            "источники не подключает."
        )
        card.body.addWidget(self._demo_note)

        self.refresh_button.clicked.connect(self._refresh)
        self.new_session_button.clicked.connect(self._new_session)
        return card

    def _build_credits(self) -> GlassCard:
        card = GlassCard()
        card.add_header("Заработано")
        self.credits_edit = QLineEdit(str(CREDITS_PER_STRATUM))
        self.credits_edit.setAlignment(Qt.AlignRight)
        self.credits_edit.setFixedWidth(170)
        card.body.addWidget(
            field("Цена стратума", self.credits_edit, suffix="кр")
        )
        self.save_button = primary_button("Сохранить", width=110)
        card.body.addWidget(action_row(self.save_button))

        grid = QGridLayout()
        grid.setContentsMargins(0, 4, 0, 0)
        grid.setHorizontalSpacing(18)
        grid.setVerticalSpacing(14)
        self.session_credits = StatTile("За сессию", NO_DATA)
        self.first_credits = StatTile("Первая находка ×5", NO_DATA)
        self.total_credits = StatTile("За 30 дней", NO_DATA)
        self.best_day = StatTile("Лучший день", NO_DATA)
        grid.addWidget(self.session_credits, 0, 0)
        grid.addWidget(self.first_credits, 0, 1)
        grid.addWidget(self.total_credits, 1, 0)
        grid.addWidget(self.best_day, 1, 1)
        card.body.addLayout(grid)
        card.body.addWidget(
            note(
                "Первая находка платит пятикратную базовую цену; это отдельная "
                "строка, а не множитель внутри итога. Сумма за 30 дней "
                "считается только по дням, не по сессии."
            )
        )

        self.save_button.clicked.connect(self._save_credits)
        self.credits_edit.editingFinished.connect(self._commit_credits)
        return card

    def _build_days(self) -> GlassCard:
        card = GlassCard()
        self.count_label = QLabel("")
        self.count_label.setObjectName("Muted")
        card.add_header("Последние 30 дней", right=self.count_label)
        self.table = DataTable()
        self.table.setMinimumHeight(300)
        self.table.set_spec(DAY_COLUMNS, [])
        self.table.stretch_section(1)
        self.table.stretch_section(2)
        self.table.stretch_section(3)
        card.body.addWidget(self.table)
        return card

    # ---------------------------------------------------------------- actions

    def _refresh(self) -> None:
        if self._runtime is not None:
            self._runtime.refresh_stats()
            self.notified.emit("Статистика обновлена")
            return
        self._snapshot = stats_snapshot()
        self._apply(self._snapshot)
        self.notified.emit("Статистика обновлена (демо)")

    def _new_session(self) -> None:
        if self._runtime is not None:
            self._runtime.stats_store.start_session()
            self._runtime.save_stats()
            self.notified.emit("Новая сессия начата")
            return
        self._snapshot = replace(
            self._snapshot,
            session_finds=0,
            session_systems=0,
            session_started_at="",
            journal_finds=0,
            journal_systems=0,
        )
        self._apply(self._snapshot)
        self.notified.emit("Новая сессия начата (демо)")

    def _save_credits(self) -> None:
        raw = self.credits_edit.text().strip()
        try:
            value = int(raw)
        except ValueError:
            self.notified.emit("Цена стратума должна быть целым числом")
            return
        if value < 0:
            self.notified.emit("Цена стратума не может быть отрицательной")
            return
        if value > MAX_CREDITS_PER_STRATUM:
            self.notified.emit(
                f"Цена стратума не должна превышать "
                f"{MAX_CREDITS_PER_STRATUM:,}".replace(",", " ")
            )
            return
        self._shown_credits = value
        if self._runtime is not None:
            self._runtime.stats_store.set_credits_per_stratum(value)
            self._runtime.save_stats()
        else:
            self._snapshot = replace(self._snapshot, credits_per_stratum=value)
            self._apply(self._snapshot)
        self.notified.emit(f"Цена стратума: {format_credits(value)}")

    def _commit_credits(self) -> None:
        """A finished edit is saved; a live refresh never overwrites a focused field."""
        raw = self.credits_edit.text().strip()
        if raw == str(self._shown_credits):
            return
        self._save_credits()

    # ------------------------------------------------------------------ state

    @property
    def snapshot(self) -> StatsSnapshot:
        return self._snapshot

    def theme_state(self) -> dict[str, object]:
        return {
            "snapshot": self._snapshot,
            "credits": self.credits_edit.text(),
        }

    def restore_theme_state(self, state: dict[str, object]) -> None:
        snapshot = state["snapshot"]
        if isinstance(snapshot, StatsSnapshot):
            self._apply(snapshot)
        self.credits_edit.setText(str(state["credits"]))

    def _apply(self, snapshot: StatsSnapshot) -> None:
        self.session_value.setText(str(snapshot.session_finds))
        if snapshot.session_started_at:
            started = snapshot.session_started_at.replace("T", " ")[:16]
            self.session_detail.setText(
                f"{snapshot.session_finds} находок · "
                f"{snapshot.session_systems} систем\n"
                f"Начата: {started}"
            )
        else:
            self.session_detail.setText("Сессия ещё не начата")

        if snapshot.journal_finds:
            self.journal_detail.setText(
                f"Журнал: {snapshot.journal_finds} подтверждённых находок · "
                f"{snapshot.journal_systems} систем"
            )
        else:
            self.journal_detail.setText(
                "Журнал: подтверждённых находок пока нет"
            )

        self._shown_credits = snapshot.credits_per_stratum
        if not self.credits_edit.hasFocus():
            self.credits_edit.setText(str(snapshot.credits_per_stratum))
        self.session_credits.set_value(format_credits(snapshot.session_credits))
        self.first_credits.set_value(
            format_credits(snapshot.session_credits_first)
        )
        self.total_credits.set_value(format_credits(snapshot.total_credits))
        best = snapshot.best_day
        self.best_day.set_value(
            NO_DATA if best is None else f"{best.finds} · {_pretty_day(best.day)}"
        )

        rows = [
            [
                _pretty_day(day.day),
                str(day.finds),
                str(day.systems),
                format_credits(day.credits),
            ]
            for day in reversed(snapshot.days)
        ]
        self.table.set_rows(rows, accent_columns={1})
        self.count_label.setText(
            f"{len(rows)} дней · {snapshot.total_finds} находок"
        )


__all__ = ["DAY_COLUMNS", "StatsPage"]

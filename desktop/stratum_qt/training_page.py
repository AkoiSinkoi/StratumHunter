"""The Training page: the report, the bias check and contradictions.

Training stays a gated action: ``learn`` only builds a candidate, and the apply
button publishes it after an explicit confirmation.  With a runtime the report,
the dataset shape, the IPS guard and the contradiction table all come from the
domain; without one the page keeps its labelled demo snapshot for the Qt tests.
"""

from __future__ import annotations

from PySide6.QtCore import Qt, QUrl, Signal
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import (
    QGridLayout,
    QMessageBox,
    QStackedWidget,
    QVBoxLayout,
    QWidget,
)

from stratum_desktop.labeling import (
    LABEL_NEGATIVE,
    LABEL_POSITIVE,
    LABEL_UNKNOWN,
    SURPRISE_RULE_ERROR,
    SURPRISE_UNEXPECTED_NEGATIVE,
    SURPRISE_UNEXPECTED_POSITIVE,
)
from stratum_desktop.reviews import (
    RESOLUTION_MODEL_ERROR,
    RESOLUTION_RULE_ERROR,
    RESOLUTION_TITLES,
    RESOLUTION_UNREVIEWED,
)

from .chrome import SegmentedControl
from .demo import training_demo
from .forms import (
    action_row,
    body_text,
    checkbox,
    ghost_button,
    note,
    primary_button,
    readonly_text,
)
from .models import Column, DataTable
from .page_shell import PageScroll
from .runtime import StratumRuntime, TrainingState
from .widgets import Badge, GlassCard, StatTile

REVIEW_COLUMNS: list[Column] = [
    Column("Система", 155),
    Column("Тело", 175),
    Column("Противоречие", 150),
    Column("Метка", 90, Qt.AlignCenter),
    Column("Прогноз", 78, Qt.AlignCenter),
    Column("Доказательства", 300),
    Column("Разбор", 140),
]

_KIND_TITLES = {
    SURPRISE_RULE_ERROR: "ошибка правила",
    SURPRISE_UNEXPECTED_POSITIVE: "неожиданная находка",
    SURPRISE_UNEXPECTED_NEGATIVE: "неожиданная пустота",
}

_LABEL_TITLES = {
    LABEL_POSITIVE: "находка",
    LABEL_NEGATIVE: "пусто",
    LABEL_UNKNOWN: "неизвестно",
}


class TrainingPage(QWidget):
    """Training reports and contradictions from the journal feedback."""

    notified = Signal(str)
    THRESHOLD = 20

    def __init__(
        self,
        parent: QWidget | None = None,
        *,
        runtime: StratumRuntime | None = None,
    ) -> None:
        super().__init__(parent)
        self._runtime = runtime
        data = training_demo()
        self._surprises = tuple(data["surprises"])  # type: ignore[arg-type]
        self._resolutions = [RESOLUTION_UNREVIEWED for _ in self._surprises]
        self._selected_row = -1

        shell = PageScroll(self)
        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.addWidget(shell)
        self.shell = shell

        shell.add_left(self._build_mode(data))
        shell.add_right(self._build_readiness(data))
        shell.add_full(self._build_training(data))
        shell.seal()

        if runtime is None:
            self._refresh_reviews()
        else:
            self._live_boot(runtime)

    def _live_boot(self, runtime: StratumRuntime) -> None:
        self._mode_badge.setText("активная модель")
        self._training_badge.setText("журнал")
        self._mode_note.setText(
            "Режим тренировки добавляет проверочную остановку вне маршрута. "
            "IPS-веса применяются только при выполненном guard: ниже порога "
            "меток или при одном классе веса остаются 1.0."
        )
        runtime.training_ready.connect(self._apply_training)
        self.training_check.toggled.connect(runtime.set_training_mode)
        self.ips_check.toggled.connect(runtime.set_ips_weighting)
        self.refresh_button.clicked.connect(runtime.refresh_training)
        self._reset_button.clicked.connect(self._reset)
        self._rollback_button.clicked.connect(self._rollback)
        self._file_button.clicked.connect(self._open_observations)
        self.apply_button.clicked.connect(self._apply)
        runtime.refresh_training()

    # ----------------------------------------------------------------- build

    def _build_mode(self, data: dict) -> GlassCard:
        card = GlassCard()
        self._mode_badge = Badge("демо")
        card.add_header("Режим обучения", badge=self._mode_badge)

        self.training_check = checkbox("Режим тренировки", False)
        self.ips_check = checkbox("IPS-веса (P2)", False)
        card.body.addWidget(self.training_check)
        card.body.addWidget(self.ips_check)
        card.body.addWidget(note(str(data["ips_note"])))
        self._mode_note = note(
            "Режим тренировки добавляет проверочную остановку вне "
            "маршрута. P2 по умолчанию выключен; включение здесь ничего "
            "не меняет, пока движок обучения не подключён."
        )
        card.body.addWidget(self._mode_note)

        self.refresh_button = primary_button("Пересчитать отчёт", width=158)
        card.body.addWidget(self.refresh_button)
        self._reset_button = ghost_button("Сбросить модель")
        self._rollback_button = ghost_button("Откатить модель")
        self._file_button = ghost_button("Файл наблюдений…")
        for button in (
            self._reset_button,
            self._rollback_button,
            self._file_button,
        ):
            card.body.addWidget(button)

        self._mode_footer = note(
            "Меток: 0 при пороге 20. Holdout пуст. P3 не разрешён. "
            "Применение остаётся заблокированным."
        )
        card.body.addWidget(self._mode_footer)

        if self._runtime is None:
            self.training_check.stateChanged.connect(
                lambda _state: self.notified.emit(
                    "Режим тренировки: демо, настройка не сохранена"
                )
            )
            self.ips_check.stateChanged.connect(
                lambda _state: self.notified.emit(
                    "IPS-веса: демо, настройка не сохранена"
                )
            )
            self.refresh_button.clicked.connect(
                lambda: self.notified.emit("Отчёт пересчитан (демо)")
            )
            for button, message in (
                (self._reset_button, "Сброс модели в Qt пока не перенесён"),
                (self._rollback_button, "Откат модели в Qt пока не перенесён"),
                (self._file_button, "Файл наблюдений в спайке не открывается"),
            ):
                button.clicked.connect(
                    lambda _checked=False, text=message: self.notified.emit(text)
                )
        return card

    def _build_readiness(self, data: dict) -> GlassCard:
        card = GlassCard()
        card.add_header("Готовность")
        grid = QGridLayout()
        grid.setContentsMargins(0, 0, 0, 0)
        grid.setHorizontalSpacing(18)
        grid.setVerticalSpacing(14)
        self._labels_tile = StatTile(
            "Метки", f"{data['labels']} / {data['threshold']}"
        )
        self._holdout_tile = StatTile("Holdout", str(data["holdout"]))
        self._candidate_tile = StatTile("Кандидат", str(data["candidate"]))
        self._ips_tile = StatTile("P2 (IPS)", str(data["ips"]))
        self._p3_tile = StatTile("P3", str(data["p3"]))
        #: The prior's share of the blend.  The report text carries it too, but
        #: a number inside a paragraph is easy to miss, and this is the one
        #: figure that says whether the hand-written guess still earns a place.
        self._blend_tile = StatTile("Вес приора", "—")
        grid.addWidget(self._labels_tile, 0, 0)
        grid.addWidget(self._holdout_tile, 0, 1)
        grid.addWidget(self._candidate_tile, 1, 0)
        grid.addWidget(self._ips_tile, 1, 1)
        grid.addWidget(self._p3_tile, 2, 0)
        grid.addWidget(self._blend_tile, 2, 1)
        card.body.addLayout(grid)
        self._blend_note = note("")
        card.body.addWidget(self._blend_note)
        card.body.addWidget(
            note(
                "Кнопка «Применить» включится только после появления "
                "размеченного holdout и явного разрешения на обучение. "
                "P3 без такого разрешения не меняет веса."
            )
        )
        return card

    def _build_training(self, data: dict) -> GlassCard:
        card = GlassCard()
        self._training_badge = Badge("демо")
        card.add_header("Обучение", badge=self._training_badge)
        self.segments = SegmentedControl(
            ["Дообучение", "Смещение", "Противоречия"]
        )
        card.body.addWidget(self.segments)

        self.stack = QStackedWidget()
        self.stack.setMinimumHeight(430)
        self.stack.addWidget(self._build_learn(data))
        self.stack.addWidget(self._build_bias(data))
        self.stack.addWidget(self._build_reviews(data))
        card.body.addWidget(self.stack)
        self.segments.changed.connect(self.stack.setCurrentIndex)
        return card

    def theme_state(self) -> dict[str, object]:
        return {
            "segment": self.segments._group.checkedId(),
            "selected": self._selected_row,
            "surprises": self._surprises,
            "resolutions": list(self._resolutions),
            "review_hint": self.review_hint.text(),
        }

    def restore_theme_state(self, state: dict[str, object]) -> None:
        segment = int(state["segment"])  # type: ignore[arg-type]
        tab = max(0, min(segment, self.stack.count() - 1))
        self.segments.set_current(tab)
        self.stack.setCurrentIndex(tab)
        self._surprises = tuple(state["surprises"])  # type: ignore[arg-type]
        self._resolutions = list(state["resolutions"])  # type: ignore[arg-type]
        self._selected_row = int(state["selected"])  # type: ignore[arg-type]
        selected = (
            self._selected_row
            if 0 <= self._selected_row < len(self._surprises)
            else None
        )
        self._refresh_reviews(select=selected)
        self.review_hint.setText(str(state["review_hint"]))

    def focus_review(self) -> None:
        """Open the contradictions tab and select the first unreviewed row."""
        self.segments.set_current(2)
        self.stack.setCurrentIndex(2)
        unresolved = next(
            (
                index
                for index, resolution in enumerate(self._resolutions)
                if resolution == RESOLUTION_UNREVIEWED
            ),
            0,
        )
        if self._surprises:
            self._refresh_reviews(select=unresolved)

    def _build_learn(self, data: dict) -> QWidget:
        page = QWidget()
        column = QVBoxLayout(page)
        column.setContentsMargins(0, 4, 0, 0)
        column.setSpacing(8)

        self._learning_summary = body_text(str(data["summary"]))
        self._learning_summary.setStyleSheet(
            "font-size: 11pt; font-weight: 700;"
        )
        column.addWidget(self._learning_summary)
        self._learning_detail = note(str(data["detail"]))
        column.addWidget(self._learning_detail)
        self.apply_button = primary_button("Применить", width=130)
        self.apply_button.setEnabled(False)
        self.apply_button.setToolTip(
            "Кандидат не готов: демо-страница не строит модель."
        )
        column.addWidget(action_row(self.apply_button, stretch_before=False))
        self._apply_note = note(
            "Применение недоступно: нет размеченного holdout и явного "
            "разрешения на обучение."
        )
        column.addWidget(self._apply_note)
        self._report_text = readonly_text(
            str(data["report"]), minimum_height=250
        )
        column.addWidget(self._report_text, stretch=1)
        return page

    def _build_bias(self, data: dict) -> QWidget:
        page = QWidget()
        column = QVBoxLayout(page)
        column.setContentsMargins(0, 4, 0, 0)
        column.setSpacing(8)
        self._bias_summary = body_text(str(data["bias_summary"]))
        self._bias_summary.setStyleSheet(
            "font-size: 11pt; font-weight: 700;"
        )
        column.addWidget(self._bias_summary)
        self._bias_text = readonly_text(
            str(data["bias_text"]), minimum_height=250
        )
        column.addWidget(self._bias_text, stretch=1)
        self._ips_status = note(str(data["ips_note"]))
        column.addWidget(self._ips_status)
        return page

    def _build_reviews(self, data: dict) -> QWidget:
        page = QWidget()
        column = QVBoxLayout(page)
        column.setContentsMargins(0, 4, 0, 0)
        column.setSpacing(8)

        self.review_table = DataTable()
        self.review_table.setMinimumHeight(270)
        self.review_table.set_spec(
            REVIEW_COLUMNS,
            [],
            accent_columns={3, 6},
        )
        column.addWidget(self.review_table, stretch=1)
        self.review_table.clicked.connect(self._select_review)

        self.review_hint = note("Выберите противоречие, затем разбор.")
        column.addWidget(self.review_hint)

        self.model_button = ghost_button("Ошибка модели")
        self.rule_button = ghost_button("Ошибка правила")
        self.unreviewed_button = ghost_button("Не разобрано")
        column.addWidget(
            action_row(
                self.model_button,
                self.rule_button,
                self.unreviewed_button,
            )
        )
        self._review_note = note(
            "Кнопки разбора меняют только демо-таблицу. В полном приложении "
            "вердикт пишется в surprise-reviews.jsonl; здесь файл не трогается."
        )
        column.addWidget(self._review_note)
        if self._runtime is not None:
            self._review_note.setText(
                "Разбор пишется в surprise-reviews.jsonl. Он меняет состав "
                "датасета и снимает неподтверждённого кандидата."
            )

        self.model_button.clicked.connect(
            lambda: self._resolve(RESOLUTION_MODEL_ERROR)
        )
        self.rule_button.clicked.connect(
            lambda: self._resolve(RESOLUTION_RULE_ERROR)
        )
        self.unreviewed_button.clicked.connect(
            lambda: self._resolve(RESOLUTION_UNREVIEWED)
        )
        return page

    # ---------------------------------------------------------------- reviews

    def _review_rows(self) -> list[list[str]]:
        rows: list[list[str]] = []
        for surprise, resolution in zip(self._surprises, self._resolutions):
            predicted = (
                "—"
                if surprise.predicted is None
                else f"{surprise.predicted:.0%}"
            )
            rows.append(
                [
                    surprise.system_name,
                    surprise.body_name,
                    _KIND_TITLES.get(surprise.kind, surprise.kind),
                    _LABEL_TITLES.get(surprise.label, surprise.label),
                    predicted,
                    " · ".join(surprise.evidence) or surprise.reason or "—",
                    RESOLUTION_TITLES.get(resolution, resolution),
                ]
            )
        return rows

    def _refresh_reviews(self, select: int | None = None) -> None:
        rows = self._review_rows()
        self.review_table.set_rows(rows, accent_columns={3, 6})
        if not rows:
            self.review_hint.setText("Противоречий нет.")
            return
        if select is not None and 0 <= select < len(self._surprises):
            self._selected_row = select
            index = self.review_table.model().index(select, 0)
            self.review_table.setCurrentIndex(index)
            surprise = self._surprises[select]
            predicted = (
                "—"
                if surprise.predicted is None
                else f"{surprise.predicted:.0%}"
            )
            self.review_hint.setText(
                f"Выбрано: {surprise.body_name} · "
                f"{surprise.system_name} · прогноз {predicted}"
            )

    def _select_review(self, index) -> None:
        row = index.row()
        if 0 <= row < len(self._surprises):
            self._selected_row = row
            surprise = self._surprises[row]
            self.review_hint.setText(
                f"Выбрано: {surprise.body_name} · {surprise.system_name} · "
                f"{surprise.reason or 'без причины'}"
            )

    def _resolve(self, resolution: str) -> None:
        row = self._selected_row
        if not 0 <= row < len(self._surprises):
            self.notified.emit("Выберите противоречие в таблице")
            return
        runtime = self._runtime
        if runtime is not None:
            runtime.resolve_review(self._surprises[row], resolution)
            self._selected_row = row
            self._refresh_reviews(select=row)
            return
        self._resolutions[row] = resolution
        self._refresh_reviews(select=row)
        self.notified.emit(
            f"Разбор: {RESOLUTION_TITLES.get(resolution, resolution)} (демо)"
        )

    # ------------------------------------------------------------ live actions

    def _apply_training(self, state: TrainingState) -> None:
        dataset = state.dataset
        self._report_text.setPlainText(state.report)
        self._bias_summary.setText(state.bias_summary or "Отчёт о смещении")
        self._bias_text.setPlainText(state.bias)
        self._ips_status.setText(state.ips_status)
        self._learning_summary.setText(state.learning_summary)
        self._learning_detail.setText(state.learning_detail)
        self.apply_button.setEnabled(state.learning_ready)
        self.apply_button.setToolTip(
            "Кандидат готов: опубликовать модель после подтверждения."
            if state.learning_ready
            else "Кандидат не готов: сначала проверьте дообучение."
        )
        self._apply_note.setText(
            "Кандидат ждёт явного подтверждения; активная модель не изменена."
            if state.learning_ready
            else "Применение недоступно: нет кандидата, прошедшего проверку."
        )
        self._labels_tile.set_value(f"{dataset.labelled} / {self.THRESHOLD}")
        self._holdout_tile.set_value(
            "готов"
            if state.pending is not None and state.pending.holdout is not None
            else "нет"
        )
        self._candidate_tile.set_value(
            "готов" if state.pending is not None else "нет"
        )
        self._ips_tile.set_value("вкл" if state.ips_weighting else "выкл")
        weight = getattr(state, "prior_weight", None)
        self._blend_tile.set_value(
            f"{weight:.2f}" if isinstance(weight, (int, float)) else "—"
        )
        note_text = getattr(state, "blend_note", "") or (
            "Смеси нет: активен одиночный скорер. Вес приора появится после "
            "публикации ансамбля."
            if not isinstance(weight, (int, float))
            else ""
        )
        self._blend_note.setText(note_text)
        self._mode_footer.setText(state.ips_status)
        for check, value in (
            (self.training_check, state.training_mode),
            (self.ips_check, state.ips_weighting),
        ):
            check.blockSignals(True)
            check.setChecked(value)
            check.blockSignals(False)
        self._surprises = tuple(state.surprises)
        self._resolutions = list(state.resolutions)
        if len(self._resolutions) < len(self._surprises):
            self._resolutions.extend(
                [RESOLUTION_UNREVIEWED]
                * (len(self._surprises) - len(self._resolutions))
            )
        if not self._surprises:
            self._selected_row = -1
            self._refresh_reviews()
            return
        selected = (
            self._selected_row
            if 0 <= self._selected_row < len(self._surprises)
            else 0
        )
        self._refresh_reviews(select=selected)

    def _apply(self) -> None:
        runtime = self._runtime
        if runtime is None:
            return
        lines = runtime.pending_lines()
        if not lines:
            self.notified.emit("Кандидата на публикацию нет")
            return
        answer = QMessageBox.question(
            self,
            "Применить модель",
            "\n".join(lines)
            + "\n\nТекущая модель будет заменена. Продолжить?",
        )
        if answer != QMessageBox.Yes:
            return
        runtime.apply_model()

    def _reset(self) -> None:
        runtime = self._runtime
        if runtime is None:
            return
        answer = QMessageBox.question(
            self,
            "Сброс обучения",
            "Удалить обученные веса и вернуться к эвристике?\n"
            "Журнал наблюдений останется — веса можно будет построить заново.",
        )
        if answer != QMessageBox.Yes:
            return
        runtime.reset_model()

    def _rollback(self) -> None:
        runtime = self._runtime
        if runtime is None:
            return
        answer = QMessageBox.question(
            self,
            "Откат модели",
            "Вернуть предыдущую опубликованную версию? Текущая версия "
            "останется в истории, откат будет записан в журнал.",
        )
        if answer != QMessageBox.Yes:
            return
        runtime.rollback_model()

    def _open_observations(self) -> None:
        runtime = self._runtime
        if runtime is None:
            return
        QDesktopServices.openUrl(
            QUrl.fromLocalFile(str(runtime.paths.observations))
        )


__all__ = ["REVIEW_COLUMNS", "TrainingPage"]

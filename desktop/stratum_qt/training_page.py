"""The Training page: the report, the bias check and contradictions.

Training is a gated action in this project: no model is fitted here, the apply
button stays disabled, and the page says why.  The contradictions table is
driven by real :class:`Surprise` rows, and a resolution click only changes the
visible demo state -- it never writes ``surprise-reviews.jsonl``.
"""

from __future__ import annotations

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (
    QGridLayout,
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
    """Training reports and contradictions (offline demo data)."""

    notified = Signal(str)

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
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

        self._refresh_reviews()

    # ----------------------------------------------------------------- build

    def _build_mode(self, data: dict) -> GlassCard:
        card = GlassCard()
        card.add_header("Режим обучения", badge=Badge("демо"))

        self.training_check = checkbox("Режим тренировки", False)
        self.ips_check = checkbox("IPS-веса (P2)", False)
        card.body.addWidget(self.training_check)
        card.body.addWidget(self.ips_check)
        card.body.addWidget(note(str(data["ips_note"])))
        card.body.addWidget(
            note(
                "Режим тренировки добавляет проверочную остановку вне "
                "маршрута. P2 по умолчанию выключен; включение здесь ничего "
                "не меняет, пока движок обучения не подключён."
            )
        )

        self.refresh_button = primary_button("Пересчитать отчёт", width=158)
        card.body.addWidget(self.refresh_button)
        for caption, message in (
            ("Сбросить модель", "Сброс модели в Qt пока не перенесён"),
            ("Откатить модель", "Откат модели в Qt пока не перенесён"),
            ("Файл наблюдений…", "Файл наблюдений в спайке не открывается"),
        ):
            button = ghost_button(caption)
            button.clicked.connect(
                lambda _checked=False, text=message: self.notified.emit(text)
            )
            card.body.addWidget(button)

        card.body.addWidget(
            note(
                "Меток: 0 при пороге 20. Holdout пуст. P3 не разрешён. "
                "Применение остаётся заблокированным."
            )
        )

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
        return card

    def _build_readiness(self, data: dict) -> GlassCard:
        card = GlassCard()
        card.add_header("Готовность")
        grid = QGridLayout()
        grid.setContentsMargins(0, 0, 0, 0)
        grid.setHorizontalSpacing(18)
        grid.setVerticalSpacing(14)
        labels = StatTile("Метки", f"{data['labels']} / {data['threshold']}")
        holdout = StatTile("Holdout", str(data["holdout"]))
        candidate = StatTile("Кандидат", str(data["candidate"]))
        ips = StatTile("P2 (IPS)", str(data["ips"]))
        p3 = StatTile("P3", str(data["p3"]))
        grid.addWidget(labels, 0, 0)
        grid.addWidget(holdout, 0, 1)
        grid.addWidget(candidate, 1, 0)
        grid.addWidget(ips, 1, 1)
        grid.addWidget(p3, 2, 0)
        card.body.addLayout(grid)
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
        card.add_header("Обучение", badge=Badge("демо"))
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

    def _build_learn(self, data: dict) -> QWidget:
        page = QWidget()
        column = QVBoxLayout(page)
        column.setContentsMargins(0, 4, 0, 0)
        column.setSpacing(8)

        summary = body_text(str(data["summary"]))
        summary.setStyleSheet("font-size: 11pt; font-weight: 700;")
        column.addWidget(summary)
        column.addWidget(note(str(data["detail"])))
        report = readonly_text(str(data["report"]), minimum_height=250)
        column.addWidget(report, stretch=1)
        self.apply_button = primary_button("Применить", width=130)
        self.apply_button.setEnabled(False)
        self.apply_button.setToolTip(
            "Кандидат не готов: демо-страница не строит модель."
        )
        column.addWidget(action_row(self.apply_button, stretch_before=False))
        column.addWidget(
            note(
                "Применение недоступно: нет размеченного holdout и явного "
                "разрешения на обучение."
            )
        )
        return page

    def _build_bias(self, data: dict) -> QWidget:
        page = QWidget()
        column = QVBoxLayout(page)
        column.setContentsMargins(0, 4, 0, 0)
        column.setSpacing(8)
        summary = body_text(str(data["bias_summary"]))
        summary.setStyleSheet("font-size: 11pt; font-weight: 700;")
        column.addWidget(summary)
        text = readonly_text(str(data["bias_text"]), minimum_height=250)
        column.addWidget(text, stretch=1)
        column.addWidget(note(str(data["ips_note"])))
        return page

    def _build_reviews(self, data: dict) -> QWidget:
        page = QWidget()
        column = QVBoxLayout(page)
        column.setContentsMargins(0, 4, 0, 0)
        column.setSpacing(8)

        self.review_table = DataTable()
        self.review_table.setMinimumHeight(270)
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
        column.addWidget(
            note(
                "Кнопки разбора меняют только демо-таблицу. В Tk вердикт "
                "пишется в surprise-reviews.jsonl; здесь файл не трогается."
            )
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
        self.review_table.set_spec(
            REVIEW_COLUMNS,
            self._review_rows(),
            accent_columns={3, 6},
        )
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
        self._resolutions[row] = resolution
        self._refresh_reviews(select=row)
        self.notified.emit(
            f"Разбор: {RESOLUTION_TITLES.get(resolution, resolution)} (демо)"
        )


__all__ = ["REVIEW_COLUMNS", "TrainingPage"]

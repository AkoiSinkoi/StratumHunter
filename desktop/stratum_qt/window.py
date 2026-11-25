"""Main window shell for the Qt spike."""

from __future__ import annotations

import math

from PySide6.QtCore import QPointF, Qt
from PySide6.QtGui import QColor, QIcon, QPainter, QPixmap, QPolygonF
from PySide6.QtWidgets import (
    QHBoxLayout,
    QMainWindow,
    QMessageBox,
    QStackedWidget,
    QVBoxLayout,
    QWidget,
)

from .chrome import IconRail, Toast, TopBar
from .colonization_page import ColonizationPage
from .neutron_page import NeutronPage
from .route_page import RoutePage
from .runtime import StratumRuntime
from .settings_page import SettingsPage
from .stats_page import StatsPage
from .terraform_page import TerraformPage
from .theme import PALETTE
from .training_page import TrainingPage
from .widgets import Backdrop
from . import __version__


def app_icon() -> QIcon:
    pixmap = QPixmap(64, 64)
    pixmap.fill(Qt.transparent)
    painter = QPainter(pixmap)
    painter.setRenderHint(QPainter.Antialiasing, True)
    polygon = QPolygonF(
        [
            QPointF(
                32 + 28 * math.cos(math.radians(-90 + 60 * i)),
                32 + 28 * math.sin(math.radians(-90 + 60 * i)),
            )
            for i in range(6)
        ]
    )
    painter.setBrush(QColor(PALETTE.panel_bg))
    painter.setPen(QColor(PALETTE.accent_fg))
    painter.drawPolygon(polygon)
    painter.setPen(QColor(PALETTE.accent_fg))
    painter.drawLine(22, 32, 42, 32)
    painter.drawLine(32, 22, 32, 42)
    painter.end()
    return QIcon(pixmap)


class MainWindow(QMainWindow):
    PAGES = (
        ("route", 0),
        ("neutron", 1),
        ("terraform", 2),
        ("colonization", 3),
        ("stats", 4),
        ("training", 5),
        ("settings", 6),
    )

    def __init__(self, runtime: StratumRuntime | None = None) -> None:
        super().__init__()
        self.setWindowTitle(f"Stratum Hunter {__version__}")
        self.setWindowIcon(app_icon())
        self.resize(1320, 900)
        self.setMinimumSize(980, 640)

        #: Tests inject a runtime with a temporary data directory and an empty
        #: journal reader; the normal entry point still owns its runtime.
        self.runtime = runtime if runtime is not None else StratumRuntime(self)
        self._backdrop = Backdrop(self)
        self.setCentralWidget(self._backdrop)
        root = QHBoxLayout(self._backdrop)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(0)

        self._rail = IconRail()
        root.addWidget(self._rail)

        main = QWidget()
        main_column = QVBoxLayout(main)
        main_column.setContentsMargins(0, 0, 0, 0)
        main_column.setSpacing(0)
        self.top_bar = TopBar()
        main_column.addWidget(self.top_bar)
        self._stack = QStackedWidget()
        main_column.addWidget(self._stack, stretch=1)
        root.addWidget(main, stretch=1)

        self.route_page = RoutePage(runtime=self.runtime)
        self.neutron_page = NeutronPage(runtime=self.runtime)
        self.terraform_page = TerraformPage(runtime=self.runtime)
        self.colonization_page = ColonizationPage(runtime=self.runtime)
        self.stats_page = StatsPage(runtime=self.runtime)
        self.training_page = TrainingPage(runtime=self.runtime)
        self.settings_page = SettingsPage(runtime=self.runtime)
        for page in (
            self.route_page,
            self.neutron_page,
            self.terraform_page,
            self.colonization_page,
            self.stats_page,
            self.training_page,
            self.settings_page,
        ):
            self._stack.addWidget(page)

        self._rail.selected.connect(self._show_page)
        self._rail.set_active("route")
        self._toast = Toast(self._backdrop)
        self.runtime.notified.connect(self._toast.show_message)
        self.runtime.question_requested.connect(self._ask_more_time)
        self.runtime.stream_state.connect(self.top_bar.set_journal_state)
        self.route_page.review_requested.connect(self._open_training_review)
        for page in (
            self.route_page,
            self.neutron_page,
            self.terraform_page,
            self.colonization_page,
            self.stats_page,
            self.training_page,
            self.settings_page,
        ):
            page.notified.connect(self._toast.show_message)
        self.runtime.start()

    def _ask_more_time(self, text: str) -> None:
        answer = QMessageBox.question(
            self,
            "Продолжить поиск",
            text,
            QMessageBox.Yes | QMessageBox.No,
            QMessageBox.No,
        )
        self.runtime.answer_question(answer == QMessageBox.Yes)

    def closeEvent(self, event) -> None:  # noqa: ANN001 - Qt override
        self.runtime.stop()
        super().closeEvent(event)

    def _show_page(self, key: str) -> None:
        for page_key, index in self.PAGES:
            if page_key == key:
                self._stack.setCurrentIndex(index)
                self._rail.set_active(key)
                return

    def _open_training_review(self) -> None:
        self._show_page("training")
        self.training_page.focus_review()

    def resizeEvent(self, event) -> None:  # noqa: ANN001 - Qt override
        super().resizeEvent(event)
        if hasattr(self, "_toast"):
            self._toast._reposition()


__all__ = ["MainWindow", "app_icon"]

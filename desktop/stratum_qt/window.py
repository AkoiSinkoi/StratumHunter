"""Main window shell for the Qt spike."""

from __future__ import annotations

import math

from PySide6.QtCore import QPointF, Qt
from PySide6.QtGui import QColor, QIcon, QPainter, QPixmap, QPolygonF
from PySide6.QtWidgets import (
    QHBoxLayout,
    QMainWindow,
    QStackedWidget,
    QVBoxLayout,
    QWidget,
)

from .chrome import IconRail, Toast, TopBar
from .colonization_page import ColonizationPage
from .neutron_page import NeutronPage
from .route_page import RoutePage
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

    def __init__(self) -> None:
        super().__init__()
        self.setWindowTitle(f"Stratum Hunter {__version__} · PySide6 template")
        self.setWindowIcon(app_icon())
        self.resize(1320, 900)
        self.setMinimumSize(980, 640)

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
        main_column.addWidget(TopBar())
        self._stack = QStackedWidget()
        main_column.addWidget(self._stack, stretch=1)
        root.addWidget(main, stretch=1)

        self.route_page = RoutePage()
        self.neutron_page = NeutronPage()
        self.terraform_page = TerraformPage()
        self.colonization_page = ColonizationPage()
        self.stats_page = StatsPage()
        self.training_page = TrainingPage()
        self.settings_page = SettingsPage()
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

    def _show_page(self, key: str) -> None:
        for page_key, index in self.PAGES:
            if page_key == key:
                self._stack.setCurrentIndex(index)
                self._rail.set_active(key)
                return

    def resizeEvent(self, event) -> None:  # noqa: ANN001 - Qt override
        super().resizeEvent(event)
        if hasattr(self, "_toast"):
            self._toast._reposition()


__all__ = ["MainWindow", "app_icon"]

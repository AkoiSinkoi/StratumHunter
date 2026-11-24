"""The shared page shell: a scroll area with the Route page's two columns.

Every dashboard page uses the same composition as the accepted Route page:

* two columns above :data:`PageScroll.BREAKPOINT`, one column below it;
* full-width cards (tables, reports) are added after the columns and span the
  whole content width;
* cards never float on the backdrop -- callers put every control inside a
  :class:`~stratum_qt.widgets.GlassCard`.
"""

from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QBoxLayout,
    QFrame,
    QScrollArea,
    QVBoxLayout,
    QWidget,
)


class PageScroll(QWidget):
    """A scrollable dashboard canvas with left/right columns and a full row."""

    BREAKPOINT = 1100

    def __init__(
        self,
        parent: QWidget | None = None,
        *,
        breakpoint: int | None = None,
    ) -> None:
        super().__init__(parent)
        self._breakpoint = int(breakpoint or self.BREAKPOINT)
        self._stacked = False
        self._sealed = False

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

        self.left = QWidget()
        self.left_layout = QVBoxLayout(self.left)
        self.left_layout.setContentsMargins(0, 0, 0, 0)
        self.left_layout.setSpacing(14)

        self.right = QWidget()
        self.right_layout = QVBoxLayout(self.right)
        self.right_layout.setContentsMargins(0, 0, 0, 0)
        self.right_layout.setSpacing(14)

        self._columns.addWidget(self.left, stretch=3)
        self._columns.addWidget(self.right, stretch=2)
        outer.addLayout(self._columns)

        self._full = QVBoxLayout()
        self._full.setContentsMargins(0, 0, 0, 0)
        self._full.setSpacing(14)
        outer.addLayout(self._full)

        outer.addStretch(1)
        scroll.setWidget(content)
        self._scroll = scroll
        self._content = content

        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.addWidget(scroll)

    # ----------------------------------------------------------------- build

    def add_left(self, widget: QWidget, stretch: int = 0) -> None:
        self.left_layout.addWidget(widget, stretch)

    def add_right(self, widget: QWidget, stretch: int = 0) -> None:
        self.right_layout.addWidget(widget, stretch)

    def add_full(self, widget: QWidget, stretch: int = 0) -> None:
        self._full.addWidget(widget, stretch)

    def seal(self) -> None:
        """Pin the columns to the top once every card has been added."""
        if self._sealed:
            return
        self.left_layout.addStretch(1)
        self.right_layout.addStretch(1)
        self._sealed = True

    # ------------------------------------------------------------ responsive

    def resizeEvent(self, event) -> None:  # noqa: ANN001 - Qt override
        super().resizeEvent(event)
        self._sync_columns()

    def showEvent(self, event) -> None:  # noqa: ANN001 - Qt override
        super().showEvent(event)
        self._sync_columns()

    def _sync_columns(self) -> None:
        host = self.window()
        width = host.width() if host is not self else self.width()
        stacked = width < self._breakpoint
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


__all__ = ["PageScroll"]

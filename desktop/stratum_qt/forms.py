"""Reusable form pieces in the Route card grammar.

Cards show a small upper-case caption, then the control.  These helpers keep
that rhythm identical on every page so a new tab cannot invent its own label
style.  Nothing here paints: callers place the result inside a ``GlassCard``.
"""

from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QCheckBox,
    QHBoxLayout,
    QLabel,
    QPlainTextEdit,
    QPushButton,
    QSizePolicy,
    QVBoxLayout,
    QWidget,
)


def field(
    caption: str,
    widget: QWidget,
    *,
    suffix: str | None = None,
) -> QWidget:
    """A captioned control, optionally with a unit suffix on the same row."""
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


def pair(first: QWidget, second: QWidget, *, spacing: int = 10) -> QWidget:
    """Two equal-width fields side by side, stacking is the caller's choice."""
    box = QWidget()
    row = QHBoxLayout(box)
    row.setContentsMargins(0, 0, 0, 0)
    row.setSpacing(spacing)
    row.addWidget(first, stretch=1)
    row.addWidget(second, stretch=1)
    return box


def note(text: str, *, wrap: int = 0) -> QLabel:
    """Secondary prose: readable, quiet, never a legal contract."""
    label = QLabel(text)
    label.setObjectName("Muted")
    label.setWordWrap(True)
    if wrap:
        label.setMaximumWidth(wrap)
    label.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Maximum)
    return label


def hint(text: str) -> QLabel:
    label = QLabel(text)
    label.setObjectName("Buffer")
    label.setWordWrap(True)
    return label


def body_text(text: str = "") -> QLabel:
    label = QLabel(text)
    label.setObjectName("Body")
    label.setWordWrap(True)
    label.setTextInteractionFlags(Qt.TextSelectableByMouse)
    return label


def checkbox(text: str, checked: bool = False) -> QCheckBox:
    box = QCheckBox(text)
    box.setChecked(checked)
    box.setCursor(Qt.PointingHandCursor)
    return box


def action_row(
    primary: QPushButton,
    *buttons: QPushButton,
    stretch_before: bool = True,
) -> QWidget:
    """A right-aligned action row; primary stays the last, strongest button."""
    box = QWidget()
    row = QHBoxLayout(box)
    row.setContentsMargins(0, 0, 0, 0)
    row.setSpacing(8)
    if stretch_before:
        row.addStretch(1)
    for button in buttons:
        row.addWidget(button)
    row.addWidget(primary)
    return box


def primary_button(text: str, *, width: int = 128) -> QPushButton:
    button = QPushButton(text)
    button.setObjectName("Primary")
    button.setCursor(Qt.PointingHandCursor)
    button.setMinimumWidth(width)
    return button


def ghost_button(text: str) -> QPushButton:
    button = QPushButton(text)
    button.setObjectName("Ghost")
    button.setCursor(Qt.PointingHandCursor)
    return button


def readonly_text(text: str = "", *, minimum_height: int = 180) -> QPlainTextEdit:
    """Read-only report text: monospace is not implied, the page decides."""
    view = QPlainTextEdit()
    view.setReadOnly(True)
    view.setPlainText(text)
    view.setMinimumHeight(minimum_height)
    view.setFrameShape(QPlainTextEdit.NoFrame)
    return view


def stat_row(*tiles: QWidget) -> QWidget:
    box = QWidget()
    row = QHBoxLayout(box)
    row.setContentsMargins(0, 0, 0, 0)
    row.setSpacing(18)
    for tile in tiles:
        row.addWidget(tile, stretch=1)
    return box


__all__ = [
    "action_row",
    "body_text",
    "checkbox",
    "field",
    "ghost_button",
    "hint",
    "note",
    "pair",
    "primary_button",
    "readonly_text",
    "stat_row",
]

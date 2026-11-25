"""Qt theme: palette, fonts and the application style sheet.

The colours come from :mod:`stratum_desktop.theme`, the single palette shared by
the Qt shell, the tests and the self-test, so they cannot drift apart.
"""

from __future__ import annotations

from dataclasses import fields, replace

from PySide6.QtGui import QColor

from stratum_desktop.theme import (
    DARK,
    DISPLAY_FONT_FAMILY,
    FONT_FAMILY,
    MONO_FONT_FAMILY,
    Theme,
    get_theme,
)

#: A stable object that modules keep from import time.  Theme switches mutate
#: its fields in place instead of rebinding the global, so every widget that did
#: ``from .theme import PALETTE`` sees the new colours without a module reload.
PALETTE: Theme = replace(DARK)
DISPLAY = DISPLAY_FONT_FAMILY
BODY = FONT_FAMILY
MONO = MONO_FONT_FAMILY


def use_theme(name: str | None) -> Theme:
    """Apply a palette to the current process and return it.

    ``Theme`` is frozen, but :data:`PALETTE` is deliberately a separate copy:
    copying the requested fields into it keeps every existing reference valid.
    The window still rebuilds palette-bound widgets and inline style sheets, but
    imported palette names no longer pin the old colours.
    """
    target = get_theme(name)
    for field in fields(Theme):
        object.__setattr__(PALETTE, field.name, getattr(target, field.name))
    return PALETTE


def rgba(value: str, alpha: int) -> str:
    """``#rrggbb`` + 0-255 alpha as a CSS ``rgba(...)`` string."""
    colour = QColor(value)
    return f"rgba({colour.red()}, {colour.green()}, {colour.blue()}, {alpha})"


def qcolor(value: str, alpha: int = 255) -> QColor:
    colour = QColor(value)
    colour.setAlpha(alpha)
    return colour


def stylesheet(p: Theme | None = None) -> str:
    """The whole application style sheet.

    Widgets that paint themselves (cards, ring, emblem) take colours from the
    same palette directly; this sheet covers the stock controls.
    """
    p = p or PALETTE
    return f"""
    * {{
        font-family: "{BODY}";
        outline: none;
    }}
    QWidget {{
        color: {p.text_fg};
    }}
    QMainWindow, QWidget#Backdrop {{
        background: transparent;
    }}
    QToolTip {{
        background: {p.entry_bg};
        color: {p.text_fg};
        border: 1px solid {p.border_fg};
        border-radius: 6px;
        padding: 4px 7px;
        font-size: 9pt;
    }}

    QLabel#Brand {{
        font-family: "{DISPLAY}";
        font-size: 16pt;
        font-weight: 700;
        letter-spacing: 2px;
        color: {p.text_fg};
    }}
    QLabel#CardTitle {{
        font-family: "{DISPLAY}";
        font-size: 10pt;
        font-weight: 700;
        letter-spacing: 1.6px;
        color: {p.accent_fg};
    }}
    QLabel#Caption {{
        font-family: "{DISPLAY}";
        font-size: 7.5pt;
        font-weight: 700;
        letter-spacing: 1.2px;
        color: {p.muted_fg};
    }}
    QLabel#Muted {{
        color: {p.muted_fg};
        font-size: 9pt;
    }}
    QLabel#Body {{
        color: {p.text_fg};
        font-size: 9.5pt;
    }}
    QLabel#Value {{
        font-family: "{DISPLAY}";
        font-size: 13pt;
        font-weight: 700;
        color: {p.text_fg};
    }}
    QLabel#RouteLine {{
        font-size: 10pt;
        color: {p.text_fg};
    }}
    QLabel#Buffer {{
        font-size: 9pt;
        color: {p.muted_fg};
    }}

    QLineEdit {{
        background: {p.entry_bg};
        color: {p.entry_fg};
        border: 1px solid {p.field_border_fg};
        border-radius: 8px;
        padding: 7px 10px;
        selection-background-color: {p.selection_bg};
        selection-color: {p.text_fg};
        font-size: 10pt;
    }}
    QLineEdit:hover {{
        border-color: {p.field_focus_fg};
    }}
    QLineEdit:focus {{
        border: 1px solid {p.field_focus_fg};
        background: {p.panel_bg};
    }}
    QLineEdit:disabled {{
        color: {p.muted_fg};
        background: {rgba(p.entry_bg, 150)};
        border-color: {p.border_fg};
    }}

    QComboBox {{
        background: {p.entry_bg};
        color: {p.entry_fg};
        border: 1px solid {p.border_fg};
        border-radius: 8px;
        padding: 6px 10px;
        min-height: 20px;
        font-size: 9.5pt;
    }}
    QComboBox:hover {{
        border-color: {p.field_border_fg};
    }}
    QComboBox:focus {{
        border-color: {p.field_focus_fg};
    }}
    QComboBox:disabled {{
        color: {p.muted_fg};
        background: {rgba(p.entry_bg, 150)};
        border-color: {p.border_fg};
    }}
    QComboBox::drop-down {{
        border: none;
        width: 24px;
    }}
    QComboBox::down-arrow {{
        image: none;
        width: 0;
        height: 0;
    }}
    QComboBox QAbstractItemView {{
        background: {p.panel_bg};
        color: {p.text_fg};
        border: 1px solid {p.border_fg};
        border-radius: 8px;
        padding: 4px;
        selection-background-color: {p.selection_bg};
        selection-color: {p.text_fg};
        outline: none;
    }}
    QComboBox QAbstractItemView::item {{
        padding: 5px 8px;
        border-radius: 5px;
    }}
    QListView {{
        background: {p.panel_bg};
        color: {p.text_fg};
        border: 1px solid {p.border_fg};
        border-radius: 8px;
        padding: 4px;
        outline: none;
        selection-background-color: {p.selection_bg};
        selection-color: {p.text_fg};
    }}
    QListView::item {{
        padding: 5px 8px;
        border-radius: 5px;
    }}
    QListView::item:selected {{
        background: {p.selection_bg};
        color: {p.text_fg};
    }}

    QPushButton {{
        background: {p.button_bg};
        color: {p.text_fg};
        border: 1px solid {p.border_fg};
        border-radius: 8px;
        padding: 7px 15px;
        font-size: 9.5pt;
        font-weight: 600;
    }}
    QPushButton:hover {{
        background: {p.button_active_bg};
        border-color: {p.field_border_fg};
    }}
    QPushButton:pressed {{
        background: {p.selection_bg};
    }}
    QPushButton:disabled {{
        color: {p.muted_fg};
        border-color: {p.border_fg};
        background: {p.panel_bg};
    }}
    QPushButton#Primary {{
        background: qlineargradient(x1:0, y1:0, x2:1, y2:1,
            stop:0 {p.progress_start_fg}, stop:1 {p.progress_end_fg});
        color: #ffffff;
        border: none;
    }}
    QPushButton#Primary:hover {{
        background: qlineargradient(x1:0, y1:0, x2:1, y2:1,
            stop:0 {p.field_focus_fg}, stop:1 {p.progress_end_fg});
    }}
    QPushButton#Primary:pressed {{
        background: {p.progress_end_fg};
    }}
    QPushButton#Primary:disabled {{
        background: {p.panel_bg};
        color: {p.muted_fg};
        border: 1px solid {p.border_fg};
    }}
    QPushButton#Ghost {{
        background: transparent;
        border: 1px solid transparent;
        color: {p.muted_fg};
    }}
    QPushButton#Ghost:hover {{
        color: {p.text_fg};
        border-color: {p.border_fg};
        background: {p.button_bg};
    }}

    QFrame#Divider {{
        background: {rgba(p.border_fg, 170)};
        border: none;
        max-height: 1px;
    }}
    QFrame#Rail {{
        background: {rgba(p.window_bg, 190)};
        border-right: 1px solid {rgba(p.border_fg, 160)};
    }}

    QScrollArea {{
        background: transparent;
        border: none;
    }}
    QScrollArea > QWidget > QWidget {{
        background: transparent;
    }}
    QScrollBar:vertical {{
        background: transparent;
        width: 10px;
        margin: 2px;
    }}
    QScrollBar::handle:vertical {{
        background: {rgba(p.border_fg, 230)};
        min-height: 34px;
        border-radius: 4px;
    }}
    QScrollBar::handle:vertical:hover {{
        background: {p.field_border_fg};
    }}
    QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical,
    QScrollBar::add-page:vertical, QScrollBar::sub-page:vertical {{
        background: transparent;
        height: 0;
    }}
    QScrollBar:horizontal {{
        background: transparent;
        height: 10px;
        margin: 2px;
    }}
    QScrollBar::handle:horizontal {{
        background: {rgba(p.border_fg, 230)};
        min-width: 34px;
        border-radius: 4px;
    }}
    QScrollBar::handle:horizontal:hover {{
        background: {p.field_border_fg};
    }}
    QScrollBar::add-line:horizontal, QScrollBar::sub-line:horizontal,
    QScrollBar::add-page:horizontal, QScrollBar::sub-page:horizontal {{
        background: transparent;
        width: 0;
    }}

    QCheckBox, QRadioButton {{
        color: {p.text_fg};
        font-size: 9.5pt;
        spacing: 8px;
    }}
    QCheckBox:disabled, QRadioButton:disabled {{
        color: {p.muted_fg};
    }}
    QCheckBox::indicator, QRadioButton::indicator {{
        width: 16px;
        height: 16px;
        background: {p.entry_bg};
        border: 1px solid {p.field_border_fg};
    }}
    QCheckBox::indicator {{
        border-radius: 4px;
    }}
    QRadioButton::indicator {{
        border-radius: 8px;
    }}
    QCheckBox::indicator:hover, QRadioButton::indicator:hover {{
        border-color: {p.field_focus_fg};
    }}
    QCheckBox::indicator:checked {{
        background: {p.progress_start_fg};
        border-color: {p.progress_start_fg};
    }}
    QRadioButton::indicator:checked {{
        border-color: {p.progress_start_fg};
        background: qradialgradient(cx:0.5, cy:0.5, radius:0.5,
            fx:0.5, fy:0.5,
            stop:0 {p.text_fg}, stop:0.42 {p.text_fg},
            stop:0.5 {p.progress_start_fg}, stop:1 {p.progress_start_fg});
    }}
    QCheckBox::indicator:disabled, QRadioButton::indicator:disabled {{
        background: {rgba(p.entry_bg, 150)};
        border-color: {p.border_fg};
    }}

    QPlainTextEdit {{
        background: {rgba(p.panel_bg, 150)};
        color: {p.text_fg};
        border: 1px solid {p.border_fg};
        border-radius: 8px;
        padding: 8px 10px;
        selection-background-color: {p.selection_bg};
        selection-color: {p.text_fg};
        font-size: 9pt;
    }}
    QPlainTextEdit:focus {{
        border-color: {p.field_focus_fg};
    }}

    QTableView {{
        background: transparent;
        alternate-background-color: {p.row_alt_bg};
        color: {p.text_fg};
        border: none;
        gridline-color: transparent;
        selection-background-color: {p.row_highlight_bg};
        selection-color: {p.text_fg};
        font-size: 9pt;
    }}
    QTableView::item {{
        padding: 3px 6px;
        border: none;
    }}
    QHeaderView::section {{
        background: {p.header_bg};
        color: {p.muted_fg};
        border: none;
        border-bottom: 1px solid {rgba(p.border_fg, 180)};
        padding: 5px 6px;
        font-family: "{DISPLAY}";
        font-size: 7.5pt;
        font-weight: 700;
        letter-spacing: 0.6px;
    }}
    QTableCornerButton::section {{
        background: {p.header_bg};
        border: none;
    }}

    QProgressBar {{
        background: {p.progress_track_bg};
        border: none;
        border-radius: 2px;
        max-height: 4px;
    }}
    QProgressBar::chunk {{
        border-radius: 2px;
        background: qlineargradient(x1:0, y1:0, x2:1, y2:0,
            stop:0 {p.progress_start_fg}, stop:1 {p.progress_end_fg});
    }}

    QMessageBox {{
        background: {p.panel_bg};
    }}
    """


__all__ = [
    "BODY",
    "DISPLAY",
    "MONO",
    "PALETTE",
    "qcolor",
    "rgba",
    "stylesheet",
    "use_theme",
]

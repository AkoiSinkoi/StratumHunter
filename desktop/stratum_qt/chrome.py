"""Window chrome: top bar, navigation rail, segmented tabs and toast."""

from __future__ import annotations

import math
from dataclasses import dataclass

from PySide6.QtCore import QPointF, QTimer, Qt, Signal
from PySide6.QtGui import QColor, QPainter, QRadialGradient
from PySide6.QtWidgets import (
    QButtonGroup,
    QFrame,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QSizePolicy,
    QToolButton,
    QVBoxLayout,
    QWidget,
)

from .theme import BODY, DISPLAY, PALETTE, rgba


class PulseDot(QWidget):
    """Small glowing dot that breathes while its pill is visible."""

    def __init__(self, colour: str, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._colour = QColor(colour)
        self._phase = 0.0
        self.setFixedSize(12, 12)
        self.setAttribute(Qt.WA_TransparentForMouseEvents, True)
        self._timer = QTimer(self)
        self._timer.setInterval(45)
        self._timer.timeout.connect(self._beat)

    def set_colour(self, colour: str) -> None:
        self._colour = QColor(colour)
        self.update()

    def showEvent(self, event) -> None:  # noqa: ANN001 - Qt override
        super().showEvent(event)
        self._timer.start()

    def hideEvent(self, event) -> None:  # noqa: ANN001 - Qt override
        self._timer.stop()
        super().hideEvent(event)

    def _beat(self) -> None:
        self._phase = (self._phase + 0.14) % (math.tau)
        self.update()

    def paintEvent(self, event) -> None:  # noqa: ANN001 - Qt override
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing, True)
        pulse = 0.5 + 0.5 * math.sin(self._phase)
        centre = QPointF(self.width() / 2.0, self.height() / 2.0)
        reach = 3.6 + 1.9 * pulse
        colour = self._colour
        glow = QRadialGradient(centre, reach)
        glow.setColorAt(
            0.0,
            QColor(colour.red(), colour.green(), colour.blue(), int(50 + 175 * pulse)),
        )
        glow.setColorAt(
            0.45,
            QColor(colour.red(), colour.green(), colour.blue(), int(25 + 105 * pulse)),
        )
        glow.setColorAt(1.0, QColor(colour.red(), colour.green(), colour.blue(), 0))
        painter.setPen(Qt.NoPen)
        painter.setBrush(glow)
        painter.drawEllipse(centre, reach, reach)

        painter.setBrush(
            QColor(colour.red(), colour.green(), colour.blue(), int(165 + 90 * pulse))
        )
        core = 1.8 + 0.8 * pulse
        painter.drawEllipse(centre, core, core)
        painter.end()


class StatusPill(QFrame):
    """A small rounded status chip with a pulsing coloured dot."""

    clicked = Signal()

    def __init__(
        self,
        text: str,
        *,
        colour: str | None = None,
        clickable: bool = False,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self._clickable = clickable
        if clickable:
            self.setCursor(Qt.PointingHandCursor)
        tone = colour or PALETTE.accent_fg
        self.setStyleSheet(
            f"""
            QFrame {{
                background: {rgba(tone, 28)};
                border: 1px solid {rgba(tone, 85)};
                border-radius: 10px;
            }}
            """
        )
        row = QHBoxLayout(self)
        row.setContentsMargins(8, 3, 10, 3)
        row.setSpacing(6)
        self.dot = PulseDot(tone)
        label = QLabel(text)
        label.setAttribute(Qt.WA_TransparentForMouseEvents, True)
        label.setStyleSheet(
            f"color: {tone}; font-family: '{DISPLAY}'; font-size: 8pt;"
            " font-weight: 700; letter-spacing: 0.6px; background: transparent;"
            " border: none;"
        )
        row.addWidget(self.dot)
        row.addWidget(label)
        self._label = label
        self._tone = tone
        self.setSizePolicy(QSizePolicy.Maximum, QSizePolicy.Fixed)

    def set_state(self, text: str | None = None, colour: str | None = None) -> None:
        if text is not None:
            self._label.setText(text)
        if colour is not None and colour != self._tone:
            self._tone = colour
            self.setStyleSheet(
                f"""
                QFrame {{
                    background: {rgba(colour, 28)};
                    border: 1px solid {rgba(colour, 85)};
                    border-radius: 10px;
                }}
                """
            )
            self._label.setStyleSheet(
                f"color: {colour}; font-family: '{DISPLAY}'; font-size: 8pt;"
                " font-weight: 700; letter-spacing: 0.6px;"
                " background: transparent; border: none;"
            )
            self.dot.set_colour(colour)

    def mouseReleaseEvent(self, event) -> None:  # noqa: ANN001 - Qt override
        if self._clickable and event.button() == Qt.LeftButton:
            self.clicked.emit()
        super().mouseReleaseEvent(event)


class TopBar(QWidget):
    """Brand on the left, stream and journal state on the right."""

    services_requested = Signal()

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setFixedHeight(62)
        row = QHBoxLayout(self)
        row.setContentsMargins(20, 8, 20, 8)
        row.setSpacing(12)

        brand = QLabel(
            f'<span style="color:{PALETTE.text_fg}">STRATUM</span>'
            f'&nbsp;<span style="color:{PALETTE.accent_fg}">HUNTER</span>'
        )
        brand.setObjectName("Brand")
        brand.setTextFormat(Qt.RichText)
        row.addWidget(brand)
        row.addStretch(1)
        stream = StatusPill("OnStream", colour=PALETTE.muted_fg)
        stream.setToolTip("Поток: журнал не найден")
        row.addWidget(stream)
        offline = StatusPill(
            "Offline", colour=PALETTE.muted_fg, clickable=True
        )
        offline.setToolTip(
            "Сервисы: проверка не выполнялась — нажмите, чтобы открыть"
        )
        offline.clicked.connect(self.services_requested)
        row.addWidget(offline)
        self.stream = stream
        self.offline = offline

    def set_journal_state(self, online: bool, reading: bool = False) -> None:
        """The Tk stream pill: green with a journal, muted without one."""
        if online:
            self.stream.set_state("OnStream", PALETTE.status_ok_fg)
            self.stream.setToolTip(
                "Поток: журнал прочитан"
                + (", идёт чтение" if reading else "")
            )
        else:
            self.stream.set_state("OnStream", PALETTE.muted_fg)
            self.stream.setToolTip("Поток: журнал не найден")

    def set_api_state(self, online: bool) -> None:
        if online:
            self.offline.set_state("Live", PALETTE.status_ok_fg)
            self.offline.setToolTip(
                "Сервисы: Spansh доступен — нажмите для подробностей"
            )
        else:
            self.offline.set_state("Offline", PALETTE.muted_fg)
            self.offline.setToolTip(
                "Сервисы: офлайн — нажмите, чтобы проверить доступность"
            )

    def paintEvent(self, event) -> None:  # noqa: ANN001 - Qt override
        super().paintEvent(event)
        from PySide6.QtGui import QColor, QPainter

        painter = QPainter(self)
        painter.setPen(QColor(*_rgb(PALETTE.border_fg), 140))
        y = self.height() - 1
        painter.drawLine(16, y, self.width() - 16, y)
        painter.end()


def _rgb(value: str) -> tuple[int, int, int]:
    text = value.lstrip("#")
    return int(text[0:2], 16), int(text[2:4], 16), int(text[4:6], 16)


@dataclass(frozen=True)
class NavEntry:
    key: str
    glyph: str
    label: str


class RailButton(QToolButton):
    def __init__(self, entry: NavEntry, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.entry = entry
        self.setText(entry.glyph)
        self.setToolTip(entry.label)
        self.setCheckable(True)
        self.setCursor(Qt.PointingHandCursor)
        self.setFixedSize(42, 42)
        self.setStyleSheet(
            f"""
            QToolButton {{
                background: transparent;
                border: 1px solid transparent;
                border-radius: 10px;
                color: {PALETTE.muted_fg};
                font-family: "Segoe UI Symbol", "{DISPLAY}";
                font-size: 15pt;
            }}
            QToolButton:hover {{
                background: {rgba(PALETTE.border_fg, 110)};
                color: {PALETTE.text_fg};
            }}
            QToolButton:checked {{
                background: {rgba(PALETTE.accent_fg, 30)};
                border: 1px solid {rgba(PALETTE.accent_fg, 80)};
                color: {PALETTE.accent_fg};
            }}
            """
        )


class IconRail(QFrame):
    """The narrow left rail; the route page is the only real destination."""

    selected = Signal(str)

    ENTRIES = (
        NavEntry("route", "◈", "Маршрут"),
        NavEntry("neutron", "✦", "Нейтрон"),
        NavEntry("terraform", "◉", "Терраформ"),
        NavEntry("colonization", "⬡", "Колонии"),
        NavEntry("mining", "⛏", "Добыча"),
        NavEntry("stats", "▤", "Статистика"),
        NavEntry("training", "◫", "Обучение"),
        NavEntry("settings", "⚙", "Настройки"),
    )

    def __init__(
        self,
        parent: QWidget | None = None,
        *,
        hidden: frozenset[str] | set[str] = frozenset(),
    ) -> None:
        super().__init__(parent)
        self.setObjectName("Rail")
        self.setFixedWidth(64)
        column = QVBoxLayout(self)
        column.setContentsMargins(10, 12, 10, 12)
        column.setSpacing(6)

        self._group = QButtonGroup(self)
        self._group.setExclusive(True)
        self._buttons: dict[str, RailButton] = {}
        #: Entries this build does not offer.  Kept in ``ENTRIES`` so the icons
        #: and labels stay declared next to each other; only the button is gone.
        self.hidden = frozenset(hidden)

        def add_entry(entry: NavEntry) -> None:
            button = RailButton(entry)
            self._group.addButton(button)
            self._buttons[entry.key] = button
            button.clicked.connect(
                lambda _checked=False, key=entry.key: self.selected.emit(key)
            )
            column.addWidget(button, alignment=Qt.AlignHCenter)

        for entry in self.ENTRIES:
            if entry.key == "settings" or entry.key in self.hidden:
                continue
            add_entry(entry)
        column.addStretch(1)
        for entry in self.ENTRIES:
            if entry.key == "settings":
                add_entry(entry)

    def visible_keys(self) -> list[str]:
        """Keys the rail actually offers, in display order."""
        return [key for key in self._buttons]

    def set_active(self, key: str) -> None:
        button = self._buttons.get(key)
        if button is not None:
            button.setChecked(True)


class SegmentedControl(QWidget):
    """A row of exclusive text tabs with an accent underline."""

    changed = Signal(int)

    def __init__(self, labels: list[str], parent: QWidget | None = None) -> None:
        super().__init__(parent)
        row = QHBoxLayout(self)
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(4)
        self._group = QButtonGroup(self)
        self._group.setExclusive(True)
        for index, text in enumerate(labels):
            button = QPushButton(text)
            button.setCheckable(True)
            button.setCursor(Qt.PointingHandCursor)
            button.setStyleSheet(
                f"""
                QPushButton {{
                    background: transparent;
                    border: none;
                    border-bottom: 2px solid transparent;
                    border-radius: 0;
                    padding: 6px 10px 7px 10px;
                    color: {PALETTE.muted_fg};
                    font-size: 9pt;
                    font-weight: 600;
                }}
                QPushButton:hover {{
                    color: {PALETTE.text_fg};
                }}
                QPushButton:checked {{
                    color: {PALETTE.accent_fg};
                    border-bottom: 2px solid {PALETTE.accent_fg};
                }}
                """
            )
            self._group.addButton(button, index)
            row.addWidget(button)
            if index == 0:
                button.setChecked(True)
        row.addStretch(1)
        self._group.idClicked.connect(self.changed)

    def set_current(self, index: int) -> None:
        button = self._group.button(index)
        if button is not None:
            button.setChecked(True)


class Toast(QLabel):
    """Transient confirmation at the bottom of the window."""

    def __init__(self, parent: QWidget) -> None:
        super().__init__(parent)
        self.setAlignment(Qt.AlignCenter)
        self.setAttribute(Qt.WA_TransparentForMouseEvents, True)
        self.restyle()
        self.hide()
        self._timer = QTimer(self)
        self._timer.setSingleShot(True)
        self._timer.timeout.connect(self.hide)

    def restyle(self) -> None:
        """Re-read the palette; the toast outlives a shell rebuild."""
        self.setStyleSheet(
            f"""
            QLabel {{
                background: {rgba(PALETTE.panel_bg, 222)};
                color: {PALETTE.text_fg};
                border: 1px solid {rgba(PALETTE.accent_fg, 120)};
                border-radius: 9px;
                padding: 8px 16px;
                font-size: 9pt;
            }}
            """
        )

    def show_message(self, text: str, msec: int = 2200) -> None:
        self.setText(text)
        self.adjustSize()
        self._reposition()
        self.show()
        self.raise_()
        self._timer.start(msec)

    def _reposition(self) -> None:
        parent = self.parentWidget()
        if parent is None:
            return
        x = parent.width() - self.width() - 24
        y = parent.height() - self.height() - 24
        self.move(max(12, x), max(12, y))

    def resizeEvent(self, event) -> None:  # noqa: ANN001 - Qt override
        super().resizeEvent(event)
        self._reposition()


__all__ = [
    "IconRail",
    "NavEntry",
    "SegmentedControl",
    "StatusPill",
    "Toast",
    "TopBar",
]

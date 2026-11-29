"""Painted building blocks for the Qt dashboard spike."""

from __future__ import annotations

import math

from PySide6.QtCore import (
    QEasingCurve,
    QElapsedTimer,
    QPointF,
    QRectF,
    QSize,
    Qt,
    QTimer,
    Signal,
)
from PySide6.QtGui import (
    QBrush,
    QColor,
    QFont,
    QImage,
    QLinearGradient,
    QPainter,
    QPainterPath,
    QPen,
    QPixmap,
    QPolygonF,
    QRadialGradient,
)
from PySide6.QtWidgets import (
    QComboBox,
    QFrame,
    QGraphicsBlurEffect,
    QGraphicsDropShadowEffect,
    QGraphicsPixmapItem,
    QGraphicsScene,
    QHBoxLayout,
    QLabel,
    QProgressBar,
    QSizePolicy,
    QVBoxLayout,
    QWidget,
)

from stratum_desktop.ships import ShipProfile

from .theme import BODY, DISPLAY, PALETTE, qcolor, rgba

#: Honest empty state for a tile that has no calculated value yet.
NO_DATA = "нет данных"


class Backdrop(QWidget):
    """Opaque window backdrop with the indigo and warm corner glows."""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("Backdrop")

    def paintEvent(self, event) -> None:  # noqa: ANN001 - Qt override
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing, True)
        rect = QRectF(self.rect())
        painter.fillRect(rect, qcolor(PALETTE.window_bg))

        reach = max(rect.width(), rect.height()) * 0.95
        cool = QRadialGradient(QPointF(rect.left(), rect.top()), reach)
        cool.setColorAt(0.0, qcolor(PALETTE.gradient_corner_bg, 205))
        cool.setColorAt(0.45, qcolor(PALETTE.gradient_corner_bg, 55))
        cool.setColorAt(1.0, QColor(0, 0, 0, 0))
        painter.fillRect(rect, cool)

        warm = QRadialGradient(
            QPointF(rect.right(), rect.bottom()), reach * 0.85
        )
        warm.setColorAt(0.0, qcolor(PALETTE.gradient_warm_bg, 165))
        warm.setColorAt(0.55, qcolor(PALETTE.gradient_warm_bg, 38))
        warm.setColorAt(1.0, QColor(0, 0, 0, 0))
        painter.fillRect(rect, warm)

        veil = QLinearGradient(0.0, rect.top(), 0.0, rect.bottom())
        veil.setColorAt(0.0, QColor(0, 0, 0, 0))
        veil.setColorAt(1.0, QColor(0, 0, 0, 48))
        painter.fillRect(rect, veil)
        painter.end()


class Divider(QFrame):
    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("Divider")
        self.setFixedHeight(1)
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)


class Badge(QLabel):
    """Small pill label; ``tone`` is ``accent``, ``ok`` or ``muted``."""

    def __init__(
        self,
        text: str,
        tone: str = "accent",
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(text, parent)
        tones = {
            "accent": (PALETTE.accent_fg, 34),
            "ok": (PALETTE.status_ok_fg, 34),
            "warn": (PALETTE.status_off_fg, 34),
            "muted": (PALETTE.muted_fg, 26),
        }
        colour, alpha = tones.get(tone, tones["accent"])
        self.setStyleSheet(
            f"""
            QLabel {{
                color: {colour};
                background: {rgba(colour, alpha)};
                border: 1px solid {rgba(colour, 90)};
                border-radius: 7px;
                padding: 2px 8px;
                font-family: "{DISPLAY}";
                font-size: 7.5pt;
                font-weight: 700;
                letter-spacing: 0.4px;
            }}
            """
        )
        self.setSizePolicy(QSizePolicy.Maximum, QSizePolicy.Fixed)


class GlassCard(QFrame):
    """Rounded translucent panel with a soft drop shadow."""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setAttribute(Qt.WA_TranslucentBackground, True)
        self.body = QVBoxLayout(self)
        self.body.setContentsMargins(16, 15, 16, 15)
        self.body.setSpacing(10)
        shadow = QGraphicsDropShadowEffect(self)
        shadow.setBlurRadius(28)
        shadow.setOffset(0, 10)
        shadow.setColor(QColor(0, 0, 0, 130))
        self.setGraphicsEffect(shadow)

    def add_header(
        self,
        title: str,
        *,
        badge: Badge | None = None,
        right: QWidget | None = None,
    ) -> QHBoxLayout:
        header = CardHeader(title, badge=badge, right=right)
        self.body.addWidget(header)
        self.body.addWidget(Divider())
        return header.layout()  # type: ignore[return-value]

    def paintEvent(self, event) -> None:  # noqa: ANN001 - Qt override
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing, True)
        rect = QRectF(self.rect()).adjusted(1.0, 1.0, -1.0, -1.0)
        path = QPainterPath()
        path.addRoundedRect(rect, 16.0, 16.0)

        fill = QLinearGradient(rect.topLeft(), rect.bottomRight())
        fill.setColorAt(0.0, qcolor(PALETTE.panel_start_bg, 170))
        fill.setColorAt(1.0, qcolor(PALETTE.panel_end_bg, 198))
        painter.fillPath(path, QBrush(fill))
        self.paint_ambient(painter, path)

        edge = QLinearGradient(rect.topLeft(), rect.bottomRight())
        edge.setColorAt(0.0, qcolor(PALETTE.field_border_fg, 150))
        edge.setColorAt(0.45, qcolor(PALETTE.border_fg, 210))
        edge.setColorAt(1.0, qcolor(PALETTE.border_fg, 120))
        painter.setPen(QPen(QBrush(edge), 1.0))
        painter.drawPath(path)

        painter.setPen(QPen(QColor(255, 255, 255, 18), 1.0))
        painter.drawLine(
            QPointF(rect.left() + 18, rect.top() + 1.5),
            QPointF(rect.right() - 18, rect.top() + 1.5),
        )
        painter.end()

    def paint_ambient(self, painter: QPainter, path: QPainterPath) -> None:
        """Paint a background light layer above the glass fill, below children."""


class CardHeader(QWidget):
    def __init__(
        self,
        title: str,
        *,
        badge: Badge | None = None,
        right: QWidget | None = None,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        row = QHBoxLayout(self)
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(8)
        self.title = QLabel(title.upper())
        self.title.setObjectName("CardTitle")
        row.addWidget(self.title)
        if badge is not None:
            row.addWidget(badge)
        row.addStretch(1)
        if right is not None:
            row.addWidget(right)


class StatTile(QWidget):
    """A caption plus a large value, used by the ship card."""

    def __init__(self, caption: str, value: str, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        column = QVBoxLayout(self)
        column.setContentsMargins(0, 0, 0, 0)
        column.setSpacing(1)
        self.caption = QLabel(caption.upper())
        self.caption.setObjectName("Caption")
        self.value = QLabel(value)
        self.value.setObjectName("Value")
        column.addWidget(self.caption)
        column.addWidget(self.value)
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Maximum)

    def set_value(self, text: str) -> None:
        self.value.setText(text)

    def set_caption(self, text: str) -> None:
        """Relabel the tile: one tile can mean "rings" or "surface" by mode."""
        self.caption.setText(text.upper())



def _ring_stops() -> tuple[tuple[float, str], ...]:
    return (
        (0.00, "#22d3ee"),
        (0.16, "#38bdf8"),
        (0.38, PALETTE.progress_start_fg),
        (0.60, "#6366f1"),
        (0.78, PALETTE.progress_end_fg),
        (0.92, "#a855f7"),
        (1.00, "#22d3ee"),
    )


class RingGauge(QWidget):
    """Route-completion ring with a smooth cyan-to-violet sweep."""

    display_changed = Signal(float)

    DURATION_MS = 560
    STROKE = 8.0
    PAD = 10.0
    GLOW_MARGIN = 36.0
    GLOW_BLUR = 16.0

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._target = 0
        self._display = 0.0
        self._from = 0.0
        self._clock = QElapsedTimer()
        self._easing = QEasingCurve(QEasingCurve.Type.OutCubic)
        self._timer = QTimer(self)
        self._timer.setInterval(16)
        self._timer.timeout.connect(self._advance)
        self._glow_cache: tuple[tuple[int, float], QImage] | None = None
        self.setFixedSize(122, 122)
        self.setSizePolicy(QSizePolicy.Fixed, QSizePolicy.Fixed)

    def value(self) -> int:
        return self._target

    def display_value(self) -> float:
        return self._display

    def arc_rect(self) -> QRectF:
        side = min(self.width(), self.height())
        pad = self.PAD
        return QRectF(
            (self.width() - side) / 2 + pad,
            (self.height() - side) / 2 + pad,
            side - pad * 2,
            side - pad * 2,
        )

    def glow_layer(self) -> QImage | None:
        """Return a blurred arc image to be painted on the card background."""
        if self._display <= 0.15:
            return None
        key = (self.width(), round(self._display, 2))
        if self._glow_cache is not None and self._glow_cache[0] == key:
            return self._glow_cache[1]

        arc = self.arc_rect()
        side = int(math.ceil(arc.width() + self.GLOW_MARGIN * 2))
        image = QImage(side, side, QImage.Format_ARGB32_Premultiplied)
        image.fill(Qt.transparent)
        painter = QPainter(image)
        painter.setRenderHint(QPainter.Antialiasing, True)
        radius = arc.width() / 2.0
        source = QRectF(
            side / 2.0 - radius,
            side / 2.0 - radius,
            radius * 2.0,
            radius * 2.0,
        )
        span = 3.6 * self._display
        segments = max(48, int(span / 2.0))
        step = span / segments
        for index in range(segments):
            colour = _ring_colour(((index + 0.5) * step) / 360.0)
            painter.setPen(
                QPen(
                    colour,
                    self.STROKE * 1.5,
                    Qt.SolidLine,
                    Qt.RoundCap,
                )
            )
            angle = 90.0 - (index + 0.5) * step
            painter.drawArc(
                source,
                int(angle * 16),
                int(-(step + 0.5) * 16),
            )
        painter.end()

        blurred = _blur_image(image, self.GLOW_BLUR)
        self._glow_cache = (key, blurred)
        return blurred

    def glow_rect(self) -> QRectF:
        side = math.ceil(self.arc_rect().width() + self.GLOW_MARGIN * 2)
        centre = self.arc_rect().center()
        return QRectF(
            centre.x() - side / 2.0,
            centre.y() - side / 2.0,
            side,
            side,
        )

    def set_value(self, value: int) -> None:
        value = max(0, min(100, int(value)))
        if value == self._target:
            return
        self._from = self._display
        self._target = value
        self._clock.restart()
        self._timer.start()
        self.update()

    def _advance(self) -> None:
        progress = self._clock.elapsed() / self.DURATION_MS
        if progress >= 1.0:
            self._display = float(self._target)
            self._timer.stop()
        else:
            eased = self._easing.valueForProgress(progress)
            self._display = self._from + (self._target - self._from) * eased
        self.update()
        self.display_changed.emit(self._display)

    def paintEvent(self, event) -> None:  # noqa: ANN001 - Qt override
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing, True)
        rect = self.arc_rect()

        painter.setPen(
            QPen(
                qcolor(PALETTE.progress_track_bg, 235),
                self.STROKE,
                Qt.SolidLine,
                Qt.RoundCap,
            )
        )
        painter.drawEllipse(rect)

        if self._display > 0.15:
            span = 3.6 * self._display
            segments = max(36, int(span / 2.0))
            step = span / segments
            for index in range(segments):
                colour = _ring_colour(((index + 0.5) * step) / 360.0)
                painter.setPen(
                    QPen(colour, self.STROKE, Qt.SolidLine, Qt.RoundCap)
                )
                angle = 90.0 - (index + 0.5) * step
                painter.drawArc(
                    rect,
                    int(angle * 16),
                    int(-(step + 0.45) * 16),
                )

        painter.setPen(qcolor(PALETTE.text_fg))
        font = QFont(DISPLAY, 21 if self._target else 24)
        font.setBold(True)
        painter.setFont(font)
        painter.drawText(rect, Qt.AlignCenter, f"{self._target}%")

        if self._target:
            painter.setPen(qcolor(PALETTE.muted_fg))
            small = QFont(DISPLAY, 7)
            small.setBold(True)
            small.setLetterSpacing(QFont.AbsoluteSpacing, 1.3)
            painter.setFont(small)
            painter.drawText(
                QRectF(rect.left(), rect.center().y() + 20, rect.width(), 16),
                Qt.AlignHCenter | Qt.AlignTop,
                "ГОТОВО" if self._target >= 100 else "В ПУТИ",
            )
        painter.end()


def _lerp_colour(first: str, second: str, t: float) -> QColor:
    a = QColor(first)
    b = QColor(second)
    t = max(0.0, min(1.0, t))
    return QColor(
        int(a.red() + (b.red() - a.red()) * t),
        int(a.green() + (b.green() - a.green()) * t),
        int(a.blue() + (b.blue() - a.blue()) * t),
    )


def _ring_colour(position: float) -> QColor:
    position = max(0.0, min(1.0, position))
    stops = _ring_stops()
    for (start, first), (end, second) in zip(stops, stops[1:]):
        if position <= end:
            span = end - start
            t = (position - start) / span if span else 0.0
            return _lerp_colour(first, second, t)
    return QColor(stops[-1][1])


def _blur_image(image: QImage, radius: float) -> QImage:
    """Blur an ARGB image through Qt's software blur effect."""
    scene = QGraphicsScene()
    scene.setSceneRect(QRectF(image.rect()))
    item = QGraphicsPixmapItem(QPixmap.fromImage(image))
    effect = QGraphicsBlurEffect()
    effect.setBlurRadius(radius)
    effect.setBlurHints(QGraphicsBlurEffect.QualityHint)
    item.setGraphicsEffect(effect)
    scene.addItem(item)

    result = QImage(image.size(), QImage.Format_ARGB32_Premultiplied)
    result.fill(Qt.transparent)
    painter = QPainter(result)
    painter.setRenderHint(QPainter.Antialiasing, True)
    scene.render(painter, QRectF(result.rect()), scene.sceneRect())
    painter.end()
    return result


class ShipEmblem(QWidget):
    """Hex badge with the hand-drawn hull geometry from ``ships.py``."""

    def __init__(self, profile: ShipProfile, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._profile = profile
        self.setFixedSize(68, 68)
        self.setSizePolicy(QSizePolicy.Fixed, QSizePolicy.Fixed)

    def set_profile(self, profile: ShipProfile) -> None:
        self._profile = profile
        self.update()

    def paintEvent(self, event) -> None:  # noqa: ANN001 - Qt override
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing, True)
        side = min(self.width(), self.height())
        centre = QPointF(self.width() / 2, self.height() / 2)
        radius = side / 2 - 2

        hexagon = QPolygonF(
            [
                QPointF(
                    centre.x() + radius * math.cos(math.radians(-90 + 60 * i)),
                    centre.y() + radius * math.sin(math.radians(-90 + 60 * i)),
                )
                for i in range(6)
            ]
        )
        fill = QLinearGradient(
            QPointF(0, 0), QPointF(self.width(), self.height())
        )
        fill.setColorAt(0.0, qcolor(PALETTE.panel_start_bg, 255))
        fill.setColorAt(1.0, qcolor(PALETTE.entry_bg, 255))
        painter.setBrush(QBrush(fill))
        painter.setPen(QPen(qcolor(PALETTE.field_border_fg, 150), 1.2))
        painter.drawPolygon(hexagon)

        painter.setBrush(Qt.NoBrush)
        painter.setPen(QPen(qcolor(PALETTE.accent_fg, 55), 1.0))
        painter.drawEllipse(centre, radius * 0.77, radius * 0.77)
        painter.drawEllipse(centre, radius * 0.62, radius * 0.62)

        scale = radius * 0.68
        hull = QPolygonF(
            [
                QPointF(centre.x() + x * scale, centre.y() + y * scale)
                for x, y in self._profile.hull
            ]
        )
        painter.setBrush(qcolor(PALETTE.accent_fg, 18))
        painter.setPen(QPen(qcolor(PALETTE.accent_fg, 220), 1.5))
        painter.drawPolygon(hull)
        painter.setPen(QPen(qcolor(PALETTE.muted_fg, 150), 1.0))
        for line in self._profile.details:
            points = [
                QPointF(centre.x() + x * scale, centre.y() + y * scale)
                for x, y in line
            ]
            for first, second in zip(points, points[1:]):
                painter.drawLine(first, second)
        painter.end()


class SelectField(QComboBox):
    """A combo box with a painted chevron and dashboard spacing."""

    changed = Signal(int)

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setCursor(Qt.PointingHandCursor)
        self.setMinimumHeight(32)
        self._chevron = QLabel("▾", self)
        self._chevron.setStyleSheet(
            f"color: {PALETTE.muted_fg}; font-size: 10pt; background: transparent;"
        )
        self._chevron.setAttribute(Qt.WA_TransparentForMouseEvents, True)
        self.currentIndexChanged.connect(self.changed)

    def resizeEvent(self, event) -> None:  # noqa: ANN001 - Qt override
        super().resizeEvent(event)
        self._chevron.adjustSize()
        self._chevron.move(
            self.width() - self._chevron.width() - 9,
            (self.height() - self._chevron.height()) // 2,
        )
        self._chevron.raise_()


class ThinProgress(QWidget):
    """The four-pixel calculation line; hidden when no work is running."""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        column = QVBoxLayout(self)
        column.setContentsMargins(0, 0, 0, 0)
        column.setSpacing(3)
        self.caption = QLabel("")
        self.caption.setObjectName("Muted")
        self.caption.setStyleSheet(f"font-size: 8pt; color: {PALETTE.muted_fg};")
        self.bar = QProgressBar()
        self.bar.setTextVisible(False)
        self.bar.setRange(0, 100)
        self.bar.setFixedHeight(4)
        column.addWidget(self.caption)
        column.addWidget(self.bar)
        self.setVisible(False)

    def start(self, text: str = "Расчёт маршрута…") -> None:
        self.caption.setText(text)
        self.bar.setValue(0)
        self.setVisible(True)

    def set_progress(self, value: int, text: str | None = None) -> None:
        self.bar.setValue(max(0, min(100, int(value))))
        if text is not None:
            self.caption.setText(text)

    def stop(self) -> None:
        self.setVisible(False)
        self.bar.setValue(0)


__all__ = [
    "Backdrop",
    "Badge",
    "CardHeader",
    "Divider",
    "GlassCard",
    "NO_DATA",
    "RingGauge",
    "SelectField",
    "ShipEmblem",
    "StatTile",
    "ThinProgress",
]

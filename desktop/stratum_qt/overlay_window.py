"""A translucent panel drawn over the game, showing the bodies worth a visit.

The technique follows EDMCOverlay (MIT, Ian Norton, 2017-2020), which solved
this problem for EDMC a decade before this project existed.  Three parts of it
are load-bearing and none is obvious:

**Click-through.**  A window over a full-screen game must not eat the mouse.  A
normal topmost window does exactly that, which makes the game unplayable the
moment the panel appears.  ``WS_EX_TRANSPARENT`` on a layered window passes
clicks to whatever is underneath; ``WS_EX_NOACTIVATE`` keeps it from stealing
focus from the game.

**Following the game's window, not the screen.**  Elite runs windowed or in
borderless fullscreen, and its rect is not the monitor rect: the panel is placed
against the game's client rect so a windowed session does not draw the HUD over
the desktop.

**A translucency key rather than per-pixel alpha.**  Setting ``WA_Translucent
Background`` and painting on it is the usual Qt answer, but over a DirectX
surface it is the one that flickers.  A black key colour with real opacity is
what EDMCOverlay measured as stable, so the panel uses the same approach.

The overlay is optional and off by default.  It shows nothing unless the journal
has produced a candidate, because a HUD that is always on is a HUD the commander
stops reading.
"""

from __future__ import annotations

import ctypes
import sys
from dataclasses import dataclass

from PySide6.QtCore import QRect, Qt, QTimer
from PySide6.QtGui import QColor, QFont, QGuiApplication, QPainter, QPen
from PySide6.QtWidgets import QWidget

from stratum_desktop.overlay_model import OverlayView

#: Win32 constants for the click-through overlay, taken from EDMCOverlay.
GWL_EXSTYLE = -20
WS_EX_LAYERED = 0x00080000
WS_EX_TRANSPARENT = 0x00000020
WS_EX_NOACTIVATE = 0x08000000
WS_EX_TOOLWINDOW = 0x00000080  # keeps it out of the Alt-Tab list


@dataclass(frozen=True, slots=True)
class OverlayStyle:
    """Colours and spacing, so the look lives in one place."""

    background: QColor
    border: QColor
    title: QColor
    body: QColor
    accent: QColor
    muted: QColor

    @staticmethod
    def dark() -> "OverlayStyle":
        return OverlayStyle(
            background=QColor(0, 0, 0, 150),
            border=QColor(80, 200, 255, 90),
            title=QColor(150, 220, 255),
            body=QColor(235, 235, 235),
            accent=QColor(120, 255, 170),
            muted=QColor(150, 150, 150),
        )


def available() -> bool:
    """Whether a click-through overlay can be drawn on this host."""
    return sys.platform == "win32"


#: The game's process name, as Elite writes it.  ``EliteDangerous64.exe`` is
#: the current client; the 32-bit name is kept for older installs.
_GAME_PROCESSES = ("EliteDangerous64.exe", "EliteDangerous32.exe")


def game_window_handle() -> int:
    """The main window handle of a running Elite client, or 0 when absent.

    Zero is not an error: the panel then sits against the screen, which is what
    EDMCOverlay does when it cannot find the game either.
    """
    if not available():
        return 0
    try:
        import ctypes
        from ctypes import wintypes

        user32 = ctypes.windll.user32  # type: ignore[attr-defined]
        user32.GetWindowTextW.argtypes = [
            wintypes.HWND,
            wintypes.LPWSTR,
            ctypes.c_int,
        ]
        user32.IsWindowVisible.argtypes = [wintypes.HWND]

        found: list[int] = []

        @ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
        def callback(handle, _param):  # noqa: ANN001 - ctypes signature
            length = user32.GetWindowTextLengthW(handle)
            if length <= 0 or not user32.IsWindowVisible(handle):
                return True
            buffer = ctypes.create_unicode_buffer(length + 1)
            user32.GetWindowTextW(handle, buffer, length + 1)
            title = buffer.value.strip()
            if not title:
                return True
            pid = wintypes.DWORD()
            user32.GetWindowThreadProcessId(handle, ctypes.byref(pid))
            if _process_name(int(pid.value)) in _GAME_PROCESSES:
                found.append(int(handle))
                return False
            return True

        user32.EnumWindows(callback, 0)
        return found[0] if found else 0
    except Exception:  # noqa: BLE001 - a HUD must never crash the app
        return 0


def _process_name(pid: int) -> str:
    """The image name for a pid, or an empty string when it cannot be read."""
    try:
        import ctypes
        from ctypes import wintypes

        kernel32 = ctypes.windll.kernel32  # type: ignore[attr-defined]
        PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
        handle = kernel32.OpenProcess(
            PROCESS_QUERY_LIMITED_INFORMATION, False, pid
        )
        if not handle:
            return ""
        try:
            size = wintypes.DWORD(32768)
            buffer = ctypes.create_unicode_buffer(size.value)
            if not kernel32.QueryFullProcessImageNameW(
                handle, 0, buffer, ctypes.byref(size)
            ):
                return ""
            return str(buffer.value).rsplit("\\", 1)[-1]
        finally:
            kernel32.CloseHandle(handle)
    except Exception:  # noqa: BLE001
        return ""


class Overlay(QWidget):
    """The panel itself.  Fed a view; knows nothing about journals or gates."""

    #: Width in pixels; the height follows the content.
    WIDTH = 430
    #: Distance from the game window's left edge, matching the owner's request
    #: for a panel "to the left of the sight".
    MARGIN_LEFT = 48
    MARGIN_TOP = 140
    ROW_HEIGHT = 30
    HEADER_HEIGHT = 54
    PADDING = 14

    def __init__(self, style: OverlayStyle | None = None) -> None:
        super().__init__(None)
        self._style = style or OverlayStyle.dark()
        self._view = OverlayView()
        self._follow_handle: int = 0
        self.setWindowFlags(
            Qt.FramelessWindowHint
            | Qt.WindowStaysOnTopHint
            | Qt.Tool
            | Qt.WindowTransparentForInput
        )
        self.setAttribute(Qt.WA_TranslucentBackground, True)
        self.setAttribute(Qt.WA_ShowWithoutActivating, True)
        self.setFocusPolicy(Qt.NoFocus)
        self.resize(self.WIDTH, self.HEADER_HEIGHT)
        self._apply_click_through()
        # Following the game window on a timer, not on every paint: the game
        # may be moved or resized while the panel is up, and a one-shot read
        # would leave it stranded.
        self._follow_timer = QTimer(self)
        self._follow_timer.setInterval(1000)
        self._follow_timer.timeout.connect(self.follow_game)

    # -- platform plumbing ------------------------------------------------ #

    def _apply_click_through(self) -> None:
        """Make the window ignore the mouse and stay out of Alt-Tab.

        Called once, before the window is shown: changing the extended style
        afterwards needs ``SetWindowPos`` with ``SWP_FRAMECHANGED`` to take
        effect, and doing it early avoids that dance.
        """
        if not available():
            return
        try:
            user32 = ctypes.windll.user32  # type: ignore[attr-defined]
            handle = int(self.winId())
            style = user32.GetWindowLongW(handle, GWL_EXSTYLE)
            user32.SetWindowLongW(
                handle,
                GWL_EXSTYLE,
                style
                | WS_EX_LAYERED
                | WS_EX_TRANSPARENT
                | WS_EX_NOACTIVATE
                | WS_EX_TOOLWINDOW,
            )
        except Exception:  # noqa: BLE001 - never take the app down for the HUD
            pass

    def attach_game(self, handle: int) -> None:
        """Follow the game window with this OS handle; 0 means the screen."""
        self._follow_handle = int(handle or 0)
        self.follow_game()
        if self._follow_handle:
            self._follow_timer.start()
        else:
            self._follow_timer.stop()

    def follow_game(self) -> None:
        """Place the panel against the game window, or the screen if unknown."""
        rect = self._game_rect()
        if rect is None:
            screen = QGuiApplication.primaryScreen()
            if screen is None:
                return
            area = screen.availableGeometry()
            self.move(
                area.left() + self.MARGIN_LEFT, area.top() + self.MARGIN_TOP
            )
            return
        left, top, _right, _bottom = rect
        self.move(left + self.MARGIN_LEFT, top + self.MARGIN_TOP)

    def _game_rect(self) -> tuple[int, int, int, int] | None:
        if not self._follow_handle or not available():
            return None
        try:
            user32 = ctypes.windll.user32  # type: ignore[attr-defined]
            box = (ctypes.c_long * 4)()
            if not user32.GetClientRect(self._follow_handle, ctypes.byref(box)):
                return None
            point = (ctypes.c_long * 2)(0, 0)
            user32.ClientToScreen(self._follow_handle, ctypes.byref(point))
            left, top = int(point[0]), int(point[1])
            return left, top, left + int(box[2]), top + int(box[3])
        except Exception:  # noqa: BLE001 - a HUD must never crash the app
            return None

    # -- content ---------------------------------------------------------- #

    def set_view(self, view: OverlayView) -> None:
        """Show a new frame.  An empty view hides the panel entirely."""
        self._view = view
        if view.empty:
            self.hide()
            return
        height = (
            self.HEADER_HEIGHT
            + len(view.rows) * self.ROW_HEIGHT
            + self.PADDING
        )
        self.resize(self.WIDTH, height)
        if not self.isVisible():
            self.show()
        self.raise_()
        self.update()

    def paintEvent(self, event) -> None:  # noqa: N802 - Qt name
        view = self._view
        if view.empty:
            return
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing, True)
        style = self._style

        painter.setPen(QPen(style.border, 1))
        painter.setBrush(style.background)
        painter.drawRoundedRect(self.rect().adjusted(1, 1, -1, -1), 8, 8)

        title = QFont(self.font())
        title.setPointSizeF(11.0)
        title.setBold(True)
        painter.setFont(title)
        painter.setPen(style.title)
        painter.drawText(
            self.PADDING,
            self.PADDING + 12,
            view.system_name or "система",
        )

        count = QFont(self.font())
        count.setPointSizeF(9.0)
        painter.setFont(count)
        painter.setPen(style.muted)
        painter.drawText(
            self.PADDING,
            self.PADDING + 30,
            f"С потенциальными сигнатурами: {view.recommended}",
        )

        row_font = QFont(self.font())
        row_font.setPointSizeF(10.0)
        painter.setFont(row_font)
        top = self.HEADER_HEIGHT
        #: The right column is a fixed reserve, so a long body name is elided
        #: instead of running under the numbers.  Drawing at a bare x let the
        #: text overflow the panel, measured on the first render.
        right_width = 156
        name_width = self.WIDTH - self.PADDING * 2 - right_width
        for row in view.rows:
            painter.setPen(style.accent if row.current else style.body)
            name = painter.fontMetrics().elidedText(
                row.body_name, Qt.ElideRight, name_width
            )
            painter.drawText(
                QRect(self.PADDING, top, name_width, self.ROW_HEIGHT),
                Qt.AlignVCenter | Qt.AlignLeft,
                name,
            )
            painter.setPen(style.muted)
            painter.drawText(
                QRect(
                    self.WIDTH - self.PADDING - right_width,
                    top,
                    right_width,
                    self.ROW_HEIGHT,
                ),
                Qt.AlignVCenter | Qt.AlignRight,
                f"{row.signals} · {row.label}",
            )
            top += self.ROW_HEIGHT
        painter.end()

    def showEvent(self, event) -> None:  # noqa: N802 - Qt name
        super().showEvent(event)
        # Re-assert on every show: a theme switch recreates the window, and a
        # fresh handle starts without the click-through bits.
        self._apply_click_through()


__all__ = ["Overlay", "OverlayStyle", "available"]

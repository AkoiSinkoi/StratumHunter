"""Paint the native Windows title bar with the dashboard palette.

A Tk window keeps its OS chrome: the minimise/maximise/close buttons, snap,
resize borders and the accessibility behaviour that comes with them.  A custom
frameless title bar would throw all of that away, so instead the window asks
DWM to tint its existing frame.  On Windows 11 the caption, text and border
colours are set directly; on Windows 10 the immersive-dark flag is the only
supported attribute and is applied as a fallback.  Every call is best-effort:
an older build, a non-Windows host or a Tk window that is not mapped yet must
never stop the application from opening.
"""

from __future__ import annotations

import ctypes
import sys
from typing import Any

from .theme import Theme

#: DWM attributes, from ``dwmapi.h``.  Windows 10 understands 19 and 20 for
#: the dark title bar; Windows 11 adds the colour attributes.
_DWMWA_USE_IMMERSIVE_DARK_MODE_OLD = 19
_DWMWA_USE_IMMERSIVE_DARK_MODE = 20
_DWMWA_BORDER_COLOR = 34
_DWMWA_CAPTION_COLOR = 35
_DWMWA_TEXT_COLOR = 36

_SWP_NOSIZE = 0x0001
_SWP_NOMOVE = 0x0002
_SWP_NOZORDER = 0x0004
_SWP_NOACTIVATE = 0x0010
_SWP_FRAMECHANGED = 0x0020

#: Whole-window opacity, 0.0 (invisible) to 1.0 (opaque).  The dashboard
#: keeps its colours but lets a little of the desktop through: enough to read
#: as a glass board, not enough to soften the text.  Dialogs sit slightly
#: more opaque than the board, and the transient menus stay almost solid so a
#: list of names is never read through a moving page behind it.
WINDOW_ALPHA = 0.93
DIALOG_ALPHA = 0.95
POPUP_ALPHA = 0.97


def _colourref(value: str) -> int:
    """Convert ``#rrggbb`` to the BGR integer DWM expects."""
    text = value.strip().lstrip("#")
    if len(text) != 6:
        raise ValueError(f"Ожидался цвет #rrggbb, получено {value!r}")
    red = int(text[0:2], 16)
    green = int(text[2:4], 16)
    blue = int(text[4:6], 16)
    return red | (green << 8) | (blue << 16)


def _frame_handle(root: Any) -> int:
    """Return the top-level Win32 handle behind a Tk window, or 0."""
    try:
        frame = root.wm_frame()
    except Exception:
        return 0
    if not frame:
        return 0
    try:
        return int(frame, 0)
    except (TypeError, ValueError):
        return 0


def _set_attribute(
    dwmapi: Any, handle: int, attribute: int, value: int
) -> bool:
    argument = ctypes.c_int(value)
    try:
        result = dwmapi.DwmSetWindowAttribute(
            ctypes.c_void_p(handle),
            ctypes.c_uint(attribute),
            ctypes.byref(argument),
            ctypes.sizeof(argument),
        )
    except Exception:
        return False
    return int(result) == 0


def apply_window_alpha(window: Any, alpha: float) -> None:
    """Make a Tk toplevel partly see-through; no-op when unsupported.

    Tk maps ``-alpha`` to the platform's layered-window opacity: Windows
    honours it directly, and X11 needs a compositing manager.  A host without
    either must still open the window, so every failure is swallowed.  The
    value is clamped here rather than handed to Tk, because ``-alpha``
    rejects anything outside 0.0--1.0 with a ``TclError``.
    """
    try:
        value = min(1.0, max(0.0, float(alpha)))
    except (TypeError, ValueError):
        return
    try:
        window.attributes("-alpha", value)
    except Exception:
        pass


def apply_window_chrome(root: Any, theme: Theme) -> None:
    """Tint the native title bar to match ``theme``; no-op off Windows."""
    if sys.platform != "win32":
        return
    handle = _frame_handle(root)
    if not handle:
        return
    try:
        dwmapi = ctypes.windll.dwmapi
        user32 = ctypes.windll.user32
    except AttributeError:
        return

    dark = 1 if theme.name == "dark" else 0
    if not _set_attribute(
        dwmapi, handle, _DWMWA_USE_IMMERSIVE_DARK_MODE, dark
    ):
        _set_attribute(dwmapi, handle, _DWMWA_USE_IMMERSIVE_DARK_MODE_OLD, dark)

    # ``caption`` is the title bar, ``text`` its caption text and ``border``
    # the one-pixel frame around the whole window.  They are ignored by older
    # Windows builds, which then keep the dark/light default from above.
    _set_attribute(dwmapi, handle, _DWMWA_CAPTION_COLOR, _colourref(theme.window_bg))
    _set_attribute(dwmapi, handle, _DWMWA_TEXT_COLOR, _colourref(theme.text_fg))
    _set_attribute(dwmapi, handle, _DWMWA_BORDER_COLOR, _colourref(theme.border_fg))

    # Force DWM to recompose the non-client area after the attribute changes.
    try:
        user32.SetWindowPos(
            ctypes.c_void_p(handle),
            None,
            0,
            0,
            0,
            0,
            _SWP_NOSIZE
            | _SWP_NOMOVE
            | _SWP_NOZORDER
            | _SWP_NOACTIVATE
            | _SWP_FRAMECHANGED,
        )
    except Exception:
        pass


__all__ = [
    "DIALOG_ALPHA",
    "POPUP_ALPHA",
    "WINDOW_ALPHA",
    "apply_window_alpha",
    "apply_window_chrome",
]

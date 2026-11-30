"""The overlay's content and its window plumbing.

Two separate concerns, tested separately: which bodies earn a row (pure
functions, no Qt), and whether the panel actually ignores the mouse (Win32
flags on a real window).
"""

from __future__ import annotations

import sys

import pytest
from PySide6.QtWidgets import QApplication

from stratum_desktop.journal import JournalSnapshot, ScannedBody
from stratum_desktop.overlay_model import overlay_rows, overlay_view


@pytest.fixture(scope="session")
def qt_app():
    """One QApplication for the whole module: a second one crashes Qt."""
    app = QApplication.instance() or QApplication([])
    yield app


def _body(
    name: str,
    *,
    signals: int | None = 2,
    atmosphere: str = "Thin Carbon dioxide",
    gravity: float = 0.3,
    temperature: float = 180.0,
    pressure: float | None = 3039.75,  # 0.03 atm
    subtype: str = "High metal content body",
    system_id64: int = 1,
) -> ScannedBody:
    return ScannedBody(
        system_name="Test",
        system_id64=system_id64,
        body_name=name,
        body_id=abs(hash(name)) % 100000,
        subtype=subtype,
        atmosphere=atmosphere,
        gravity=gravity,
        temperature=temperature,
        pressure=pressure,
        is_landable=True,
        biological_signals=signals,
    )


def _snapshot(*bodies: ScannedBody, current: str = "", system_id64: int = 1):
    return JournalSnapshot(
        system="Test",
        system_id64=system_id64,
        body_name=current,
        scanned_bodies=tuple(bodies),
    )


# --------------------------------------------------------------------------- #
# Which bodies earn a row
# --------------------------------------------------------------------------- #


def test_a_two_signal_body_earns_a_row() -> None:
    rows = overlay_rows(_snapshot(_body("Test 1 a", signals=2)))

    assert len(rows) == 1
    assert rows[0].body_name == "Test 1 a"
    assert rows[0].signals == 2


def test_an_unread_fss_does_not_earn_a_row() -> None:
    # ``None`` is "not reported", not zero: no FSS means no claim on the HUD.
    rows = overlay_rows(_snapshot(_body("Test 1 a", signals=None)))

    assert rows == ()


def test_a_zero_signal_body_does_not_earn_a_row() -> None:
    rows = overlay_rows(_snapshot(_body("Test 1 a", signals=0)))

    assert rows == ()


def test_a_non_candidate_atmosphere_does_not_earn_a_row() -> None:
    rows = overlay_rows(
        _snapshot(_body("Test 1 a", atmosphere="No atmosphere"))
    )

    assert rows == ()


def test_rows_are_sorted_by_signal_count() -> None:
    # Counts 2, 5 and 6 all earn a row; 3 and 4 are the honest "50/50" case
    # (``uncertain``) and deliberately do not, so they are not used here.
    rows = overlay_rows(
        _snapshot(
            _body("Test 1 a", signals=2),
            _body("Test 1 b", signals=6),
            _body("Test 1 c", signals=5),
        )
    )

    assert [row.signals for row in rows] == [6, 5, 2]


def test_an_uncertain_signal_count_is_not_shown() -> None:
    # Three signals is ``uncertain``: a HUD row would read as "go here" for a
    # coin flip, which is exactly what the advice layer refuses to say.
    rows = overlay_rows(_snapshot(_body("Test 1 a", signals=3)))

    assert rows == ()


def test_the_body_the_commander_is_at_is_marked() -> None:
    rows = overlay_rows(
        _snapshot(_body("Test 1 a"), _body("Test 1 b"), current="Test 1 b")
    )

    marked = [row for row in rows if row.current]
    assert len(marked) == 1
    assert marked[0].body_name == "Test 1 b"


def test_bodies_from_another_system_are_ignored() -> None:
    # A stale scan from the previous system must not sit on this system's HUD.
    rows = overlay_rows(
        _snapshot(_body("Other 1 a", system_id64=99), system_id64=1)
    )

    assert rows == ()


def test_the_limit_is_respected() -> None:
    bodies = tuple(_body(f"Test 1 {index}") for index in range(12))

    rows = overlay_rows(_snapshot(*bodies), limit=3)

    assert len(rows) == 3


def test_a_duplicate_body_is_listed_once() -> None:
    rows = overlay_rows(_snapshot(_body("Test 1 a"), _body("TEST 1 A")))

    assert len(rows) == 1


# --------------------------------------------------------------------------- #
# The panel state, including why it is empty
# --------------------------------------------------------------------------- #


def test_an_empty_list_explains_itself() -> None:
    view = overlay_view(_snapshot())

    assert view.empty
    assert "FSS" in view.note


def test_a_missing_journal_says_so() -> None:
    view = overlay_view(None)

    assert view.empty
    assert "журнал" in view.note.casefold()


def test_a_non_empty_view_counts_its_rows() -> None:
    view = overlay_view(_snapshot(_body("Test 1 a"), _body("Test 1 b")))

    assert not view.empty
    assert view.recommended == 2
    assert view.system_name == "Test"


# --------------------------------------------------------------------------- #
# Window plumbing
# --------------------------------------------------------------------------- #


def test_the_overlay_is_windows_only() -> None:
    from stratum_qt.overlay_window import available

    assert available() == (sys.platform == "win32")


@pytest.mark.skipif(sys.platform != "win32", reason="Win32 flags only")
def test_the_overlay_ignores_the_mouse_and_keeps_focus(
    qt_app: object,
) -> None:
    # The whole point of the panel: over a full-screen game it must not eat
    # clicks or steal focus, or the game becomes unplayable when it appears.
    #
    # The check needs the real Windows platform plugin.  Other test modules set
    # ``QT_QPA_PLATFORM=offscreen`` at import time and that is process-wide, so
    # under offscreen the handle is a stub with no extended style at all --
    # asserting there would report a bug that does not exist.
    import os

    if os.environ.get("QT_QPA_PLATFORM", "").startswith("offscreen"):
        pytest.skip("Win32 extended styles are absent under the offscreen plugin")

    import ctypes

    from stratum_qt.overlay_window import (
        GWL_EXSTYLE,
        Overlay,
        WS_EX_LAYERED,
        WS_EX_NOACTIVATE,
        WS_EX_TOOLWINDOW,
        WS_EX_TRANSPARENT,
    )

    widget = Overlay()
    try:
        handle = int(widget.winId())
        user32 = ctypes.windll.user32  # type: ignore[attr-defined]
        style = user32.GetWindowLongW(handle, GWL_EXSTYLE)

        for flag in (
            WS_EX_TRANSPARENT,
            WS_EX_LAYERED,
            WS_EX_NOACTIVATE,
            WS_EX_TOOLWINDOW,
        ):
            assert style & flag, f"missing extended style 0x{flag:08X}"
    finally:
        widget.close()


@pytest.mark.skipif(sys.platform != "win32", reason="Win32 only")
def test_an_empty_view_hides_the_panel(qt_app: object) -> None:
    from stratum_desktop.overlay_model import OverlayView
    from stratum_qt.overlay_window import Overlay

    widget = Overlay()
    try:
        widget.set_view(OverlayView())
        assert not widget.isVisible()
    finally:
        widget.close()


def test_the_game_handle_is_zero_when_the_game_is_absent() -> None:
    from stratum_qt.overlay_window import game_window_handle

    # Elite is not running in a test environment; zero means "put it on the
    # screen", which is the documented fallback rather than an error.
    assert game_window_handle() == 0

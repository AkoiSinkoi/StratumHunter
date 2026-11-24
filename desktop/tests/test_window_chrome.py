"""The native title bar tint converts colours and stays a no-op elsewhere."""

from __future__ import annotations

import sys

import pytest

from stratum_desktop import window_chrome
from stratum_desktop.theme import get_theme


def test_colours_are_converted_to_the_bgr_integer_dwm_expects() -> None:
    assert window_chrome._colourref("#ff8a4c") == 0x4C8AFF
    assert window_chrome._colourref("05070d") == 0x0D0705


def test_a_short_colour_is_rejected() -> None:
    with pytest.raises(ValueError):
        window_chrome._colourref("#fff")


def test_the_tint_is_skipped_off_windows(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(sys, "platform", "linux")
    window_chrome.apply_window_chrome(object(), get_theme("dark"))


def test_a_window_without_a_frame_is_left_alone(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    class Window:
        def wm_frame(self) -> str:
            return ""

    monkeypatch.setattr(sys, "platform", "win32")
    window_chrome.apply_window_chrome(Window(), get_theme("dark"))


def test_window_alpha_is_set_and_clamped() -> None:
    class Window:
        def __init__(self) -> None:
            self.calls: list[tuple[str, float]] = []

        def attributes(self, name: str, value: float) -> None:
            self.calls.append((name, value))

    window = Window()
    window_chrome.apply_window_alpha(window, 0.93)
    window_chrome.apply_window_alpha(window, 1.7)
    window_chrome.apply_window_alpha(window, -0.2)
    assert window.calls == [("-alpha", 0.93), ("-alpha", 1.0), ("-alpha", 0.0)]


def test_window_alpha_does_not_break_an_unsupported_host() -> None:
    class Bare:
        pass

    class Broken:
        def attributes(self, _name: str, _value: float) -> None:
            raise RuntimeError("no layered windows here")

    window_chrome.apply_window_alpha(Bare(), 0.93)
    window_chrome.apply_window_alpha(Broken(), 0.93)
    window_chrome.apply_window_alpha(Bare(), "nope")  # type: ignore[arg-type]

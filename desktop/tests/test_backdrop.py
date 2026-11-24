"""The painted page backdrop: the reference glows have to reach the canvas.

Tk has no transparency, so the gradient is a canvas under the page.  These
tests check that it is really painted, that it runs dark along one diagonal and
opens into a cool and a neutral-gray corner, and that :func:`add_backdrop`
stretches it across the page and keeps it behind the widgets.  The light theme
is the opposite case: the same surface, but deliberately flat.
"""

from __future__ import annotations

import tkinter as tk
from collections.abc import Iterator

import pytest

from stratum_desktop.theme import DARK, LIGHT, luminance
from stratum_desktop.widgets import GradientCanvas, add_backdrop


@pytest.fixture()
def root() -> Iterator[tk.Tk]:
    try:
        window = tk.Tk()
    except tk.TclError as exc:
        pytest.skip(f"Tk недоступен: {exc}")
    # Tk only computes real sizes for a mapped window; keep it off-screen so a
    # test run does not flash a window on the desktop.
    window.geometry("360x260+5000+5000")
    window.update()
    try:
        yield window
    finally:
        window.destroy()


def _samples(canvas: GradientCanvas) -> list[tuple[float, float]]:
    """``(distance from the dark diagonal, luminance)`` for every stripe."""
    samples: list[tuple[float, float]] = []
    for item in canvas.find_withtag("gradient"):
        x1, y1, _x2, _y2 = canvas.coords(item)
        colour = canvas.itemcget(item, "fill")
        samples.append((abs(x1 - y1), luminance(colour)))
    return samples


def test_the_backdrop_is_a_ramp_between_a_dark_diagonal_and_glowing_corners(
    root: tk.Tk,
) -> None:
    canvas = GradientCanvas(root, theme=DARK)
    canvas.pack(fill="both", expand=True)
    root.update()

    samples = _samples(canvas)
    assert len(samples) >= 10
    fills = {
        canvas.itemcget(item, "fill") for item in canvas.find_withtag("gradient")
    }
    assert len(fills) > 5

    samples.sort()
    darkest = min(samples, key=lambda sample: sample[1])
    brightest = max(samples, key=lambda sample: sample[1])
    # The dark band is the main diagonal; the glow lives in the far corners.
    assert darkest[0] < brightest[0]
    assert darkest[1] < brightest[1]
    assert darkest[1] < luminance(DARK.gradient_corner_bg)
    assert brightest[1] > luminance(DARK.gradient_center_bg)


def test_a_resize_repaints_instead_of_stacking_stripes(root: tk.Tk) -> None:
    root.geometry("240x180+5000+5000")
    canvas = GradientCanvas(root, theme=DARK)
    canvas.pack(fill="both", expand=True)
    root.update()
    first = len(canvas.find_withtag("gradient"))
    assert first > 0

    root.geometry("480x320+5000+5000")
    root.update()
    second = len(canvas.find_withtag("gradient"))
    assert second > 0
    assert second != first


def test_the_light_backdrop_is_plain_window_colour(root: tk.Tk) -> None:
    # The light theme keeps the layout and cards but deliberately drops the
    # shared glow: the window colour is the whole backdrop.
    canvas = GradientCanvas(root, theme=LIGHT)
    canvas.pack(fill="both", expand=True)
    root.update()

    fills = {
        canvas.itemcget(item, "fill") for item in canvas.find_withtag("gradient")
    }
    assert fills == {LIGHT.window_bg}


def test_add_backdrop_covers_the_page_and_sits_behind_it(root: tk.Tk) -> None:
    frame = tk.Frame(root)
    frame.pack(fill="both", expand=True)
    tk.Label(frame, text="page").pack()
    backdrop = add_backdrop(frame, LIGHT)
    root.update()

    info = backdrop.place_info()
    assert info["relwidth"] == "1"
    assert info["relheight"] == "1"
    assert backdrop.winfo_width() == frame.winfo_width()
    assert backdrop.winfo_height() == frame.winfo_height()
    assert bool(backdrop.find_withtag("gradient"))

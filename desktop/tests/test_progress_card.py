"""The jump progress card follows the reference bar: thin, inset, gradient."""

from __future__ import annotations

from collections.abc import Iterator

import pytest
import tkinter as tk

from stratum_desktop.theme import get_theme
from stratum_desktop.widgets import ProgressCard


@pytest.fixture()
def root() -> Iterator[tk.Tk]:
    try:
        window = tk.Tk()
    except tk.TclError as exc:
        pytest.skip(f"Tk недоступен: {exc}")
    window.withdraw()
    try:
        yield window
    finally:
        window.destroy()


def test_the_bar_is_a_ten_pixel_track_with_an_eight_pixel_fill(
    root: tk.Tk,
) -> None:
    theme = get_theme("dark")
    card = ProgressCard(root, theme=theme)
    card.pack(fill="x", padx=20)
    root.geometry("640x480")
    root.deiconify()
    root.update()
    card.show(
        fraction=0.9,
        value_text="90%",
        detail="осталось 3 прыжка",
        stats="готово: 19",
    )
    root.update()

    bar = card._bar
    assert int(bar.cget("height")) == 10
    track = bar.find_withtag("track")
    assert len(track) == 1
    assert bar.itemcget(track[0], "fill") == theme.progress_track_bg

    fills = bar.find_withtag("fill")
    assert fills
    colours = {bar.itemcget(item, "fill") for item in fills}
    assert theme.progress_start_fg in colours
    assert theme.progress_end_fg in colours
    assert len(colours) > 3  # a gradient, not one flat colour capsule


def test_an_empty_bar_paints_only_the_track(root: tk.Tk) -> None:
    card = ProgressCard(root, theme=get_theme("dark"))
    card.pack(fill="x", padx=20)
    root.geometry("640x480")
    root.deiconify()
    root.update()
    card.clear()
    root.update()

    assert card._bar.find_withtag("track")
    assert not card._bar.find_withtag("fill")


def test_the_ring_gauge_tracks_the_same_fraction_as_the_bar(
    root: tk.Tk,
) -> None:
    theme = get_theme("dark")
    card = ProgressCard(root, theme=theme)
    card.pack(fill="x", padx=20)
    root.geometry("640x480")
    root.deiconify()
    root.update()
    card.show(
        fraction=0.5,
        value_text="50%",
        detail="осталось 3 прыжка",
        stats="готово: 19",
    )
    root.update()

    gauge = card._gauge
    assert gauge.fraction == pytest.approx(0.5)
    assert len(gauge.find_withtag("gauge-track")) == 1
    fills = gauge.find_withtag("gauge-fill")
    assert fills
    colours = {gauge.itemcget(item, "outline") for item in fills}
    assert theme.progress_start_fg in colours
    assert theme.progress_end_fg in colours
    assert len(gauge.find_withtag("gauge-cap")) == 2
    assert gauge.itemcget(
        gauge.find_withtag("gauge-value")[0], "text"
    ) == "50%"


def test_an_empty_ring_gauge_has_no_fill_or_caps(root: tk.Tk) -> None:
    card = ProgressCard(root, theme=get_theme("dark"))
    card.pack(fill="x", padx=20)
    root.geometry("640x480")
    root.deiconify()
    root.update()
    card.clear()
    root.update()

    gauge = card._gauge
    assert gauge.fraction == 0.0
    assert gauge.find_withtag("gauge-track")
    assert not gauge.find_withtag("gauge-fill")
    assert not gauge.find_withtag("gauge-cap")
    assert gauge.itemcget(
        gauge.find_withtag("gauge-value")[0], "text"
    ) == "—"

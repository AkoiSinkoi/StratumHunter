"""One scroll bar for the whole page, and thin outlines on every field."""

from __future__ import annotations

import tkinter as tk
from collections.abc import Iterator
from tkinter import ttk

import pytest

from stratum_desktop.theme import get_theme
from stratum_desktop.widgets import PageScroller, apply_styles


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


def make_scroller(root: tk.Tk, *, height: int) -> PageScroller:
    theme = get_theme("dark")
    scroller = PageScroller(root, theme=theme)
    scroller.pack(fill="both", expand=True)
    content = tk.Frame(
        scroller.body, height=height, background=theme.panel_bg
    )
    content.grid(row=0, column=0, sticky="nsew")
    root.geometry("640x480")
    root.deiconify()
    root.update()
    root.update_idletasks()
    return scroller


def test_a_tall_page_gets_a_bar_and_scrolls(root: tk.Tk) -> None:
    scroller = make_scroller(root, height=2400)

    assert scroller.body.winfo_reqheight() >= 2400
    assert scroller.body.winfo_width() == scroller.viewport.winfo_width()
    assert scroller.scrollbar.winfo_manager() == "grid"
    assert scroller.offset == 0

    scroller.scroll_by(-120)
    root.update()
    assert scroller.offset > 0

    scroller.scroll_to_top()
    root.update()
    assert scroller.offset == 0


def test_dragging_the_thumb_moves_the_page_and_stops_at_the_end(
    root: tk.Tk,
) -> None:
    scroller = make_scroller(root, height=2400)

    scroller._on_command("moveto", 0.5)
    root.update()
    assert 0 < scroller.offset < scroller.max_offset

    scroller._on_command("moveto", 1.0)
    root.update()
    assert scroller.offset == scroller.max_offset


def test_a_short_page_hides_the_bar(root: tk.Tk) -> None:
    scroller = make_scroller(root, height=80)

    assert scroller.scrollbar.winfo_manager() == ""
    assert scroller.max_offset == 0

    scroller.scroll_by(-120)
    root.update()
    assert scroller.offset == 0


def test_fields_and_buttons_keep_a_single_thin_edge(root: tk.Tk) -> None:
    theme = get_theme("dark")
    apply_styles(root, theme)
    style = ttk.Style(root)

    # ``clam`` draws the ``bordercolor`` edge plus a highlight from
    # ``lightcolor``/``darkcolor``.  Those two match the field background so
    # the outline is one pixel, not the two-pixel bevel it used to be.
    for name in ("TEntry", "Card.TEntry", "Cell.TEntry"):
        assert style.lookup(name, "bordercolor") == theme.field_border_fg
        assert style.lookup(name, "lightcolor") == theme.entry_bg
        assert style.lookup(name, "darkcolor") == theme.entry_bg
        assert (
            style.lookup(name, "bordercolor", ["focus"])
            == theme.field_focus_fg
        )
        assert style.lookup(name, "lightcolor", ["focus"]) == theme.entry_bg
        assert style.lookup(name, "darkcolor", ["focus"]) == theme.entry_bg

    for name in ("TCombobox", "Card.TCombobox"):
        assert style.lookup(name, "bordercolor") == theme.field_border_fg
        assert style.lookup(name, "lightcolor") == theme.entry_bg
        assert style.lookup(name, "darkcolor") == theme.entry_bg
        assert (
            style.lookup(name, "bordercolor", ["focus"])
            == theme.field_focus_fg
        )

    assert style.lookup("TButton", "bordercolor") == theme.field_border_fg
    assert style.lookup("TButton", "lightcolor") == theme.button_bg
    assert style.lookup("TButton", "darkcolor") == theme.button_bg

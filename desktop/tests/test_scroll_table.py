"""The table header is pinned above the scrolling rows.

The column titles used to live inside the scrolling holder, so a wheel turn
carried them away with the rows.  These tests keep the header in its own strip
above the canvas and check the rounded tabs that replaced ``ttk.Notebook``.
"""

from __future__ import annotations

from collections.abc import Iterator

import pytest
import tkinter as tk

from stratum_desktop.theme import DARK
from stratum_desktop.widgets import (
    CardTabs,
    Column,
    PageScroller,
    RowSpec,
    ScrollTable,
)


@pytest.fixture()
def root() -> Iterator[tk.Tk]:
    try:
        window = tk.Tk()
    except tk.TclError as exc:  # no display, e.g. a bare CI runner
        pytest.skip(f"Tk недоступен: {exc}")
    window.withdraw()
    try:
        yield window
    finally:
        window.destroy()


def make_table(root: tk.Tk) -> ScrollTable:
    root.geometry("420x320")
    root.deiconify()
    table = ScrollTable(
        root, (Column("value", "Значение", 120),), height=180, theme=DARK
    )
    table.pack(fill="both", expand=True)
    table.render([RowSpec({"value": str(index)}) for index in range(60)])
    root.update()
    return table


WIDE_COLUMNS = (
    Column("no", "№", 44, anchor="e"),
    Column("system", "Система", 260, anchor="w"),
    Column("distance", "От старта, св. лет", 130, anchor="e"),
    Column("jumps", "Прыжков", 90, anchor="e"),
    Column("planets", "Планет", 80, anchor="e"),
    Column("best", "Лучшая планета", 150, anchor="w"),
    Column("temp", "T, K", 60, anchor="e"),
    Column("gravity", "g", 60, anchor="e"),
    Column("pressure", "P, атм", 70, anchor="e"),
    Column("radius", "Д", 60, anchor="e"),
)


def make_wide_table(root: tk.Tk) -> ScrollTable:
    root.geometry("360x280")
    root.deiconify()
    table = ScrollTable(root, WIDE_COLUMNS, height=150, theme=DARK)
    table.pack(fill="both", expand=True)
    table.render(
        [RowSpec({column.key: "1" for column in WIDE_COLUMNS}) for _ in range(5)]
    )
    root.update()
    return table


def test_the_header_is_not_inside_the_scrolling_holder(root: tk.Tk) -> None:
    table = make_table(root)

    assert table._header_frame not in table._holder.winfo_children()
    assert table._header_frame.master is table._header_canvas


def test_the_header_stays_above_the_rows_after_a_wheel_turn(root: tk.Tk) -> None:
    table = make_table(root)
    header_row = int(table._header_canvas.grid_info()["row"])
    canvas_row = int(table._canvas.grid_info()["row"])

    table.scroll_by(-120)
    root.update()

    assert table._canvas.yview()[0] > 0.0
    assert header_row < canvas_row
    assert table._header_canvas.winfo_manager() == "grid"


def test_the_header_strip_is_tall_enough_for_its_titles(root: tk.Tk) -> None:
    table = make_table(root)

    assert int(table._header_canvas.cget("height")) >= 24
    # A strip shorter than its frame clips the lower part of the labels and
    # hides the rule, which is what made the titles look pushed to the top.
    assert int(table._header_canvas.cget("height")) >= table._header_frame.winfo_height()


def test_a_wide_table_has_a_horizontal_bar(root: tk.Tk) -> None:
    table = make_wide_table(root)

    assert table._x_scrollbar.winfo_manager() == "grid"
    assert int(table._canvas.cget("scrollregion").split()[2]) > table._canvas.winfo_width()


def test_the_horizontal_bar_moves_the_header_with_the_rows(root: tk.Tk) -> None:
    table = make_wide_table(root)

    table._on_xview("moveto", "0.4")
    root.update()

    rows_left = table._canvas.xview()[0]
    assert rows_left > 0.0
    assert table._header_canvas.xview()[0] == pytest.approx(rows_left)


def test_shift_wheel_scrolls_a_wide_table_sideways(root: tk.Tk) -> None:
    table = make_wide_table(root)

    table.scroll_x_by(-120)
    root.update()

    assert table._canvas.xview()[0] > 0.0
    assert table._header_canvas.xview()[0] == pytest.approx(
        table._canvas.xview()[0]
    )


def test_the_page_bar_accepts_a_fractional_wheel_amount(root: tk.Tk) -> None:
    # ``ttk.Scrollbar`` sends ``scroll 3.0 units`` when the wheel turns over
    # the bar; that used to raise ``ValueError`` and open an error dialog.
    scroller = PageScroller(root, theme=DARK)
    scroller.pack(fill="both", expand=True)
    tk.Frame(scroller.body, height=2000).pack(fill="x")
    root.update()

    scroller._on_command("scroll", "3.0", "units")

    assert scroller.offset > 0


def test_card_tabs_keep_exactly_one_page_mapped(root: tk.Tk) -> None:
    tabs = CardTabs(root, theme=DARK)
    tabs.pack(fill="both", expand=True)
    first = tk.Frame(tabs)
    second = tk.Frame(tabs)
    tabs.add(first, text="Системы")
    tabs.add(second, text="Топ-10 планет")
    root.update_idletasks()

    assert first.winfo_manager() == "grid"
    assert second.winfo_manager() == ""

    tabs.select(1)
    root.update_idletasks()

    assert first.winfo_manager() == ""
    assert second.winfo_manager() == "grid"

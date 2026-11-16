"""A scrollable table with optional per-row entry fields.

``ttk.Treeview`` cannot host an input widget inside a cell, and the whole point
of the results table is that every system has a "found" field next to it.  So
the table is a grid of labels and entries inside a canvas.

Colours come from :class:`stratum_desktop.theme.Theme`; nothing here hardcodes
a hex value, which is what lets the window be rebuilt in another theme.
"""

from __future__ import annotations

import tkinter as tk
from dataclasses import dataclass
from tkinter import ttk
from typing import Literal, Sequence

from .theme import Theme, get_theme

Anchor = Literal["nw", "n", "ne", "w", "center", "e", "sw", "s", "se"]


@dataclass(frozen=True)
class Column:
    key: str
    title: str
    width: int = 100
    anchor: Anchor = "w"
    editable: bool = False

    @property
    def pixels(self) -> int:
        return max(50, int(self.width * 1.35))


@dataclass
class RowSpec:
    values: dict[str, str]
    variables: dict[str, tk.StringVar] | None = None
    highlight: bool = False


class ScrollTable(ttk.Frame):
    """Header plus rows, scrolled vertically, rebuilt on every render."""

    def __init__(
        self,
        master: tk.Misc,
        columns: Sequence[Column],
        *,
        height: int = 360,
        theme: Theme | None = None,
    ) -> None:
        super().__init__(master)
        self._columns = tuple(columns)
        self.theme = theme or get_theme("light")
        self._entries: list[ttk.Entry] = []

        self._canvas = tk.Canvas(
            self,
            height=height,
            highlightthickness=0,
            background=self.theme.canvas_bg,
        )
        self._scrollbar = ttk.Scrollbar(
            self, orient="vertical", command=self._canvas.yview
        )
        self._canvas.configure(yscrollcommand=self._scrollbar.set)

        self._holder = ttk.Frame(self._canvas)
        self._window = self._canvas.create_window(
            (0, 0), window=self._holder, anchor="nw"
        )
        self._holder.bind("<Configure>", self._on_inner_configure)
        self._canvas.bind("<Configure>", self._on_canvas_configure)

        self._canvas.grid(row=0, column=0, sticky="nsew")
        self._scrollbar.grid(row=0, column=1, sticky="ns")
        self.rowconfigure(0, weight=1)
        self.columnconfigure(0, weight=1)

        self._canvas.bind("<Enter>", self._bind_wheel)
        self._canvas.bind("<Leave>", self._unbind_wheel)

        self._rows: list[RowSpec] = []
        self._build_header()

    # -- public ---------------------------------------------------------- #

    def render(self, rows: Sequence[RowSpec]) -> None:
        self._rows = list(rows)
        self._entries.clear()
        for child in self._holder.winfo_children():
            if child is not self._header_frame:
                child.destroy()
        for index, row in enumerate(self._rows, start=1):
            self._build_row(index, row)
        self._canvas.yview_moveto(0.0)

    def focus_first_entry(self) -> None:
        if self._entries:
            self._entries[0].focus_set()

    def entry_values(self) -> dict[int, str]:
        values: dict[int, str] = {}
        for index, row in enumerate(self._rows):
            if not row.variables:
                continue
            for variable in row.variables.values():
                text = variable.get().strip()
                if text:
                    values[index] = text
                    break
        return values

    # -- internals ------------------------------------------------------- #

    def _build_header(self) -> None:
        self._header_frame = ttk.Frame(self._holder)
        self._header_frame.grid(row=0, column=0, sticky="ew")
        for column_index, column in enumerate(self._columns):
            label = tk.Label(
                self._header_frame,
                text=column.title,
                width=column.width // 7,
                anchor=column.anchor,
                background=self.theme.panel_bg,
                foreground=self.theme.accent_fg,
                font=("Segoe UI", 9, "bold"),
            )
            label.grid(row=0, column=column_index, padx=2, pady=3, sticky="ew")
            self._header_frame.columnconfigure(column_index, minsize=column.pixels)

    def _build_row(self, index: int, row: RowSpec) -> None:
        frame = ttk.Frame(self._holder)
        frame.grid(row=index, column=0, sticky="ew", pady=(0, 1))
        cell_bg = self.theme.row_highlight_bg if row.highlight else self.theme.row_bg
        for column_index, column in enumerate(self._columns):
            value = row.values.get(column.key, "")
            widget: tk.Misc
            if column.editable:
                variable = (row.variables or {}).get(column.key, tk.StringVar())
                if row.variables is not None:
                    row.variables.setdefault(column.key, variable)
                entry = ttk.Entry(
                    frame,
                    textvariable=variable,
                    width=max(4, column.width // 9),
                    justify="center",
                    style="Cell.TEntry",
                )
                self._entries.append(entry)
                widget = entry
            else:
                widget = tk.Label(
                    frame,
                    text=value,
                    width=column.width // 7,
                    anchor=column.anchor,
                    background=cell_bg,
                    foreground=(
                        self.theme.accent_fg if row.highlight else self.theme.text_fg
                    ),
                    justify="left",
                )
            widget.grid(
                row=0, column=column_index, padx=2, pady=2, sticky="ew"
            )
            frame.columnconfigure(column_index, minsize=column.pixels)

    def _on_inner_configure(self, _event: tk.Event) -> None:
        self._canvas.configure(scrollregion=self._canvas.bbox("all"))

    def _on_canvas_configure(self, event: tk.Event) -> None:
        self._canvas.itemconfigure(self._window, width=event.width)

    def _bind_wheel(self, _event: tk.Event) -> None:
        self._canvas.bind_all("<MouseWheel>", self._on_wheel)

    def _unbind_wheel(self, _event: tk.Event) -> None:
        self._canvas.unbind_all("<MouseWheel>")

    def _on_wheel(self, event: tk.Event) -> None:
        self._canvas.yview_scroll(int(-event.delta / 120), "units")


def apply_styles(root: tk.Misc, theme: Theme | None = None) -> None:
    """Paint every ttk widget from ``theme``.

    ``clam`` is used deliberately: the native Windows themes ignore
    ``fieldbackground`` for entries, so a dark palette would show white input
    boxes.  ``clam`` honours every colour, at the price of a slightly less
    native look.
    """
    palette = theme or get_theme("light")
    style = ttk.Style(root)
    try:
        style.theme_use("clam")
    except tk.TclError:
        pass

    style.configure(".", background=palette.window_bg, foreground=palette.text_fg)
    style.configure("TFrame", background=palette.window_bg)
    style.configure("TLabel", background=palette.window_bg, foreground=palette.text_fg)
    style.configure("TLabelframe", background=palette.window_bg)
    style.configure(
        "TLabelframe.Label", background=palette.window_bg, foreground=palette.accent_fg
    )
    style.configure(
        "Header.TLabel",
        background=palette.window_bg,
        foreground=palette.accent_fg,
        font=("Segoe UI", 9, "bold"),
    )
    style.configure(
        "Title.TLabel",
        background=palette.window_bg,
        foreground=palette.accent_fg,
        font=("Segoe UI", 12, "bold"),
    )
    style.configure(
        "Hint.TLabel", background=palette.window_bg, foreground=palette.muted_fg
    )
    style.configure(
        "TButton",
        background=palette.button_bg,
        foreground=palette.text_fg,
        bordercolor=palette.border_fg,
        focuscolor=palette.accent_fg,
        padding=(10, 4),
    )
    style.map(
        "TButton",
        background=[
            ("active", palette.button_active_bg),
            ("pressed", palette.button_active_bg),
            ("disabled", palette.window_bg),
        ],
        foreground=[("disabled", palette.muted_fg)],
    )
    style.configure(
        "Accent.TButton",
        background=palette.row_highlight_bg,
        foreground=palette.accent_fg,
        font=("Segoe UI", 10, "bold"),
    )
    style.map(
        "Accent.TButton",
        background=[("active", palette.button_active_bg)],
        foreground=[("disabled", palette.muted_fg)],
    )
    style.configure(
        "TRadiobutton",
        background=palette.window_bg,
        foreground=palette.text_fg,
        indicatorcolor=palette.entry_bg,
    )
    style.map(
        "TRadiobutton",
        background=[("active", palette.window_bg)],
        foreground=[("active", palette.accent_fg)],
    )
    style.configure(
        "TCheckbutton", background=palette.window_bg, foreground=palette.text_fg
    )
    style.configure(
        "TEntry",
        fieldbackground=palette.entry_bg,
        foreground=palette.entry_fg,
        insertcolor=palette.insert_fg,
        bordercolor=palette.border_fg,
    )
    style.configure(
        "Cell.TEntry",
        fieldbackground=palette.entry_bg,
        foreground=palette.entry_fg,
        insertcolor=palette.insert_fg,
        bordercolor=palette.border_fg,
        padding=(2, 2),
    )
    style.map(
        "Cell.TEntry",
        fieldbackground=[("focus", palette.selection_bg)],
        foreground=[("focus", palette.entry_fg)],
    )
    style.configure(
        "TCombobox",
        fieldbackground=palette.entry_bg,
        background=palette.button_bg,
        foreground=palette.entry_fg,
        arrowcolor=palette.accent_fg,
    )
    style.map(
        "TCombobox",
        fieldbackground=[("readonly", palette.entry_bg)],
        foreground=[("readonly", palette.entry_fg)],
        background=[("active", palette.button_active_bg)],
    )
    style.configure(
        "TNotebook", background=palette.window_bg, bordercolor=palette.border_fg
    )
    style.configure(
        "TNotebook.Tab",
        background=palette.panel_bg,
        foreground=palette.muted_fg,
        padding=(14, 5),
    )
    style.map(
        "TNotebook.Tab",
        background=[("selected", palette.row_highlight_bg)],
        foreground=[("selected", palette.accent_fg)],
    )
    style.configure("TSeparator", background=palette.border_fg)
    style.configure("Vertical.TScrollbar", background=palette.panel_bg)
    style.configure("Highlight.TFrame", background=palette.row_highlight_bg)
    style.configure(
        "TScale", background=palette.window_bg, troughcolor=palette.entry_bg
    )

    # The combobox dropdown is a Tk listbox, not a ttk widget: it needs the
    # option database, otherwise the popup stays the OS default colour.
    root.option_add("*TCombobox*Listbox.background", palette.entry_bg)
    root.option_add("*TCombobox*Listbox.foreground", palette.entry_fg)
    root.option_add("*TCombobox*Listbox.selectBackground", palette.selection_bg)
    root.option_add("*TCombobox*Listbox.selectForeground", palette.accent_fg)

    if isinstance(root, (tk.Tk, tk.Toplevel)):
        root.configure(background=palette.window_bg)


__all__ = ["Column", "RowSpec", "ScrollTable", "apply_styles"]

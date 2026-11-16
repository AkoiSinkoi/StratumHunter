"""A scrollable table with optional per-row entry fields.

``ttk.Treeview`` cannot host an input widget inside a cell, and the whole point
of the results table is that every system has a "found" field next to it.  So
the table is a grid of labels and entries inside a canvas.
"""

from __future__ import annotations

import tkinter as tk
from dataclasses import dataclass
from tkinter import ttk
from typing import Literal, Sequence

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
        row_background: str = "#fdf6e3",
    ) -> None:
        super().__init__(master)
        self._columns = tuple(columns)
        self._row_background = row_background
        self._entries: list[ttk.Entry] = []

        self._canvas = tk.Canvas(
            self, height=height, highlightthickness=0, background="white"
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
            label = ttk.Label(
                self._header_frame,
                text=column.title,
                width=column.width // 7,
                anchor=column.anchor,
                style="Header.TLabel",
            )
            label.grid(row=0, column=column_index, padx=2, pady=3, sticky="ew")
            self._header_frame.columnconfigure(column_index, minsize=column.pixels)

    def _build_row(self, index: int, row: RowSpec) -> None:
        frame = ttk.Frame(self._holder)
        frame.grid(row=index, column=0, sticky="ew", pady=(0, 1))
        if row.highlight:
            frame.configure(style="Highlight.TFrame")
        for column_index, column in enumerate(self._columns):
            value = row.values.get(column.key, "")
            widget: tk.Misc
            if column.editable:
                variable = (row.variables or {}).get(column.key, tk.StringVar())
                if row.variables is not None:
                    row.variables.setdefault(column.key, variable)
                entry = ttk.Entry(
                    frame, textvariable=variable, width=max(4, column.width // 9),
                    justify="center",
                )
                self._entries.append(entry)
                widget = entry
            else:
                widget = tk.Label(
                    frame,
                    text=value,
                    width=column.width // 7,
                    anchor=column.anchor,
                    background=self._row_background if row.highlight else "white",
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


def apply_styles(root: tk.Misc) -> None:
    """A light theme that stays readable on Windows' default DPI."""
    style = ttk.Style(root)
    for theme in ("vista", "clam"):
        if theme in style.theme_names():
            try:
                style.theme_use(theme)
                break
            except tk.TclError:
                continue
    style.configure("Header.TLabel", font=("Segoe UI", 9, "bold"))
    style.configure("Title.TLabel", font=("Segoe UI", 12, "bold"))
    style.configure("Hint.TLabel", foreground="#555555")
    style.configure("Highlight.TFrame", background="#fdf6e3")
    style.configure("Accent.TButton", font=("Segoe UI", 10, "bold"))


__all__ = ["Column", "RowSpec", "ScrollTable", "apply_styles"]

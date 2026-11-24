"""A scrollable table with optional per-row entry fields.

``ttk.Treeview`` cannot host an input widget inside a cell, and the whole point
of the results table is that every system has a "found" field next to it.  So
the table is a grid of labels and entries inside a canvas.

Colours come from :class:`stratum_desktop.theme.Theme`; nothing here hardcodes
a hex value, which is what lets the window be rebuilt in another theme.
"""

from __future__ import annotations

import math
import tkinter as tk
import tkinter.font as tkfont
from dataclasses import dataclass, field
from functools import partial
from tkinter import ttk
from typing import Any, Callable, Iterator, Literal, Sequence

from .theme import (
    DISPLAY_FONT_FAMILY,
    FONT_FAMILY,
    MONO_FONT_FAMILY,
    Theme,
    get_theme,
)
from .window_chrome import POPUP_ALPHA, apply_window_alpha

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
    #: Editable columns that must be shown but not changed by hand, because
    #: the journal already confirmed their value.
    readonly: set[str] = field(default_factory=set)


def _rounded_points(
    x1: float, y1: float, x2: float, y2: float, radius: float
) -> list[float]:
    """Points for a smooth polygon that reads as a rounded rectangle."""
    r = max(0.0, min(radius, (x2 - x1) / 2.0, (y2 - y1) / 2.0))
    return [
        x1 + r, y1, x2 - r, y1, x2, y1, x2, y1 + r,
        x2, y2 - r, x2, y2, x2 - r, y2, x1 + r, y2,
        x1, y2, x1, y2 - r, x1, y1 + r, x1, y1,
    ]


def _blend_colour(first: str, second: str, fraction: float) -> str:
    """Blend two ``#rrggbb`` colours: 0.0 is ``first``, 1.0 is ``second``."""
    t = min(1.0, max(0.0, fraction))
    start = [int(first[index : index + 2], 16) for index in (1, 3, 5)]
    end = [int(second[index : index + 2], 16) for index in (1, 3, 5)]
    return "#" + "".join(
        f"{round(low + (high - low) * t):02x}"
        for low, high in zip(start, end)
    )


def paint_glow(
    canvas: tk.Canvas,
    width: int,
    height: int,
    *,
    center: str,
    corner: str,
    warm: str | None = None,
    window_aligned: bool = False,
    tag: str = "glow",
) -> None:
    """Paint the board ramp directly on ``canvas``.

    The stripes are a background layer: callers paint or place their own items
    on top.  With ``window_aligned`` the ramp is measured against the toplevel
    and shifted by the canvas' position, so a rounded panel or a pill blends
    into the board instead of sitting on a flat rectangle of its own colour.

    ``corner`` glows on the upper-left side of the dark diagonal and ``warm``,
    when given, lights the lower-right side: the two tones are what make the
    dashboard read as a cool command deck with a neutral gray counterlight
    rather than a single flat gradient.
    """
    canvas.delete(tag)
    base = 0
    if window_aligned:
        try:
            toplevel = canvas.winfo_toplevel()
            origin_x = canvas.winfo_rootx() - toplevel.winfo_rootx()
            origin_y = canvas.winfo_rooty() - toplevel.winfo_rooty()
            frame_w = toplevel.winfo_width()
            frame_h = toplevel.winfo_height()
        except tk.TclError:
            origin_x = origin_y = 0
            frame_w, frame_h = width, height
        base = origin_x - origin_y
        span = max(1, frame_w - 1, frame_h - 1)
    else:
        span = max(1, width - 1, height - 1)
    # A handful of wide stripes: smooth enough to read as a blend and far
    # cheaper than one line per pixel on every resize.
    step = max(3, (width + height) // 140)
    for offset in range(-(height - 1), width, step):
        distance = min(1.0, abs(offset + base) / span)
        # The reference keeps the middle flat black and concentrates the
        # glow in the corners; the exponent does the same on a linear ramp.
        glow = distance ** 1.5
        edge = warm if warm is not None and offset + base > 0 else corner
        colour = _blend_colour(center, edge, glow)
        # Draw past the canvas on both ends: a thick diagonal line has a
        # slanted cap, and if it stops exactly on the border the pack of
        # caps leaves a sawtooth silhouette around the whole page.  The
        # extra length puts every cap outside the visible area, so the
        # canvas clips the stripes to a clean rectangle.
        x1 = max(0, offset) - step
        y1 = x1 - offset
        x2 = min(width - 1, height - 1 + offset) + step
        y2 = x2 - offset
        canvas.create_line(
            x1, y1, x2, y2, fill=colour, width=step, tags=tag
        )


class GradientCanvas(tk.Canvas):
    """A quiet two-corner glow, painted once per resize.

    Tk cannot make a frame transparent, so a window-wide gradient has to be
    drawn.  The canvas is used as a backdrop: :func:`add_backdrop` places it
    under the page's own widgets, and the blend stays visible in the margins,
    in the gaps between cards and wherever a page is not filled.  The colour
    depends on ``x - y``: the top-left -- bottom-right diagonal is the dark
    centre, and both the top-right and the bottom-left corner glow in the
    accent tone, exactly like the reference image.  Lines of constant
    ``x - y`` are anti-diagonals, so the whole surface is painted with a
    hundred-odd stripes instead of one item per pixel.
    """

    def __init__(
        self,
        master: tk.Misc,
        *,
        theme: Theme,
        center: str | None = None,
        corner: str | None = None,
        warm: str | None = None,
        window_aligned: bool = False,
        **options: Any,
    ) -> None:
        super().__init__(
            master,
            background=theme.window_bg,
            highlightthickness=0,
            borderwidth=0,
            **options,
        )
        self.theme = theme
        self._center = center or theme.gradient_center_bg
        self._corner = corner or theme.gradient_corner_bg
        self._warm = warm or theme.gradient_warm_bg
        #: Anchoring the ramp to the window instead of to the widget keeps the
        #: glow continuous when several canvases share one board: the page
        #: backdrop, the scroller viewport and the root all paint the same
        #: surface, and the gaps between cards line up with the window corners
        #: even when the page is many screens tall.
        self._window_aligned = window_aligned
        self._paint_job: str | None = None
        self.bind("<Configure>", self._schedule_paint)
        # A canvas that is placed but not yet mapped reports a root position of
        # zero during its first configure, so a window-aligned ramp would be
        # computed as if it sat in the top-left corner.  Repainting on map
        # (once the window manager has placed it) fixes the offset.
        self.bind("<Map>", self._schedule_paint, add="+")
        self.bind("<Destroy>", self._on_destroy, add="+")

    def _on_destroy(self, event: tk.Event) -> None:
        if event.widget is not self or self._paint_job is None:
            return
        try:
            self.after_cancel(self._paint_job)
        except tk.TclError:
            pass
        self._paint_job = None

    def _schedule_paint(self, event: tk.Event | None = None) -> None:
        if self._paint_job is not None:
            return
        try:
            self._paint_job = self.after_idle(self._paint)
        except tk.TclError:
            self._paint_job = None

    def _paint(self) -> None:
        self._paint_job = None
        try:
            if not self.winfo_exists():
                return
        except tk.TclError:
            return
        width = self.winfo_width()
        height = self.winfo_height()
        if width < 2 or height < 2:
            return

        self.delete("gradient")
        paint_glow(
            self,
            width,
            height,
            center=self._center,
            corner=self._corner,
            warm=self._warm,
            window_aligned=self._window_aligned,
            tag="gradient",
        )
        self.tag_lower("gradient")

    def refresh(self) -> None:
        """Repaint after the canvas moved inside an unchanged window."""
        self._schedule_paint()


def _widget_padding(widget: tk.Misc) -> tuple[int, int, int, int]:
    """Return the (left, top, right, bottom) padding of a ttk widget."""
    try:
        raw = widget.cget("padding")
    except (AttributeError, tk.TclError, TypeError):
        return (0, 0, 0, 0)
    if isinstance(raw, (tuple, list)):
        values = [int(value) for value in raw]
    else:
        text = str(raw).strip().strip("{}")
        try:
            values = [int(float(part)) for part in text.replace(",", " ").split()]
        except ValueError:
            return (0, 0, 0, 0)
    if len(values) == 1:
        value = values[0]
        return (value, value, value, value)
    if len(values) == 2:
        horizontal, vertical = values
        return (horizontal, vertical, horizontal, vertical)
    if len(values) >= 4:
        return (values[0], values[1], values[2], values[3])
    return (0, 0, 0, 0)


def add_backdrop(
    widget: tk.Misc, theme: Theme, *, window_aligned: bool = True
) -> GradientCanvas:
    """Put a gradient under everything already packed or gridded in ``widget``.

    A ttk frame keeps its children inside its padding, and a plain
    ``place(x=0, relwidth=1)`` follows that inner rectangle: the padding ring
    stayed the flat frame colour and cut a dark border between the cards and
    the board.  Stretching the backdrop back over the padding closes the gap.
    """
    backdrop = GradientCanvas(widget, theme=theme, window_aligned=window_aligned)
    left, top, right, bottom = _widget_padding(widget)
    backdrop.place(
        x=-left,
        y=-top,
        relwidth=1,
        width=left + right,
        relheight=1,
        height=top + bottom,
    )
    # ``Canvas.lower`` is the item command, not the widget one, so ask Tk
    # directly to drop the whole canvas below its siblings.
    backdrop.tk.call("lower", str(backdrop))
    return backdrop



class RoundedFrame(tk.Canvas):
    """A Canvas-backed surface with a rounded outline and a content frame.

    Tk has no border radius, so the visible panel is a smooth polygon painted
    on a Canvas.  The real widgets live in ``content``, inset far enough that
    their square corners stay inside the rounded outline.  The result matches
    the cards of the live status board instead of a hard rectangle.
    """

    def __init__(
        self,
        master: tk.Misc,
        *,
        theme: Theme,
        radius: int = 16,
        padding: int = 8,
        background: str | None = None,
        fill: str | None = None,
        outline: str | None = None,
        glow: bool = False,
    ) -> None:
        super().__init__(
            master,
            background=background or theme.window_bg,
            highlightthickness=0,
            borderwidth=0,
            width=1,
            height=1,
        )
        self.theme = theme
        self._radius = radius
        self._inset = max(4, min(padding, radius))
        #: A card sits on the gradient board, so its own canvas has to paint
        #: the same ramp: otherwise the four square corners outside the
        #: rounded outline show the flat window colour and look cut out.
        self._glow = glow
        # ``fill`` and ``outline`` default to a dashboard card.  The service
        # window draws menu-like rows instead: a button surface inside the
        # same edge that outlines every input field.
        self._fill = fill or theme.panel_bg
        self._outline = outline or theme.border_fg
        self.content = tk.Frame(self, background=self._fill)
        self._window = self.create_window(
            self._inset, self._inset, anchor="nw", window=self.content
        )
        self.bind("<Configure>", self._on_configure)
        self.content.bind("<Configure>", self._on_content_configure)
        # A Canvas with height 1 hides its window item, so the content frame is
        # never mapped and its natural height stays invisible to Tk.  Fitting
        # once on idle (after the caller has filled ``content``) gives the
        # canvas a real height and lets the layout start.  The job is cancelled
        # on destroy: a test that tears the window down before the idle pass
        # would otherwise leave Tcl calling a command that no longer exists.
        self._fit_job: str | None = self.after_idle(self._fit_to_content)
        self.bind("<Destroy>", self._on_destroy, add="+")

    def _on_destroy(self, event: tk.Event) -> None:
        if event.widget is not self:
            return
        if self._fit_job is not None:
            try:
                self.after_cancel(self._fit_job)
            except tk.TclError:
                pass
            self._fit_job = None

    def _fit_to_content(self) -> None:
        self._fit_job = None
        try:
            if not self.winfo_exists():
                return
        except tk.TclError:
            return
        needed = self.content.winfo_reqheight() + 2 * self._inset
        if needed > int(self.cget("height")):
            self.configure(height=needed)

    def _on_configure(self, event: tk.Event) -> None:
        self.delete("panel")
        width = max(2, event.width)
        height = max(2, event.height)
        if self._glow:
            paint_glow(
                self,
                width,
                height,
                center=self.theme.gradient_center_bg,
                corner=self.theme.gradient_corner_bg,
                warm=self.theme.gradient_warm_bg,
                window_aligned=True,
                tag="glow",
            )
        self.create_polygon(
            _rounded_points(1, 1, width - 1, height - 1, self._radius),
            smooth=True,
            splinesteps=36,
            fill=self._fill,
            outline=self._outline,
            width=1,
            tags="panel",
        )
        self.tag_lower("panel")
        if self._glow:
            # Keep the ramp under the panel but over nothing else: the panel
            # must stay below the embedded content window.
            self.tag_lower("glow", "panel")
        self.itemconfigure(
            self._window,
            width=max(1, width - 2 * self._inset),
        )
        # On the first pass Tk reports a one-pixel canvas.  Leaving the window
        # height unset lets the content frame take its natural height, which
        # then triggers ``_on_content_configure`` and grows the canvas.  Once
        # there is real room, the content fills it, so cards in a weighted grid
        # row can expand (the results table does exactly that).
        available = height - 2 * self._inset
        if available > 0:
            self.itemconfigure(self._window, height=available)

    def _on_content_configure(self, event: tk.Event) -> None:
        if event.widget is not self.content:
            return
        needed = self.content.winfo_reqheight() + 2 * self._inset
        # Only grow: a card whose row has weight is taller than its content and
        # must not be shrunk back by this callback.
        if needed > int(self.cget("height")):
            self.configure(height=needed)


class Card(RoundedFrame):
    """A dashboard-style rounded panel: heading, muted note and padded body.

    The visual grammar is copied from the live status board: a dark navy
    surface, a thin border, an uppercase blue heading and muted supporting
    text.  ``body`` is where the caller places widgets; it uses the
    ``Card.TFrame`` style, so ttk children must use the matching ``Card.*``
    styles rather than the window-level defaults.
    """

    def __init__(
        self,
        master: tk.Misc,
        *,
        title: str = "",
        note: str = "",
        theme: Theme | None = None,
        padding: tuple[int, int] = (14, 12),
    ) -> None:
        palette = theme or get_theme(None)
        super().__init__(master, theme=palette, radius=18, padding=8, glow=True)
        self.theme = palette
        self.content.columnconfigure(0, weight=1)

        row = 0
        if title:
            tk.Label(
                self.content,
                text=title.upper(),
                background=palette.panel_bg,
                foreground=palette.accent_fg,
                font=(DISPLAY_FONT_FAMILY, 10, "bold"),
                anchor="w",
            ).grid(row=row, column=0, sticky="ew", padx=18, pady=(14, 0))
            row += 1
        if note:
            tk.Label(
                self.content,
                text=note,
                background=palette.panel_bg,
                foreground=palette.muted_fg,
                font=(FONT_FAMILY, 9),
                anchor="w",
                justify="left",
            ).grid(row=row, column=0, sticky="ew", padx=18, pady=(2, 0))
            row += 1

        self.body = ttk.Frame(self.content, style="Card.TFrame", padding=padding)
        self.body.grid(row=row, column=0, sticky="nsew")
        self.body.columnconfigure(0, weight=1)
        self.content.rowconfigure(row, weight=1)


class ScrollTable(ttk.Frame):
    """Header plus rows, scrolled vertically, rebuilt on every render.

    ``on_activate`` is called with the 0-based row index on a double click.
    ``on_select`` is called on a single click; the training review uses it to
    pick the contradiction the buttons below the table act on.  Editable cells
    keep their own double-click (selecting a word), so only the frame and the
    read-only labels carry the handler.
    """

    def __init__(
        self,
        master: tk.Misc,
        columns: Sequence[Column],
        *,
        height: int = 360,
        theme: Theme | None = None,
        on_activate: Callable[[int], None] | None = None,
        on_select: Callable[[int], None] | None = None,
    ) -> None:
        super().__init__(master)
        self._columns = tuple(columns)
        self.theme = theme or get_theme("light")
        self._entries: list[ttk.Entry] = []
        self._on_activate = on_activate
        self._on_select = on_select

        # ttk widgets cannot draw a border, so the one-pixel outline of the
        # dashboard cards is a tk.Frame with a 1 px inset around the canvas
        # and its scrollbar.  The table uses the quiet panel edge rather than
        # the brighter field colour: the frame is already one pixel, and a
        # luminous line around the whole grid read as a heavy box.
        self._border = tk.Frame(self, background=self.theme.border_fg)
        self._border.grid(row=0, column=0, sticky="nsew")
        self._border.rowconfigure(0, weight=1)
        self._border.columnconfigure(0, weight=1)
        inner = tk.Frame(self._border, background=self.theme.canvas_bg)
        inner.grid(row=0, column=0, sticky="nsew", padx=1, pady=1)
        inner.rowconfigure(1, weight=1)
        inner.columnconfigure(0, weight=1)

        # The header must stay put while the rows scroll.  It cannot sit in the
        # scrolling holder (it would slide away), and a plain frame above the
        # table would pass its wide requested size to the cards.  A one-row
        # Canvas clips its window item and does neither: the column titles are
        # painted once, above the rows.
        self._header_canvas = tk.Canvas(
            inner,
            height=1,
            highlightthickness=0,
            background=self.theme.header_bg,
        )
        self._header_canvas.grid(row=0, column=0, sticky="ew")
        self._header_corner = tk.Frame(
            inner, background=self.theme.header_bg
        )
        self._header_corner.grid(row=0, column=1, sticky="nsew")

        self._canvas = tk.Canvas(
            inner,
            height=height,
            highlightthickness=0,
            background=self.theme.canvas_bg,
        )
        self._scrollbar = ttk.Scrollbar(
            inner, orient="vertical", command=self._canvas.yview
        )
        # A wide row does not fit every window: the horizontal bar scrolls the
        # rows and the header together, so the titles stay over their columns.
        self._x_scrollbar = ttk.Scrollbar(
            inner, orient="horizontal", command=self._on_xview
        )
        self._x_corner = tk.Frame(inner, background=self.theme.canvas_bg)
        self._canvas.configure(
            yscrollcommand=self._scrollbar.set,
            xscrollcommand=self._x_scrollbar.set,
        )
        self._header_canvas.configure(xscrollcommand=self._x_scrollbar.set)

        self._holder = ttk.Frame(self._canvas)
        self._window = self._canvas.create_window(
            (0, 0), window=self._holder, anchor="nw"
        )
        self._holder.bind("<Configure>", self._on_inner_configure)
        self._canvas.bind("<Configure>", self._on_canvas_configure)

        self._canvas.grid(row=1, column=0, sticky="nsew")
        self._scrollbar.grid(row=1, column=1, sticky="ns")
        self._x_scrollbar.grid(row=2, column=0, sticky="ew")
        self._x_corner.grid(row=2, column=1, sticky="nsew")
        self.rowconfigure(0, weight=1)
        self.columnconfigure(0, weight=1)

        self._rows: list[RowSpec] = []
        self._build_header()

    # -- public ---------------------------------------------------------- #

    def render(self, rows: Sequence[RowSpec]) -> None:
        self._rows = list(rows)
        self._entries.clear()
        for child in self._holder.winfo_children():
            child.destroy()
        for index, row in enumerate(self._rows, start=1):
            self._build_row(index, row)
        self._canvas.yview_moveto(0.0)
        self._canvas.xview_moveto(0.0)
        self._header_canvas.xview_moveto(0.0)
        self._sync_columns()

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
        self._header_frame = tk.Frame(
            self._header_canvas, background=self.theme.header_bg
        )
        self._header_window = self._header_canvas.create_window(
            (0, 0), window=self._header_frame, anchor="nw"
        )
        for column_index, column in enumerate(self._columns):
            label = tk.Label(
                self._header_frame,
                text=column.title,
                width=column.width // 7,
                anchor=column.anchor,
                background=self.theme.header_bg,
                foreground=self.theme.accent_fg,
                font=(DISPLAY_FONT_FAMILY, 9, "bold"),
            )
            # ``nsew`` lets each label take the full row height, so a one-line
            # title sits in the middle of the strip instead of hugging its
            # upper edge when another label grows the row.
            label.grid(
                row=0, column=column_index, padx=6, pady=6, sticky="nsew"
            )
            self._header_frame.columnconfigure(column_index, minsize=column.pixels)
        self._header_frame.rowconfigure(0, weight=1)
        rule = tk.Frame(
            self._header_frame, height=1, background=self.theme.border_fg
        )
        rule.grid(
            row=1,
            column=0,
            columnspan=max(1, len(self._columns)),
            sticky="ew",
        )
        # A request made before the first geometry pass reports a too small
        # height, and a short canvas clips the labels and their rule.  The
        # frame reports its real height once it is laid out, so the strip
        # follows it instead of guessing.
        self._header_frame.bind("<Configure>", self._on_header_configure)
        self._header_canvas.configure(
            height=max(24, self._header_frame.winfo_reqheight())
        )

    def _build_row(self, index: int, row: RowSpec) -> None:
        if row.highlight:
            cell_bg = self.theme.row_highlight_bg
        elif index % 2 == 0:
            cell_bg = self.theme.row_alt_bg
        else:
            cell_bg = self.theme.row_bg
        frame = tk.Frame(self._holder, background=cell_bg)
        frame.grid(row=index, column=0, sticky="ew", pady=(0, 1))
        if self._on_activate is not None:
            frame.bind(
                "<Double-Button-1>", partial(self._activate, index - 1)
            )
        if self._on_select is not None:
            frame.bind("<Button-1>", partial(self._select, index - 1))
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
                    state=(
                        "readonly" if column.key in row.readonly else "normal"
                    ),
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
                    font=(FONT_FAMILY, 9),
                )
            widget.grid(
                row=0, column=column_index, padx=6, pady=4, sticky="ew"
            )
            frame.columnconfigure(column_index, minsize=column.pixels)
            if self._on_activate is not None and not column.editable:
                widget.bind(
                    "<Double-Button-1>", partial(self._activate, index - 1)
                )
                widget.configure(cursor="hand2")
            if self._on_select is not None and not column.editable:
                widget.bind(
                    "<Button-1>", partial(self._select, index - 1)
                )
                widget.configure(cursor="hand2")

    def _activate(self, index: int, _event: tk.Event) -> str:
        callback = self._on_activate
        if callback is not None and 0 <= index < len(self._rows):
            callback(index)
        return "break"

    def _select(self, index: int, _event: tk.Event) -> str:
        callback = self._on_select
        if callback is not None and 0 <= index < len(self._rows):
            callback(index)
        return "break"

    def _on_header_configure(self, event: tk.Event) -> None:
        height = max(24, int(event.height))
        if int(self._header_canvas.cget("height")) != height:
            self._header_canvas.configure(height=height)

    def _on_inner_configure(self, _event: tk.Event) -> None:
        self._sync_columns(self._canvas.winfo_width())

    def _on_canvas_configure(self, event: tk.Event) -> None:
        self._sync_columns(event.width)

    def _sync_columns(self, viewport: int | None = None) -> None:
        """Give the header and the rows one width and one scroll region.

        The rows ask for more width than the window on a wide table.  Both
        window items take the wider value and both canvases share it, so a
        horizontal scroll keeps every title exactly over its column.
        """
        width = max(
            viewport or 0,
            self._holder.winfo_reqwidth(),
            self._header_frame.winfo_reqwidth(),
        )
        width = max(width, 1)
        self._canvas.itemconfigure(self._window, width=width)
        self._header_canvas.itemconfigure(self._header_window, width=width)
        self._canvas.configure(
            scrollregion=(
                0,
                0,
                width,
                max(1, self._holder.winfo_reqheight()),
            )
        )
        # The header never scrolls vertically; only its x range matters.
        self._header_canvas.configure(scrollregion=(0, 0, width, 1))

    def _on_xview(self, *args: str) -> None:
        """Run one horizontal scrollbar command against both canvases."""
        self._canvas.xview(*args)
        self._header_canvas.xview(*args)

    def scroll_by(self, delta: int) -> None:
        """Scroll by a wheel ``delta``; the page scroller routes events here.

        ``ScrollTable`` no longer grabs the wheel on ``<Enter>``: a page-wide
        scroller owns it and decides whether the pointer is over a table or
        over the page itself.  Two ``bind_all`` handlers would cancel each
        other out.
        """
        if delta == 0:
            return
        step = int(-delta / 120) or (-1 if delta > 0 else 1)
        self._canvas.yview_scroll(step, "units")

    def scroll_x_by(self, delta: int) -> None:
        """Scroll sideways by a wheel ``delta`` (Shift+wheel)."""
        if delta == 0:
            return
        step = int(-delta / 120) or (-1 if delta > 0 else 1)
        self._canvas.xview_scroll(step, "units")
        self._header_canvas.xview_scroll(step, "units")


def _scroll_table_at(widget: tk.Misc | None) -> ScrollTable | None:
    """The nearest :class:`ScrollTable` ancestor of ``widget``, if any."""
    while widget is not None:
        if isinstance(widget, ScrollTable):
            return widget
        widget = getattr(widget, "master", None)
    return None


class PageScroller(tk.Frame):
    """One page, scrolled by a single vertical bar in the window frame.

    The page lives in a plain Frame that is moved inside a clipping viewport
    instead of in a Canvas window item.  On Windows a Canvas first blits its
    own pixels and then moves the embedded window, and while the thumb is
    dragged those two steps tear apart -- the page looks like it is painted at
    a low frame rate.  Moving one ordinary window keeps the page in step with
    the thumb.

    The bar hides itself while the page fits, so a short page still looks like
    a page and not like a broken control.  A wheel step is one line, and a
    page step is the viewport minus one line, so a click of the trough never
    scrolls past the visible text.  The mouse wheel is caught once, on the
    toplevel, because wheel events do not bubble from a child widget to its
    parent in Tk.  The handler sends the event to the :class:`ScrollTable`
    under the pointer when there is one, and otherwise scrolls the page --
    but only while the pointer is over the page.
    """

    #: Pixels per wheel notch, scrollbar arrow, or unit of scrolling.
    STEP = 24

    def __init__(
        self,
        master: tk.Misc,
        *,
        theme: Theme,
        background: str | None = None,
    ) -> None:
        bg = background or theme.window_bg
        super().__init__(master, background=bg)
        self.theme = theme
        self._offset = 0

        self.viewport = tk.Frame(
            self, background=bg, highlightthickness=0, borderwidth=0
        )
        self.scrollbar = ttk.Scrollbar(
            self, orient="vertical", command=self._on_command
        )
        self.viewport.grid(row=0, column=0, sticky="nsew")
        self.scrollbar.grid(row=0, column=1, sticky="ns")
        self.rowconfigure(0, weight=1)
        self.columnconfigure(0, weight=1)

        self.body = ttk.Frame(self.viewport)
        self.body.columnconfigure(0, weight=1)
        self.body.place(x=0, y=0, relwidth=1)
        # The window gradient runs behind everything, but the viewport is an
        # opaque frame: a page shorter than the window would leave a flat
        # strip under it.  Painting the same glow on the viewport keeps the
        # common background continuous and lets it show in the gaps between
        # the cards.
        self._backdrop = GradientCanvas(
            self.viewport, theme=theme, window_aligned=True
        )
        self._backdrop.place(x=0, y=0, relwidth=1, relheight=1)
        self._backdrop.tk.call("lower", str(self._backdrop))
        self.body.bind("<Configure>", self._on_body_configure)
        self.viewport.bind("<Configure>", self._on_viewport_configure)
        #: On the toplevel: every descendant has the toplevel in its bindtags.
        self.winfo_toplevel().bind("<MouseWheel>", self._on_mousewheel, add="+")
        self.winfo_toplevel().bind(
            "<Shift-MouseWheel>", self._on_mousewheel, add="+"
        )
        self.bind("<Destroy>", self._on_destroy)
        self._scrollbar_visible = True
        self._visibility_job: str | None = None

    # -- public ---------------------------------------------------------- #

    @property
    def offset(self) -> int:
        """How far the page is scrolled down, in pixels."""
        return self._offset

    @property
    def max_offset(self) -> int:
        """The lowest scroll position the current content allows."""
        return self._max_offset()

    def scroll_to_top(self) -> None:
        self._scroll_to(0)

    def scroll_by(self, delta: int) -> None:
        if delta == 0:
            return
        step = int(-delta / 120) or (-1 if delta > 0 else 1)
        self._scroll_to(self._offset + step * self.STEP)

    # -- internals ------------------------------------------------------- #

    def _on_destroy(self, event: tk.Event) -> None:
        if event.widget is not self:
            return
        if self._visibility_job is not None:
            try:
                self.after_cancel(self._visibility_job)
            except tk.TclError:
                pass
            self._visibility_job = None
        try:
            self.winfo_toplevel().unbind("<MouseWheel>")
        except tk.TclError:
            pass

    def _owns(self, widget: tk.Misc | None) -> bool:
        while widget is not None:
            if widget is self:
                return True
            widget = getattr(widget, "master", None)
        return False

    def _on_mousewheel(self, event: tk.Event) -> None:
        try:
            if not self.winfo_exists():
                return
            widget = self.winfo_containing(event.x_root, event.y_root)
        except (KeyError, tk.TclError):
            return
        if widget is None:
            return
        table = _scroll_table_at(widget)
        state = event.state
        shift = isinstance(state, int) and bool(state & 0x0001)
        if table is not None:
            if shift:  # Shift: a wide table moves sideways
                table.scroll_x_by(event.delta)
            else:
                table.scroll_by(event.delta)
            return
        if self._owns(widget):
            self.scroll_by(event.delta)

    def _on_command(self, *args: object) -> None:
        """Translate the scrollbar protocol into a pixel offset."""
        if not args:
            return
        action = str(args[0])
        if action == "moveto" and len(args) > 1:
            content = max(1, self.body.winfo_reqheight())
            self._scroll_to(float(str(args[1])) * content)
        elif action == "scroll" and len(args) > 1:
            # ``ttk.Scrollbar`` sends fractional amounts such as ``3.0`` when
            # the wheel turns over the bar itself; ``int("3.0")`` used to
            # raise here and the error dialog interrupted the scroll.
            amount = int(round(float(str(args[1]))))
            what = str(args[2]) if len(args) > 2 else "units"
            visible = self.viewport.winfo_height()
            step = self.STEP
            if what == "pages":
                step = max(self.STEP, visible - self.STEP)
            self._scroll_to(self._offset + amount * step)

    def _max_offset(self) -> int:
        return max(0, self.body.winfo_reqheight() - self.viewport.winfo_height())

    def _scroll_to(self, offset: float) -> None:
        value = int(min(max(round(offset), 0), self._max_offset()))
        if value != self._offset:
            self._offset = value
            self.body.place_configure(y=-value)
            self._repaint_page_backdrops()
        self._update_thumb()
        # Showing or hiding the bar resizes the viewport, so it must never
        # happen inside the geometry pass that is currently running: the grid
        # manager would re-enter and leave the viewport unmapped, and a page
        # that never gets mapped can never grow its cards again.
        self._schedule_visibility()

    def _repaint_page_backdrops(self) -> None:
        """Re-anchor the page glow to the window after the page moved.

        The page paints the same board as the root and the viewport, with the
        ramp measured against the toplevel.  When the body scrolls the canvas
        moves with it, so without a repaint the glow would travel up with the
        content while the margins around it stayed put.
        """
        for backdrop in self._window_backdrops(self.body):
            if backdrop.winfo_ismapped():
                backdrop.refresh()

    @classmethod
    def _window_backdrops(cls, widget: tk.Misc) -> Iterator[GradientCanvas]:
        for child in widget.winfo_children():
            if (
                isinstance(child, GradientCanvas)
                and child._window_aligned
            ):
                yield child
            yield from cls._window_backdrops(child)

    def _update_thumb(self) -> None:
        content = max(1, self.body.winfo_reqheight())
        visible = max(1, self.viewport.winfo_height())
        if content <= visible:
            first, last = 0.0, 1.0
        else:
            first = self._offset / content
            last = min(1.0, (self._offset + visible) / content)
        self.scrollbar.set(first, last)

    def _schedule_visibility(self) -> None:
        if self._visibility_job is None:
            self._visibility_job = self.after_idle(self._apply_visibility)

    def _apply_visibility(self) -> None:
        self._visibility_job = None
        try:
            if not self.winfo_exists():
                return
        except tk.TclError:
            return
        needs_bar = self._max_offset() > 0
        if needs_bar == self._scrollbar_visible:
            return
        if needs_bar:
            self.scrollbar.grid()
        else:
            self.scrollbar.grid_remove()
        self._scrollbar_visible = needs_bar

    def _on_body_configure(self, _event: tk.Event) -> None:
        # The content can grow or shrink after a reflow; the offset must stay
        # inside the new range, and the thumb must follow the new fractions.
        self._scroll_to(self._offset)

    def _on_viewport_configure(self, _event: tk.Event) -> None:
        self._scroll_to(self._offset)


class RingGauge(tk.Canvas):
    """A circular percentage gauge with a gradient arc and a soft halo.

    The reference dashboard shows completion as a ring rather than only as a
    bar.  Tk has no arc gradient, so the ring is drawn as short arc segments
    whose colour is sampled from :attr:`Theme.progress_start_fg` to
    :attr:`Theme.progress_end_fg`; a wider, dimmed arc underneath is the glow.
    """

    def __init__(
        self,
        master: tk.Misc,
        *,
        theme: Theme,
        size: int = 108,
        thickness: int = 9,
        caption: str = "ГОТОВО",
    ) -> None:
        super().__init__(
            master,
            width=size,
            height=size,
            background=theme.panel_bg,
            highlightthickness=0,
            borderwidth=0,
        )
        self.theme = theme
        self._size = size
        self._thickness = thickness
        self._caption = caption
        self._fraction = 0.0
        self._value = "—"
        self.bind("<Configure>", lambda _event: self._redraw())
        self._redraw()

    @property
    def fraction(self) -> float:
        return self._fraction

    def show(self, fraction: float, value_text: str) -> None:
        self._fraction = min(1.0, max(0.0, fraction))
        self._value = value_text
        self._redraw()

    def clear(self) -> None:
        self._fraction = 0.0
        self._value = "—"
        self._redraw()

    def _redraw(self) -> None:
        self.delete("all")
        size = max(40, self.winfo_width() if self.winfo_width() > 1 else self._size)
        thickness = self._thickness
        pad = thickness / 2 + 7
        box = (pad, pad, size - pad, size - pad)
        fraction = self._fraction

        if fraction > 0:
            halo = _blend_colour(
                self.theme.panel_bg, self.theme.progress_end_fg, 0.17
            )
            self.create_arc(
                *box,
                start=90,
                extent=-360 * fraction,
                style="arc",
                outline=halo,
                width=thickness + 9,
                tags="gauge-halo",
            )
        self.create_arc(
            *box,
            start=90,
            extent=-359.9,
            style="arc",
            outline=self.theme.progress_track_bg,
            width=thickness,
            tags="gauge-track",
        )
        if fraction > 0:
            extent = -360 * fraction
            segments = max(1, int(abs(extent) / 2.5))
            for index in range(segments):
                start = 90 + extent * index / segments
                end = 90 + extent * (index + 1) / segments
                self.create_arc(
                    *box,
                    start=start,
                    extent=(end - start) - 0.4,
                    style="arc",
                    outline=_blend_colour(
                        self.theme.progress_start_fg,
                        self.theme.progress_end_fg,
                        index / max(1, segments - 1),
                    ),
                    width=thickness,
                    tags="gauge-fill",
                )
            # Round caps: an arc ends flat, while the reference ring ends in
            # small circles.  They sit on the arc's centre line at both ends.
            radius = (size - 2 * pad) / 2
            centre = size / 2
            cap = thickness / 2
            for angle, colour in (
                (90, self.theme.progress_start_fg),
                (90 + extent, self.theme.progress_end_fg),
            ):
                radians = math.radians(angle)
                x = centre + radius * math.cos(radians)
                y = centre - radius * math.sin(radians)
                self.create_oval(
                    x - cap,
                    y - cap,
                    x + cap,
                    y + cap,
                    fill=colour,
                    outline="",
                    tags="gauge-cap",
                )

        self.create_text(
            size / 2,
            size / 2 - 4,
            text=self._value,
            fill=self.theme.accent_fg,
            font=(DISPLAY_FONT_FAMILY, max(13, size // 5), "bold"),
            tags="gauge-value",
        )
        self.create_text(
            size / 2,
            size / 2 + 16,
            text=self._caption,
            fill=self.theme.muted_fg,
            font=(DISPLAY_FONT_FAMILY, 7, "bold"),
            tags="gauge-caption",
        )


class ProgressCard(RoundedFrame):
    """A dashboard-style card: title, big number, blue-purple bar, two text lines.

    It is the same shape as the "Готовность этапа" card of the live status
    board, so the window and the board read alike: a dimmed caption, a large
    accent number, a filled bar and a line of supporting numbers.  Everything is
    painted from :class:`Theme`; no colour is hardcoded here.
    """

    def __init__(
        self,
        master: tk.Misc,
        *,
        title: str = "Текущий маршрут",
        theme: Theme | None = None,
    ) -> None:
        palette = theme or get_theme("light")
        # The board behind this card is the same glow that every other card
        # sits on, so its own canvas has to paint that ramp: without it the
        # four corners outside the rounded outline show a flat square of the
        # window colour and look torn out of the background.
        super().__init__(master, theme=palette, radius=20, padding=10, glow=True)
        self.theme = palette
        self._fraction = 0.0
        self._value = "—"
        self._bar_height = 10

        self.content.columnconfigure(0, weight=1)
        self.content.columnconfigure(1, weight=0)

        tk.Label(
            self.content,
            text=title.upper(),
            background=palette.panel_bg,
            foreground=palette.muted_fg,
            font=(DISPLAY_FONT_FAMILY, 9, "bold"),
            anchor="w",
        ).grid(
            row=0, column=0, columnspan=2, sticky="w", padx=(8, 0), pady=(4, 0)
        )

        #: Where the tab puts its own controls (a hop selector, for instance).
        #: The block hangs off the left edge of the card, under the title, with
        #: the same inset as the bar below it.
        self.controls = tk.Frame(self.content, background=palette.panel_bg)
        self.controls.grid(
            row=1, column=0, columnspan=2, sticky="w", padx=(8, 8), pady=(6, 0)
        )

        self._value_label = tk.Label(
            self.content,
            text=self._value,
            background=palette.panel_bg,
            foreground=palette.accent_fg,
            font=(DISPLAY_FONT_FAMILY, 34, "bold"),
            anchor="sw",
        )
        self._value_label.grid(
            row=2, column=0, sticky="sw", padx=(8, 0)
        )

        self._gauge = RingGauge(
            self.content,
            theme=palette,
            size=108,
            thickness=9,
            caption="ГОТОВО",
        )
        self._gauge.grid(
            row=2,
            column=1,
            rowspan=2,
            sticky="e",
            padx=(4, 8),
            pady=(2, 0),
        )

        self._bar = tk.Canvas(
            self.content,
            height=self._bar_height,
            background=palette.panel_bg,
            highlightthickness=0,
            borderwidth=0,
        )
        self._bar.grid(
            row=3,
            column=0,
            sticky="ew",
            padx=(8, 8),
            pady=(6, 0),
        )
        self._bar.bind("<Configure>", lambda _event: self._redraw_bar())

        self._detail_label = tk.Label(
            self.content,
            text="Маршрут не рассчитан",
            background=palette.panel_bg,
            foreground=palette.text_fg,
            font=(FONT_FAMILY, 10),
            anchor="w",
        )
        self._detail_label.grid(
            row=4,
            column=0,
            columnspan=2,
            sticky="ew",
            padx=(8, 8),
            pady=(8, 0),
        )

        self._stats_label = tk.Label(
            self.content,
            text="",
            background=palette.panel_bg,
            foreground=palette.muted_fg,
            font=(FONT_FAMILY, 9),
            anchor="w",
        )
        self._stats_label.grid(
            row=5,
            column=0,
            columnspan=2,
            sticky="ew",
            padx=(8, 8),
            pady=(0, 4),
        )

    # -- public ---------------------------------------------------------- #

    def show(
        self,
        *,
        fraction: float,
        value_text: str,
        detail: str,
        stats: str = "",
    ) -> None:
        self._fraction = min(1.0, max(0.0, fraction))
        self._value = value_text
        self._value_label.configure(text=value_text)
        self._gauge.show(self._fraction, value_text)
        self._detail_label.configure(text=detail)
        self._stats_label.configure(text=stats)
        self._redraw_bar()

    def clear(self, detail: str = "Маршрут не рассчитан", stats: str = "") -> None:
        self._fraction = 0.0
        self._value = "—"
        self._value_label.configure(text=self._value)
        self._gauge.clear()
        self._detail_label.configure(text=detail)
        self._stats_label.configure(text=stats)
        self._redraw_bar()

    @property
    def value_text(self) -> str:
        return self._value

    @property
    def detail_text(self) -> str:
        return str(self._detail_label.cget("text"))

    @property
    def stats_text(self) -> str:
        return str(self._stats_label.cget("text"))

    @property
    def fraction(self) -> float:
        return self._fraction

    # -- internals ------------------------------------------------------- #

    def _redraw_bar(self) -> None:
        self._bar.delete("all")
        width = self._bar.winfo_width()
        if width <= 1:
            return
        height = self._bar_height
        self._bar.create_polygon(
            _rounded_points(0, 0, width, height, height / 2),
            smooth=True,
            splinesteps=24,
            fill=self.theme.progress_track_bg,
            outline="",
            tags="track",
        )
        filled = min(width, int(round(width * self._fraction)))
        if filled <= 0:
            return

        # The reference bar is a thin capsule inset one pixel inside the track:
        # an eight-pixel gradient fill in a ten-pixel slot.  Tk has no gradient
        # primitive, so the body is one one-pixel column per x; the round caps
        # are solid samples of the same gradient at their ends.
        top = 1
        fill_height = height - 2
        radius = fill_height / 2
        filled = max(filled, fill_height)
        if filled <= fill_height:
            colour = _blend_colour(
                self.theme.progress_start_fg,
                self.theme.progress_end_fg,
                0.5,
            )
            self._bar.create_oval(
                0,
                top,
                filled,
                top + fill_height,
                fill=colour,
                outline="",
                tags="fill",
            )
            return

        for x in range(int(radius), int(filled - radius) + 1):
            self._bar.create_line(
                x + 0.5,
                top,
                x + 0.5,
                top + fill_height,
                fill=_blend_colour(
                    self.theme.progress_start_fg,
                    self.theme.progress_end_fg,
                    x / max(1, filled - 1),
                ),
                width=1,
                tags="fill",
            )
        self._bar.create_oval(
            0,
            top,
            2 * radius,
            top + fill_height,
            fill=self.theme.progress_start_fg,
            outline="",
            tags="fill",
        )
        self._bar.create_oval(
            filled - 2 * radius,
            top,
            filled,
            top + fill_height,
            fill=self.theme.progress_end_fg,
            outline="",
            tags="fill",
        )


class ProgressLine(tk.Frame):
    """A one-line progress readout: a caption and a thin blue capsule.

    The big card at the bottom of the page shows the *route* progress -- where
    the ship is between two waypoints.  This one shows the *calculation*
    progress, and it lives next to the button that started the calculation:
    the footer of the results card is below the fold on a 1080p screen, so a
    status put there is a status nobody sees.

    The bar is determinate while the planner reports counters, and a moving
    capsule while it waits for one blocking answer (Spansh plotting a route can
    take a minute).  A still bar at zero would read as "stuck".
    """

    _BAR_HEIGHT = 6
    _PULSE_WIDTH = 0.22
    _TICK_MS = 40

    def __init__(
        self,
        master: tk.Misc,
        *,
        theme: Theme | None = None,
    ) -> None:
        palette = theme or get_theme("light")
        super().__init__(master, background=palette.panel_bg)
        self.theme = palette
        self._fraction: float | None = 0.0
        self._message = ""
        self._seconds: float | None = None
        self._pulse = 0.0
        self._tick_id: str | None = None

        self.columnconfigure(0, weight=1)
        self._caption = tk.Label(
            self,
            text="",
            background=palette.panel_bg,
            foreground=palette.text_fg,
            font=(FONT_FAMILY, 9),
            anchor="w",
        )
        self._caption.grid(row=0, column=0, sticky="ew")

        self._bar = tk.Canvas(
            self,
            height=self._BAR_HEIGHT,
            background=palette.panel_bg,
            highlightthickness=0,
            borderwidth=0,
        )
        self._bar.grid(row=1, column=0, sticky="ew", pady=(3, 0))
        self._bar.bind("<Configure>", lambda _event: self._redraw())

    # -- public ---------------------------------------------------------- #

    def show(self, fraction: float | None, message: str) -> None:
        """Show the line; ``fraction=None`` means "waiting, no estimate yet"."""
        self._fraction = None if fraction is None else min(1.0, max(0.0, fraction))
        self._message = message
        self._render_caption()
        self._ensure_animation()
        self._redraw()

    def tick(self, seconds: float) -> None:
        """Update the elapsed part without touching the last message."""
        self._seconds = seconds
        self._render_caption()

    def reset(self) -> None:
        """Hide the line and stop the animation."""
        self._stop_animation()
        self._fraction = 0.0
        self._message = ""
        self._seconds = None
        self._caption.configure(text="")
        self._bar.delete("all")
        self.grid_remove()

    def ensure_visible(self) -> None:
        self.grid()

    @property
    def caption_text(self) -> str:
        return str(self._caption.cget("text"))

    @property
    def fraction(self) -> float | None:
        return self._fraction

    # -- internals ------------------------------------------------------- #

    def _render_caption(self) -> None:
        suffix = f" · {self._seconds:.0f} с" if self._seconds is not None else ""
        self._caption.configure(text=f"{self._message}{suffix}")

    def _ensure_animation(self) -> None:
        if self._fraction is None and self._tick_id is None:
            self._tick_id = self.after(self._TICK_MS, self._animate)
        elif self._fraction is not None:
            self._stop_animation()

    def _stop_animation(self) -> None:
        if self._tick_id is not None:
            try:
                self.after_cancel(self._tick_id)
            except tk.TclError:
                pass
            self._tick_id = None

    def _animate(self) -> None:
        self._tick_id = None
        if self._fraction is not None:
            return
        self._pulse = (self._pulse + 0.02) % 1.0
        self._redraw()
        self._tick_id = self.after(self._TICK_MS, self._animate)

    def _redraw(self) -> None:
        self._bar.delete("all")
        width = self._bar.winfo_width()
        if width <= 1:
            return
        height = self._BAR_HEIGHT
        self._bar.create_polygon(
            _rounded_points(0, 0, width, height, height / 2),
            smooth=True,
            splinesteps=16,
            fill=self.theme.progress_track_bg,
            outline="",
            tags="track",
        )

        if self._fraction is None:
            # A capsule sliding along the track: the same gradient, no promise
            # about how much is left.
            band = max(height * 2.0, width * self._PULSE_WIDTH)
            left = self._pulse * (width - band)
            right = left + band
        else:
            right = min(float(width), width * self._fraction)
            if right <= 0:
                return
            right = max(right, float(height))
            left = 0.0

        # Same construction as the big bar: a one-pixel column per x gives the
        # gradient, and two solid caps round it off.
        radius = height / 2
        body_left = int(round(left + radius))
        body_right = int(round(right - radius))
        start_colour = self.theme.progress_start_fg
        end_colour = self.theme.progress_end_fg
        for x in range(body_left, body_right + 1):
            self._bar.create_line(
                x + 0.5,
                0,
                x + 0.5,
                height,
                fill=_blend_colour(
                    start_colour,
                    end_colour,
                    (x - body_left) / max(1, body_right - body_left),
                ),
                width=1,
                tags="fill",
            )
        self._bar.create_oval(
            left,
            0,
            left + height,
            height,
            fill=start_colour,
            outline="",
            tags="fill",
        )
        self._bar.create_oval(
            right - height,
            0,
            right,
            height,
            fill=end_colour,
            outline="",
            tags="fill",
        )


class RoundedButton(tk.Canvas):
    """A small rounded Canvas button, used for the command-panel menu.

    ttk buttons cannot have a border radius, so the header's hamburger is a
    Canvas polygon with a text glyph.  It keeps the same hover/active colours
    as the other buttons.
    """

    def __init__(
        self,
        master: tk.Misc,
        *,
        text: str,
        command: Callable[[], None],
        theme: Theme,
        width: int = 46,
        height: int = 38,
        radius: int = 11,
        font: tuple[str, int] | tuple[str, int, str] = ("Segoe UI Symbol", 16),
        accent: bool = False,
        background: str | None = None,
        glow: bool = False,
    ) -> None:
        super().__init__(
            master,
            width=width,
            height=height,
            background=background or theme.window_bg,
            highlightthickness=0,
            borderwidth=0,
            cursor="hand2",
        )
        self.theme = theme
        self._glow = glow
        self._text = text
        self._command = command
        self._width = width
        self._height = height
        self._radius = radius
        self._font = font
        self._accent = accent
        self._hover = False
        self._state = "normal"
        self.bind("<Configure>", lambda _event: self._redraw())
        self.bind("<Enter>", lambda _event: self._set_hover(True))
        self.bind("<Leave>", lambda _event: self._set_hover(False))
        self.bind("<Button-1>", self._on_click)
        self._redraw()

    def set_state(self, state: str) -> None:
        self._state = state
        self.configure(cursor="hand2" if state == "normal" else "arrow")
        self._redraw()

    def invoke(self) -> None:
        if self._state == "normal":
            self._command()

    def _set_hover(self, hover: bool) -> None:
        self._hover = hover
        self._redraw()

    def _on_click(self, _event: tk.Event) -> None:
        self.invoke()

    def _redraw(self) -> None:
        self.delete("all")
        width = max(2, self.winfo_width() if self.winfo_width() > 1 else self._width)
        height = max(2, self.winfo_height() if self.winfo_height() > 1 else self._height)
        if self._glow:
            paint_glow(
                self,
                width,
                height,
                center=self.theme.gradient_center_bg,
                corner=self.theme.gradient_corner_bg,
                warm=self.theme.gradient_warm_bg,
                window_aligned=True,
                tag="glow",
            )
        if self._state != "normal":
            fill = self.theme.window_bg
            fg = self.theme.muted_fg
        elif self._accent:
            fill = self.theme.row_highlight_bg
            fg = self.theme.accent_fg
        elif self._hover:
            fill = self.theme.button_active_bg
            fg = self.theme.accent_fg
        else:
            fill = self.theme.button_bg
            fg = self.theme.text_fg
        self.create_polygon(
            _rounded_points(1, 1, width - 1, height - 1, self._radius),
            smooth=True,
            splinesteps=28,
            fill=fill,
            outline=self.theme.field_border_fg,
            width=1,
        )
        self.create_text(
            width / 2,
            height / 2 + 1,
            text=self._text,
            fill=fg,
            font=self._font,
        )
        if self._glow:
            self.tag_lower("glow")


class _NavButton(tk.Canvas):
    """One icon-and-label entry of the persistent left navigation rail."""

    def __init__(
        self,
        master: tk.Misc,
        *,
        theme: Theme,
        glyph: str,
        label: str,
        command: Callable[[], None],
    ) -> None:
        super().__init__(
            master,
            width=66,
            height=58,
            background=theme.window_bg,
            highlightthickness=0,
            borderwidth=0,
            cursor="hand2",
        )
        self.theme = theme
        self.glyph = glyph
        self.label = label
        self._command = command
        self._active = False
        self._hover = False
        self.bind("<Configure>", lambda _event: self._redraw())
        self.bind("<Enter>", lambda _event: self._set_hover(True))
        self.bind("<Leave>", lambda _event: self._set_hover(False))
        self.bind("<Button-1>", lambda _event: self._command())
        self._redraw()

    def set_active(self, active: bool) -> None:
        self._active = active
        self._redraw()

    def _set_hover(self, hover: bool) -> None:
        self._hover = hover
        self._redraw()

    def _redraw(self) -> None:
        self.delete("all")
        width = max(2, self.winfo_width() if self.winfo_width() > 1 else 66)
        height = max(2, self.winfo_height() if self.winfo_height() > 1 else 58)
        paint_glow(
            self,
            width,
            height,
            center=self.theme.gradient_center_bg,
            corner=self.theme.gradient_corner_bg,
            warm=self.theme.gradient_warm_bg,
            window_aligned=True,
            tag="glow",
        )
        if self._active or self._hover:
            fill = (
                self.theme.row_highlight_bg
                if self._active
                else self.theme.button_active_bg
            )
            outline = (
                self.theme.accent_fg
                if self._active
                else self.theme.border_fg
            )
            self.create_polygon(
                _rounded_points(1, 1, width - 1, height - 1, 12),
                smooth=True,
                splinesteps=28,
                fill=fill,
                outline=outline,
                width=1,
            )
        colour = (
            self.theme.accent_fg
            if self._active or self._hover
            else self.theme.muted_fg
        )
        self.create_text(
            width / 2,
            19,
            text=self.glyph,
            fill=colour,
            font=("Segoe UI Symbol", 16),
        )
        self.create_text(
            width / 2,
            43,
            text=self.label,
            fill=colour,
            font=(DISPLAY_FONT_FAMILY, 7, "bold"),
        )
        self.tag_lower("glow")


class NavigationRail(tk.Frame):
    """Persistent left icon rail: the dashboard's primary navigation.

    The rail is intentionally narrow and lives directly on the shared board:
    its buttons paint the same window-aligned glow as the page, so the active
    item reads as a raised blue tile instead of a rectangle cut out of the
    background.  The top-level dropdown menu still exists for keyboard users
    (F10) and for windows too narrow to show the rail comfortably.
    """

    def __init__(
        self,
        master: tk.Misc,
        *,
        theme: Theme,
        items: Sequence[NavEntry],
        on_select: Callable[[str], None],
        active: str = "",
    ) -> None:
        super().__init__(
            master,
            width=86,
            background=theme.window_bg,
            highlightthickness=0,
            borderwidth=0,
        )
        self.theme = theme
        self.items = tuple(items)
        self._on_select = on_select
        self._active = ""
        self.pack_propagate(False)
        self._backdrop = add_backdrop(self, theme)
        self.buttons: dict[str, _NavButton] = {}
        for index, item in enumerate(self.items):
            button = _NavButton(
                self,
                theme=theme,
                glyph=item.glyph,
                label=item.label,
                command=partial(self._select, item.key),
            )
            button.pack(pady=(12 if index == 0 else 2, 2))
            self.buttons[item.key] = button
        self.set_active(active or (self.items[0].key if self.items else ""))

    @property
    def active(self) -> str:
        return self._active

    def _select(self, key: str) -> None:
        self.set_active(key)
        self._on_select(key)

    def set_active(self, key: str) -> None:
        self._active = key
        for item_key, button in self.buttons.items():
            button.set_active(item_key == key)


@dataclass(frozen=True)
class NavEntry:
    """One destination of :class:`NavigationRail`."""

    key: str
    glyph: str
    label: str


class _CardTab(tk.Canvas):
    """One rounded tab of :class:`CardTabs`.

    ``ttk.Notebook`` paints a clam bevel: a near-white highlight along the top
    of every tab and a dotted focus ring inside the selected one.  Neither
    belongs to this palette, and a ttk tab cannot be rounded, so each tab is a
    Canvas pill in the colours of an input field.
    """

    def __init__(
        self,
        master: tk.Misc,
        *,
        theme: Theme,
        text: str,
        command: Callable[[], None],
        font: tuple[str, int] | tuple[str, int, str] = (FONT_FAMILY, 9),
    ) -> None:
        measured = tkfont.Font(root=master, font=font).measure(text)
        width = measured + 30
        height = 30
        super().__init__(
            master,
            width=width,
            height=height,
            background=theme.panel_bg,
            highlightthickness=0,
            borderwidth=0,
            cursor="hand2",
        )
        self.theme = theme
        self._text = text
        self._command = command
        self._font = font
        self._width = width
        self._height = height
        self._selected = False
        self._hover = False
        self.bind("<Configure>", lambda _event: self._redraw())
        self.bind("<Enter>", lambda _event: self._set_hover(True))
        self.bind("<Leave>", lambda _event: self._set_hover(False))
        self.bind("<Button-1>", lambda _event: self._command())
        self._redraw()

    def set_selected(self, selected: bool) -> None:
        self._selected = selected
        self._redraw()

    def _set_hover(self, hover: bool) -> None:
        self._hover = hover
        self._redraw()

    def _redraw(self) -> None:
        self.delete("all")
        width = max(
            2, self.winfo_width() if self.winfo_width() > 1 else self._width
        )
        height = max(
            2, self.winfo_height() if self.winfo_height() > 1 else self._height
        )
        if self._selected:
            fill = self.theme.row_highlight_bg
        elif self._hover:
            fill = self.theme.button_active_bg
        else:
            fill = self.theme.header_bg
        colour = (
            self.theme.accent_fg
            if self._selected or self._hover
            else self.theme.muted_fg
        )
        self.create_polygon(
            _rounded_points(1, 1, width - 1, height - 1, 9),
            smooth=True,
            splinesteps=28,
            fill=fill,
            outline=self.theme.field_border_fg,
            width=1,
        )
        self.create_text(
            width / 2,
            height / 2 + 1,
            text=self._text,
            fill=colour,
            font=self._font,
        )


class CardTabs(tk.Frame):
    """Rounded tabs with stacked pages, replacing ``ttk.Notebook``.

    ``add`` takes a page that was created with this widget as its master; the
    strip keeps one page mapped and hides the rest, so the API reads like the
    ttk notebook it replaced.
    """

    def __init__(self, master: tk.Misc, *, theme: Theme | None = None) -> None:
        palette = theme or get_theme("light")
        super().__init__(master, background=palette.panel_bg)
        self.theme = palette
        self._bar = tk.Frame(self, background=palette.panel_bg)
        self._bar.grid(row=0, column=0, sticky="w")
        self.rowconfigure(1, weight=1)
        self.columnconfigure(0, weight=1)
        self._tabs: list[tuple[_CardTab, tk.Widget]] = []

    def add(self, page: tk.Widget, *, text: str) -> None:
        index = len(self._tabs)
        tab = _CardTab(
            self._bar,
            theme=self.theme,
            text=text,
            command=partial(self.select, index),
        )
        tab.grid(row=0, column=index, padx=(0, 6))
        page.grid(row=1, column=0, sticky="nsew")
        page.grid_remove()
        self._tabs.append((tab, page))
        if index == 0:
            self.select(0)

    def select(self, index: int) -> None:
        if not 0 <= index < len(self._tabs):
            return
        for position, (tab, page) in enumerate(self._tabs):
            selected = position == index
            tab.set_selected(selected)
            if selected:
                page.grid()
            else:
                page.grid_remove()


class _MenuRow(tk.Canvas):
    """One row of the system menu: a thin rounded frame, like a card.

    Tk's native menu draws flat text items and cannot give an item its own
    border, so the dropdown is built from Canvas rows instead.
    """

    def __init__(
        self,
        master: tk.Misc,
        *,
        theme: Theme,
        text: str,
        command: Callable[[], None] | None = None,
    ) -> None:
        super().__init__(
            master,
            height=28 if command is not None else 22,
            background=theme.panel_bg,
            highlightthickness=0,
            borderwidth=0,
            cursor="hand2" if command is not None else "arrow",
        )
        self.theme = theme
        self._text = text
        self._command = command
        self._hover = False
        self.bind("<Configure>", lambda _event: self._redraw())
        if command is not None:
            self.bind("<Enter>", lambda _event: self._set_hover(True))
            self.bind("<Leave>", lambda _event: self._set_hover(False))
            self.bind("<Button-1>", lambda _event: self.invoke())
        self._redraw()

    def invoke(self) -> None:
        if self._command is not None:
            self._command()

    def _set_hover(self, hover: bool) -> None:
        self._hover = hover
        self._redraw()

    def _redraw(self) -> None:
        self.delete("all")
        width = max(2, self.winfo_width() if self.winfo_width() > 1 else 180)
        height = max(2, self.winfo_height() if self.winfo_height() > 1 else 28)
        if self._command is None:
            self.create_text(
                8,
                height / 2,
                text=self._text,
                anchor="w",
                fill=self.theme.accent_fg,
                font=(DISPLAY_FONT_FAMILY, 8, "bold"),
            )
            return
        fill = (
            self.theme.row_highlight_bg if self._hover else self.theme.button_bg
        )
        self.create_polygon(
            _rounded_points(1, 1, width - 1, height - 1, 8),
            smooth=True,
            splinesteps=24,
            fill=fill,
            outline=self.theme.field_border_fg,
            width=1,
        )
        self.create_text(
            11,
            height / 2,
            text=self._text,
            anchor="w",
            fill=self.theme.accent_fg if self._hover else self.theme.text_fg,
            font=(FONT_FAMILY, 9),
        )


class SystemMenu:
    """The themed dropdown behind the keyboard system menu.

    A ``tk.Menu`` cannot draw a border around a single item, and its edge is
    the OS default.  This popup is a borderless Toplevel with a one-pixel
    accent edge and rows that look like the cards of the route page.  A fresh
    window is built on every open, so a theme switch never leaves stale
    colours behind.
    """

    def __init__(
        self,
        master: tk.Misc,
        *,
        theme: Theme,
        heading: str,
        items: Sequence[tuple[str | None, Callable[[], None] | None]],
        width: int = 216,
    ) -> None:
        self._master = master
        self.theme = theme
        self.heading = heading
        self._items = tuple(items)
        self._width = width
        self._window: tk.Toplevel | None = None

    @property
    def labels(self) -> tuple[str, ...]:
        return tuple(label for label, _command in self._items if label)

    @property
    def is_open(self) -> bool:
        window = self._window
        if window is None:
            return False
        try:
            return bool(window.winfo_exists())
        except tk.TclError:
            return False

    def toggle(self, anchor: tk.Misc) -> None:
        if self.is_open:
            self.close()
            return
        self.open(anchor)

    def open(self, anchor: tk.Misc) -> None:
        self.close()
        theme = self.theme
        # A one-pixel accent edge, like an input field: no OS border, no
        # drop shadow, no thick grey frame.
        window = tk.Toplevel(self._master, background=theme.field_border_fg)
        window.overrideredirect(True)
        apply_window_alpha(window, POPUP_ALPHA)
        self._window = window
        shell = tk.Frame(window, background=theme.panel_bg)
        shell.pack(fill="both", expand=True, padx=1, pady=1)

        _MenuRow(shell, theme=theme, text=self.heading.upper()).pack(
            fill="x", padx=6, pady=(6, 2)
        )
        for label, command in self._items:
            if label is None:
                tk.Frame(
                    shell, height=1, background=theme.border_fg
                ).pack(fill="x", padx=12, pady=4)
                continue
            row = _MenuRow(
                shell,
                theme=theme,
                text=label,
                command=(
                    partial(self._activate, command)
                    if command is not None
                    else None
                ),
            )
            row.pack(fill="x", padx=6, pady=1)
        tk.Frame(shell, height=4, background=theme.panel_bg).pack(fill="x")

        window.update_idletasks()
        height = max(1, window.winfo_reqheight())
        x = anchor.winfo_rootx()
        y = anchor.winfo_rooty() + anchor.winfo_height() + 4
        x = max(0, min(x, window.winfo_screenwidth() - self._width - 8))
        y = max(0, min(y, window.winfo_screenheight() - height - 8))
        window.geometry(f"{self._width}x{height}+{x}+{y}")

        window.bind("<Button-1>", self._on_click)
        window.bind("<Escape>", lambda _event: self.close())
        window.bind("<FocusOut>", lambda _event: self.close())
        try:
            window.grab_set()
            window.focus_force()
        except tk.TclError:
            pass

    def close(self) -> None:
        window, self._window = self._window, None
        if window is None:
            return
        try:
            window.grab_release()
        except tk.TclError:
            pass
        try:
            window.destroy()
        except tk.TclError:
            pass

    def _activate(self, command: Callable[[], None] | None) -> None:
        self.close()
        if command is not None:
            command()

    def _on_click(self, event: tk.Event) -> None:
        window = self._window
        if window is None:
            return
        left, top = window.winfo_rootx(), window.winfo_rooty()
        inside = (
            left <= event.x_root <= left + window.winfo_width()
            and top <= event.y_root <= top + window.winfo_height()
        )
        if not inside:
            self.close()


class SuggestEntry(ttk.Entry):
    """An entry with a themed prefix-completion list under it.

    The widget owns no data source: after a short pause it asks its owner to
    fetch names for the current prefix, and an answer is shown only while its
    ticket still matches the latest keystroke.  A slow reply for ``Al`` can
    therefore never replace the list for ``Alpha``.

    The popup deliberately does not take focus: typing continues in the entry,
    arrows move the highlight and Enter fills the field.
    """

    _IGNORED_KEYS = {
        "Up",
        "Down",
        "Left",
        "Right",
        "Home",
        "End",
        "Prior",
        "Next",
        "Return",
        "Escape",
        "Tab",
        "Shift_L",
        "Shift_R",
        "Control_L",
        "Control_R",
        "Alt_L",
        "Alt_R",
        "Caps_Lock",
        "Num_Lock",
        "Insert",
        "Menu",
    }
    _VISIBLE_ROWS = 8

    def __init__(
        self,
        master: tk.Misc,
        *,
        textvariable: tk.StringVar,
        theme: Theme,
        on_query: Callable[[str, int], None] | None = None,
        width: int = 24,
        delay: int = 300,
    ) -> None:
        super().__init__(master, textvariable=textvariable, width=width)
        self.theme = theme
        self._on_query = on_query
        self._delay = delay
        self._ticket = 0
        self._timer: str | None = None
        self._window: tk.Toplevel | None = None
        self._listbox: tk.Listbox | None = None
        self._names: tuple[str, ...] = ()
        self._waiting_job: str | None = None
        self._autohide_job: str | None = None

        self.bind("<KeyRelease>", self._on_key_release)
        self.bind("<Down>", self._on_down)
        self.bind("<Up>", self._on_up)
        self.bind("<Return>", self._on_return)
        self.bind("<Escape>", self._on_escape)
        self.bind("<FocusOut>", self._on_focus_out)
        self.bind("<Destroy>", self._on_destroy)

    # -- state ---------------------------------------------------------- #

    @property
    def names(self) -> tuple[str, ...]:
        return self._names

    @property
    def is_open(self) -> bool:
        window = self._window
        if window is None:
            return False
        try:
            return bool(window.winfo_exists())
        except tk.TclError:
            return False

    # -- owner protocol ------------------------------------------------- #

    def deliver(self, ticket: int, names: Sequence[str]) -> None:
        """Show completions if they still belong to the latest keystroke."""
        if ticket != self._ticket:
            return
        self._cancel_waiting()
        unique = tuple(dict.fromkeys(name for name in names if name))
        if not unique:
            self._names = ()
            # Silence used to be the only answer to a prefix the source does
            # not know, which reads as "the field is broken".  Say it instead.
            self._show_info("Ничего не найдено")
            return
        self._names = unique[: self._VISIBLE_ROWS]
        self._show()

    def hide(self) -> None:
        self._cancel_waiting()
        self._cancel_autohide()
        window, self._window = self._window, None
        self._listbox = None
        if window is None:
            return
        try:
            window.destroy()
        except tk.TclError:
            pass

    # -- typing --------------------------------------------------------- #

    def _on_key_release(self, event: tk.Event) -> None:
        if event.keysym in self._IGNORED_KEYS:
            return
        if event.keysym.startswith("F") and event.keysym[1:].isdigit():
            return
        self._ticket += 1
        self.hide()
        self._cancel_timer()
        text = self.get().strip()
        if len(text) < 2:
            return
        self._timer = self.after(
            self._delay, lambda: self._ask(text, self._ticket)
        )

    def _ask_now(self) -> None:
        """Skip the debounce: used by Down and by the tests."""
        self._cancel_timer()
        self._ticket += 1
        text = self.get().strip()
        if len(text) < 2:
            self.hide()
            return
        self._ask(text, self._ticket)

    def _ask(self, text: str, ticket: int) -> None:
        self._timer = None
        if ticket != self._ticket:
            return
        if self._on_query is not None:
            self._on_query(text, ticket)
        # A lookup over the network takes a noticeable moment; without a word
        # from the field that pause looks like a broken control.  The note is
        # cancelled the moment an answer arrives.
        self._waiting_job = self.after(200, lambda: self._show_waiting(ticket))

    def _show_waiting(self, ticket: int) -> None:
        self._waiting_job = None
        if ticket != self._ticket or self._window is not None:
            return
        self._show(info="Ищу…")

    def _cancel_waiting(self) -> None:
        job, self._waiting_job = self._waiting_job, None
        if job is None:
            return
        try:
            self.after_cancel(job)
        except tk.TclError:
            pass

    def _cancel_autohide(self) -> None:
        job, self._autohide_job = self._autohide_job, None
        if job is None:
            return
        try:
            self.after_cancel(job)
        except tk.TclError:
            pass

    def _cancel_timer(self) -> None:
        if self._timer is None:
            return
        try:
            self.after_cancel(self._timer)
        except tk.TclError:
            pass
        self._timer = None

    # -- keyboard ------------------------------------------------------- #

    def _on_down(self, _event: tk.Event) -> str:
        if not self.is_open:
            self._ask_now()
            return "break"
        self._move(1)
        return "break"

    def _on_up(self, _event: tk.Event) -> str:
        if self.is_open:
            self._move(-1)
            return "break"
        return "break"

    def _on_return(self, _event: tk.Event) -> str | None:
        if not self.is_open:
            return None
        if not self._names:
            # The open popup is a status line ("Ищу…", "Ничего не найдено"):
            # there is nothing to insert, so just clear it.
            self.hide()
            return "break"
        index = self._selected()
        if index is None:
            index = 0
        self._commit(self._names[index])
        return "break"

    def _on_escape(self, _event: tk.Event) -> str:
        self.hide()
        return "break"

    def _move(self, step: int) -> None:
        if not self._names:
            return
        index = self._selected()
        if index is None:
            index = 0 if step > 0 else len(self._names) - 1
        else:
            index = (index + step) % len(self._names)
        self._select(index)

    def _selected(self) -> int | None:
        listbox = self._listbox
        if listbox is None:
            return None
        selection = listbox.curselection()
        if not selection:
            return None
        return int(selection[0])

    def _select(self, index: int) -> None:
        listbox = self._listbox
        if listbox is None:
            return
        listbox.selection_clear(0, "end")
        listbox.selection_set(index)
        listbox.activate(index)
        listbox.see(index)

    def _commit(self, name: str) -> None:
        self._ticket += 1
        self.hide()
        self.delete(0, "end")
        self.insert(0, name)
        self.icursor("end")
        self.event_generate("<<SuggestSelected>>")

    # -- popup ---------------------------------------------------------- #

    def _show(self, *, info: str = "") -> None:
        self.hide()
        rows = () if info else self._names
        if not rows and not info:
            return
        theme = self.theme
        window = tk.Toplevel(self)
        window.withdraw()
        window.overrideredirect(True)
        window.configure(background=theme.field_border_fg)
        apply_window_alpha(window, POPUP_ALPHA)
        self._window = window
        shell = tk.Frame(window, background=theme.entry_bg)
        shell.pack(fill="both", expand=True, padx=1, pady=1)
        listbox = tk.Listbox(
            shell,
            height=max(len(rows), 1),
            width=1,
            activestyle="none",
            background=theme.entry_bg,
            foreground=theme.entry_fg,
            selectbackground=theme.selection_bg,
            selectforeground=theme.accent_fg,
            highlightthickness=0,
            borderwidth=0,
            font=(FONT_FAMILY, 9),
            takefocus=0,
            exportselection=False,
        )
        for name in rows or (info,):
            listbox.insert("end", name)
        if info:
            listbox.itemconfig(0, foreground=theme.muted_fg)
        listbox.pack(fill="both", expand=True)
        listbox.bind("<ButtonPress-1>", self._on_pick)
        listbox.bind("<ButtonRelease-1>", lambda _event: "break")
        self._listbox = listbox
        if rows:
            self._select(0)

        window.update_idletasks()
        width = max(self.winfo_width(), 240)
        # One hit used to produce an 18 px strip that is easy to miss; keep a
        # readable minimum even for a single row.
        height = max(listbox.winfo_reqheight() + 2, 32)
        # Tk reports only the primary screen here (1920 on a 2x1920 desktop),
        # so clamping to it threw the popup onto the other monitor, far away
        # from the field.  The virtual root spans every screen.
        left = self.winfo_vrootx()
        top = self.winfo_vrooty()
        right = left + max(self.winfo_vrootwidth(), self.winfo_screenwidth())
        bottom = top + max(self.winfo_vrootheight(), self.winfo_screenheight())
        x = self.winfo_rootx()
        if x + width > right - 8:
            x = max(left, right - width - 8)
        y = self.winfo_rooty() + self.winfo_height()
        if y + height > bottom - 8:
            # No room under the field: open upwards instead of off the screen.
            y = max(top, self.winfo_rooty() - height)
        window.geometry(f"{width}x{height}+{x}+{y}")
        window.deiconify()
        try:
            window.lift()
        except tk.TclError:
            pass

    def _show_info(self, text: str) -> None:
        """A one-line, non-selectable answer, e.g. "Ничего не найдено"."""
        self._show(info=text)
        try:
            self._autohide_job = self.after(1600, self.hide)
        except tk.TclError:
            self._autohide_job = None

    def _on_pick(self, event: tk.Event) -> str:
        listbox = self._listbox
        if listbox is None:
            return "break"
        if not self._names:
            self.hide()
            return "break"
        index = listbox.nearest(event.y)
        if 0 <= index < len(self._names):
            self._commit(self._names[index])
        return "break"

    # -- lifetime -------------------------------------------------------- #

    def _on_focus_out(self, event: tk.Event) -> None:
        if event.widget is not self:
            return
        # Any answer already in flight belongs to a field the commander has
        # left; dropping its ticket keeps the popup from reopening later.
        self._ticket += 1
        if self._window is None:
            return
        # A click on the popup is delivered just after the focus change; the
        # short delay lets that click land and keeps the list from vanishing
        # under the pointer.
        try:
            self.after(150, self._hide_after_focus_loss)
        except tk.TclError:
            pass

    def _hide_after_focus_loss(self) -> None:
        try:
            if self.focus_get() is self:
                return
        except tk.TclError:
            return
        self.hide()

    def _on_destroy(self, event: tk.Event) -> None:
        if event.widget is not self:
            return
        self._cancel_timer()
        self.hide()


class StatusPill(tk.Canvas):
    """Green/red blinking Live/Offline indicator, styled like the board."""

    def __init__(
        self,
        master: tk.Misc,
        *,
        theme: Theme,
        online: bool = False,
        text: str = "Offline",
        width: int = 118,
        height: int = 30,
        command: Callable[[], None] | None = None,
        background: str | None = None,
        glow: bool = False,
        transparent: bool = False,
        blink_ms: int = 650,
    ) -> None:
        super().__init__(
            master,
            width=width,
            height=height,
            background=background or theme.window_bg,
            highlightthickness=0,
            borderwidth=0,
            cursor="hand2" if command is not None else "arrow",
        )
        self.theme = theme
        self._glow = glow
        #: On the header the indicator has no plate of its own: the dot and the
        #: word sit straight on the board and only the hover highlights them.
        self._transparent = transparent
        self._hover = False
        self._online = online
        self._text = text
        self._width = width
        self._height = height
        self._command = command
        self._blink_on = True
        self._blink_ms = max(50, int(blink_ms))
        self._after_id: str | None = None
        self.bind("<Configure>", lambda _event: self._redraw())
        self.bind("<Destroy>", self._on_destroy)
        if command is not None:
            self.bind("<Button-1>", lambda _event: command())
            self.bind("<Enter>", lambda _event: self._set_hover(True))
            self.bind("<Leave>", lambda _event: self._set_hover(False))
        self._schedule_blink()
        self._redraw()

    def _set_hover(self, hover: bool) -> None:
        self._hover = hover
        self._redraw()

    def set_status(self, online: bool, text: str | None = None) -> None:
        self._online = online
        if text is not None:
            self._text = text
        self._redraw()

    def set_blink_interval(self, interval_ms: int) -> None:
        """Change how often the lamp toggles, keeping its current colour.

        The stream indicator uses this to switch to a visibly faster pulse
        while the journal is being read, then drop back to the normal rate.
        """
        interval_ms = max(50, int(interval_ms))
        if interval_ms == self._blink_ms:
            return
        self._blink_ms = interval_ms
        self._cancel_blink()
        self._schedule_blink()

    def _cancel_blink(self) -> None:
        if self._after_id is None:
            return
        try:
            self.after_cancel(self._after_id)
        except tk.TclError:
            pass
        self._after_id = None

    def _schedule_blink(self) -> None:
        try:
            self._after_id = self.after(self._blink_ms, self._blink)
        except tk.TclError:
            self._after_id = None

    def _blink(self) -> None:
        self._after_id = None
        try:
            if not self.winfo_exists():
                return
        except tk.TclError:
            return
        self._blink_on = not self._blink_on
        self._redraw()
        self._schedule_blink()

    def _on_destroy(self, event: tk.Event) -> None:
        if event.widget is not self:
            return
        if self._after_id is not None:
            try:
                self.after_cancel(self._after_id)
            except tk.TclError:
                pass
            self._after_id = None

    def _redraw(self) -> None:
        self.delete("all")
        width = max(2, self.winfo_width() if self.winfo_width() > 1 else self._width)
        height = max(2, self.winfo_height() if self.winfo_height() > 1 else self._height)
        if self._glow:
            # The pill floats on the header ramp; painting the same ramp on
            # its canvas keeps the rounded corners transparent-looking.
            paint_glow(
                self,
                width,
                height,
                center=self.theme.gradient_center_bg,
                corner=self.theme.gradient_corner_bg,
                warm=self.theme.gradient_warm_bg,
                window_aligned=True,
                tag="glow",
            )
        fg = self.theme.status_ok_fg if self._online else self.theme.status_off_fg
        dim = (
            self.theme.status_ok_dim_fg
            if self._online
            else self.theme.status_off_dim_fg
        )
        if not self._transparent or self._hover:
            # A transparent indicator shows only the dot and the word; the
            # plate appears on hover so the click target is still obvious.
            self.create_polygon(
                _rounded_points(1, 1, width - 1, height - 1, height / 2),
                smooth=True,
                splinesteps=28,
                fill=self.theme.panel_bg,
                outline=self.theme.border_fg,
                width=1,
            )
        dot = fg if self._blink_on else dim
        middle = height / 2
        base = (
            self.theme.window_bg
            if self._transparent and not self._hover
            else self.theme.panel_bg
        )
        halo = _blend_colour(
            base, fg, 0.24 if self._blink_on else 0.09
        )
        self.create_oval(
            9,
            middle - 8,
            25,
            middle + 8,
            fill=halo,
            outline="",
        )
        self.create_oval(
            13,
            middle - 4,
            21,
            middle + 4,
            fill=dot,
            outline="",
        )
        self.create_text(
            31,
            middle,
            text=self._text,
            anchor="w",
            fill=fg,
            font=(FONT_FAMILY, 9, "bold"),
        )
        if self._glow:
            self.tag_lower("glow")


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

    # Tk widgets that do not pass an explicit font inherit these named fonts.
    # Explicit tuples elsewhere use the same families, so every heading is
    # Bahnschrift and every body line is Segoe UI.
    named_fonts: tuple[
        tuple[str, str, int, Literal["normal", "bold"]], ...
    ] = (
        ("TkDefaultFont", FONT_FAMILY, 9, "normal"),
        ("TkTextFont", FONT_FAMILY, 9, "normal"),
        ("TkMenuFont", FONT_FAMILY, 9, "normal"),
        ("TkHeadingFont", DISPLAY_FONT_FAMILY, 9, "bold"),
        ("TkFixedFont", MONO_FONT_FAMILY, 9, "normal"),
    )
    for name, family, size, weight in named_fonts:
        try:
            tkfont.nametofont(name, root=root).configure(
                family=family, size=size, weight=weight
            )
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
        "AppTitle.TLabel",
        background=palette.window_bg,
        foreground=palette.accent_fg,
        font=(DISPLAY_FONT_FAMILY, 15, "bold"),
    )
    style.configure(
        "AppSub.TLabel",
        background=palette.window_bg,
        foreground=palette.muted_fg,
        font=(FONT_FAMILY, 10),
    )
    style.configure(
        "Header.TLabel",
        background=palette.window_bg,
        foreground=palette.accent_fg,
        font=(DISPLAY_FONT_FAMILY, 9, "bold"),
    )
    style.configure(
        "Section.TLabel",
        background=palette.window_bg,
        foreground=palette.accent_fg,
        font=(DISPLAY_FONT_FAMILY, 10, "bold"),
    )
    style.configure(
        "Title.TLabel",
        background=palette.window_bg,
        foreground=palette.accent_fg,
        font=(DISPLAY_FONT_FAMILY, 12, "bold"),
    )
    style.configure(
        "Hint.TLabel", background=palette.window_bg, foreground=palette.muted_fg
    )
    # Card surfaces.  Every ttk widget placed inside a Card uses one of these
    # styles; otherwise clam paints the window background and the card looks
    # like a window with holes in it.
    style.configure("Card.TFrame", background=palette.panel_bg)
    style.configure(
        "Card.TLabel", background=palette.panel_bg, foreground=palette.text_fg
    )
    style.configure(
        "CardHint.TLabel",
        background=palette.panel_bg,
        foreground=palette.muted_fg,
    )
    style.configure(
        "CardTitle.TLabel",
        background=palette.panel_bg,
        foreground=palette.accent_fg,
        font=(DISPLAY_FONT_FAMILY, 10, "bold"),
    )
    style.configure(
        "Card.TRadiobutton",
        background=palette.panel_bg,
        foreground=palette.text_fg,
        indicatorcolor=palette.entry_bg,
    )
    style.map(
        "Card.TRadiobutton",
        background=[("active", palette.panel_bg)],
        foreground=[("active", palette.accent_fg)],
    )
    style.configure(
        "Card.TCheckbutton",
        background=palette.panel_bg,
        foreground=palette.text_fg,
    )
    style.configure(
        "Card.TEntry",
        fieldbackground=palette.entry_bg,
        foreground=palette.entry_fg,
        insertcolor=palette.insert_fg,
        bordercolor=palette.field_border_fg,
        # ``clam`` paints the border twice: the field element draws the
        # ``bordercolor`` edge and adds a one-pixel highlight from
        # ``lightcolor``/``darkcolor`` on top of it.  Leaving those two blue
        # made the outline two pixels wide; matching the field background keeps
        # a single, thin line.
        lightcolor=palette.entry_bg,
        darkcolor=palette.entry_bg,
    )
    style.map(
        "Card.TEntry",
        bordercolor=[("focus", palette.field_focus_fg)],
        lightcolor=[("focus", palette.entry_bg)],
        darkcolor=[("focus", palette.entry_bg)],
    )
    style.configure(
        "Card.TCombobox",
        fieldbackground=palette.entry_bg,
        background=palette.button_bg,
        foreground=palette.entry_fg,
        arrowcolor=palette.accent_fg,
        bordercolor=palette.field_border_fg,
        lightcolor=palette.entry_bg,
        darkcolor=palette.entry_bg,
    )
    style.map(
        "Card.TCombobox",
        fieldbackground=[("readonly", palette.entry_bg)],
        foreground=[("readonly", palette.entry_fg)],
        background=[("active", palette.button_active_bg)],
        bordercolor=[("focus", palette.field_focus_fg)],
        lightcolor=[("focus", palette.entry_bg)],
        darkcolor=[("focus", palette.entry_bg)],
    )
    style.configure("Card.TSeparator", background=palette.border_fg)
    style.configure(
        "TButton",
        background=palette.button_bg,
        foreground=palette.text_fg,
        # The same thin edge as the input fields: the buttons belong to the
        # same family, so a grey OS bevel would stand out.  ``lightcolor`` and
        # ``darkcolor`` match the button surface: the field element would
        # otherwise draw a second blue pixel over the ``bordercolor`` edge.
        bordercolor=palette.field_border_fg,
        lightcolor=palette.button_bg,
        darkcolor=palette.button_bg,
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
        lightcolor=[
            ("active", palette.button_active_bg),
            ("pressed", palette.button_active_bg),
            ("disabled", palette.window_bg),
        ],
        darkcolor=[
            ("active", palette.button_active_bg),
            ("pressed", palette.button_active_bg),
            ("disabled", palette.window_bg),
        ],
    )
    style.configure(
        "Accent.TButton",
        background=palette.row_highlight_bg,
        foreground=palette.accent_fg,
        lightcolor=palette.row_highlight_bg,
        darkcolor=palette.row_highlight_bg,
        font=(DISPLAY_FONT_FAMILY, 10, "bold"),
    )
    style.map(
        "Accent.TButton",
        background=[("active", palette.button_active_bg)],
        foreground=[("disabled", palette.muted_fg)],
        lightcolor=[("active", palette.button_active_bg)],
        darkcolor=[("active", palette.button_active_bg)],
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
        bordercolor=palette.field_border_fg,
        lightcolor=palette.entry_bg,
        darkcolor=palette.entry_bg,
    )
    style.map(
        "TEntry",
        bordercolor=[("focus", palette.field_focus_fg)],
        lightcolor=[("focus", palette.entry_bg)],
        darkcolor=[("focus", palette.entry_bg)],
    )
    style.configure(
        "Cell.TEntry",
        fieldbackground=palette.entry_bg,
        foreground=palette.entry_fg,
        insertcolor=palette.insert_fg,
        bordercolor=palette.field_border_fg,
        lightcolor=palette.entry_bg,
        darkcolor=palette.entry_bg,
        padding=(2, 2),
    )
    style.map(
        "Cell.TEntry",
        fieldbackground=[("focus", palette.selection_bg)],
        foreground=[("focus", palette.entry_fg)],
        bordercolor=[("focus", palette.field_focus_fg)],
        lightcolor=[("focus", palette.entry_bg)],
        darkcolor=[("focus", palette.entry_bg)],
    )
    style.configure(
        "TCombobox",
        fieldbackground=palette.entry_bg,
        background=palette.button_bg,
        foreground=palette.entry_fg,
        arrowcolor=palette.accent_fg,
        bordercolor=palette.field_border_fg,
        lightcolor=palette.entry_bg,
        darkcolor=palette.entry_bg,
    )
    style.map(
        "TCombobox",
        fieldbackground=[("readonly", palette.entry_bg)],
        foreground=[("readonly", palette.entry_fg)],
        background=[("active", palette.button_active_bg)],
        bordercolor=[("focus", palette.field_focus_fg)],
        lightcolor=[("focus", palette.entry_bg)],
        darkcolor=[("focus", palette.entry_bg)],
    )
    style.configure(
        "TNotebook", background=palette.window_bg, bordercolor=palette.border_fg
    )
    style.configure(
        "TNotebook.Tab",
        background=palette.header_bg,
        foreground=palette.muted_fg,
        padding=(14, 5),
    )
    style.map(
        "TNotebook.Tab",
        background=[("selected", palette.row_highlight_bg)],
        foreground=[("selected", palette.accent_fg)],
    )
    style.configure("TSeparator", background=palette.border_fg)
    # A blue scrollbar instead of clam's grey-and-white bevel: the trough stays
    # on the window colour and the thumb uses the panel/button range.
    style.configure(
        "Vertical.TScrollbar",
        background=palette.button_bg,
        troughcolor=palette.window_bg,
        bordercolor=palette.window_bg,
        lightcolor=palette.button_bg,
        darkcolor=palette.button_bg,
        arrowcolor=palette.accent_fg,
    )
    style.map(
        "Vertical.TScrollbar",
        background=[("active", palette.button_active_bg)],
        arrowcolor=[("active", palette.accent_fg)],
    )
    style.configure("Highlight.TFrame", background=palette.row_highlight_bg)
    style.configure(
        "TScale", background=palette.window_bg, troughcolor=palette.entry_bg
    )
    style.configure(
        "CopyHint.TLabel",
        background=palette.panel_bg,
        foreground=palette.accent_fg,
        font=(FONT_FAMILY, 9),
    )
    # Top "Разделы" menu.  A Menubutton rather than a Notebook: the route stays
    # the home page and every other page lives behind one dropdown.
    style.configure(
        "Menu.TMenubutton",
        background=palette.button_bg,
        foreground=palette.accent_fg,
        bordercolor=palette.field_border_fg,
        lightcolor=palette.button_bg,
        darkcolor=palette.button_bg,
        arrowcolor=palette.accent_fg,
        padding=(12, 5),
        font=(DISPLAY_FONT_FAMILY, 10, "bold"),
    )
    style.map(
        "Menu.TMenubutton",
        background=[
            ("active", palette.button_active_bg),
            ("pressed", palette.button_active_bg),
        ],
        foreground=[("active", palette.accent_fg)],
        lightcolor=[
            ("active", palette.button_active_bg),
            ("pressed", palette.button_active_bg),
        ],
        darkcolor=[
            ("active", palette.button_active_bg),
            ("pressed", palette.button_active_bg),
        ],
    )
    style.configure(
        "PageName.TLabel",
        background=palette.window_bg,
        foreground=palette.accent_fg,
        font=(DISPLAY_FONT_FAMILY, 10, "bold"),
    )

    # The combobox dropdown is a Tk listbox, not a ttk widget: it needs the
    # option database, otherwise the popup stays the OS default colour.
    root.option_add("*TCombobox*Listbox.background", palette.entry_bg)
    root.option_add("*TCombobox*Listbox.foreground", palette.entry_fg)
    root.option_add("*TCombobox*Listbox.selectBackground", palette.selection_bg)
    root.option_add("*TCombobox*Listbox.selectForeground", palette.accent_fg)

    if isinstance(root, (tk.Tk, tk.Toplevel)):
        root.configure(background=palette.window_bg)


__all__ = [
    "Card",
    "CardTabs",
    "Column",
    "GradientCanvas",
    "NavEntry",
    "NavigationRail",
    "PageScroller",
    "ProgressCard",
    "RingGauge",
    "RoundedButton",
    "RoundedFrame",
    "RowSpec",
    "ScrollTable",
    "StatusPill",
    "SuggestEntry",
    "SystemMenu",
    "add_backdrop",
    "apply_styles",
]

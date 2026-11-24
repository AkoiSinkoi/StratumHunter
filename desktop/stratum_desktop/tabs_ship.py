"""The ship card beside the route: emblem, profile, jump range and next leg.

The card is not a separate window: it sits on the route page, next to the
inputs, so the hull that produces the jump range and the route that uses it
are visible at the same time.
"""

from __future__ import annotations

import tkinter as tk
from tkinter import ttk
from typing import Callable

from .ships import (
    SHIPS,
    ShipContext,
    ShipProfile,
    distance_text,
    draw_emblem,
    fuel_text,
    jump_text,
    ship_profile,
)
from .theme import DISPLAY_FONT_FAMILY, FONT_FAMILY, Theme
from .widgets import Card


class ShipPanel(Card):
    """A compact dashboard card with the current ship and its short profile."""

    def __init__(
        self,
        master: tk.Misc,
        *,
        theme: Theme | None = None,
        on_reload: Callable[[], None] | None = None,
        on_pick: Callable[[str], None] | None = None,
    ) -> None:
        super().__init__(
            master,
            title="Корабль",
            note="Профиль из журнала; можно выбрать вручную.",
            theme=theme,
            padding=(14, 10),
        )
        self._on_reload = on_reload
        self._on_pick = on_pick
        self._profile: ShipProfile = ship_profile(None)
        self._context: ShipContext | None = None

        self.ship_var = tk.StringVar(value="—")
        self.custom_var = tk.StringVar(value="")
        self.system_var = tk.StringVar(value="—")
        self.jump_var = tk.StringVar(value="—")
        self.fuel_var = tk.StringVar(value="—")
        self.next_var = tk.StringVar(value="—")
        self.description_var = tk.StringVar(value="")
        self.source_var = tk.StringVar(value="")
        self.pick_var = tk.StringVar(value="")

        self._build()

    # ------------------------------------------------------------------ #

    def _build(self) -> None:
        theme = self.theme
        body = self.body
        body.columnconfigure(1, weight=1)

        badge = ttk.Frame(body, style="Card.TFrame")
        badge.grid(row=0, column=0, sticky="nw", padx=(0, 12))
        self.canvas = tk.Canvas(
            badge,
            width=96,
            height=96,
            background=theme.canvas_bg,
            highlightthickness=0,
        )
        self.canvas.pack()
        ttk.Label(badge, text="Вид сверху", style="CardHint.TLabel").pack(
            pady=(4, 0)
        )

        info = ttk.Frame(body, style="Card.TFrame")
        info.grid(row=0, column=1, sticky="nsew")
        info.columnconfigure(0, weight=1)

        tk.Label(
            info,
            textvariable=self.ship_var,
            background=theme.panel_bg,
            foreground=theme.accent_fg,
            font=(DISPLAY_FONT_FAMILY, 13, "bold"),
            anchor="w",
        ).grid(row=0, column=0, sticky="ew")
        tk.Label(
            info,
            textvariable=self.custom_var,
            background=theme.panel_bg,
            foreground=theme.text_fg,
            font=(FONT_FAMILY, 10),
            anchor="w",
        ).grid(row=1, column=0, sticky="ew", pady=(1, 6))

        fields = ttk.Frame(info, style="Card.TFrame")
        fields.grid(row=2, column=0, sticky="ew")
        fields.columnconfigure(1, weight=1)
        fields.columnconfigure(3, weight=1)
        rows = (
            ("Система", self.system_var),
            ("Дальность", self.jump_var),
            ("Топливо", self.fuel_var),
            ("До точки", self.next_var),
        )
        for index, (label, variable) in enumerate(rows):
            line, column = divmod(index, 2)
            ttk.Label(
                fields, text=label, style="CardHint.TLabel"
            ).grid(
                row=line,
                column=column * 2,
                sticky="w",
                padx=(0, 4) if column == 0 else (12, 4),
                pady=(0, 2),
            )
            tk.Label(
                fields,
                textvariable=variable,
                background=theme.panel_bg,
                foreground=theme.text_fg,
                font=(DISPLAY_FONT_FAMILY, 10, "bold"),
                anchor="w",
            ).grid(
                row=line,
                column=column * 2 + 1,
                sticky="w",
                pady=(0, 2),
            )

        tk.Label(
            body,
            textvariable=self.description_var,
            background=theme.panel_bg,
            foreground=theme.muted_fg,
            font=(FONT_FAMILY, 9),
            justify="left",
            anchor="nw",
            wraplength=360,
        ).grid(row=1, column=0, columnspan=2, sticky="ew", pady=(8, 0))

        ttk.Label(body, textvariable=self.source_var, style="CardHint.TLabel").grid(
            row=2, column=0, columnspan=2, sticky="w", pady=(6, 0)
        )

        footer = ttk.Frame(body, style="Card.TFrame")
        footer.grid(row=3, column=0, columnspan=2, sticky="ew", pady=(8, 0))
        ttk.Label(footer, text="Вручную:", style="CardHint.TLabel").grid(
            row=0, column=0, padx=(0, 6)
        )
        self._pick_box = ttk.Combobox(
            footer,
            textvariable=self.pick_var,
            values=sorted(ship.name for ship in SHIPS),
            state="readonly",
            width=22,
            height=18,
        )
        self._pick_box.grid(row=0, column=1, sticky="w")
        self._pick_box.bind("<<ComboboxSelected>>", lambda _event: self._pick())
        self._choices: tuple[str, ...] = tuple(sorted(ship.name for ship in SHIPS))
        ttk.Button(
            footer, text="Из журнала", command=self._reload
        ).grid(row=0, column=2, padx=(8, 0))

    # ------------------------------------------------------------------ #

    def set_context(self, context: ShipContext) -> None:
        self._context = context
        self._profile = context.profile
        self.ship_var.set(context.profile.name)
        self.custom_var.set(context.custom_name or context.profile.role)
        self.system_var.set(context.system or "—")
        self.jump_var.set(jump_text(context.jump_range))
        self.fuel_var.set(fuel_text(context.fuel, context.fuel_capacity))
        self.next_var.set(distance_text(context.next_leg_ly))
        self.description_var.set(context.profile.description)
        self.source_var.set(context.source or context.note)
        if context.profile.key in {ship.key for ship in SHIPS}:
            self.pick_var.set(context.profile.name)
        else:
            self.pick_var.set("")
        self._redraw()

    def set_status(self, text: str) -> None:
        self.source_var.set(text)

    def refresh_choices(self) -> None:
        """Rebuild the manual dropdown after a journal-discovered hull."""
        names = tuple(sorted(ship.name for ship in SHIPS))
        if names != self._choices:
            self._choices = names
            self._pick_box.configure(values=names)

    def _redraw(self) -> None:
        draw_emblem(
            self.canvas,
            self._profile,
            self.theme,
            size=92,
            tags="emblem",
        )

    def _pick(self) -> None:
        name = self.pick_var.get()
        for ship in SHIPS:
            if ship.name == name:
                if self._on_pick is not None:
                    self._on_pick(ship.key)
                return

    def _reload(self) -> None:
        if self._on_reload is not None:
            self._on_reload()


__all__ = ["ShipPanel"]

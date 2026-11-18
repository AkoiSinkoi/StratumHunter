"""The "Нейтронный маршрут" page: two mandatory endpoints and a jump table.

The page is built from the same card grammar as the Stratum route: inputs live
inside a card, the totals live in their own card, and the table is a card too.
No widget floats on the backdrop.

The screen owns the *current* calculation.  Defaults for the next launch live
on the settings page, which keeps the two places from fighting over one value.
"""

from __future__ import annotations

import math
import queue
import threading
import tkinter as tk
from tkinter import ttk
from typing import Callable

from .neutron import NeutronRoute
from .settings import Settings
from .theme import Theme, get_theme
from .widgets import (
    Card,
    Column,
    ProgressLine,
    RowSpec,
    ScrollTable,
    SuggestEntry,
    add_backdrop,
)

JUMP_COLUMNS: tuple[Column, ...] = (
    Column("index", "№", 40, "center"),
    Column("system", "Система", 210, "w"),
    Column("distance", "Прыжок, св. лет", 100, "center"),
    Column("left", "Осталось, св. лет", 110, "center"),
    Column("fuel", "Топливо в баке", 100, "center"),
    Column("neutron", "Нейтрон", 70, "center"),
    Column("refuel", "Заправка", 80, "center"),
    Column("inject", "Инъекция", 80, "center"),
)


class NeutronTab(ttk.Frame):
    def __init__(
        self,
        master: tk.Misc,
        *,
        on_calculate: Callable[[], None],
        on_cancel: Callable[[], None],
        on_suggest: Callable[[str], list[str]] | None = None,
        theme: Theme | None = None,
    ) -> None:
        super().__init__(master, padding=10)
        self.theme = theme
        self._on_calculate = on_calculate
        self._on_cancel = on_cancel
        self._suggest = on_suggest
        self._route: NeutronRoute | None = None

        self._suggest_queue: queue.Queue[tuple[int, list[str]]] = queue.Queue()
        self._suggest_pending = 0
        self._suggest_job: str | None = None

        self.start_var = tk.StringVar()
        self.end_var = tk.StringVar()
        self.jump_var = tk.StringVar(value="50")
        self.neutron_var = tk.BooleanVar(value=True)
        self.status_var = tk.StringVar(value="")
        self.totals_var = tk.StringVar(value="Маршрут не рассчитан")
        self.elapsed_var = tk.StringVar(value="")

        self._build()
        self.bind("<Destroy>", self._on_destroy)
        add_backdrop(self, self.theme or get_theme(None))

    # ------------------------------------------------------------------ #
    # Construction
    # ------------------------------------------------------------------ #

    def _build(self) -> None:
        self.columnconfigure(0, weight=1)
        self.rowconfigure(2, weight=1)

        form_card = Card(
            self,
            title="Нейтронный маршрут",
            note="Цель обязательна; маршрут строится от старта до цели.",
            theme=self.theme,
        )
        form_card.grid(row=0, column=0, sticky="ew")
        form = form_card.body
        form.columnconfigure(1, weight=1)

        ttk.Label(form, text="Начальная система", style="Card.TLabel").grid(
            row=0, column=0, sticky="w", padx=(0, 8)
        )
        self.start_entry = SuggestEntry(
            form,
            textvariable=self.start_var,
            theme=self.theme or get_theme(None),
            on_query=self._on_suggest_query,
            width=30,
        )
        self.start_entry.grid(row=0, column=1, sticky="ew")

        ttk.Label(form, text="Цель", style="Card.TLabel").grid(
            row=1, column=0, sticky="w", padx=(0, 8), pady=(6, 0)
        )
        self.end_entry = SuggestEntry(
            form,
            textvariable=self.end_var,
            theme=self.theme or get_theme(None),
            on_query=self._on_suggest_query,
            width=30,
        )
        self.end_entry.grid(row=1, column=1, sticky="ew", pady=(6, 0))

        ttk.Label(
            form, text="Дистанция прыжка, св. лет", style="Card.TLabel"
        ).grid(row=2, column=0, sticky="w", padx=(0, 8), pady=(6, 0))
        self.jump_entry = ttk.Entry(
            form, textvariable=self.jump_var, width=10
        )
        self.jump_entry.grid(row=2, column=1, sticky="w", pady=(6, 0))

        self.neutron_check = ttk.Checkbutton(
            form,
            text="Использовать нейтронные звёзды",
            variable=self.neutron_var,
            style="Card.TCheckbutton",
        )
        self.neutron_check.grid(
            row=3, column=0, columnspan=2, sticky="w", pady=(8, 0)
        )
        ttk.Label(
            form,
            text="Цель: минимум прыжков",
            style="Card.TLabel",
        ).grid(row=4, column=0, columnspan=2, sticky="w", pady=(4, 0))
        ttk.Label(
            form,
            text=(
                "Цель и дистанция относятся только к нейтронному режиму; "
                "настройки Stratum не меняются."
            ),
            style="CardHint.TLabel",
            wraplength=900,
            justify="left",
        ).grid(row=5, column=0, columnspan=2, sticky="w", pady=(2, 0))

        actions = ttk.Frame(form, style="Card.TFrame")
        actions.grid(row=6, column=0, columnspan=2, sticky="ew", pady=(12, 0))
        self._calculate_button = ttk.Button(
            actions,
            text="Рассчитать",
            style="Accent.TButton",
            command=self._on_calculate,
        )
        self._calculate_button.grid(row=0, column=0)
        self._cancel_button = ttk.Button(
            actions, text="Отмена", command=self._on_cancel, state="disabled"
        )
        self._cancel_button.grid(row=0, column=1, padx=(8, 0))

        self.progress_line = ProgressLine(form, theme=self.theme)
        self.progress_line.grid(row=7, column=0, columnspan=2, sticky="ew", pady=(10, 0))
        self.progress_line.reset()

        totals_card = Card(
            self,
            title="Итог",
            note="Прыжки, дальность и остановки на заправку.",
            theme=self.theme,
        )
        totals_card.grid(row=1, column=0, sticky="ew", pady=(10, 0))
        totals = totals_card.body
        totals.columnconfigure(0, weight=1)
        ttk.Label(
            totals,
            textvariable=self.totals_var,
            style="Card.TLabel",
            wraplength=1100,
            justify="left",
        ).grid(row=0, column=0, sticky="w")
        ttk.Label(
            totals,
            textvariable=self.elapsed_var,
            style="CardHint.TLabel",
        ).grid(row=1, column=0, sticky="w", pady=(4, 0))

        jumps_card = Card(
            self,
            title="Прыжки",
            note="Нейтронные строки подсвечены; инъекции на этом этапе выключены.",
            theme=self.theme,
        )
        jumps_card.grid(row=2, column=0, sticky="nsew", pady=(10, 0))
        jumps_card.body.columnconfigure(0, weight=1)
        jumps_card.body.rowconfigure(0, weight=1)
        self.jumps_table = ScrollTable(
            jumps_card.body,
            JUMP_COLUMNS,
            height=360,
            theme=self.theme,
        )
        self.jumps_table.grid(row=0, column=0, sticky="nsew")
        ttk.Label(
            jumps_card.body,
            textvariable=self.status_var,
            style="CardHint.TLabel",
            wraplength=1100,
            justify="left",
        ).grid(row=1, column=0, sticky="w", pady=(8, 0))

    # ------------------------------------------------------------------ #
    # State
    # ------------------------------------------------------------------ #

    def start_system(self) -> str:
        return self.start_var.get().strip()

    def end_system(self) -> str:
        return self.end_var.get().strip()

    def jump_range(self) -> float:
        raw = self.jump_var.get().replace(",", ".").strip()
        if not raw:
            raise ValueError("Дистанция прыжка должна быть числом больше нуля")
        try:
            value = float(raw)
        except ValueError:
            raise ValueError(
                "Дистанция прыжка должна быть числом больше нуля"
            ) from None
        if not math.isfinite(value) or value <= 0:
            raise ValueError("Дистанция прыжка должна быть числом больше нуля")
        return value

    def use_neutron(self) -> bool:
        return bool(self.neutron_var.get())

    def apply(self, settings: Settings) -> None:
        self.start_var.set(settings.neutron_start_system)
        self.end_var.set(settings.neutron_end_system)
        self.jump_var.set(f"{settings.neutron_jump_range:g}")
        self.neutron_var.set(settings.neutron_use_neutron)

    def set_status(self, text: str) -> None:
        self.status_var.set(text)

    def set_progress(self, fraction: float | None, text: str) -> None:
        self.status_var.set(text)
        self.progress_line.ensure_visible()
        self.progress_line.show(fraction, text)

    def set_progress_elapsed(self, seconds: float) -> None:
        self.progress_line.tick(seconds)
        self.elapsed_var.set(f"Ожидание: {seconds:.0f} с")

    def clear_progress(self) -> None:
        self.progress_line.reset()
        self.elapsed_var.set("")

    def set_busy(self, busy: bool) -> None:
        self._calculate_button.configure(
            state="disabled" if busy else "normal",
            text="Считаю…" if busy else "Рассчитать",
        )
        self._cancel_button.configure(state="normal" if busy else "disabled")

    def show_route(self, route: NeutronRoute) -> None:
        self._route = route
        self.totals_var.set(
            f"{route.start.name} → {route.end.name}: "
            f"{route.total_jumps} прыжков, {route.total_ly:.0f} св. лет, "
            f"нейтронов {route.neutron_count}, заправок {route.refuel_count}."
        )
        rows: list[RowSpec] = []
        for index, jump in enumerate(route.jumps, start=1):
            rows.append(
                RowSpec(
                    values={
                        "index": str(index),
                        "system": jump.system.name,
                        "distance": _number(jump.distance_ly),
                        "left": _number(jump.distance_left_ly),
                        "fuel": _number(jump.fuel_in_tank),
                        "neutron": "да" if jump.has_neutron else "—",
                        "refuel": "да" if jump.must_refuel else "—",
                        "inject": "да" if jump.must_inject else "—",
                    },
                    highlight=jump.has_neutron,
                )
            )
        self.jumps_table.render(rows)
        if route.injection_warning:
            self.status_var.set(
                "Внимание: плоттер запросил инъекции, хотя режим их не включает. "
                "Проверьте маршрут перед полётом."
            )
        else:
            self.status_var.set("Маршрут рассчитан.")

    def clear_route(self, text: str) -> None:
        self._route = None
        self.totals_var.set("Маршрут не рассчитан")
        self.jumps_table.render([])
        self.status_var.set(text)
        self.clear_progress()

    # ------------------------------------------------------------------ #
    # Suggestions
    # ------------------------------------------------------------------ #

    def _on_suggest_query(self, text: str, ticket: int) -> None:
        if self._suggest is None:
            return
        self._suggest_pending += 1
        threading.Thread(
            target=self._fetch_suggestions,
            args=(text, ticket),
            daemon=True,
        ).start()
        if self._suggest_job is None:
            self._suggest_job = self.after(80, self._drain_suggestions)

    def _fetch_suggestions(self, text: str, ticket: int) -> None:
        try:
            names = self._suggest(text) if self._suggest is not None else []
        except Exception:
            names = []
        self._suggest_queue.put((ticket, list(names)))

    def _drain_suggestions(self) -> None:
        self._suggest_job = None
        try:
            if not self.winfo_exists():
                return
        except tk.TclError:
            return
        while True:
            try:
                ticket, names = self._suggest_queue.get_nowait()
            except queue.Empty:
                break
            self._suggest_pending = max(0, self._suggest_pending - 1)
            for entry in (self.start_entry, self.end_entry):
                entry.deliver(ticket, names)
        if self._suggest_pending > 0:
            try:
                self._suggest_job = self.after(80, self._drain_suggestions)
            except tk.TclError:
                self._suggest_job = None

    def _on_destroy(self, event: tk.Event) -> None:
        if event.widget is not self:
            return
        if self._suggest_job is not None:
            try:
                self.after_cancel(self._suggest_job)
            except tk.TclError:
                pass
            self._suggest_job = None


def _number(value: float) -> str:
    return f"{value:.1f}"


__all__ = ["JUMP_COLUMNS", "NeutronTab"]

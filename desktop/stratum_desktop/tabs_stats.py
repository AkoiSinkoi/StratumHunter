"""The "Статистика" page: this session, credits and the last 30 days."""

from __future__ import annotations

import tkinter as tk
from datetime import datetime
from tkinter import messagebox, ttk
from typing import Callable

from .stats import (
    StatsSnapshot,
    format_credits,
)
from .theme import DISPLAY_FONT_FAMILY, Theme, get_theme
from .widgets import Card, Column, RowSpec, ScrollTable, add_backdrop

DAY_COLUMNS: tuple[Column, ...] = (
    Column("day", "Дата (UTC)", 120, "center"),
    Column("finds", "Найдено стратумов", 140, "center"),
    Column("systems", "Систем", 90, "center"),
    Column("credits", "Базовая выплата", 160, "center"),
)


class StatsTab(ttk.Frame):
    def __init__(
        self,
        master: tk.Misc,
        *,
        on_refresh: Callable[[], None],
        on_new_session: Callable[[], None],
        on_credits_changed: Callable[[int], None],
        theme: Theme | None = None,
    ) -> None:
        super().__init__(master, padding=10)
        self.theme = theme or get_theme(None)
        self._on_refresh = on_refresh
        self._on_new_session = on_new_session
        self._on_credits_changed = on_credits_changed
        self._snapshot: StatsSnapshot | None = None

        self.session_finds_var = tk.StringVar(value="0")
        self.session_detail_var = tk.StringVar(value="Сессия ещё не начата")
        self.journal_var = tk.StringVar(value="Журнал: подтверждённых находок пока нет")
        self.credits_var = tk.StringVar(value="0 кр")
        self.credits_first_var = tk.StringVar(value="")
        self.per_stratum_var = tk.StringVar(value="")
        self.total_var = tk.StringVar(value="")
        self.status_var = tk.StringVar(value="")

        self._build()
        add_backdrop(self, self.theme)

    # ------------------------------------------------------------------ #
    def _build(self) -> None:
        palette = self.theme
        self.columnconfigure(0, weight=1)
        self.columnconfigure(1, weight=1)
        self.rowconfigure(1, weight=1)

        header = ttk.Frame(self)
        header.grid(row=0, column=0, columnspan=2, sticky="ew", pady=(0, 8))
        add_backdrop(header, self.theme)
        ttk.Button(
            header, text="Обновить", command=self._on_refresh
        ).grid(row=0, column=0, sticky="w")
        ttk.Button(
            header,
            text="Новая сессия",
            command=self._confirm_new_session,
        ).grid(row=0, column=1, sticky="w", padx=(8, 0))
        ttk.Label(header, text="Статистика", style="Title.TLabel").grid(
            row=1, column=0, columnspan=2, sticky="w", pady=(8, 0)
        )

        session = Card(
            self,
            title="Текущая сессия",
            note=(
                "Считается по отчётам «Донастроить» и подтверждениям журнала; "
                "повторный отчёт заменяет число, подтверждение не удваивается."
            ),
            theme=palette,
        )
        session.grid(row=1, column=0, sticky="nsew", padx=(0, 6))
        tk.Label(
            session.body,
            textvariable=self.session_finds_var,
            background=palette.panel_bg,
            foreground=palette.accent_fg,
            font=(DISPLAY_FONT_FAMILY, 34, "bold"),
            anchor="w",
        ).grid(row=0, column=0, sticky="w")
        ttk.Label(
            session.body, text="стратумов найдено", style="CardHint.TLabel"
        ).grid(row=1, column=0, sticky="w")
        ttk.Label(
            session.body, textvariable=self.session_detail_var, style="Card.TLabel"
        ).grid(row=2, column=0, sticky="w", pady=(10, 0))
        ttk.Label(
            session.body, textvariable=self.journal_var, style="CardHint.TLabel"
        ).grid(row=3, column=0, sticky="w", pady=(4, 0))

        credits = Card(
            self,
            title="Заработано",
            note="Базовая выплата за Stratum Tectonicas; бонус за первую находку — отдельно.",
            theme=palette,
        )
        credits.grid(row=1, column=1, sticky="nsew", padx=(6, 0))
        tk.Label(
            credits.body,
            textvariable=self.credits_var,
            background=palette.panel_bg,
            foreground=palette.accent_fg,
            font=(DISPLAY_FONT_FAMILY, 24, "bold"),
            anchor="w",
        ).grid(row=0, column=0, columnspan=2, sticky="w")
        ttk.Label(
            credits.body, textvariable=self.credits_first_var, style="Card.TLabel"
        ).grid(row=1, column=0, columnspan=2, sticky="w", pady=(4, 0))

        ttk.Label(
            credits.body, text="Цена стратума, кр", style="CardHint.TLabel"
        ).grid(row=2, column=0, sticky="w", pady=(12, 0))
        self._per_stratum_box = ttk.Entry(
            credits.body, textvariable=self.per_stratum_var, width=14
        )
        self._per_stratum_box.grid(row=2, column=1, sticky="e", pady=(12, 0))
        ttk.Button(
            credits.body, text="Сохранить цену", command=self._save_credits
        ).grid(row=3, column=0, columnspan=2, sticky="e", pady=(6, 0))

        daily = Card(
            self,
            title="Последние 30 дней",
            note=(
                "Дневные числа берутся из observations.jsonl (последний отчёт по "
                "системе побеждает). Подтверждения журнала записываются туда же. "
                "История длиннее 30 дней не показывается, но сам журнал "
                "наблюдений не удаляется."
            ),
            theme=palette,
        )
        daily.grid(row=2, column=0, columnspan=2, sticky="nsew", pady=(12, 0))
        daily.body.rowconfigure(0, weight=1)
        daily.body.columnconfigure(0, weight=1)
        self.days_table = ScrollTable(
            daily.body, DAY_COLUMNS, height=280, theme=palette
        )
        self.days_table.grid(row=0, column=0, sticky="nsew")
        # The status line lives inside the card, next to the 30-day total:
        # a bare label at the bottom of the page was a full-width strip of
        # flat colour with nothing in it until an action happened.
        daily_footer = ttk.Frame(daily.body, style="Card.TFrame")
        daily_footer.grid(row=1, column=0, sticky="ew", pady=(8, 0))
        daily_footer.columnconfigure(0, weight=1)
        ttk.Label(
            daily_footer, textvariable=self.total_var, style="CardHint.TLabel"
        ).grid(row=0, column=0, sticky="w")
        ttk.Label(
            daily_footer, textvariable=self.status_var, style="CardHint.TLabel"
        ).grid(row=0, column=1, sticky="e", padx=(12, 0))

    # ------------------------------------------------------------------ #

    def set_snapshot(self, snapshot: StatsSnapshot) -> None:
        self._snapshot = snapshot
        self.session_finds_var.set(str(snapshot.session_finds))
        started = _stamp(snapshot.session_started_at)
        self.session_detail_var.set(
            f"Систем с отчётом: {snapshot.session_systems}"
            + (f" · начало {started}" if started else "")
        )
        if snapshot.journal_finds:
            self.journal_var.set(
                f"Журнал: подтверждено {snapshot.journal_finds} стратумов "
                f"в {snapshot.journal_systems} системах"
            )
        else:
            self.journal_var.set("Журнал: подтверждённых находок пока нет")
        self.credits_var.set(format_credits(snapshot.session_credits))
        self.credits_first_var.set(
            "С бонусом первооткрывателя ×"
            f"{snapshot.first_discovery_multiplier}: "
            f"{format_credits(snapshot.session_credits_first)}"
        )
        if self.focus_get() is not self._per_stratum_box:
            self.per_stratum_var.set(str(snapshot.credits_per_stratum))

        rows = [
            RowSpec(
                values={
                    "day": _day(day.day),
                    "finds": str(day.finds),
                    "systems": str(day.systems),
                    "credits": format_credits(day.credits),
                },
                highlight=index == 0,
            )
            for index, day in enumerate(reversed(snapshot.days))
        ]
        self.days_table.render(rows)
        self.total_var.set(
            f"За 30 дней: {snapshot.total_finds} стратумов в "
            f"{snapshot.total_systems} системах · "
            f"{format_credits(snapshot.total_credits)} базовой выплаты"
        )

    def set_status(self, text: str) -> None:
        self.status_var.set(text)

    def _save_credits(self) -> None:
        raw = self.per_stratum_var.get().replace(" ", "").replace("\u00a0", "")
        try:
            value = int(raw)
        except ValueError:
            messagebox.showerror(
                "Статистика", "Цена стратума должна быть целым числом", parent=self
            )
            return
        if value < 0:
            messagebox.showerror(
                "Статистика", "Цена стратума не может быть отрицательной", parent=self
            )
            return
        self._on_credits_changed(value)
        self.set_status(f"Цена стратума сохранена: {format_credits(value)}")

    def _confirm_new_session(self) -> None:
        if self._snapshot is not None and self._snapshot.session_finds > 0:
            if not messagebox.askyesno(
                "Новая сессия",
                "Начать новую сессию? Счётчик текущей сессии обнулится, "
                "дневная история сохранится.",
                parent=self,
            ):
                return
        self._on_new_session()
        self.set_status("Новая сессия начата")


def _day(text: str) -> str:
    try:
        return datetime.strptime(text, "%Y-%m-%d").strftime("%d.%m.%Y")
    except ValueError:
        return text


def _stamp(text: str) -> str:
    try:
        return datetime.fromisoformat(text).strftime("%d.%m.%Y %H:%M UTC")
    except (TypeError, ValueError):
        return ""


__all__ = ["StatsTab"]

"""The "Обучение" tab: what the model currently is and how to reset it."""

from __future__ import annotations

import tkinter as tk
from tkinter import ttk
from typing import Callable

from .theme import Theme, get_theme
from .widgets import Card, add_backdrop


class TrainingTab(ttk.Frame):
    def __init__(
        self,
        master: tk.Misc,
        *,
        on_refresh: Callable[[], None],
        on_reset: Callable[[], None],
        on_rollback: Callable[[], None],
        on_open_observations: Callable[[], None],
        theme: Theme | None = None,
    ) -> None:
        super().__init__(master, padding=14)
        self.theme = theme or get_theme(None)
        self.columnconfigure(0, weight=1)
        self.rowconfigure(1, weight=1)

        header = ttk.Frame(self)
        header.grid(row=0, column=0, sticky="ew", pady=(0, 8))
        header.columnconfigure(1, weight=1)
        add_backdrop(header, self.theme)
        ttk.Button(
            header, text="Пересчитать отчёт", command=on_refresh
        ).grid(row=0, column=0, sticky="w")
        ttk.Button(
            header, text="Показать журнал наблюдений", command=on_open_observations
        ).grid(row=0, column=1, sticky="w", padx=(8, 0))

        report_card = Card(
            self,
            title="Отчёт по модели",
            note="Приор, обученная модель и калибровка — отдельные слои; отчёт говорит, что применено.",
            theme=self.theme,
        )
        report_card.grid(row=1, column=0, sticky="nsew")
        report_card.body.rowconfigure(0, weight=1)
        report_card.body.columnconfigure(0, weight=1)
        self.text = tk.Text(
            report_card.body,
            wrap="word",
            height=26,
            padx=12,
            pady=12,
            background=self.theme.cell_bg,
            foreground=self.theme.text_fg,
            insertbackground=self.theme.insert_fg,
            selectbackground=self.theme.selection_bg,
            selectforeground=self.theme.accent_fg,
            relief="flat",
            highlightthickness=1,
            highlightbackground=self.theme.border_fg,
            font=("Consolas", 10),
        )
        self.text.grid(row=0, column=0, sticky="nsew")
        scrollbar = ttk.Scrollbar(
            report_card.body, orient="vertical", command=self.text.yview
        )
        scrollbar.grid(row=0, column=1, sticky="ns")
        self.text.configure(yscrollcommand=scrollbar.set, state="disabled")
        buttons = ttk.Frame(report_card.body)
        buttons.grid(row=1, column=0, columnspan=2, sticky="w", pady=(10, 0))
        ttk.Button(
            buttons, text="Сбросить обучение", command=on_reset
        ).grid(row=0, column=0, sticky="w")
        ttk.Button(
            buttons, text="Откатить модель", command=on_rollback
        ).grid(row=0, column=1, sticky="w", padx=(8, 0))

        hint = Card(
            self,
            title="Как читать отчёт",
            theme=self.theme,
        )
        hint.grid(row=2, column=0, sticky="ew", pady=(10, 0))
        ttk.Label(
            hint.body,
            text=(
                "До появления проверенных пустых систем "
                "приложение показывает приор — это приоритет, а не вероятность. "
                "После первого вылета с нулями включается обученная модель. "
                "Калибровка — отдельный слой: она появляется только если "
                "отложенная выборка подтверждает улучшение, и строка "
                "«Калибровка» в отчёте говорит, применена ли она."
            ),
            style="CardHint.TLabel",
            wraplength=900,
            justify="left",
        ).grid(row=0, column=0, sticky="w")

        add_backdrop(self, self.theme)

    def set_report(self, text: str) -> None:
        self.text.configure(state="normal")
        self.text.delete("1.0", "end")
        self.text.insert("1.0", text)
        self.text.configure(state="disabled")


__all__ = ["TrainingTab"]

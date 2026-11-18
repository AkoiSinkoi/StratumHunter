"""Honest placeholder pages for modes whose data is not connected yet.

A placeholder is not a demo: it never draws invented systems or fake numbers.
It says what the mode will do, what is missing, and offers the one useful
action -- opening the settings page.
"""

from __future__ import annotations

import tkinter as tk
from tkinter import ttk
from typing import Callable

from .modes import ModeSpec
from .theme import Theme, get_theme
from .widgets import Card, add_backdrop

_TERRAFORM_TEXT = (
    "Режим будет искать терраформируемые тела и показывать их карточку. "
    "Флаг «terraforming_state» уже проверен на данных Spansh, но профиля "
    "импорта или API-поиска, который выводит такие тела, ещё нет.\n\n"
    "По умолчанию результат будет содержать только «Terraformable». "
    "Посадка и подтип не фильтруются: это будут опциональные настройки "
    "будущего экрана."
)

_COLONIZATION_TEXT = (
    "Режим будет строить ветку колонизации по правилу 15 св. лет от "
    "обитаемой системы, где есть «System Colonisation Contact».\n\n"
    "Правило и условия претензии зафиксированы; не хватает данных о портах, "
    "товарах и рынках для логистики. Ветка будет строиться двумя операциями:\n"
    "• «Новая ветка» — от начальной системы, первой, где размещается станция;\n"
    "• «Продолжить ветку» — от последнего звездопорта.\n\n"
    "Пока ни одна операция не считается: данных для честного результата нет."
)


class ModePlaceholder(ttk.Frame):
    """One card that explains a mode whose screen is not built yet."""

    def __init__(
        self,
        master: tk.Misc,
        *,
        spec: ModeSpec,
        on_open_settings: Callable[[], None],
        theme: Theme | None = None,
    ) -> None:
        super().__init__(master, padding=10)
        self.spec = spec
        self._on_open_settings = on_open_settings
        self.theme = theme or get_theme(None)
        self.columnconfigure(0, weight=1)
        self._build()
        add_backdrop(self, self.theme)

    def _build(self) -> None:
        card = Card(
            self,
            title=self.spec.title,
            note="Экран-заглушка: данные ещё не подключены.",
            theme=self.theme,
        )
        card.grid(row=0, column=0, sticky="nsew")
        body = card.body
        body.columnconfigure(0, weight=1)

        text = (
            _TERRAFORM_TEXT
            if self.spec.key == "terraform"
            else _COLONIZATION_TEXT
        )
        ttk.Label(
            body,
            text=text,
            style="Card.TLabel",
            wraplength=980,
            justify="left",
        ).grid(row=0, column=0, sticky="w")
        ttk.Label(
            body,
            text=(
                "Заглушка ничего не считает и не показывает демонстрационных "
                "строк: слабый результат здесь был бы хуже отказа."
            ),
            style="CardHint.TLabel",
            wraplength=980,
            justify="left",
        ).grid(row=1, column=0, sticky="w", pady=(12, 0))
        ttk.Button(
            body,
            text="Открыть настройки",
            command=self._on_open_settings,
        ).grid(row=2, column=0, sticky="w", pady=(14, 0))


__all__ = ["ModePlaceholder"]

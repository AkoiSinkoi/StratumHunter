"""The "Настройки" tab: where the data comes from and how wide to search."""

from __future__ import annotations

import tkinter as tk
from tkinter import filedialog, ttk
from typing import Callable

from .settings import Settings

SOURCE_API = "api"
SOURCE_DATABASE = "database"


class SettingsTab(ttk.Frame):
    def __init__(
        self,
        master: tk.Misc,
        *,
        on_browse_database: Callable[[], None],
        on_import_dump: Callable[[], None],
        on_open_data_directory: Callable[[], None],
        on_save: Callable[[], None],
        data_directory: str,
    ) -> None:
        super().__init__(master, padding=14)
        self._on_save = on_save
        self.source_var = tk.StringVar(value=SOURCE_API)
        self.database_var = tk.StringVar()
        self.corridor_var = tk.StringVar(value="0")
        self.max_systems_var = tk.StringVar(value="200")
        self.base_url_var = tk.StringVar(value="https://spansh.co.uk/api")

        self.columnconfigure(1, weight=1)

        row = 0
        ttk.Label(self, text="Источник данных", style="Title.TLabel").grid(
            row=row, column=0, columnspan=3, sticky="w"
        )
        row += 1
        ttk.Radiobutton(
            self,
            text="Spansh API (по умолчанию, интернет нужен)",
            variable=self.source_var,
            value=SOURCE_API,
            command=self._sync_state,
        ).grid(row=row, column=0, columnspan=3, sticky="w", pady=(6, 0))
        row += 1
        ttk.Radiobutton(
            self,
            text="Локальная база SQLite (скачанный дамп Spansh)",
            variable=self.source_var,
            value=SOURCE_DATABASE,
            command=self._sync_state,
        ).grid(row=row, column=0, columnspan=3, sticky="w", pady=(4, 0))
        row += 1
        ttk.Label(self, text="Файл базы").grid(
            row=row, column=0, sticky="w", pady=(8, 0)
        )
        self._database_entry = ttk.Entry(self, textvariable=self.database_var)
        self._database_entry.grid(
            row=row, column=1, sticky="ew", padx=(8, 4), pady=(8, 0)
        )
        self._database_button = ttk.Button(
            self, text="Обзор...", command=on_browse_database
        )
        self._database_button.grid(row=row, column=2, pady=(8, 0))
        row += 1
        ttk.Button(
            self,
            text="Собрать базу из дампа Spansh...",
            command=on_import_dump,
        ).grid(row=row, column=0, columnspan=3, sticky="w", pady=(8, 0))
        row += 1
        ttk.Label(
            self,
            text=(
                "Дамп: galaxy.json.gz / systems.json.gz из Spansh. "
                "Импорт потоковый, файл базы создаётся заново."
            ),
            style="Hint.TLabel",
        ).grid(row=row, column=0, columnspan=3, sticky="w", pady=(2, 0))

        row += 1
        ttk.Separator(self).grid(
            row=row, column=0, columnspan=3, sticky="ew", pady=(16, 10)
        )
        row += 1
        ttk.Label(self, text="Поиск", style="Title.TLabel").grid(
            row=row, column=0, columnspan=3, sticky="w"
        )
        row += 1
        ttk.Label(self, text="Ширина коридора, св. лет").grid(
            row=row, column=0, sticky="w", pady=(6, 0)
        )
        ttk.Entry(self, textvariable=self.corridor_var, width=10).grid(
            row=row, column=1, sticky="w", padx=(8, 0), pady=(6, 0)
        )
        ttk.Label(
            self, text="0 — взять равной дистанции прыжка", style="Hint.TLabel"
        ).grid(row=row, column=2, sticky="w", pady=(6, 0))
        row += 1
        ttk.Label(self, text="Максимум систем в расчёте").grid(
            row=row, column=0, sticky="w", pady=(6, 0)
        )
        ttk.Entry(self, textvariable=self.max_systems_var, width=10).grid(
            row=row, column=1, sticky="w", padx=(8, 0), pady=(6, 0)
        )
        ttk.Label(
            self,
            text="Больше систем — дольше расчёт; на API особенно",
            style="Hint.TLabel",
        ).grid(row=row, column=2, sticky="w", pady=(6, 0))
        row += 1
        ttk.Label(self, text="Адрес API").grid(
            row=row, column=0, sticky="w", pady=(6, 0)
        )
        ttk.Entry(self, textvariable=self.base_url_var).grid(
            row=row, column=1, columnspan=2, sticky="ew", padx=(8, 0), pady=(6, 0)
        )

        row += 1
        ttk.Separator(self).grid(
            row=row, column=0, columnspan=3, sticky="ew", pady=(16, 10)
        )
        row += 1
        ttk.Label(self, text="Данные приложения").grid(
            row=row, column=0, sticky="w"
        )
        ttk.Label(
            self,
            text=data_directory,
            style="Hint.TLabel",
        ).grid(row=row, column=1, columnspan=2, sticky="w", padx=(8, 0))
        row += 1
        ttk.Button(
            self, text="Открыть папку", command=on_open_data_directory
        ).grid(row=row, column=0, sticky="w", pady=(6, 0))

        row += 1
        ttk.Button(self, text="Сохранить настройки", command=self._on_save).grid(
            row=row, column=0, sticky="w", pady=(18, 0)
        )

        self._sync_state()

    # ------------------------------------------------------------------ #

    def apply(self, settings: Settings) -> None:
        self.source_var.set(
            settings.source if settings.source in {SOURCE_API, SOURCE_DATABASE} else SOURCE_API
        )
        self.database_var.set(settings.database_path)
        self.corridor_var.set(f"{settings.corridor_ly:g}")
        self.max_systems_var.set(str(settings.max_systems))
        self.base_url_var.set(settings.base_url)
        self._sync_state()

    def collect(self, settings: Settings) -> Settings:
        settings.source = (
            SOURCE_DATABASE if self.source_var.get() == SOURCE_DATABASE else SOURCE_API
        )
        settings.database_path = self.database_var.get().strip()
        settings.corridor_ly = _as_float(self.corridor_var.get(), 0.0)
        settings.max_systems = max(1, int(_as_float(self.max_systems_var.get(), 200)))
        settings.base_url = (
            self.base_url_var.get().strip() or "https://spansh.co.uk/api"
        )
        return settings

    def set_status(self, text: str) -> None:
        self._status = text

    def _sync_state(self) -> None:
        enabled = "normal" if self.source_var.get() == SOURCE_DATABASE else "disabled"
        self._database_entry.configure(state=enabled)
        self._database_button.configure(state=enabled)


def _as_float(text: str, fallback: float) -> float:
    try:
        return float(text.replace(",", ".").strip())
    except ValueError:
        return fallback


__all__ = ["SOURCE_API", "SOURCE_DATABASE", "SettingsTab"]

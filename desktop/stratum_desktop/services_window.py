"""The settings window with one status line per external service."""

from __future__ import annotations

import tkinter as tk
from tkinter import ttk
from typing import Callable, cast

from .connectivity import ServiceStatus
from .theme import DISPLAY_FONT_FAMILY, FONT_FAMILY, Theme
from .widgets import RoundedFrame, StatusPill, apply_styles
from .window_chrome import DIALOG_ALPHA, apply_window_alpha


class ServicesWindow(tk.Toplevel):
    """A non-modal window: service, state, endpoint and the check button."""

    def __init__(
        self,
        master: tk.Misc,
        *,
        theme: Theme,
        statuses: tuple[ServiceStatus, ...],
        online: bool,
        source: str,
        on_check: Callable[[], None],
        on_close: Callable[[], None] | None = None,
    ) -> None:
        super().__init__(master)
        self._theme = theme
        self._on_check = on_check
        self._on_close = on_close
        self._rows: dict[str, tuple[tk.Label, tk.Label]] = {}
        self._panels: dict[str, RoundedFrame] = {}
        self._dots: dict[str, tk.Canvas] = {}
        self._statuses = statuses

        self.title("Stratum Hunter — доступность сервисов")
        self.configure(background=theme.window_bg)
        self.geometry("760x500")
        self.minsize(620, 440)
        self.transient(cast(tk.Wm, master))
        apply_styles(self, theme)
        apply_window_alpha(self, DIALOG_ALPHA)
        self.protocol("WM_DELETE_WINDOW", self._close)

        outer = tk.Frame(self, background=theme.window_bg, padx=18, pady=16)
        outer.pack(fill="both", expand=True)

        top = tk.Frame(outer, background=theme.window_bg)
        top.pack(fill="x")
        tk.Label(
            top,
            text="ДОСТУПНОСТЬ СЕРВИСОВ",
            background=theme.window_bg,
            foreground=theme.accent_fg,
            font=(DISPLAY_FONT_FAMILY, 13, "bold"),
            anchor="w",
        ).pack(side="left")
        self._pill = StatusPill(
            top,
            theme=theme,
            online=online,
            text="Live" if online else "Offline",
        )
        self._pill.pack(side="right")

        self._mode_var = tk.StringVar()
        tk.Label(
            outer,
            textvariable=self._mode_var,
            background=theme.window_bg,
            foreground=theme.muted_fg,
            font=(FONT_FAMILY, 9),
            anchor="w",
        ).pack(fill="x", pady=(4, 0))

        # Each service is its own small panel, the way the system menu frames
        # every item: a rounded surface with the same edge as the input fields.
        # A single card with divider lines made the endpoints look like one
        # long list instead of separate things to check.
        tk.Label(
            outer,
            text="СЕРВИСЫ",
            background=theme.window_bg,
            foreground=theme.accent_fg,
            font=(DISPLAY_FONT_FAMILY, 10, "bold"),
            anchor="w",
        ).pack(fill="x", pady=(14, 0))

        rows_host = tk.Frame(outer, background=theme.window_bg)
        rows_host.pack(fill="both", expand=True, pady=(8, 0))
        for status in statuses:
            self._rows[status.key] = self._add_service_card(rows_host, status)

        footer = tk.Frame(outer, background=theme.window_bg)
        footer.pack(fill="x", pady=(12, 0))
        self._check_button = ttk.Button(
            footer,
            text="Проверить доступ",
            style="Accent.TButton",
            command=self._check,
        )
        self._check_button.pack(side="left")
        self._hint_var = tk.StringVar(
            value="Ключи не нужны: проверяется ответ сервиса и файл базы."
        )
        tk.Label(
            footer,
            textvariable=self._hint_var,
            background=theme.window_bg,
            foreground=theme.muted_fg,
            font=(FONT_FAMILY, 9),
        ).pack(side="left", padx=(12, 0))
        ttk.Button(footer, text="Закрыть", command=self._close).pack(
            side="right"
        )

        self.set_state(
            statuses, online=online, checking=False, source=source
        )

    def set_state(
        self,
        statuses: tuple[ServiceStatus, ...],
        *,
        online: bool,
        checking: bool,
        source: str,
    ) -> None:
        self._statuses = statuses
        self._pill.set_status(online, "Live" if online else "Offline")
        if source == "api":
            self._mode_var.set("Режим: Spansh API — нужен интернет.")
        else:
            self._mode_var.set(
                "Режим: локальная база SQLite — интернет не используется, "
                "поэтому индикатор Offline."
            )
        for status in statuses:
            row = self._rows.get(status.key)
            if row is None:
                continue
            state, detail = row
            if not status.checked:
                colour = self._theme.muted_fg
                halo = self._theme.button_active_bg
            elif status.ok:
                colour = self._theme.status_ok_fg
                halo = self._theme.status_ok_dim_fg
            else:
                colour = self._theme.status_off_fg
                halo = self._theme.status_off_dim_fg
            state.configure(text=status.state_text, foreground=colour)
            detail.configure(text=_detail_text(status))
            dot = self._dots.get(status.key)
            if dot is not None:
                dot.itemconfigure("halo", fill=halo)
                dot.itemconfigure("dot", fill=colour)
        self._check_button.configure(
            state="disabled" if checking else "normal",
            text="Проверяю..." if checking else "Проверить доступ",
        )
        if checking:
            self._hint_var.set("Проверяю сервисы...")
        else:
            self._hint_var.set(
                "Ключи не нужны: проверяется ответ сервиса и файл базы."
            )

    def _add_service_card(
        self, host: tk.Misc, status: ServiceStatus
    ) -> tuple[tk.Label, tk.Label]:
        """Build one menu-like panel for ``status`` and return its labels."""
        panel = RoundedFrame(
            host,
            theme=self._theme,
            radius=8,
            padding=4,
            fill=self._theme.button_bg,
            outline=self._theme.field_border_fg,
        )
        panel.pack(fill="x", pady=(0, 6))
        self._panels[status.key] = panel

        body = tk.Frame(panel.content, background=self._theme.button_bg)
        body.pack(fill="x", padx=10, pady=3)
        # Name, endpoint and state share one line: two stacked lines made the
        # panels look like windows of their own and pushed the footer away.
        body.columnconfigure(1, weight=1)

        tk.Label(
            body,
            text=status.title,
            background=self._theme.button_bg,
            foreground=self._theme.text_fg,
            font=(DISPLAY_FONT_FAMILY, 10, "bold"),
            anchor="w",
        ).grid(row=0, column=0, sticky="w")
        detail = tk.Label(
            body,
            text=_detail_text(status),
            background=self._theme.button_bg,
            foreground=self._theme.muted_fg,
            font=(FONT_FAMILY, 9),
            anchor="w",
            justify="left",
        )
        detail.grid(row=0, column=1, sticky="w", padx=(12, 0))
        dot = tk.Canvas(
            body,
            width=14,
            height=14,
            background=self._theme.button_bg,
            highlightthickness=0,
            borderwidth=0,
        )
        dot.create_oval(
            1, 1, 13, 13, fill=self._theme.button_active_bg, outline="", tags="halo"
        )
        dot.create_oval(
            4, 4, 10, 10, fill=self._theme.muted_fg, outline="", tags="dot"
        )
        dot.grid(row=0, column=2, sticky="e", padx=(12, 0))
        self._dots[status.key] = dot
        state = tk.Label(
            body,
            text=status.state_text,
            background=self._theme.button_bg,
            foreground=self._theme.muted_fg,
            font=(FONT_FAMILY, 9, "bold"),
            anchor="e",
        )
        state.grid(row=0, column=3, sticky="e", padx=(8, 0))
        return state, detail

    def _check(self) -> None:
        self._on_check()

    def _close(self) -> None:
        if self._on_close is not None:
            self._on_close()
        self.destroy()


def _detail_text(status: ServiceStatus) -> str:
    """Endpoint and detail in one line; the base row has no endpoint."""
    if not status.url or status.url == "—":
        return status.detail
    return f"{status.url} · {status.detail}"


__all__ = ["ServicesWindow"]

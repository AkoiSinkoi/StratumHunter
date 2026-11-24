"""The "Обучение" tab: a gated model update and the contradiction review.

The model must never be replaced silently.  "Проверить дообучение" only builds
a candidate and leaves it on screen; the active model changes when the
commander presses "Применить" and confirms.  Contradictions live on the second
tab, where a verdict either keeps the row in training (model or rule error) or
removes it from the next dataset (stale data, skipped body, bad evidence).
"""

from __future__ import annotations

import tkinter as tk
from functools import partial
from tkinter import ttk
from typing import Callable, Mapping, Sequence

from .labeling import (
    SURPRISE_RULE_ERROR,
    SURPRISE_UNEXPECTED_NEGATIVE,
    SURPRISE_UNEXPECTED_POSITIVE,
    Surprise,
)
from .reviews import (
    RESOLUTION_BAD_EVIDENCE,
    RESOLUTION_MODEL_ERROR,
    RESOLUTION_PLAYER_SKIPPED,
    RESOLUTION_RULE_ERROR,
    RESOLUTION_STALE_DATA,
    RESOLUTION_TITLES,
    RESOLUTION_UNREVIEWED,
)
from .theme import MONO_FONT_FAMILY, Theme, get_theme
from .widgets import Card, CardTabs, Column, RowSpec, ScrollTable, add_backdrop

REVIEW_COLUMNS: tuple[Column, ...] = (
    Column("system", "Система", 150, "w"),
    Column("body", "Тело", 170, "w"),
    Column("kind", "Противоречие", 150, "w"),
    Column("label", "Метка", 85, "center"),
    Column("predicted", "Прогноз", 75, "center"),
    Column("evidence", "Доказательства", 300, "w"),
    Column("resolution", "Разбор", 130, "w"),
)

_KIND_TITLES = {
    SURPRISE_RULE_ERROR: "ошибка правила",
    SURPRISE_UNEXPECTED_POSITIVE: "неожиданная находка",
    SURPRISE_UNEXPECTED_NEGATIVE: "неожиданная пустота",
}

_LABEL_TITLES = {
    "positive": "находка",
    "negative": "пусто",
    "unknown": "неизвестно",
    "censored": "не проверено",
}


def _short(text: str, limit: int = 140) -> str:
    text = " ".join(text.split())
    return text if len(text) <= limit else text[: limit - 1] + "…"


class TrainingTab(ttk.Frame):
    def __init__(
        self,
        master: tk.Misc,
        *,
        on_refresh: Callable[[], None],
        on_reset: Callable[[], None],
        on_rollback: Callable[[], None],
        on_open_observations: Callable[[], None],
        on_apply: Callable[[], None] | None = None,
        on_resolve: Callable[[Surprise, str], None] | None = None,
        on_training_mode: Callable[[bool], None] | None = None,
        on_ips_weighting: Callable[[bool], None] | None = None,
        training_mode: bool = False,
        ips_weighting: bool = False,
        theme: Theme | None = None,
    ) -> None:
        super().__init__(master, padding=14)
        self.theme = theme or get_theme(None)
        self._on_apply = on_apply
        self._on_resolve = on_resolve
        self._on_training_mode = on_training_mode
        self._on_ips_weighting = on_ips_weighting
        self._surprises: tuple[Surprise, ...] = ()
        self._resolutions: dict[tuple[str, int, str], str] = {}
        self._selected: int | None = None
        self.training_var = tk.BooleanVar(value=training_mode)
        self.ips_var = tk.BooleanVar(value=ips_weighting)
        self.columnconfigure(0, weight=1)
        self.rowconfigure(1, weight=1)

        header = ttk.Frame(self)
        header.grid(row=0, column=0, sticky="ew", pady=(0, 8))
        header.columnconfigure(4, weight=1)
        add_backdrop(header, self.theme)
        ttk.Button(header, text="Пересчитать отчёт", command=on_refresh).grid(
            row=0, column=0
        )
        ttk.Button(header, text="Сбросить модель", command=on_reset).grid(
            row=0, column=1, padx=(8, 0)
        )
        ttk.Button(header, text="Откатить модель", command=on_rollback).grid(
            row=0, column=2, padx=(8, 0)
        )
        ttk.Button(
            header, text="Файл наблюдений", command=on_open_observations
        ).grid(row=0, column=3, padx=(8, 0))
        self.training_check = ttk.Checkbutton(
            header,
            text="Режим обучения: проверочные остановки",
            variable=self.training_var,
            command=self._toggle_training,
            style="Card.TCheckbutton",
        )
        self.training_check.grid(row=0, column=4, sticky="e", padx=(12, 0))

        card = Card(
            self,
            title="Обучение и противоречия",
            note=(
                "Кандидат публикуется только по кнопке «Применить». "
                "Разбор противоречия решает, попадёт ли строка в следующий датасет."
            ),
            theme=self.theme,
        )
        card.grid(row=1, column=0, sticky="nsew")
        card.body.rowconfigure(0, weight=1)
        card.body.columnconfigure(0, weight=1)
        self._tabs = CardTabs(card.body, theme=self.theme)
        self._tabs.grid(row=0, column=0, sticky="nsew")

        self._learn_page = ttk.Frame(
            self._tabs, style="Card.TFrame", padding=(0, 8, 0, 0)
        )
        self._build_learn_page(self._learn_page)
        self._tabs.add(self._learn_page, text="Дообучение")

        self._review_page = ttk.Frame(
            self._tabs, style="Card.TFrame", padding=(0, 8, 0, 0)
        )
        self._build_review_page(self._review_page)
        self._tabs.add(self._review_page, text="Противоречия")

        self._bias_page = ttk.Frame(
            self._tabs, style="Card.TFrame", padding=(0, 8, 0, 0)
        )
        self._build_bias_page(self._bias_page)
        self._tabs.add(self._bias_page, text="Смещение")

        add_backdrop(self, self.theme)

    # ------------------------------------------------------------------ #
    # Construction
    # ------------------------------------------------------------------ #

    def _build_learn_page(self, page: ttk.Frame) -> None:
        page.columnconfigure(0, weight=1)
        page.rowconfigure(3, weight=1)

        self.learning_summary_var = tk.StringVar(value="Кандидата нет.")
        self.learning_detail_var = tk.StringVar(value="")
        ttk.Label(
            page,
            textvariable=self.learning_summary_var,
            style="CardTitle.TLabel",
            wraplength=760,
            justify="left",
        ).grid(row=0, column=0, sticky="w")
        ttk.Label(
            page,
            textvariable=self.learning_detail_var,
            style="CardHint.TLabel",
            wraplength=760,
            justify="left",
        ).grid(row=1, column=0, sticky="w", pady=(4, 0))

        actions = ttk.Frame(page, style="Card.TFrame")
        actions.grid(row=2, column=0, sticky="w", pady=(10, 8))
        self.apply_button = ttk.Button(
            actions,
            text="Применить",
            style="Accent.TButton",
            command=self._apply,
            state="disabled",
        )
        self.apply_button.grid(row=0, column=0)
        ttk.Label(
            actions,
            text="Активная модель не меняется до подтверждения.",
            style="CardHint.TLabel",
        ).grid(row=0, column=1, padx=(10, 0))

        text_frame = ttk.Frame(page, style="Card.TFrame")
        text_frame.grid(row=3, column=0, sticky="nsew")
        text_frame.columnconfigure(0, weight=1)
        text_frame.rowconfigure(0, weight=1)
        self.report_text = tk.Text(
            text_frame,
            height=14,
            wrap="word",
            background=self.theme.window_bg,
            foreground=self.theme.text_fg,
            insertbackground=self.theme.text_fg,
            relief="flat",
            font=(MONO_FONT_FAMILY, 9),
            padx=8,
            pady=6,
        )
        self.report_text.grid(row=0, column=0, sticky="nsew")
        scrollbar = ttk.Scrollbar(
            text_frame, orient="vertical", command=self.report_text.yview
        )
        scrollbar.grid(row=0, column=1, sticky="ns")
        self.report_text.configure(yscrollcommand=scrollbar.set)
        self.report_text.configure(state="disabled")

    def _build_bias_page(self, page: ttk.Frame) -> None:
        page.columnconfigure(0, weight=1)
        page.rowconfigure(3, weight=1)
        self.bias_summary_var = tk.StringVar(value="Отчёт ещё не построен.")
        ttk.Label(
            page,
            textvariable=self.bias_summary_var,
            style="CardTitle.TLabel",
            wraplength=760,
            justify="left",
        ).grid(row=0, column=0, sticky="w")
        ttk.Label(
            page,
            text=(
                "Отчёт показывает, какие строки модель предложила и какие из "
                "них получили метку. IPS-веса не обязательны: они включаются "
                "только когда выборки достаточно, и никогда не меняют holdout."
            ),
            style="CardHint.TLabel",
            wraplength=760,
            justify="left",
        ).grid(row=1, column=0, sticky="w", pady=(4, 8))

        bias_controls = ttk.Frame(page, style="Card.TFrame")
        bias_controls.grid(row=2, column=0, sticky="ew", pady=(0, 8))
        bias_controls.columnconfigure(1, weight=1)
        self.ips_check = ttk.Checkbutton(
            bias_controls,
            text="IPS-веса в обучении",
            variable=self.ips_var,
            command=self._toggle_ips,
            style="Card.TCheckbutton",
        )
        self.ips_check.grid(row=0, column=0, sticky="w")
        self.ips_hint_var = tk.StringVar(
            value=(
                "Условие: ≥20 меток, обе метки и эффективная выборка ≥10."
            )
        )
        ttk.Label(
            bias_controls,
            textvariable=self.ips_hint_var,
            style="CardHint.TLabel",
            wraplength=620,
            justify="left",
        ).grid(row=0, column=1, sticky="w", padx=(12, 0))

        text_frame = ttk.Frame(page, style="Card.TFrame")
        text_frame.grid(row=3, column=0, sticky="nsew")
        text_frame.columnconfigure(0, weight=1)
        text_frame.rowconfigure(0, weight=1)
        self.bias_text = tk.Text(
            text_frame,
            height=16,
            wrap="word",
            background=self.theme.window_bg,
            foreground=self.theme.text_fg,
            insertbackground=self.theme.text_fg,
            relief="flat",
            font=(MONO_FONT_FAMILY, 9),
            padx=8,
            pady=6,
        )
        self.bias_text.grid(row=0, column=0, sticky="nsew")
        scrollbar = ttk.Scrollbar(
            text_frame, orient="vertical", command=self.bias_text.yview
        )
        scrollbar.grid(row=0, column=1, sticky="ns")
        self.bias_text.configure(yscrollcommand=scrollbar.set)
        self.bias_text.configure(state="disabled")

    def _build_review_page(self, page: ttk.Frame) -> None:
        page.columnconfigure(0, weight=1)
        page.rowconfigure(1, weight=1)
        ttk.Label(
            page,
            text=(
                "Противоречие — это место, где журнал спорит с моделью или "
                "правилом. Выберите строку и укажите, чья это ошибка. "
                "«Ошибка модели» и «ошибка правила» остаются в обучении; "
                "остальные разборы исключают строку из следующего датасета."
            ),
            style="CardHint.TLabel",
            wraplength=820,
            justify="left",
        ).grid(row=0, column=0, sticky="w")
        self.review_table = ScrollTable(
            page,
            REVIEW_COLUMNS,
            height=300,
            theme=self.theme,
            on_select=self._on_review_selected,
        )
        self.review_table.grid(row=1, column=0, sticky="nsew", pady=(8, 0))

        actions = ttk.Frame(page, style="Card.TFrame")
        actions.grid(row=2, column=0, sticky="w", pady=(10, 0))
        self._resolution_buttons: list[ttk.Button] = []
        for index, (resolution, title) in enumerate(
            (
                (RESOLUTION_MODEL_ERROR, "Ошибка модели"),
                (RESOLUTION_RULE_ERROR, "Ошибка правила"),
                (RESOLUTION_STALE_DATA, "Устаревшие данные"),
                (RESOLUTION_PLAYER_SKIPPED, "Пропущено"),
                (RESOLUTION_BAD_EVIDENCE, "Плохое доказательство"),
                (RESOLUTION_UNREVIEWED, "Сбросить разбор"),
            )
        ):
            button = ttk.Button(
                actions,
                text=title,
                command=partial(self._resolve_selected, resolution),
                state="disabled",
            )
            button.grid(
                row=index // 3,
                column=index % 3,
                sticky="w",
                padx=(0 if index % 3 == 0 else 8, 0),
                pady=(0 if index < 3 else 6, 0),
            )
            self._resolution_buttons.append(button)

        self.review_hint_var = tk.StringVar(value="Противоречий нет.")
        ttk.Label(
            page,
            textvariable=self.review_hint_var,
            style="CardHint.TLabel",
            wraplength=820,
            justify="left",
        ).grid(row=3, column=0, sticky="w", pady=(8, 0))

    # ------------------------------------------------------------------ #
    # State
    # ------------------------------------------------------------------ #

    def set_report(self, text: str) -> None:
        self.report_text.configure(state="normal")
        self.report_text.delete("1.0", "end")
        self.report_text.insert("1.0", text)
        self.report_text.configure(state="disabled")

    def set_bias(self, text: str, *, summary: str = "") -> None:
        """Replace the propensity report without touching the review table."""
        self.bias_summary_var.set(summary or "Отчёт о смещении")
        self.bias_text.configure(state="normal")
        self.bias_text.delete("1.0", "end")
        self.bias_text.insert("1.0", text)
        self.bias_text.configure(state="disabled")

    @property
    def training_mode(self) -> bool:
        return bool(self.training_var.get())

    @property
    def ips_weighting(self) -> bool:
        return bool(self.ips_var.get())

    def set_training_mode(self, enabled: bool) -> None:
        self.training_var.set(bool(enabled))

    def set_ips_weighting(self, enabled: bool) -> None:
        self.ips_var.set(bool(enabled))

    def set_ips_status(self, text: str) -> None:
        """Explain whether the guard currently allows IPS weights."""
        self.ips_hint_var.set(text)

    def _toggle_training(self) -> None:
        if self._on_training_mode is not None:
            self._on_training_mode(self.training_mode)

    def _toggle_ips(self) -> None:
        if self._on_ips_weighting is not None:
            self._on_ips_weighting(self.ips_weighting)

    def set_learning(
        self, *, summary: str, detail: str = "", ready: bool = False
    ) -> None:
        """Show whether a candidate waits for the explicit "Применить"."""
        self.learning_summary_var.set(summary)
        self.learning_detail_var.set(detail)
        self.apply_button.configure(state="normal" if ready else "disabled")

    def set_review(
        self,
        surprises: Sequence[Surprise],
        resolutions: Mapping[tuple[str, int, str], str] | None = None,
    ) -> None:
        """Replace the contradiction table and the verdict shown for each row."""
        self._surprises = tuple(surprises)
        self._resolutions = dict(resolutions or {})
        if not self._surprises:
            self._selected = None
        elif self._selected is None or self._selected >= len(self._surprises):
            self._selected = 0
        self._render_reviews()

    def focus_review(self) -> None:
        """Bring the review tab forward, used by the arrival card."""
        self._tabs.select(1)
        for index, surprise in enumerate(self._surprises):
            if self._resolution_for(surprise) == RESOLUTION_UNREVIEWED:
                self._selected = index
                break
        self._render_reviews()

    def selected_surprise(self) -> Surprise | None:
        if self._selected is None:
            return None
        if 0 <= self._selected < len(self._surprises):
            return self._surprises[self._selected]
        return None

    # ------------------------------------------------------------------ #
    # Review actions
    # ------------------------------------------------------------------ #

    def _resolution_for(self, surprise: Surprise) -> str:
        return self._resolutions.get(surprise.key, RESOLUTION_UNREVIEWED)

    def _render_reviews(self) -> None:
        rows: list[RowSpec] = []
        for index, surprise in enumerate(self._surprises):
            resolution = self._resolution_for(surprise)
            predicted = (
                f"{surprise.predicted:.0%}"
                if surprise.predicted is not None
                else "—"
            )
            rows.append(
                RowSpec(
                    values={
                        "system": surprise.system_name or "—",
                        "body": surprise.body_name,
                        "kind": _KIND_TITLES.get(surprise.kind, surprise.kind),
                        "label": _LABEL_TITLES.get(surprise.label, surprise.label),
                        "predicted": predicted,
                        "evidence": _short("; ".join(surprise.evidence)),
                        "resolution": RESOLUTION_TITLES.get(
                            resolution, resolution
                        ),
                    },
                    highlight=index == self._selected,
                )
            )
        self.review_table.render(rows)

        selected = self.selected_surprise()
        if selected is None:
            self.review_hint_var.set(
                "Противоречий нет. Это не значит, что модель верна: "
                "просто журнал пока не спорит с ней."
            )
        else:
            resolution = self._resolution_for(selected)
            evidence = "; ".join(selected.evidence) or "доказательств нет"
            self.review_hint_var.set(
                f"{selected.system_name} · {selected.body_name} · "
                f"{_KIND_TITLES.get(selected.kind, selected.kind)} · "
                f"сейчас: {RESOLUTION_TITLES.get(resolution, resolution)} · "
                f"{evidence}"
            )
        state = "normal" if selected is not None else "disabled"
        for button in self._resolution_buttons:
            button.configure(state=state)

    def _on_review_selected(self, index: int) -> None:
        if 0 <= index < len(self._surprises):
            self._selected = index
            self._render_reviews()

    def _resolve_selected(self, resolution: str) -> None:
        surprise = self.selected_surprise()
        if surprise is None or self._on_resolve is None:
            return
        self._on_resolve(surprise, resolution)

    def _apply(self) -> None:
        if self._on_apply is not None:
            self._on_apply()


__all__ = ["REVIEW_COLUMNS", "TrainingTab"]

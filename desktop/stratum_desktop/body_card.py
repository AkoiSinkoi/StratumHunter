"""The body card: the branches a planet satisfies and the factors behind it.

The percentage in the top-ten table comes from the model.  The card answers the
other question -- *why* the planet is there at all -- by reading one body
against the rule pack.  It is a separate window because the table has no room
for it and because the card, like the services window, is a place for reading
rather than for editing the route.
"""

from __future__ import annotations

import tkinter as tk
from tkinter import ttk
from typing import Callable, Sequence, cast

from .explain import BranchVerdict, Explanation, Factor, explain_body
from .labeling import (
    LABEL_CENSORED,
    LABEL_NEGATIVE,
    LABEL_POSITIVE,
    BodyLabel,
)
from .planner import PlanetPick
from .rules import RulePack, VariantRule
from .theme import DISPLAY_FONT_FAMILY, FONT_FAMILY, Theme
from .widgets import Card, Column, RowSpec, ScrollTable, apply_styles
from .window_chrome import DIALOG_ALPHA, apply_window_alpha

FACTOR_COLUMNS: tuple[Column, ...] = (
    Column("branch", "Ветка", 150, "w"),
    Column("factor", "Условие", 120, "w"),
    Column("actual", "Тело", 120, "w"),
    Column("window", "Окно", 250, "w"),
    Column("verdict", "Итог", 150, "w"),
)

_TIER_TITLES = {"high": "высокий", "standard": "обычный"}


class BodyCardWindow(tk.Toplevel):
    """A non-modal card for the planet under the cursor."""

    def __init__(
        self,
        master: tk.Misc,
        *,
        theme: Theme,
        pack: RulePack,
        picks: Sequence[PlanetPick],
        selected: PlanetPick | None = None,
        include_optional: bool = False,
        label_for: Callable[[PlanetPick], BodyLabel | None] | None = None,
        on_close: Callable[[], None] | None = None,
    ) -> None:
        super().__init__(master)
        if not picks:
            raise ValueError("карточка тела требует хотя бы одну планету")
        self._theme = theme
        self._pack = pack
        self._include_optional = include_optional
        self._label_for = label_for
        self._on_close = on_close
        self.picks = tuple(picks)
        self._index = self._index_of(selected) if selected is not None else 0

        #: Kept for the tests and for the route tab: the picker moves these.
        self.current_pick: PlanetPick = self.picks[self._index]
        self.explanation: Explanation | None = None
        self.factor_rows: list[RowSpec] = []

        self.title("Stratum Hunter — карточка тела")
        self.configure(background=theme.window_bg)
        self.geometry("960x680")
        self.minsize(760, 540)
        self.transient(cast(tk.Wm, master))
        apply_styles(self, theme)
        apply_window_alpha(self, DIALOG_ALPHA)
        self.protocol("WM_DELETE_WINDOW", self._close)

        self.pick_var = tk.StringVar()
        self.name_var = tk.StringVar()
        self.subtitle_var = tk.StringVar()
        self.matched_var = tk.StringVar()
        self.rejected_var = tk.StringVar()
        self.unverified_var = tk.StringVar()
        self.provenance_var = tk.StringVar()
        self.label_var = tk.StringVar()
        self.evidence_var = tk.StringVar()

        self._build()
        self.select(self._index)

    # -- public ---------------------------------------------------------- #

    def select(self, index: int) -> None:
        """Show the pick at ``index`` in :attr:`picks`."""
        if not 0 <= index < len(self.picks):
            return
        self._index = index
        self.pick_box.current(index)
        self._refresh()

    def select_pick(self, pick: PlanetPick) -> None:
        """Show ``pick`` if it is one of the planets this card was opened on."""
        self.select(self._index_of(pick))

    def set_include_optional(self, enabled: bool) -> None:
        """Include or hide the optional branches without reopening the card."""
        self._include_optional = bool(enabled)
        self._refresh()

    # -- layout ---------------------------------------------------------- #

    def _build(self) -> None:
        outer = tk.Frame(
            self, background=self._theme.window_bg, padx=18, pady=16
        )
        outer.pack(fill="both", expand=True)
        outer.columnconfigure(0, weight=1)
        outer.rowconfigure(4, weight=1)

        heading = tk.Frame(outer, background=self._theme.window_bg)
        heading.grid(row=0, column=0, sticky="ew")
        tk.Label(
            heading,
            text="КАРТОЧКА ТЕЛА",
            background=self._theme.window_bg,
            foreground=self._theme.accent_fg,
            font=(DISPLAY_FONT_FAMILY, 13, "bold"),
            anchor="w",
        ).pack(side="left")
        tk.Label(
            heading,
            textvariable=self.provenance_var,
            background=self._theme.window_bg,
            foreground=self._theme.muted_fg,
            font=(FONT_FAMILY, 9),
            anchor="e",
            justify="right",
        ).pack(side="right")

        tk.Label(
            outer,
            textvariable=self.name_var,
            background=self._theme.window_bg,
            foreground=self._theme.text_fg,
            font=(DISPLAY_FONT_FAMILY, 18, "bold"),
            anchor="w",
        ).grid(row=1, column=0, sticky="ew", pady=(8, 0))

        self._subtitle = tk.Label(
            outer,
            textvariable=self.subtitle_var,
            background=self._theme.window_bg,
            foreground=self._theme.muted_fg,
            font=(FONT_FAMILY, 10),
            anchor="w",
            justify="left",
        )
        self._subtitle.grid(row=2, column=0, sticky="ew", pady=(2, 0))

        picker = tk.Frame(outer, background=self._theme.window_bg)
        picker.grid(row=3, column=0, sticky="ew", pady=(10, 0))
        tk.Label(
            picker,
            text="Планета:",
            background=self._theme.window_bg,
            foreground=self._theme.muted_fg,
            font=(FONT_FAMILY, 9),
        ).pack(side="left")
        self.pick_box = ttk.Combobox(
            picker,
            textvariable=self.pick_var,
            state="readonly",
            width=56,
        )
        self.pick_box.configure(
            values=[_pick_label(pick) for pick in self.picks]
        )
        self.pick_box.pack(side="left", padx=(8, 0))
        self.pick_box.bind("<<ComboboxSelected>>", self._on_pick)
        tk.Label(
            picker,
            text="Двойной щелчок по планете в таблице тоже открывает карточку.",
            background=self._theme.window_bg,
            foreground=self._theme.muted_fg,
            font=(FONT_FAMILY, 9),
        ).pack(side="left", padx=(12, 0))

        self.card = Card(
            outer,
            title="Ветки и факторы",
            note=(
                "Проверены атмосфера, тип тела, T, g, P и вулканизм. "
                "Процент считает модель; ветки — правила SrvSurvey."
            ),
            theme=self._theme,
        )
        self.card.grid(row=4, column=0, sticky="nsew", pady=(10, 8))
        self.card.body.rowconfigure(2, weight=1)
        self.card.body.columnconfigure(0, weight=1)

        self._status_label = tk.Label(
            self.card.body,
            textvariable=self.label_var,
            background=self._theme.panel_bg,
            foreground=self._theme.text_fg,
            font=(DISPLAY_FONT_FAMILY, 9, "bold"),
            anchor="w",
            justify="left",
        )
        self._status_label.grid(row=0, column=0, sticky="ew")
        self._evidence_label = tk.Label(
            self.card.body,
            textvariable=self.evidence_var,
            background=self._theme.panel_bg,
            foreground=self._theme.muted_fg,
            font=(FONT_FAMILY, 9),
            anchor="w",
            justify="left",
        )
        self._evidence_label.grid(row=1, column=0, sticky="ew", pady=(2, 0))

        self.factors_table = ScrollTable(
            self.card.body,
            FACTOR_COLUMNS,
            height=280,
            theme=self._theme,
        )
        self.factors_table.grid(row=2, column=0, sticky="nsew", pady=(8, 0))

        self._matched_label = tk.Label(
            self.card.body,
            textvariable=self.matched_var,
            background=self._theme.panel_bg,
            foreground=self._theme.text_fg,
            font=(DISPLAY_FONT_FAMILY, 9, "bold"),
            anchor="w",
            justify="left",
        )
        self._matched_label.grid(row=3, column=0, sticky="ew", pady=(8, 0))
        self._rejected_label = tk.Label(
            self.card.body,
            textvariable=self.rejected_var,
            background=self._theme.panel_bg,
            foreground=self._theme.status_off_fg,
            font=(FONT_FAMILY, 9),
            anchor="w",
            justify="left",
        )
        self._rejected_label.grid(row=4, column=0, sticky="ew", pady=(4, 0))
        self._unverified_label = tk.Label(
            self.card.body,
            textvariable=self.unverified_var,
            background=self._theme.panel_bg,
            foreground=self._theme.muted_fg,
            font=(FONT_FAMILY, 9),
            anchor="w",
            justify="left",
        )
        self._unverified_label.grid(row=5, column=0, sticky="ew", pady=(4, 0))
        self.card.body.bind("<Configure>", self._on_body_configure)

        footer = tk.Frame(outer, background=self._theme.window_bg)
        footer.grid(row=5, column=0, sticky="ew")
        tk.Label(
            footer,
            textvariable=self.provenance_var,
            background=self._theme.window_bg,
            foreground=self._theme.muted_fg,
            font=(FONT_FAMILY, 9),
            anchor="w",
            justify="left",
        ).pack(side="left")
        ttk.Button(footer, text="Закрыть", command=self._close).pack(
            side="right"
        )

    # -- data ------------------------------------------------------------ #

    def _refresh(self) -> None:
        pick = self.picks[self._index]
        self.current_pick = pick
        explanation = explain_body(
            pick.body, self._pack, include_optional=self._include_optional
        )
        self.explanation = explanation

        self.name_var.set(pick.body.name or "Без имени")
        self.subtitle_var.set(
            f"{pick.system.name} · #{pick.rank} в топ-10 · "
            f"вероятность {pick.probability:.0%} · "
            f"класс {_TIER_TITLES.get(pick.tier, '—')} · "
            f"атмосфера {explanation.atmosphere or '—'}"
        )
        self.provenance_var.set(
            f"{explanation.pack_title} · версия {explanation.pack_version} · "
            f"{explanation.source_name}, проверено {explanation.reviewed}."
        )
        self._refresh_label(pick)

        self.factor_rows = self._rows(explanation)
        self.factors_table.render(self.factor_rows)
        self.matched_var.set(_matched_text(explanation))
        rejected = _rejected_text(explanation)
        self.rejected_var.set(rejected)
        if rejected:
            self._rejected_label.grid()
        else:
            self._rejected_label.grid_remove()
        unverified = " ".join(explanation.unverified)
        self.unverified_var.set(unverified)
        if unverified:
            self._unverified_label.grid()
        else:
            self._unverified_label.grid_remove()

    def _refresh_label(self, pick: PlanetPick) -> None:
        """Show what the journal already knows about this body, if anything."""
        label = self._label_for(pick) if self._label_for is not None else None
        if label is None:
            self.label_var.set(
                "Метка журнала: нет наблюдений — тело ещё не проверялось."
            )
            self.evidence_var.set("")
            self._status_label.configure(foreground=self._theme.muted_fg)
            self._evidence_label.grid_remove()
            return

        title = {
            LABEL_POSITIVE: "положительная",
            LABEL_NEGATIVE: "отрицательная",
            LABEL_CENSORED: "не проверено",
        }.get(label.label, "пока неизвестна")
        source = {
            "journal": "журнал",
            "manual": "вручную",
            "plan": "план",
        }.get(label.source, label.source or "—")
        text = f"Метка журнала: {title} ({source})"
        if label.reason:
            text += f" · {label.reason}"
        if label.label_version:
            text += f" · v{label.label_version}"
        self.label_var.set(text)

        if label.label == LABEL_POSITIVE:
            colour = self._theme.accent_fg
        elif label.label == LABEL_NEGATIVE:
            colour = self._theme.status_off_fg
        else:
            colour = self._theme.muted_fg
        self._status_label.configure(foreground=colour)

        evidence = "; ".join(item for item in label.evidence if item)
        if evidence:
            self.evidence_var.set(f"Доказательства: {evidence}")
            self._evidence_label.grid()
        else:
            self.evidence_var.set("")
            self._evidence_label.grid_remove()

    def _rows(self, explanation: Explanation) -> list[RowSpec]:
        shown: tuple[BranchVerdict, ...] = (
            explanation.matched + explanation.possible
        )
        if not shown and explanation.rejected:
            # When nothing fits, the closest branch is the useful one: it shows
            # how far the body is, not just that the route said no.
            shown = (min(explanation.rejected, key=lambda item: len(item.misses)),)

        rows: list[RowSpec] = []
        for verdict in shown:
            for position, factor in enumerate(verdict.factors):
                rows.append(
                    RowSpec(
                        values={
                            "branch": (
                                _branch_title(verdict.rule)
                                if position == 0
                                else ""
                            ),
                            "factor": factor.title,
                            "actual": factor.actual,
                            "window": factor.window,
                            "verdict": _verdict_text(factor),
                        },
                        highlight=factor.failed,
                    )
                )
        return rows

    def _on_pick(self, _event: tk.Event) -> None:
        self.select(self.pick_box.current())

    def _on_body_configure(self, event: tk.Event) -> None:
        wrap = max(320, int(event.width) - 40)
        for label in (
            self._status_label,
            self._evidence_label,
            self._matched_label,
            self._rejected_label,
            self._unverified_label,
        ):
            label.configure(wraplength=wrap)
        self._subtitle.configure(wraplength=max(320, int(event.width)))

    def _index_of(self, pick: PlanetPick) -> int:
        for index, item in enumerate(self.picks):
            if item.rank == pick.rank and item.body.id64 == pick.body.id64:
                return index
        return 0

    def _close(self) -> None:
        if self._on_close is not None:
            self._on_close()
        self.destroy()


def _branch_title(rule: VariantRule) -> str:
    """The short half of ``Stratum Tectonicas — Ammonia`` for a narrow column."""
    if "—" in rule.variant:
        return rule.variant.rsplit("—", 1)[-1].strip()
    return rule.variant


def _pick_label(pick: PlanetPick) -> str:
    return f"#{pick.rank} · {pick.body.name} — {pick.system.name}"


def _verdict_text(factor: Factor) -> str:
    if factor.ok:
        return "да"
    if factor.failed:
        return f"нет — {factor.comment}" if factor.comment else "нет"
    return (
        f"не проверено — {factor.comment}"
        if factor.comment
        else "не проверено"
    )


def _hits(rule: VariantRule) -> str:
    if rule.hits is None:
        return ""
    return f" ({rule.hits:,} находок)".replace(",", " ")


def _matched_text(explanation: Explanation) -> str:
    if explanation.matched:
        return "Подходит: " + "; ".join(
            f"{verdict.rule.variant}{_hits(verdict.rule)}"
            for verdict in explanation.matched
        )
    if explanation.possible:
        return "Мало данных: " + "; ".join(
            f"{verdict.rule.variant} — не хватает "
            + ", ".join(factor.title.lower() for factor in verdict.missing)
            for verdict in explanation.possible
        )
    return "Совпавших веток нет."


def _rejected_text(explanation: Explanation) -> str:
    reasons: list[str] = []
    for verdict in explanation.rejected:
        misses = "; ".join(
            f"{factor.title.lower()} {factor.comment}"
            if factor.comment
            else f"{factor.title.lower()}: {factor.actual}"
            for factor in verdict.misses
        )
        reasons.append(f"{_branch_title(verdict.rule)}: {misses}")
    if not reasons:
        return ""
    return "Не прошли: " + " · ".join(reasons)


__all__ = ["BodyCardWindow", "FACTOR_COLUMNS"]

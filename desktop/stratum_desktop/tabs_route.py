"""The "Маршрут" tab: inputs, the systems table, the top-ten planets table."""

from __future__ import annotations

import queue
import threading
import tkinter as tk
from tkinter import ttk
from typing import Callable, Sequence

from .active import VerificationStop
from .arrival import ArrivalSummary
from .body_card import BodyCardWindow
from .labeling import BodyLabel
from .learning import (
    SeedEnvelopeSummary,
    load_seed,
    seed_envelope_summary,
)
from .planner import PlanetPick, RoutePlan, SystemCandidates, route_progress
from .rules import RulePack
from .ships import ShipContext
from .tabs_ship import ShipPanel
from .theme import DISPLAY_FONT_FAMILY, FONT_FAMILY, Theme, get_theme
from .widgets import (
    Card,
    CardTabs,
    Column,
    ProgressCard,
    ProgressLine,
    RowSpec,
    ScrollTable,
    SuggestEntry,
    add_backdrop,
)

SYSTEM_COLUMNS: tuple[Column, ...] = (
    Column("index", "№", 40, "center"),
    Column("system", "Система", 190, "w"),
    Column("distance", "От старта, св. лет", 110, "center"),
    Column("jumps", "Прыжков", 70, "center"),
    Column("bodies", "Планет", 60, "center"),
    Column("best", "Лучшая планета", 170, "w"),
    Column("temperature", "T, K", 70, "center"),
    Column("gravity", "g", 60, "center"),
    Column("pressure", "P, атм", 80, "center"),
    Column("atmosphere", "Атмосфера", 150, "w"),
    Column("arrival", "До прибытия, ls", 100, "center"),
    Column("probability", "Вероятность", 90, "center"),
    Column("top", "Топ-10", 60, "center"),
    Column("found", "Найдено", 70, "center", editable=True),
)

PLANET_COLUMNS: tuple[Column, ...] = (
    Column("index", "№", 40, "center"),
    Column("system", "Система", 190, "w"),
    Column("body", "Планета", 200, "w"),
    Column("probability", "Вероятность", 90, "center"),
    Column("tier", "Класс", 80, "center"),
    Column("temperature", "T, K", 70, "center"),
    Column("gravity", "g", 60, "center"),
    Column("pressure", "P, атм", 80, "center"),
    Column("atmosphere", "Атмосфера", 150, "w"),
    Column("arrival", "До прибытия, ls", 100, "center"),
    Column("jumps", "Прыжков", 70, "center"),
)

VERIFICATION_COLUMNS: tuple[Column, ...] = (
    Column("body", "Планета", 210, "w"),
    Column("probability", "Вероятность", 95, "center"),
    Column("prior", "Приор", 80, "center"),
    Column("divergence", "Расхождение", 100, "center"),
    Column("reasons", "Почему проверить", 430, "w"),
)

SORT_OPTIONS = {
    "Порядок облёта": "tour",
    "Сначала много планет": "bodies",
    "Сначала близко к старту": "distance",
    "Сначала вероятные системы": "probability",
}

#: How many route systems the table shows.  The marshal flies a handful of the
#: most promising stops, not two hundred: the route is long, the session is
#: short, and a table nobody can read helps nobody.  Every scored system stays in
#: ``_results`` for learning and export -- only the view is cut.
TOP_SYSTEMS = 10

SEED_ENVELOPE_COLUMNS = ("Ветка", "N", "T, K", "g", "P, атм")


class SeedEnvelopeCard(Card):
    """The route-accuracy "Seed-конверты" table as a route-page card.

    The audit page builds the same table from ``seed_positives.jsonl``.  The
    card sits beside the current-route card, so the commander can see which
    temperature, gravity and pressure box the confirmed finds actually occupy
    without leaving the route screen.
    """

    def __init__(
        self,
        master: tk.Misc,
        *,
        summary: SeedEnvelopeSummary,
        theme: Theme | None = None,
    ) -> None:
        palette = theme or get_theme(None)
        super().__init__(
            master,
            title="Seed-конверты",
            theme=palette,
        )
        self.theme = palette
        self.summary_var = tk.StringVar()
        self.envelope_rows: list[tuple[str, str, str, str, str]] = []
        self._row_widgets: list[tk.Widget] = []

        self.body.columnconfigure(0, weight=1)
        tk.Label(
            self.body,
            textvariable=self.summary_var,
            background=palette.panel_bg,
            foreground=palette.muted_fg,
            font=(FONT_FAMILY, 9),
            anchor="w",
            justify="left",
        ).grid(row=0, column=0, sticky="ew")

        self._table = ttk.Frame(self.body, style="Card.TFrame")
        self._table.grid(row=1, column=0, sticky="nsew", pady=(8, 0))
        self._table.columnconfigure(0, weight=1)
        for index, title in enumerate(SEED_ENVELOPE_COLUMNS):
            tk.Label(
                self._table,
                text=title.upper(),
                background=palette.panel_bg,
                foreground=palette.muted_fg,
                font=(DISPLAY_FONT_FAMILY, 8, "bold"),
                anchor="w" if index == 0 else "e",
            ).grid(
                row=0,
                column=index,
                sticky="ew" if index == 0 else "e",
                padx=(0 if index == 0 else 8, 0),
            )
        tk.Frame(
            self._table, height=1, background=palette.border_fg
        ).grid(row=1, column=0, columnspan=5, sticky="ew", pady=(4, 0))

        self.render(summary)

    def render(self, summary: SeedEnvelopeSummary) -> None:
        """Rebuild the table from one audit summary."""
        for widget in self._row_widgets:
            widget.destroy()
        self._row_widgets.clear()
        self.envelope_rows.clear()

        if summary.total:
            self.summary_var.set(
                f"Подтверждённых находок: {summary.total} · max T "
                f"{summary.max_temperature:.2f} K · выше "
                f"{summary.soft_ceiling:g} K: {summary.above_soft_ceiling}"
            )
        else:
            self.summary_var.set(
                "Нет данных аудита: seed_positives.jsonl не найден."
            )

        if not summary.envelopes:
            label = tk.Label(
                self._table,
                text="Нет данных аудита.",
                background=self.theme.panel_bg,
                foreground=self.theme.muted_fg,
                font=(FONT_FAMILY, 9),
                anchor="w",
            )
            label.grid(row=2, column=0, columnspan=5, sticky="w", pady=(4, 0))
            self._row_widgets.append(label)
            return

        for row_index, atmosphere in enumerate(sorted(summary.envelopes), start=2):
            item = summary.envelopes[atmosphere]
            values = (
                atmosphere,
                str(int(item["count"])),
                f"{float(item['min_temperature']):.1f}–"
                f"{float(item['max_temperature']):.1f}",
                f"{float(item['min_gravity']):.2f}–"
                f"{float(item['max_gravity']):.2f}",
                f"{float(item['min_pressure']):.3f}–"
                f"{float(item['max_pressure']):.3f}",
            )
            self.envelope_rows.append(values)
            for column, text in enumerate(values):
                label = tk.Label(
                    self._table,
                    text=text,
                    background=self.theme.panel_bg,
                    foreground=(
                        self.theme.accent_fg
                        if column == 1
                        else self.theme.text_fg
                    ),
                    font=(
                        DISPLAY_FONT_FAMILY,
                        9,
                        "bold" if column == 1 else "normal",
                    ),
                    anchor="w" if column == 0 else "e",
                )
                label.grid(
                    row=row_index,
                    column=column,
                    sticky="ew" if column == 0 else "e",
                    padx=(0 if column == 0 else 8, 0),
                    pady=(4, 0),
                )
                self._row_widgets.append(label)


class RouteTab(ttk.Frame):
    def __init__(
        self,
        master: tk.Misc,
        *,
        on_calculate: Callable[[], None],
        on_cancel: Callable[[], None],
        on_learn: Callable[[], None],
        on_export: Callable[[], None],
        on_copy_planets: Callable[[], None],
        theme: Theme | None = None,
        on_progress_changed: Callable[[str, float | None], None] | None = None,
        on_ship_reload: Callable[[], None] | None = None,
        on_ship_pick: Callable[[str], None] | None = None,
        on_suggest: Callable[[str], list[str]] | None = None,
        rule_pack: RulePack | None = None,
        rule_pack_error: str = "",
        include_optional: bool = False,
        on_review_arrival: Callable[[ArrivalSummary], None] | None = None,
        on_arrival_dismiss: Callable[[ArrivalSummary], None] | None = None,
        label_for: Callable[[PlanetPick], BodyLabel | None] | None = None,
    ) -> None:
        super().__init__(master, padding=10)
        self.theme = theme
        self._rule_pack = rule_pack
        self._rule_pack_error = rule_pack_error
        self._include_optional = include_optional
        self._body_window: BodyCardWindow | None = None
        self._on_calculate = on_calculate
        self._on_cancel = on_cancel
        self._on_learn = on_learn
        self._on_export = on_export
        self._on_copy_planets = on_copy_planets
        self._on_progress_changed = on_progress_changed
        self._ship_reload = on_ship_reload
        self._ship_pick = on_ship_pick
        self._suggest = on_suggest
        self._on_review_arrival = on_review_arrival
        self._on_arrival_dismiss = on_arrival_dismiss
        self._label_for = label_for
        self._arrival: ArrivalSummary | None = None
        self._suggest_queue: queue.Queue[tuple[int, list[str]]] = queue.Queue()
        self._suggest_pending = 0
        self._suggest_job: str | None = None
        #: Last name actually put on the clipboard, for tests and for the hint.
        self.last_copied = ""
        self._results: list[SystemCandidates] = []
        self._picks: list[PlanetPick] = []
        #: What the commander typed, keyed by system id64.  It lives here, not
        #: in the widgets, because the table is rebuilt whenever the order
        #: changes -- and a rebuilt widget must not lose a typed number.
        self._found_text: dict[int, str] = {}
        self._render_variables: list[dict[str, tk.StringVar]] = []
        self._plan: RoutePlan | None = None
        self._verification: VerificationStop | None = None
        #: Journal-confirmed finds per system id64: ``(count, body names)``.
        self._confirmations: dict[int, tuple[int, tuple[str, ...]]] = {}

        self.start_var = tk.StringVar()
        self.end_var = tk.StringVar()
        self.jump_var = tk.StringVar(value="20")
        self.sort_var = tk.StringVar(value=next(iter(SORT_OPTIONS)))
        self.status_var = tk.StringVar(value="Готово к расчёту")
        self.summary_var = tk.StringVar(value="")
        self.progress_var = tk.StringVar(value="")
        self.copy_hint_var = tk.StringVar(value="")
        self.journal_var = tk.StringVar(value="Журнал: —")
        self.arrival_title_var = tk.StringVar(value="")
        self.arrival_detail_var = tk.StringVar(value="")
        self.verification_hint_var = tk.StringVar(
            value="Режим обучения выключен."
        )

        self._build()
        add_backdrop(self, self.theme or get_theme(None))
        self.bind("<Destroy>", self._on_destroy)

    # ------------------------------------------------------------------ #
    # Construction
    # ------------------------------------------------------------------ #

    def _build(self) -> None:
        self.columnconfigure(0, weight=1)
        self.rowconfigure(3, weight=1)

        # The ship card shares the top row with the route inputs: the hull and
        # the route it flies must not live on two separate screens.
        top = ttk.Frame(self)
        top.grid(row=0, column=0, sticky="ew")
        # The ship card takes the right half of the page: its left edge sits on
        # the page's middle line, the route form owns the other half.  The
        # uniform group keeps the two columns exactly equal instead of letting
        # the longer form win the row.
        top.columnconfigure(0, weight=1, uniform="route-top")
        top.columnconfigure(1, weight=1, uniform="route-top")
        # Both cards share the row height, so the route panel does not end in
        # mid-air next to the taller ship panel.  The row is as tall as the
        # taller card and each card stretches to it.
        top.rowconfigure(0, weight=1)

        left = ttk.Frame(top)
        left.grid(row=0, column=0, sticky="nsew")
        left.columnconfigure(0, weight=1)
        left.rowconfigure(0, weight=1)

        form_card = Card(
            left,
            title="Маршрут",
            note="Облёт 10 лучших систем вокруг старта; проценты — гипотезы, не гарантия.",
            theme=self.theme,
        )
        form_card.grid(row=0, column=0, sticky="nsew")
        header = ttk.Frame(form_card.body, style="Card.TFrame")
        header.grid(row=0, column=0, sticky="ew")
        header.columnconfigure(1, weight=1)

        ttk.Label(header, text="Начальная система", style="Card.TLabel").grid(
            row=0, column=0, sticky="w", padx=(0, 8)
        )
        self.start_entry = SuggestEntry(
            header,
            textvariable=self.start_var,
            theme=self.theme or get_theme(None),
            on_query=self._on_suggest_query,
            width=24,
        )
        self.start_entry.grid(row=0, column=1, sticky="ew")
        ttk.Label(header, text="Конечная система (резерв)", style="Card.TLabel").grid(
            row=1, column=0, sticky="w", padx=(0, 8), pady=(6, 0)
        )
        self.end_entry = SuggestEntry(
            header,
            textvariable=self.end_var,
            theme=self.theme or get_theme(None),
            on_query=self._on_suggest_query,
            width=24,
        )
        self.end_entry.grid(row=1, column=1, sticky="ew", pady=(6, 0))
        # The route is built from the start only; a destination is kept for the
        # neutron-route and fuel-work that comes later.  A disabled field says
        # that honestly instead of letting the commander type into a stub.
        self.end_entry.configure(state="disabled")
        ttk.Label(
            header,
            text="Облёт строится от начальной системы; поле оставлено на будущее",
            style="CardHint.TLabel",
        ).grid(row=2, column=1, sticky="w", pady=(2, 0))

        ttk.Label(
            header, text="Дистанция прыжка, св. лет", style="Card.TLabel"
        ).grid(row=3, column=0, sticky="w", padx=(0, 8), pady=(6, 0))
        ttk.Entry(header, textvariable=self.jump_var, width=10).grid(
            row=3, column=1, sticky="w", pady=(6, 0)
        )
        ttk.Label(
            header,
            text="Корабль прыгает не дальше, чем это значение",
            style="CardHint.TLabel",
        ).grid(row=4, column=1, sticky="w", pady=(2, 0))

        # The actions belong to the route card: pressing "Рассчитать" is part
        # of filling the route, not a separate strip under the panel.
        actions = ttk.Frame(form_card.body, style="Card.TFrame")
        actions.grid(row=1, column=0, sticky="ew", pady=(12, 0))
        actions.columnconfigure(3, weight=1)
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
        ttk.Label(actions, text="Порядок:", style="Card.TLabel").grid(
            row=0, column=2, padx=(18, 4)
        )
        self._sort_box = ttk.Combobox(
            actions,
            textvariable=self.sort_var,
            values=list(SORT_OPTIONS),
            state="readonly",
            width=30,
            style="Card.TCombobox",
        )
        self._sort_box.grid(row=0, column=3, sticky="w")
        self._sort_box.bind("<<ComboboxSelected>>", lambda _e: self._render_systems())

        # The calculation status belongs here, under the button that starts it:
        # the footer of the results card sits below the fold, so a status put
        # there is a status nobody sees.
        self.progress_line = ProgressLine(form_card.body, theme=self.theme)
        self.progress_line.grid(row=2, column=0, sticky="ew", pady=(10, 0))
        self.progress_line.reset()

        self.ship_panel = ShipPanel(
            top,
            theme=self.theme,
            on_reload=self._on_ship_reload,
            on_pick=self._on_ship_pick,
        )
        self.ship_panel.grid(row=0, column=1, sticky="nsew", padx=(10, 0))
        self.ship_panel.configure(width=430)

        # The current-route card used to own the full row.  The seed envelope
        # table belongs beside it: both answer "where are the confirmed finds",
        # and the split keeps the rest of the page from growing taller.
        self.progress_row = ttk.Frame(self)
        self.progress_row.grid(row=1, column=0, sticky="ew", pady=(8, 8))
        self.progress_row.columnconfigure(0, weight=1, uniform="route-progress")
        self.progress_row.columnconfigure(1, weight=1, uniform="route-progress")
        self.progress_row.rowconfigure(0, weight=1)

        self.progress_card = ProgressCard(self.progress_row, theme=self.theme)
        self.progress_card.grid(row=0, column=0, sticky="nsew")
        self.seed_card = SeedEnvelopeCard(
            self.progress_row,
            summary=seed_envelope_summary(load_seed()),
            theme=self.theme,
        )
        self.seed_card.grid(row=0, column=1, sticky="nsew", padx=(10, 0))
        controls = self.progress_card.controls
        ttk.Label(controls, text="Сейчас в:", style="CardHint.TLabel").grid(
            row=0, column=0, padx=(0, 6)
        )
        self._progress_box = ttk.Combobox(
            controls,
            textvariable=self.progress_var,
            state="disabled",
            width=32,
        )
        self._progress_box.grid(row=0, column=1)
        self._progress_box.bind(
            "<<ComboboxSelected>>", lambda _e: self._on_progress_pick()
        )
        self._next_button = ttk.Button(
            controls, text="Далее", width=8, command=self._on_progress_next
        )
        self._next_button.grid(row=0, column=2, padx=(6, 0))
        self._next_button.configure(state="disabled")
        ttk.Label(
            controls,
            textvariable=self.copy_hint_var,
            style="CopyHint.TLabel",
        ).grid(row=1, column=0, columnspan=3, sticky="w", pady=(6, 0))
        ttk.Label(
            controls,
            textvariable=self.journal_var,
            style="CardHint.TLabel",
        ).grid(row=2, column=0, columnspan=3, sticky="w", pady=(2, 0))

        self.arrival_card = Card(
            self,
            title="Прибытие",
            note="Что было в плане до прилёта и что успел увидеть журнал.",
            theme=self.theme,
        )
        self.arrival_card.grid(row=2, column=0, sticky="ew", pady=(0, 8))
        self.arrival_card.grid_remove()
        self.arrival_card.body.columnconfigure(0, weight=1)
        palette = self.theme or get_theme(None)
        tk.Label(
            self.arrival_card.body,
            textvariable=self.arrival_title_var,
            background=palette.panel_bg,
            foreground=palette.text_fg,
            font=(DISPLAY_FONT_FAMILY, 11, "bold"),
            anchor="w",
            justify="left",
        ).grid(row=0, column=0, sticky="ew")
        self._arrival_detail = tk.Label(
            self.arrival_card.body,
            textvariable=self.arrival_detail_var,
            background=palette.panel_bg,
            foreground=palette.muted_fg,
            font=(FONT_FAMILY, 9),
            anchor="w",
            justify="left",
        )
        self._arrival_detail.grid(row=1, column=0, sticky="ew", pady=(3, 0))
        self.arrival_card.body.bind("<Configure>", self._on_arrival_configure)
        actions = ttk.Frame(self.arrival_card.body, style="Card.TFrame")
        actions.grid(row=0, column=1, rowspan=2, sticky="ne", padx=(12, 0))
        ttk.Button(actions, text="Разобрать", command=self._on_arrival_review).grid(
            row=0, column=0
        )
        ttk.Button(actions, text="Не сейчас", command=self._on_arrival_skip).grid(
            row=0, column=1, padx=(8, 0)
        )

        results_card = Card(
            self,
            title="Результаты",
            note="10 самых выгодных систем маршрута; топ-10 планет — порядок облёта.",
            theme=self.theme,
        )
        results_card.grid(row=3, column=0, sticky="nsew")
        results_card.body.rowconfigure(0, weight=1)
        results_card.body.columnconfigure(0, weight=1)
        notebook = CardTabs(results_card.body, theme=self.theme)
        notebook.grid(row=0, column=0, sticky="nsew")

        systems_frame = ttk.Frame(
            notebook, style="Card.TFrame", padding=(0, 8, 0, 0)
        )
        systems_frame.columnconfigure(0, weight=1)
        # The find counts come from the journal (DSS scan results), so there is
        # no instruction row above the table: the table gets the whole frame.
        systems_frame.rowconfigure(0, weight=1)
        self.systems_table = ScrollTable(
            systems_frame, SYSTEM_COLUMNS, height=320, theme=self.theme
        )
        self.systems_table.grid(row=0, column=0, sticky="nsew")
        notebook.add(systems_frame, text="Системы")

        planets_frame = ttk.Frame(
            notebook, style="Card.TFrame", padding=(0, 8, 0, 0)
        )
        planets_frame.columnconfigure(0, weight=1)
        planets_frame.rowconfigure(1, weight=1)
        ttk.Label(
            planets_frame,
            text=(
                "Топ-10 планет по вероятности на всём маршруте. "
                "Это и есть порядок облёта, если времени мало. "
                "Двойной щелчок по строке открывает карточку тела."
            ),
            style="CardHint.TLabel",
        ).grid(row=0, column=0, sticky="w")
        self.planets_table = ScrollTable(
            planets_frame,
            PLANET_COLUMNS,
            height=320,
            theme=self.theme,
            on_activate=self._on_planet_activated,
        )
        self.planets_table.grid(row=1, column=0, sticky="nsew", pady=(4, 0))
        notebook.add(planets_frame, text="Топ-10 планет")

        verification_frame = ttk.Frame(
            notebook, style="Card.TFrame", padding=(0, 8, 0, 0)
        )
        verification_frame.columnconfigure(0, weight=1)
        verification_frame.rowconfigure(1, weight=1)
        ttk.Label(
            verification_frame,
            textvariable=self.verification_hint_var,
            style="CardHint.TLabel",
            wraplength=900,
            justify="left",
        ).grid(row=0, column=0, sticky="w")
        self.verification_table = ScrollTable(
            verification_frame,
            VERIFICATION_COLUMNS,
            height=320,
            theme=self.theme,
        )
        self.verification_table.grid(
            row=1, column=0, sticky="nsew", pady=(4, 0)
        )
        notebook.add(verification_frame, text="Проверочная остановка")

        # The export controls belong to the results: they act on the table
        # right above them, so they sit inside that card instead of a strip
        # of their own underneath it.
        results_actions = ttk.Frame(results_card.body, style="Card.TFrame")
        results_actions.grid(row=1, column=0, sticky="ew", pady=(10, 0))
        results_actions.columnconfigure(4, weight=1)
        self._learn_button = ttk.Button(
            results_actions,
            text="Проверить дообучение",
            command=self._on_learn,
            state="disabled",
        )
        self._learn_button.grid(row=0, column=0)
        ttk.Button(
            results_actions, text="Экспорт CSV", command=self._on_export
        ).grid(row=0, column=1, padx=(8, 0))
        ttk.Button(
            results_actions, text="Скопировать топ-10", command=self._on_copy_planets
        ).grid(row=0, column=2, padx=(8, 0))
        self._body_button = ttk.Button(
            results_actions,
            text="Карточка тела",
            command=self._on_body_card,
            state="disabled",
        )
        self._body_button.grid(row=0, column=3, padx=(8, 0))
        ttk.Label(
            results_actions, textvariable=self.summary_var, style="CardHint.TLabel"
        ).grid(row=0, column=4, sticky="e")
        ttk.Label(
            results_actions, textvariable=self.status_var, style="CardHint.TLabel"
        ).grid(row=1, column=0, columnspan=5, sticky="w", pady=(6, 0))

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
            raise ValueError("Дистанция прыжка должна быть числом")
        return float(raw)

    def set_jump_range(self, value: float) -> None:
        self.jump_var.set(f"{value:g}")

    def set_status(self, text: str) -> None:
        self.status_var.set(text)

    def set_arrival(self, summary: ArrivalSummary) -> None:
        """Show the L-4 arrival card without opening a modal over the route."""
        self._arrival = summary
        self.arrival_title_var.set(summary.system_name or "Текущая система")
        parts: list[str] = []
        if summary.planned:
            best = (
                f" · лучшее {summary.best_body} {summary.best_probability:.0%}"
                if summary.best_body and summary.best_probability is not None
                else ""
            )
            parts.append(f"План на прилёт: {summary.planned} тел{best}")
        elif summary.plan_missing:
            parts.append("Плана на прилёт не было")
        else:
            parts.append("План: —")
        parts.append(f"DSS: {summary.dss}")
        parts.append(f"Находки: {summary.finds}")
        if summary.positives or summary.negatives or summary.unknown:
            parts.append(
                f"метки +{summary.positives} / −{summary.negatives} / "
                f"?{summary.unknown}"
            )
        if summary.contradictions:
            parts.append(f"противоречий: {summary.contradictions}")
        if summary.advice:
            shown = summary.advice[:6]
            text = "FSS: " + "; ".join(item.text for item in shown)
            hidden = len(summary.advice) - len(shown)
            if hidden:
                text += f"; ещё {hidden}"
            parts.append(text)
        if summary.note:
            parts.append(summary.note)
        self.arrival_detail_var.set(" · ".join(parts))
        self.arrival_card.grid()

    def clear_arrival(self) -> None:
        self._arrival = None
        self.arrival_title_var.set("")
        self.arrival_detail_var.set("")
        self.arrival_card.grid_remove()

    def set_verification(
        self, stop: VerificationStop | None, *, training_mode: bool
    ) -> None:
        """Show the L-5 extra system without touching the main route tables."""
        self._verification = stop if training_mode else None
        if not training_mode:
            self.verification_hint_var.set(
                "Режим обучения выключен. Включите его на странице "
                "«Обучение», чтобы получать проверочные остановки."
            )
        elif stop is None:
            self.verification_hint_var.set(
                "Проверочная остановка не выбрана: вне основного маршрута нет "
                "системы с достаточно сильным сигналом."
            )
        else:
            self.verification_hint_var.set(
                f"{stop.system.name}: {len(stop.bodies)} тел(а) вне основного "
                "маршрута. Основной маршрут не изменён; это дополнительная "
                "проверка для обучения."
            )
        self._render_verification()

    def clear_verification(self, note: str = "Расчёт не выполнялся.") -> None:
        self._verification = None
        self.verification_hint_var.set(note)
        self._render_verification()

    def _render_verification(self) -> None:
        stop = self._verification
        rows: list[RowSpec] = []
        if stop is not None:
            for item in stop.bodies:
                rows.append(
                    RowSpec(
                        values={
                            "body": item.body_name,
                            "probability": f"{item.probability:.0%}",
                            "prior": f"{item.prior:.0%}",
                            "divergence": (
                                f"{item.divergence:.0%}"
                                if item.divergence >= 0.001
                                else "—"
                            ),
                            "reasons": " · ".join(item.reasons)
                            or "нет отдельного сигнала",
                        },
                        highlight=item.near_threshold,
                    )
                )
        self.verification_table.render(rows)

    @property
    def arrival(self) -> ArrivalSummary | None:
        return self._arrival

    def _on_arrival_review(self) -> None:
        if self._arrival is not None and self._on_review_arrival is not None:
            self._on_review_arrival(self._arrival)

    def _on_arrival_skip(self) -> None:
        summary = self._arrival
        if summary is not None and self._on_arrival_dismiss is not None:
            self._on_arrival_dismiss(summary)
        self.clear_arrival()

    def _on_arrival_configure(self, event: tk.Event) -> None:
        self._arrival_detail.configure(wraplength=max(320, int(event.width) - 220))

    def set_progress(self, fraction: float | None, text: str) -> None:
        """Show calculation progress next to the button that started it."""
        self.status_var.set(text)
        self.progress_line.ensure_visible()
        self.progress_line.show(fraction, text)

    def set_progress_elapsed(self, seconds: float) -> None:
        """Tick the "…, 12 с" part while a stage has no estimate yet."""
        self.progress_line.tick(seconds)

    def clear_progress(self) -> None:
        self.progress_line.reset()

    def set_ship_context(self, context: ShipContext) -> None:
        """Fill the ship card that shares the route page."""
        self.ship_panel.set_context(context)

    def _on_ship_reload(self) -> None:
        if self._ship_reload is not None:
            self._ship_reload()

    def _on_ship_pick(self, key: str) -> None:
        if self._ship_pick is not None:
            self._ship_pick(key)

    def set_journal_status(self, text: str) -> None:
        """A separate line, so polling never overwrites a calculation status."""
        self.journal_var.set(text)

    def set_confirmations(
        self, confirmations: dict[int, tuple[int, tuple[str, ...]]]
    ) -> None:
        """Show journal-confirmed finds; they always win over an empty field."""
        self._confirmations = dict(confirmations)
        self._render_systems()

    def set_busy(self, busy: bool) -> None:
        self._calculate_button.configure(
            state="disabled" if busy else "normal",
            text="Считаю…" if busy else "Рассчитать",
        )
        self._cancel_button.configure(state="normal" if busy else "disabled")
        if busy:
            self._learn_button.configure(state="disabled")
        else:
            self._learn_button.configure(
                state="normal" if self._results else "disabled"
            )
            self.progress_line.reset()

    # ------------------------------------------------------------------ #
    # Route progress
    # ------------------------------------------------------------------ #

    def set_route(self, plan: RoutePlan) -> None:
        """Bind the progress card to a freshly calculated plan."""
        self._plan = plan
        names = [
            f"{index}. {hop.system.name}"
            for index, hop in enumerate(plan.hops)
        ]
        self._progress_box.configure(values=names)
        if len(plan.hops) < 2:
            self.progress_var.set("")
            self._progress_box.configure(state="disabled")
            self._next_button.configure(state="disabled")
            self.progress_card.clear(
                "Маршрут из одной системы — следить не за чем"
            )
            self.copy_hint_var.set("")
            self._set_next_system("", None)
            return
        self._progress_box.configure(state="readonly")
        self._progress_box.current(0)
        self._render_progress(0)

    def _on_progress_pick(self) -> None:
        self._render_progress(self._progress_box.current())

    def _on_progress_next(self) -> None:
        index = self._progress_box.current()
        if index < 0:
            index = 0
        if self._plan is not None and index + 1 < len(self._plan.hops):
            self._progress_box.current(index + 1)
            self._render_progress(index + 1)

    def _render_progress(self, leg: int) -> None:
        if self._plan is None:
            return
        plan = self._plan
        progress = route_progress(plan, leg)
        if progress.legs == 0:
            self.progress_card.clear(
                "Маршрут из одной системы — следить не за чем"
            )
            self._set_next_system("", None)
            return
        self.progress_card.show(
            fraction=progress.fraction,
            value_text=f"{progress.percent}%",
            detail=(
                f"{plan.start.name} → {plan.end.name} · "
                f"пройдено {progress.leg} из {progress.legs} участков"
            ),
            stats=(
                f"{_light_years(progress.covered_ly)} св. лет позади · "
                f"{_light_years(progress.remaining_ly)} св. лет впереди"
            ),
        )
        self._next_button.configure(
            state="normal" if progress.leg < progress.legs else "disabled"
        )
        if progress.leg < progress.legs:
            hop = plan.hops[progress.leg + 1]
            self._set_next_system(hop.system.name, hop.leg_ly)
        else:
            self._set_next_system("", None)
            self.copy_hint_var.set(
                "Маршрут пройден — следующей системы нет, буфер не менялся"
            )

    # ------------------------------------------------------------------ #
    # Clipboard
    # ------------------------------------------------------------------ #

    def _set_next_system(self, name: str, leg_ly: float | None) -> None:
        """Copy the next jump target, so the commander can paste it in game."""
        if name:
            try:
                self.clipboard_clear()
                self.clipboard_append(name)
                self.last_copied = name
                self.copy_hint_var.set(
                    f"В буфере: {name} — вставьте Ctrl+V в игре"
                )
            except tk.TclError:
                self.copy_hint_var.set(
                    f"Не удалось скопировать «{name}» в буфер"
                )
        if self._on_progress_changed is not None:
            self._on_progress_changed(name, leg_ly)

    def current_leg(self) -> int:
        if self._plan is None:
            return 0
        index = self._progress_box.current()
        return max(0, min(index, len(self._plan.hops) - 1))

    def current_system_name(self) -> str:
        if self._plan is None:
            return ""
        return self._plan.hops[self.current_leg()].system.name

    def next_leg_ly(self) -> float | None:
        """Distance of the next waypoint leg, or ``None`` at the destination."""
        if self._plan is None:
            return None
        leg = self.current_leg()
        if leg + 1 >= len(self._plan.hops):
            return None
        return self._plan.hops[leg + 1].leg_ly

    def follow_system(self, name: str, system_id64: int = 0) -> int | None:
        """Move the marker to the journal's system, forward only.

        Jumping backwards would fight the commander: the journal lags a few
        seconds behind a manual "Далее", and a poll that arrives in that window
        must not undo the click.  Returns the matched hop, or ``None`` when the
        system is not on the route.
        """
        if self._plan is None or len(self._plan.hops) < 2:
            return None
        target: int | None = None
        if system_id64:
            for index, hop in enumerate(self._plan.hops):
                if hop.system.id64 == system_id64:
                    target = index
                    break
        if target is None and name.strip():
            folded = name.strip().casefold()
            for index, hop in enumerate(self._plan.hops):
                if hop.system.name.strip().casefold() == folded:
                    target = index
                    break
        if target is None:
            return None
        if target <= self.current_leg():
            return target
        self._progress_box.current(target)
        self._render_progress(target)
        return target

    def entries(self) -> list[tuple[SystemCandidates, int]]:
        """``(system, found_count)`` for every row with a manual or journal count."""
        found: list[tuple[SystemCandidates, int]] = []
        for system in self._ordered_results():
            key = system.system.id64
            text = self._found_text.get(key, "").strip()
            confirmed = self._confirmations.get(key, (0, ()))[0]
            if not text:
                if confirmed > 0:
                    found.append((system, confirmed))
                continue
            count = _parse_count(text)
            if count is None:
                raise ValueError(
                    f"{system.system.name}: «{text}» — не целое число"
                )
            if count < 0:
                raise ValueError(
                    f"{system.system.name}: «{text}» — количество находок не может "
                    "быть отрицательным"
                )
            if count > len(system.bodies):
                raise ValueError(
                    f"{system.system.name}: «{text}» больше, чем кандидатов "
                    f"в системе ({len(system.bodies)})"
                )
            found.append((system, count))
        return found

    def clear_entries(self) -> None:
        self._found_text.clear()
        self._render_systems()

    def found_texts(self) -> dict[int, str]:
        """Typed find counts, for a rebuild that replaces the widgets (theme switch)."""
        return dict(self._found_text)

    def restore_found_texts(self, texts: dict[int, str]) -> None:
        self._found_text.update(
            {key: value for key, value in texts.items() if value.strip()}
        )
        self._render_systems()

    def show_results(
        self,
        plan: RoutePlan,
        results: Sequence[SystemCandidates],
        picks: Sequence[PlanetPick],
        *,
        note: str = "",
    ) -> None:
        self._results = list(results)
        self._picks = list(picks)
        self._render_systems()
        self._render_planets()
        self.summary_var.set(self._summary())
        self._learn_button.configure(
            state="normal" if self._results else "disabled"
        )
        self.set_route(plan)
        self.set_status(note or "Готово")

    def clear_results(self, note: str = "") -> None:
        """Drop the previous route, so a failed or cancelled run leaves no stale table."""
        self._results = []
        self._picks = []
        self._plan = None
        self._render_systems()
        self._render_planets()
        self.summary_var.set("")
        self._learn_button.configure(state="disabled")
        self.clear_verification("Маршрут очищен.")
        self.progress_var.set("")
        self._progress_box.configure(values=[], state="disabled")
        self._next_button.configure(state="disabled")
        self.progress_card.clear()
        self.copy_hint_var.set("")
        if self._on_progress_changed is not None:
            self._on_progress_changed("", None)
        self.set_status(note)

    def rescore(
        self, results: Sequence[SystemCandidates], picks: Sequence[PlanetPick]
    ) -> None:
        """Replace probabilities after a refit, keeping any typed counts."""
        self._results = list(results)
        self._picks = list(picks)
        self._render_systems()
        self._render_planets()
        self.summary_var.set(self._summary())

    # ------------------------------------------------------------------ #
    # Rendering
    # ------------------------------------------------------------------ #

    def _ordered_results(self) -> list[SystemCandidates]:
        """Every scored system, ordered the way the table asks for."""
        ordered = list(self._results)
        mode = SORT_OPTIONS.get(self.sort_var.get(), "tour")
        if mode == "bodies":
            ordered.sort(key=lambda item: (-len(item.bodies), -item.system_probability))
        elif mode == "distance":
            ordered.sort(key=lambda item: (item.distance_from_start, -item.system_probability))
        elif mode == "probability":
            ordered.sort(key=lambda item: (-item.system_probability, -item.expected_finds))
        # "tour" keeps the order the planner chose: the stops are already
        # ranked by expected finds and then arranged into the cheapest walk.
        return ordered

    def _listed_results(self) -> list[SystemCandidates]:
        """The systems the table shows: the best ``TOP_SYSTEMS`` of the route."""
        return self._ordered_results()[:TOP_SYSTEMS]

    def _render_systems(self) -> None:
        listed = self._listed_results()
        # A system can be in the top ten with more than one body, and the best
        # of those ranks is the one to show, so keep the minimum instead of
        # letting the last (worst) pick overwrite it.
        top_systems: dict[int, int] = {}
        for pick in self._picks:
            top_systems.setdefault(pick.system.id64, pick.rank)
        rows: list[RowSpec] = []
        render_variables: list[dict[str, tk.StringVar]] = []
        for index, system in enumerate(listed, start=1):
            best = system.best
            key = system.system.id64
            confirmed_count = self._confirmations.get(key, (0, ()))[0]
            manual_text = self._found_text.get(key, "")
            shown_text = manual_text
            readonly: set[str] = set()
            if not shown_text and confirmed_count > 0:
                shown_text = str(confirmed_count)
                readonly.add("found")
            variable = tk.StringVar(value=shown_text)
            variable.trace_add(
                "write",
                lambda *_args, key=key, var=variable: self._remember(
                    key, var
                ),
            )
            variables = {"found": variable}
            render_variables.append(variables)
            rank = top_systems.get(system.system.id64)
            rows.append(
                RowSpec(
                    values={
                        "index": str(index),
                        "system": system.system.name,
                        "distance": f"{system.distance_from_start:.0f}",
                        "jumps": str(system.jumps),
                        "bodies": str(len(system.bodies)),
                        "best": best.body.name if best else "-",
                        "temperature": f"{best.body.temperature:.1f}" if best and best.body.temperature is not None else "-",
                        "gravity": f"{best.body.gravity:.3f}" if best and best.body.gravity is not None else "-",
                        "pressure": f"{best.body.pressure:.4f}" if best and best.body.pressure is not None else "-",
                        "atmosphere": best.body.atmosphere if best else "-",
                        "arrival": f"{best.body.distance_to_arrival:.0f}" if best and best.body.distance_to_arrival is not None else "-",
                        "probability": f"{system.system_probability:.0%}" if system.bodies else "-",
                        "top": f"#{rank}" if rank else "",
                    },
                    variables=variables,
                    highlight=bool(rank),
                    readonly=readonly,
                )
            )
        self._render_variables = render_variables
        self.systems_table.render(rows)

    def _remember(self, system_id64: int, variable: tk.StringVar) -> None:
        text = variable.get().strip()
        if text:
            self._found_text[system_id64] = text
        else:
            self._found_text.pop(system_id64, None)

    def _render_planets(self) -> None:
        rows: list[RowSpec] = []
        for pick in self._picks:
            body = pick.body
            rows.append(
                RowSpec(
                    values={
                        "index": str(pick.rank),
                        "system": pick.system.name,
                        "body": body.name,
                        "probability": f"{pick.probability:.0%}",
                        "tier": "высокий" if pick.tier == "high" else "обычный",
                        "temperature": f"{body.temperature:.1f}" if body.temperature is not None else "-",
                        "gravity": f"{body.gravity:.3f}" if body.gravity is not None else "-",
                        "pressure": f"{body.pressure:.4f}" if body.pressure is not None else "-",
                        "atmosphere": body.atmosphere or "-",
                        "arrival": f"{body.distance_to_arrival:.0f}" if body.distance_to_arrival is not None else "-",
                        "jumps": str(pick.jumps),
                    },
                    highlight=pick.rank <= 3,
                )
            )
        self.planets_table.render(rows)
        self._body_button.configure(
            state="normal" if self._picks else "disabled"
        )

    def _on_planet_activated(self, index: int) -> None:
        """A double click on the planets table asks for that body's card."""
        if 0 <= index < len(self._picks):
            self.open_body_card(self._picks[index])

    def _on_body_card(self) -> None:
        self.open_body_card()

    def open_body_card(
        self, pick: PlanetPick | None = None
    ) -> BodyCardWindow | None:
        """Open (or raise) the card for ``pick`` without touching the tables."""
        if self._rule_pack is None:
            detail = self._rule_pack_error or "набор правил не загружен"
            self.set_status(f"Карточка тела недоступна: {detail}")
            return None
        target = pick
        if target is None and self._picks:
            target = self._picks[0]
        if target is None:
            self.set_status(
                "Сначала рассчитайте маршрут: карточке нужна планета."
            )
            return None

        window = self._body_window
        if window is not None and window.winfo_exists():
            window.select_pick(target)
            window.lift()
            window.focus_set()
            return window

        window = BodyCardWindow(
            self,
            theme=self.theme or get_theme(None),
            pack=self._rule_pack,
            picks=self._picks,
            selected=target,
            include_optional=self._include_optional,
            label_for=self._label_for,
            on_close=self._forget_body_window,
        )
        self._body_window = window
        window.lift()
        window.focus_set()
        return window

    def set_include_optional(self, enabled: bool) -> None:
        """Show or hide the optional branches in an already open body card."""
        self._include_optional = bool(enabled)
        window = self._body_window
        if window is not None and window.winfo_exists():
            window.set_include_optional(self._include_optional)

    def _forget_body_window(self) -> None:
        self._body_window = None

    def _summary(self) -> str:
        bodies = sum(len(system.bodies) for system in self._results)
        expected = sum(system.expected_finds for system in self._results)
        text = (
            f"Систем: {len(self._results)}, планет-кандидатов: {bodies}, "
            f"ожидаемых находок: {expected:.1f}"
        )
        shown = len(self._listed_results())
        if shown < len(self._results):
            text += f" · в таблице {shown} самых выгодных"
        return text

    # ------------------------------------------------------------------ #
    # Prefix completions for the two system fields
    # ------------------------------------------------------------------ #

    def _on_suggest_query(self, text: str, ticket: int) -> None:
        """Start one background lookup; the answer is polled by the UI thread."""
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
            # A completion is a convenience; a failed lookup must never turn
            # into a dialog in the middle of typing.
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
        if self._suggest_pending <= 0:
            return
        try:
            self._suggest_job = self.after(80, self._drain_suggestions)
        except tk.TclError:
            self._suggest_job = None

    def _on_destroy(self, event: tk.Event) -> None:
        if event.widget is not self:
            return
        if self._body_window is not None:
            try:
                self._body_window.destroy()
            except tk.TclError:
                pass
            self._body_window = None
        if self._suggest_job is not None:
            try:
                self.after_cancel(self._suggest_job)
            except tk.TclError:
                pass
            self._suggest_job = None


def _light_years(value: float) -> str:
    """``1234.5`` -> ``"1 235"``: a grouped number without a locale dependency."""
    return f"{value:,.0f}".replace(",", " ")


def _parse_count(text: str) -> int | None:
    """``"3"``, ``"3.0"`` and ``"3,0"`` all mean 3; anything else means ``None``.

    A count can survive a round trip through JSON as a float, and the journal
    writes such values back as ``"3.0"``.  ``int()`` refuses that text, which
    used to surface as a bare ``ValueError``.  A real fraction (``"3.5"``) is
    still rejected, and the caller words the message.
    """
    cleaned = text.replace("\u00a0", "").replace(" ", "").replace(",", ".")
    try:
        value = float(cleaned)
    except ValueError:
        return None
    if not value.is_integer():
        return None
    return int(value)


__all__ = ["RouteTab", "SORT_OPTIONS", "VERIFICATION_COLUMNS"]

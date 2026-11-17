"""The "Маршрут" tab: inputs, the systems table, the top-ten planets table."""

from __future__ import annotations

import tkinter as tk
from tkinter import ttk
from typing import Callable, Sequence

from .planner import PlanetPick, RoutePlan, SystemCandidates, route_progress
from .theme import Theme
from .widgets import Card, Column, ProgressCard, RowSpec, ScrollTable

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

SORT_OPTIONS = {
    "Сначала вероятные системы": "probability",
    "Сначала много планет": "bodies",
    "Сначала близко к старту": "distance",
}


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
    ) -> None:
        super().__init__(master, padding=10)
        self.theme = theme
        self._on_calculate = on_calculate
        self._on_cancel = on_cancel
        self._on_learn = on_learn
        self._on_export = on_export
        self._on_copy_planets = on_copy_planets
        self._results: list[SystemCandidates] = []
        self._picks: list[PlanetPick] = []
        #: What the commander typed, keyed by system id64.  It lives here, not
        #: in the widgets, because the table is rebuilt whenever the order
        #: changes -- and a rebuilt widget must not lose a typed number.
        self._found_text: dict[int, str] = {}
        self._render_variables: list[dict[str, tk.StringVar]] = []
        self._plan: RoutePlan | None = None

        self.start_var = tk.StringVar()
        self.end_var = tk.StringVar()
        self.jump_var = tk.StringVar(value="20")
        self.sort_var = tk.StringVar(value=next(iter(SORT_OPTIONS)))
        self.status_var = tk.StringVar(value="Готово к расчёту")
        self.summary_var = tk.StringVar(value="")
        self.model_var = tk.StringVar(value="")
        self.progress_var = tk.StringVar(value="")

        self._build()

    # ------------------------------------------------------------------ #
    # Construction
    # ------------------------------------------------------------------ #

    def _build(self) -> None:
        self.columnconfigure(0, weight=1)
        self.rowconfigure(3, weight=1)

        form_card = Card(
            self,
            title="Маршрут",
            note="Цель — дальше 3000 св. лет от Солнца; проценты — гипотезы, не гарантия.",
            theme=self.theme,
        )
        form_card.grid(row=0, column=0, sticky="ew")
        header = ttk.Frame(form_card.body, style="Card.TFrame")
        header.grid(row=0, column=0, sticky="ew")
        header.columnconfigure(1, weight=1)
        header.columnconfigure(4, weight=1)

        ttk.Label(header, text="Начальная система", style="Card.TLabel").grid(
            row=0, column=0, sticky="w", padx=(0, 6)
        )
        ttk.Entry(header, textvariable=self.start_var, width=28).grid(
            row=0, column=1, sticky="ew", padx=(0, 16)
        )
        ttk.Label(header, text="Конечная система", style="Card.TLabel").grid(
            row=0, column=2, sticky="w", padx=(0, 6)
        )
        ttk.Entry(header, textvariable=self.end_var, width=28).grid(
            row=0, column=3, columnspan=2, sticky="ew"
        )

        ttk.Label(
            header, text="Дистанция прыжка, св. лет", style="Card.TLabel"
        ).grid(row=1, column=0, sticky="w", pady=(8, 0))
        ttk.Entry(header, textvariable=self.jump_var, width=10).grid(
            row=1, column=1, sticky="w", pady=(8, 0)
        )
        ttk.Label(
            header,
            text="Корабль прыгает не дальше, чем это значение",
            style="CardHint.TLabel",
        ).grid(row=1, column=2, columnspan=3, sticky="w", pady=(8, 0))

        actions = ttk.Frame(self)
        actions.grid(row=1, column=0, sticky="ew", pady=(10, 6))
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
        ttk.Label(actions, text="Порядок:").grid(row=0, column=2, padx=(18, 4))
        self._sort_box = ttk.Combobox(
            actions,
            textvariable=self.sort_var,
            values=list(SORT_OPTIONS),
            state="readonly",
            width=30,
        )
        self._sort_box.grid(row=0, column=3, sticky="w")
        self._sort_box.bind("<<ComboboxSelected>>", lambda _e: self._render_systems())

        self.progress_card = ProgressCard(self, theme=self.theme)
        self.progress_card.grid(row=2, column=0, sticky="ew", pady=(4, 8))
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

        results_card = Card(
            self,
            title="Результаты",
            note="Кандидаты в коридоре; топ-10 — порядок облёта, если времени мало.",
            theme=self.theme,
        )
        results_card.grid(row=3, column=0, sticky="nsew")
        results_card.body.rowconfigure(0, weight=1)
        results_card.body.columnconfigure(0, weight=1)
        notebook = ttk.Notebook(results_card.body, style="Card.TNotebook")
        notebook.grid(row=0, column=0, sticky="nsew")

        systems_frame = ttk.Frame(
            notebook, style="Card.TFrame", padding=(0, 8, 0, 0)
        )
        systems_frame.columnconfigure(0, weight=1)
        systems_frame.rowconfigure(1, weight=1)
        systems_frame.grid_propagate(False)
        ttk.Label(
            systems_frame,
            text=(
                "Системы на маршруте. В последнем столбце укажите, сколько "
                "Stratum Tectonicas вы нашли в системе (0 — осмотрели, пусто)."
            ),
            style="CardHint.TLabel",
        ).grid(row=0, column=0, sticky="w")
        self.systems_table = ScrollTable(
            systems_frame, SYSTEM_COLUMNS, height=300, theme=self.theme
        )
        self.systems_table.grid(row=1, column=0, sticky="nsew", pady=(4, 0))
        notebook.add(systems_frame, text="Системы")

        planets_frame = ttk.Frame(
            notebook, style="Card.TFrame", padding=(0, 8, 0, 0)
        )
        planets_frame.columnconfigure(0, weight=1)
        planets_frame.rowconfigure(1, weight=1)
        planets_frame.grid_propagate(False)
        ttk.Label(
            planets_frame,
            text=(
                "Топ-10 планет по вероятности на всём маршруте. "
                "Это и есть порядок облёта, если времени мало."
            ),
            style="CardHint.TLabel",
        ).grid(row=0, column=0, sticky="w")
        self.planets_table = ScrollTable(
            planets_frame, PLANET_COLUMNS, height=300, theme=self.theme
        )
        self.planets_table.grid(row=1, column=0, sticky="nsew", pady=(4, 0))
        notebook.add(planets_frame, text="Топ-10 планет")

        footer = ttk.Frame(self)
        footer.grid(row=4, column=0, sticky="ew", pady=(8, 0))
        footer.columnconfigure(3, weight=1)
        self._learn_button = ttk.Button(
            footer, text="Донастроить", command=self._on_learn, state="disabled"
        )
        self._learn_button.grid(row=0, column=0)
        ttk.Button(
            footer, text="Экспорт CSV", command=self._on_export
        ).grid(row=0, column=1, padx=(8, 0))
        ttk.Button(
            footer, text="Скопировать топ-10", command=self._on_copy_planets
        ).grid(row=0, column=2, padx=(8, 0))
        ttk.Label(footer, textvariable=self.summary_var, style="Hint.TLabel").grid(
            row=0, column=3, sticky="e"
        )
        self._model_label = ttk.Label(
            self, textvariable=self.model_var, style="Hint.TLabel", wraplength=1200
        )
        self._model_label.grid(row=5, column=0, sticky="ew", pady=(6, 0))

        ttk.Label(self, textvariable=self.status_var).grid(
            row=6, column=0, sticky="ew", pady=(4, 0)
        )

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

    def set_probability_caption(self, text: str) -> None:
        """Say what the numbers in the probability column actually are."""
        self.model_var.set(text)

    def set_busy(self, busy: bool) -> None:
        self._calculate_button.configure(state="disabled" if busy else "normal")
        self._cancel_button.configure(state="normal" if busy else "disabled")
        if busy:
            self._learn_button.configure(state="disabled")
        else:
            self._learn_button.configure(
                state="normal" if self._results else "disabled"
            )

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

    def entries(self) -> list[tuple[SystemCandidates, int]]:
        """``(system, found_count)`` for every row where a number was entered."""
        found: list[tuple[SystemCandidates, int]] = []
        for system in self._listed_results():
            text = self._found_text.get(system.system.id64, "").strip()
            if not text:
                continue
            try:
                count = int(text)
            except ValueError:
                raise ValueError(
                    f"{system.system.name}: «{text}» — не целое число"
                ) from None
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
        for variables in self._render_variables:
            if "found" in variables:
                variables["found"].set("")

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
        self.progress_var.set("")
        self._progress_box.configure(values=[], state="disabled")
        self._next_button.configure(state="disabled")
        self.progress_card.clear()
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

    def _listed_results(self) -> list[SystemCandidates]:
        ordered = list(self._results)
        mode = SORT_OPTIONS.get(self.sort_var.get(), "probability")
        if mode == "bodies":
            ordered.sort(key=lambda item: (-len(item.bodies), -item.system_probability))
        elif mode == "distance":
            ordered.sort(key=lambda item: (item.distance_from_start, -item.system_probability))
        else:
            ordered.sort(key=lambda item: (-item.system_probability, -item.expected_finds))
        return ordered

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
            variable = tk.StringVar(
                value=self._found_text.get(system.system.id64, "")
            )
            variable.trace_add(
                "write",
                lambda *_args, key=system.system.id64, var=variable: self._remember(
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

    def _summary(self) -> str:
        bodies = sum(len(system.bodies) for system in self._results)
        expected = sum(system.expected_finds for system in self._results)
        return (
            f"Систем: {len(self._results)}, планет-кандидатов: {bodies}, "
            f"ожидаемых находок: {expected:.1f}"
        )


def _light_years(value: float) -> str:
    """``1234.5`` -> ``"1 235"``: a grouped number without a locale dependency."""
    return f"{value:,.0f}".replace(",", " ")


__all__ = ["RouteTab", "SORT_OPTIONS"]

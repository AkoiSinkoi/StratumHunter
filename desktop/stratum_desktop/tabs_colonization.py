"""The "Колонизация" page: claimable systems within 15 light years.

A new branch starts at the system typed in the form.  "Продолжить ветку"
appends the selected row to the chain and searches from there; the chain is the
only proof that the anchor is the last starport, so an arbitrary system cannot
be used as a continuation.  Logistics is shown only when the anchor already has
a construction depot with market rows -- before a site exists there is nothing
honest to show.
"""

from __future__ import annotations

import queue
import threading
import tkinter as tk
from tkinter import ttk
from typing import Callable

from .colonization import (
    COLONY_RANGE_LY,
    MAX_LIMIT,
    Branch,
    ColonizationQuery,
    ColonizationResult,
    StationSummary,
    station_summary,
)
from .galaxy import StationSearchPage, SystemHit, SystemRef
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

SYSTEM_COLUMNS: tuple[Column, ...] = (
    Column("system", "Система", 190, "w"),
    Column("distance", "От якоря, св. лет", 125, "center"),
    Column("bodies", "Тел", 55, "center"),
    Column("stations", "Станций", 70, "center"),
    Column("ports", "Постоянных портов", 120, "center"),
    Column("contacts", "Контактов", 80, "center"),
    Column("population", "Население", 90, "center"),
    Column("state", "Статус", 130, "w"),
)


class ColonizationTab(ttk.Frame):
    def __init__(
        self,
        master: tk.Misc,
        *,
        on_new_branch: Callable[[], None],
        on_continue_branch: Callable[[], None],
        on_cancel: Callable[[], None],
        on_suggest: Callable[[str], list[str]] | None = None,
        theme: Theme | None = None,
    ) -> None:
        super().__init__(master, padding=10)
        self.theme = theme
        self._on_new_branch = on_new_branch
        self._on_continue_branch = on_continue_branch
        self._on_cancel = on_cancel
        self._suggest = on_suggest
        self._result: ColonizationResult | None = None
        self._branch: Branch | None = None
        self._stations_page: StationSearchPage | None = None
        self._selected: int | None = None
        self._busy = False

        self._suggest_queue: queue.Queue[tuple[int, list[str]]] = queue.Queue()
        self._suggest_pending = 0
        self._suggest_job: str | None = None

        self.start_var = tk.StringVar()
        self.limit_var = tk.StringVar(value="50")
        self.hide_occupied_var = tk.BooleanVar(value=True)
        self.status_var = tk.StringVar(value="")
        self.totals_var = tk.StringVar(value="Поиск не выполнялся")
        self.branch_var = tk.StringVar(value="Ветка не начата")
        self.elapsed_var = tk.StringVar(value="")
        self.detail_var = tk.StringVar(
            value="Выберите систему в таблице, чтобы увидеть её параметры."
        )
        self.logistics_var = tk.StringVar(
            value=(
                "Логистика появится, когда в системе будет площадка "
                "строительства с рыночными данными."
            )
        )

        self._build()
        self.bind("<Destroy>", self._on_destroy)
        add_backdrop(self, self.theme or get_theme(None))

    # ------------------------------------------------------------------ #
    # Construction
    # ------------------------------------------------------------------ #

    def _build(self) -> None:
        self.columnconfigure(0, weight=1)
        self.rowconfigure(4, weight=1)

        form_card = Card(
            self,
            title="Колонизация",
            note=(
                "Новая ветка начинается в указанной системе. Каждый следующий "
                "шаг — не дальше 15 св. лет от последней станции ветки."
            ),
            theme=self.theme,
        )
        form_card.grid(row=0, column=0, sticky="ew")
        form = form_card.body
        form.columnconfigure(1, weight=1)

        ttk.Label(
            form, text="Начальная система", style="Card.TLabel"
        ).grid(row=0, column=0, sticky="w", padx=(0, 8))
        self.start_entry = SuggestEntry(
            form,
            textvariable=self.start_var,
            theme=self.theme or get_theme(None),
            on_query=self._on_suggest_query,
            width=30,
        )
        self.start_entry.grid(row=0, column=1, sticky="ew")

        ttk.Label(form, text="Лимит результатов", style="Card.TLabel").grid(
            row=1, column=0, sticky="w", padx=(0, 8), pady=(6, 0)
        )
        self.limit_entry = ttk.Entry(
            form, textvariable=self.limit_var, width=10
        )
        self.limit_entry.grid(row=1, column=1, sticky="w", pady=(6, 0))

        ttk.Checkbutton(
            form,
            text="Скрывать системы с постоянным портом",
            variable=self.hide_occupied_var,
            style="Card.TCheckbutton",
        ).grid(row=2, column=0, columnspan=2, sticky="w", pady=(8, 0))

        ttk.Label(
            form,
            text=(
                "Радиус фиксирован: 15 св. лет. Кандидат должен иметь "
                "население 0, не быть колонизированным или в процессе "
                "колонизации, не требовать пропуск и иметь хотя бы одно тело."
            ),
            style="CardHint.TLabel",
            wraplength=980,
            justify="left",
        ).grid(row=3, column=0, columnspan=2, sticky="w", pady=(4, 0))

        actions = ttk.Frame(form, style="Card.TFrame")
        actions.grid(row=4, column=0, columnspan=2, sticky="ew", pady=(12, 0))
        self._new_button = ttk.Button(
            actions,
            text="Новая ветка",
            style="Accent.TButton",
            command=self._on_new_branch,
        )
        self._new_button.grid(row=0, column=0)
        self._continue_button = ttk.Button(
            actions,
            text="Продолжить ветку",
            command=self._on_continue_branch,
            state="disabled",
        )
        self._continue_button.grid(row=0, column=1, padx=(8, 0))
        self._cancel_button = ttk.Button(
            actions, text="Отмена", command=self._on_cancel, state="disabled"
        )
        self._cancel_button.grid(row=0, column=2, padx=(8, 0))

        self.progress_line = ProgressLine(form, theme=self.theme)
        self.progress_line.grid(
            row=5, column=0, columnspan=2, sticky="ew", pady=(10, 0)
        )
        self.progress_line.reset()

        branch_card = Card(
            self,
            title="Ветка",
            note=(
                "Цепочка станций от начала ветки. Продолжение идёт только от "
                "её последней системы."
            ),
            theme=self.theme,
        )
        branch_card.grid(row=1, column=0, sticky="ew", pady=(10, 0))
        branch_card.body.columnconfigure(0, weight=1)
        ttk.Label(
            branch_card.body,
            textvariable=self.branch_var,
            style="Card.TLabel",
            wraplength=1100,
            justify="left",
        ).grid(row=0, column=0, sticky="w")

        totals_card = Card(
            self,
            title="Итог",
            note=(
                "Расстояние считается от якоря ветки. Системы с постоянным "
                "портом по умолчанию скрыты."
            ),
            theme=self.theme,
        )
        totals_card.grid(row=2, column=0, sticky="ew", pady=(10, 0))
        totals_card.body.columnconfigure(0, weight=1)
        ttk.Label(
            totals_card.body,
            textvariable=self.totals_var,
            style="Card.TLabel",
            wraplength=1100,
            justify="left",
        ).grid(row=0, column=0, sticky="w")
        ttk.Label(
            totals_card.body,
            textvariable=self.elapsed_var,
            style="CardHint.TLabel",
        ).grid(row=1, column=0, sticky="w", pady=(4, 0))

        detail_card = Card(
            self,
            title="Система и логистика",
            note=(
                "Строка таблицы — кандидат. Логистика якоря показывается "
                "только при наличии площадки строительства и рыночных данных."
            ),
            theme=self.theme,
        )
        detail_card.grid(row=3, column=0, sticky="ew", pady=(10, 0))
        detail_card.body.columnconfigure(0, weight=1)
        ttk.Label(
            detail_card.body,
            textvariable=self.detail_var,
            style="Card.TLabel",
            wraplength=1100,
            justify="left",
        ).grid(row=0, column=0, sticky="w")
        ttk.Label(
            detail_card.body,
            textvariable=self.logistics_var,
            style="CardHint.TLabel",
            wraplength=1100,
            justify="left",
        ).grid(row=1, column=0, sticky="w", pady=(6, 0))

        results_card = Card(
            self,
            title="Подходящие системы",
            note="Ближайшие к якорю сверху; строка выбирает следующий шаг.",
            theme=self.theme,
        )
        results_card.grid(row=4, column=0, sticky="nsew", pady=(10, 0))
        results_card.body.columnconfigure(0, weight=1)
        results_card.body.rowconfigure(0, weight=1)
        self.results_table = ScrollTable(
            results_card.body,
            SYSTEM_COLUMNS,
            height=320,
            theme=self.theme,
            on_select=self._on_select,
        )
        self.results_table.grid(row=0, column=0, sticky="nsew")
        ttk.Label(
            results_card.body,
            textvariable=self.status_var,
            style="CardHint.TLabel",
            wraplength=1100,
            justify="left",
        ).grid(row=1, column=0, sticky="w", pady=(8, 0))

        rules_card = Card(
            self,
            title="Правила",
            note=(
                "Это проверки Spansh и игры, а не гарантия, что конкретная "
                "система свободна прямо сейчас."
            ),
            theme=self.theme,
        )
        rules_card.grid(row=5, column=0, sticky="ew", pady=(10, 0))
        ttk.Label(
            rules_card.body,
            text=(
                "1. Между системами ветки — не больше 15 св. лет.\n"
                "2. Кандидат: население 0, нет флага колонизации, нет "
                "требования пропуска, есть тела.\n"
                "3. Системы с постоянным портом по умолчанию скрыты; их можно "
                "показать, но это не новые претензии.\n"
                "4. «Продолжить ветку» ищет от последней системы цепочки, а не "
                "от произвольного порта."
            ),
            style="CardHint.TLabel",
            wraplength=1100,
            justify="left",
        ).grid(row=0, column=0, sticky="w")

    # ------------------------------------------------------------------ #
    # State
    # ------------------------------------------------------------------ #

    def start_system(self) -> str:
        return self.start_var.get().strip()

    def limit(self) -> int:
        raw = self.limit_var.get().strip()
        try:
            value = int(raw)
        except ValueError:
            raise ValueError(
                f"Лимит результатов должен быть целым числом от 1 до "
                f"{MAX_LIMIT}"
            ) from None
        if not 1 <= value <= MAX_LIMIT:
            raise ValueError(f"Лимит результатов должен быть от 1 до {MAX_LIMIT}")
        return value

    def hide_occupied(self) -> bool:
        return bool(self.hide_occupied_var.get())

    def query(self, anchor: SystemRef) -> ColonizationQuery:
        return ColonizationQuery(
            anchor=anchor,
            radius_ly=COLONY_RANGE_LY,
            limit=self.limit(),
            hide_occupied=self.hide_occupied(),
        )

    def apply(self, settings: Settings) -> None:
        self.start_var.set(settings.colonization_start_system)
        self.limit_var.set(str(settings.colonization_limit))
        self.hide_occupied_var.set(settings.colonization_hide_occupied)

    def form_state(self) -> dict[str, str]:
        return {
            "start": self.start_var.get(),
            "limit": self.limit_var.get(),
            "hide": "1" if self.hide_occupied_var.get() else "0",
        }

    def restore_form_state(self, state: dict[str, str]) -> None:
        self.start_var.set(state.get("start", ""))
        self.limit_var.set(state.get("limit", "50"))
        self.hide_occupied_var.set(state.get("hide", "1") != "0")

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
        self._busy = busy
        self._new_button.configure(
            state="disabled" if busy else "normal",
            text="Ищу…" if busy else "Новая ветка",
        )
        self._cancel_button.configure(state="normal" if busy else "disabled")
        self._sync_buttons()

    def _sync_buttons(self) -> None:
        can_continue = (
            not self._busy
            and self._branch is not None
            and self.selected_system() is not None
        )
        self._continue_button.configure(
            state="normal" if can_continue else "disabled"
        )

    def branch(self) -> Branch | None:
        return self._branch

    def reset_branch(self) -> None:
        """Forget the chain when the user starts a new one.

        ``clear_result`` deliberately keeps the branch: an error or a cancel
        during "Продолжить ветку" must not throw away the chain the user has
        already built.  Starting a new branch is the one action that does
        discard it.
        """
        self._branch = None
        self.branch_var.set("Ветка не начата")
        self._sync_buttons()

    def selected_hit(self) -> SystemHit | None:
        if self._result is None or self._selected is None:
            return None
        if not 0 <= self._selected < len(self._result.hits):
            return None
        return self._result.hits[self._selected]

    def selected_system(self) -> SystemRef | None:
        hit = self.selected_hit()
        return hit.system if hit is not None else None

    def clear_result(self, text: str) -> None:
        self._result = None
        self._stations_page = None
        self._selected = None
        self.totals_var.set("Поиск не выполнялся")
        self.results_table.render([])
        self.detail_var.set(
            "Выберите систему в таблице, чтобы увидеть её параметры."
        )
        self.logistics_var.set(
            "Логистика появится, когда в системе будет площадка "
            "строительства с рыночными данными."
        )
        self.status_var.set(text)
        self.clear_progress()
        self._sync_buttons()

    def show_result(
        self,
        result: ColonizationResult,
        branch: Branch,
        stations: StationSearchPage | None = None,
        stations_error: str = "",
    ) -> None:
        self._result = result
        self._branch = branch
        self._stations_page = stations
        self._selected = None
        query = result.query

        rows: list[RowSpec] = []
        for hit in result.hits:
            rows.append(
                RowSpec(
                    values={
                        "system": hit.system.name,
                        "distance": f"{hit.distance:.1f}",
                        "bodies": str(hit.body_count),
                        "stations": str(hit.station_count),
                        "ports": str(hit.permanent_station_count),
                        "contacts": str(hit.colonisation_contacts),
                        "population": str(hit.population),
                        "state": _system_state(hit),
                    },
                    highlight=hit.permanent_station_count == 0,
                )
            )
        self.results_table.render(rows)
        self.branch_var.set(
            f"Ветка ({branch.length}): {branch.label()}"
        )

        parts = [
            f"От {query.anchor.name}: {len(result.hits)} систем в радиусе "
            f"{query.radius_ly:g} св. лет."
        ]
        if result.total is not None:
            parts.append(f"Всего по этому радиусу в Spansh: {result.total}.")
        if query.hide_occupied:
            parts.append("Системы с постоянным портом скрыты.")
        else:
            parts.append("Системы с постоянным портом показаны.")
        if result.limit_reached:
            parts.append(
                f"Показаны первые {len(result.hits)} (лимит {query.limit})."
            )
        if result.scan_limited:
            parts.append(
                f"Просмотрено строк: {result.scanned} — часть систем не "
                "проверена, увеличьте лимит результатов."
            )
        self.totals_var.set(" ".join(parts))

        self.detail_var.set(
            "Выберите систему в таблице, чтобы увидеть её параметры. "
            "«Продолжить ветку» добавит выбранную систему к цепочке."
        )
        self.logistics_var.set(
            _logistics_text(
                query.anchor,
                station_summary(stations.hits if stations is not None else ()),
                stations,
                stations_error,
            )
        )

        if result.empty:
            self.status_var.set(
                "Подходящих систем нет. Все соседние системы населены, заняты "
                "колонизацией или не имеют тел. Если скрытие постоянных "
                "портов включено, попробуйте его выключить."
            )
        else:
            self.status_var.set(
                "Выберите следующую систему и нажмите «Продолжить ветку». "
                "«Новая ветка» начинает цепочку заново от указанной системы."
            )
        self._sync_buttons()

    # ------------------------------------------------------------------ #
    # Selection
    # ------------------------------------------------------------------ #

    def _on_select(self, index: int) -> None:
        if self._result is None or not 0 <= index < len(self._result.hits):
            return
        self._selected = index
        hit = self._result.hits[index]
        anchor = self._result.query.anchor
        permanents = (
            "нет" if hit.permanent_station_count == 0 else str(hit.permanent_station_count)
        )
        lines = [
            f"{hit.system.name} — {hit.distance:.1f} св. лет от {anchor.name}.",
            f"Тел: {hit.body_count}; станций: {hit.station_count}; "
            f"постоянных портов: {permanents}.",
            f"Население: {hit.population}; контактов колонизации: "
            f"{hit.colonisation_contacts}; площадок строительства: "
            f"{hit.construction_depots}.",
        ]
        if hit.needs_permit:
            lines.append("Нужен пропуск: система не подходит для претензии.")
        elif hit.claimable:
            lines.append(
                "Статус: свободна по данным Spansh. Перед прыжком проверьте "
                "систему в игре: данные могут отставать."
            )
        else:
            lines.append(f"Статус: {_system_state(hit).lower()}.")
        self.detail_var.set("\n".join(lines))
        self._sync_buttons()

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
            self.start_entry.deliver(ticket, names)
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


def _system_state(hit: SystemHit) -> str:
    if hit.needs_permit:
        return "нужен пропуск"
    if hit.is_being_colonised:
        return "в колонизации"
    if hit.is_colonised:
        return "колонизирована"
    if hit.population > 0:
        return "населена"
    if hit.body_count <= 0:
        return "нет тел"
    if hit.permanent_station_count > 0:
        return "постоянный порт"
    return "свободна"


def _logistics_text(
    anchor: SystemRef,
    summary: StationSummary,
    stations: StationSearchPage | None,
    error: str,
) -> str:
    if error:
        return f"Станции якоря не прочитаны: {error}"
    if stations is None:
        return "Станции якоря не запрошены."
    total = stations.total
    shown = len(stations.hits)
    head = (
        f"Станции {anchor.name}: показано {shown}"
        + (f" из {total}" if total is not None and total > shown else "")
        + f"; постоянных портов: {summary.permanent_count}; "
        f"контактов колонизации: {summary.contact_count}; площадок "
        f"строительства: {summary.depot_count}."
    )
    if not stations.hits:
        return (
            head
            + " Для новой ветки это нормально: первая станция ещё не построена."
        )
    if not summary.construction_depots:
        return (
            head
            + " Логистика недоступна: площадки строительства с рыночными "
            "данными нет."
        )
    lines = [head]
    for depot in summary.logistics:
        if not depot.commodities:
            lines.append(
                f"{depot.station.name}: рыночные данные не опубликованы."
            )
            continue
        names = ", ".join(entry.commodity for entry in depot.commodities)
        lines.append(f"{depot.station.name}: требуется — {names}.")
    lines.append(
        "Spansh не публикует количество для площадки (demand/supply = 0), "
        "поэтому тоннаж не рассчитывается."
    )
    return " ".join(lines)


__all__ = ["ColonizationTab", "SYSTEM_COLUMNS"]

"""The "Терраформируемые" page: a radius search for ``Terraformable`` bodies.

The mode has no destination.  It asks Spansh for bodies around one system,
keeps the game's own ``terraforming_state`` flag as the definition, and applies
the optional subtype, landing and arrival-distance filters.  The table is the
result; selecting a row fills the body card below it.

The screen owns the current search.  Defaults for the next launch live on the
settings page.
"""

from __future__ import annotations

import math
import queue
import threading
import tkinter as tk
from tkinter import ttk
from typing import Callable

from .galaxy import BodyHit, SystemRef
from .settings import Settings
from .terraform import (
    LANDABLE_ANY,
    LANDABLE_CHOICES,
    LANDABLE_ONLY,
    MAX_LIMIT,
    MAX_RADIUS_LY,
    SUBTYPES,
    TerraformQuery,
    TerraformResult,
)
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

BODY_COLUMNS: tuple[Column, ...] = (
    Column("system", "Система", 160, "w"),
    Column("body", "Тело", 170, "w"),
    Column("subtype", "Подтип", 170, "w"),
    Column("atmosphere", "Атмосфера", 150, "w"),
    Column("landable", "Посадка", 70, "center"),
    Column("gravity", "Гравитация, g", 80, "center"),
    Column("temperature", "Темп., K", 75, "center"),
    Column("pressure", "Давление, атм", 85, "center"),
    Column("arrival", "Прибытие, св. с", 90, "center"),
    Column("distance", "От старта, св. лет", 95, "center"),
)

_ANY_SUBTYPE = "Любой"
_LANDABLE_LABELS = tuple(label for label, _ in LANDABLE_CHOICES)
_LANDABLE_BY_LABEL = {label: value for label, value in LANDABLE_CHOICES}
_LANDABLE_LABEL = {value: label for label, value in LANDABLE_CHOICES}


class TerraformTab(ttk.Frame):
    def __init__(
        self,
        master: tk.Misc,
        *,
        on_search: Callable[[], None],
        on_cancel: Callable[[], None],
        on_suggest: Callable[[str], list[str]] | None = None,
        theme: Theme | None = None,
    ) -> None:
        super().__init__(master, padding=10)
        self.theme = theme
        self._on_search = on_search
        self._on_cancel = on_cancel
        self._suggest = on_suggest
        self._result: TerraformResult | None = None

        self._suggest_queue: queue.Queue[tuple[int, list[str]]] = queue.Queue()
        self._suggest_pending = 0
        self._suggest_job: str | None = None

        self.start_var = tk.StringVar()
        self.radius_var = tk.StringVar(value="50")
        self.limit_var = tk.StringVar(value="50")
        self.subtype_var = tk.StringVar(value=_ANY_SUBTYPE)
        self.landable_var = tk.StringVar(value=_LANDABLE_LABEL[LANDABLE_ANY])
        self.arrival_var = tk.StringVar()
        self.status_var = tk.StringVar(value="")
        self.totals_var = tk.StringVar(value="Поиск не выполнялся")
        self.elapsed_var = tk.StringVar(value="")
        self.detail_var = tk.StringVar(
            value="Выберите тело в таблице, чтобы увидеть его параметры."
        )

        self._build()
        self.bind("<Destroy>", self._on_destroy)
        add_backdrop(self, self.theme or get_theme(None))

    # ------------------------------------------------------------------ #
    # Construction
    # ------------------------------------------------------------------ #

    def _build(self) -> None:
        self.columnconfigure(0, weight=1)
        self.rowconfigure(3, weight=1)

        form_card = Card(
            self,
            title="Терраформируемые",
            note=(
                "Поиск вокруг одной системы. По умолчанию только статус "
                "Terraformable, любая посадка и все подтипы."
            ),
            theme=self.theme,
        )
        form_card.grid(row=0, column=0, sticky="ew")
        form = form_card.body
        form.columnconfigure(1, weight=1)

        ttk.Label(form, text="Начальная система", style="Card.TLabel").grid(
            row=0, column=0, sticky="w", padx=(0, 8)
        )
        self.start_entry = SuggestEntry(
            form,
            textvariable=self.start_var,
            theme=self.theme or get_theme(None),
            on_query=self._on_suggest_query,
            width=30,
        )
        self.start_entry.grid(row=0, column=1, sticky="ew")

        ttk.Label(
            form, text="Радиус поиска, св. лет", style="Card.TLabel"
        ).grid(row=1, column=0, sticky="w", padx=(0, 8), pady=(6, 0))
        self.radius_entry = ttk.Entry(
            form, textvariable=self.radius_var, width=10
        )
        self.radius_entry.grid(row=1, column=1, sticky="w", pady=(6, 0))

        ttk.Label(
            form, text="Лимит результатов", style="Card.TLabel"
        ).grid(row=2, column=0, sticky="w", padx=(0, 8), pady=(6, 0))
        self.limit_entry = ttk.Entry(
            form, textvariable=self.limit_var, width=10
        )
        self.limit_entry.grid(row=2, column=1, sticky="w", pady=(6, 0))

        ttk.Label(form, text="Подтип", style="Card.TLabel").grid(
            row=3, column=0, sticky="w", padx=(0, 8), pady=(6, 0)
        )
        self.subtype_box = ttk.Combobox(
            form,
            textvariable=self.subtype_var,
            values=(_ANY_SUBTYPE, *SUBTYPES),
            state="readonly",
            width=32,
            style="Card.TCombobox",
        )
        self.subtype_box.grid(row=3, column=1, sticky="w", pady=(6, 0))

        ttk.Label(form, text="Посадка", style="Card.TLabel").grid(
            row=4, column=0, sticky="w", padx=(0, 8), pady=(6, 0)
        )
        self.landable_box = ttk.Combobox(
            form,
            textvariable=self.landable_var,
            values=_LANDABLE_LABELS,
            state="readonly",
            width=24,
            style="Card.TCombobox",
        )
        self.landable_box.grid(row=4, column=1, sticky="w", pady=(6, 0))

        ttk.Label(
            form,
            text="Дальность прибытия, св. секунд",
            style="Card.TLabel",
        ).grid(row=5, column=0, sticky="w", padx=(0, 8), pady=(6, 0))
        self.arrival_entry = ttk.Entry(
            form, textvariable=self.arrival_var, width=12
        )
        self.arrival_entry.grid(row=5, column=1, sticky="w", pady=(6, 0))

        ttk.Label(
            form,
            text=(
                "Пустое поле прибытия — без ограничения. Spansh не умеет "
                "фильтровать по дальности прибытия, поэтому этот фильтр "
                "применяется локально к уже полученным строкам."
            ),
            style="CardHint.TLabel",
            wraplength=900,
            justify="left",
        ).grid(row=6, column=0, columnspan=2, sticky="w", pady=(4, 0))

        actions = ttk.Frame(form, style="Card.TFrame")
        actions.grid(row=7, column=0, columnspan=2, sticky="ew", pady=(12, 0))
        self._search_button = ttk.Button(
            actions,
            text="Найти",
            style="Accent.TButton",
            command=self._on_search,
        )
        self._search_button.grid(row=0, column=0)
        self._cancel_button = ttk.Button(
            actions, text="Отмена", command=self._on_cancel, state="disabled"
        )
        self._cancel_button.grid(row=0, column=1, padx=(8, 0))

        self.progress_line = ProgressLine(form, theme=self.theme)
        self.progress_line.grid(
            row=8, column=0, columnspan=2, sticky="ew", pady=(10, 0)
        )
        self.progress_line.reset()

        totals_card = Card(
            self,
            title="Итог",
            note=(
                "Состояние берётся из terraforming_state; посадка и подтип "
                "по умолчанию не ограничены."
            ),
            theme=self.theme,
        )
        totals_card.grid(row=1, column=0, sticky="ew", pady=(10, 0))
        totals = totals_card.body
        totals.columnconfigure(0, weight=1)
        ttk.Label(
            totals,
            textvariable=self.totals_var,
            style="Card.TLabel",
            wraplength=1100,
            justify="left",
        ).grid(row=0, column=0, sticky="w")
        ttk.Label(
            totals,
            textvariable=self.elapsed_var,
            style="CardHint.TLabel",
        ).grid(row=1, column=0, sticky="w", pady=(4, 0))

        body_card = Card(
            self,
            title="Тело",
            note="Строка с посадкой подсвечена.",
            theme=self.theme,
        )
        body_card.grid(row=2, column=0, sticky="ew", pady=(10, 0))
        body_card.body.columnconfigure(0, weight=1)
        ttk.Label(
            body_card.body,
            textvariable=self.detail_var,
            style="Card.TLabel",
            wraplength=1100,
            justify="left",
        ).grid(row=0, column=0, sticky="w")

        results_card = Card(
            self,
            title="Найденные тела",
            note="Ближайшие к стартовой системе сверху.",
            theme=self.theme,
        )
        results_card.grid(row=3, column=0, sticky="nsew", pady=(10, 0))
        results_card.body.columnconfigure(0, weight=1)
        results_card.body.rowconfigure(0, weight=1)
        self.results_table = ScrollTable(
            results_card.body,
            BODY_COLUMNS,
            height=360,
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

    # ------------------------------------------------------------------ #
    # State
    # ------------------------------------------------------------------ #

    def start_system(self) -> str:
        return self.start_var.get().strip()

    def radius_ly(self) -> float:
        raw = self.radius_var.get().replace(",", ".").strip()
        if not raw:
            raise ValueError("Радиус поиска должен быть числом больше нуля")
        try:
            value = float(raw)
        except ValueError:
            raise ValueError(
                "Радиус поиска должен быть числом больше нуля"
            ) from None
        if not math.isfinite(value) or value <= 0:
            raise ValueError("Радиус поиска должен быть числом больше нуля")
        if value > MAX_RADIUS_LY:
            raise ValueError(
                f"Радиус поиска не должен превышать {MAX_RADIUS_LY:g} св. лет"
            )
        return value

    def limit(self) -> int:
        raw = self.limit_var.get().strip()
        try:
            value = int(raw)
        except ValueError:
            raise ValueError(
                f"Лимит результатов должен быть целым числом от 1 до {MAX_LIMIT}"
            ) from None
        if not 1 <= value <= MAX_LIMIT:
            raise ValueError(
                f"Лимит результатов должен быть от 1 до {MAX_LIMIT}"
            )
        return value

    def subtype(self) -> str:
        value = self.subtype_var.get().strip()
        return "" if value == _ANY_SUBTYPE else value

    def landable(self) -> str:
        return _LANDABLE_BY_LABEL.get(self.landable_var.get(), LANDABLE_ANY)

    def max_arrival_ls(self) -> float | None:
        raw = self.arrival_var.get().replace(",", ".").strip()
        if not raw:
            return None
        try:
            value = float(raw)
        except ValueError:
            raise ValueError(
                "Дальность прибытия должна быть числом больше нуля или пустой"
            ) from None
        if not math.isfinite(value) or value <= 0:
            raise ValueError(
                "Дальность прибытия должна быть числом больше нуля или пустой"
            )
        return value

    def query(self, reference: SystemRef) -> TerraformQuery:
        return TerraformQuery(
            reference=reference,
            radius_ly=self.radius_ly(),
            limit=self.limit(),
            subtype=self.subtype(),
            landable=self.landable(),
            max_arrival_ls=self.max_arrival_ls(),
        )

    def apply(self, settings: Settings) -> None:
        self.start_var.set(settings.terraform_start_system)
        self.radius_var.set(f"{settings.terraform_radius_ly:g}")
        self.limit_var.set(str(settings.terraform_limit))
        self.subtype_var.set(settings.terraform_subtype or _ANY_SUBTYPE)
        self.landable_var.set(
            _LANDABLE_LABEL.get(settings.terraform_landable, _LANDABLE_LABEL[LANDABLE_ANY])
        )
        arrival = settings.terraform_max_arrival_ls
        self.arrival_var.set(f"{arrival:g}" if arrival > 0 else "")

    def form_state(self) -> dict[str, str]:
        return {
            "start": self.start_var.get(),
            "radius": self.radius_var.get(),
            "limit": self.limit_var.get(),
            "subtype": self.subtype_var.get(),
            "landable": self.landable_var.get(),
            "arrival": self.arrival_var.get(),
        }

    def restore_form_state(self, state: dict[str, str]) -> None:
        self.start_var.set(state.get("start", ""))
        self.radius_var.set(state.get("radius", "50"))
        self.limit_var.set(state.get("limit", "50"))
        self.subtype_var.set(state.get("subtype", _ANY_SUBTYPE))
        self.landable_var.set(
            state.get("landable", _LANDABLE_LABEL[LANDABLE_ANY])
        )
        self.arrival_var.set(state.get("arrival", ""))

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
        self._search_button.configure(
            state="disabled" if busy else "normal",
            text="Ищу…" if busy else "Найти",
        )
        self._cancel_button.configure(state="normal" if busy else "disabled")

    def clear_result(self, text: str) -> None:
        self._result = None
        self.totals_var.set("Поиск не выполнялся")
        self.results_table.render([])
        self.detail_var.set(
            "Выберите тело в таблице, чтобы увидеть его параметры."
        )
        self.status_var.set(text)
        self.clear_progress()

    def show_result(self, result: TerraformResult) -> None:
        self._result = result
        query = result.query
        rows: list[RowSpec] = []
        for hit in result.hits:
            body = hit.body
            rows.append(
                RowSpec(
                    values={
                        "system": hit.system.name,
                        "body": body.name,
                        "subtype": body.subtype or "—",
                        "atmosphere": body.atmosphere or "—",
                        "landable": "да" if body.is_landable else "нет",
                        "gravity": _number(body.gravity, 2),
                        "temperature": _number(body.temperature, 0),
                        "pressure": _number(body.pressure, 2),
                        "arrival": _number(body.distance_to_arrival, 1),
                        "distance": f"{hit.distance:.1f}",
                    },
                    highlight=body.is_landable,
                )
            )
        self.results_table.render(rows)

        parts = [
            f"{query.reference.name}: {len(result.hits)} тел в радиусе "
            f"{query.radius_ly:g} св. лет"
        ]
        if query.subtype:
            parts.append(f"подтип «{query.subtype}»")
        if query.landable == LANDABLE_ONLY:
            parts.append("только с посадкой")
        elif query.landable == "not_landable":
            parts.append("только без посадки")
        if query.max_arrival_ls is not None:
            parts.append(f"прибытие ≤ {query.max_arrival_ls:g} св. секунд")
        totals = ", ".join(parts) + "."
        if result.total is not None and not result.arrival_filtered:
            totals += f" Всего по этому фильтру в Spansh: {result.total}."
        if result.arrival_filtered:
            totals += f" Просмотрено строк: {result.scanned}."
        if result.limit_reached:
            totals += f" Показаны первые {len(result.hits)} (лимит {query.limit})."
        if result.scan_limited:
            totals += (
                f" Просмотрено {result.scanned} строк — сузьте радиус или "
                "подтип, чтобы увидеть остальное."
            )
        self.totals_var.set(totals)

        if result.empty:
            if result.arrival_filtered:
                self.status_var.set(
                    "Подходящих тел нет. Возможно, фильтр по дальности прибытия "
                    "слишком жёсткий."
                )
            else:
                self.status_var.set(
                    "Подходящих тел нет. Увеличьте радиус или ослабьте фильтры."
                )
        else:
            self.status_var.set(
                "Выберите строку, чтобы увидеть карточку тела. Строки с "
                "посадкой подсвечены."
            )

    # ------------------------------------------------------------------ #
    # Selection
    # ------------------------------------------------------------------ #

    def _on_select(self, index: int) -> None:
        if self._result is None or not 0 <= index < len(self._result.hits):
            return
        hit = self._result.hits[index]
        self.detail_var.set(_body_detail(hit))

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


def _body_detail(hit: BodyHit) -> str:
    body = hit.body
    pressure = (
        "—" if body.pressure is None else f"{body.pressure:,.3f} атм".replace(",", " ")
    )
    gravity = "—" if body.gravity is None else f"{body.gravity:.2f} g"
    temperature = (
        "—" if body.temperature is None else f"{body.temperature:,.0f} K".replace(",", " ")
    )
    arrival = (
        "—"
        if body.distance_to_arrival is None
        else f"{body.distance_to_arrival:,.1f} св. секунд".replace(",", " ")
    )
    atmosphere = body.atmosphere or "нет данных"
    volcanism = body.volcanism or "нет"
    return (
        f"{body.name} — {body.subtype or 'подтип неизвестен'}.\n"
        f"Система {hit.system.name}, {hit.distance:.1f} св. лет от старта. "
        f"Посадка: {'да' if body.is_landable else 'нет'}; "
        f"до прибытия: {arrival}.\n"
        f"Атмосфера: {atmosphere}; гравитация: {gravity}; "
        f"температура: {temperature}; давление: {pressure}.\n"
        f"Вулканизм: {volcanism}. Состояние Spansh: Terraformable."
    )


def _number(value: float | None, digits: int) -> str:
    if value is None:
        return "—"
    if digits <= 0:
        return f"{value:.0f}"
    return f"{value:.{digits}f}"


__all__ = ["BODY_COLUMNS", "TerraformTab"]

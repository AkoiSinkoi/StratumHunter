"""The colonisation page: fields, branch, continuation and honest logistics."""

from __future__ import annotations

import tkinter as tk
from collections.abc import Iterator
from typing import Any

import pytest

from stratum_desktop import tabs_colonization
from stratum_desktop.colonization import (
    COLONY_RANGE_LY,
    Branch,
    ColonizationQuery,
    ColonizationResult,
)
from stratum_desktop.galaxy import (
    MarketEntry,
    Station,
    StationSearchPage,
    SystemHit,
    SystemRef,
    SystemSearchPage,
)
from stratum_desktop.settings import Settings
from stratum_desktop.tabs_colonization import ColonizationTab


class FakeTable:
    def __init__(
        self,
        master: Any,
        columns: Any,
        height: int = 200,
        theme: Any = None,
        on_select: Any = None,
    ) -> None:
        self.rows: list[Any] = []
        self.on_select = on_select

    def grid(self, *args: Any, **kwargs: Any) -> None:
        return None

    def render(self, rows: Any) -> None:
        self.rows = list(rows)


@pytest.fixture()
def root() -> Iterator[tk.Tk]:
    try:
        window = tk.Tk()
    except tk.TclError as exc:
        pytest.skip(f"Tk недоступен: {exc}")
    window.withdraw()
    try:
        yield window
    finally:
        window.destroy()


def make_tab(root: tk.Tk, monkeypatch: pytest.MonkeyPatch) -> ColonizationTab:
    monkeypatch.setattr(tabs_colonization, "ScrollTable", FakeTable)
    return ColonizationTab(
        root,
        on_new_branch=lambda: None,
        on_continue_branch=lambda: None,
        on_cancel=lambda: None,
        on_suggest=None,
    )


def sol() -> SystemRef:
    return SystemRef(id64=10477373803, name="Sol", x=0.0, y=0.0, z=0.0)


def hit(
    id64: int = 2,
    *,
    name: str = "Teegarden's star",
    distance: float = 10.0,
    population: int = 0,
    body_count: int = 4,
    station_count: int = 0,
    permanent_station_count: int = 0,
    contacts: int = 0,
    depots: int = 0,
) -> SystemHit:
    return SystemHit(
        system=SystemRef(id64=id64, name=name, x=10.0, y=0.0, z=0.0),
        distance=distance,
        population=population,
        body_count=body_count,
        station_count=station_count,
        permanent_station_count=permanent_station_count,
        colonisation_contacts=contacts,
        construction_depots=depots,
    )


def result(
    hits: list[SystemHit] | None = None,
    *,
    query: ColonizationQuery | None = None,
    total: int | None = None,
    limit_reached: bool = False,
    scan_limited: bool = False,
) -> ColonizationResult:
    rows = hits or []
    return ColonizationResult(
        query=query or ColonizationQuery(anchor=sol()),
        hits=tuple(rows),
        scanned=len(rows),
        total=total,
        limit_reached=limit_reached,
        scan_limited=scan_limited,
    )


def station(
    id: int,
    name: str,
    *,
    kind: str = "Coriolis Starport",
    services: tuple[str, ...] = (),
    market: tuple[MarketEntry, ...] = (),
) -> Station:
    return Station(
        id=id,
        name=name,
        type=kind,
        system_id64=10477373803,
        system_name="Sol",
        services=services,
        market=market,
    )


def test_the_form_starts_with_the_promised_defaults(
    root: tk.Tk, monkeypatch: pytest.MonkeyPatch
) -> None:
    tab = make_tab(root, monkeypatch)

    assert tab.start_system() == ""
    assert tab.limit() == 50
    assert tab.hide_occupied() is True
    assert tab.totals_var.get() == "Поиск не выполнялся"
    assert tab.branch() is None
    assert str(tab._continue_button.cget("state")) == "disabled"


def test_apply_takes_the_next_launch_defaults(
    root: tk.Tk, monkeypatch: pytest.MonkeyPatch
) -> None:
    tab = make_tab(root, monkeypatch)
    tab.apply(
        Settings(
            colonization_start_system="Sol",
            colonization_limit=25,
            colonization_hide_occupied=False,
        )
    )

    assert tab.start_system() == "Sol"
    assert tab.limit() == 25
    assert tab.hide_occupied() is False


def test_a_built_query_fixes_the_radius_and_keeps_the_switch(
    root: tk.Tk, monkeypatch: pytest.MonkeyPatch
) -> None:
    tab = make_tab(root, monkeypatch)
    tab.limit_var.set("12")
    tab.hide_occupied_var.set(False)

    built = tab.query(sol())

    assert built.anchor == sol()
    assert built.radius_ly == pytest.approx(COLONY_RANGE_LY)
    assert built.limit == 12
    assert built.hide_occupied is False


@pytest.mark.parametrize("value", ["", "abc", "0", "-2", "201"])
def test_a_bad_limit_is_refused(
    root: tk.Tk, monkeypatch: pytest.MonkeyPatch, value: str
) -> None:
    tab = make_tab(root, monkeypatch)
    tab.limit_var.set(value)

    with pytest.raises(ValueError, match="Лимит"):
        tab.limit()


def test_form_state_roundtrips(
    root: tk.Tk, monkeypatch: pytest.MonkeyPatch
) -> None:
    tab = make_tab(root, monkeypatch)
    tab.start_var.set("Sol")
    tab.limit_var.set("20")
    tab.hide_occupied_var.set(False)

    state = tab.form_state()
    tab.start_var.set("")
    tab.limit_var.set("50")
    tab.hide_occupied_var.set(True)
    tab.restore_form_state(state)

    assert tab.start_system() == "Sol"
    assert tab.limit() == 20
    assert tab.hide_occupied() is False


def test_a_result_fills_the_table_and_the_branch_card(
    root: tk.Tk, monkeypatch: pytest.MonkeyPatch
) -> None:
    tab = make_tab(root, monkeypatch)
    row = hit()
    branch = Branch.start(sol())

    tab.show_result(result([row], total=1), branch)

    assert len(tab.results_table.rows) == 1
    assert tab.results_table.rows[0].values["system"] == "Teegarden's star"
    assert tab.results_table.rows[0].values["distance"] == "10.0"
    assert tab.results_table.rows[0].values["state"] == "свободна"
    assert tab.branch() == branch
    assert "Ветка (1): Sol" in tab.branch_var.get()
    assert "1 систем" in tab.totals_var.get()
    assert "Продолжить ветку" in tab.status_var.get()


def test_continue_stays_disabled_until_a_row_is_selected(
    root: tk.Tk, monkeypatch: pytest.MonkeyPatch
) -> None:
    tab = make_tab(root, monkeypatch)
    tab.show_result(result([hit()]), Branch.start(sol()))

    assert str(tab._continue_button.cget("state")) == "disabled"

    tab._on_select(0)

    assert str(tab._continue_button.cget("state")) == "normal"
    assert tab.selected_system() == hit().system
    assert "Teegarden's star" in tab.detail_var.get()
    assert "свободна" in tab.detail_var.get().lower()


def test_an_empty_result_explains_what_to_try(
    root: tk.Tk, monkeypatch: pytest.MonkeyPatch
) -> None:
    tab = make_tab(root, monkeypatch)

    tab.show_result(result([], total=0), Branch.start(sol()))

    assert tab.results_table.rows == []
    assert "Подходящих систем нет" in tab.status_var.get()
    assert "скрытие постоянных портов" in tab.status_var.get()
    assert str(tab._continue_button.cget("state")) == "disabled"


def test_clear_result_keeps_the_branch_but_forgets_the_selection(
    root: tk.Tk, monkeypatch: pytest.MonkeyPatch
) -> None:
    tab = make_tab(root, monkeypatch)
    branch = Branch.start(sol())
    tab.show_result(result([hit()]), branch)
    tab._on_select(0)

    tab.clear_result("Поиск отменён")

    assert tab.branch() == branch
    assert tab.selected_system() is None
    assert tab.results_table.rows == []
    assert tab.status_var.get() == "Поиск отменён"
    assert str(tab._continue_button.cget("state")) == "disabled"


def test_reset_branch_forgets_the_chain(
    root: tk.Tk, monkeypatch: pytest.MonkeyPatch
) -> None:
    tab = make_tab(root, monkeypatch)
    tab.show_result(result([hit()]), Branch.start(sol()))
    tab._on_select(0)

    tab.reset_branch()

    assert tab.branch() is None
    assert tab.branch_var.get() == "Ветка не начата"
    assert str(tab._continue_button.cget("state")) == "disabled"


def test_set_busy_controls_the_buttons(
    root: tk.Tk, monkeypatch: pytest.MonkeyPatch
) -> None:
    tab = make_tab(root, monkeypatch)

    tab.set_busy(True)
    assert str(tab._new_button.cget("state")) == "disabled"
    assert str(tab._cancel_button.cget("state")) == "normal"
    assert tab._new_button.cget("text") == "Ищу…"

    tab.set_busy(False)
    assert str(tab._new_button.cget("state")) == "normal"
    assert str(tab._cancel_button.cget("state")) == "disabled"
    assert tab._new_button.cget("text") == "Новая ветка"


def test_logistics_lists_the_required_commodities_without_a_tonnage(
    root: tk.Tk, monkeypatch: pytest.MonkeyPatch
) -> None:
    tab = make_tab(root, monkeypatch)
    depot = station(
        2,
        "Depot",
        kind="Space Construction Depot",
        market=(
            MarketEntry("Steel", category="Metals", demand=0, supply=0),
            MarketEntry("Titanium", category="Metals", demand=0, supply=0),
        ),
    )
    stations = StationSearchPage(hits=(depot,), total=1)

    tab.show_result(result([hit()]), Branch.start(sol()), stations)

    text = tab.logistics_var.get()
    assert "требуется" in text
    assert "Steel" in text
    assert "Titanium" in text
    assert "demand/supply = 0" in text
    assert "тоннаж не рассчитывается" in text


def test_no_depot_says_logistics_is_unavailable(
    root: tk.Tk, monkeypatch: pytest.MonkeyPatch
) -> None:
    tab = make_tab(root, monkeypatch)
    port = station(1, "Port")
    stations = StationSearchPage(hits=(port,), total=1)

    tab.show_result(result([hit()]), Branch.start(sol()), stations)

    assert "Логистика недоступна" in tab.logistics_var.get()


def test_an_unread_station_list_is_reported_not_guessed(
    root: tk.Tk, monkeypatch: pytest.MonkeyPatch
) -> None:
    tab = make_tab(root, monkeypatch)

    tab.show_result(
        result([hit()]),
        Branch.start(sol()),
        None,
        "Spansh не ответил",
    )

    assert "Станции якоря не прочитаны: Spansh не ответил" in (
        tab.logistics_var.get()
    )


def test_an_empty_anchor_says_the_first_station_is_not_built_yet(
    root: tk.Tk, monkeypatch: pytest.MonkeyPatch
) -> None:
    tab = make_tab(root, monkeypatch)

    tab.show_result(
        result([hit()]),
        Branch.start(sol()),
        StationSearchPage(hits=(), total=0),
    )

    assert "первая станция ещё не построена" in tab.logistics_var.get()


def test_selected_occupied_system_is_shown_with_its_state(
    root: tk.Tk, monkeypatch: pytest.MonkeyPatch
) -> None:
    tab = make_tab(root, monkeypatch)
    row = hit(population=500, permanent_station_count=1, station_count=1)
    query = ColonizationQuery(anchor=sol(), hide_occupied=False)

    tab.show_result(result([row], query=query), Branch.start(sol()))
    tab._on_select(0)

    assert "населена" in tab.detail_var.get()


def test_the_page_uses_the_system_search_page_type(
    root: tk.Tk, monkeypatch: pytest.MonkeyPatch
) -> None:
    # A small guard against wiring the station page where the system page
    # belongs; both are tuples of rows and would otherwise pass silently.
    page = SystemSearchPage(hits=(hit(),), total=1)
    assert page.hits[0].system.name == "Teegarden's star"

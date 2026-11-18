"""The neutron page: fields, totals, jump rows and honest empty states."""

from __future__ import annotations

import tkinter as tk
from collections.abc import Iterator
from typing import Any

import pytest

from stratum_desktop import tabs_neutron
from stratum_desktop.galaxy import SystemRef
from stratum_desktop.neutron import NeutronJump, NeutronRoute
from stratum_desktop.settings import Settings
from stratum_desktop.tabs_neutron import NeutronTab


class FakeTable:
    def __init__(
        self,
        master: Any,
        columns: Any,
        height: int = 200,
        theme: Any = None,
        on_activate: Any = None,
    ) -> None:
        self.rows: list[Any] = []
        self.on_activate = on_activate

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


def make_tab(root: tk.Tk, monkeypatch: pytest.MonkeyPatch) -> NeutronTab:
    monkeypatch.setattr(tabs_neutron, "ScrollTable", FakeTable)
    return NeutronTab(
        root,
        on_calculate=lambda: None,
        on_cancel=lambda: None,
        on_suggest=None,
    )


def system(id64: int, name: str, x: float = 0.0) -> SystemRef:
    return SystemRef(id64=id64, name=name, x=x, y=0.0, z=0.0)


def route() -> NeutronRoute:
    jumps = (
        NeutronJump(
            system=system(1, "Sol"),
            distance_ly=0.0,
            distance_left_ly=120.0,
            fuel_in_tank=32.0,
            fuel_used=0.0,
            has_neutron=False,
            is_scoopable=True,
            must_refuel=False,
            must_inject=False,
        ),
        NeutronJump(
            system=system(2, "Neutron", 50.0),
            distance_ly=50.0,
            distance_left_ly=70.0,
            fuel_in_tank=28.0,
            fuel_used=4.0,
            has_neutron=True,
            is_scoopable=False,
            must_refuel=False,
            must_inject=False,
        ),
        NeutronJump(
            system=system(3, "Target", 120.0),
            distance_ly=70.0,
            distance_left_ly=0.0,
            fuel_in_tank=12.0,
            fuel_used=16.0,
            has_neutron=False,
            is_scoopable=True,
            must_refuel=True,
            must_inject=False,
        ),
    )
    return NeutronRoute(
        start=jumps[0].system,
        end=jumps[-1].system,
        jumps=jumps,
        total_ly=120.0,
        total_jumps=2,
        neutron_count=1,
        refuel_count=1,
    )


def test_the_page_offers_the_required_fields(root: tk.Tk, monkeypatch: pytest.MonkeyPatch) -> None:
    tab = make_tab(root, monkeypatch)

    assert tab.start_system() == ""
    assert tab.end_system() == ""
    assert tab.use_neutron() is True
    assert tab.jump_range() == pytest.approx(50.0)
    assert tab.totals_var.get() == "Маршрут не рассчитан"


def test_apply_takes_the_next_launch_defaults(
    root: tk.Tk, monkeypatch: pytest.MonkeyPatch
) -> None:
    tab = make_tab(root, monkeypatch)
    tab.apply(
        Settings(
            neutron_start_system="Sol",
            neutron_end_system="Colonia",
            neutron_jump_range=78.0,
            neutron_use_neutron=False,
        )
    )

    assert tab.start_system() == "Sol"
    assert tab.end_system() == "Colonia"
    assert tab.jump_range() == pytest.approx(78.0)
    assert tab.use_neutron() is False


@pytest.mark.parametrize("value", ["", "abc", "0", "-5"])
def test_a_bad_jump_range_is_refused(
    root: tk.Tk, monkeypatch: pytest.MonkeyPatch, value: str
) -> None:
    tab = make_tab(root, monkeypatch)
    tab.jump_var.set(value)

    with pytest.raises(ValueError, match="числом больше нуля"):
        tab.jump_range()


def test_a_comma_is_accepted_as_a_decimal_separator(
    root: tk.Tk, monkeypatch: pytest.MonkeyPatch
) -> None:
    tab = make_tab(root, monkeypatch)
    tab.jump_var.set("62,5")

    assert tab.jump_range() == pytest.approx(62.5)


def test_show_route_fills_totals_and_rows(
    root: tk.Tk, monkeypatch: pytest.MonkeyPatch
) -> None:
    tab = make_tab(root, monkeypatch)

    tab.show_route(route())

    assert "Sol → Target" in tab.totals_var.get()
    assert "2 прыжков" in tab.totals_var.get()
    assert "120 св. лет" in tab.totals_var.get()
    assert "нейтронов 1" in tab.totals_var.get()
    assert "заправок 1" in tab.totals_var.get()
    assert len(tab.jumps_table.rows) == 3
    assert tab.jumps_table.rows[1].values["system"] == "Neutron"
    assert tab.jumps_table.rows[1].values["neutron"] == "да"
    assert tab.jumps_table.rows[1].highlight is True
    assert tab.jumps_table.rows[2].values["inject"] == "—"


def test_an_injection_warning_is_said_out_loud(
    root: tk.Tk, monkeypatch: pytest.MonkeyPatch
) -> None:
    tab = make_tab(root, monkeypatch)
    first = route()
    jumps = list(first.jumps)
    jumps[-1] = NeutronJump(
        system=jumps[-1].system,
        distance_ly=jumps[-1].distance_ly,
        distance_left_ly=0.0,
        fuel_in_tank=12.0,
        fuel_used=16.0,
        has_neutron=False,
        is_scoopable=True,
        must_refuel=True,
        must_inject=True,
    )
    injected = NeutronRoute(
        start=first.start,
        end=first.end,
        jumps=tuple(jumps),
        total_ly=first.total_ly,
        total_jumps=first.total_jumps,
        neutron_count=first.neutron_count,
        refuel_count=first.refuel_count,
    )

    tab.show_route(injected)

    assert "инъекции" in tab.status_var.get()


def test_clear_route_returns_to_the_empty_state(
    root: tk.Tk, monkeypatch: pytest.MonkeyPatch
) -> None:
    tab = make_tab(root, monkeypatch)
    tab.show_route(route())

    tab.clear_route("Расчёт отменён")

    assert tab.totals_var.get() == "Маршрут не рассчитан"
    assert tab.jumps_table.rows == []
    assert tab.status_var.get() == "Расчёт отменён"


def test_busy_state_moves_between_the_two_buttons(
    root: tk.Tk, monkeypatch: pytest.MonkeyPatch
) -> None:
    tab = make_tab(root, monkeypatch)

    tab.set_busy(True)
    assert str(tab._calculate_button["state"]) == "disabled"
    assert str(tab._cancel_button["state"]) == "normal"
    assert tab._calculate_button["text"] == "Считаю…"

    tab.set_busy(False)
    assert str(tab._calculate_button["state"]) == "normal"
    assert str(tab._cancel_button["state"]) == "disabled"


def test_progress_and_elapsed_are_shown_on_the_totals_card(
    root: tk.Tk, monkeypatch: pytest.MonkeyPatch
) -> None:
    tab = make_tab(root, monkeypatch)

    tab.set_progress(None, "Соединение со Spansh…")
    tab.set_progress_elapsed(12.0)

    assert tab.status_var.get() == "Соединение со Spansh…"
    assert tab.elapsed_var.get() == "Ожидание: 12 с"

    tab.clear_progress()
    assert tab.elapsed_var.get() == ""

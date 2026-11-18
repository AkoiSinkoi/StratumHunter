"""The terraform page: fields, totals, rows, the body card and empty states."""

from __future__ import annotations

import tkinter as tk
from collections.abc import Iterator
from typing import Any

import pytest

from stratum_desktop import tabs_terraform
from stratum_desktop.galaxy import Body, BodyHit, SystemRef
from stratum_desktop.settings import Settings
from stratum_desktop.tabs_terraform import TerraformTab
from stratum_desktop.terraform import (
    LANDABLE_NEVER,
    LANDABLE_ONLY,
    TerraformQuery,
    TerraformResult,
)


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


def make_tab(root: tk.Tk, monkeypatch: pytest.MonkeyPatch) -> TerraformTab:
    monkeypatch.setattr(tabs_terraform, "ScrollTable", FakeTable)
    return TerraformTab(
        root,
        on_search=lambda: None,
        on_cancel=lambda: None,
        on_suggest=None,
    )


def reference() -> SystemRef:
    return SystemRef(id64=1, name="Sol", x=0.0, y=0.0, z=0.0)


def hit(
    body_id: int,
    *,
    name: str | None = None,
    subtype: str = "Water world",
    landable: bool = True,
    arrival: float | None = 900.0,
    distance: float = 20.0,
) -> BodyHit:
    body = Body(
        id64=body_id,
        system_id64=1,
        name=name or f"Body {body_id}",
        subtype=subtype,
        atmosphere="Thick Water",
        gravity=1.25,
        temperature=290.0,
        pressure=1.5,
        is_landable=landable,
        distance_to_arrival=arrival,
        volcanism="None",
        terraformable=True,
    )
    return BodyHit(
        body=body,
        system=SystemRef(id64=1, name="Sol", x=0.0, y=0.0, z=0.0),
        distance=distance,
    )


def result(
    hits: list[BodyHit] | None = None,
    *,
    query: TerraformQuery | None = None,
    total: int | None = None,
    limit_reached: bool = False,
    scan_limited: bool = False,
) -> TerraformResult:
    rows = hits or []
    return TerraformResult(
        query=query or TerraformQuery(reference=reference(), radius_ly=100.0),
        hits=tuple(rows),
        scanned=len(rows),
        total=total,
        limit_reached=limit_reached,
        scan_limited=scan_limited,
    )


def test_the_form_starts_with_the_promised_defaults(
    root: tk.Tk, monkeypatch: pytest.MonkeyPatch
) -> None:
    tab = make_tab(root, monkeypatch)

    assert tab.start_system() == ""
    assert tab.radius_ly() == pytest.approx(50.0)
    assert tab.limit() == 50
    assert tab.subtype() == ""
    assert tab.landable() == "any"
    assert tab.max_arrival_ls() is None
    assert tab.totals_var.get() == "Поиск не выполнялся"


def test_apply_takes_the_next_launch_defaults(
    root: tk.Tk, monkeypatch: pytest.MonkeyPatch
) -> None:
    tab = make_tab(root, monkeypatch)
    tab.apply(
        Settings(
            terraform_start_system="Sol",
            terraform_radius_ly=120.0,
            terraform_limit=25,
            terraform_subtype="Water world",
            terraform_landable=LANDABLE_ONLY,
            terraform_max_arrival_ls=500.0,
        )
    )

    assert tab.start_system() == "Sol"
    assert tab.radius_ly() == pytest.approx(120.0)
    assert tab.limit() == 25
    assert tab.subtype() == "Water world"
    assert tab.landable() == LANDABLE_ONLY
    assert tab.max_arrival_ls() == pytest.approx(500.0)


def test_a_built_query_carries_every_field(
    root: tk.Tk, monkeypatch: pytest.MonkeyPatch
) -> None:
    tab = make_tab(root, monkeypatch)
    tab.radius_var.set("75")
    tab.limit_var.set("10")
    tab.subtype_var.set("Earth-like world")
    tab.landable_var.set("Только без посадки")
    tab.arrival_var.set("1500")

    built = tab.query(reference())

    assert built.reference == reference()
    assert built.radius_ly == pytest.approx(75.0)
    assert built.limit == 10
    assert built.subtype == "Earth-like world"
    assert built.landable == LANDABLE_NEVER
    assert built.max_arrival_ls == pytest.approx(1500.0)


@pytest.mark.parametrize("value", ["", "abc", "0", "-5"])
def test_a_bad_radius_is_refused(
    root: tk.Tk, monkeypatch: pytest.MonkeyPatch, value: str
) -> None:
    tab = make_tab(root, monkeypatch)
    tab.radius_var.set(value)

    with pytest.raises(ValueError, match="Радиус"):
        tab.radius_ly()


def test_a_radius_above_the_ceiling_is_refused(
    root: tk.Tk, monkeypatch: pytest.MonkeyPatch
) -> None:
    tab = make_tab(root, monkeypatch)
    tab.radius_var.set("501")

    with pytest.raises(ValueError, match="превышать"):
        tab.radius_ly()


@pytest.mark.parametrize("value", ["", "abc", "0", "600"])
def test_a_bad_limit_is_refused(
    root: tk.Tk, monkeypatch: pytest.MonkeyPatch, value: str
) -> None:
    tab = make_tab(root, monkeypatch)
    tab.limit_var.set(value)

    with pytest.raises(ValueError, match="Лимит"):
        tab.limit()


@pytest.mark.parametrize("value", ["abc", "0", "-2"])
def test_a_bad_arrival_is_refused(
    root: tk.Tk, monkeypatch: pytest.MonkeyPatch, value: str
) -> None:
    tab = make_tab(root, monkeypatch)
    tab.arrival_var.set(value)

    with pytest.raises(ValueError, match="прибытия"):
        tab.max_arrival_ls()


def test_a_comma_is_accepted_as_a_decimal_separator(
    root: tk.Tk, monkeypatch: pytest.MonkeyPatch
) -> None:
    tab = make_tab(root, monkeypatch)
    tab.radius_var.set("62,5")
    tab.arrival_var.set("1500,5")

    assert tab.radius_ly() == pytest.approx(62.5)
    assert tab.max_arrival_ls() == pytest.approx(1500.5)


def test_show_result_fills_totals_and_rows(
    root: tk.Tk, monkeypatch: pytest.MonkeyPatch
) -> None:
    tab = make_tab(root, monkeypatch)
    water = hit(1, name="Sol A 1", subtype="Water world", landable=False)
    hmc = hit(2, name="Sol A 2", subtype="High metal content world")
    query = TerraformQuery(reference=reference(), radius_ly=100.0)
    found = result([water, hmc], query=query, total=229)

    tab.show_result(found)

    totals = tab.totals_var.get()
    assert "Sol" in totals
    assert "2 тел" in totals
    assert "100 св. лет" in totals
    assert "229" in totals
    assert len(tab.results_table.rows) == 2
    assert tab.results_table.rows[0].values["body"] == "Sol A 1"
    assert tab.results_table.rows[0].values["landable"] == "нет"
    assert tab.results_table.rows[0].highlight is False
    assert tab.results_table.rows[1].values["landable"] == "да"
    assert tab.results_table.rows[1].highlight is True
    assert tab.results_table.rows[1].values["gravity"] == "1.25"
    assert tab.results_table.rows[0].values["arrival"] == "900.0"


def test_selecting_a_row_fills_the_body_card(
    root: tk.Tk, monkeypatch: pytest.MonkeyPatch
) -> None:
    tab = make_tab(root, monkeypatch)
    tab.show_result(result([hit(1, name="Sol A 1", landable=False)]))

    tab._on_select(0)

    detail = tab.detail_var.get()
    assert "Sol A 1" in detail
    assert "Water world" in detail
    assert "Посадка: нет" in detail
    assert "Terraformable" in detail


def test_selection_ignores_a_row_outside_the_result(
    root: tk.Tk, monkeypatch: pytest.MonkeyPatch
) -> None:
    tab = make_tab(root, monkeypatch)
    default = tab.detail_var.get()

    tab._on_select(0)

    assert tab.detail_var.get() == default


def test_an_empty_result_says_what_to_change(
    root: tk.Tk, monkeypatch: pytest.MonkeyPatch
) -> None:
    tab = make_tab(root, monkeypatch)

    tab.show_result(result([]))

    assert tab.results_table.rows == []
    assert "Подходящих тел нет" in tab.status_var.get()
    assert "радиус" in tab.status_var.get()


def test_an_empty_arrival_filter_is_named_as_the_suspect(
    root: tk.Tk, monkeypatch: pytest.MonkeyPatch
) -> None:
    tab = make_tab(root, monkeypatch)
    query = TerraformQuery(
        reference=reference(), radius_ly=100.0, max_arrival_ls=50.0
    )

    tab.show_result(result([], query=query))

    assert "дальности прибытия" in tab.status_var.get()


def test_the_result_limit_is_reported(
    root: tk.Tk, monkeypatch: pytest.MonkeyPatch
) -> None:
    tab = make_tab(root, monkeypatch)

    tab.show_result(result([hit(1)], limit_reached=True))

    assert "лимит" in tab.totals_var.get()


def test_the_scan_ceiling_is_reported(
    root: tk.Tk, monkeypatch: pytest.MonkeyPatch
) -> None:
    tab = make_tab(root, monkeypatch)

    tab.show_result(result([hit(1)], scan_limited=True))

    assert "сузьте радиус" in tab.totals_var.get()


def test_an_arrival_filter_reports_how_many_rows_were_read(
    root: tk.Tk, monkeypatch: pytest.MonkeyPatch
) -> None:
    tab = make_tab(root, monkeypatch)
    query = TerraformQuery(
        reference=reference(), radius_ly=100.0, max_arrival_ls=1000.0
    )
    found = TerraformResult(
        query=query,
        hits=(hit(1),),
        scanned=7,
        total=229,
    )

    tab.show_result(found)

    assert "Просмотрено строк: 7" in tab.totals_var.get()


def test_clear_result_returns_to_the_empty_state(
    root: tk.Tk, monkeypatch: pytest.MonkeyPatch
) -> None:
    tab = make_tab(root, monkeypatch)
    tab.show_result(result([hit(1)]))
    tab._on_select(0)

    tab.clear_result("Поиск отменён")

    assert tab.totals_var.get() == "Поиск не выполнялся"
    assert tab.results_table.rows == []
    assert "Выберите тело" in tab.detail_var.get()
    assert tab.status_var.get() == "Поиск отменён"


def test_busy_disables_the_buttons(
    root: tk.Tk, monkeypatch: pytest.MonkeyPatch
) -> None:
    tab = make_tab(root, monkeypatch)

    tab.set_busy(True)
    assert str(tab._search_button.cget("state")) == "disabled"
    assert str(tab._cancel_button.cget("state")) == "normal"

    tab.set_busy(False)
    assert str(tab._search_button.cget("state")) == "normal"
    assert str(tab._cancel_button.cget("state")) == "disabled"


def test_the_form_state_survives_a_rebuild(
    root: tk.Tk, monkeypatch: pytest.MonkeyPatch
) -> None:
    first = make_tab(root, monkeypatch)
    first.start_var.set("Sol")
    first.radius_var.set("75")
    first.limit_var.set("12")
    first.subtype_var.set("Water world")
    first.landable_var.set("Только с посадкой")
    first.arrival_var.set("900")
    saved = first.form_state()
    first.destroy()

    second = make_tab(root, monkeypatch)
    second.restore_form_state(saved)

    assert second.start_system() == "Sol"
    assert second.radius_ly() == pytest.approx(75.0)
    assert second.limit() == 12
    assert second.subtype() == "Water world"
    assert second.landable() == LANDABLE_ONLY
    assert second.max_arrival_ls() == pytest.approx(900.0)

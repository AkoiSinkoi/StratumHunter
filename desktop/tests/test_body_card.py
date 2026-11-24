"""The body card shows why a planet is on the list, not just its percentage.

The domain layer behind the card is tested in ``test_explain.py``.  Here the
real window is built on a withdrawn root, so the tests also cover the wiring a
commander touches: the picker, the factor table, the "nothing fits" case and
the close button.
"""

from __future__ import annotations

from collections.abc import Iterator
from dataclasses import replace

import pytest
import tkinter as tk

from stratum_desktop.body_card import BodyCardWindow
from stratum_desktop.galaxy import Body, SystemRef
from stratum_desktop.planner import PlanetPick
from stratum_desktop.rules import RulePack, load_rule_pack
from stratum_desktop.theme import DARK

HMC = "High metal content world"


@pytest.fixture(scope="module")
def pack() -> RulePack:
    return load_rule_pack()


@pytest.fixture()
def root() -> Iterator[tk.Tk]:
    try:
        window = tk.Tk()
    except tk.TclError as exc:  # no display, e.g. a bare CI runner
        pytest.skip(f"Tk недоступен: {exc}")
    window.withdraw()
    try:
        yield window
    finally:
        window.destroy()


def body(**overrides: object) -> Body:
    base = Body(
        id64=1,
        system_id64=2,
        name="A 1",
        subtype=HMC,
        atmosphere="Thin Ammonia",
        gravity=0.2,
        temperature=170.0,
        pressure=0.005,
        volcanism="None",
    )
    return replace(base, **overrides)


def pick(rank: int, item: Body, system: str = "Pueloe EA-A b78") -> PlanetPick:
    ref = SystemRef(id64=item.system_id64, name=system, x=0.0, y=0.0, z=0.0)
    return PlanetPick(
        rank=rank,
        system=ref,
        body=item,
        probability=0.4,
        tier="high",
        distance_from_start=ref.distance_from_sol,
        jumps=1,
    )


def make_card(
    root: tk.Tk,
    picks: list[PlanetPick],
    *,
    selected: PlanetPick | None = None,
    include_optional: bool = False,
    on_close: object = None,
) -> BodyCardWindow:
    window = BodyCardWindow(
        root,
        theme=DARK,
        pack=load_rule_pack(),
        picks=picks,
        selected=selected,
        include_optional=include_optional,
        on_close=on_close,  # type: ignore[arg-type]
    )
    root.update_idletasks()
    return window


def test_the_card_opens_on_the_selected_planet(root: tk.Tk) -> None:
    first = pick(1, body(id64=11, name="A 1"))
    second = pick(2, body(id64=12, name="A 2"), system="Pueloe FF-A e84")
    window = make_card(root, [first, second], selected=second)
    try:
        assert window.current_pick is second
        assert window.pick_box.current() == 1
        assert window.name_var.get() == "A 2"
        assert "Pueloe FF-A e84" in window.subtitle_var.get()
        assert "#2" in window.subtitle_var.get()
    finally:
        window.destroy()


def test_the_card_is_partly_see_through(root: tk.Tk) -> None:
    window = make_card(root, [pick(1, body())])
    try:
        assert float(window.attributes("-alpha")) == pytest.approx(0.95)
    finally:
        window.destroy()


def test_the_picker_moves_the_explanation(root: tk.Tk) -> None:
    first = pick(1, body(id64=11, name="A 1"))
    second = pick(2, body(id64=12, name="A 2"))
    window = make_card(root, [first, second])
    try:
        assert window.current_pick is first
        window.select(1)
        assert window.current_pick is second
        assert window.explanation is not None
        assert window.explanation.atmosphere == "Thin Ammonia"
        assert [item.rule.id for item in window.explanation.matched] == [
            "ammonia"
        ]
    finally:
        window.destroy()


def test_the_factor_table_names_the_branch_and_every_condition(
    root: tk.Tk,
) -> None:
    window = make_card(root, [pick(1, body())])
    try:
        assert window.factor_rows
        first = window.factor_rows[0].values
        assert first["branch"] == "Ammonia"
        assert first["factor"] == "Атмосфера"

        factors = [row.values["factor"] for row in window.factor_rows]
        assert "Температура" in factors
        assert "Гравитация" in factors
        assert "Давление" in factors
        assert "Вулканизм" in factors
        assert "Состав" in factors

        temperature = next(
            row
            for row in window.factor_rows
            if row.values["factor"] == "Температура"
        )
        assert temperature.values["window"] == "165 < T ≤ 176.7"
        assert temperature.values["verdict"] == "да"
        assert window.matched_var.get().startswith("Подходит:")
        assert "Ammonia" in window.matched_var.get()
    finally:
        window.destroy()


def test_an_atmosphere_outside_the_pack_says_so(root: tk.Tk) -> None:
    oxygen = body(
        atmosphere="Thin Oxygen",
        temperature=300.0,
        gravity=0.3,
        pressure=0.03,
    )
    window = make_card(root, [pick(1, oxygen)])
    try:
        assert window.explanation is not None
        assert not window.explanation.branches
        assert window.factor_rows == []
        assert window.matched_var.get() == "Совпавших веток нет."
        assert "нет ветки" in window.unverified_var.get()
    finally:
        window.destroy()


def test_a_rejected_branch_still_shows_which_condition_failed(
    root: tk.Tk,
) -> None:
    hot = body(
        atmosphere="Thin Carbon dioxide",
        temperature=500.0,
        gravity=0.2,
        pressure=0.03,
    )
    window = make_card(root, [pick(1, hot)])
    try:
        assert window.explanation is not None
        assert not window.explanation.matched
        assert window.explanation.rejected

        temperature = next(
            row
            for row in window.factor_rows
            if row.values["factor"] == "Температура"
        )
        assert temperature.values["verdict"].startswith("нет —")
        assert temperature.highlight is True

        assert window.matched_var.get() == "Совпавших веток нет."
        assert window.rejected_var.get().startswith("Не прошли:")
        assert "температура" in window.rejected_var.get()
    finally:
        window.destroy()


def test_missing_data_is_called_unchecked_not_a_pass(root: tk.Tk) -> None:
    window = make_card(root, [pick(1, body(temperature=None))])
    try:
        assert window.explanation is not None
        assert window.explanation.possible
        assert window.matched_var.get().startswith("Мало данных:")
        assert "температура" in window.matched_var.get()

        temperature = next(
            row
            for row in window.factor_rows
            if row.values["factor"] == "Температура"
        )
        assert temperature.values["actual"] == "—"
        assert temperature.values["verdict"] == "не проверено"
    finally:
        window.destroy()


def test_the_optional_branch_appears_only_when_asked_for(root: tk.Tk) -> None:
    oxygen = body(
        atmosphere="Thin Oxygen",
        temperature=300.0,
        gravity=0.3,
        pressure=0.03,
    )
    hidden = make_card(root, [pick(1, oxygen)])
    shown = make_card(root, [pick(1, oxygen)], include_optional=True)
    try:
        assert not hidden.factor_rows
        assert shown.explanation is not None
        assert [item.rule.id for item in shown.explanation.matched] == [
            "oxygen"
        ]
        assert shown.factor_rows[0].values["branch"] == "Oxygen"
    finally:
        hidden.destroy()
        shown.destroy()


def test_the_close_button_tells_the_route_tab_and_destroys_the_window(
    root: tk.Tk,
) -> None:
    closed: list[bool] = []
    window = make_card(root, [pick(1, body())], on_close=lambda: closed.append(True))
    window._close()

    assert closed == [True]
    assert window.winfo_exists() == 0

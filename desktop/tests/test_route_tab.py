"""The systems table is rebuilt on every sort; typed counts must survive it.

These tests build the real tab with stub tables, so they check the rules the
commander actually meets: a number typed into a row must still be there after
the table is re-sorted, a bad count must be refused out loud, and clearing a
route must clear everything.
"""

from __future__ import annotations

import math
import tkinter as tk
from collections.abc import Iterator
from typing import Any

import pytest

from stratum_desktop import tabs_route
from stratum_desktop.galaxy import Body, SystemRef
from stratum_desktop.planner import (
    BodyScore,
    Hop,
    PlanetPick,
    RoutePlan,
    SystemCandidates,
)
from stratum_desktop.tabs_route import RouteTab


class FakeTable:
    """Stands in for ``ScrollTable``; keeps the rendered rows for inspection."""

    def __init__(self, master: Any, columns: Any, height: int = 200, theme: Any = None) -> None:
        self.columns = columns
        self.rows: list[Any] = []
        self.focused = False
        self.master = master

    def grid(self, *args: Any, **kwargs: Any) -> None:
        return None

    def render(self, rows: Any) -> None:
        self.rows = list(rows)

    def focus_first_entry(self) -> None:
        self.focused = True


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


@pytest.fixture()
def tab(root: tk.Tk, monkeypatch: pytest.MonkeyPatch) -> RouteTab:
    monkeypatch.setattr(tabs_route, "ScrollTable", FakeTable)
    return RouteTab(
        root,
        on_calculate=lambda: None,
        on_cancel=lambda: None,
        on_learn=lambda: None,
        on_export=lambda: None,
        on_copy_planets=lambda: None,
    )


def system(system_id: int, name: str, distance: float = 0.0) -> SystemRef:
    return SystemRef(
        id64=system_id, name=name, x=distance, y=0.0, z=0.0
    )


def body(body_id: int, system_id: int, name: str = "Body") -> Body:
    return Body(
        id64=body_id,
        system_id64=system_id,
        name=name,
        atmosphere="Thin Carbon dioxide",
        gravity=0.2,
        temperature=181.0,
        pressure=0.03,
    )


def candidates(
    ref: SystemRef, *, hits: int = 1, probability: float = 0.4, jumps: int = 1
) -> SystemCandidates:
    scored = [
        BodyScore(
            body=body(ref.id64 * 10 + index, ref.id64, f"{ref.name} {index + 1}"),
            probability=probability,
            tier="high",
        )
        for index in range(hits)
    ]
    return SystemCandidates(
        system=ref,
        bodies=scored,
        distance_from_start=ref.distance_from_sol,
        jumps=jumps,
    )


def pick(
    rank: int, ref: SystemRef, scored: BodyScore, probability: float = 0.4
) -> PlanetPick:
    return PlanetPick(
        rank=rank,
        system=ref,
        body=scored.body,
        probability=probability,
        tier=scored.tier,
        distance_from_start=ref.distance_from_sol,
        jumps=1,
    )


def plan_of(*systems: SystemRef) -> RoutePlan:
    return RoutePlan(
        start=systems[0],
        end=systems[-1],
        hops=[],
        systems=list(systems),
        total_ly=0.0,
    )


def plan_with_hops(*systems: SystemRef) -> RoutePlan:
    """A plan with a real hop chain, so the progress card has legs to count."""
    hops = [Hop(system=systems[0], leg_ly=0.0)]
    for previous, current in zip(systems, systems[1:]):
        hops.append(
            Hop(
                system=current,
                leg_ly=math.dist(previous.position, current.position),
            )
        )
    return RoutePlan(
        start=systems[0],
        end=systems[-1],
        hops=hops,
        systems=list(systems),
        total_ly=math.dist(systems[0].position, systems[-1].position),
    )


def rows_by_system(tab: RouteTab) -> dict[str, Any]:
    table = tab.systems_table
    assert isinstance(table, FakeTable)
    return {row.values["system"]: row for row in table.rows}


# --------------------------------------------------------------------------- #
# 1.1 -- typed counts survive a re-sort
# --------------------------------------------------------------------------- #


def test_a_typed_count_survives_re_sorting(tab: RouteTab) -> None:
    first = system(1, "Alpha", 10.0)
    second = system(2, "Beta", 20.0)
    tab.show_results(
        plan_of(first, second),
        [candidates(first, hits=2), candidates(second, hits=1)],
        [],
    )

    listed = tab._listed_results()
    variables = tab._render_variables
    assert len(variables) == len(listed) == 2
    typed = {"Alpha": "2", "Beta": "1"}
    for system_row, item in zip(listed, variables, strict=True):
        item["found"].set(typed[system_row.system.name])

    tab.sort_var.set("Сначала много планет")
    tab._render_systems()

    assert {found.system.name: count for found, count in tab.entries()} == {
        "Alpha": 2,
        "Beta": 1,
    }


def test_a_count_typed_then_cleared_is_forgotten(tab: RouteTab) -> None:
    alpha = system(1, "Alpha", 10.0)
    tab.show_results(plan_of(alpha), [candidates(alpha)], [])

    tab._render_variables[0]["found"].set("1")
    tab._render_variables[0]["found"].set("")

    assert tab.entries() == []


# --------------------------------------------------------------------------- #
# 1.4 / 1.5 -- bad counts are errors, not silent clamps
# --------------------------------------------------------------------------- #


def test_a_negative_count_is_refused(tab: RouteTab) -> None:
    alpha = system(1, "Alpha", 10.0)
    tab.show_results(plan_of(alpha), [candidates(alpha)], [])

    tab._render_variables[0]["found"].set("-1")

    with pytest.raises(ValueError, match="отрицательным"):
        tab.entries()


def test_a_count_above_the_candidate_list_is_refused(tab: RouteTab) -> None:
    alpha = system(1, "Alpha", 10.0)
    tab.show_results(plan_of(alpha), [candidates(alpha, hits=2)], [])

    tab._render_variables[0]["found"].set("3")

    with pytest.raises(ValueError, match="больше"):
        tab.entries()


def test_a_non_integer_count_is_refused(tab: RouteTab) -> None:
    alpha = system(1, "Alpha", 10.0)
    tab.show_results(plan_of(alpha), [candidates(alpha)], [])

    tab._render_variables[0]["found"].set("два")

    with pytest.raises(ValueError, match="не целое"):
        tab.entries()


def test_zero_is_a_valid_count(tab: RouteTab) -> None:
    alpha = system(1, "Alpha", 10.0)
    tab.show_results(plan_of(alpha), [candidates(alpha)], [])

    tab._render_variables[0]["found"].set("0")

    assert tab.entries() == [(tab._results[0], 0)]


def test_typed_counts_can_be_carried_across_a_widget_rebuild(tab: RouteTab) -> None:
    # A theme switch destroys every widget, so the tab must be able to hand its
    # typed numbers to the replacement instead of dropping them.
    alpha = system(1, "Alpha", 10.0)
    tab.show_results(plan_of(alpha), [candidates(alpha, hits=2)], [])
    tab._render_variables[0]["found"].set("2")

    saved = tab.found_texts()
    tab.clear_results()
    tab.restore_found_texts(saved)
    tab.show_results(plan_of(alpha), [candidates(alpha, hits=2)], [])

    assert tab.entries() == [(tab._results[0], 2)]


# --------------------------------------------------------------------------- #
# Route progress card
# --------------------------------------------------------------------------- #


def test_the_progress_card_starts_at_zero_after_a_calculation(tab: RouteTab) -> None:
    alpha = system(1, "Alpha", 0.0)
    beta = system(2, "Beta", 10.0)
    gamma = system(3, "Gamma", 30.0)

    tab.show_results(
        plan_with_hops(alpha, beta, gamma),
        [candidates(alpha), candidates(beta), candidates(gamma)],
        [],
    )

    assert tab.progress_card.value_text == "0%"
    assert tab.progress_card.fraction == 0.0
    assert str(tab._progress_box["state"]) == "readonly"
    assert tab._progress_box.current() == 0
    assert tab.progress_card.detail_text == "Alpha → Gamma · пройдено 0 из 2 участков"


def test_choosing_a_hop_moves_the_card(tab: RouteTab) -> None:
    alpha = system(1, "Alpha", 0.0)
    beta = system(2, "Beta", 10.0)
    gamma = system(3, "Gamma", 30.0)
    tab.show_results(plan_with_hops(alpha, beta, gamma), [candidates(alpha)], [])

    tab._progress_box.current(1)
    tab._on_progress_pick()

    assert tab.progress_card.value_text == "33%"
    assert tab.progress_card.fraction == pytest.approx(1 / 3)


def test_the_next_button_walks_the_route_to_its_end(tab: RouteTab) -> None:
    alpha = system(1, "Alpha", 0.0)
    beta = system(2, "Beta", 10.0)
    gamma = system(3, "Gamma", 30.0)
    tab.show_results(plan_with_hops(alpha, beta, gamma), [candidates(alpha)], [])

    tab._on_progress_next()
    assert tab.progress_card.value_text == "33%"

    tab._on_progress_next()
    assert tab.progress_card.value_text == "100%"
    assert tab.progress_card.fraction == pytest.approx(1.0)
    assert str(tab._next_button["state"]) == "disabled"

    tab._on_progress_next()  # already at the destination: no overshoot
    assert tab.progress_card.value_text == "100%"


def test_the_progress_card_names_the_distance_left(tab: RouteTab) -> None:
    alpha = system(1, "Alpha", 0.0)
    beta = system(2, "Beta", 10.0)
    gamma = system(3, "Gamma", 30.0)
    tab.show_results(plan_with_hops(alpha, beta, gamma), [candidates(alpha)], [])

    tab._progress_box.current(1)
    tab._on_progress_pick()

    assert tab.progress_card.stats_text == "10 св. лет позади · 20 св. лет впереди"


def test_a_single_system_route_has_nothing_to_track(tab: RouteTab) -> None:
    alpha = system(1, "Alpha", 0.0)

    tab.show_results(plan_with_hops(alpha), [candidates(alpha)], [])

    assert tab.progress_card.value_text == "—"
    assert str(tab._progress_box["state"]) == "disabled"
    assert str(tab._next_button["state"]) == "disabled"


def test_clearing_the_route_clears_the_progress_card(tab: RouteTab) -> None:
    alpha = system(1, "Alpha", 0.0)
    beta = system(2, "Beta", 10.0)
    tab.show_results(plan_with_hops(alpha, beta), [candidates(alpha)], [])
    tab._on_progress_next()
    assert tab.progress_card.value_text == "100%"

    tab.clear_results("Расчёт отменён")

    assert tab.progress_card.value_text == "—"
    assert tab.progress_card.fraction == 0.0
    assert str(tab._progress_box["state"]) == "disabled"
    assert tab._progress_box.current() == -1


def test_a_rescore_keeps_the_progress_where_it_was(tab: RouteTab) -> None:
    alpha = system(1, "Alpha", 0.0)
    beta = system(2, "Beta", 10.0)
    gamma = system(3, "Gamma", 30.0)
    tab.show_results(plan_with_hops(alpha, beta, gamma), [candidates(alpha)], [])
    tab._on_progress_next()

    tab.rescore([candidates(alpha)], [])

    assert tab.progress_card.value_text == "33%"


# --------------------------------------------------------------------------- #
# 1.2 -- the system row shows its best rank, not the last one
# --------------------------------------------------------------------------- #


def test_a_system_with_two_top_ten_bodies_shows_the_best_rank(tab: RouteTab) -> None:
    alpha = system(1, "Alpha", 10.0)
    scored = candidates(alpha, hits=2)
    picks = [
        pick(2, alpha, scored.bodies[0], 0.5),
        pick(7, alpha, scored.bodies[1], 0.3),
    ]

    tab.show_results(plan_of(alpha), [scored], picks)

    row = rows_by_system(tab)["Alpha"]
    assert row.values["top"] == "#2"
    assert row.highlight is True


def test_a_system_outside_the_top_ten_is_not_highlighted(tab: RouteTab) -> None:
    alpha = system(1, "Alpha", 10.0)
    beta = system(2, "Beta", 20.0)
    scored_alpha = candidates(alpha, hits=1, probability=0.2)
    scored_beta = candidates(beta, hits=1, probability=0.9)

    tab.show_results(
        plan_of(alpha, beta), [scored_alpha, scored_beta], [pick(1, beta, scored_beta.bodies[0], 0.9)]
    )

    rows = rows_by_system(tab)
    assert rows["Alpha"].values["top"] == ""
    assert rows["Alpha"].highlight is False
    assert rows["Beta"].values["top"] == "#1"


# --------------------------------------------------------------------------- #
# 2.8 -- a failed or cancelled run leaves no stale table
# --------------------------------------------------------------------------- #


def test_clear_results_empties_both_tables_and_the_summary(tab: RouteTab) -> None:
    alpha = system(1, "Alpha", 10.0)
    tab.show_results(plan_of(alpha), [candidates(alpha)], [pick(1, alpha, candidates(alpha).bodies[0])])

    tab.clear_results("Расчёт отменён")

    assert tab._results == []
    assert tab._picks == []
    assert tab.summary_var.get() == ""
    assert isinstance(tab.systems_table, FakeTable)
    assert tab.systems_table.rows == []
    assert isinstance(tab.planets_table, FakeTable)
    assert tab.planets_table.rows == []
    assert tab.status_var.get() == "Расчёт отменён"
    assert str(tab._learn_button["state"]) == "disabled"


def test_learning_is_offered_only_when_there_are_results(tab: RouteTab) -> None:
    alpha = system(1, "Alpha", 10.0)
    assert str(tab._learn_button["state"]) == "disabled"

    tab.show_results(plan_of(alpha), [candidates(alpha)], [])

    assert str(tab._learn_button["state"]) == "normal"


# --------------------------------------------------------------------------- #
# Inputs
# --------------------------------------------------------------------------- #


def test_jump_range_accepts_a_comma_decimal(tab: RouteTab) -> None:
    tab.jump_var.set("31,5")
    assert tab.jump_range() == pytest.approx(31.5)


def test_jump_range_rejects_text(tab: RouteTab) -> None:
    tab.jump_var.set("далеко")
    with pytest.raises(ValueError):
        tab.jump_range()

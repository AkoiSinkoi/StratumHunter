"""The systems table is rebuilt on every sort; typed counts must survive it.

These tests build the real tab with stub tables, so they check the rules the
commander actually meets: a number typed into a row must still be there after
the table is re-sorted, a bad count must be refused out loud, and clearing a
route must clear everything.
"""

from __future__ import annotations

import math
import time
import tkinter as tk
from collections.abc import Iterator
from dataclasses import replace
from typing import Any

import pytest

from stratum_desktop import tabs_route
from stratum_desktop.active import ActiveBody, VerificationStop
from stratum_desktop.arrival import ArrivalSummary
from stratum_desktop.arrival_advice import (
    ADVICE_STRATUM_LIKELY,
    CONFIDENCE_LOW,
    FssAdvice,
)
from stratum_desktop.galaxy import Body, SystemRef
from stratum_desktop.planner import (
    BodyScore,
    Hop,
    PlanetPick,
    RoutePlan,
    SystemCandidates,
)
from stratum_desktop.rules import load_rule_pack
from stratum_desktop.tabs_route import RouteTab


class FakeTable:
    """Stands in for ``ScrollTable``; keeps the rendered rows for inspection."""

    def __init__(
        self,
        master: Any,
        columns: Any,
        height: int = 200,
        theme: Any = None,
        on_activate: Any = None,
    ) -> None:
        self.columns = columns
        self.height = height
        self.rows: list[Any] = []
        self.focused = False
        self.master = master
        self.on_activate = on_activate

    def activate(self, index: int) -> None:
        """Stand in for the double click ``ScrollTable`` reports."""
        if self.on_activate is not None:
            self.on_activate(index)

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


def test_the_results_table_is_half_of_its_former_height(tab: RouteTab) -> None:
    # 640 px made the card dominate the page; the commander asked for half.
    assert tab.systems_table.height == 320
    assert tab.planets_table.height == 320


def test_the_current_route_row_is_split_into_two_equal_columns(tab: RouteTab) -> None:
    assert tab.progress_row.grid_columnconfigure(0)["weight"] == 1
    assert tab.progress_row.grid_columnconfigure(1)["weight"] == 1
    assert (
        tab.progress_row.grid_columnconfigure(0)["uniform"]
        == tab.progress_row.grid_columnconfigure(1)["uniform"]
    )
    assert int(tab.progress_card.grid_info()["column"]) == 0
    assert int(tab.seed_card.grid_info()["column"]) == 1


def test_the_seed_card_renders_the_route_accuracy_envelopes(tab: RouteTab) -> None:
    assert "204" in tab.seed_card.summary_var.get()
    assert [row[0] for row in tab.seed_card.envelope_rows] == [
        "Thin Ammonia",
        "Thin Carbon dioxide",
        "Thin Sulphur dioxide",
    ]
    assert tab.seed_card.envelope_rows[0] == (
        "Thin Ammonia",
        "54",
        "165.0–175.2",
        "0.16–0.36",
        "0.001–0.008",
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


def test_a_float_written_count_is_read_as_an_integer(tab: RouteTab) -> None:
    # Counts can survive a trip through JSON as floats, so "3.0" must mean 3
    # instead of an int("3.0") crash.
    alpha = system(1, "Alpha", 10.0)
    tab.show_results(plan_of(alpha), [candidates(alpha, hits=3)], [])

    tab._render_variables[0]["found"].set("3.0")

    assert tab.entries() == [(tab._results[0], 3)]


def test_a_comma_decimal_count_is_read_as_an_integer(tab: RouteTab) -> None:
    alpha = system(1, "Alpha", 10.0)
    tab.show_results(plan_of(alpha), [candidates(alpha, hits=3)], [])

    tab._render_variables[0]["found"].set("3,0")

    assert tab.entries() == [(tab._results[0], 3)]


def test_a_fractional_count_is_still_refused(tab: RouteTab) -> None:
    alpha = system(1, "Alpha", 10.0)
    tab.show_results(plan_of(alpha), [candidates(alpha, hits=3)], [])

    tab._render_variables[0]["found"].set("3,5")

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


# --------------------------------------------------------------------------- #
# Clipboard: the next system is ready for Ctrl+V in the game
# --------------------------------------------------------------------------- #


def make_tab(
    root: tk.Tk, monkeypatch: pytest.MonkeyPatch, seen: list[tuple[str, float | None]]
) -> RouteTab:
    monkeypatch.setattr(tabs_route, "ScrollTable", FakeTable)
    return RouteTab(
        root,
        on_calculate=lambda: None,
        on_cancel=lambda: None,
        on_learn=lambda: None,
        on_export=lambda: None,
        on_copy_planets=lambda: None,
        on_progress_changed=lambda name, leg: seen.append((name, leg)),
    )


def test_the_next_waypoint_is_put_on_the_clipboard(
    root: tk.Tk, monkeypatch: pytest.MonkeyPatch
) -> None:
    seen: list[tuple[str, float | None]] = []
    tab = make_tab(root, monkeypatch, seen)
    alpha = system(1, "Alpha", 0.0)
    beta = system(2, "Beta", 10.0)
    gamma = system(3, "Gamma", 30.0)

    tab.show_results(plan_with_hops(alpha, beta, gamma), [candidates(alpha)], [])
    root.update()

    assert tab.last_copied == "Beta"
    assert root.clipboard_get() == "Beta"
    assert "В буфере: Beta" in tab.copy_hint_var.get()
    assert seen[-1] == ("Beta", 10.0)

    tab._on_progress_next()
    root.update()

    assert tab.last_copied == "Gamma"
    assert root.clipboard_get() == "Gamma"
    assert seen[-1] == ("Gamma", 20.0)


def test_at_the_destination_nothing_new_is_copied(
    root: tk.Tk, monkeypatch: pytest.MonkeyPatch
) -> None:
    seen: list[tuple[str, float | None]] = []
    tab = make_tab(root, monkeypatch, seen)
    alpha = system(1, "Alpha", 0.0)
    beta = system(2, "Beta", 10.0)
    tab.show_results(plan_with_hops(alpha, beta), [candidates(alpha)], [])
    root.update()

    tab._on_progress_next()
    root.update()

    assert tab.copy_hint_var.get().startswith("Маршрут пройден")
    assert seen[-1] == ("", None)
    assert root.clipboard_get() == "Beta"  # the last real target is left alone


def test_a_single_system_route_does_not_touch_the_clipboard(
    root: tk.Tk, monkeypatch: pytest.MonkeyPatch
) -> None:
    seen: list[tuple[str, float | None]] = []
    tab = make_tab(root, monkeypatch, seen)
    alpha = system(1, "Alpha", 0.0)

    tab.show_results(plan_with_hops(alpha), [candidates(alpha)], [])

    assert tab.copy_hint_var.get() == ""
    assert seen[-1] == ("", None)


def test_clearing_the_route_clears_the_hint(
    root: tk.Tk, monkeypatch: pytest.MonkeyPatch
) -> None:
    seen: list[tuple[str, float | None]] = []
    tab = make_tab(root, monkeypatch, seen)
    alpha = system(1, "Alpha", 0.0)
    beta = system(2, "Beta", 10.0)
    tab.show_results(plan_with_hops(alpha, beta), [candidates(alpha)], [])

    tab.clear_results("Расчёт отменён")

    assert tab.copy_hint_var.get() == ""
    assert seen[-1] == ("", None)


# --------------------------------------------------------------------------- #
# Journal-driven progress and confirmed counts
# --------------------------------------------------------------------------- #


def test_journal_system_advances_the_marker(tab: RouteTab) -> None:
    alpha = system(1, "Alpha", 10.0)
    beta = system(2, "Beta", 20.0)
    gamma = system(3, "Gamma", 30.0)
    tab.show_results(
        plan_with_hops(alpha, beta, gamma),
        [candidates(alpha), candidates(beta), candidates(gamma)],
        [],
    )

    assert tab.current_leg() == 0
    assert tab.follow_system("Beta", beta.id64) == 1
    assert tab.current_leg() == 1
    assert tab.current_system_name() == "Beta"
    assert tab.last_copied == "Gamma"


def test_journal_never_drags_the_marker_backwards(tab: RouteTab) -> None:
    alpha = system(1, "Alpha", 10.0)
    beta = system(2, "Beta", 20.0)
    gamma = system(3, "Gamma", 30.0)
    tab.show_results(
        plan_with_hops(alpha, beta, gamma),
        [candidates(alpha), candidates(beta), candidates(gamma)],
        [],
    )
    tab.follow_system("Gamma", gamma.id64)

    assert tab.follow_system("Alpha", alpha.id64) == 0
    assert tab.current_leg() == 2


def test_a_system_outside_the_route_leaves_the_marker(tab: RouteTab) -> None:
    alpha = system(1, "Alpha", 10.0)
    beta = system(2, "Beta", 20.0)
    tab.show_results(plan_with_hops(alpha, beta), [candidates(alpha)], [])

    assert tab.follow_system("Elsewhere", 999) is None
    assert tab.current_leg() == 0


def test_a_confirmed_count_is_prefilled_and_read_only(tab: RouteTab) -> None:
    alpha = system(1, "Alpha", 10.0)
    tab.show_results(plan_of(alpha), [candidates(alpha, hits=1)], [])

    tab.set_confirmations({alpha.id64: (2, ("Alpha 1",))})

    row = rows_by_system(tab)["Alpha"]
    assert row.variables["found"].get() == "2"
    assert row.readonly == {"found"}
    # The confirmed count may exceed the route's candidate list; it is a fact,
    # not a typo, so it must not hit the manual upper bound.
    assert [(item.system.name, count) for item, count in tab.entries()] == [
        ("Alpha", 2)
    ]


def test_a_manual_count_stays_editable_when_a_confirmation_arrives(
    tab: RouteTab,
) -> None:
    alpha = system(1, "Alpha", 10.0)
    tab.show_results(plan_of(alpha), [candidates(alpha, hits=2)], [])
    tab._render_variables[0]["found"].set("1")

    tab.set_confirmations({alpha.id64: (2, ("Alpha 1", "Alpha 2"))})

    row = rows_by_system(tab)["Alpha"]
    assert row.variables["found"].get() == "1"
    assert row.readonly == set()


def test_journal_status_has_its_own_line(tab: RouteTab) -> None:
    tab.set_status("Готово")
    tab.set_journal_status("Журнал: Alpha · подтверждено 2")

    assert tab.status_var.get() == "Готово"
    assert tab.journal_var.get() == "Журнал: Alpha · подтверждено 2"


def test_clearing_entries_restores_confirmed_counts(tab: RouteTab) -> None:
    alpha = system(1, "Alpha", 10.0)
    tab.show_results(plan_of(alpha), [candidates(alpha, hits=1)], [])
    tab.set_confirmations({alpha.id64: (2, ("Alpha 1",))})
    tab._found_text[alpha.id64] = "1"
    tab.clear_entries()

    row = rows_by_system(tab)["Alpha"]
    assert row.variables["found"].get() == "2"
    assert row.readonly == {"found"}


# --------------------------------------------------------------------------- #
# Prefix completions come from the owner, off the UI thread
# --------------------------------------------------------------------------- #


def test_a_prefix_reaches_the_suggestion_source(
    root: tk.Tk, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(tabs_route, "ScrollTable", FakeTable)
    seen: list[str] = []

    def suggest(prefix: str) -> list[str]:
        seen.append(prefix)
        return ["Alpha", "Alphabet"]

    tab = RouteTab(
        root,
        on_calculate=lambda: None,
        on_cancel=lambda: None,
        on_learn=lambda: None,
        on_export=lambda: None,
        on_copy_planets=lambda: None,
        on_suggest=suggest,
    )
    try:
        tab.start_entry.insert(0, "Al")
        tab.start_entry._ask_now()

        end = time.monotonic() + 2.0
        while time.monotonic() < end and not tab.start_entry.names:
            root.update()
            time.sleep(0.01)

        assert seen == ["Al"]
        assert tab.start_entry.names == ("Alpha", "Alphabet")
    finally:
        tab.destroy()



# --------------------------------------------------------------------------- #
# Calculation status and the ten-system table
# --------------------------------------------------------------------------- #


def test_the_calculation_status_sits_next_to_the_button(tab: RouteTab) -> None:
    # The footer of the results card is below the fold on a 1080p screen, so the
    # status has to live in the route card, not there.
    tab.set_busy(True)
    tab.set_progress(0.5, "Сбор систем у Sol")

    assert tab.progress_line.grid_info() != {}
    assert tab.progress_line.caption_text == "Сбор систем у Sol"
    assert tab.progress_line.fraction == pytest.approx(0.5)

    tab.set_progress_elapsed(12.0)
    assert tab.progress_line.caption_text == "Сбор систем у Sol · 12 с"

    tab.set_busy(False)
    assert tab.progress_line.grid_info() == {}


def test_waiting_for_the_plotter_shows_a_moving_bar(tab: RouteTab) -> None:
    tab.set_busy(True)
    tab.set_progress(None, "Spansh строит маршрут")

    assert tab.progress_line.fraction is None
    assert tab.status_var.get() == "Spansh строит маршрут"
    tab.set_busy(False)


def test_the_table_shows_only_the_ten_best_systems(tab: RouteTab) -> None:
    systems = [system(index, f"S{index}", float(index)) for index in range(1, 16)]
    tab.show_results(
        plan_of(*systems),
        [
            candidates(item, probability=0.9 - index / 100)
            for index, item in enumerate(systems)
        ],
        [],
    )

    assert len(tab.systems_table.rows) == 10
    # The other five stay in memory: learning and export need the whole route.
    assert len(tab._results) == 15
    assert "в таблице 10" in tab.summary_var.get()


# --------------------------------------------------------------------------- #
# The body card and the double click that opens it
# --------------------------------------------------------------------------- #


class FakeCard:
    """Records how the route tab asked for a card."""

    instances: list[FakeCard] = []

    def __init__(self, master: Any, **kwargs: Any) -> None:
        self.master = master
        self.kwargs = kwargs
        self.selected = kwargs.get("selected")
        self.exists = True
        self.lifted = 0
        FakeCard.instances.append(self)

    def winfo_exists(self) -> int:
        return 1 if self.exists else 0

    def select_pick(self, item: PlanetPick) -> None:
        self.selected = item

    def lift(self) -> None:
        self.lifted += 1

    def focus_set(self) -> None:
        return None

    def destroy(self) -> None:
        self.exists = False


def top_ten(tab: RouteTab, alpha: SystemRef) -> list[PlanetPick]:
    scored = candidates(alpha, hits=2)
    picks = [
        pick(1, alpha, scored.bodies[0], 0.5),
        pick(2, alpha, scored.bodies[1], 0.3),
    ]
    tab.show_results(plan_of(alpha), [scored], picks)
    return picks


def test_the_body_button_follows_the_top_ten(tab: RouteTab) -> None:
    assert str(tab._body_button["state"]) == "disabled"

    top_ten(tab, system(1, "Alpha", 10.0))
    assert str(tab._body_button["state"]) == "normal"

    tab.clear_results()
    assert str(tab._body_button["state"]) == "disabled"


def test_a_double_click_opens_the_card_for_that_planet(
    tab: RouteTab, monkeypatch: pytest.MonkeyPatch
) -> None:
    picks = top_ten(tab, system(1, "Alpha", 10.0))
    opened: list[PlanetPick] = []
    monkeypatch.setattr(tab, "open_body_card", opened.append)

    assert isinstance(tab.planets_table, FakeTable)
    tab.planets_table.activate(1)

    assert opened == [picks[1]]


def test_a_double_click_on_an_empty_row_does_nothing(
    tab: RouteTab, monkeypatch: pytest.MonkeyPatch
) -> None:
    top_ten(tab, system(1, "Alpha", 10.0))
    opened: list[PlanetPick] = []
    monkeypatch.setattr(tab, "open_body_card", opened.append)

    assert isinstance(tab.planets_table, FakeTable)
    tab.planets_table.activate(9)

    assert opened == []


def test_the_card_says_why_it_cannot_open_without_rules(tab: RouteTab) -> None:
    top_ten(tab, system(1, "Alpha", 10.0))

    assert tab.open_body_card() is None
    assert "недоступна" in tab.status_var.get()


def test_the_card_is_opened_once_and_then_reused(
    tab: RouteTab, monkeypatch: pytest.MonkeyPatch
) -> None:
    FakeCard.instances.clear()
    monkeypatch.setattr(tabs_route, "BodyCardWindow", FakeCard)
    tab._rule_pack = load_rule_pack()
    picks = top_ten(tab, system(1, "Alpha", 10.0))

    window = tab.open_body_card(picks[0])

    assert window is FakeCard.instances[0]
    assert window.selected is picks[0]
    assert window.kwargs["pack"] is tab._rule_pack
    assert window.kwargs["picks"] == picks
    assert window.kwargs["on_close"] == tab._forget_body_window
    assert window.lifted == 1

    again = tab.open_body_card(picks[1])

    assert again is window
    assert len(FakeCard.instances) == 1
    assert window.selected is picks[1]
    assert window.lifted == 2

    # The card reports its own closure; a destroyed window is replaced.
    window.kwargs["on_close"]()
    assert tab._body_window is None
    window.exists = False
    assert tab.open_body_card(picks[0]) is not window


def _arrival(**overrides: Any) -> ArrivalSummary:
    base = ArrivalSummary(
        system_id64=7,
        system_name="Test 7",
        visit_id="visit-7",
        plan_id="plan-7",
    )
    return replace(base, **overrides)


def test_the_arrival_card_can_be_shown_and_dismissed(tab: RouteTab) -> None:
    assert tab.arrival is None
    assert not tab.arrival_card.grid_info()

    tab.set_arrival(
        _arrival(
            planned=4,
            best_body="A 1",
            best_probability=0.8,
            dss=2,
            finds=3,
            positives=2,
            negatives=1,
        )
    )

    assert tab.arrival is not None
    assert tab.arrival_card.grid_info()
    assert tab.arrival_title_var.get() == "Test 7"
    detail = tab.arrival_detail_var.get()
    assert "План на прилёт: 4 тел" in detail
    assert "DSS: 2" in detail
    assert "Находки: 3" in detail

    tab._on_arrival_skip()

    assert tab.arrival is None
    assert not tab.arrival_card.grid_info()


def test_the_arrival_card_reports_a_missing_plan(tab: RouteTab) -> None:
    tab.set_arrival(_arrival(plan_missing=True, note="маршрут построен после прилёта"))

    detail = tab.arrival_detail_var.get()
    assert "Плана на прилёт не было" in detail
    assert "маршрут построен после прилёта" in detail


def test_the_arrival_card_renders_fss_advice_and_caps_it(tab: RouteTab) -> None:
    advice = tuple(
        FssAdvice(
            body_name=f"A {index}",
            signals=index,
            known=True,
            verdict=ADVICE_STRATUM_LIKELY,
            confidence=CONFIDENCE_LOW,
            reason="живой случай",
            route_candidate=True,
            atmosphere="Thin Carbon dioxide",
        )
        for index in range(7)
    )

    tab.set_arrival(_arrival(advice=advice))

    detail = tab.arrival_detail_var.get()
    assert "FSS:" in detail
    for item in advice[:6]:
        assert item.text in detail
    assert advice[6].text not in detail
    assert "ещё 1" in detail

    tab.set_arrival(_arrival(advice=advice[:6]))

    detail = tab.arrival_detail_var.get()
    assert "ещё" not in detail


def test_the_arrival_card_has_no_fss_line_without_advice(tab: RouteTab) -> None:
    tab.set_arrival(_arrival())

    assert "FSS:" not in tab.arrival_detail_var.get()


def test_reviewing_an_arrival_calls_the_callback_without_a_modal(
    root: tk.Tk,
) -> None:
    seen: list[ArrivalSummary] = []
    tab = RouteTab(
        root,
        on_calculate=lambda: None,
        on_cancel=lambda: None,
        on_learn=lambda: None,
        on_export=lambda: None,
        on_copy_planets=lambda: None,
        on_review_arrival=seen.append,
    )
    try:
        summary = _arrival()
        tab.set_arrival(summary)

        tab._on_arrival_review()

        assert seen == [summary]
        assert tab.arrival is summary
    finally:
        tab.destroy()


def _verification_stop() -> VerificationStop:
    body = Body(
        id64=777,
        system_id64=42,
        name="A 7",
        atmosphere="Thin Carbon dioxide",
        gravity=0.52,
        temperature=220.0,
        pressure=0.09,
    )
    active = ActiveBody(
        body=body,
        probability=0.52,
        prior=0.52,
        entropy=1.0,
        divergence=0.0,
        score=0.75,
        reasons=("вероятность у порога",),
    )
    return VerificationStop(
        system=system(42, "Spare 42", 33.0),
        bodies=(active,),
        score=active.score,
        candidates=SystemCandidates(
            system=system(42, "Spare 42", 33.0),
            bodies=[],
            distance_from_start=33.0,
            jumps=2,
        ),
    )


def test_the_verification_tab_lists_the_spare_without_changing_the_route(
    tab: RouteTab,
) -> None:
    stop = _verification_stop()

    tab.set_verification(stop, training_mode=True)

    assert len(tab.verification_table.rows) == 1
    assert tab.verification_table.rows[0].values["body"] == "A 7"
    assert "Spare 42" in tab.verification_hint_var.get()
    assert "не изменён" in tab.verification_hint_var.get()
    assert tab.systems_table.rows == []


def test_the_verification_tab_is_empty_when_training_mode_is_off(
    tab: RouteTab,
) -> None:
    tab.set_verification(_verification_stop(), training_mode=False)

    assert tab.verification_table.rows == []
    assert "Режим обучения выключен" in tab.verification_hint_var.get()


def test_clearing_the_route_clears_the_verification_rows(tab: RouteTab) -> None:
    tab.set_verification(_verification_stop(), training_mode=True)
    assert tab.verification_table.rows

    tab.clear_results()

    assert tab.verification_table.rows == []
    assert "очищен" in tab.verification_hint_var.get()

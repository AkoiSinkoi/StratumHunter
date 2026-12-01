"""A plotted route is not automatically a flyable one.

The plotter returns ``must_refuel`` and ``is_scoopable`` per jump.  They do not
always agree: a neutron star is never scoopable, so a route that says "refuel
here" at one is asking for something the game will not allow, and the commander
would find out mid-flight -- the worst moment, since a neutron route is chosen
to be long.

``fuel_plan`` is the judgement about that, kept separate from the route so a
test can check it without inventing a network answer.
"""

from __future__ import annotations

import pytest

from stratum_desktop.fuel_plan import LONG_LEG_JUMPS, FuelPlan, FuelStop, analyze
from stratum_desktop.galaxy import SystemRef
from stratum_desktop.neutron import NeutronJump, NeutronRoute


def _system(name: str, *, x: float = 0.0) -> SystemRef:
    return SystemRef(id64=abs(hash(name)) % 10**12 or 1, name=name, x=x, y=0.0, z=0.0)


def _jump(
    name: str,
    *,
    scoopable: bool = False,
    neutron: bool = False,
    must_refuel: bool = False,
    must_inject: bool = False,
    fuel: float = 20.0,
    distance: float = 40.0,
) -> NeutronJump:
    return NeutronJump(
        system=_system(name),
        distance_ly=distance,
        distance_left_ly=0.0,
        fuel_in_tank=fuel,
        fuel_used=2.0,
        has_neutron=neutron,
        is_scoopable=scoopable,
        must_refuel=must_refuel,
        must_inject=must_inject,
    )


def _route(*jumps: NeutronJump) -> NeutronRoute:
    rows = tuple(jumps) or (_jump("Only"),)
    return NeutronRoute(
        start=rows[0].system,
        end=rows[-1].system,
        jumps=rows,
        total_ly=sum(row.distance_ly for row in rows),
        total_jumps=len(rows),
        neutron_count=sum(1 for row in rows if row.has_neutron),
        refuel_count=sum(1 for row in rows if row.must_refuel),
    )


# --------------------------------------------------------------------------- #
# The happy cases
# --------------------------------------------------------------------------- #


def test_a_route_without_refuelling_is_safe() -> None:
    plan = analyze(_route(_jump("A"), _jump("B"), _jump("C")))

    assert plan.safe is True
    assert plan.problems == ()
    assert plan.refuel_stops == ()


def test_a_refuel_at_a_scoopable_star_is_safe() -> None:
    plan = analyze(
        _route(
            _jump("A"),
            _jump("Scoopable", scoopable=True, must_refuel=True),
            _jump("C"),
        )
    )

    assert plan.safe is True
    assert len(plan.refuel_stops) == 1
    assert plan.refuel_stops[0].name == "Scoopable"


def test_an_empty_route_produces_an_empty_plan() -> None:
    plan = analyze(None)

    assert plan.safe is True
    assert plan.stops == ()
    assert "пуст" in plan.summary()


# --------------------------------------------------------------------------- #
# The failure the module exists for
# --------------------------------------------------------------------------- #


def test_a_refuel_at_a_neutron_star_is_a_problem() -> None:
    # A neutron star cannot be scooped, so "refuel here" is impossible.
    plan = analyze(
        _route(
            _jump("Neutron A", neutron=True, must_refuel=True),
            _jump("B"),
        )
    )

    assert plan.safe is False
    assert len(plan.problems) == 1
    assert "Neutron A" in plan.problems[0]
    assert "scoopable" in plan.problems[0]


def test_the_problem_names_the_stop() -> None:
    plan = analyze(
        _route(
            _jump("Start"),
            _jump("Bad Stop", neutron=True, must_refuel=True),
        )
    )

    assert any("Bad Stop" in problem for problem in plan.problems)


def test_only_the_first_three_problems_are_listed() -> None:
    # A long route can strand at many stops; the report stays readable.
    stops = [
        _jump(f"Neutron {index}", neutron=True, must_refuel=True)
        for index in range(6)
    ]
    plan = analyze(_route(*stops))

    assert len(plan.problems) == 3


def test_stranded_stops_are_listed_separately() -> None:
    plan = analyze(
        _route(
            _jump("Good", scoopable=True, must_refuel=True),
            _jump("Bad", neutron=True, must_refuel=True),
        )
    )

    assert [stop.name for stop in plan.stranded_stops] == ["Bad"]
    assert [stop.name for stop in plan.refuel_stops] == ["Good"]


# --------------------------------------------------------------------------- #
# Warnings that are not fatal
# --------------------------------------------------------------------------- #


def test_a_long_leg_without_refuelling_warns() -> None:
    stops = [_jump(f"S{index}") for index in range(LONG_LEG_JUMPS + 2)]
    plan = analyze(_route(*stops))

    assert plan.safe is True
    assert any("участок" in warning for warning in plan.warnings)


def test_a_route_with_regular_refuels_does_not_warn() -> None:
    stops: list[NeutronJump] = []
    for index in range(10):
        stops.append(
            _jump(f"S{index}", scoopable=True, must_refuel=index % 2 == 0)
        )
    plan = analyze(_route(*stops))

    assert plan.warnings == ()


def test_required_injections_warn() -> None:
    # The plotter had to use an injection; the settings say it should not.
    plan = analyze(_route(_jump("A"), _jump("B", must_inject=True)))

    assert plan.safe is True
    assert any("инъекц" in warning for warning in plan.warnings)


# --------------------------------------------------------------------------- #
# The summary a card shows
# --------------------------------------------------------------------------- #


def test_the_summary_leads_with_the_problem() -> None:
    plan = analyze(_route(_jump("Bad", neutron=True, must_refuel=True)))

    assert "невозможна" in plan.summary()


def test_the_summary_counts_the_refuelling_stops() -> None:
    plan = analyze(
        _route(
            _jump("A", scoopable=True, must_refuel=True),
            _jump("B", scoopable=True, must_refuel=True),
        )
    )

    assert "2" in plan.summary()


def test_the_summary_says_when_no_refuel_is_needed() -> None:
    plan = analyze(_route(_jump("A"), _jump("B")))

    assert "не требуется" in plan.summary()


# --------------------------------------------------------------------------- #
# Details
# --------------------------------------------------------------------------- #


def test_every_jump_becomes_a_stop() -> None:
    plan = analyze(_route(_jump("A"), _jump("B"), _jump("C")))

    assert len(plan.stops) == 3
    assert [stop.index for stop in plan.stops] == [0, 1, 2]


def test_a_stop_keeps_the_fuel_figures() -> None:
    plan = analyze(_route(_jump("A", fuel=12.5)))

    assert plan.stops[0].fuel_in_tank == 12.5
    assert plan.stops[0].distance_ly == 40.0


def test_a_stop_knows_whether_it_is_a_neutron() -> None:
    plan = analyze(_route(_jump("N", neutron=True, scoopable=False)))

    assert plan.stops[0].neutron is True
    assert plan.stops[0].scoopable is False


def test_the_longest_leg_is_measured_between_usable_refuels() -> None:
    # Start, S1 and S2 all come before the first usable refuel, so the leg is
    # three jumps; T1 afterwards is a separate one-jump leg.
    plan = analyze(
        _route(
            _jump("Start"),
            _jump("S1"),
            _jump("S2"),
            _jump("Fuel", scoopable=True, must_refuel=True),
            _jump("T1"),
        )
    )

    assert plan.longest_leg == 3

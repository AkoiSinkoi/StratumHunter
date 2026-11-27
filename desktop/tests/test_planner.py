from __future__ import annotations

import math
import threading

import pytest

from stratum_desktop.galaxy import (
    SEARCH_MAX_PAGES,
    SEARCH_MAX_RESULTS,
    SEARCH_PAGE_SIZE,
    Body,
    BodyHit,
    BodySearchPage,
    GalaxyError,
    SystemRef,
)
from stratum_desktop.model import PriorScorer
from stratum_desktop.planner import (
    BodyScore,
    Hop,
    PlanCancelled,
    PlannerError,
    RoutePlan,
    SystemCandidates,
    _MAX_SEARCH_PAGES,
    _search_ring,
    collect_candidates,
    plan_route,
    route_progress,
    top_planets,
)


def system(index: int, x: float, y: float = 0.0, name: str | None = None) -> SystemRef:
    return SystemRef(id64=index, name=name or f"S{index}", x=x, y=y, z=0.0)


def candidate(
    body_id: int,
    system_id: int,
    *,
    temperature: float = 181.0,
    gravity: float = 0.2,
    pressure: float = 0.03,
    atmosphere: str = "Thin Carbon dioxide",
    arrival: float | None = 500.0,
) -> Body:
    return Body(
        id64=body_id,
        system_id64=system_id,
        name=f"Body {body_id}",
        atmosphere=atmosphere,
        gravity=gravity,
        temperature=temperature,
        pressure=pressure,
        distance_to_arrival=arrival,
    )


class FakeGalaxy:
    def __init__(
        self,
        systems: list[SystemRef],
        bodies: dict[int, list[Body]] | None = None,
        broken: set[int] | None = None,
    ) -> None:
        self._systems = list(systems)
        self._bodies = bodies or {}
        self._broken = broken or set()
        self.body_calls: list[int] = []

    def describe(self) -> str:
        return "fake"

    def close(self) -> None:
        pass

    def find_system(self, name: str) -> SystemRef | None:
        for item in self._systems:
            if item.name.casefold() == name.strip().casefold():
                return item
        return None

    def systems_within(
        self, point: tuple[float, float, float], radius_ly: float
    ) -> list[SystemRef]:
        return [
            item
            for item in self._systems
            if math.dist(point, item.position) <= radius_ly
        ]

    def bodies(self, system_id64: int) -> list[Body]:
        self.body_calls.append(system_id64)
        if system_id64 in self._broken:
            raise GalaxyError(f"{system_id64} недоступна")
        return list(self._bodies.get(system_id64, []))


def line_galaxy(step: float = 10.0, count: int = 11) -> FakeGalaxy:
    return FakeGalaxy([system(index, index * step) for index in range(count)])


# --------------------------------------------------------------------------- #
# Route walking
# --------------------------------------------------------------------------- #


def test_route_walks_towards_the_target() -> None:
    galaxy = line_galaxy()
    start = galaxy.find_system("S0")
    end = galaxy.find_system("S10")
    assert start is not None and end is not None

    plan = plan_route(galaxy, start, end, 25.0)

    assert plan.start.id64 == start.id64
    assert plan.end.id64 == end.id64
    assert plan.total_ly == pytest.approx(100.0)
    assert plan.hops[0].system.id64 == start.id64
    assert plan.hops[-1].system.id64 == end.id64
    assert plan.total_jumps >= 3
    assert all(hop.leg_ly <= 25.0 + 1e-6 for hop in plan.hops)
    assert plan.systems


def test_route_uses_no_jump_wider_than_the_ship_can_fly() -> None:
    galaxy = line_galaxy()
    start = galaxy.find_system("S0")
    end = galaxy.find_system("S10")
    assert start is not None and end is not None

    plan = plan_route(galaxy, start, end, 12.0)
    for hop in plan.hops[1:]:
        assert 0.0 < hop.leg_ly <= 12.0 + 1e-6


def test_route_between_identical_systems_is_one_stop() -> None:
    galaxy = line_galaxy()
    start = galaxy.find_system("S3")
    assert start is not None

    plan = plan_route(galaxy, start, start, 20.0)

    assert plan.total_jumps == 0
    assert plan.total_ly == 0.0
    assert [item.id64 for item in plan.systems] == [start.id64]
    assert plan.notes


def test_route_rejects_non_positive_jump_range() -> None:
    galaxy = line_galaxy()
    start = galaxy.find_system("S0")
    end = galaxy.find_system("S10")
    assert start is not None and end is not None

    with pytest.raises(PlannerError, match="больше нуля"):
        plan_route(galaxy, start, end, 0.0)


def test_route_fails_when_the_gap_is_wider_than_a_jump() -> None:
    galaxy = FakeGalaxy([system(1, 0.0), system(2, 100.0)])

    with pytest.raises(PlannerError, match="нет систем"):
        plan_route(galaxy, galaxy.find_system("S1"), galaxy.find_system("S2"), 20.0)  # type: ignore[arg-type]


def test_route_stops_when_cancelled() -> None:
    galaxy = line_galaxy()
    cancel = threading.Event()
    cancel.set()

    with pytest.raises(PlanCancelled):
        plan_route(
            galaxy,
            galaxy.find_system("S0"),  # type: ignore[arg-type]
            galaxy.find_system("S10"),  # type: ignore[arg-type]
            25.0,
            cancel=cancel,
        )


# --------------------------------------------------------------------------- #
# Corridor
# --------------------------------------------------------------------------- #


def test_corridor_excludes_systems_far_from_the_segment() -> None:
    galaxy = FakeGalaxy(
        [
            *[system(index, index * 25.0) for index in range(5)],
            system(100, 50.0, 200.0, name="Far away"),
        ]
    )
    plan = plan_route(
        galaxy,
        galaxy.find_system("S0"),  # type: ignore[arg-type]
        galaxy.find_system("S4"),  # type: ignore[arg-type]
        25.0,
        corridor=25.0,
    )
    names = {item.name for item in plan.systems}
    assert "Far away" not in names
    assert "S2" in names


def test_corridor_keeps_systems_off_the_centre_line() -> None:
    galaxy = FakeGalaxy(
        [
            *[system(index, index * 25.0) for index in range(5)],
            system(50, 50.0, 20.0, name="Lateral"),
            system(51, 50.0, 60.0, name="Too lateral"),
        ]
    )
    plan = plan_route(
        galaxy,
        galaxy.find_system("S0"),  # type: ignore[arg-type]
        galaxy.find_system("S4"),  # type: ignore[arg-type]
        25.0,
        corridor=25.0,
    )
    names = {item.name for item in plan.systems}
    assert "Lateral" in names
    assert "Too lateral" not in names


def _bent_galaxy(*extra: SystemRef) -> FakeGalaxy:
    """A route that has to go up and then right: (0,0)-(0,40)-(40,40).

    A straight chord from start to finish runs along the diagonal and is a poor
    description of what the ship flies: it is 28 ly away from the bend.
    """
    return FakeGalaxy(
        [
            system(1, 0.0, 0.0),
            system(2, 0.0, 20.0),
            system(3, 0.0, 40.0),
            system(4, 20.0, 40.0),
            system(5, 40.0, 40.0),
            *extra,
        ]
    )


def test_corridor_follows_the_polyline_not_the_chord() -> None:
    # "Near the bend" is 10 ly from the flown path but 35 ly from the chord;
    # a chord-based filter throws it away even though the ship passes it.
    near_bend = system(60, 0.0, 50.0, name="Near the bend")
    galaxy = _bent_galaxy(near_bend)

    plan = plan_route(
        galaxy,
        galaxy.find_system("S1"),  # type: ignore[arg-type]
        galaxy.find_system("S5"),  # type: ignore[arg-type]
        25.0,
        corridor=12.0,
    )

    assert [hop.system.name for hop in plan.hops] == ["S1", "S2", "S3", "S4", "S5"]
    names = {item.name for item in plan.systems}
    assert "Near the bend" in names


def test_corridor_orders_by_arc_length_along_the_polyline() -> None:
    # The route goes right, up, and back left to the target.  Every system on
    # the top stretch projects onto the same point of the start-finish chord
    # (it clamps to the finish), so only the arc length can tell the order: the
    # system nearer the bend comes before the one further left, and the finish
    # comes last.
    galaxy = FakeGalaxy(
        [
            system(1, 0.0, 0.0),
            system(2, 25.0, 0.0),
            system(3, 25.0, 25.0),
            system(4, 25.0, 50.0),
            system(6, 20.0, 50.0, name="Top near the bend"),
            system(5, 5.0, 50.0, name="Top far"),
            system(7, 0.0, 60.0),
        ]
    )

    plan = plan_route(
        galaxy,
        galaxy.find_system("S1"),  # type: ignore[arg-type]
        galaxy.find_system("S7"),  # type: ignore[arg-type]
        25.0,
        corridor=25.0,
    )

    assert [hop.system.name for hop in plan.hops][:4] == ["S1", "S2", "S3", "S4"]
    names = [item.name for item in plan.systems]
    assert "Top near the bend" in names and "Top far" in names
    assert names.index("Top near the bend") < names.index("Top far")
    assert names.index("Top far") < names.index("S7")


def test_corridor_covers_the_middle_of_a_full_length_leg() -> None:
    # Two hops exactly one corridor apart: a system beside the middle of the leg
    # is farther than a corridor from both ends, so querying only the vertices
    # would miss it even though it sits near the route.  The march prefers S2
    # because it is closer to the target than "Middle".
    middle = system(4, 20.0, 30.0, name="Middle")
    galaxy = FakeGalaxy(
        [
            system(1, 0.0),
            system(2, 40.0),
            system(3, 80.0),
            middle,
        ]
    )

    plan = plan_route(
        galaxy,
        galaxy.find_system("S1"),  # type: ignore[arg-type]
        galaxy.find_system("S3"),  # type: ignore[arg-type]
        40.0,
        corridor=40.0,
    )

    assert [hop.system.name for hop in plan.hops][:2] == ["S1", "S2"]
    names = {item.name for item in plan.systems}
    assert "Middle" in names


def test_corridor_reports_progress() -> None:
    galaxy = line_galaxy()
    events: list[tuple[int, int, str]] = []
    plan_route(
        galaxy,
        galaxy.find_system("S0"),  # type: ignore[arg-type]
        galaxy.find_system("S10"),  # type: ignore[arg-type]
        25.0,
        progress=lambda done, total, message: events.append((done, total, message)),
    )
    assert events
    assert all(total > 0 for _, total, _ in events)


# --------------------------------------------------------------------------- #
# Candidate collection
# --------------------------------------------------------------------------- #


def _plan_two_systems(first: SystemRef, second: SystemRef) -> RoutePlan:
    return RoutePlan(
        start=first,
        end=second,
        hops=[Hop(system=first, leg_ly=0.0), Hop(system=second, leg_ly=10.0)],
        systems=[first, second],
        total_ly=10.0,
    )


def test_collect_keeps_only_predicate_matches() -> None:
    first = system(1, 0.0)
    second = system(2, 10.0)
    galaxy = FakeGalaxy(
        [first, second],
        {
            1: [
                candidate(11, 1),
                candidate(12, 1, atmosphere="Thin Ammonia", temperature=230.0),
                candidate(13, 1, atmosphere="Thick Carbon dioxide"),
                candidate(14, 1, gravity=0.9),
            ]
        },
    )

    results, notes = collect_candidates(
        galaxy, _plan_two_systems(first, second), PriorScorer()
    )

    assert not notes
    assert len(results) == 1
    assert [item.body.id64 for item in results[0].bodies] == [11]


def test_collect_needs_opt_in_for_extended_atmospheres() -> None:
    first = system(1, 0.0)
    second = system(2, 10.0)
    galaxy = FakeGalaxy(
        [first, second],
        {
            1: [
                candidate(
                    11,
                    1,
                    atmosphere="Thin Oxygen",
                    temperature=300.0,
                    gravity=0.3,
                    pressure=0.03,
                )
            ]
        },
    )
    plan = _plan_two_systems(first, second)

    hidden, _ = collect_candidates(galaxy, plan, PriorScorer())
    assert hidden == []

    shown, _ = collect_candidates(
        galaxy, plan, PriorScorer(), extended_atmospheres=True
    )
    assert [item.body.id64 for item in shown[0].bodies] == [11]


def test_collect_accepts_hot_co2_and_so2() -> None:
    first = system(1, 0.0)
    second = system(2, 10.0)
    galaxy = FakeGalaxy(
        [first, second],
        {
            1: [
                candidate(
                    11,
                    1,
                    atmosphere="Thin Carbon dioxide",
                    temperature=400.0,
                    gravity=0.5,
                    pressure=0.05,
                ),
                candidate(
                    12,
                    1,
                    atmosphere="Thin Sulphur dioxide",
                    temperature=400.0,
                    gravity=0.4,
                    pressure=0.05,
                ),
                candidate(
                    13,
                    1,
                    atmosphere="Thin Ammonia",
                    temperature=230.0,
                    gravity=0.3,
                    pressure=0.03,
                ),
            ]
        },
    )

    results, _ = collect_candidates(
        galaxy, _plan_two_systems(first, second), PriorScorer()
    )

    assert {item.body.id64 for item in results[0].bodies} == {11, 12}


def test_collect_marks_the_high_tier() -> None:
    first = system(1, 0.0)
    second = system(2, 10.0)
    galaxy = FakeGalaxy([first, second], {1: [candidate(11, 1)]})

    results, _ = collect_candidates(
        galaxy, _plan_two_systems(first, second), PriorScorer()
    )

    assert results[0].bodies[0].tier == "high"


def test_collect_orders_systems_by_probability() -> None:
    first = system(1, 0.0)
    second = system(2, 10.0)
    galaxy = FakeGalaxy(
        [first, second],
        {
            1: [candidate(11, 1, temperature=238.0, gravity=0.58, pressure=0.09)],
            2: [candidate(21, 2, temperature=182.0, gravity=0.22, pressure=0.03)],
        },
    )

    results, _ = collect_candidates(
        galaxy, _plan_two_systems(first, second), PriorScorer()
    )

    assert [item.system.id64 for item in results] == [2, 1]
    assert results[0].system_probability >= results[1].system_probability


def test_collect_drops_systems_without_candidates() -> None:
    first = system(1, 0.0)
    second = system(2, 10.0)
    galaxy = FakeGalaxy([first, second], {1: [candidate(11, 1, temperature=500.0)]})

    results, _ = collect_candidates(
        galaxy, _plan_two_systems(first, second), PriorScorer()
    )

    assert results == []


def test_collect_records_unreadable_systems() -> None:
    first = system(1, 0.0)
    second = system(2, 10.0)
    galaxy = FakeGalaxy([first, second], {1: [candidate(11, 1)]}, broken={2})

    results, notes = collect_candidates(
        galaxy, _plan_two_systems(first, second), PriorScorer()
    )

    assert len(results) == 1
    assert notes and "S2" in notes[0]


def test_collect_respects_the_system_cap() -> None:
    systems = [system(index, index * 10.0) for index in range(6)]
    galaxy = FakeGalaxy(systems, {item.id64: [candidate(item.id64 * 10, item.id64)] for item in systems})
    plan = RoutePlan(
        start=systems[0],
        end=systems[-1],
        hops=[Hop(system=item, leg_ly=10.0) for item in systems],
        systems=systems,
        total_ly=50.0,
    )

    results, _ = collect_candidates(galaxy, plan, PriorScorer(), max_systems=3)

    assert len(results) == 3
    assert len(galaxy.body_calls) == 3


def test_collect_stops_when_cancelled() -> None:
    first = system(1, 0.0)
    second = system(2, 10.0)
    galaxy = FakeGalaxy([first, second], {1: [candidate(11, 1)]})
    cancel = threading.Event()
    cancel.set()

    with pytest.raises(PlanCancelled):
        collect_candidates(
            galaxy, _plan_two_systems(first, second), PriorScorer(), cancel=cancel
        )


def test_jump_count_is_the_number_of_jumps_to_reach_the_system() -> None:
    # 11 systems every 10 ly: a 25 ly ship hops 0 -> 2 -> 4 -> ... -> 10.
    galaxy = FakeGalaxy(
        [system(index, index * 10.0) for index in range(11)],
        {index: [candidate(100 + index, index)] for index in range(11)},
    )
    start = galaxy.find_system("S0")
    end = galaxy.find_system("S10")
    assert start is not None and end is not None

    plan = plan_route(galaxy, start, end, 25.0)
    results, _ = collect_candidates(galaxy, plan, PriorScorer())
    jumps = {item.system.name: item.jumps for item in results}

    assert plan.total_jumps == 5
    assert jumps["S0"] == 0  # the start costs no jump
    assert jumps["S1"] == 1  # on the first leg
    assert jumps["S2"] == 1  # first hop
    assert jumps["S4"] == 2  # second hop
    assert jumps["S10"] == plan.total_jumps


def test_total_jumps_sums_the_legs() -> None:
    start = system(1, 0.0)
    bend = system(2, 300.0)
    end = system(3, 600.0)
    plan = RoutePlan(
        start=start,
        end=end,
        hops=[
            Hop(system=start, leg_ly=0.0),
            Hop(system=bend, leg_ly=300.0, jumps=7),
            Hop(system=end, leg_ly=300.0, jumps=4),
        ],
        systems=[start, bend, end],
        total_ly=600.0,
    )

    assert [hop.jumps for hop in plan.hops] == [0, 7, 4]
    assert plan.total_jumps == 11


def test_hop_jump_count_cannot_contradict_its_length() -> None:
    only = system(1, 0.0)
    far = system(2, 100.0)

    assert Hop(system=far, leg_ly=100.0, jumps=0).jumps == 1
    assert Hop(system=only, leg_ly=0.0, jumps=5).jumps == 0


def test_jump_count_scales_a_multi_jump_leg() -> None:
    # A neutron leg is several ordinary jumps, and the route source is the only
    # one that knows how many.  Halfway through a six-jump leg is three jumps,
    # not one; the waypoints themselves are exact.
    start = system(1, 0.0)
    middle = system(4, 150.0)
    waypoint = system(2, 300.0)
    end = system(3, 600.0)
    galaxy = FakeGalaxy(
        [start, middle, waypoint, end],
        {
            1: [candidate(11, 1)],
            4: [candidate(41, 4)],
            2: [candidate(21, 2)],
            3: [candidate(31, 3)],
        },
    )
    plan = RoutePlan(
        start=start,
        end=end,
        hops=[
            Hop(system=start, leg_ly=0.0),
            Hop(system=waypoint, leg_ly=300.0, jumps=6),
            Hop(system=end, leg_ly=300.0, jumps=6),
        ],
        systems=[start, middle, waypoint, end],
        total_ly=600.0,
    )

    results, _ = collect_candidates(galaxy, plan, PriorScorer())
    jumps = {item.system.name: item.jumps for item in results}

    assert jumps["S1"] == 0
    assert jumps["S4"] == 3  # halfway through a six-jump leg
    assert jumps["S2"] == 6  # the waypoint is exact
    assert jumps["S3"] == plan.total_jumps == 12


# --------------------------------------------------------------------------- #
# Route-wide system budget
# --------------------------------------------------------------------------- #


def _long_plan(count: int, spacing: float = 10.0) -> tuple[RoutePlan, list[SystemRef]]:
    """A straight route of ``count`` legs, with one corridor system per vertex."""
    nodes = [system(index, index * spacing) for index in range(count + 1)]
    hops = [Hop(system=nodes[0], leg_ly=0.0)]
    for index in range(1, count + 1):
        hops.append(Hop(system=nodes[index], leg_ly=spacing))
    plan = RoutePlan(
        start=nodes[0],
        end=nodes[-1],
        hops=hops,
        systems=list(nodes),
        total_ly=count * spacing,
    )
    return plan, nodes


def _budget_galaxy(nodes: list[SystemRef]) -> FakeGalaxy:
    return FakeGalaxy(
        nodes, {node.id64: [candidate(1000 + node.id64, node.id64)] for node in nodes}
    )


def test_budget_keeps_the_end_of_a_long_route() -> None:
    # 41 systems over 400 ly, budget of 10: a plain slice would stop at 90 ly
    # and never look at the systems near the target.
    plan, nodes = _long_plan(40)
    galaxy = _budget_galaxy(nodes)

    _, notes = collect_candidates(galaxy, plan, PriorScorer(), max_systems=10)

    assert len(galaxy.body_calls) == 10
    assert galaxy.body_calls[0] == nodes[0].id64
    assert galaxy.body_calls[-1] == nodes[-1].id64
    in_tail = [node_id for node_id in galaxy.body_calls if node_id >= 32]
    assert len(in_tail) >= 5  # the last 20% of the route got its half
    assert notes and "конец маршрута" in notes[0]


def test_budget_respects_the_limit_and_keeps_order() -> None:
    plan, nodes = _long_plan(40)
    galaxy = _budget_galaxy(nodes)

    collect_candidates(galaxy, plan, PriorScorer(), max_systems=7)

    calls = galaxy.body_calls
    assert len(calls) == 7
    assert calls == sorted(calls)
    assert len(set(calls)) == len(calls)


def test_budget_returns_every_system_when_under_the_limit() -> None:
    plan, nodes = _long_plan(5)
    galaxy = _budget_galaxy(nodes)

    collect_candidates(galaxy, plan, PriorScorer(), max_systems=200)

    assert galaxy.body_calls == [node.id64 for node in nodes]


def test_budget_spends_what_the_tail_cannot_take() -> None:
    # Every corridor system sits in the first half of the route: the reserved
    # tail half of the budget has nowhere to go and must fall back to the head.
    plan, nodes = _long_plan(40)
    head = nodes[:10]
    plan.systems = list(head)
    galaxy = _budget_galaxy(head)

    collect_candidates(galaxy, plan, PriorScorer(), max_systems=6)

    assert len(galaxy.body_calls) == 6
    assert galaxy.body_calls[-1] == head[-1].id64


# --------------------------------------------------------------------------- #
# Route progress
# --------------------------------------------------------------------------- #


def _legs_plan(*legs: float) -> RoutePlan:
    """A plan whose hops are spaced by ``legs`` light years along x."""
    nodes = [system(index, sum(legs[:index])) for index in range(len(legs) + 1)]
    hops = [Hop(system=nodes[0], leg_ly=0.0)]
    for index, distance in enumerate(legs, start=1):
        hops.append(Hop(system=nodes[index], leg_ly=distance))
    return RoutePlan(
        start=nodes[0],
        end=nodes[-1],
        hops=hops,
        systems=list(nodes),
        total_ly=sum(legs),
    )


def test_progress_starts_at_zero_and_ends_at_one_hundred() -> None:
    plan = _legs_plan(10.0, 20.0, 30.0)

    start = route_progress(plan, 0)
    finish = route_progress(plan, 3)

    assert start.leg == 0
    assert start.legs == 3
    assert start.percent == 0
    assert start.remaining_ly == pytest.approx(60.0)
    assert finish.percent == 100
    assert finish.covered_ly == pytest.approx(60.0)
    assert finish.remaining_ly == pytest.approx(0.0)


def test_progress_counts_the_legs_that_are_actually_flown() -> None:
    # Uneven legs: the percentage follows distance, not the number of hops.
    plan = _legs_plan(10.0, 20.0, 30.0)

    middle = route_progress(plan, 1)

    assert middle.covered_ly == pytest.approx(10.0)
    assert middle.remaining_ly == pytest.approx(50.0)
    assert middle.percent == 17


def test_progress_is_clamped_to_the_route() -> None:
    plan = _legs_plan(10.0, 10.0)

    assert route_progress(plan, -5).leg == 0
    assert route_progress(plan, -5).percent == 0
    assert route_progress(plan, 99).leg == 2
    assert route_progress(plan, 99).percent == 100


def test_progress_of_a_single_system_route_is_zero() -> None:
    only = system(1, 0.0)
    plan = RoutePlan(
        start=only,
        end=only,
        hops=[Hop(system=only, leg_ly=0.0)],
        systems=[only],
        total_ly=0.0,
    )

    progress = route_progress(plan, 0)

    assert progress.legs == 0
    assert progress.fraction == 0.0
    assert progress.percent == 0


def test_progress_follows_a_detour_instead_of_the_straight_line() -> None:
    # Start and finish are 40 ly apart; the flown route bends north and is
    # 30 + 50 = 80 ly long, so halfway along the path is not 50%.
    start = system(1, 0.0)
    bend = system(2, 0.0, 30.0)
    end = SystemRef(id64=3, name="S3", x=40.0, y=0.0, z=0.0)
    plan = RoutePlan(
        start=start,
        end=end,
        hops=[
            Hop(system=start, leg_ly=0.0),
            Hop(system=bend, leg_ly=30.0),
            Hop(system=end, leg_ly=50.0),
        ],
        systems=[start, bend, end],
        total_ly=40.0,
    )

    at_bend = route_progress(plan, 1)
    assert at_bend.covered_ly == pytest.approx(30.0)
    assert at_bend.remaining_ly == pytest.approx(50.0)
    assert at_bend.percent == 38  # not 30/40 = 75%
    assert route_progress(plan, 2).percent == 100


# --------------------------------------------------------------------------- #
# Top ten planets
# --------------------------------------------------------------------------- #


def _scored(body: Body, probability: float, tier: str = "high") -> BodyScore:
    return BodyScore(body=body, probability=probability, tier=tier)


def test_top_planets_ranks_by_probability() -> None:
    first = system(1, 0.0)
    second = system(2, 10.0)
    results = [
        SystemCandidates(
            system=first,
            bodies=[_scored(candidate(11, 1), 0.61), _scored(candidate(12, 1), 0.93)],
            distance_from_start=0.0,
            jumps=0,
        ),
        SystemCandidates(
            system=second,
            bodies=[_scored(candidate(21, 2), 0.77)],
            distance_from_start=10.0,
            jumps=1,
        ),
    ]

    picks = top_planets(results, limit=10)

    assert [pick.body.id64 for pick in picks] == [12, 21, 11]
    assert [pick.rank for pick in picks] == [1, 2, 3]
    assert picks[0].system.id64 == 1
    assert picks[1].jumps == 1


def test_top_planets_respects_the_limit() -> None:
    first = system(1, 0.0)
    bodies = [_scored(candidate(100 + index, 1), 0.5 + index / 100) for index in range(15)]
    results = [
        SystemCandidates(
            system=first, bodies=bodies, distance_from_start=0.0, jumps=0
        )
    ]

    picks = top_planets(results, limit=10)

    assert len(picks) == 10
    assert picks[0].body.id64 == 114
    assert picks[-1].rank == 10


def test_top_planets_breaks_ties_by_arrival_distance() -> None:
    first = system(1, 0.0)
    results = [
        SystemCandidates(
            system=first,
            bodies=[
                _scored(candidate(11, 1, arrival=900.0), 0.8),
                _scored(candidate(12, 1, arrival=120.0), 0.8),
            ],
            distance_from_start=0.0,
            jumps=0,
        )
    ]

    picks = top_planets(results)

    assert [pick.body.id64 for pick in picks] == [12, 11]


def test_top_planets_of_empty_route_is_empty() -> None:
    assert top_planets([]) == []


def test_system_probability_is_at_least_one_hit() -> None:
    first = system(1, 0.0)
    item = SystemCandidates(
        system=first,
        bodies=[_scored(candidate(11, 1), 0.5), _scored(candidate(12, 1), 0.5)],
        distance_from_start=0.0,
        jumps=0,
    )
    assert item.system_probability == pytest.approx(0.75)
    assert item.expected_finds == pytest.approx(1.0)
    assert item.best is not None and item.best.body.id64 == 11


# --------------------------------------------------------------------------- #
# Parallel lookups
# --------------------------------------------------------------------------- #


class _ThreadedFakeGalaxy(FakeGalaxy):
    """The API client can be used from several threads at once."""

    thread_safe = True


def test_parallel_bodies_keep_the_route_order() -> None:
    # Answers arrive in whatever order the network gives them; the table must
    # still read from the start of the route downwards.
    plan, nodes = _long_plan(20)
    galaxy = _ThreadedFakeGalaxy(
        nodes, {node.id64: [candidate(1000 + node.id64, node.id64)] for node in nodes}
    )

    results, _notes = collect_candidates(galaxy, plan, PriorScorer(), max_systems=20)

    # The table reads from the start of the route downwards, whatever order the
    # answers arrived in (``body_calls`` itself is now unordered).
    assert [item.system.id64 for item in results] == sorted(galaxy.body_calls)
    assert len(galaxy.body_calls) == 20


def test_parallel_collect_stops_when_cancelled() -> None:
    plan, nodes = _long_plan(20)
    galaxy = _ThreadedFakeGalaxy(
        nodes, {node.id64: [candidate(1000 + node.id64, node.id64)] for node in nodes}
    )
    cancel = threading.Event()
    cancel.set()

    with pytest.raises(PlanCancelled):
        collect_candidates(
            galaxy, plan, PriorScorer(), max_systems=20, cancel=cancel
        )

    assert galaxy.body_calls == []


def test_progress_is_one_monotone_bar_across_stages() -> None:
    # Each stage reports its own counters; the page shows one bar, so the
    # fractions must only ever grow.
    plan, nodes = _long_plan(8)
    galaxy = _budget_galaxy(nodes)
    seen: list[tuple[int, int, str]] = []

    collect_candidates(
        galaxy,
        plan,
        PriorScorer(),
        max_systems=8,
        progress=lambda done, total, message: seen.append((done, total, message)),
    )

    fractions = [done / total for done, total, _ in seen]
    assert fractions == sorted(fractions)
    assert all(total == 1000 for _, total, _ in seen)
    assert fractions[-1] > 0.99


# --------------------------------------------------------------------------- #
# The ten-thousand-row ceiling
# --------------------------------------------------------------------------- #


class CeilingGalaxy:
    """A body search that stops at the endpoint's row ceiling.

    Spansh refuses a page past the ceiling instead of returning an empty one.
    An empty page used to mean "the ring ended", so a truncated ring was
    reported as complete and the "read incompletely" note never appeared.
    """

    thread_safe = False

    def __init__(self, *, short_page: int | None = None) -> None:
        self.pages_asked: list[int] = []
        self._short_page = short_page

    def search_bodies(
        self,
        reference: SystemRef | str,
        radius_ly: float,
        *,
        page: int = 0,
        size: int = SEARCH_PAGE_SIZE,
    ) -> list[BodyHit]:
        return list(
            self.search_bodies_page(
                reference, radius_ly, page=page, size=size
            ).hits
        )

    def search_bodies_page(
        self,
        reference: SystemRef | str,
        radius_ly: float,
        *,
        page: int = 0,
        size: int = SEARCH_PAGE_SIZE,
    ) -> BodySearchPage:
        self.pages_asked.append(page)
        if self._short_page is not None:
            return BodySearchPage(
                hits=self._hits(min(size, self._short_page), page, size),
                total=None,
                page=page,
            )
        if page * size >= SEARCH_MAX_RESULTS:
            return BodySearchPage(hits=(), total=None, page=page, clamped=True)
        return BodySearchPage(
            hits=self._hits(size, page, size), total=None, page=page
        )

    @staticmethod
    def _hits(count: int, page: int, size: int) -> tuple[BodyHit, ...]:
        anchor = system(1, 0.0)
        return tuple(
            BodyHit(
                body=candidate(page * size + index + 1, anchor.id64),
                system=anchor,
                distance=0.0,
            )
            for index in range(count)
        )


def _walk(galaxy: CeilingGalaxy, *, max_pages: int):
    return _search_ring(
        galaxy,
        system(1, 0.0),
        100.0,
        max_pages=max_pages,
        report=lambda _done, _total, _message: None,
        cancel=None,
    )


def test_a_ring_cut_by_the_row_ceiling_is_not_reported_as_complete():
    galaxy = CeilingGalaxy()

    result = _walk(galaxy, max_pages=25)

    assert result.complete is False, "a truncated ring must not look finished"
    assert SEARCH_MAX_PAGES in galaxy.pages_asked
    # The walk stopped at the ceiling instead of paging through refusals.
    assert max(galaxy.pages_asked) < SEARCH_MAX_PAGES + 4


def test_a_short_page_still_means_the_ring_ended():
    galaxy = CeilingGalaxy(short_page=10)

    result = _walk(galaxy, max_pages=25)

    assert result.complete is True
    # The whole first batch is requested before its shortness is seen, but the
    # walk stops there: it never pages on to the cap.
    assert len(galaxy.pages_asked) < 25


def test_the_page_cap_is_derived_from_the_endpoint_ceiling():
    assert SEARCH_MAX_PAGES == SEARCH_MAX_RESULTS // SEARCH_PAGE_SIZE
    assert _MAX_SEARCH_PAGES == SEARCH_MAX_PAGES

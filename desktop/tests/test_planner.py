from __future__ import annotations

import math
import threading

import pytest

from stratum_desktop.galaxy import Body, GalaxyError, SystemRef
from stratum_desktop.model import PriorScorer
from stratum_desktop.planner import (
    BodyScore,
    Hop,
    PlanCancelled,
    PlannerError,
    RoutePlan,
    SystemCandidates,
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
    assert plan.jumps >= 3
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

    assert plan.jumps == 0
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

    assert plan.jumps == 5
    assert jumps["S0"] == 0  # the start costs no jump
    assert jumps["S1"] == 1  # on the first leg
    assert jumps["S2"] == 1  # first hop
    assert jumps["S4"] == 2  # second hop
    assert jumps["S10"] == plan.jumps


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

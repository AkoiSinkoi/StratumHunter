"""The local tour: the body search, the ring walk and the visit order.

The tour is the shape the app uses by default, and its three moving parts fail
quietly if they are wrong: a search that ignores paging looks like a small
galaxy, a ring that never moves its anchor looks like a local disappointment,
and an unoptimised order looks like a long evening instead of a bug.
"""

from __future__ import annotations

import math
from dataclasses import replace

import pytest

from stratum_desktop.galaxy import Body, BodyHit, GalaxyError, SystemRef
from stratum_desktop.model import PriorScorer
from stratum_desktop.planner import (
    PlannerError,
    RouteCost,
    plan_system_tour,
    rank_systems,
    tour_order,
)


def system(index: int, x: float, y: float = 0.0, name: str | None = None) -> SystemRef:
    # Ids start at 1: a real system id is never zero, and the search uses
    # ``id64 <= 0`` as "this row has no system".
    return SystemRef(id64=index + 1, name=name or f"S{index}", x=x, y=y, z=0.0)


def body(
    body_id: int,
    system_id: int,
    *,
    temperature: float = 181.0,
    atmosphere: str = "Thin Carbon dioxide",
    gravity: float = 0.2,
    pressure: float = 0.03,
    arrival: float | None = 500.0,
    #: Exactly two genera is the owner's requirement, so a helper body is
    #: offerable by default.  Three is rejected, hence not the default.
    biological_signals: int | None = 2,
) -> Body:
    return Body(
        id64=body_id,
        system_id64=system_id,
        name=f"Body {body_id}",
        subtype="High metal content world",
        atmosphere=atmosphere,
        gravity=gravity,
        temperature=temperature,
        pressure=pressure,
        is_landable=True,
        distance_to_arrival=arrival,
        biological_signals=biological_signals,
    )


def all_free(galaxy) -> list[tuple[int, str]]:
    """Every body the fake galaxy holds, marked as provably free.

    The tour now offers a body only when the journal *proves* its first-footfall
    bonus is still there, so a test that intends a body to be a candidate has to
    say so.  This helper derives the proof from the galaxy itself instead of
    repeating it at each call site.
    """
    proof: list[tuple[int, str]] = []
    bodies = getattr(galaxy, "_bodies", None)
    if not isinstance(bodies, dict):
        return proof
    for system_id, items in bodies.items():
        for item in items:
            proof.append((system_id, item.name))
    return proof


def free_only(*bodies: Body) -> list[tuple[int, str]]:
    """Proof set for an explicit list of bodies."""
    return [(item.system_id64, item.name) for item in bodies]


class SearchGalaxy:
    """A galaxy that answers the body search the way Spansh does.

    Rows are filtered by radius and sorted by distance from the reference; a
    short page means the ring is exhausted, which is the signal the planner
    relies on to stop paging.
    """

    thread_safe = True

    def __init__(self, systems: list[SystemRef], bodies: dict[int, list[Body]]) -> None:
        self._systems = list(systems)
        self._bodies = bodies
        self.search_calls: list[tuple[str, float, int]] = []

    def describe(self) -> str:
        return "fake search"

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
        return list(self._bodies.get(system_id64, []))

    def search_bodies(
        self,
        reference: SystemRef | str,
        radius_ly: float,
        *,
        page: int = 0,
        size: int = 500,
    ) -> list[BodyHit]:
        origin = (
            reference
            if isinstance(reference, SystemRef)
            else self.find_system(str(reference))
        )
        if origin is None:
            raise GalaxyError("нет такой системы")
        self.search_calls.append(
            (
                origin.name,
                round(radius_ly, 6),
                page,
            )
        )
        hits: list[BodyHit] = []
        for item in self._systems:
            distance = math.dist(origin.position, item.position)
            if distance > radius_ly:
                continue
            for found in self._bodies.get(item.id64, []):
                hits.append(BodyHit(body=found, system=item, distance=distance))
        hits.sort(key=lambda hit: math.dist(origin.position, hit.system.position))
        start = page * size
        return hits[start : start + size]


def dense_galaxy(count: int = 14, spacing: float = 9.0) -> SearchGalaxy:
    systems = [system(index, 0.0, index * spacing) for index in range(count)]
    bodies = {
        item.id64: [body(item.id64 * 10, item.id64)] for item in systems
    }
    return SearchGalaxy(systems, bodies)


class RewritingGalaxy(SearchGalaxy):
    """A search whose second look at a system finds more planets.

    Real rings overlap, so a system is read from two anchors; if the second read
    were merged, a system that had already lost its place would climb back on
    the strength of a wider body list.
    """

    def __init__(
        self,
        systems: list[SystemRef],
        bodies: dict[int, list[Body]],
        richer: dict[int, list[Body]],
    ) -> None:
        super().__init__(systems, bodies)
        self._richer = richer

    def search_bodies(
        self,
        reference: SystemRef | str,
        radius_ly: float,
        *,
        page: int = 0,
        size: int = 500,
    ) -> list[BodyHit]:
        origin = (
            reference
            if isinstance(reference, SystemRef)
            else self.find_system(str(reference))
        )
        hits = super().search_bodies(
            reference, radius_ly, page=page, size=size
        )
        if origin is None or origin.name == "S0":
            return hits
        boosted: list[BodyHit] = []
        for hit in hits:
            boosted.append(hit)
            boosted.extend(
                BodyHit(body=item, system=hit.system, distance=hit.distance)
                for item in self._richer.get(hit.system.id64, ())
                if item.id64 != hit.body.id64
            )
        return boosted


# --------------------------------------------------------------------------- #
# Ranking
# --------------------------------------------------------------------------- #


def test_a_system_with_more_planets_outranks_a_better_single_planet() -> None:
    first = system(1, 10.0)
    second = system(2, 20.0)
    ranked = rank_systems(
        {first.id64: first, second.id64: second},
        {
            first.id64: [body(11, first.id64)],
            second.id64: [body(21, second.id64), body(22, second.id64)],
        },
        system(0, 0.0),
        PriorScorer(),
    )

    # One planet never beats two: the sum of the probabilities is the score.
    assert [item.system.id64 for item in ranked] == [second.id64, first.id64]
    assert ranked[0].expected_finds > ranked[1].expected_finds


def test_cost_aware_ranking_prefers_the_cheaper_system() -> None:
    start = system(0, 0.0)
    near = system(1, 10.0)
    far = system(2, 100.0)
    bodies = {
        near.id64: [body(11, near.id64)],
        far.id64: [body(21, far.id64), body(22, far.id64)],
    }

    # The old sum-of-probabilities order prefers the two-body system; the travel
    # cost makes the one-body system next door worth more per jump.
    old = rank_systems(
        {near.id64: near, far.id64: far}, bodies, start, PriorScorer()
    )
    assert old[0].system.id64 == far.id64

    ranked = rank_systems(
        {near.id64: near, far.id64: far},
        bodies,
        start,
        PriorScorer(),
        cost=RouteCost(),
        jump_range=20.0,
    )
    assert ranked[0].system.id64 == near.id64


def test_arrival_distance_is_summed_and_used_for_ranking() -> None:
    start = system(0, 0.0)
    close = system(1, 10.0)
    distant = system(2, 11.0)
    bodies = {
        close.id64: [body(11, close.id64, arrival=500.0)],
        distant.id64: [body(21, distant.id64, arrival=1500.0)],
    }

    ranked = rank_systems(
        {close.id64: close, distant.id64: distant},
        bodies,
        start,
        PriorScorer(),
        cost=RouteCost(arrival_weight=1.0),
        jump_range=20.0,
    )

    assert ranked[0].system.id64 == close.id64
    assert ranked[0].arrival_ls == pytest.approx(500.0)
    by_id = {item.system.id64: item for item in ranked}
    assert by_id[distant.id64].arrival_ls == pytest.approx(1500.0)


def test_arrival_ls_of_several_bodies_adds_up() -> None:
    item = system(1, 10.0)
    ranked = rank_systems(
        {item.id64: item},
        {
            item.id64: [
                body(11, item.id64, arrival=500.0),
                body(12, item.id64, arrival=1500.0),
            ]
        },
        system(0, 0.0),
        PriorScorer(),
    )

    assert ranked[0].arrival_ls == pytest.approx(2000.0)


def test_systems_without_candidates_are_dropped() -> None:
    first = system(1, 10.0)
    second = system(2, 20.0)
    ranked = rank_systems(
        {first.id64: first, second.id64: second},
        {
            first.id64: [],
            second.id64: [body(21, second.id64)],
        },
        system(0, 0.0),
        PriorScorer(),
    )

    assert [item.system.id64 for item in ranked] == [second.id64]


def test_extended_atmospheres_are_ranked_only_on_request() -> None:
    item = system(1, 10.0)
    oxygen = body(
        11,
        item.id64,
        atmosphere="Thin Oxygen",
        temperature=300.0,
        gravity=0.3,
        pressure=0.03,
    )
    systems = {item.id64: item}
    bodies = {item.id64: [oxygen]}

    assert rank_systems(systems, bodies, system(0, 0.0), PriorScorer()) == []
    ranked = rank_systems(
        systems,
        bodies,
        system(0, 0.0),
        PriorScorer(),
        extended_atmospheres=True,
    )
    assert [entry.system.id64 for entry in ranked] == [item.id64]
    assert ranked[0].bodies[0].body.atmosphere == "Thin Oxygen"


def test_the_system_probability_of_many_planets_approaches_one() -> None:
    item = system(1, 10.0)
    ranked = rank_systems(
        {item.id64: item},
        {item.id64: [body(11, item.id64), body(12, item.id64)]},
        system(0, 0.0),
        PriorScorer(),
    )

    assert 0.0 < ranked[0].system_probability < 1.0
    assert ranked[0].system_probability >= ranked[0].bodies[0].probability


# --------------------------------------------------------------------------- #
# Visit order
# --------------------------------------------------------------------------- #


def test_every_stop_is_visited_once() -> None:
    start = system(0, 0.0)
    stops = [system(1, 10.0), system(2, 20.0), system(3, 30.0)]

    order = tour_order(start, stops)

    assert sorted(item.id64 for item in order) == sorted(item.id64 for item in stops)
    assert len(order) == 3


def test_the_order_is_never_longer_than_the_greedy_walk() -> None:
    # Two arms on the y axis and one point between them: the nearest-neighbour
    # walk crosses over, and 2-opt has something to undo.
    start = system(0, 0.0)
    stops = [
        system(1, 0.0, 10.0),
        system(2, 0.0, -10.0),
        system(3, 0.0, 1.0),
        system(4, 0.0, 11.0),
    ]
    greedy = [start, *sorted(stops, key=lambda item: math.dist(start.position, item.position))]

    def length(nodes: list[SystemRef]) -> float:
        return sum(
            math.dist(first.position, second.position)
            for first, second in zip(nodes, nodes[1:])
        )

    assert length([start, *tour_order(start, stops)]) <= length(greedy) + 1e-9


def test_the_order_preserves_the_start() -> None:
    start = system(0, 0.0)
    near = system(2, 5.0)
    order = tour_order(start, [system(1, 10.0), near])

    assert order[0].id64 == near.id64


def test_edge_cost_can_order_by_jumps_instead_of_distance() -> None:
    start = system(0, 0.0)
    near = system(1, 10.0)
    farther = system(2, 15.0)
    costs = {
        frozenset((start.id64, near.id64)): 5.0,
        frozenset((start.id64, farther.id64)): 1.0,
        frozenset((near.id64, farther.id64)): 2.0,
    }

    def cost(first: SystemRef, second: SystemRef) -> float:
        return costs[frozenset((first.id64, second.id64))]

    order = tour_order(start, [near, farther], edge_cost=cost)

    # Euclid would start with ``near``; the jump cost makes the farther system
    # the first stop because it is one jump away instead of five.
    assert [item.id64 for item in order] == [farther.id64, near.id64]


def test_the_start_is_never_a_stop() -> None:
    start = system(0, 0.0)
    order = tour_order(start, [start, system(1, 10.0)])

    assert [item.id64 for item in order] == [system(1, 10.0).id64]


def test_a_repeated_system_is_visited_once() -> None:
    start = system(0, 0.0)
    stop = system(1, 10.0)
    order = tour_order(start, [stop, stop])

    assert [item.id64 for item in order] == [stop.id64]


# --------------------------------------------------------------------------- #
# The whole tour
# --------------------------------------------------------------------------- #


def test_the_tour_collects_a_full_set_of_stops() -> None:
    galaxy = dense_galaxy()
    start = galaxy.find_system("S0")
    assert start is not None

    plan, results, notes = plan_system_tour(galaxy, start, 10.0, PriorScorer(),
    free_bodies=all_free(galaxy),)

    assert plan.tour is True
    assert plan.hops[0].system.id64 == start.id64
    assert len(plan.systems) == 10
    assert len(results) == 10
    assert plan.end.id64 == plan.systems[-1].id64
    assert plan.total_jumps == sum(hop.jumps for hop in plan.hops)
    assert notes == []


def test_the_tour_hides_extended_atmospheres_until_asked() -> None:
    systems = [system(index, 0.0, index * 9.0) for index in range(3)]
    bodies = {
        item.id64: [
            body(
                item.id64 * 10,
                item.id64,
                atmosphere="Thin Oxygen",
                temperature=300.0,
                gravity=0.3,
                pressure=0.03,
            )
        ]
        for item in systems
    }
    galaxy = SearchGalaxy(systems, bodies)
    start = galaxy.find_system("S0")
    assert start is not None

    with pytest.raises(PlannerError):
        plan_system_tour(galaxy, start, 10.0, PriorScorer(), max_systems=2,
    free_bodies=all_free(galaxy),)

    shown_plan, shown, _notes = plan_system_tour(
        galaxy,
        start,
        10.0,
        PriorScorer(),
        max_systems=2,
        extended_atmospheres=True,
    free_bodies=all_free(galaxy),)
    assert shown
    assert shown_plan.systems


def test_the_tour_marks_the_jumps_to_each_stop() -> None:
    galaxy = dense_galaxy()
    start = galaxy.find_system("S0")
    assert start is not None

    plan, results, _notes = plan_system_tour(galaxy, start, 10.0, PriorScorer(),
    free_bodies=all_free(galaxy),)

    running = 0
    for hop, item in zip(plan.hops[1:], results):
        running += hop.jumps
        assert item.jumps == running
        assert item.system.id64 == hop.system.id64
    assert results[-1].jumps == plan.total_jumps


def test_a_thin_ring_moves_the_anchor_outward() -> None:
    # Two jumps of 10 ly make a 20 ly ring: the first ring holds S0 and S1, so
    # the anchor has to walk outward to reach S2, S3 and S4.  This is the fixed
    # radius behaviour, kept for a catalogue source that reads by name.
    systems = [system(index, 0.0, index * 12.0) for index in range(6)]
    bodies = {item.id64: [body(item.id64 * 10, item.id64)] for item in systems}
    galaxy = SearchGalaxy(systems, bodies)
    start = galaxy.find_system("S0")
    assert start is not None

    plan, results, _notes = plan_system_tour(
        galaxy,
        start,
        10.0,
        PriorScorer(),
        max_systems=4,
        adaptive_radius=False,
    free_bodies=all_free(galaxy),)

    # S4 is 48 ly away: only a moved anchor can reach it.
    farthest = max(item.distance_from_start for item in results)
    assert farthest > 20.0
    assert len(plan.systems) == 4
    anchors = {name for name, _radius, _page in galaxy.search_calls}
    assert "S2" in anchors


def test_adaptive_mode_keeps_the_anchor_on_the_commander() -> None:
    # Growing the radius while also moving the anchor outward covers a cone away
    # from the commander, not the space around them.  Measured on live data: a
    # ring anchored 172 ly out at radius 250 found 11 systems, while the same
    # radius around the commander held 41.  In adaptive mode the anchor stays.
    systems = [system(index, 0.0, index * 12.0) for index in range(6)]
    bodies = {item.id64: [body(item.id64 * 10, item.id64)] for item in systems}
    galaxy = SearchGalaxy(systems, bodies)
    start = galaxy.find_system("S0")
    assert start is not None

    plan_system_tour(
        galaxy,
        start,
        10.0,
        PriorScorer(),
        max_systems=4,
        adaptive_radius=True,
        free_bodies=all_free(galaxy),
    )

    anchors = {name for name, _radius, _page in galaxy.search_calls}
    assert anchors == {"S0"}


def test_the_tour_reports_the_systems_it_could_not_find() -> None:
    # Five systems, the start excluded: four stops for a ten-stop route.
    galaxy = dense_galaxy(count=5)
    start = galaxy.find_system("S0")
    assert start is not None

    plan, results, notes = plan_system_tour(
        galaxy, start, 10.0, PriorScorer(), max_systems=10,
    free_bodies=all_free(galaxy),)

    assert len(results) == 4
    assert plan.systems
    assert any("4 систем из 10" in note for note in notes)


def test_no_system_is_a_stop_twice() -> None:
    # The rings overlap: the anchor of a ring sits inside it, so the same
    # systems are found again and again.  A stop listed twice would be flown
    # twice, so the tour must hold every system exactly once.
    galaxy = dense_galaxy(count=14)
    start = galaxy.find_system("S0")
    assert start is not None

    plan, results, _notes = plan_system_tour(galaxy, start, 10.0, PriorScorer(),
    free_bodies=all_free(galaxy),)

    ids = [item.id64 for item in plan.systems]
    assert len(ids) == len(set(ids)) == 10
    stopped = [item.system.id64 for item in results]
    assert len(stopped) == len(set(stopped))
    # The start is where the commander already is: never a stop, never a
    # zero-jump leg in the table.
    assert start.id64 not in ids
    assert all(hop.jumps > 0 for hop in plan.hops[1:])


def test_a_system_found_with_two_planets_is_still_one_stop() -> None:
    systems = [system(index, 0.0, index * 9.0) for index in range(6)]
    bodies = {
        item.id64: [body(item.id64 * 10, item.id64), body(item.id64 * 10 + 1, item.id64)]
        for item in systems
    }
    galaxy = SearchGalaxy(systems, bodies)
    start = galaxy.find_system("S0")
    assert start is not None

    plan, _results, _notes = plan_system_tour(
        galaxy, start, 10.0, PriorScorer(), max_systems=5,
    free_bodies=all_free(galaxy),)

    ids = [item.id64 for item in plan.systems]
    assert len(ids) == len(set(ids))


def test_a_screened_system_keeps_the_planets_it_was_screened_with() -> None:
    # S1 is read in the first ring with one planet; the second ring, anchored
    # at S1 itself, would read three.  S2 arrives later with two planets and
    # takes its place -- S1 must not climb back on the second reading.
    systems = [system(0, 0.0, 0.0), system(1, 0.0, 15.0), system(2, 0.0, 30.0)]
    bodies = {
        systems[0].id64: [body(10, systems[0].id64)],
        systems[1].id64: [body(20, systems[1].id64)],
        systems[2].id64: [body(30, systems[2].id64), body(31, systems[2].id64)],
    }
    richer = {
        systems[1].id64: [
            body(21, systems[1].id64),
            body(22, systems[1].id64),
            body(23, systems[1].id64),
        ]
    }
    galaxy = RewritingGalaxy(systems, bodies, richer)
    start = galaxy.find_system("S0")
    assert start is not None

    plan, results, _notes = plan_system_tour(
        galaxy, start, 10.0, PriorScorer(), max_systems=2,
    free_bodies=all_free(galaxy),)

    by_name = {item.system.name: item for item in results}
    assert len(by_name["S1"].bodies) == 1
    # S2 holds two planets and is the better stop; the boosted S1 is not.
    assert by_name["S2"].expected_finds > by_name["S1"].expected_finds
    assert {item.id64 for item in plan.systems} == {
        systems[1].id64,
        systems[2].id64,
    }


def test_the_anchor_only_walks_through_new_systems() -> None:
    # A chain 12 ly apart with a 20 ly ring: every ring reaches one system back,
    # so the anchor has to ignore what it has already screened and only move
    # forward.  Otherwise it would bounce between two neighbours forever.
    systems = [system(index, 0.0, index * 12.0) for index in range(6)]
    bodies = {item.id64: [body(item.id64 * 10, item.id64)] for item in systems}
    galaxy = SearchGalaxy(systems, bodies)
    start = galaxy.find_system("S0")
    assert start is not None

    plan, results, notes = plan_system_tour(
        galaxy, start, 10.0, PriorScorer(), max_systems=10,
        adaptive_radius=False,
    free_bodies=all_free(galaxy),)

    anchors: list[str] = []
    for name, _radius, _page in galaxy.search_calls:
        if not anchors or anchors[-1] != name:
            anchors.append(name)
    assert anchors == ["S0", "S1", "S2", "S3", "S4", "S5"]
    assert [item.system.name for item in results] == ["S1", "S2", "S3", "S4", "S5"]
    assert any("новых подходящих систем нет" in note for note in notes)
    assert len(plan.systems) == 5


def test_the_tour_needs_a_body_search() -> None:
    class NoSearch:
        def find_system(self, name: str) -> SystemRef | None:
            return None

        def systems_within(self, point, radius_ly):  # noqa: ANN001 - stub
            return []

        def bodies(self, system_id64: int) -> list[Body]:
            return []

        def describe(self) -> str:
            return "no search"

        def close(self) -> None:
            pass

    with pytest.raises(PlannerError) as caught:
        plan_system_tour(
            NoSearch(),  # type: ignore[arg-type]
            system(0, 0.0),
            10.0,
            PriorScorer(),
        )

    assert "поиск" in str(caught.value).casefold() or "радиус" in str(
        caught.value
    ).casefold()


def test_the_tour_refuses_a_zero_jump_range() -> None:
    with pytest.raises(PlannerError):
        plan_system_tour(dense_galaxy(), system(0, 0.0), 0.0, PriorScorer())


# --------------------------------------------------------------------------- #
# The first step: doubtful systems are dropped, not degraded
# --------------------------------------------------------------------------- #


def test_a_doubtful_system_is_dropped_even_when_it_is_the_best() -> None:
    # S1 is inside the bubble (2900 ly from Sol) and holds three planets, so it
    # would easily outrank S2 with its single planet.  It is still dropped: the
    # tour promises the first-footfall bonus at every stop, and a doubtful stop
    # breaks that promise.
    start_system = system(0, 3005.0)
    doubtful = system(1, 2990.0, 12.0)
    sure = system(2, 3020.0, -10.0)
    bodies = {
        doubtful.id64: [
            body(11, doubtful.id64),
            body(12, doubtful.id64),
            body(13, doubtful.id64),
        ],
        sure.id64: [body(21, sure.id64)],
    }
    galaxy = SearchGalaxy([start_system, doubtful, sure], bodies)

    plan, results, notes = plan_system_tour(
        galaxy,
        start_system,
        10.0,
        PriorScorer(),
        max_systems=2,
        min_sol_distance=3000.0,
    free_bodies=all_free(galaxy),)

    assert [item.system.id64 for item in results] == [sure.id64]
    assert doubtful.id64 not in {item.id64 for item in plan.systems}
    assert any("Отброшено систем: 1" in note for note in notes)


def test_without_a_sure_system_the_walk_says_to_move_out() -> None:
    start_system = system(0, 3005.0)
    doubtful = system(1, 2990.0, 12.0)
    bodies = {doubtful.id64: [body(11, doubtful.id64)]}
    galaxy = SearchGalaxy([start_system, doubtful], bodies)

    with pytest.raises(PlannerError) as caught:
        plan_system_tour(
            galaxy,
            start_system,
            10.0,
            PriorScorer(),
            min_sol_distance=3000.0,
    free_bodies=all_free(galaxy),)

    message = str(caught.value)
    assert "первый шаг гарантирован" in message
    assert "3000" in message


def test_a_planet_the_journal_calls_footfalled_is_not_a_candidate() -> None:
    galaxy = dense_galaxy(count=4)
    start = galaxy.find_system("S0")
    assert start is not None
    # dense_galaxy names a body after its id64: S1 (id 2) owns body 20.
    taken = {(2, "body 20")}

    _plan, results, notes = plan_system_tour(
        galaxy,
        start,
        10.0,
        PriorScorer(),
        max_systems=1,
        footfalled=taken,
    free_bodies=all_free(galaxy),)

    assert [item.system.name for item in results] == ["S2"]
    assert any("Отброшено планет: 1" in note for note in notes)


def test_a_planet_with_a_completed_target_sample_is_not_a_candidate() -> None:
    galaxy = dense_galaxy(count=4)
    start = galaxy.find_system("S0")
    assert start is not None
    # The commander already completed a Stratum Tectonicas sample on this body.
    analysed = {(2, "body 20")}

    _plan, results, notes = plan_system_tour(
        galaxy,
        start,
        10.0,
        PriorScorer(),
        max_systems=1,
        analysed=analysed,
    free_bodies=all_free(galaxy),)

    assert [item.system.name for item in results] == ["S2"]
    assert any("Stratum Tectonicas уже найден" in note for note in notes)


def test_a_body_the_catalogue_already_scanned_is_not_a_candidate() -> None:
    # ``genuses`` in Spansh comes from a DSS somebody else made, so the first
    # footfall there is not the commander's.  This is the check that would have
    # saved ten bodies on 2026-11-28: the tour offered four bodies of
    # Drojeae HK-P c22-13 that already had five genera each, Stratum among them.
    systems = [system(index, 0.0, index * 9.0) for index in range(4)]
    bodies = {
        item.id64: [
            replace(
                body(item.id64 * 10, item.id64),
                genuses=("Stratum", "Bacterial"),
            )
            if item.name == "S2"
            else body(item.id64 * 10, item.id64)
        ]
        for item in systems
    }
    galaxy = SearchGalaxy(systems, bodies)
    start = galaxy.find_system("S0")
    assert start is not None

    _plan, results, notes = plan_system_tour(
        galaxy,
        start,
        10.0,
        PriorScorer(),
        max_systems=1,
    free_bodies=all_free(galaxy),)

    assert [item.system.name for item in results] != ["S2"]
    assert any("DSS уже сделан" in note for note in notes)


def test_a_planet_missing_from_the_journal_is_kept() -> None:
    # The journal only knows what the commander has scanned: a body it has never
    # mentioned is unknown, not taken, and the tour must still fly there.
    galaxy = dense_galaxy(count=4)
    start = galaxy.find_system("S0")
    assert start is not None

    _plan, results, notes = plan_system_tour(
        galaxy,
        start,
        10.0,
        PriorScorer(),
        max_systems=2,
        footfalled={(2, "body 21")},
    free_bodies=all_free(galaxy),)

    assert [item.system.name for item in results] == ["S1", "S2"]
    assert not any("Отброшено планет" in note for note in notes)


# --------------------------------------------------------------------------- #
# L-5: a verification stop is not a hop
# --------------------------------------------------------------------------- #


def test_training_mode_adds_a_spare_without_changing_the_route() -> None:
    systems = [system(index, 0.0, index * 9.0) for index in range(13)]
    bodies = {
        item.id64: [
            body(
                item.id64 * 10,
                item.id64,
                temperature=220.0,
                gravity=0.52,
                pressure=0.09,
            )
        ]
        for item in systems
    }
    galaxy = SearchGalaxy(systems, bodies)
    start = galaxy.find_system("S0")
    assert start is not None

    plain, plain_results, _plain_notes = plan_system_tour(
        galaxy, start, 10.0, PriorScorer(), max_systems=10,
    free_bodies=all_free(galaxy),)
    trained, trained_results, notes = plan_system_tour(
        galaxy,
        start,
        10.0,
        PriorScorer(),
        max_systems=10,
        training_mode=True,
    free_bodies=all_free(galaxy),)

    # The verification system is real, but it is not part of the route.
    assert plain.verification is None
    assert trained.verification is not None
    assert trained.verification.system.id64 not in {
        item.id64 for item in trained.systems
    }
    assert trained.verification.system.id64 not in {
        item.system.id64 for item in trained_results
    }
    assert trained.verification.system.id64 not in {
        hop.system.id64 for hop in trained.hops
    }
    assert any("Проверочная остановка" in note for note in notes)

    # The main route is exactly the one calculated without training mode.
    assert [item.id64 for item in trained.systems] == [
        item.id64 for item in plain.systems
    ]
    assert len(trained.hops) == len(plain.hops)
    assert trained.total_jumps == plain.total_jumps
    assert trained.total_ly == pytest.approx(plain.total_ly)
    assert [item.system.id64 for item in trained_results] == [
        item.system.id64 for item in plain_results
    ]


# --------------------------------------------------------------------------- #
# The time budget: ask for another minute instead of stopping short
# --------------------------------------------------------------------------- #


class MeteredGalaxy(SearchGalaxy):
    """A search measured in pages, so the budget can be tested without sleeping.

    ``search_calls`` is appended to from the worker threads; a list append is
    atomic, so counting it is a race-free stand-in for a stopwatch.
    """

    @property
    def seconds(self) -> float:
        # Ten seconds a page: a batch of pages tops the one-minute budget, so
        # the walk runs out of time before it runs out of systems.
        return len(self.search_calls) * 10.0


def metered_galaxy(count: int = 14) -> MeteredGalaxy:
    systems = [system(index, 0.0, index * 9.0) for index in range(count)]
    bodies = {item.id64: [body(item.id64 * 10, item.id64)] for item in systems}
    return MeteredGalaxy(systems, bodies)


def test_running_out_of_time_asks_for_another_minute() -> None:
    galaxy = metered_galaxy()
    start = galaxy.find_system("S0")
    assert start is not None
    asked: list[tuple[int, int]] = []

    def ask_more(found: int, wanted: int) -> bool:
        asked.append((found, wanted))
        return len(asked) == 1

    plan, results, notes = plan_system_tour(
        galaxy,
        start,
        10.0,
        PriorScorer(),
        time_budget=60.0,
        clock=lambda: galaxy.seconds,
        ask_more=ask_more,
    free_bodies=all_free(galaxy),)

    # The question carries the numbers the commander needs, and a "yes" buys
    # another stretch of ground instead of ending the walk on a short list.
    assert asked
    assert asked[0][1] == 10
    assert [item[0] for item in asked] == sorted(item[0] for item in asked)
    assert len(plan.systems) > asked[0][0]
    assert results
    assert any("лимиту времени" in note for note in notes)


def test_a_refused_minute_ends_the_walk_with_what_was_found() -> None:
    galaxy = metered_galaxy()
    start = galaxy.find_system("S0")
    assert start is not None

    plan, results, notes = plan_system_tour(
        galaxy,
        start,
        10.0,
        PriorScorer(),
        time_budget=60.0,
        clock=lambda: galaxy.seconds,
        ask_more=lambda _found, _wanted: False,
    free_bodies=all_free(galaxy),)

    assert plan.systems
    assert results
    assert any("лимиту времени" in note for note in notes)


def test_without_a_question_the_budget_still_stops_the_walk() -> None:
    galaxy = metered_galaxy()
    start = galaxy.find_system("S0")
    assert start is not None

    plan, _results, notes = plan_system_tour(
        galaxy,
        start,
        10.0,
        PriorScorer(),
        time_budget=60.0,
        clock=lambda: galaxy.seconds,
    free_bodies=all_free(galaxy),)

    assert len(plan.systems) < 10
    assert any("лимиту времени" in note for note in notes)

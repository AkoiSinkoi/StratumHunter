"""Route walking and candidate collection.

The route is a greedy march towards the target: from the current system, look
at everything inside the jump range, step to whatever is closest to the target,
repeat.  It is not a fuel-aware plotter -- the app is not replacing the in-game
route planner; it only needs enough systems along the corridor to say which
stops pay off.

Candidate collection then visits every system the march touched (plus the
midpoint of long legs), keeps the landable HMC worlds inside the static window,
scores them, and groups them back by system.
"""

from __future__ import annotations

import math
from collections.abc import Sequence
from dataclasses import dataclass, field
from typing import Callable

from . import filter as predicate
from .galaxy import Body, Galaxy, GalaxyError, SystemRef
from .model import Scorer

Progress = Callable[[int, int, str], None]

#: The corridor is queried with slightly wider spheres than the tube itself,
#: because the tube is sampled in steps; the exact lateral filter then cuts the
#: over-fetch back to ``corridor``.
_QUERY_SLACK = 1.15


class PlannerError(RuntimeError):
    """The route cannot be built with the given jump range."""


class PlanCancelled(RuntimeError):
    """The user pressed cancel."""


@dataclass(frozen=True, slots=True)
class Hop:
    """One waypoint-to-waypoint leg of the route.

    ``leg_ly`` is the straight distance of the leg.  ``jumps`` is how many FSD
    jumps it takes: the greedy march always fits a leg into a single jump, but a
    neutron leg between two waypoints is several jumps (3-13 in practice), and
    only the route source knows how many.
    """

    system: SystemRef
    leg_ly: float
    jumps: int = 1

    def __post_init__(self) -> None:
        # A real leg costs at least one jump; the start (a zero-length leg)
        # costs none.
        if self.leg_ly <= 0.0:
            object.__setattr__(self, "jumps", 0)
        elif self.jumps < 1:
            object.__setattr__(self, "jumps", 1)


@dataclass
class RoutePlan:
    start: SystemRef
    end: SystemRef
    hops: list[Hop]
    systems: list[SystemRef]
    total_ly: float
    notes: list[str] = field(default_factory=list)

    @property
    def total_jumps(self) -> int:
        """FSD jumps along the route; the start costs none."""
        return sum(hop.jumps for hop in self.hops)


@dataclass(frozen=True, slots=True)
class RouteProgress:
    """How much of the planned route lies behind a given hop.

    ``leg`` is the index of the hop the commander is sitting at: ``0`` is the
    start, ``legs`` is the destination.  Distance is measured along the hops,
    not as a straight line to the target, so a detour lengthens the route and
    the percentage follows the path that is actually flown.
    """

    leg: int
    legs: int
    covered_ly: float
    remaining_ly: float

    @property
    def fraction(self) -> float:
        total = self.covered_ly + self.remaining_ly
        if total <= 0.0:
            return 0.0
        return min(1.0, max(0.0, self.covered_ly / total))

    @property
    def percent(self) -> int:
        return int(round(self.fraction * 100))


def route_progress(plan: RoutePlan, leg: int = 0) -> RouteProgress:
    """``RouteProgress`` for hop ``leg``, clamped to the route."""
    legs = max(0, len(plan.hops) - 1)
    index = min(max(0, leg), legs)
    covered = sum(hop.leg_ly for hop in plan.hops[1 : index + 1])
    remaining = sum(hop.leg_ly for hop in plan.hops[index + 1 :])
    return RouteProgress(
        leg=index,
        legs=legs,
        covered_ly=covered,
        remaining_ly=remaining,
    )


@dataclass(frozen=True, slots=True)
class BodyScore:
    body: Body
    probability: float
    tier: str


@dataclass
class SystemCandidates:
    system: SystemRef
    bodies: list[BodyScore]
    distance_from_start: float
    jumps: int

    @property
    def system_probability(self) -> float:
        """Probability that at least one candidate hosts Stratum."""
        miss = 1.0
        for scored in self.bodies:
            miss *= 1.0 - scored.probability
        return 1.0 - miss

    @property
    def expected_finds(self) -> float:
        return sum(scored.probability for scored in self.bodies)

    @property
    def best(self) -> BodyScore | None:
        return self.bodies[0] if self.bodies else None


def plan_route(
    galaxy: Galaxy,
    start: SystemRef,
    end: SystemRef,
    jump_range: float,
    *,
    corridor: float | None = None,
    max_hops: int = 200,
    progress: Progress | None = None,
    cancel: object | None = None,
) -> RoutePlan:
    if jump_range <= 0:
        raise PlannerError("Дистанция прыжка должна быть больше нуля")
    corridor = corridor if corridor is not None else jump_range
    notes: list[str] = []

    if start.id64 == end.id64:
        return RoutePlan(
            start=start,
            end=end,
            hops=[Hop(system=start, leg_ly=0.0)],
            systems=[start],
            total_ly=0.0,
            notes=["Начальная и конечная система совпадают"],
        )

    total_ly = math.dist(start.position, end.position)
    path: list[SystemRef] = [start]
    visited = {start.id64}
    hops = [Hop(system=start, leg_ly=0.0)]

    while True:
        _check_cancel(cancel)
        here = path[-1]
        remaining = math.dist(here.position, end.position)
        if remaining <= jump_range:
            break
        if len(path) > max_hops:
            raise PlannerError(
                f"Маршрут длиннее {max_hops} прыжков. Увеличьте дистанцию прыжка "
                "или выберите цель поближе."
            )
        if progress:
            progress(len(path), len(path) + 1, f"Поиск прыжка из {here.name}")
        reachable = [
            system
            for system in galaxy.systems_within(here.position, jump_range * 1.02)
            if system.id64 not in visited
            # The 2% slack exists only for the query (rounding in the dump);
            # the hop itself must fit into the ship's range.
            and math.dist(here.position, system.position) <= jump_range + 1e-9
        ]
        if not reachable:
            raise PlannerError(
                f"Из {here.name} нет систем в радиусе {jump_range:g} св. лет. "
                "Увеличьте дистанцию прыжка."
            )
        best = min(
            reachable,
            key=lambda system: (
                math.dist(system.position, end.position),
                math.dist(here.position, system.position),
            ),
        )
        leg = math.dist(here.position, best.position)
        if math.dist(best.position, end.position) > remaining + 1e-9:
            notes.append(
                f"Обход у {here.name}: прыжок в {best.name} не приближает к цели"
            )
        path.append(best)
        visited.add(best.id64)
        hops.append(Hop(system=best, leg_ly=leg))

    if path[-1].id64 != end.id64:
        leg = math.dist(path[-1].position, end.position)
        path.append(end)
        visited.add(end.id64)
        hops.append(Hop(system=end, leg_ly=leg))

    systems = _corridor_systems(
        galaxy,
        path,
        corridor=corridor,
        progress=progress,
        cancel=cancel,
    )
    if not systems:
        systems = list(path)
    else:
        # The corridor filter can still miss a hop whose system sits at the very
        # edge of the tube; a hop must never disappear from the list of systems
        # whose planets get scored, otherwise the app skips the very systems the
        # commander has to fly through.
        known = {system.id64 for system in systems}
        missing = [system for system in path if system.id64 not in known]
        if missing:
            systems = _order_along(systems + missing, path=path)
    return RoutePlan(
        start=start,
        end=end,
        hops=hops,
        systems=systems,
        total_ly=total_ly,
        notes=notes,
    )


def _corridor_systems(
    galaxy: Galaxy,
    path: list[SystemRef],
    *,
    corridor: float,
    progress: Progress | None,
    cancel: object | None,
) -> list[SystemRef]:
    """Systems within ``corridor`` of the flown polyline, ordered along it.

    The route is a polyline, not the straight line from the start to the target:
    a march that bends around a gap leaves systems near the chord but far from
    the path, and systems near the path but far from the chord.  Both the
    lateral filter and the ordering therefore use the polyline, so the systems
    that end up in the plan are the ones the ship actually passes.
    """
    vertices = [system.position for system in path]
    cumulative = _cumulative_lengths(vertices)
    nodes = _sample_polyline(vertices, corridor)

    collected: dict[int, SystemRef] = {}
    total = len(nodes)
    for index, node in enumerate(nodes):
        _check_cancel(cancel)
        if progress:
            progress(index, total, f"Сбор систем у {node.name}")
        try:
            # The tube is sampled every half corridor, so the query sphere needs
            # a little slack; the exact lateral filter below cuts it back.
            nearby = galaxy.systems_within(node.position, corridor * _QUERY_SLACK)
        except GalaxyError:
            continue
        for system in nearby:
            if system.id64 <= 0:
                continue
            collected.setdefault(system.id64, system)

    origin = vertices[0] if vertices else (0.0, 0.0, 0.0)
    ordered: list[tuple[float, float, SystemRef]] = []
    for system in collected.values():
        offset, along = _polyline_metrics(vertices, cumulative, system.position)
        if offset <= corridor:
            ordered.append((along, math.dist(origin, system.position), system))
    ordered.sort(key=lambda item: (item[0], item[1]))
    return [system for _, _, system in ordered]


def _order_along(
    systems: Sequence[SystemRef], *, path: Sequence[SystemRef]
) -> list[SystemRef]:
    """Order systems by their arc length along the flown polyline."""
    vertices = [system.position for system in path]
    cumulative = _cumulative_lengths(vertices)
    origin = vertices[0] if vertices else (0.0, 0.0, 0.0)
    ordered: list[tuple[float, float, SystemRef]] = []
    for system in systems:
        _offset, along = _polyline_metrics(vertices, cumulative, system.position)
        ordered.append((along, math.dist(origin, system.position), system))
    ordered.sort(key=lambda item: (item[0], item[1]))
    return [system for _, _, system in ordered]


def _cumulative_lengths(
    vertices: Sequence[tuple[float, float, float]],
) -> list[float]:
    """Distance from the first vertex to each vertex."""
    values = [0.0]
    for previous, current in zip(vertices, vertices[1:]):
        values.append(values[-1] + math.dist(previous, current))
    return values


def _sample_polyline(
    vertices: Sequence[tuple[float, float, float]], corridor: float
) -> list[SystemRef]:
    """Query points every half corridor along the route, plus both ends.

    Vertices alone leave gaps: two consecutive hops can be a full corridor
    apart, and a system in the middle of that leg is farther than a corridor
    from both ends.  Sampling the legs closes the tube.
    """
    if not vertices:
        return []
    nodes = [_query_node("start", vertices[0])]
    step = max(corridor / 2.0, 1e-6)
    for index in range(len(vertices) - 1):
        first = vertices[index]
        second = vertices[index + 1]
        leg = math.dist(first, second)
        if leg <= 0.0:
            continue
        pieces = max(1, int(math.ceil(leg / step)))
        for piece in range(pieces):
            t = piece / pieces
            nodes.append(
                _query_node(
                    f"leg {index + 1}/{piece + 1}",
                    (
                        first[0] + (second[0] - first[0]) * t,
                        first[1] + (second[1] - first[1]) * t,
                        first[2] + (second[2] - first[2]) * t,
                    ),
                )
            )
    nodes.append(_query_node("finish", vertices[-1]))
    return nodes


def _query_node(name: str, position: tuple[float, float, float]) -> SystemRef:
    """A pseudo-system used only as a search point; it is never collected."""
    return SystemRef(
        id64=-1, name=name, x=position[0], y=position[1], z=position[2]
    )


def _nearest_on_polyline(
    vertices: Sequence[tuple[float, float, float]],
    point: tuple[float, float, float],
) -> tuple[int, float, float]:
    """Segment index, fraction along it and distance for the nearest point."""
    best = (-1, 0.0, math.inf)
    for index, (first, second) in enumerate(zip(vertices, vertices[1:])):
        segment = math.dist(first, second)
        if segment <= 0.0:
            continue
        along = (
            (point[0] - first[0]) * (second[0] - first[0])
            + (point[1] - first[1]) * (second[1] - first[1])
            + (point[2] - first[2]) * (second[2] - first[2])
        ) / (segment * segment)
        along = min(1.0, max(0.0, along))
        closest = (
            first[0] + (second[0] - first[0]) * along,
            first[1] + (second[1] - first[1]) * along,
            first[2] + (second[2] - first[2]) * along,
        )
        distance = math.dist(closest, point)
        if distance < best[2]:
            best = (index, along, distance)
    return best


def _polyline_metrics(
    vertices: Sequence[tuple[float, float, float]],
    cumulative: Sequence[float],
    point: tuple[float, float, float],
) -> tuple[float, float]:
    """Distance to the polyline and the arc length up to the nearest point."""
    if len(vertices) < 2:
        origin = vertices[0] if vertices else (0.0, 0.0, 0.0)
        return math.dist(origin, point), 0.0
    index, along, distance = _nearest_on_polyline(vertices, point)
    if index < 0:
        origin = vertices[0]
        return math.dist(origin, point), 0.0
    segment = math.dist(vertices[index], vertices[index + 1])
    return distance, cumulative[index] + along * segment


#: Budget split: when the corridor has more systems than ``max_systems``, half
#: of the budget is reserved for the tail of the route, so a long route does
#: not get truncated to its first few hundred light years.
_TAIL_SHARE = 0.5
_TAIL_FRACTION = 0.2


def _sample_systems(plan: RoutePlan, limit: int) -> list[SystemRef]:
    """Pick at most ``limit`` corridor systems, keeping the route's end.

    Slicing ``plan.systems[:limit]`` would spend the whole budget on the start
    of a long route and never look at the systems the commander actually flies
    to.  Instead the systems are split at 80% of the route: half of the budget
    goes to the tail, the rest is spread evenly over the head, and any spare
    room flows back to the other group.
    """
    systems = plan.systems
    if limit <= 0:
        return []
    if len(systems) <= limit:
        return list(systems)

    vertices = [hop.system.position for hop in plan.hops]
    cumulative = _cumulative_lengths(vertices)
    total = cumulative[-1] if cumulative else 0.0
    tail_start = total * (1.0 - _TAIL_FRACTION)

    head: list[SystemRef] = []
    tail: list[SystemRef] = []
    for system in systems:
        _offset, along = _polyline_metrics(vertices, cumulative, system.position)
        if total > 0.0 and along >= tail_start:
            tail.append(system)
        else:
            head.append(system)

    tail_quota = min(len(tail), max(0, int(round(limit * _TAIL_SHARE))))
    head_quota = min(len(head), limit - tail_quota)
    tail_quota = min(len(tail), limit - head_quota)

    return _spread(head, head_quota, keep_end=False) + _spread(
        tail, tail_quota, keep_end=True
    )


def _spread(
    systems: Sequence[SystemRef], count: int, *, keep_end: bool
) -> list[SystemRef]:
    """Evenly spaced ``count`` systems; a single one is the start or the end."""
    if count <= 0:
        return []
    if count >= len(systems):
        return list(systems)
    if count == 1:
        return [systems[-1] if keep_end else systems[0]]
    step = (len(systems) - 1) / (count - 1)
    return [systems[int(round(index * step))] for index in range(count)]


def collect_candidates(
    galaxy: Galaxy,
    plan: RoutePlan,
    scorer: Scorer,
    *,
    min_probability: float = 0.0,
    max_systems: int = 250,
    progress: Progress | None = None,
    cancel: object | None = None,
) -> tuple[list[SystemCandidates], list[str]]:
    """Score every candidate body in every system of the plan."""
    results: list[SystemCandidates] = []
    notes: list[str] = []
    systems = _sample_systems(plan, max_systems)
    if len(systems) < len(plan.systems):
        notes.append(
            f"проверено {len(systems)} систем из {len(plan.systems)} — "
            "сработал лимит «Максимум систем в расчёте», конец маршрута сохранён"
        )
    total = len(systems)
    for index, system in enumerate(systems):
        _check_cancel(cancel)
        if progress:
            progress(index, total, f"Планеты {system.name}")
        try:
            bodies = galaxy.bodies(system.id64)
        except GalaxyError as exc:
            notes.append(f"{system.name}: {exc}")
            continue
        scored: list[BodyScore] = []
        for body in bodies:
            if not predicate.is_candidate(
                atmosphere=body.atmosphere,
                gravity=body.gravity,
                temperature=body.temperature,
                pressure=body.pressure,
                subtype=body.subtype or predicate.HMC_SUBTYPE,
            ):
                continue
            probability = scorer.probability(body)
            if probability < min_probability:
                continue
            scored.append(
                BodyScore(
                    body=body,
                    probability=probability,
                    tier=predicate.tier(
                        atmosphere=body.atmosphere,
                        gravity=body.gravity or 0.0,
                        temperature=body.temperature or 0.0,
                        pressure=body.pressure or 0.0,
                    ),
                )
            )
        if not scored:
            continue
        scored.sort(key=lambda item: -item.probability)
        results.append(
            SystemCandidates(
                system=system,
                bodies=scored,
                distance_from_start=math.dist(
                    plan.start.position, system.position
                ),
                jumps=_jumps_to(plan.hops, system.position),
            )
        )
    results.sort(key=lambda item: (-item.system_probability, -item.expected_finds))
    return results, notes


def _jumps_to(hops: Sequence[Hop], point: tuple[float, float, float]) -> int:
    """How many jumps are needed to reach ``point``.

    Corridor systems are not hops, so the number is not a lookup: the point is
    projected onto the hop polyline, the jumps of the legs behind the projection
    are summed, and the share of the current leg that is still ahead is scaled
    by that leg's own jump count.  A point on the first leg is one jump away,
    the last waypoint is ``plan.total_jumps`` away, and the start is zero.
    """
    if len(hops) < 2:
        return 0
    vertices = [hop.system.position for hop in hops]
    index, along, _distance = _nearest_on_polyline(vertices, point)
    if index < 0:
        return 0
    reached = sum(hop.jumps for hop in hops[: index + 1])
    if along <= 1e-9:
        return reached
    leg_jumps = hops[index + 1].jumps
    return reached + min(leg_jumps, max(1, int(math.ceil(along * leg_jumps - 1e-9))))


def _check_cancel(cancel: object | None) -> None:
    if cancel is not None and getattr(cancel, "is_set", lambda: False)():
        raise PlanCancelled("Расчёт отменён")


@dataclass(frozen=True, slots=True)
class PlanetPick:
    """One body in the route-wide top ten."""

    rank: int
    system: SystemRef
    body: Body
    probability: float
    tier: str
    distance_from_start: float
    jumps: int


def top_planets(
    results: Sequence[SystemCandidates], *, limit: int = 10
) -> list[PlanetPick]:
    """The ``limit`` bodies with the highest probability anywhere on the route.

    This is the short list the commander is meant to fly to first: one planet
    from each system is easy to pick, but the ten best planets are what actually
    decides the order of stops.
    """
    picks: list[PlanetPick] = []
    for system in results:
        for scored in system.bodies:
            picks.append(
                PlanetPick(
                    rank=0,
                    system=system.system,
                    body=scored.body,
                    probability=scored.probability,
                    tier=scored.tier,
                    distance_from_start=system.distance_from_start,
                    jumps=system.jumps,
                )
            )
    picks.sort(
        key=lambda item: (
            -item.probability,
            item.body.distance_to_arrival or math.inf,
            item.system.name,
        )
    )
    return [
        PlanetPick(
            rank=index,
            system=pick.system,
            body=pick.body,
            probability=pick.probability,
            tier=pick.tier,
            distance_from_start=pick.distance_from_start,
            jumps=pick.jumps,
        )
        for index, pick in enumerate(picks[:limit], start=1)
    ]


__all__ = [
    "BodyScore",
    "Hop",
    "PlanCancelled",
    "PlanetPick",
    "PlannerError",
    "RoutePlan",
    "RouteProgress",
    "SystemCandidates",
    "collect_candidates",
    "plan_route",
    "route_progress",
    "top_planets",
]

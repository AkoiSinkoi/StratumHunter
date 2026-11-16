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


class PlannerError(RuntimeError):
    """The route cannot be built with the given jump range."""


class PlanCancelled(RuntimeError):
    """The user pressed cancel."""


@dataclass(frozen=True, slots=True)
class Hop:
    system: SystemRef
    leg_ly: float


@dataclass
class RoutePlan:
    start: SystemRef
    end: SystemRef
    hops: list[Hop]
    systems: list[SystemRef]
    total_ly: float
    notes: list[str] = field(default_factory=list)

    @property
    def jumps(self) -> int:
        return max(0, len(self.hops) - 1)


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
        start=start,
        end=end,
        corridor=corridor,
        progress=progress,
        cancel=cancel,
    )
    if not systems:
        systems = list(path)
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
    start: SystemRef,
    end: SystemRef,
    corridor: float,
    progress: Progress | None,
    cancel: object | None,
) -> list[SystemRef]:
    """Systems within ``corridor`` of the route, ordered along it."""
    nodes: list[SystemRef] = []
    for previous, current in zip(path, path[1:]):
        nodes.append(previous)
        leg = math.dist(previous.position, current.position)
        if leg > 0.7 * corridor:
            nodes.append(
                SystemRef(
                    id64=-1,
                    name="midpoint",
                    x=(previous.x + current.x) / 2,
                    y=(previous.y + current.y) / 2,
                    z=(previous.z + current.z) / 2,
                )
            )
    nodes.append(path[-1])

    collected: dict[int, SystemRef] = {}
    total = len(nodes)
    for index, node in enumerate(nodes):
        _check_cancel(cancel)
        if progress:
            progress(index, total, f"Сбор систем у {node.name}")
        try:
            nearby = galaxy.systems_within(node.position, corridor)
        except GalaxyError:
            continue
        for system in nearby:
            if system.id64 <= 0:
                continue
            collected.setdefault(system.id64, system)

    route_a = start.position
    route_b = end.position
    ordered: list[tuple[float, SystemRef]] = []
    for system in collected.values():
        offset, along = _segment_distance(route_a, route_b, system.position)
        if offset <= corridor and -0.05 <= along <= 1.05:
            ordered.append((along, system))
    ordered.sort(key=lambda item: (item[0], math.dist(start.position, item[1].position)))
    return [system for _, system in ordered]


def _segment_distance(
    a: tuple[float, float, float],
    b: tuple[float, float, float],
    point: tuple[float, float, float],
) -> tuple[float, float]:
    """Perpendicular distance to ``a-b`` and the position along it (0..1)."""
    ab = (b[0] - a[0], b[1] - a[1], b[2] - a[2])
    length_squared = ab[0] ** 2 + ab[1] ** 2 + ab[2] ** 2
    if length_squared == 0:
        return math.dist(a, point), 0.0
    ap = (point[0] - a[0], point[1] - a[1], point[2] - a[2])
    along = (ap[0] * ab[0] + ap[1] * ab[1] + ap[2] * ab[2]) / length_squared
    clamped = min(1.0, max(0.0, along))
    closest = (
        a[0] + ab[0] * clamped,
        a[1] + ab[1] * clamped,
        a[2] + ab[2] * clamped,
    )
    return math.dist(closest, point), along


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
    jump_of = {
        hop.system.id64: index for index, hop in enumerate(plan.hops)
    }
    results: list[SystemCandidates] = []
    notes: list[str] = []
    systems = plan.systems[:max_systems]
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
                jumps=max(0, jump_of.get(system.id64, len(plan.hops) - 1)),
            )
        )
    results.sort(key=lambda item: (-item.system_probability, -item.expected_finds))
    return results, notes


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
    "SystemCandidates",
    "collect_candidates",
    "plan_route",
    "top_planets",
]

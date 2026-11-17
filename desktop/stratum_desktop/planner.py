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
from concurrent.futures import FIRST_COMPLETED, Future, ThreadPoolExecutor, wait
from dataclasses import dataclass, field
from typing import Callable, TypeVar

from . import filter as predicate
from .galaxy import Body, Galaxy, GalaxyError, RouteWaypoint, SystemRef
from .model import Scorer

Progress = Callable[[int, int, str], None]

#: Shares of the route-wide progress bar each stage owns.  The march (when the
#: plotter is unavailable) and the corridor together are the expensive part; the
#: planet lookups are the tail.  A stage reports its own ``done/total`` and
#: :func:`_staged` maps it onto its slice of the bar.
_PLAN_SHARE = (0.0, 0.45)
_CORRIDOR_SHARE = (0.45, 0.37)
_BODIES_SHARE = (0.82, 0.18)
_BAR_SCALE = 1000

#: The corridor is queried with slightly wider spheres than the tube itself,
#: because the tube is sampled in steps; the exact lateral filter then cuts the
#: over-fetch back to ``corridor``.
_QUERY_SLACK = 1.15

#: Spatial queries are independent, so several can be in flight at once.  One
#: answer takes Spansh a couple of seconds; six hides that latency without
#: turning the route into a scraper.
_PARALLEL_WORKERS = 6

_Item = TypeVar("_Item")
_Result = TypeVar("_Result")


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
    report = _staged(progress, *_PLAN_SHARE)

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
            covered = max(0.0, total_ly - remaining)
            report(
                int(round(covered)),
                max(1, int(round(total_ly))),
                f"Поиск прыжка из {here.name}",
            )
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

    return _assemble_plan(
        galaxy,
        start,
        end,
        path=path,
        hops=hops,
        corridor=corridor,
        progress=progress,
        cancel=cancel,
        total_ly=total_ly,
        notes=notes,
    )


def plan_from_waypoints(
    galaxy: Galaxy,
    waypoints: Sequence[RouteWaypoint],
    *,
    corridor: float,
    progress: Progress | None = None,
    cancel: object | None = None,
) -> RoutePlan:
    """A plan over a route somebody else already plotted.

    The Spansh plotter answers the hard half of the question -- which stars to
    charge the FSD at, and how many jumps each long leg takes -- in one request
    instead of one spatial query per jump.  Its ``jumps`` counts are the real
    ones, so ``total_jumps`` stays honest even though a leg is 300 ly long.

    Only the corridor systems are looked up here: the plotter says where to fly,
    not which high-metal worlds sit around the path.
    """
    if len(waypoints) < 2:
        raise PlannerError("Маршрутизатор вернул пустой маршрут")
    start = waypoints[0].system
    end = waypoints[-1].system
    path: list[SystemRef] = [start]
    hops: list[Hop] = [Hop(system=start, leg_ly=0.0)]
    for waypoint in waypoints[1:]:
        leg = math.dist(path[-1].position, waypoint.system.position)
        hops.append(
            Hop(system=waypoint.system, leg_ly=leg, jumps=waypoint.jumps)
        )
        path.append(waypoint.system)
    return _assemble_plan(
        galaxy,
        start,
        end,
        path=path,
        hops=hops,
        corridor=corridor,
        progress=progress,
        cancel=cancel,
    )


def _assemble_plan(
    galaxy: Galaxy,
    start: SystemRef,
    end: SystemRef,
    *,
    path: list[SystemRef],
    hops: list[Hop],
    corridor: float,
    progress: Progress | None,
    cancel: object | None,
    total_ly: float | None = None,
    notes: list[str] | None = None,
) -> RoutePlan:
    """Look up the corridor systems for an already known chain of hops."""
    systems = _corridor_systems(
        galaxy,
        path,
        corridor=corridor,
        progress=_staged(progress, *_CORRIDOR_SHARE),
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
        total_ly=total_ly if total_ly is not None else math.dist(start.position, end.position),
        notes=list(notes or []),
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

    def nearby_systems(node: SystemRef) -> list[SystemRef]:
        try:
            # The tube is sampled in steps, so the query sphere needs a little
            # slack; the exact lateral filter below cuts it back.
            return galaxy.systems_within(node.position, corridor * _QUERY_SLACK)
        except GalaxyError:
            # One unreachable node must not throw away the whole corridor.
            return []

    batches = _parallel_map(
        nodes,
        nearby_systems,
        progress=progress,
        cancel=cancel,
        message=lambda _index, node: f"Сбор систем у {node.name}",
        workers=_workers_for(galaxy),
    )

    collected: dict[int, SystemRef] = {}
    for nearby in batches:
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
    """Query points along the route, dense enough to cover the whole tube.

    Two consecutive hops can be a full corridor apart, and a system in the
    middle of that leg is farther than a corridor from both ends, so the legs
    are sampled instead of using the vertices alone.

    The spacing is not a guess: a point inside the tube is at most ``corridor``
    from the line, and at most half a step from the nearest sample along it, so
    a sphere of radius ``corridor * _QUERY_SLACK`` reaches it while
    ``step <= 2 * sqrt(radius^2 - corridor^2)``.  Sampling every half corridor
    (the old step) was more than twice as many queries as the geometry needs.
    """
    if not vertices:
        return []
    nodes = [_query_node("start", vertices[0])]
    radius = corridor * _QUERY_SLACK
    reach = math.sqrt(max(radius * radius - corridor * corridor, 0.0))
    step = max(2.0 * reach, corridor / 2.0, 1e-6)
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
    def inspect(system: SystemRef) -> tuple[list[BodyScore], str | None]:
        """Scored candidates of one system, or the reason it failed."""
        try:
            bodies = galaxy.bodies(system.id64)
        except GalaxyError as exc:
            return [], str(exc)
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
        scored.sort(key=lambda item: -item.probability)
        return scored, None

    inspected = _parallel_map(
        systems,
        inspect,
        progress=_staged(progress, *_BODIES_SHARE),
        cancel=cancel,
        message=lambda _index, system: f"Планеты {system.name}",
        workers=_workers_for(galaxy),
    )

    for system, (scored, error) in zip(systems, inspected):
        if error is not None:
            notes.append(f"{system.name}: {error}")
            continue
        if not scored:
            continue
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


def _staged(progress: Progress | None, base: float, span: float) -> Progress:
    """Map one stage's ``done/total`` onto its slice of the route-wide bar.

    Every stage would otherwise start its own bar from zero, and the page's
    single line would jump back to the left twice per calculation.  The wrapper
    reports a fraction in thousandths, so the app has one monotone number and
    the stage's own counters stay private to the planner.
    """

    def report(done: int, total: int, message: str) -> None:
        if progress is None:
            return
        share = done / total if total > 0 else 0.0
        progress(int(round((base + span * share) * _BAR_SCALE)), _BAR_SCALE, message)

    return report


def _workers_for(galaxy: object) -> int:
    """How many spatial queries may run at once for this galaxy client.

    Spansh answers in a couple of seconds and each wait is pure latency, so a
    handful of requests in flight is what makes a 13 000 ly corridor tolerable.
    The local SQLite fallback shares a single connection, so it stays serial --
    and so does every test double that does not opt in.
    """
    return _PARALLEL_WORKERS if getattr(galaxy, "thread_safe", False) else 1


def _parallel_map(
    items: Sequence[_Item],
    work: Callable[[_Item], _Result],
    *,
    progress: Progress | None,
    cancel: object | None,
    message: Callable[[int, _Item], str],
    workers: int = _PARALLEL_WORKERS,
) -> list[_Result]:
    """``work`` over ``items`` with a bounded pool; results keep their order.

    Answers arrive in whatever order the network finishes them, so each one is
    stored at the index it was asked for: the caller's ordering (route order,
    and therefore the order of the table) must not depend on latency.

    Only a bounded window is submitted, so cancelling stops quickly and a long
    corridor never queues hundreds of requests nobody will read.
    """
    total = len(items)
    if workers <= 1 or total <= 1:
        results: list[_Result] = []
        for index, item in enumerate(items):
            _check_cancel(cancel)
            results.append(work(item))
            if progress:
                progress(index + 1, total, message(index, item))
        return results

    completed: dict[int, _Result] = {}
    queue = iter(enumerate(items))
    pending: dict[Future[_Result], int] = {}
    done = 0
    pool = ThreadPoolExecutor(max_workers=workers, thread_name_prefix="stratum")
    try:

        def fill() -> None:
            while len(pending) < workers * 2:
                try:
                    index, item = next(queue)
                except StopIteration:
                    return
                if _cancel_requested(cancel):
                    return
                pending[pool.submit(work, item)] = index

        fill()
        # ``fill`` gives up on its first look when the run is already cancelled,
        # and an empty ``pending`` would then leave the loop below unentered.
        _check_cancel(cancel)
        while pending:
            _check_cancel(cancel)
            finished, _ = wait(pending, return_when=FIRST_COMPLETED)
            for future in finished:
                index = pending.pop(future)
                completed[index] = future.result()
                done += 1
                if progress:
                    progress(done, total, message(index, items[index]))
            fill()
    finally:
        # In-flight requests cannot be interrupted, but nothing queued behind
        # them should still start once the run is over.
        pool.shutdown(wait=True, cancel_futures=True)
    return [completed[index] for index in range(total)]


def _cancel_requested(cancel: object | None) -> bool:
    return cancel is not None and bool(getattr(cancel, "is_set", lambda: False)())


def _check_cancel(cancel: object | None) -> None:
    if _cancel_requested(cancel):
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

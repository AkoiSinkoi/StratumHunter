"""Route building and candidate collection.

Two route shapes live here.

The *tour* is the default one: the commander stays near the start, the app asks
the galaxy for landable high-metal worlds inside a ring two jumps wide, ranks
the systems by the summed probability of their planets, keeps the ten best and
orders them so the whole trip costs as few jumps as possible.  The bodies search
does the ring work on the server, so the search is a handful of pages instead of
thousands of spatial queries.

The *march* is the fallback for a source without a body search: a greedy walk
towards a target, collecting the corridor systems along the way.  It is kept so
the SQLite source and old saved routes still work.
"""

from __future__ import annotations

import math
import time
from collections.abc import Collection, Iterable, Sequence
from concurrent.futures import FIRST_COMPLETED, Future, ThreadPoolExecutor, wait
from dataclasses import dataclass, field
from typing import Any, Callable, TypeVar

from . import filter as predicate
from .active import VerificationStop, choose_verification_stop
from .galaxy import (
    SEARCH_MAX_PAGES,
    SEARCH_PAGE_SIZE,
    Body,
    BodyHit,
    Galaxy,
    GalaxyError,
    RouteWaypoint,
    SystemRef,
)
from .model import Scorer

Progress = Callable[[int, int, str], None]
EdgeCost = Callable[[SystemRef, SystemRef], float]

#: Shares of the tour's progress bar.  The body search owns the first part: it
#: is the only stage that talks to the network for a long time.  The jump counts
#: between the chosen stops are one greedy march per leg.
_SEARCH_SHARE = (0.0, 0.62)
_TOUR_SHARE = (0.62, 0.38)

#: Width of the searched bubble, in jumps.  Two jumps is what the commander can
#: actually fly out and back without a carrier, and it keeps the trip local.
RING_JUMPS = 2.0

#: How many systems the tour visits.
TOUR_SYSTEMS = 10

#: Safety valves: a bubble can hold thousands of landable worlds, and neither
#: the download nor the ring walk may run forever.
#:
#: The page cap is the API's own ceiling, derived rather than guessed.  Asking
#: for one page past :data:`galaxy.SEARCH_MAX_RESULTS` is answered with an empty
#: page, so a hand-written cap of sixty asked for 30 000 rows the endpoint never
#: returns and then read the refusal as "the ring ended".
_MAX_SEARCH_PAGES = SEARCH_MAX_PAGES
_MAX_RINGS = 8

#: How much the radius grows when a ring did not fill the tour.
_RADIUS_GROWTH = 1.6

#: Hard ceiling for the widened radius, in light years.
#:
#: The point of widening is to find the sparse systems just past the surveyed
#: edge, not to sweep a quarter of the galaxy: a 250 ly ring already answers
#: "is there anything within a reasonable flight of here", and anything wider
#: buries the result in irrelevant systems and risks the paging ceiling.  The
#: commander set this number.
_MAX_RADIUS_LY = 250.0

#: Wall-clock budget for the ring walk.  Quality is the point, so the budget is
#: generous: a minute of searching is fine, and the walk normally finishes far
#: sooner.  It exists so a pathological ring cannot turn the calculation into
#: the old 153 000-system crawl.
TOUR_TIME_BUDGET = 60.0

#: A leg that does not fit into one jump is counted by a greedy march through
#: the actual stars; above this many jumps the estimate is used instead.
_MARCH_LIMIT = 80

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

#: One thousand light-seconds is roughly the scale on which a body is close to
#: its arrival star; the in-system cost is normalised against it so it can be
#: added to a jump count without pretending to know the ship's real speed.
ARRIVAL_COST_SCALE = 1000.0


@dataclass(frozen=True, slots=True)
class RouteCost:
    """How a stop is valued against the travel it costs.

    ``expected_finds`` alone favours a rich system a long way out; the tour is
    local and a jump is a real interruption.  The score is expected finds per
    cost unit, where one jump costs ``jump_weight`` and one thousand light
    seconds of in-system travel costs ``arrival_weight``.  Both are dimensionless
    by design: the model has no trustworthy wall-clock estimate for either, so
    the defaults encode ordering, not minutes.
    """

    jump_weight: float = 1.0
    arrival_weight: float = 0.05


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
    #: True for a tour of the best systems around the start: ``end`` is the
    #: last stop, and the hops are the stops, not the intermediate FSD jumps.
    tour: bool = False
    #: L-5 only: an extra system outside the route where the model learns the
    #: most.  It is not a hop and never changes ``systems`` or ``total_jumps``.
    verification: VerificationStop | None = field(default=None, repr=False)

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
    #: How many commanders shared a visit through EDSM (``None`` = not asked).
    #: Filled after the route is built, because EDSM allows ~1 request/second.
    traffic: object | None = None
    #: ``SystemCandidates.traffic.summary()`` pre-rendered for the table.
    traffic_note: str = ""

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

    @property
    def arrival_ls(self) -> float:
        """Summed arrival distance of the candidate bodies, in light-seconds.

        The bodies are separate landings, so their in-system travel adds up.
        Unknown distances contribute nothing rather than a guessed average.
        """
        total = 0.0
        for scored in self.bodies:
            value = scored.body.distance_to_arrival
            if value is not None and math.isfinite(value) and value > 0.0:
                total += value
        return total

    def route_value(self, cost: RouteCost, *, jump_range: float) -> float:
        """Expected finds per jump plus in-system travel, for ranking."""
        jumps = _estimated_jumps(self.distance_from_start, jump_range)
        units = (
            1.0
            + max(0.0, cost.jump_weight) * jumps
            + max(0.0, cost.arrival_weight) * self.arrival_ls / ARRIVAL_COST_SCALE
        )
        if units <= 0.0:
            return 0.0
        return self.expected_finds / units


# --------------------------------------------------------------------------- #
# Tour: the best systems around the start
# --------------------------------------------------------------------------- #


@dataclass(frozen=True, slots=True)
class RingResult:
    """One search ring, before scoring.

    ``complete`` says the ring was read to its edge; a truncated ring still
    yields systems, but the caller has to know that more were left unread.
    """

    systems: dict[int, SystemRef]
    bodies: dict[int, list[Body]]
    complete: bool


def plan_system_tour(
    galaxy: Galaxy,
    start: SystemRef,
    jump_range: float,
    scorer: Scorer,
    *,
    min_probability: float = 0.0,
    max_systems: int = TOUR_SYSTEMS,
    route_cost: RouteCost = RouteCost(),
    ring_jumps: float = RING_JUMPS,
    #: Grow the ring radius when a ring comes back thin.
    #:
    #: On by default: past the surveyed edge `ring_jumps * jump_range` can hold
    #: one system or none, and a fixed radius would spend the whole budget reading
    #: empty space and then report "no systems in range" while a slightly wider
    #: ring had candidates.
    adaptive_radius: bool = True,
    max_rings: int = _MAX_RINGS,
    max_pages: int = _MAX_SEARCH_PAGES,
    min_sol_distance: float = 0.0,
    extended_atmospheres: bool = False,
    training_mode: bool = False,
    labelled_systems: Collection[int] = (),
    footfalled: Collection[tuple[int, str]] = (),
    #: Bodies the journal **proved free** (``WasFootfalled=False``).  The only
    #: evidence that still carries the x5 first-footfall bonus.
    free_bodies: Collection[tuple[int, str]] = (),
    #: An extra source of proof, asked **before** the strict filter runs.
    #:
    #: This exists because the filter used to run first and the date check after
    #: it: the check could only ever see bodies the filter had already kept, so
    #: on a fresh route -- where the journal knows nothing -- the strict rule
    #: dropped every body and the tour came back empty.  A resolver is asked
    #: about each candidate while the candidate is still in hand.
    #:
    #: Signature: ``(system_id, system_name, body_name) -> bool``.  The system
    #: name is passed because the source that answers (EDSM) indexes by name,
    #: not by id.  Returning ``False`` means "not proven", never "proven taken":
    #: a resolver that cannot answer must leave the body unknown rather than
    #: rule it out.
    free_resolver: "Callable[[int, str, str], bool] | None" = None,
    #: Which question the tour answers.
    #:
    #: ``True`` -- bonus hunt: offer only bodies whose x5 is proven and whose
    #: genus count is allowed.  ``False`` -- parameter survey: rank by the body's
    #: own figures, for the frontier where nobody has scanned anything and every
    #: footfall is unknown by definition.
    require_free_footfall: bool = True,
    #: Drop bodies the FSS proved have no biology at all.
    #:
    #: On by default.  The model ranks on physics, and physics does not say
    #: whether anything grows there: the top pick in `Byua Aim KT-F d12-119` was
    #: 172 K thin sulphur dioxide at p=0.846 with zero biological signals.  A body
    #: whose count is unknown is kept -- silence is not zero.
    require_biology: bool = True,
    analysed: Collection[tuple[int, str]] = (),
    sampled_bodies: Collection[str] = (),
    time_budget: float = TOUR_TIME_BUDGET,
    ask_more: Callable[[int, int], bool] | None = None,
    clock: Callable[[], float] = time.monotonic,
    progress: Progress | None = None,
    cancel: object | None = None,
) -> tuple[RoutePlan, list[SystemCandidates], list[str]]:
    """The best ``max_systems`` systems around ``start`` and the tour to fly.

    The anchor starts at the commander and walks outward: one ring is
    ``ring_jumps`` jump ranges wide, and when it yields fewer than
    ``max_systems`` systems worth visiting, the anchor moves to the farthest
    *newly found* system from the start and the next ring is built from there.
    The anchor therefore only ever moves away, and only through ground it has
    not screened yet: a ring around it reaches back as well as forward, so
    picking the farthest hit instead would walk the search back and forth
    between neighbours and never leave.

    Every system is screened once.  Rings overlap, so the same system is found
    again and again -- sometimes with more planets read than the first time --
    and a system that already lost its place in the ten must not climb back in
    on the second reading: its body list is frozen when it enters the pool.

    A system is only a stop when the first step is certain.  The galaxy-wide
    footfall flag is a journal field, not a catalogue field: Spansh rows do not
    carry it and the search endpoint ignores a ``first_footfall`` filter, so the
    catalogue alone cannot rule a stop out.  Three journal facts can: "somebody
    already landed here" (``footfalled``), "the commander already completed a
    target sample here" (``analysed``), and "the system sits inside the bubble,
    where almost everything has been visited" (``min_sol_distance``).  All three
    mean a doubtful or finished stop, and such a stop is dropped even when it is
    the most profitable system found: a route that promises a bonus and lands on
    a taken planet is worse than a shorter route.  Bodies absent from all three
    are *unknown* rather than untouched, which is why the bubble gate exists at
    all.

    ``time_budget`` bounds one stretch of the walk, not the quality.  When it
    runs out before ``max_systems`` systems are known, ``ask_more`` is called
    with ``(found, wanted)`` and a ``True`` answer buys another
    ``time_budget`` seconds and another ``max_rings`` rings of ground; the
    search then continues from where it stopped instead of ending on a short
    list.  Only a refusal (or the absence of ``ask_more``) ends the walk, and
    then the note says the budget stopped it.  A minute is the intended scale,
    and the walk normally ends long before that because it runs out of new
    systems.

    Systems are ranked by expected finds per unit of travel: a rich system
    still beats a poor one, but a long leg and a distant arrival body are paid
    for, so a slightly worse system next door can win.  The start itself is
    never a stop -- the commander is already there, and a zero-jump leg would
    only take one of the ten slots.
    The visit order is a nearest-neighbour tour polished by 2-opt over estimated
    jump counts, so the ten stops cost as few jumps as the geometry allows; the
    final legs are then counted against the real star map.
    """
    if jump_range <= 0:
        raise PlannerError("Дистанция прыжка должна быть больше нуля")
    if max_systems <= 0:
        raise PlannerError("Маршрут должен содержать хотя бы одну систему")
    if not callable(getattr(galaxy, "search_bodies", None)):
        raise PlannerError(
            "Источник данных не умеет искать тела по радиусу: облёт лучших "
            "систем строится только через Spansh API."
        )

    radius = max(1.0, ring_jumps * jump_range)
    search_stage = _staged(progress, *_SEARCH_SHARE)
    notes: list[str] = []
    systems: dict[int, SystemRef] = {}
    bodies: dict[int, list[Body]] = {}
    #: Systems the pool already holds.  The rings overlap by construction -- each
    #: one is built around the previous edge -- so a system arrives again and
    #: again, and sometimes with more planets read than the first time.  Merging
    #: those rows would let a system that lost its place in the ten climb back in
    #: on the second reading, so a system enters the pool exactly once and its
    #: body list is frozen from then on.  The same set keeps the anchor honest:
    #: the search only advances through systems it has not screened yet.
    seen: set[int] = set()
    ranked: list[SystemCandidates] = []
    anchor = start
    rings = 0
    #: Bodies the journal already reported as footfalled: a known taken planet.
    taken = {(system_id, name.casefold()) for system_id, name in footfalled}
    #: Confirmed target samples: the body is finished, not merely doubtful.
    analysed_keys = {
        (system_id, name.casefold()) for system_id, name in analysed
    }
    #: Bodies EDDN shows biology submitted on, by name.  This is a neighbour's
    #: find, not the commander's: the first footfall there is somebody else's,
    #: so the bonus is gone.  It is a name-keyed set because the EDDN lookup is
    #: per body name, not per system address.
    sampled_names = {name.casefold() for name in sampled_bodies}
    #: Bodies the journal proved free.  Only the commander's own scan can state
    #: a negative, so this is the sole evidence that the x5 bonus is still there.
    proven_free_keys = {
        (system_id, name.casefold()) for system_id, name in free_bodies
    }

    def proven_free(system_id: int, name: str, system_name: str = "") -> bool:
        if (system_id, name.casefold()) in proven_free_keys:
            return True
        # The resolver runs only when the journal has nothing to say, and only
        # for a body that is still a candidate: this is the whole point of the
        # callback, because the filter below drops bodies the resolver could
        # otherwise have saved.
        if free_resolver is None:
            return False
        try:
            answer = bool(free_resolver(system_id, system_name, name))
        except Exception:  # noqa: BLE001 - a resolver must never stop a route
            return False
        if answer:
            # Remember it, so one body is asked about once per plan even when it
            # appears in several rings.
            proven_free_keys.add((system_id, name.casefold()))
        return answer

    #: Counts for the report: why the list is shorter than the bubble suggests.
    doubtful = 0
    taken_bodies = 0
    analysed_bodies = 0
    sampled_bodies_seen = 0
    dss_bodies_seen = 0
    unproven_bodies = 0
    thin_biology = 0
    unverified = 0
    deadline = clock() + time_budget if time_budget > 0 else math.inf
    timed_out = False
    #: The route takes ``max_systems``; training mode searches one extra for
    #: the verification stop, which is never allowed into the route itself.
    wanted = max_systems + 1 if training_mode else max_systems
    #: How many rings the walk may still open.  Granting another minute also
    #: grants another stretch of ground: without it the extra time would have
    #: nothing left to read.
    ring_limit = max_rings

    while rings < ring_limit:
        rings += 1
        ring = rings
        _check_cancel(cancel)
        if clock() >= deadline:
            # Out of time with a short list.  The walk is not cut there: the
            # caller is asked whether the commander wants another minute, and a
            # yes buys one more stretch of rings.  The question is the caller's
            # business -- the planner only knows the numbers.
            if len(ranked) >= wanted or ask_more is None:
                timed_out = True
                break
            if not ask_more(len(ranked), wanted):
                timed_out = True
                break
            deadline = clock() + time_budget
            ring_limit = rings + max_rings

        def report(
            done: int, total: int, message: str, index: int = rings
        ) -> None:
            # The bar is shared by every ring, so a ring's own page counter is
            # shifted into its slice; otherwise it would restart from zero on
            # every anchor move.
            search_stage(
                (index - 1) * max_pages + done,
                ring_limit * max_pages,
                message,
            )

        found = _search_ring(
            galaxy,
            anchor,
            radius,
            max_pages=max_pages,
            report=report,
            cancel=cancel,
            deadline=deadline,
            clock=clock,
        )
        timed_out = not found.complete and clock() >= deadline
        fresh: list[SystemRef] = []
        for system_id, system in found.systems.items():
            if system_id in seen:
                continue
            seen.add(system_id)
            # A doubtful system may still anchor the walk -- it is new ground --
            # but it never becomes a stop.
            fresh.append(system)
            if min_sol_distance > 0 and system.distance_from_sol <= min_sol_distance:
                doubtful += 1
                continue
            systems[system_id] = system
            bucket = bodies.setdefault(system_id, [])
            known = {body.id64 for body in bucket}
            for body in found.bodies.get(system_id, ()):
                if body.id64 in known:
                    continue
                key = (system_id, body.name.casefold())
                if key in taken:
                    taken_bodies += 1
                    continue
                if key in analysed_keys:
                    analysed_bodies += 1
                    continue
                if body.name.casefold() in sampled_names:
                    sampled_bodies_seen += 1
                    continue
                if body.scanned_by_someone:
                    dss_bodies_seen += 1
                    continue
                # Two different questions, and the commander chooses which:
                #
                # * **bonus hunt** -- prove the x5 is still there and the FSS
                #   found an allowed number of genera; a stop costs fuel, time
                #   and a landing, so "probably" is not enough.
                # * **parameter survey** -- far from the bubble, where nobody has
                #   been, every body is unknown by definition and the strict rule
                #   would return nothing at all.  That is exactly the situation
                #   the commander flew out here for, so this mode ranks by the
                #   body's own figures and says plainly that the bonus is
                #   unverified.
                if require_free_footfall:
                    if not proven_free(system_id, body.name, system.name):
                        unproven_bodies += 1
                        continue
                    if not has_exact_biology(body.biological_signals):
                        thin_biology += 1
                        continue
                else:
                    # Survey mode filters nothing: not the footfall, not the
                    # genus count.  The commander flew past the surveyed edge on
                    # purpose, so no source can report either fact about a body
                    # here; keeping half the rule would still drop bodies for a
                    # check this mode exists to switch off.
                    unverified += 1
                bucket.append(body)
                known.add(body.id64)
        ranked = [
            item
            for item in rank_systems(
                systems,
                bodies,
                start,
                scorer,
                min_probability=min_probability,
                extended_atmospheres=extended_atmospheres,
                require_biology=require_biology,
                cost=route_cost,
                jump_range=jump_range,
            )
            if item.system.id64 != start.id64
        ]
        if len(ranked) >= wanted:
            break
        #: Widen the next ring when this one did not fill the tour.
        #:
        #: The ring width is `ring_jumps * jump_range`, sized for the bubble,
        #: where every ring holds hundreds of systems.  Measuring the ring by the
        #: systems it found is the wrong test: at the commander's current spot
        #: ring 1 found 17 systems -- above any "thin" threshold -- and only 2
        #: candidates, because most of those systems hold nothing the gate
        #: accepts.  What matters is how many stops the tour still lacks, so the
        #: radius grows whenever the ranked list is short of `wanted`.
        if adaptive_radius and len(ranked) < wanted:
            radius = min(radius * _RADIUS_GROWTH, _MAX_RADIUS_LY)
        if not found.complete:
            notes.append(
                f"Радиус {radius:.0f} св. лет от {anchor.name} прочитан не "
                f"полностью (лимит {max_pages} страниц)"
            )
        # Only a system screened for the first time may move the anchor: a
        # re-centring on known ground would search the same space again and add
        # nothing but the systems already rejected here.
        #
        # Except when the radius is being widened.  Moving the anchor outward
        # while also growing the radius covers a cone away from the commander,
        # not the space around them: measured at the current position, ring 2
        # anchored 172 ly out at radius 250 found 11 systems where the same
        # radius around the commander holds 41.  In adaptive mode the anchor
        # stays put and the growing radius does the work; `seen` already keeps
        # the overlap from re-screening a system.
        outward = _outward(start, fresh)
        if not adaptive_radius:
            if outward is None or _from_start(start, outward) <= (
                _from_start(start, anchor) + 1e-9
            ):
                notes.append(
                    f"В радиусе {radius:.0f} св. лет от {anchor.name} новых "
                    "подходящих систем нет"
                )
                break
            anchor = outward
        elif outward is None:
            notes.append(
                f"В радиусе {radius:.0f} св. лет от {anchor.name} новых "
                "подходящих систем нет"
            )
            break

    if doubtful:
        notes.append(
            f"Отброшено систем: {doubtful} — ближе {min_sol_distance:.0f} св. лет "
            "от Солнца, первый шаг не подтверждён"
        )
    if taken_bodies:
        notes.append(
            f"Отброшено планет: {taken_bodies} — первый шаг уже сделан (журнал)"
        )
    if analysed_bodies:
        notes.append(
            f"Отброшено планет: {analysed_bodies} — "
            "Stratum Tectonicas уже найден (журнал)"
        )
    if sampled_bodies_seen:
        notes.append(
            f"Отброшено планет: {sampled_bodies_seen} — "
            "биологию здесь уже сдавали (EDDN)"
        )
    if dss_bodies_seen:
        notes.append(
            f"Отброшено планет: {dss_bodies_seen} — "
            "DSS уже сделан кем-то (роды в каталоге)"
        )
    if unproven_bodies:
        notes.append(
            f"Отброшено планет: {unproven_bodies} — "
            "первый шаг не доказан свободным"
        )
    if thin_biology:
        notes.append(
            f"Отброшено планет: {thin_biology} — "
            "биологических сигналов не 2, 5, 6 или 7"
        )
    if unverified:
        notes.append(
            f"Режим поиска по параметрам: {unverified} планет без проверки "
            "первого шага — на границе он неизвестен никому"
        )
    if timed_out:
        notes.append(
            f"Поиск остановлен по лимиту времени ({time_budget:.0f} с): "
            f"найдено систем {len(ranked)} из {wanted}"
        )
    if not ranked:
        if doubtful and min_sol_distance > 0:
            raise PlannerError(
                f"В радиусе {radius:.0f} св. лет от {start.name} нет систем, где "
                "первый шаг гарантирован: всё найденное лежит ближе "
                f"{min_sol_distance:.0f} св. лет от Солнца. Перебазируйтесь за "
                f"{min_sol_distance:.0f} св. лет и повторите расчёт."
            )
        raise PlannerError(
            f"В радиусе {radius:.0f} св. лет от {start.name} не нашлось систем "
            "с подходящими планетами. Увеличьте дистанцию прыжка."
        )
    chosen = ranked[:max_systems]
    # L-5: look at the ranked tail, never at the chosen stops.  The chosen
    # stops are still the first ``max_systems`` of the same ranking; the extra
    # stop is stored beside the plan and does not enter ``systems``, ``hops``
    # or ``total_jumps``.
    verification = (
        choose_verification_stop(
            ranked[max_systems:],
            scorer,
            exclude_ids={item.system.id64 for item in chosen},
            labelled_systems=labelled_systems,
        )
        if training_mode
        else None
    )
    if verification is not None:
        notes.append(
            f"Проверочная остановка: {verification.system.name} — вне "
            "основного маршрута"
        )
    if len(chosen) < max_systems:
        notes.append(
            f"Найдено {len(chosen)} систем из {max_systems} за {rings} "
            f"{_rings_word(rings)} по {radius:.0f} св. лет"
        )

    stops = tour_order(
        start,
        [item.system for item in chosen],
        edge_cost=lambda first, second: float(
            _estimated_jumps(
                math.dist(first.position, second.position), jump_range
            )
        ),
    )
    by_id = {item.system.id64: item for item in chosen}
    legs: list[tuple[SystemRef, SystemRef]] = [(start, stops[0])]
    legs.extend(zip(stops, stops[1:]))
    counts = _parallel_map(
        legs,
        lambda pair: _leg_jumps(galaxy, pair[0], pair[1], jump_range),
        progress=_staged(progress, *_TOUR_SHARE),
        cancel=cancel,
        message=lambda _index, pair: f"Прыжки до {pair[1].name}",
        workers=_workers_for(galaxy),
    )

    hops = [Hop(system=start, leg_ly=0.0)]
    total_ly = 0.0
    reached = 0
    ordered: list[SystemCandidates] = []
    for (origin, target), jumps in zip(legs, counts):
        leg = math.dist(origin.position, target.position)
        total_ly += leg
        reached += jumps
        hops.append(Hop(system=target, leg_ly=leg, jumps=jumps))
        item = by_id[target.id64]
        # The table shows the jumps needed to reach a stop, and on a tour that
        # is the distance flown along the stops before it, not a straight line.
        item.jumps = reached
        ordered.append(item)

    plan = RoutePlan(
        start=start,
        end=ordered[-1].system,
        hops=hops,
        systems=[item.system for item in ordered],
        total_ly=total_ly,
        notes=notes,
        tour=True,
        verification=verification,
    )
    return plan, ordered, notes


def _score_bodies(
    bodies: Iterable[Body],
    scorer: Scorer,
    *,
    min_probability: float,
    extended_atmospheres: bool,
    require_biology: bool = False,
) -> list[BodyScore]:
    """Gate, score and rank the bodies of one system, most likely first.

    The tour planner and the corridor collector used to carry the same
    twenty-six lines each.  Every change to the gate or to the tiering had to be
    made twice, and the two copies could drift apart silently.

    ``require_biology`` drops a body whose biological signal count is known to be
    zero.  Without it the model ranks on physics alone, and physics does not say
    whether anything grows there: measured 2026-11-29, the top pick in
    ``Byua Aim KT-F d12-119`` was a 172 K thin-sulphur-dioxide world at p=0.846
    with **no biological signals at all** -- ideal temperature, nothing to sample.
    A body whose count is merely *unknown* is kept, because silence is not zero.
    """
    scored: list[BodyScore] = []
    for body in bodies:
        if require_biology and body.biological_signals == 0:
            continue
        if not predicate.is_candidate(
            atmosphere=body.atmosphere,
            gravity=body.gravity,
            temperature=body.temperature,
            pressure=body.pressure,
            subtype=body.subtype or predicate.HMC_SUBTYPE,
            include_extended=extended_atmospheres,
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
                    include_extended=extended_atmospheres,
                ),
            )
        )
    scored.sort(key=lambda item: -item.probability)
    return scored


def rank_systems(
    systems: dict[int, SystemRef],
    bodies: dict[int, list[Body]],
    start: SystemRef,
    scorer: Scorer,
    *,
    min_probability: float = 0.0,
    extended_atmospheres: bool = False,
    require_biology: bool = False,
    cost: RouteCost | None = None,
    jump_range: float = 20.0,
) -> list[SystemCandidates]:
    """Score every body and sort systems for the route.

    Without ``cost`` the order is the historical sum of probabilities.  The
    tour passes a :class:`RouteCost`, which discounts the sum by estimated jumps
    from the start and by the candidate bodies' arrival distances.
    """
    ranked: list[SystemCandidates] = []
    for system_id, candidates in bodies.items():
        system = systems.get(system_id)
        if system is None:
            continue
        scored = _score_bodies(
            candidates,
            scorer,
            min_probability=min_probability,
            extended_atmospheres=extended_atmospheres,
            require_biology=require_biology,
        )
        if not scored:
            continue
        ranked.append(
            SystemCandidates(
                system=system,
                bodies=scored,
                distance_from_start=math.dist(
                    start.position, system.position
                ),
                jumps=0,
            )
        )
    if cost is None:
        ranked.sort(
            key=lambda item: (
                -item.expected_finds,
                -item.system_probability,
                item.distance_from_start,
            )
        )
    else:
        # A stable secondary key keeps a tie on distance and not on dictionary
        # order: the ring walk can return the same systems in any sequence.
        ranked.sort(
            key=lambda item: (
                -item.route_value(cost, jump_range=jump_range),
                -item.expected_finds,
                -item.system_probability,
                item.distance_from_start,
            )
        )
    return ranked


def _from_start(start: SystemRef, system: SystemRef) -> float:
    return math.dist(start.position, system.position)


def _outward(start: SystemRef, systems: Iterable[SystemRef]) -> SystemRef | None:
    """The system farthest from ``start``: where the next ring is anchored."""
    return max(
        systems,
        key=lambda system: _from_start(start, system),
        default=None,
    )


def tour_order(
    start: SystemRef,
    systems: Sequence[SystemRef],
    *,
    edge_cost: EdgeCost | None = None,
) -> list[SystemRef]:
    """Visit order from ``start``: nearest neighbour, then 2-opt.

    The commander is still sitting at the start when the route is planned, so
    the order is free to change: a greedy walk is only a first guess, and 2-opt
    removes the crossings that would otherwise cost jumps.

    ``edge_cost`` lets the caller measure a leg in jumps instead of light
    years; the default remains Euclidean so a caller that only has coordinates
    keeps the old behaviour.

    Every system is visited once.  The rings overlap by design -- each one is
    built around the previous edge -- so the same system arrives twice, and a
    stop listed twice would be flown twice: a duplicate is dropped here, and the
    start is never a stop because the commander is already there.
    """
    remaining = list(
        {
            system.id64: system
            for system in systems
            if system.id64 != start.id64
        }.values()
    )
    order: list[SystemRef] = []
    here = start
    while remaining:
        def leg_key(item: int) -> tuple[float, float]:
            target = remaining[item]
            distance = math.dist(here.position, target.position)
            if edge_cost is None:
                return distance, 0.0
            # The distance is a deterministic tie-break between two systems
            # that cost the same number of jumps.
            return edge_cost(here, target), distance

        index = min(range(len(remaining)), key=leg_key)
        here = remaining.pop(index)
        order.append(here)
    return _two_opt(start, order, edge_cost=edge_cost)


def _two_opt(
    start: SystemRef,
    order: list[SystemRef],
    *,
    edge_cost: EdgeCost | None = None,
) -> list[SystemRef]:
    """Reverse segments while the path gets shorter; the start stays first."""
    nodes = [start, *order]
    best = _path_length(nodes, edge_cost=edge_cost)
    improved = True
    while improved:
        improved = False
        for first in range(len(nodes) - 2):
            for last in range(first + 2, len(nodes)):
                candidate = (
                    nodes[: first + 1]
                    + list(reversed(nodes[first + 1 : last + 1]))
                    + nodes[last + 1 :]
                )
                length = _path_length(candidate, edge_cost=edge_cost)
                if length + 1e-9 < best:
                    nodes = candidate
                    best = length
                    improved = True
    return nodes[1:]


def _path_length(
    nodes: Sequence[SystemRef], *, edge_cost: EdgeCost | None = None
) -> float:
    if edge_cost is not None:
        return sum(
            edge_cost(first, second)
            for first, second in zip(nodes, nodes[1:])
        )
    return sum(
        math.dist(first.position, second.position)
        for first, second in zip(nodes, nodes[1:])
    )


def _estimated_jumps(distance: float, jump_range: float) -> int:
    """Straight-line jump count: a lower bound, used for ranking and ordering."""
    if distance <= 0.0:
        return 0
    if jump_range <= 0.0:
        return 1
    if distance <= jump_range:
        return 1
    return max(1, int(math.ceil(distance / jump_range)))


def _leg_jumps(
    galaxy: Galaxy, start: SystemRef, end: SystemRef, jump_range: float
) -> int:
    """Jumps from ``start`` to ``end``: one, or a greedy march through stars."""
    distance = math.dist(start.position, end.position)
    if distance <= 0.0:
        return 0
    estimate = _estimated_jumps(distance, jump_range)
    if estimate == 1:
        return 1
    try:
        marched = _march_jumps(galaxy, start, end, jump_range)
    except GalaxyError:
        return estimate
    return estimate if marched is None else marched


def _march_jumps(
    galaxy: Galaxy, start: SystemRef, end: SystemRef, jump_range: float
) -> int | None:
    """Greedy jump count, or ``None`` when the march cannot reach ``end``."""
    here = start
    visited = {start.id64}
    jumps = 0
    while math.dist(here.position, end.position) > jump_range:
        if jumps >= _MARCH_LIMIT:
            return None
        reachable = [
            system
            for system in galaxy.systems_within(
                here.position, jump_range * 1.02
            )
            if system.id64 not in visited
            and math.dist(here.position, system.position)
            <= jump_range + 1e-9
        ]
        if not reachable:
            return None
        remaining = math.dist(here.position, end.position)
        best = min(
            reachable,
            key=lambda system: (
                math.dist(system.position, end.position),
                math.dist(here.position, system.position),
            ),
        )
        if math.dist(best.position, end.position) >= remaining - 1e-9:
            return None
        here = best
        visited.add(best.id64)
        jumps += 1
    return jumps + 1


def _rings_word(count: int) -> str:
    if count % 10 == 1 and count % 100 != 11:
        return "кольцо"
    if 2 <= count % 10 <= 4 and not 12 <= count % 100 <= 14:
        return "кольца"
    return "колец"


def _search_ring(
    galaxy: Galaxy,
    anchor: SystemRef,
    radius: float,
    *,
    max_pages: int,
    report: Callable[[int, int, str], None],
    cancel: object | None,
    deadline: float = math.inf,
    clock: Callable[[], float] = time.monotonic,
) -> RingResult:
    """Read one ring around ``anchor``, page by page, nearest bodies first.

    Pages are requested in batches of the same width as the rest of the
    planner's pool: the network latency dominates, and the pages are
    independent.  A short page means the ring is exhausted, so the batch after
    it is never sent.  Past ``deadline`` the ring stops where it is and reports
    itself incomplete, so one slow ring cannot eat the whole budget.
    """
    search = getattr(galaxy, "search_bodies", None)
    if not callable(search):
        raise PlannerError("Источник данных не умеет искать тела по радиусу")

    # ``clamped`` has to be asked for explicitly.  A page cut at the endpoint's
    # ten-thousand-row ceiling and a page past the end of the ring are both
    # empty, and only one of them means the walk is finished.  Fakes and older
    # sources expose ``search_bodies`` alone, so the richer call is optional.
    page_search = getattr(galaxy, "search_bodies_page", None)

    def fetch(page: int) -> tuple[list[Any], bool]:
        _check_cancel(cancel)
        if not callable(page_search):
            return (
                list(search(anchor, radius, page=page, size=SEARCH_PAGE_SIZE)),
                False,
            )
        result = page_search(anchor, radius, page=page, size=SEARCH_PAGE_SIZE)
        return list(result.hits), bool(getattr(result, "clamped", False))

    hits: list[BodyHit] = []
    page = 0
    complete = False
    while page < max_pages:
        if clock() >= deadline:
            break
        batch = list(range(page, min(page + _PARALLEL_WORKERS, max_pages)))
        chunks = _parallel_map(
            batch,
            fetch,
            progress=None,
            cancel=cancel,
            message=lambda _index, number: (
                f"Поиск тел от {anchor.name}: страница {number + 1}"
            ),
            workers=_workers_for(galaxy),
        )
        short = False
        clamped = False
        for chunk, was_clamped in chunks:
            hits.extend(chunk)
            if was_clamped:
                clamped = True
            elif len(chunk) < SEARCH_PAGE_SIZE:
                short = True
        page += len(batch)
        report(
            min(page, max_pages),
            max_pages,
            f"Поиск тел от {anchor.name}: {len(hits)} планет",
        )
        if clamped:
            # The ring is cut at the ceiling, not read to its edge: report it as
            # incomplete so the caller can say so instead of presenting a
            # truncated read as a finished ring.
            complete = False
            break
        if short:
            complete = True
            break

    systems: dict[int, SystemRef] = {}
    bodies: dict[int, list[Body]] = {}
    seen: set[int] = set()
    for hit in hits:
        system = hit.system
        if system.id64 <= 0:
            continue
        distance = math.dist(anchor.position, system.position)
        if distance > radius + 1e-6:
            continue
        systems.setdefault(system.id64, system)
        if hit.body.id64 in seen:
            continue
        seen.add(hit.body.id64)
        bodies.setdefault(system.id64, []).append(hit.body)
    return RingResult(systems=systems, bodies=bodies, complete=complete)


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
    extended_atmospheres: bool = False,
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
        scored = _score_bodies(
            bodies,
            scorer,
            min_probability=min_probability,
            extended_atmospheres=extended_atmospheres,
        )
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


def bodies_from_scans(
    scanned: Sequence[object],
    *,
    system_id64: int = 0,
    system_name: str = "",
) -> list[Body]:
    """Turn journal scans into the bodies the gate and the scorer understand.

    On the frontier the catalogue holds nothing: the commander scans 35 bodies
    and Spansh has no entry for any of them, so a route built from the catalogue
    finds no candidates at all.  The journal already carries everything the gate
    needs -- atmosphere, gravity, temperature, pressure, subtype -- so those
    bodies are scored from the scan instead.

    ``system_id64`` and ``system_name`` filter to one system when given; without
    them every scan in the journal is kept, which is what the caller wants when
    the journal covers a single system.
    """
    wanted_id = int(system_id64 or 0)
    wanted_name = str(system_name or "").strip().casefold()
    bodies: list[Body] = []
    for item in scanned:
        item_id = int(getattr(item, "system_id64", 0) or 0)
        item_name = str(getattr(item, "system_name", "") or "").strip().casefold()
        if wanted_id and item_id and item_id != wanted_id:
            continue
        if wanted_name and item_name and item_name != wanted_name:
            continue
        bodies.append(
            Body(
                id64=int(getattr(item, "body_id", 0) or 0),
                system_id64=item_id,
                name=str(getattr(item, "body_name", "") or ""),
                subtype=str(getattr(item, "subtype", "") or ""),
                atmosphere=str(getattr(item, "atmosphere", "") or ""),
                gravity=getattr(item, "gravity", None),
                temperature=getattr(item, "temperature", None),
                pressure=getattr(item, "pressure", None),
                is_landable=bool(getattr(item, "is_landable", False)),
                distance_to_arrival=getattr(item, "distance_to_arrival", None),
                radius=getattr(item, "radius", None),
                earth_masses=getattr(item, "earth_masses", None),
                volcanism=str(getattr(item, "volcanism", "") or ""),
                tidally_locked=getattr(item, "tidally_locked", None),
                terraformable=getattr(item, "terraformable", None),
                rings=tuple(getattr(item, "rings", ()) or ()),
                # The tour requires exactly two genera, so the count has to
                # survive the conversion: without it every scanned body looks
                # like "not reported" and the strict rule rejects all of them.
                biological_signals=getattr(item, "biological_signals", None),
            )
        )
    return bodies


def score_scanned_bodies(
    scanned: Sequence[object],
    scorer: Scorer,
    *,
    system: SystemRef | None = None,
    min_probability: float = 0.0,
    extended_atmospheres: bool = False,
) -> list[BodyScore]:
    """Score bodies the commander scanned, without asking the catalogue.

    This is the fallback that makes the tour usable on the frontier: same gate,
    same scorer, same tiers as a catalogue plan, but the figures come from the
    journal because nothing else has them.
    """
    bodies = bodies_from_scans(
        scanned,
        system_id64=system.id64 if system else 0,
        system_name=system.name if system else "",
    )
    return _score_bodies(
        bodies,
        scorer,
        min_probability=min_probability,
        extended_atmospheres=extended_atmospheres,
    )


#: What the app can say about the first-footfall bonus of one body.
#:
#: The bonus multiplies a find by five, and none of the three sources is
#: complete.  Spansh publishes no footfall field at all (checked across every
#: field of a body row and the detail endpoint, 2026-11-29); the journal knows
#: only the commander's own landings; EDDN publishes ``CodexEntry``, which proves
#: a sample was *sold*, not that nobody else landed.  So the answer is
#: three-valued, and only ``free`` is good enough to spend a landing on.
FOOTFALL_FREE = "free"
FOOTFALL_TAKEN = "taken"
FOOTFALL_UNKNOWN = "unknown"

FOOTFALL_TITLES: dict[str, str] = {
    FOOTFALL_FREE: "шаг свободен",
    FOOTFALL_TAKEN: "шаг занят",
    FOOTFALL_UNKNOWN: "шаг неизвестен",
}

#: The biological signal counts a body must carry -- a set, not a threshold.
#:
#: The owner's rule: two genera, or five, six or seven.  Not three, not four,
#: and not "at least two".  The numbers come from how a sample run is planned:
#: a pair is the minimum that pays for a landing, and five to seven is a full
#: body worth the stop.  Three and four fall between the two plans, so a body
#: carrying them is not offered.  ``None`` -- nobody published the count -- is
#: not a reason to assume anything: it is a skip.
ALLOWED_BIOLOGICAL_SIGNALS: frozenset[int] = frozenset({2, 5, 6, 7})

#: Kept as an alias because older call sites read this name.
REQUIRED_BIOLOGICAL_SIGNALS = 2
MINIMUM_BIOLOGICAL_SIGNALS = 2


def has_exact_biology(signals: int | None) -> bool:
    """True only when the body carries an allowed number of genera.

    Allowed means 2, 5, 6 or 7 -- the counts a planned sample run covers.  Three
    and four are rejected, so "exact" here means "in the set", not "equal to
    two".
    """
    return signals is not None and signals in ALLOWED_BIOLOGICAL_SIGNALS


def has_enough_biology(signals: int | None) -> bool:
    """Alias of :func:`has_exact_biology`, kept for the older call sites."""
    return has_exact_biology(signals)


def footfall_status(
    *,
    journal_flag: bool | None = None,
    eddn_sampled: bool = False,
) -> str:
    """Combine the sources into one answer about the first footfall.

    Order is the order of certainty:

    * the journal saying ``WasFootfalled=True`` is proof the bonus is gone;
    * an EDDN ``CodexEntry`` proves a sample was submitted there, which also
      means somebody walked the body first;
    * the journal saying ``WasFootfalled=False`` is the **only** source that
      states a negative, so it is the only one that can say "free";
    * anything else is ``unknown``: silence is not evidence.
    """
    if journal_flag is True:
        return FOOTFALL_TAKEN
    if eddn_sampled:
        return FOOTFALL_TAKEN
    if journal_flag is False:
        return FOOTFALL_FREE
    return FOOTFALL_UNKNOWN


def footfall_title(status: str) -> str:
    return FOOTFALL_TITLES.get(status, FOOTFALL_TITLES[FOOTFALL_UNKNOWN])


def system_is_worth_a_stop(statuses: Sequence[str]) -> bool:
    """True only when a body in the system is **proven** free.

    This is the owner's rule, and it is absolute: a tour stop costs fuel, time
    and a landing, and the whole point of the stop is the x5 bonus.  A system
    where every candidate is unknown is skipped, not offered as a gamble.
    """
    return any(status == FOOTFALL_FREE for status in statuses)


def body_is_offerable(status: str, biological_signals: int | None) -> bool:
    """Both conditions the owner requires, and neither is negotiable.

    * the first footfall is **proven** free, so the x5 bonus is still there;
    * the body carries **exactly two** biological genera -- not one, not three.

    Anything short of that is a half-measure: spending a stop on a body whose
    bonus may be gone, or on a body whose sample plan does not match.  There is
    no "probably" here -- if it cannot be shown, it is not offered.
    """
    return (
        status == FOOTFALL_FREE
        and has_exact_biology(biological_signals)
    )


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
    "FOOTFALL_FREE",
    "FOOTFALL_TAKEN",
    "FOOTFALL_UNKNOWN",
    "ALLOWED_BIOLOGICAL_SIGNALS",
    "MINIMUM_BIOLOGICAL_SIGNALS",
    "REQUIRED_BIOLOGICAL_SIGNALS",
    "RING_JUMPS",
    "TOUR_SYSTEMS",
    "TOUR_TIME_BUDGET",
    "BodyScore",
    "Hop",
    "PlanCancelled",
    "PlanetPick",
    "PlannerError",
    "RingResult",
    "RouteCost",
    "RoutePlan",
    "RouteProgress",
    "SystemCandidates",
    "bodies_from_scans",
    "body_is_offerable",
    "collect_candidates",
    "footfall_status",
    "footfall_title",
    "has_enough_biology",
    "has_exact_biology",
    "system_is_worth_a_stop",
    "plan_route",
    "plan_system_tour",
    "rank_systems",
    "route_progress",
    "score_scanned_bodies",
    "top_planets",
    "tour_order",
]

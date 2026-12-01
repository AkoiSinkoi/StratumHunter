"""Whether a plotted route can actually be flown on the fuel it carries.

The plotter already answers most of this: every jump it returns carries
``must_refuel`` (the tank needs filling before the next leg) and ``is_scoopable``
(the star can fill it).  What was missing is the check that the two agree.

They do not always.  A neutron star is never scoopable, so a route that says
"refuel here" at one is asking for something the game will not allow; the same
happens when a chain of neutron stars runs longer than the tank lasts.  The
commander then discovers the problem mid-flight, which is the worst possible
moment: a neutron route is chosen precisely to be long.

The report is deliberately separate from the route.  ``NeutronRoute`` says what
the plotter returned; ``FuelPlan`` says whether it is flyable, and names the
stop where it stops being flyable.  A caller can show both, and a test can
check the judgement without inventing a route.

Nothing here talks to the network.  Finding a scoopable *near* a neutron system
is a different question, answered by :mod:`stratum_desktop.frontier_safety` from
coordinates, and this module only reports the stops the plotter already listed.
"""

from __future__ import annotations

from dataclasses import dataclass

from .neutron import NeutronJump, NeutronRoute

#: How many jumps without a refuel before the report starts calling the leg
#: long.  The plotter caps a tank at ``max_fuel_per_jump``; eight jumps is the
#: point where a commander should look twice, not a hard limit.
LONG_LEG_JUMPS = 6


@dataclass(frozen=True, slots=True)
class FuelStop:
    """One jump of the route, from the fuel's point of view."""

    index: int
    name: str
    distance_ly: float
    fuel_in_tank: float
    #: The plotter says the tank must be filled before the next leg.
    needs_refuel: bool
    #: The star here can fill it.
    scoopable: bool
    #: The star here is a neutron star, so the jump out is the boosted one.
    neutron: bool

    @property
    def can_refuel_here(self) -> bool:
        return self.needs_refuel and self.scoopable

    @property
    def stranded(self) -> bool:
        """The route says "refuel" at a star that cannot be scooped."""
        return self.needs_refuel and not self.scoopable


@dataclass(frozen=True, slots=True)
class FuelPlan:
    """The fuel verdict for a whole route."""

    stops: tuple[FuelStop, ...] = ()
    #: Reasons the route cannot be flown as plotted.
    problems: tuple[str, ...] = ()
    #: Things worth showing but not fatal.
    warnings: tuple[str, ...] = ()

    @property
    def safe(self) -> bool:
        return not self.problems

    @property
    def refuel_stops(self) -> tuple[FuelStop, ...]:
        return tuple(stop for stop in self.stops if stop.can_refuel_here)

    @property
    def stranded_stops(self) -> tuple[FuelStop, ...]:
        return tuple(stop for stop in self.stops if stop.stranded)

    @property
    def longest_leg(self) -> int:
        """Jumps in the longest run without a usable refuel."""
        longest = 0
        current = 0
        for stop in self.stops:
            if stop.can_refuel_here:
                longest = max(longest, current)
                current = 0
            else:
                current += 1
        return max(longest, current)

    def summary(self) -> str:
        """One line a commander can read at a glance."""
        if not self.stops:
            return "Топливо: маршрут пуст"
        if self.problems:
            return f"Топливо: {self.problems[0]}"
        stops = len(self.refuel_stops)
        if stops:
            return f"Топливо: дозаправок по пути — {stops}"
        return "Топливо: дозаправка не требуется"


def _scoopable(jump: NeutronJump) -> bool:
    return bool(jump.is_scoopable)


def analyze(route: NeutronRoute | None) -> FuelPlan:
    """Check a plotted route for legs the ship cannot fly.

    The checks, in the order a commander would hit them:

    * a stop that says "refuel" at a star that cannot be scooped -- the route
      is not flyable, and the report names the system;
    * a run of jumps longer than :data:`LONG_LEG_JUMPS` without a usable
      refuel -- not fatal, but worth showing before the commander commits;
    * a jump that needed an FSD injection -- the plotter already flags this and
      it is repeated here so the fuel card is the single place to look.
    """
    if route is None or not route.jumps:
        return FuelPlan()

    stops = tuple(
        FuelStop(
            index=index,
            name=jump.system.name,
            distance_ly=jump.distance_ly,
            fuel_in_tank=jump.fuel_in_tank,
            needs_refuel=bool(jump.must_refuel),
            scoopable=_scoopable(jump),
            neutron=bool(jump.has_neutron),
        )
        for index, jump in enumerate(route.jumps)
    )

    problems: list[str] = []
    warnings: list[str] = []

    stranded = [stop for stop in stops if stop.stranded]
    for stop in stranded[:3]:
        problems.append(
            f"Дозаправка в «{stop.name}» невозможна: звезда не scoopable"
        )

    if route.injection_warning:
        warnings.append(
            "Маршрут требует FSD-инъекций, а они не разрешены в настройках"
        )

    plan = FuelPlan(stops=stops, problems=tuple(problems), warnings=tuple(warnings))
    if plan.longest_leg > LONG_LEG_JUMPS:
        warnings.append(
            f"Самый длинный участок без дозаправки: {plan.longest_leg} прыжков"
        )
    return FuelPlan(
        stops=stops, problems=tuple(problems), warnings=tuple(warnings)
    )


__all__ = [
    "LONG_LEG_JUMPS",
    "FuelPlan",
    "FuelStop",
    "analyze",
]

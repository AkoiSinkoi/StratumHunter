"""Offline data adapter for the Qt route-page template.

The route itself comes from the real planner through ``fake_galaxy.FakeGalaxy``:
the systems are synthetic, but every structure below is the same one the live
app builds.  Seed envelopes are the bundled real ``seed_positives.jsonl``.
"""

from __future__ import annotations

from dataclasses import dataclass, field

from stratum_desktop.learning import SeedEnvelopeSummary, load_seed, seed_envelope_summary
from stratum_desktop.model import PriorScorer
from stratum_desktop.planner import (
    PlanetPick,
    RoutePlan,
    RouteProgress,
    SystemCandidates,
    collect_candidates,
    plan_route,
    route_progress,
    top_planets,
)
from stratum_desktop.fake_galaxy import FakeGalaxy
from stratum_desktop.ships import ShipProfile, ship_profile


@dataclass(frozen=True)
class ShipOption:
    key: str
    profile: ShipProfile
    jump_range: float
    fuel: float
    fuel_capacity: float

    @property
    def label(self) -> str:
        return self.profile.name


#: Demo values only; the live app reads jump range and fuel from the journal.
SHIP_OPTIONS: tuple[ShipOption, ...] = (
    ShipOption("aspexplorer", ship_profile("aspexplorer"), 78.0, 32.0, 32.0),
    ShipOption("kraitphantom", ship_profile("kraitphantom"), 72.4, 32.0, 32.0),
    ShipOption("mandalay", ship_profile("mandalay"), 83.1, 24.0, 24.0),
    ShipOption("anaconda", ship_profile("anaconda"), 65.6, 64.0, 64.0),
    ShipOption("sidewinder", ship_profile("sidewinder"), 22.0, 8.0, 8.0),
)
DEFAULT_SHIP = SHIP_OPTIONS[0]


@dataclass
class RouteSnapshot:
    plan: RoutePlan
    results: list[SystemCandidates]
    picks: list[PlanetPick]
    seed: SeedEnvelopeSummary
    systems: list[str]
    ship: ShipOption = DEFAULT_SHIP
    jump_range: float = 15.0
    notes: list[str] = field(default_factory=list)
    #: The training switch the plan was calculated under; the verification tab
    #: needs it to tell "no stop" apart from "mode is off".
    training_mode: bool = False

    @property
    def start(self) -> str:
        return self.plan.start.name

    @property
    def end(self) -> str:
        return self.plan.end.name

    def progress(self, leg: int) -> RouteProgress:
        return route_progress(self.plan, leg)


def build_snapshot(
    jump_range: float = 15.0,
    start_name: str = "Test 0",
    end_name: str = "Test 6",
) -> RouteSnapshot:
    """Build the offline route used by the template."""
    galaxy = FakeGalaxy()
    start = galaxy.find_system(start_name)
    end = galaxy.find_system(end_name)
    if start is None or end is None:
        raise ValueError(
            f"Нет системы {start_name!r} или {end_name!r} в демо-галактике"
        )
    plan = plan_route(galaxy, start, end, jump_range)
    results, notes = collect_candidates(galaxy, plan, PriorScorer())
    picks = top_planets(results, limit=10)
    seed = seed_envelope_summary(load_seed())
    return RouteSnapshot(
        plan=plan,
        results=results,
        picks=picks,
        seed=seed,
        systems=[hop.system.name for hop in plan.hops],
        jump_range=jump_range,
        notes=notes,
    )


__all__ = [
    "DEFAULT_SHIP",
    "SHIP_OPTIONS",
    "RouteSnapshot",
    "ShipOption",
    "build_snapshot",
]

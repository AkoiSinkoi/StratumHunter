"""The neutron route: a synthetic ship profile and the plotter's answer.

The generic plotter takes an FSD model, not a hull.  These values describe a
ship whose average jump is close to the requested range; they are deliberately
calibrated from the live Sol → VY Canis Majoris route rather than copied from a
real Anaconda, because a real build needs ``Loadout`` and stage 1 must work
without reading the journal or the game process.

This module knows nothing about Tk or HTTP.  ``galaxy.generic_route`` returns
the raw ``result`` dictionary, and :func:`route_from_payload` turns it into
typed rows the screen can draw.
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Any

from .galaxy import SystemRef

#: The live calibration point: a synthetic ship with this optimal mass made a
#: first jump of 49.6 ly.  The dependency is close to linear, so the requested
#: range scales the mass directly.  This is a model, not an FSD simulation.
REFERENCE_RANGE = 49.6
REFERENCE_OPTIMAL_MASS = 1600.0
#: The base mass and tank the reference ship carried.  They matter because the
#: requested range is only reachable at a particular total mass: the same FSD
#: covers less distance when the ship is heavier, so a profile built for the
#: wrong mass asks the plotter for jumps the ship cannot make.
REFERENCE_BASE_MASS = 400.0
REFERENCE_TANK = 32.0

#: ``optimal_mass`` per light year per tonne of (base + tank).  Derived from the
#: reference point rather than hard-coded, so the calibration stays in one place.
_OPTIMAL_MASS_PER_LY_TONNE = (
    REFERENCE_OPTIMAL_MASS
    / (REFERENCE_BASE_MASS + REFERENCE_TANK)
    / REFERENCE_RANGE
)

MIN_RANGE_LY = 1.0
MAX_RANGE_LY = 200.0


class NeutronRouteError(ValueError):
    """The plotter answered, but the answer cannot be drawn as a route."""


@dataclass(frozen=True, slots=True)
class ShipProfile:
    """The generic plotter's ship model, with the live-calibrated defaults."""

    fuel_power: float = 2.5
    fuel_multiplier: float = 0.012
    optimal_mass: float = 1600.0
    base_mass: float = 400.0
    tank_size: float = 32.0
    internal_tank_size: float = 0.63
    reserve_size: float = 0.5
    max_fuel_per_jump: float = 8.0
    range_boost: float = 0.0
    cargo: int = 0
    supercharge_multiplier: float = 4.0


def profile_for_range(
    range_ly: float,
    *,
    cargo: int = 0,
    unladen_mass: float | None = None,
    tank_size: float | None = None,
) -> ShipProfile:
    """A ship model whose first jump is about ``range_ly`` light years.

    The value is clamped by rejection rather than silently: a route built for a
    negative range is a mistake the commander should see, not a route that
    quietly starts at 1 ly.

    ``unladen_mass`` and ``tank_size`` come from the journal's ``Loadout`` and
    decide the base mass the plotter works from.  Leaving them out keeps the
    reference calibration -- which is what shipped before the masses were read,
    and what made a loaded ship get an unladen route: ``MaxJumpRange`` is the
    empty-hold figure, so a full hold makes every jump shorter than the plan.

    ``cargo`` is passed through unchanged: it is the weight the plotter must add
    on top of the base mass, and asking it to route a loaded ship while telling
    it the hold is empty is exactly the mistake this parameter exists to stop.
    """
    if isinstance(range_ly, bool) or not isinstance(range_ly, (int, float)):
        raise ValueError("Дистанция прыжка должна быть числом от 1 до 200 св. лет")
    value = float(range_ly)
    if not math.isfinite(value):
        raise ValueError("Дистанция прыжка должна быть числом от 1 до 200 св. лет")
    if not MIN_RANGE_LY <= value <= MAX_RANGE_LY:
        raise ValueError("Дистанция прыжка должна быть от 1 до 200 св. лет")

    base_mass = _usable_mass(unladen_mass, REFERENCE_BASE_MASS)
    tank = _usable_mass(tank_size, REFERENCE_TANK)
    hold = max(0, int(cargo or 0))
    return ShipProfile(
        # The requested range is the distance at this hull and tank, so the
        # optimal mass has to grow with both.  The reference point is the only
        # calibration the module has, and it is reused rather than re-guessed.
        optimal_mass=value * (base_mass + tank) * _OPTIMAL_MASS_PER_LY_TONNE,
        base_mass=base_mass,
        tank_size=tank,
        cargo=hold,
    )


def _usable_mass(value: object, fallback: float) -> float:
    """A positive finite mass, or the reference fallback.

    ``Loadout`` omits these fields on some builds and writes ``0`` on others,
    and a zero mass would divide the distance model by nothing.  A fallback is
    honest here because the profile is a model, not a measurement.
    """
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return fallback
    number = float(value)
    if not math.isfinite(number) or number <= 0:
        return fallback
    return number


@dataclass(frozen=True, slots=True)
class NeutronJump:
    system: SystemRef
    distance_ly: float
    distance_left_ly: float
    fuel_in_tank: float
    fuel_used: float
    has_neutron: bool
    is_scoopable: bool
    must_refuel: bool
    must_inject: bool


@dataclass(frozen=True, slots=True)
class NeutronRoute:
    start: SystemRef
    end: SystemRef
    jumps: tuple[NeutronJump, ...]
    total_ly: float
    total_jumps: int
    neutron_count: int
    refuel_count: int

    @property
    def injection_warning(self) -> bool:
        """True when the plotter needed injections the mode said it would not."""
        return any(jump.must_inject for jump in self.jumps)


def route_from_payload(
    payload: Any, destination_id64: int
) -> NeutronRoute:
    """Parse the generic plotter's ``result`` object into a route.

    A route is only accepted when it has a start, at least one jump and ends at
    the requested destination.  Rows without coordinates are skipped, but the
    resulting route must still have two endpoints; a short answer is refused
    rather than drawn as a route that quietly stops in deep space.
    """
    if not isinstance(payload, dict):
        raise NeutronRouteError("Spansh вернул пустой маршрут")
    rows = payload.get("jumps")
    if not isinstance(rows, list) or not rows:
        raise NeutronRouteError("Spansh вернул пустой маршрут")

    jumps: list[NeutronJump] = []
    for item in rows:
        if not isinstance(item, dict):
            continue
        system = _system_from_jump(item)
        if system is None:
            continue
        jumps.append(
            NeutronJump(
                system=system,
                distance_ly=_as_float(item.get("distance")) or 0.0,
                distance_left_ly=_as_float(item.get("distance_left")) or 0.0,
                fuel_in_tank=_as_float(item.get("fuel_in_tank")) or 0.0,
                fuel_used=_as_float(item.get("fuel_used")) or 0.0,
                has_neutron=_as_bool(
                    item.get("has_neutron", item.get("neutron_star"))
                ),
                is_scoopable=_as_bool(item.get("is_scoopable")),
                must_refuel=_as_bool(item.get("must_refuel")),
                must_inject=_as_bool(item.get("must_inject")),
            )
        )

    if len(jumps) < 2:
        raise NeutronRouteError("Spansh вернул меньше двух точек маршрута")
    if jumps[-1].system.id64 != destination_id64:
        raise NeutronRouteError("Spansh вернул маршрут не до цели")

    # The first row is the start; its own ``distance`` is not a jump made.
    total_ly = sum(jump.distance_ly for jump in jumps[1:])
    return NeutronRoute(
        start=jumps[0].system,
        end=jumps[-1].system,
        jumps=tuple(jumps),
        total_ly=total_ly,
        total_jumps=len(jumps) - 1,
        neutron_count=sum(1 for jump in jumps if jump.has_neutron),
        refuel_count=sum(1 for jump in jumps if jump.must_refuel),
    )


def _system_from_jump(item: dict[str, Any]) -> SystemRef | None:
    id64 = _as_int(item.get("id64"))
    name = item.get("name") or item.get("system")
    x = _as_float(item.get("x"))
    y = _as_float(item.get("y"))
    z = _as_float(item.get("z"))
    if id64 is None or id64 <= 0 or not isinstance(name, str) or not name.strip():
        return None
    if x is None or y is None or z is None:
        return None
    return SystemRef(id64=id64, name=name.strip(), x=x, y=y, z=z)


def _as_int(value: Any) -> int | None:
    if value is None or isinstance(value, bool):
        return None
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


def _as_float(value: Any) -> float | None:
    if value is None or isinstance(value, bool):
        return None
    try:
        result = float(value)
    except (TypeError, ValueError):
        return None
    return result if math.isfinite(result) else None


def _as_bool(value: Any) -> bool:
    if isinstance(value, bool):
        return value
    if isinstance(value, (int, float)) and value in (0, 1):
        return bool(value)
    if isinstance(value, str):
        lowered = value.strip().casefold()
        if lowered in {"true", "1", "yes"}:
            return True
        if lowered in {"false", "0", "no", ""}:
            return False
    return False


__all__ = [
    "MAX_RANGE_LY",
    "MIN_RANGE_LY",
    "NeutronJump",
    "NeutronRoute",
    "NeutronRouteError",
    "REFERENCE_OPTIMAL_MASS",
    "REFERENCE_RANGE",
    "ShipProfile",
    "profile_for_range",
    "route_from_payload",
]

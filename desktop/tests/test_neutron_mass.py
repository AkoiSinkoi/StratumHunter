"""A route must be plotted for the ship that will fly it, not an empty one.

``MaxJumpRange`` is the unladen figure: the same FSD covers less distance with a
full hold, so a route built from that number alone asks for jumps the ship
cannot make once loaded.  The plotter is told the real masses instead:

* ``unladen_mass`` from ``Loadout`` becomes the base mass;
* ``cargo`` is passed through so the plotter adds it;
* ``tank_size`` comes from ``FuelCapacity``;
* ``optimal_mass`` is recomputed for that hull, so the requested range stays the
  distance the ship actually gets when empty.

The last point is what makes the model honest: keeping the reference optimal
mass for a heavy ship would make every jump several times shorter than reality
and produce a needlessly long route.
"""

from __future__ import annotations

import math

import pytest

from stratum_desktop.neutron import (
    REFERENCE_BASE_MASS,
    REFERENCE_OPTIMAL_MASS,
    REFERENCE_RANGE,
    REFERENCE_TANK,
    profile_for_range,
)


#: The plotter's own fuel curve, used here only to turn a profile back into a
#: distance so the test checks the property that matters instead of a constant.
def _distance(profile) -> float:
    k = (profile.max_fuel_per_jump / profile.fuel_multiplier) ** (
        1 / profile.fuel_power
    )
    mass = profile.base_mass + profile.tank_size + profile.cargo
    return profile.optimal_mass / mass * k


# --------------------------------------------------------------------------- #
# The reference point is preserved
# --------------------------------------------------------------------------- #


def test_the_reference_calibration_still_holds() -> None:
    # Without journal masses the profile must behave exactly as before: this is
    # the same synthetic ship the module was calibrated against.
    profile = profile_for_range(REFERENCE_RANGE)

    assert profile.optimal_mass == pytest.approx(REFERENCE_OPTIMAL_MASS)
    assert profile.base_mass == REFERENCE_BASE_MASS
    assert profile.tank_size == REFERENCE_TANK
    assert profile.cargo == 0
    assert _distance(profile) == pytest.approx(REFERENCE_RANGE, rel=0.01)


def test_a_heavy_empty_ship_still_gets_the_requested_range() -> None:
    # The whole point of recomputing the optimal mass: a 1000 t hull must reach
    # the range the commander asked for, not a fraction of it.
    profile = profile_for_range(REFERENCE_RANGE, unladen_mass=1000.0, tank_size=32.0)

    assert profile.base_mass == 1000.0
    assert profile.optimal_mass > REFERENCE_OPTIMAL_MASS
    assert _distance(profile) == pytest.approx(REFERENCE_RANGE, rel=0.01)


def test_the_optimal_mass_scales_with_the_hull() -> None:
    light = profile_for_range(49.6, unladen_mass=400.0, tank_size=32.0)
    heavy = profile_for_range(49.6, unladen_mass=1200.0, tank_size=32.0)

    # Three times the bare hull needs about three times the optimal mass to
    # carry the same distance.
    assert heavy.optimal_mass == pytest.approx(light.optimal_mass * 3, rel=0.05)


# --------------------------------------------------------------------------- #
# Cargo shortens every jump
# --------------------------------------------------------------------------- #


def test_a_full_hold_shortens_the_jump() -> None:
    empty = profile_for_range(49.6, cargo=0, unladen_mass=1000.0, tank_size=32.0)
    loaded = profile_for_range(49.6, cargo=100, unladen_mass=1000.0, tank_size=32.0)

    # Same ship, same FSD: only the hold differs.
    assert loaded.optimal_mass == pytest.approx(empty.optimal_mass)
    assert _distance(loaded) < _distance(empty)
    assert _distance(loaded) == pytest.approx(45.5, rel=0.05)


def test_cargo_is_passed_through_untouched() -> None:
    profile = profile_for_range(49.6, cargo=64)

    assert profile.cargo == 64


def test_negative_cargo_is_clamped_to_zero() -> None:
    # A negative hold would make the ship lighter than empty, which cannot be.
    assert profile_for_range(49.6, cargo=-10).cargo == 0


# --------------------------------------------------------------------------- #
# Missing journal data falls back instead of dividing by zero
# --------------------------------------------------------------------------- #


@pytest.mark.parametrize("value", (None, 0, 0.0, -5.0, float("nan"), float("inf")))
def test_an_unusable_mass_falls_back_to_the_reference(value: object) -> None:
    profile = profile_for_range(49.6, unladen_mass=value)

    assert profile.base_mass == REFERENCE_BASE_MASS
    assert math.isfinite(profile.optimal_mass)


@pytest.mark.parametrize("value", (None, 0, -1.0, float("nan")))
def test_an_unusable_tank_falls_back_to_the_reference(value: object) -> None:
    profile = profile_for_range(49.6, tank_size=value)

    assert profile.tank_size == REFERENCE_TANK


def test_the_range_argument_is_still_validated() -> None:
    for bad in (0.0, 500.0, -1.0, float("nan")):
        with pytest.raises(ValueError):
            profile_for_range(bad)

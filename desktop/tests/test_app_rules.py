"""The rules the window states before it spends the commander's evening.

A *start* system inside 3000 ly of Sol is refused: almost every planet there has
already been visited, so the find comes without the first-footfall bonus, and the
tour promises the bonus at every stop.  A doubtful route is not offered at all --
a short route with a sure bonus beats a long one that lands on taken planets.
"""

from __future__ import annotations

from stratum_desktop.bubble import (
    MIN_TARGET_DISTANCE_FROM_SOL,
    bubble_warning,
)
from stratum_desktop.galaxy import SystemRef


def system(name: str, distance: float) -> SystemRef:
    # Put the system on the x axis: distance_from_sol is then exactly x.
    return SystemRef(id64=hash(name) & 0x7FFF, name=name, x=distance, y=0.0, z=0.0)


def test_the_rule_is_three_thousand_light_years() -> None:
    assert MIN_TARGET_DISTANCE_FROM_SOL == 3000.0


def test_a_near_system_is_refused_with_an_explanation() -> None:
    warning = bubble_warning(system("Sol", 0.0))

    assert "3000" in warning
    assert "первый шаг" in warning
    # The refusal has to say what to do instead: move the start outward.
    assert "Перебазируйтесь" in warning
    # And why there is no weaker route on offer.
    assert "не построен" in warning


def test_a_system_just_inside_the_limit_is_refused() -> None:
    assert bubble_warning(system("Edge", 2999.9))


def test_the_boundary_itself_is_still_inside() -> None:
    # "More than 3000" is strict; 3000.0 exactly is still the bubble's edge.
    assert bubble_warning(system("Exactly", 3000.0))


def test_a_far_system_is_silent() -> None:
    assert bubble_warning(system("Far", 3000.1)) == ""
    assert bubble_warning(system("Sagittarius A*", 25899.0)) == ""

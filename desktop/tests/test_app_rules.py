"""The rules the window enforces before it spends the commander's evening.

The hard rule of the project: a *target* system must be more than 3000 ly from
Sol (the centre of the bubble).  A route through the bubble would produce
percentages for a region the model was never trained on, so the app refuses it
instead of quietly answering.
"""

from __future__ import annotations

import pytest

from stratum_desktop.app import (
    MIN_TARGET_DISTANCE_FROM_SOL,
    ensure_target_beyond_bubble,
)
from stratum_desktop.galaxy import SystemRef
from stratum_desktop.planner import PlannerError


def system(name: str, distance: float) -> SystemRef:
    # Put the system on the x axis: distance_from_sol is then exactly x.
    return SystemRef(id64=hash(name) & 0x7FFF, name=name, x=distance, y=0.0, z=0.0)


def test_the_rule_is_three_thousand_light_years() -> None:
    assert MIN_TARGET_DISTANCE_FROM_SOL == 3000.0


def test_a_near_target_is_refused() -> None:
    with pytest.raises(PlannerError) as caught:
        ensure_target_beyond_bubble(system("Sol", 0.0))

    assert "3000" in str(caught.value)


def test_a_target_just_inside_the_limit_is_refused() -> None:
    with pytest.raises(PlannerError):
        ensure_target_beyond_bubble(system("Edge", 2999.9))


def test_the_boundary_itself_is_not_enough() -> None:
    # "More than 3000" is strict; 3000.0 exactly is still the bubble's edge.
    with pytest.raises(PlannerError):
        ensure_target_beyond_bubble(system("Exactly", 3000.0))


def test_a_far_target_passes() -> None:
    ensure_target_beyond_bubble(system("Far", 3000.1))
    ensure_target_beyond_bubble(system("Sagittarius A*", 25899.0))

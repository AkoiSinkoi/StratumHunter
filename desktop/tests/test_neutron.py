"""The neutron route payload: two endpoints, counted jumps, honest failures."""

from __future__ import annotations

import pytest

from stratum_desktop.neutron import (
    NeutronRouteError,
    profile_for_range,
    route_from_payload,
)


def row(
    id64: int,
    name: str,
    *,
    x: float = 0.0,
    distance: float = 0.0,
    distance_left: float = 0.0,
    has_neutron: bool = False,
    must_refuel: bool = False,
    must_inject: bool = False,
) -> dict[str, object]:
    return {
        "id64": id64,
        "name": name,
        "x": x,
        "y": 0.0,
        "z": 0.0,
        "distance": distance,
        "distance_left": distance_left,
        "fuel_in_tank": 32.0,
        "fuel_used": 4.0,
        "has_neutron": has_neutron,
        "is_scoopable": True,
        "must_refuel": must_refuel,
        "must_inject": must_inject,
    }


def payload(*rows: dict[str, object]) -> dict[str, object]:
    return {"jumps": list(rows)}


def test_two_jumps_from_three_rows() -> None:
    route = route_from_payload(
        payload(
            row(1, "Sol"),
            row(2, "Neutron", x=50.0, distance=50.0, has_neutron=True),
            row(3, "Target", x=120.0, distance=70.0, must_refuel=True),
        ),
        3,
    )

    assert route.total_jumps == 2
    assert route.start.name == "Sol"
    assert route.end.name == "Target"
    assert [jump.system.name for jump in route.jumps] == [
        "Sol",
        "Neutron",
        "Target",
    ]


def test_total_distance_does_not_count_the_start_row() -> None:
    route = route_from_payload(
        payload(
            row(1, "Sol", distance=999.0),
            row(2, "Next", distance=40.0),
            row(3, "Target", distance=60.0),
        ),
        3,
    )

    assert route.total_ly == pytest.approx(100.0)


def test_a_route_to_another_destination_is_refused() -> None:
    with pytest.raises(NeutronRouteError, match="не до цели"):
        route_from_payload(
            payload(row(1, "Sol"), row(2, "Elsewhere", distance=10.0)), 3
        )


def test_empty_or_short_routes_are_errors() -> None:
    with pytest.raises(NeutronRouteError, match="пустой"):
        route_from_payload({}, 2)
    with pytest.raises(NeutronRouteError, match="пустой"):
        route_from_payload({"jumps": []}, 2)
    with pytest.raises(NeutronRouteError, match="меньше двух"):
        route_from_payload(payload(row(1, "Sol")), 1)


def test_rows_without_coordinates_are_skipped() -> None:
    broken = row(2, "Broken", distance=10.0)
    del broken["x"]
    route = route_from_payload(
        payload(row(1, "Sol"), broken, row(3, "Target", distance=10.0)), 3
    )

    assert route.total_jumps == 1
    assert [jump.system.name for jump in route.jumps] == ["Sol", "Target"]


def test_neutron_and_refuel_counts_follow_the_flags() -> None:
    route = route_from_payload(
        payload(
            row(1, "Sol"),
            row(2, "N1", distance=10.0, has_neutron=True, must_refuel=True),
            row(3, "N2", distance=10.0, has_neutron=True),
            row(4, "Target", distance=10.0),
        ),
        4,
    )

    assert route.neutron_count == 2
    assert route.refuel_count == 1


def test_must_inject_is_not_lost() -> None:
    route = route_from_payload(
        payload(
            row(1, "Sol"),
            row(2, "Boost", distance=10.0, must_inject=True),
        ),
        2,
    )

    assert route.jumps[1].must_inject is True
    assert route.injection_warning is True


def test_profile_is_calibrated_and_monotonic() -> None:
    assert profile_for_range(49.6).optimal_mass == pytest.approx(1600.0, rel=1e-9)
    assert (
        profile_for_range(78.0).optimal_mass
        > profile_for_range(50.0).optimal_mass
        > profile_for_range(20.0).optimal_mass
    )


@pytest.mark.parametrize("value", [0, -1, 201, float("nan"), float("inf")])
def test_profile_refuses_impossible_ranges(value: float) -> None:
    with pytest.raises(ValueError, match="от 1 до 200"):
        profile_for_range(value)

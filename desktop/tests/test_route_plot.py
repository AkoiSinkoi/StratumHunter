"""The plotted route: it is a job, it takes form data, and it is cached.

Spansh's plotter is the reason a 13 000 ly trip costs 75 jumps instead of 170,
so the two things that are easy to get wrong are pinned here: the endpoint takes
a *form* body (JSON is silently ignored and answered with "from, to and range
are required"), and the answer arrives later, under ``/api/results/{job}``.
"""

from __future__ import annotations

import threading
from collections.abc import Callable
from pathlib import Path
from urllib.parse import parse_qs

import httpx
import pytest

from stratum_desktop.galaxy import (
    ApiGalaxy,
    DiskCache,
    GalaxyError,
    RouteWaypoint,
    SystemRef,
)
from stratum_desktop.planner import plan_from_waypoints

ROUTE_PATH = "/api/route"
RESULT_PATH = "/api/results/abc"


def _plotted() -> dict[str, object]:
    """A three-waypoint route, shaped like the real ``result`` object."""
    return {
        "job": "abc",
        "status": "ok",
        "result": {
            "total_jumps": 5,
            "system_jumps": [
                {
                    "system": "Brestla",
                    "id64": 1,
                    "x": 0.0,
                    "y": 0.0,
                    "z": 0.0,
                    "jumps": 0,
                    "neutron_star": False,
                },
                {
                    "system": "Neutron",
                    "id64": 2,
                    "x": 100.0,
                    "y": 0.0,
                    "z": 0.0,
                    "jumps": 1,
                    "neutron_star": True,
                },
                {
                    "system": "Pueloe FF-A e84",
                    "id64": 3,
                    "x": 300.0,
                    "y": 0.0,
                    "z": 0.0,
                    "jumps": 4,
                    "neutron_star": False,
                },
            ],
        },
    }


def _api(
    handler: Callable[[httpx.Request], httpx.Response],
    *,
    cache: DiskCache | None = None,
) -> tuple[ApiGalaxy, list[httpx.Request], httpx.Client]:
    calls: list[httpx.Request] = []

    def recording(request: httpx.Request) -> httpx.Response:
        calls.append(request)
        return handler(request)

    client = httpx.Client(transport=httpx.MockTransport(recording))
    return ApiGalaxy(client=client, cache=cache), calls, client


def _job_then_plot(request: httpx.Request) -> httpx.Response:
    if request.url.path == ROUTE_PATH:
        return httpx.Response(202, json={"job": "abc", "status": "queued"})
    return httpx.Response(200, json=_plotted())


def test_plot_route_posts_the_form_the_site_expects() -> None:
    seen: dict[str, list[str]] = {}

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == ROUTE_PATH:
            seen.update(parse_qs(request.content.decode("utf-8")))
        return _job_then_plot(request)

    galaxy, _calls, client = _api(handler)
    try:
        galaxy.plot_route("Brestla", "Pueloe FF-A e84", 78.0, poll_interval=0.0)
    finally:
        client.close()

    # A JSON body would arrive empty here, and Spansh would answer "from, to
    # and range are required" -- the mistake this test exists to catch.
    assert seen["from"] == ["Brestla"]
    assert seen["to"] == ["Pueloe FF-A e84"]
    assert seen["range"] == ["78"]
    assert seen["efficiency"] == ["60"]
    assert seen["use_supercharge"] == ["1"]


def test_plot_route_polls_until_the_job_is_ready() -> None:
    polls = {"count": 0}

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == ROUTE_PATH:
            return httpx.Response(202, json={"job": "abc", "status": "queued"})
        polls["count"] += 1
        if polls["count"] == 1:
            return httpx.Response(202, json={"status": "queued"})
        return httpx.Response(200, json=_plotted())

    galaxy, _calls, client = _api(handler)
    try:
        waypoints = galaxy.plot_route(
            "Brestla", "Pueloe FF-A e84", 78.0, poll_interval=0.0
        )
    finally:
        client.close()

    assert polls["count"] == 2
    assert waypoints is not None
    assert [item.system.name for item in waypoints] == [
        "Brestla",
        "Neutron",
        "Pueloe FF-A e84",
    ]
    assert [item.jumps for item in waypoints] == [0, 1, 4]
    assert [item.neutron_star for item in waypoints] == [False, True, False]


def test_plot_route_is_cached(tmp_path: Path) -> None:
    galaxy, calls, client = _api(_job_then_plot, cache=DiskCache(tmp_path))
    try:
        first = galaxy.plot_route("Brestla", "Pueloe FF-A e84", 78.0, poll_interval=0.0)
        made = len(calls)
        second = galaxy.plot_route("Brestla", "Pueloe FF-A e84", 78.0, poll_interval=0.0)
    finally:
        client.close()

    assert first is not None and second is not None
    assert len(second) == len(first)
    # A plot costs Spansh a minute of CPU, so the second identical request must
    # not leave the machine at all.
    assert len(calls) == made


def test_plot_route_falls_back_when_the_plotter_is_down() -> None:
    galaxy, _calls, client = _api(lambda _request: httpx.Response(500, json={}))
    try:
        assert galaxy.plot_route("A", "B", 78.0, poll_interval=0.0) is None
    finally:
        client.close()


def test_plot_route_stops_polling_when_cancelled() -> None:
    cancel = threading.Event()
    cancel.set()
    galaxy, calls, client = _api(_job_then_plot)
    try:
        assert (
            galaxy.plot_route("A", "B", 78.0, cancel=cancel, poll_interval=0.0)
            is None
        )
    finally:
        client.close()
    # The job was submitted, but the results were never read.
    assert [request.url.path for request in calls] == [ROUTE_PATH]


def test_plot_route_reports_a_timeout() -> None:
    galaxy, _calls, client = _api(
        lambda _request: httpx.Response(202, json={"job": "abc", "status": "queued"})
    )
    try:
        with pytest.raises(GalaxyError, match="не построил маршрут"):
            galaxy.plot_route("A", "B", 78.0, timeout=0.0, poll_interval=0.0)
    finally:
        client.close()


# --------------------------------------------------------------------------- #
# Turning waypoints into a plan
# --------------------------------------------------------------------------- #


class _WaypointGalaxy:
    """Just enough galaxy for the corridor lookup."""

    def __init__(self, systems: list[SystemRef]) -> None:
        self._systems = systems

    def describe(self) -> str:
        return "waypoints"

    def close(self) -> None:
        pass

    def find_system(self, name: str) -> SystemRef | None:
        return next(
            (item for item in self._systems if item.name.casefold() == name.casefold()),
            None,
        )

    def suggest_systems(self, prefix: str, limit: int = 8) -> list[str]:
        return []

    def systems_within(
        self, point: tuple[float, float, float], radius_ly: float
    ) -> list[SystemRef]:
        return list(self._systems)

    def bodies(self, system_id64: int) -> list[object]:
        return []


def test_plan_from_waypoints_keeps_the_plotted_jump_counts() -> None:
    waypoints = [
        RouteWaypoint(system=SystemRef(1, "Brestla", 0.0, 0.0, 0.0)),
        RouteWaypoint(
            system=SystemRef(2, "Neutron", 100.0, 0.0, 0.0),
            jumps=1,
            neutron_star=True,
        ),
        RouteWaypoint(
            system=SystemRef(3, "Pueloe FF-A e84", 300.0, 0.0, 0.0), jumps=4
        ),
    ]
    galaxy = _WaypointGalaxy([item.system for item in waypoints])

    plan = plan_from_waypoints(galaxy, waypoints, corridor=20.0)  # type: ignore[arg-type]

    # The plotter's own counts, not one jump per hundred light years.
    assert plan.total_jumps == 5
    assert [hop.system.name for hop in plan.hops] == [
        "Brestla",
        "Neutron",
        "Pueloe FF-A e84",
    ]
    assert [round(hop.leg_ly) for hop in plan.hops] == [0, 100, 200]
    assert len(plan.systems) == 3


def test_plan_from_waypoints_needs_two_stops() -> None:
    galaxy = _WaypointGalaxy([])
    with pytest.raises(Exception):
        plan_from_waypoints(
            galaxy,  # type: ignore[arg-type]
            [RouteWaypoint(system=SystemRef(1, "Brestla", 0.0, 0.0, 0.0))],
            corridor=20.0,
        )

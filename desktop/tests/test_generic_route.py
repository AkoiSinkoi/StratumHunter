"""The generic plotter: a form body, a job, and no silent fallback."""

from __future__ import annotations

import threading
from collections.abc import Callable
from pathlib import Path
from urllib.parse import parse_qs

import httpx
import pytest

from stratum_desktop.galaxy import ApiGalaxy, DiskCache, GalaxyError
from stratum_desktop.modes import RouteOptions
from stratum_desktop.neutron import ShipProfile

ROUTE_PATH = "/api/generic/route"
RESULT_PATH = "/api/results/abc"


def _result() -> dict[str, object]:
    return {
        "jumps": [
            {
                "id64": 1,
                "name": "Sol",
                "x": 0.0,
                "y": 0.0,
                "z": 0.0,
                "distance": 0.0,
            },
            {
                "id64": 2,
                "name": "Target",
                "x": 50.0,
                "y": 0.0,
                "z": 0.0,
                "distance": 50.0,
            },
        ]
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


def _job_then_result(request: httpx.Request) -> httpx.Response:
    if request.url.path == ROUTE_PATH:
        return httpx.Response(202, json={"job": "abc", "status": "queued"})
    return httpx.Response(200, json={"status": "ok", "result": _result()})


def test_form_carries_ids_and_the_neutron_toggle() -> None:
    seen: dict[str, list[str]] = {}

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == ROUTE_PATH:
            seen.update(parse_qs(request.content.decode("utf-8")))
        return _job_then_result(request)

    galaxy, _calls, client = _api(handler)
    try:
        galaxy.generic_route(
            10477373803,
            3932277478106,
            ShipProfile(),
            RouteOptions(use_neutron=True, range_ly=50.0),
            poll_interval=0.0,
        )
    finally:
        client.close()

    assert seen["source"] == ["10477373803"]
    assert seen["destination"] == ["3932277478106"]
    assert seen["use_supercharge"] == ["1"]
    assert seen["algorithm"] == ["optimistic"]
    assert seen["supercharge_multiplier"] == ["4"]
    assert seen["use_injections"] == ["0"]


def test_the_toggle_off_sends_zero() -> None:
    seen: dict[str, list[str]] = {}

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == ROUTE_PATH:
            seen.update(parse_qs(request.content.decode("utf-8")))
        return _job_then_result(request)

    galaxy, _calls, client = _api(handler)
    try:
        galaxy.generic_route(
            1,
            2,
            ShipProfile(),
            RouteOptions(use_neutron=False, range_ly=20.0),
            poll_interval=0.0,
        )
    finally:
        client.close()

    assert seen["use_supercharge"] == ["0"]


def test_success_returns_the_result_object() -> None:
    galaxy, _calls, client = _api(_job_then_result)
    try:
        result = galaxy.generic_route(
            1, 2, ShipProfile(), RouteOptions(), poll_interval=0.0
        )
    finally:
        client.close()

    assert result is not None
    assert [item["name"] for item in result["jumps"]] == ["Sol", "Target"]


def test_cancel_returns_none() -> None:
    cancel = threading.Event()
    cancel.set()
    galaxy, calls, client = _api(_job_then_result)
    try:
        assert (
            galaxy.generic_route(
                1, 2, ShipProfile(), RouteOptions(), cancel=cancel
            )
            is None
        )
    finally:
        client.close()

    assert calls == []


def test_timeout_reports_how_long_it_waited() -> None:
    galaxy, _calls, client = _api(
        lambda _request: httpx.Response(
            202, json={"job": "abc", "status": "queued"}
        )
    )
    try:
        with pytest.raises(GalaxyError, match="нейтронный маршрут за 0 с"):
            galaxy.generic_route(
                1,
                2,
                ShipProfile(),
                RouteOptions(),
                timeout=0.0,
                poll_interval=0.0,
            )
    finally:
        client.close()


def test_status_error_is_an_error_not_a_route() -> None:
    galaxy, _calls, client = _api(
        lambda request: (
            httpx.Response(202, json={"job": "abc"})
            if request.url.path == ROUTE_PATH
            else httpx.Response(
                200, json={"status": "error", "state": "no route found"}
            )
        )
    )
    try:
        with pytest.raises(GalaxyError, match="no route found"):
            galaxy.generic_route(
                1, 2, ShipProfile(), RouteOptions(), poll_interval=0.0
            )
    finally:
        client.close()


def test_http_error_does_not_fall_back_to_the_simple_planner() -> None:
    galaxy, calls, client = _api(lambda _request: httpx.Response(500, json={}))
    try:
        with pytest.raises(GalaxyError, match="HTTP 500"):
            galaxy.generic_route(
                1, 2, ShipProfile(), RouteOptions(), poll_interval=0.0
            )
    finally:
        client.close()

    assert [request.url.path for request in calls] == [ROUTE_PATH]


def test_a_second_identical_request_comes_from_the_cache(tmp_path: Path) -> None:
    galaxy, calls, client = _api(_job_then_result, cache=DiskCache(tmp_path))
    try:
        first = galaxy.generic_route(
            1, 2, ShipProfile(), RouteOptions(), poll_interval=0.0
        )
        made = len(calls)
        second = galaxy.generic_route(
            1, 2, ShipProfile(), RouteOptions(), poll_interval=0.0
        )
    finally:
        client.close()

    assert first is not None and second is not None
    assert second["jumps"] == first["jumps"]
    assert len(calls) == made

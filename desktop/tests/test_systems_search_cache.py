"""Spatial system searches are cached page by page.

The route planner asks ``systems_within`` for many nearby points, and the
same points recur between two runs.  Caching the raw page keeps paging and
the local radius filter identical to an uncached request.
"""

from __future__ import annotations

import json
from collections.abc import Callable
from pathlib import Path

import httpx

from stratum_desktop.galaxy import ApiGalaxy, DiskCache, PAGE_SIZE


def _row(
    index: int,
    *,
    x: float = 0.0,
    y: float = 0.0,
    z: float = 0.0,
) -> dict[str, object]:
    return {
        "id64": index,
        "name": f"S{index}",
        "x": x,
        "y": y,
        "z": z,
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


def test_spatial_pages_are_reused_by_a_second_call(tmp_path: Path) -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        payload = json.loads(request.content)
        if payload["page"] == 0:
            rows = [_row(index) for index in range(1, PAGE_SIZE + 1)]
            return httpx.Response(200, json={"results": rows})
        return httpx.Response(200, json={"results": []})

    galaxy, calls, client = _api(handler, cache=DiskCache(tmp_path))
    try:
        first = galaxy.systems_within((0.0, 0.0, 0.0), 10.0)
        made = len(calls)
        second = galaxy.systems_within((0.0, 0.0, 0.0), 10.0)
    finally:
        client.close()

    # A full first page asks for page 1; the empty page then ends the walk.
    assert made == 2
    assert len(calls) == 2
    assert first == second


def test_cache_key_separates_point_radius_and_page(tmp_path: Path) -> None:
    def handler(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={"results": [_row(1)]})

    galaxy, calls, client = _api(handler, cache=DiskCache(tmp_path))
    try:
        galaxy.systems_within((0.0, 0.0, 0.0), 10.0)
        galaxy.systems_within((0.0, 0.0, 0.0), 10.0)
        assert len(calls) == 1

        galaxy.systems_within((0.0, 0.0, 0.0), 20.0)
        assert len(calls) == 2

        galaxy.systems_within((5.0, 0.0, 0.0), 10.0)
        assert len(calls) == 3
    finally:
        client.close()


def test_a_failed_spatial_search_is_not_cached(tmp_path: Path) -> None:
    attempts = 0

    def handler(_request: httpx.Request) -> httpx.Response:
        nonlocal attempts
        attempts += 1
        if attempts == 1:
            return httpx.Response(503, json={"error": "temporary"})
        return httpx.Response(200, json={"results": [_row(1)]})

    galaxy, _calls, client = _api(handler, cache=DiskCache(tmp_path))
    try:
        assert galaxy._systems_search((0.0, 0.0, 0.0), 10.0) is None
        rows = galaxy._systems_search((0.0, 0.0, 0.0), 10.0)
    finally:
        client.close()

    assert attempts == 2
    assert rows is not None
    assert [row["name"] for row in rows] == ["S1"]

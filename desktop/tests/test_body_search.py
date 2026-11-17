"""The body search: one request per page, and the row's ids are not the systems.

The tour is built on ``/api/bodies/search``: one page of 500 landable high-metal
worlds sorted by distance from a reference system.  Three things break it
silently -- the wrong filter shape (an empty answer looks like an empty galaxy),
reading ``id64`` as the system (every system becomes a body), and ignoring the
radius the server only approximates (a stop outside the ring).
"""

from __future__ import annotations

import json
from collections.abc import Callable
from pathlib import Path

import httpx
import pytest

from stratum_desktop.galaxy import ApiGalaxy, DiskCache, SystemRef

SEARCH_PATH = "/api/bodies/search"


def row(
    body_id: int,
    system_id: int,
    *,
    name: str = "A 1 a",
    system_name: str = "Brestla",
    distance: float = 12.5,
    subtype: str = "High metal content world",
    landable: bool = True,
) -> dict[str, object]:
    return {
        "id64": body_id,
        "name": name,
        "subtype": subtype,
        "is_landable": landable,
        "distance": distance,
        "system_id64": system_id,
        "system_name": system_name,
        "system_x": 10.0,
        "system_y": 20.0,
        "system_z": 30.0,
        "atmosphere": "Thin Carbon dioxide",
        "surface_temperature": 181.0,
        "surface_pressure": 0.03,
        "gravity": 0.2,
        "distance_to_arrival": 900.0,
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


def _answering(rows: list[dict[str, object]]) -> Callable[[httpx.Request], httpx.Response]:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={"count": 10000, "results": rows})

    return handler


def test_the_request_carries_the_filters_the_server_understands() -> None:
    sent: dict[str, object] = {}

    def handler(request: httpx.Request) -> httpx.Response:
        sent.update(json.loads(request.content))
        return httpx.Response(200, json={"results": []})

    galaxy, _calls, client = _api(handler)
    try:
        galaxy.search_bodies("Brestla", 156.0, page=2, size=500)
    finally:
        client.close()

    assert sent["reference_system"] == "Brestla"
    assert sent["page"] == 2
    assert sent["size"] == 500
    filters = sent["filters"]
    assert filters["distance"] == {"max": "156.00"}
    # A range filter on gravity or temperature returns nothing; subtype is the
    # only field the endpoint filters properly, and it wants an "in" comparison.
    assert filters["subtype"] == {
        "value": ["High metal content world"],
        "comparison": "in",
    }
    assert filters["is_landable"] == {"value": True}
    assert sent["sort"] == [{"distance": {"direction": "asc"}}]


def test_a_hit_belongs_to_its_system_not_to_its_body() -> None:
    # The row's id64 is the body; the system lives in system_id64.  Reading the
    # wrong one turns every system into a body and every distance into a mess.
    rows = [row(body_id=555, system_id=777, name="Brestla 4 a")]
    galaxy, _calls, client = _api(_answering(rows))
    try:
        hits = galaxy.search_bodies("Brestla", 100.0)
    finally:
        client.close()

    assert len(hits) == 1
    hit = hits[0]
    assert hit.body.id64 == 555
    assert hit.body.name == "Brestla 4 a"
    assert hit.body.system_id64 == 777
    assert hit.system.id64 == 777
    assert hit.system.name == "Brestla"
    assert hit.system.position == (10.0, 20.0, 30.0)
    assert hit.distance == pytest.approx(12.5)
    assert hit.body.temperature == pytest.approx(181.0)
    assert hit.body.pressure == pytest.approx(0.03)
    assert hit.body.atmosphere == "Thin Carbon dioxide"


def test_rows_outside_the_ring_are_dropped() -> None:
    # The server rounds the ``max`` filter, so a borderline row can come back;
    # the ring itself must stay exact or the "two jumps" promise is a lie.
    rows = [
        row(1, 1, distance=50.0),
        row(2, 2, distance=150.0),
    ]
    galaxy, _calls, client = _api(_answering(rows))
    try:
        hits = galaxy.search_bodies("Brestla", 100.0)
    finally:
        client.close()

    assert [hit.body.id64 for hit in hits] == [1]


def test_other_subtypes_and_unlandable_bodies_are_dropped() -> None:
    rows = [
        row(1, 1, subtype="Rocky body"),
        row(2, 2, landable=False),
        row(3, 3),
    ]
    galaxy, _calls, client = _api(_answering(rows))
    try:
        hits = galaxy.search_bodies("Brestla", 100.0)
    finally:
        client.close()

    assert [hit.body.id64 for hit in hits] == [3]


def test_pages_are_cached_separately(tmp_path: Path) -> None:
    rows = [row(1, 1)]
    calls: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(request)
        return httpx.Response(200, json={"results": rows})

    galaxy, _recorded, client = _api(handler, cache=DiskCache(tmp_path))
    try:
        galaxy.search_bodies("Brestla", 100.0, page=0)
        galaxy.search_bodies("Brestla", 100.0, page=0)
        galaxy.search_bodies("Brestla", 100.0, page=1)
    finally:
        client.close()

    # Two distinct pages, one request each: a cached page is not refetched, and
    # a different page is not mistaken for it.
    assert len(calls) == 2


def test_a_page_past_the_ten_thousand_row_ceiling_is_an_empty_ring() -> None:
    # Spansh refuses to page past 10 000 rows and answers HTTP 400 instead of an
    # empty page.  A dense ring is cut there rather than failing the whole tour:
    # the rows arrive nearest first, so the tail is ground the ranking never
    # reaches.
    calls: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(request)
        return httpx.Response(200, json={"results": []})

    galaxy, _recorded, client = _api(handler)
    try:
        assert galaxy.search_bodies("Brestla", 156.0, page=20, size=500) == []
    finally:
        client.close()

    assert calls == []


def test_the_server_side_ceiling_ends_the_ring_too() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            400,
            text=(
                "Only the first 10000 results can be paged through; "
                "narrow the search or change its sort"
            ),
        )

    galaxy, _calls, client = _api(handler)
    try:
        assert galaxy.search_bodies("Brestla", 156.0, page=19, size=500) == []
    finally:
        client.close()


def test_no_rows_is_an_empty_answer_not_an_error() -> None:
    galaxy, _calls, client = _api(
        lambda request: httpx.Response(200, json={"results": []})
    )
    try:
        assert galaxy.search_bodies("Brestla", 100.0) == []
    finally:
        client.close()


def test_a_missing_reference_sends_nothing() -> None:
    calls: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(request)
        return httpx.Response(200, json={"results": []})

    galaxy, _recorded, client = _api(handler)
    try:
        assert galaxy.search_bodies("   ", 100.0) == []
    finally:
        client.close()

    assert calls == []


def test_a_system_ref_is_accepted_as_the_reference() -> None:
    sent: dict[str, object] = {}

    def handler(request: httpx.Request) -> httpx.Response:
        sent.update(json.loads(request.content))
        return httpx.Response(200, json={"results": []})

    galaxy, _calls, client = _api(handler)
    reference = SystemRef(id64=1, name="Brestla", x=0.0, y=0.0, z=0.0)
    try:
        galaxy.search_bodies(reference, 100.0)
    finally:
        client.close()

    assert sent["reference_system"] == "Brestla"

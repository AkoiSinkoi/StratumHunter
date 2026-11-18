"""The terraform search: the game flag, every subtype, both landability values.

The endpoint is asked for ``terraforming_state == "Terraformable"`` and the
answer is not narrowed to high-metal worlds or landable bodies.  These tests
pin the request shape, the local half of the filter, and the stopping rules of
the page walker.
"""

from __future__ import annotations

import json
from collections.abc import Callable
from pathlib import Path

import httpx
import pytest

from stratum_desktop.galaxy import (
    ApiGalaxy,
    Body,
    BodyHit,
    BodySearchPage,
    DiskCache,
    SystemRef,
)
from stratum_desktop.terraform import (
    LANDABLE_NEVER,
    LANDABLE_ONLY,
    TerraformCancelled,
    TerraformQuery,
    collect_terraform_hits,
    hit_matches,
)

def row(
    body_id: int | str,
    system_id: int,
    *,
    name: str = "A 1 a",
    system_name: str = "Brestla",
    distance: float = 12.5,
    subtype: str = "High metal content world",
    landable: bool = True,
    state: str = "Terraformable",
    arrival: float | None = 900.0,
) -> dict[str, object]:
    return {
        "id": str(body_id),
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
        "distance_to_arrival": arrival,
        "terraforming_state": state,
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


def _answering(
    rows: list[dict[str, object]],
    count: int | None = None,
) -> Callable[[httpx.Request], httpx.Response]:
    payload: dict[str, object] = {"results": rows}
    if count is not None:
        payload["count"] = count

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json=payload)

    return handler


def test_the_request_asks_for_the_game_state_and_nothing_else() -> None:
    sent: dict[str, object] = {}

    def handler(request: httpx.Request) -> httpx.Response:
        sent.update(json.loads(request.content))
        return httpx.Response(200, json={"results": []})

    galaxy, _calls, client = _api(handler)
    try:
        galaxy.terraform_page("Brestla", 100.0, page=1, size=500)
    finally:
        client.close()

    assert sent["reference_system"] == "Brestla"
    assert sent["page"] == 1
    assert sent["size"] == 500
    assert sent["sort"] == [{"distance": {"direction": "asc"}}]
    filters = sent["filters"]
    assert filters["distance"] == {"max": "100.00"}
    # Case matters: ``terraformable`` is ignored by the endpoint.
    assert filters["terraforming_state"] == {
        "value": ["Terraformable"],
        "comparison": "in",
    }
    assert "subtype" not in filters
    assert "is_landable" not in filters


def test_subtype_and_landing_are_sent_only_when_asked_for() -> None:
    sent: dict[str, object] = {}

    def handler(request: httpx.Request) -> httpx.Response:
        sent.update(json.loads(request.content))
        return httpx.Response(200, json={"results": []})

    galaxy, _calls, client = _api(handler)
    try:
        galaxy.terraform_page(
            "Brestla",
            100.0,
            subtype="Water world",
            landable=LANDABLE_NEVER,
        )
    finally:
        client.close()

    filters = sent["filters"]
    assert filters["subtype"] == {
        "value": ["Water world"],
        "comparison": "in",
    }
    assert filters["is_landable"] == {"value": False}


def test_every_subtype_and_both_landing_states_survive() -> None:
    rows = [
        row(1, 1, subtype="Water world", landable=False),
        row(2, 2, subtype="Earth-like world", landable=True),
        row(3, 3, subtype="High metal content world", landable=True),
    ]
    galaxy, _calls, client = _api(_answering(rows))
    try:
        page = galaxy.terraform_page("Brestla", 100.0)
    finally:
        client.close()

    assert [hit.body.id64 for hit in page.hits] == [1, 2, 3]
    assert page.hits[0].body.is_landable is False
    assert page.hits[0].body.subtype == "Water world"


def test_only_the_terraformable_state_is_kept() -> None:
    rows = [
        row(1, 1, state="Terraformable"),
        row(2, 2, state="Terraformed"),
        row(3, 3, state=None),
    ]
    galaxy, _calls, client = _api(_answering(rows))
    try:
        page = galaxy.terraform_page("Brestla", 100.0)
    finally:
        client.close()

    assert [hit.body.id64 for hit in page.hits] == [1]


def test_local_filters_hold_at_the_rounded_edge() -> None:
    rows = [
        row(1, 1, distance=40.0, subtype="Water world", landable=False),
        row(2, 2, distance=120.0, subtype="Water world", landable=False),
        row(3, 3, distance=40.0, subtype="Rocky body", landable=False),
    ]
    galaxy, _calls, client = _api(_answering(rows))
    try:
        overly_wide = galaxy.terraform_page("Brestla", 100.0)
        narrow = galaxy.terraform_page(
            "Brestla",
            100.0,
            page=1,
            subtype="Water world",
            landable=LANDABLE_NEVER,
        )
    finally:
        client.close()

    assert [hit.body.id64 for hit in overly_wide.hits] == [1, 3]
    # The extra page is a different cache key, so the server was asked again.
    assert [hit.body.id64 for hit in narrow.hits] == [1]


def test_the_exact_body_id_wins_over_the_rounded_number() -> None:
    exact = "18446744073709551615"
    payload = row(exact, 1)
    payload["id64"] = 18446744073709551615
    galaxy, _calls, client = _api(_answering([payload]))
    try:
        page = galaxy.terraform_page("Brestla", 100.0)
    finally:
        client.close()

    assert str(page.hits[0].body.id64) == exact


def test_the_page_carries_the_server_total() -> None:
    galaxy, _calls, client = _api(_answering([row(1, 1)], count=229))
    try:
        page = galaxy.terraform_page("Brestla", 100.0)
    finally:
        client.close()

    assert page.total == 229
    assert page.page == 0


def test_a_cached_page_is_not_fetched_twice(tmp_path: Path) -> None:
    calls: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(request)
        return httpx.Response(200, json={"count": 1, "results": [row(1, 1)]})

    galaxy, _recorded, client = _api(handler, cache=DiskCache(tmp_path))
    try:
        galaxy.terraform_page("Brestla", 100.0, page=0)
        galaxy.terraform_page("Brestla", 100.0, page=0)
        galaxy.terraform_page("Brestla", 100.0, page=1)
    finally:
        client.close()

    assert len(calls) == 2


def test_a_missing_reference_sends_nothing() -> None:
    calls: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(request)
        return httpx.Response(200, json={"results": []})

    galaxy, _recorded, client = _api(handler)
    try:
        page = galaxy.terraform_page("   ", 100.0)
    finally:
        client.close()

    assert page.hits == ()
    assert calls == []


# --------------------------------------------------------------------------- #
# The page walker
# --------------------------------------------------------------------------- #


def system(id64: int = 1, name: str = "Sol") -> SystemRef:
    return SystemRef(id64=id64, name=name, x=0.0, y=0.0, z=0.0)


def hit(
    body_id: int,
    *,
    distance: float = 10.0,
    subtype: str = "High metal content world",
    landable: bool = True,
    terraformable: bool = True,
    arrival: float | None = 900.0,
    name: str | None = None,
) -> BodyHit:
    body = Body(
        id64=body_id,
        system_id64=1,
        name=name or f"Body {body_id}",
        subtype=subtype,
        is_landable=landable,
        distance_to_arrival=arrival,
        terraformable=terraformable,
    )
    return BodyHit(body=body, system=system(), distance=distance)


def page_of(rows: list[BodyHit], total: int | None = None) -> BodySearchPage:
    return BodySearchPage(hits=tuple(rows), total=total)


def fake_pages(pages: list[list[BodyHit]], total: int | None = None):
    requested: list[tuple[int, int]] = []

    def fetch(page: int, size: int) -> BodySearchPage:
        requested.append((page, size))
        rows = pages[page] if page < len(pages) else []
        return page_of(rows, total)

    fetch.requested = requested  # type: ignore[attr-defined]
    return fetch


def query(**changes: object) -> TerraformQuery:
    values: dict[str, object] = {"reference": system(), "radius_ly": 100.0, "limit": 3}
    values.update(changes)
    return TerraformQuery(**values)  # type: ignore[arg-type]


def test_the_scan_stops_at_the_result_limit() -> None:
    fetch = fake_pages(
        [
            [hit(1), hit(2), hit(3), hit(4), hit(5)],
            [hit(6)],
        ],
        total=6,
    )

    result = collect_terraform_hits(fetch, query(limit=2), page_size=5)

    assert [item.body.id64 for item in result.hits] == [1, 2]
    assert result.scanned == 5
    assert result.total == 6
    assert result.limit_reached is True
    assert result.scan_limited is False


def test_a_short_last_page_does_not_mark_the_limit_as_hit() -> None:
    fetch = fake_pages([[hit(1), hit(2)]], total=2)

    result = collect_terraform_hits(fetch, query(limit=3), page_size=500)

    assert len(result.hits) == 2
    assert result.limit_reached is False
    assert result.scan_limited is False


def test_the_scan_ceiling_is_reported_when_rows_remain() -> None:
    first = [hit(index) for index in range(1, 5)]
    second = [hit(index) for index in range(5, 9)]
    fetch = fake_pages([first, second], total=100)

    result = collect_terraform_hits(
        fetch, query(limit=100), page_size=4, max_scan=8
    )

    assert result.scanned == 8
    assert len(result.hits) == 8
    assert result.limit_reached is False
    assert result.scan_limited is True


def test_arrival_is_a_local_ceiling() -> None:
    rows = [
        hit(1, arrival=100.0),
        hit(2, arrival=500.0),
        hit(3, arrival=None),
    ]
    fetch = fake_pages([rows])

    result = collect_terraform_hits(
        fetch, query(limit=10, max_arrival_ls=400.0)
    )

    assert [item.body.id64 for item in result.hits] == [1]
    assert result.scanned == 3
    assert result.arrival_filtered is True


def test_the_walker_polls_cancellation_before_a_request() -> None:
    fetch = fake_pages([[hit(1)]])
    checks = iter([False, False, True])

    with pytest.raises(TerraformCancelled):
        collect_terraform_hits(
            fetch,
            query(limit=10),
            page_size=1,
            cancel=lambda: next(checks, True),
        )


def test_hit_match_checks_the_optional_gates() -> None:
    landable_water = hit(1, subtype="Water world", landable=True)
    unlandable_water = hit(2, subtype="Water world", landable=False)
    wrong_state = hit(3, terraformable=False)
    outside = hit(4, distance=150.0)

    assert hit_matches(landable_water, query()) is True
    assert hit_matches(unlandable_water, query()) is True
    assert hit_matches(unlandable_water, query(landable=LANDABLE_ONLY)) is False
    assert hit_matches(landable_water, query(landable=LANDABLE_NEVER)) is False
    assert hit_matches(wrong_state, query()) is False
    assert hit_matches(outside, query()) is False
    assert hit_matches(landable_water, query(subtype="Rocky body")) is False
    assert hit_matches(landable_water, query(subtype="water WORLD")) is True


@pytest.mark.parametrize("radius", [0.0, -1.0, float("inf"), float("nan")])
def test_a_bad_radius_is_refused(radius: float) -> None:
    with pytest.raises(ValueError, match="Радиус"):
        query(radius_ly=radius)


def test_a_radius_above_the_screen_ceiling_is_refused() -> None:
    with pytest.raises(ValueError, match="превышать"):
        query(radius_ly=501.0)


@pytest.mark.parametrize("limit", [0, -1, 501])
def test_a_bad_limit_is_refused(limit: int) -> None:
    with pytest.raises(ValueError, match="Лимит"):
        query(limit=limit)


def test_an_unknown_landing_filter_is_refused() -> None:
    with pytest.raises(ValueError, match="посадки"):
        query(landable="maybe")


@pytest.mark.parametrize("arrival", [0.0, -5.0, float("nan")])
def test_a_bad_arrival_ceiling_is_refused(arrival: float) -> None:
    with pytest.raises(ValueError, match="прибытия"):
        query(max_arrival_ls=arrival)

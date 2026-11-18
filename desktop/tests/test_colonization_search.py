"""Colonisation: the 15 ly ring, the claim rule and the station market shape.

Spansh filters systems by distance only.  These tests pin the request shape,
the compact station counts the system row carries, the local claim test and
the page walker.  Station search rows are pinned too: the exact ``system_id64``
filter and the construction depot market, whose zero demand/supply must survive
without turning into a made-up tonnage.
"""

from __future__ import annotations

import json
from collections.abc import Callable
from pathlib import Path

import httpx
import pytest

from stratum_desktop.colonization import (
    COLONY_RANGE_LY,
    Branch,
    ColonizationCancelled,
    ColonizationQuery,
    collect_colony_systems,
    station_summary,
    system_hit_matches,
)
from stratum_desktop.galaxy import (
    ApiGalaxy,
    DiskCache,
    MarketEntry,
    Station,
    StationSearchPage,
    SystemHit,
    SystemRef,
    SystemSearchPage,
)


def sol() -> SystemRef:
    return SystemRef(id64=10477373803, name="Sol", x=0.0, y=0.0, z=0.0)


def candidate(
    *,
    population: int = 0,
    is_colonised: bool | None = None,
    is_being_colonised: bool | None = None,
    needs_permit: bool | None = None,
    body_count: int = 4,
    distance: float = 10.0,
    station_count: int = 0,
    permanent_station_count: int = 0,
    colonisation_contacts: int = 0,
    construction_depots: int = 0,
    id64: int = 2,
    name: str = "Teegarden's star",
    x: float = 10.0,
) -> SystemHit:
    row: dict[str, object] = {
        "system": SystemRef(id64=id64, name=name, x=x, y=0.0, z=0.0),
        "distance": distance,
        "population": population,
        "body_count": body_count,
        "station_count": station_count,
        "permanent_station_count": permanent_station_count,
        "colonisation_contacts": colonisation_contacts,
        "construction_depots": construction_depots,
    }
    if is_colonised is not None:
        row["is_colonised"] = is_colonised
    if is_being_colonised is not None:
        row["is_being_colonised"] = is_being_colonised
    if needs_permit is not None:
        row["needs_permit"] = needs_permit
    return SystemHit(**row)  # type: ignore[arg-type]


def system_row(
    *,
    id64: int = 2,
    name: str = "Teegarden's star",
    distance: float = 10.0,
    population: int = 0,
    body_count: int = 4,
    bodies: list[dict[str, object]] | None = None,
    stations: list[dict[str, object]] | None = None,
    **flags: object,
) -> dict[str, object]:
    row: dict[str, object] = {
        "id64": id64,
        "name": name,
        "x": 10.0,
        "y": 0.0,
        "z": 0.0,
        "distance": distance,
        "population": population,
        "body_count": body_count,
    }
    if bodies is not None:
        row["bodies"] = bodies
    if stations is not None:
        row["stations"] = stations
    row.update(flags)
    return row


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


# --------------------------------------------------------------------------- #
# The system request
# --------------------------------------------------------------------------- #


def test_the_system_request_filters_by_distance_only() -> None:
    sent: dict[str, object] = {}

    def handler(request: httpx.Request) -> httpx.Response:
        sent.update(json.loads(request.content))
        return httpx.Response(200, json={"results": []})

    galaxy, _calls, client = _api(handler)
    try:
        galaxy.colonization_systems("Sol", 15.0, page=0, size=500)
    finally:
        client.close()

    assert sent["reference_system"] == "Sol"
    assert sent["page"] == 0
    assert sent["size"] == 500
    assert sent["sort"] == [{"distance": {"direction": "asc"}}]
    # Claim tests cannot be sent: a false flag is often omitted, so the server
    # would exclude exactly the systems the mode is looking for.
    assert sent["filters"] == {"distance": {"max": "15.00"}}


def test_a_system_row_keeps_population_flags_and_compact_station_counts() -> None:
    rows = [
        system_row(
            stations=[
                {
                    "id": 1,
                    "name": "Port",
                    "type": "Coriolis Starport",
                    "services": [{"name": "System Colonisation"}],
                },
                {
                    "id": 2,
                    "name": "Rig",
                    "type": "Space Construction Depot",
                    "services": ["System Colonization"],
                },
                {
                    "id": 3,
                    "name": "Carrier",
                    "type": "Fleet Carrier",
                    "services": [],
                },
            ],
            is_colonised=False,
            is_being_colonised=False,
            needs_permit=False,
        ),
        system_row(
            id64=3,
            name="Test",
            population=1200,
            is_being_colonised=True,
            needs_permit=True,
            body_count=0,
            bodies=[],
        ),
    ]
    galaxy, _calls, client = _api(_answering(rows, count=2))
    try:
        page = galaxy.colonization_systems(sol(), 15.0)
    finally:
        client.close()

    first = page.hits[0]
    assert page.total == 2
    assert first.system.name == "Teegarden's star"
    assert first.population == 0
    assert first.is_colonised is False
    assert first.is_being_colonised is False
    assert first.needs_permit is False
    assert first.body_count == 4
    assert first.station_count == 3
    assert first.permanent_station_count == 2
    assert first.colonisation_contacts == 2
    assert first.construction_depots == 1
    assert first.claimable is True

    second = page.hits[1]
    assert second.population == 1200
    assert second.is_being_colonised is True
    assert second.needs_permit is True
    assert second.body_count == 0
    assert second.claimable is False


def test_a_body_list_fills_an_absent_body_count() -> None:
    rows = [
        system_row(
            body_count=0,
            bodies=[{"name": "A 1"}, {"name": "A 2"}],
        )
    ]
    galaxy, _calls, client = _api(_answering(rows))
    try:
        page = galaxy.colonization_systems(sol(), 15.0)
    finally:
        client.close()

    assert page.hits[0].body_count == 2


def test_a_row_outside_the_ring_is_dropped_locally() -> None:
    rows = [
        system_row(id64=2, name="Inside", distance=14.9),
        system_row(id64=3, name="Outside", distance=15.1),
    ]
    galaxy, _calls, client = _api(_answering(rows))
    try:
        page = galaxy.colonization_systems(sol(), 15.0)
    finally:
        client.close()

    assert [hit.system.name for hit in page.hits] == ["Inside"]


def test_a_missing_reference_sends_nothing() -> None:
    calls: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(request)
        return httpx.Response(200, json={"results": []})

    galaxy, _recorded, client = _api(handler)
    try:
        page = galaxy.colonization_systems("   ", 15.0)
    finally:
        client.close()

    assert page.hits == ()
    assert calls == []


def test_a_cached_system_page_is_not_fetched_twice(tmp_path: Path) -> None:
    calls: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(request)
        return httpx.Response(200, json={"count": 1, "results": [system_row()]})

    galaxy, _recorded, client = _api(handler, cache=DiskCache(tmp_path))
    try:
        galaxy.colonization_systems(sol(), 15.0, page=0)
        galaxy.colonization_systems(sol(), 15.0, page=0)
        galaxy.colonization_systems(sol(), 15.0, page=1)
    finally:
        client.close()

    assert len(calls) == 2


# --------------------------------------------------------------------------- #
# The station request
# --------------------------------------------------------------------------- #


def station_row(**changes: object) -> dict[str, object]:
    row: dict[str, object] = {
        "id": 42,
        "name": "Depot",
        "type": "Space Construction Depot",
        "system_id64": 10477373803,
        "distance": 5.2,
        "distance_to_arrival": 480.0,
        "has_market": True,
        "is_planetary": False,
        "has_large_pad": True,
        "large_pads": 1,
        "medium_pads": 0,
        "small_pads": 2,
        "services": [
            {"name": "System Colonisation"},
            {"name": "Commodities"},
        ],
        "market": [
            {
                "commodity": "Steel",
                "category": "Metals",
                "buy_price": 0,
                "sell_price": 4200,
                "demand": 0,
                "supply": 0,
            }
        ],
        "market_updated_at": "2026-11-18T10:00:00Z",
    }
    row.update(changes)
    return row


def test_the_station_request_uses_an_exact_system_id() -> None:
    sent: dict[str, object] = {}

    def handler(request: httpx.Request) -> httpx.Response:
        sent.update(json.loads(request.content))
        return httpx.Response(200, json={"results": []})

    galaxy, _calls, client = _api(handler)
    try:
        galaxy.stations_in_system(sol(), page=0, size=500)
    finally:
        client.close()

    assert sent["reference_system"] == "Sol"
    assert sent["filters"] == {"system_id64": {"value": 10477373803}}
    assert sent["page"] == 0


def test_a_station_row_carries_services_pads_and_zero_quantities() -> None:
    galaxy, _calls, client = _api(_answering([station_row()], count=1))
    try:
        page = galaxy.stations_in_system(sol())
    finally:
        client.close()

    station = page.hits[0]
    assert page.total == 1
    assert station.id == 42
    assert station.name == "Depot"
    assert station.is_construction_depot is True
    assert station.is_permanent is True
    assert station.is_carrier is False
    assert station.has_colonisation_contact is True
    assert station.large_pads == 1
    assert station.small_pads == 2
    assert station.distance_to_arrival == pytest.approx(480.0)
    entry = station.market[0]
    assert entry.commodity == "Steel"
    # The depot lists the requirement; demand and supply are zero, not a
    # guessed tonnage.
    assert entry.demand == 0
    assert entry.supply == 0
    assert entry.sell_price == 4200


def test_a_station_from_another_system_is_dropped() -> None:
    galaxy, _calls, client = _api(
        _answering([station_row(system_id64=999)])
    )
    try:
        page = galaxy.stations_in_system(sol())
    finally:
        client.close()

    assert page.hits == ()


def test_a_carrier_is_not_a_permanent_port() -> None:
    galaxy, _calls, client = _api(
        _answering([station_row(type="Fleet Carrier")])
    )
    try:
        page = galaxy.stations_in_system(sol())
    finally:
        client.close()

    assert page.hits[0].is_carrier is True
    assert page.hits[0].is_permanent is False


def test_a_cached_station_page_is_not_fetched_twice(tmp_path: Path) -> None:
    calls: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(request)
        return httpx.Response(200, json={"count": 1, "results": [station_row()]})

    galaxy, _recorded, client = _api(handler, cache=DiskCache(tmp_path))
    try:
        galaxy.stations_in_system(sol(), page=0)
        galaxy.stations_in_system(sol(), page=0)
        galaxy.stations_in_system(sol(), page=1)
    finally:
        client.close()

    assert len(calls) == 2


# --------------------------------------------------------------------------- #
# The claim rule and the page walker
# --------------------------------------------------------------------------- #


def query(**changes: object) -> ColonizationQuery:
    values: dict[str, object] = {
        "anchor": sol(),
        "radius_ly": COLONY_RANGE_LY,
        "limit": 10,
        "hide_occupied": True,
    }
    values.update(changes)
    return ColonizationQuery(**values)  # type: ignore[arg-type]


def test_the_claim_rule_follows_the_game_fields() -> None:
    good = candidate()
    assert good.claimable is True
    assert system_hit_matches(good, query()) is True

    assert system_hit_matches(candidate(population=1), query()) is False
    assert system_hit_matches(candidate(is_colonised=True), query()) is False
    assert (
        system_hit_matches(candidate(is_being_colonised=True), query()) is False
    )
    assert system_hit_matches(candidate(needs_permit=True), query()) is False
    assert system_hit_matches(candidate(body_count=0), query()) is False
    assert system_hit_matches(candidate(distance=15.1), query()) is False
    assert (
        system_hit_matches(
            candidate(id64=10477373803, name="Sol", x=0.0), query()
        )
        is False
    )


def test_permanent_ports_are_optional_not_part_of_the_claim_rule() -> None:
    occupied = candidate(permanent_station_count=1)

    assert system_hit_matches(occupied, query()) is False
    assert system_hit_matches(occupied, query(hide_occupied=False)) is True


def fake_pages(pages: list[list[SystemHit]], total: int | None = None):
    requested: list[tuple[int, int]] = []

    def fetch(page: int, size: int) -> SystemSearchPage:
        requested.append((page, size))
        rows = pages[page] if page < len(pages) else []
        return SystemSearchPage(hits=tuple(rows), total=total)

    fetch.requested = requested  # type: ignore[attr-defined]
    return fetch


def test_the_scan_stops_at_the_result_limit() -> None:
    fetch = fake_pages(
        [[candidate(id64=1), candidate(id64=2), candidate(id64=3)]], total=3
    )

    result = collect_colony_systems(fetch, query(limit=2), page_size=3)

    assert [hit.system.id64 for hit in result.hits] == [1, 2]
    assert result.scanned == 3
    assert result.total == 3
    assert result.limit_reached is True
    assert result.scan_limited is False


def test_a_short_last_page_does_not_mark_the_limit_as_hit() -> None:
    fetch = fake_pages([[candidate(id64=1), candidate(id64=2)]], total=2)

    result = collect_colony_systems(fetch, query(limit=5), page_size=500)

    assert len(result.hits) == 2
    assert result.limit_reached is False


def test_the_scan_ceiling_is_reported_when_rows_remain() -> None:
    first = [candidate(id64=index) for index in range(1, 5)]
    second = [candidate(id64=index) for index in range(5, 9)]
    fetch = fake_pages([first, second], total=100)

    result = collect_colony_systems(
        fetch, query(limit=100), page_size=4, max_scan=8
    )

    assert result.scanned == 8
    assert len(result.hits) == 8
    assert result.limit_reached is False
    assert result.scan_limited is True


def test_the_walker_drops_non_claimable_rows_before_counting_accepted() -> None:
    rows = [
        candidate(id64=1),
        candidate(id64=2, population=500),
        candidate(id64=3, permanent_station_count=1),
        candidate(id64=4),
    ]
    fetch = fake_pages([rows])

    result = collect_colony_systems(fetch, query(limit=10), page_size=10)

    assert [hit.system.id64 for hit in result.hits] == [1, 4]
    assert result.scanned == 4


def test_the_walker_polls_cancellation_before_a_request() -> None:
    fetch = fake_pages([[candidate()]])
    checks = iter([False, False, True])

    with pytest.raises(ColonizationCancelled):
        collect_colony_systems(
            fetch,
            query(limit=10),
            page_size=1,
            cancel=lambda: next(checks, True),
        )


@pytest.mark.parametrize("radius", [0.0, -1.0, 15.1, float("inf")])
def test_a_radius_outside_the_game_rule_is_refused(radius: float) -> None:
    with pytest.raises(ValueError, match="Радиус|св. лет"):
        query(radius_ly=radius)


@pytest.mark.parametrize("limit", [0, -1, 201])
def test_a_bad_result_limit_is_refused(limit: int) -> None:
    with pytest.raises(ValueError, match="Лимит"):
        query(limit=limit)


# --------------------------------------------------------------------------- #
# The branch
# --------------------------------------------------------------------------- #


def at(id64: int, x: float) -> SystemRef:
    return SystemRef(id64=id64, name=f"System {id64}", x=x, y=0.0, z=0.0)


def test_a_branch_reaches_only_fifteen_light_years_per_hop() -> None:
    start = Branch.start(at(1, 0.0))

    extended = start.extend(at(2, 14.9))
    assert extended.length == 2
    assert extended.last == at(2, 14.9)

    with pytest.raises(ValueError, match="больше 15"):
        start.extend(at(3, 15.1))


def test_a_branch_refuses_a_repeated_system() -> None:
    branch = Branch.start(at(1, 0.0)).extend(at(2, 5.0))

    with pytest.raises(ValueError, match="уже есть"):
        branch.extend(at(1, 0.0))


def test_an_empty_branch_is_refused() -> None:
    with pytest.raises(ValueError, match="начинаться"):
        Branch(())


def test_a_branch_label_names_every_hop() -> None:
    branch = Branch.start(at(1, 0.0)).extend(at(2, 5.0))

    assert branch.label() == "System 1 → System 2"


# --------------------------------------------------------------------------- #
# Station summary and logistics
# --------------------------------------------------------------------------- #


def station(
    station_id: int,
    name: str,
    *,
    kind: str = "Coriolis Starport",
    services: tuple[str, ...] = (),
    market: tuple[MarketEntry, ...] = (),
) -> Station:
    return Station(
        id=station_id,
        name=name,
        type=kind,
        system_id64=10477373803,
        system_name="Sol",
        services=services,
        market=market,
    )


def test_station_summary_separates_contacts_ports_and_depots() -> None:
    contact = station(
        1, "Contact", services=("System Colonisation",)
    )
    depot = station(
        2,
        "Depot",
        kind="Space Construction Depot",
        market=(MarketEntry("Steel", demand=0, supply=0),),
    )
    carrier = station(3, "Carrier", kind="Fleet Carrier")

    summary = station_summary((contact, depot, carrier))

    assert summary.contact_count == 1
    assert [item.name for item in summary.colonisation_contacts] == ["Contact"]
    assert [item.name for item in summary.permanent_ports] == ["Contact", "Depot"]
    assert [item.name for item in summary.construction_depots] == ["Depot"]
    assert summary.depot_count == 1
    assert summary.logistics[0].commodities[0].commodity == "Steel"
    assert summary.logistics[0].commodities[0].demand == 0


def test_an_empty_station_page_has_no_logistics() -> None:
    summary = station_summary(())

    assert summary.contact_count == 0
    assert summary.permanent_count == 0
    assert summary.depot_count == 0
    assert summary.logistics == ()


def page_of_stations(*rows: Station) -> StationSearchPage:
    return StationSearchPage(hits=rows, total=len(rows))

"""Tests for the on-demand Spansh galaxy backend.

The live endpoints were verified against spansh.co.uk; these fixtures keep the
same shapes so the repository mapping is covered without network access.
"""

from __future__ import annotations

import asyncio
import json
from collections.abc import Mapping, Sequence
from typing import Any

import httpx
from fastapi.testclient import TestClient

from app.db.spansh_repository import SpanshGalaxyRepository
from app.main import create_app
from app.services.spansh_galaxy import SpanshGalaxyClient
from tests.conftest import FakeInaraClient, FakeSpanshClient, make_settings

SYSTEM_ID64 = 1

SYSTEM_RECORD: dict[str, Any] = {
    "id64": SYSTEM_ID64,
    "name": "Test System",
    "x": 1.5,
    "y": -2.5,
    "z": 3.5,
    "allegiance": "Independent",
    "government": "Democracy",
    "primary_economy": "Extraction",
    "secondary_economy": "Industrial",
    "security": "Medium",
    "population": 12345,
    "body_count": 4,
    "updated_at": "2026-11-16T10:00:00Z",
    "bodies": [
        {
            "id64": 10,
            "name": "Test System",
            "type": "Star",
            "subtype": "G (White-Yellow) Star",
            "is_main_star": True,
        },
        {
            "id64": 11,
            "name": "Candidate World",
            "type": "Planet",
            "subtype": "High metal content world",
            "distance_to_arrival": 500.0,
        },
        {
            "id64": 12,
            "name": "Venus Like",
            "type": "Planet",
            "subtype": "High metal content world",
            "distance_to_arrival": 300.0,
        },
        {
            "id64": 13,
            "name": "Rocky World",
            "type": "Planet",
            "subtype": "Rocky body",
            "distance_to_arrival": 100.0,
        },
    ],
}

BODY_RECORDS: dict[int, dict[str, Any]] = {
    10: {
        "id64": 10,
        "body_id": 0,
        "name": "Test System",
        "type": "Star",
        "subtype": "G (White-Yellow) Star",
        "is_main_star": True,
        "spectral_class": "G2",
        "system_id64": SYSTEM_ID64,
        "updated_at": "2026-11-16T10:00:00Z",
    },
    11: {
        "id64": 11,
        "body_id": 1,
        "name": "Candidate World",
        "type": "Planet",
        "subtype": "High metal content world",
        "is_landable": True,
        "gravity": 0.31,
        "surface_temperature": 201.0,
        "surface_pressure": 0.041,
        "atmosphere": "Thin Carbon dioxide",
        "distance_to_arrival": 500.0,
        "system_id64": SYSTEM_ID64,
        "terraforming_state": "Not terraformable",
        "updated_at": "2026-11-16T10:00:00Z",
    },
    12: {
        "id64": 12,
        "body_id": 2,
        "name": "Venus Like",
        "type": "Planet",
        "subtype": "High metal content world",
        "is_landable": False,
        "gravity": 0.9,
        "surface_temperature": 735.0,
        "surface_pressure": 93.2,
        "atmosphere": "Hot thick Carbon dioxide",
        "distance_to_arrival": 300.0,
        "system_id64": SYSTEM_ID64,
    },
    13: {
        "id64": 13,
        "body_id": 3,
        "name": "Rocky World",
        "type": "Planet",
        "subtype": "Rocky body",
        "is_landable": True,
        "gravity": 0.2,
        "surface_temperature": 200.0,
        "surface_pressure": 0.02,
        "atmosphere": "Thin Carbon dioxide",
        "distance_to_arrival": 100.0,
        "system_id64": SYSTEM_ID64,
    },
}


# The body search returns the same records with the exact id as a decimal
# string; the numeric id64 is the lossy twin and must never be used as a key.
BODY_SEARCH_ROWS: list[dict[str, Any]] = [
    {**record, "id": str(body_id)} for body_id, record in BODY_RECORDS.items()
]


class Recorder:
    def __init__(self) -> None:
        self.requests: list[str] = []
        self.payloads: list[dict[str, Any]] = []

    def handler(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request.url.path)
        path = request.url.path
        if path == "/api/search/systems":
            return httpx.Response(
                200,
                json={
                    "count": 1,
                    "query": "Test",
                    "results": [
                        {
                            "id64": SYSTEM_ID64,
                            "name": "Test System",
                            "x": 1.5,
                            "y": -2.5,
                            "z": 3.5,
                        }
                    ],
                },
            )
        if path == f"/api/system/{SYSTEM_ID64}":
            return httpx.Response(200, json={"record": SYSTEM_RECORD})
        if path == "/api/bodies/search":
            self.payloads.append(json.loads(request.content))
            return httpx.Response(
                200,
                json={"count": len(BODY_SEARCH_ROWS), "results": BODY_SEARCH_ROWS},
            )
        return httpx.Response(404, json={"error": "Not Found"})


def make_repository(recorder: Recorder) -> SpanshGalaxyRepository:
    client = SpanshGalaxyClient(
        base_url="https://spansh.example/api",
        transport=httpx.MockTransport(recorder.handler),
    )
    return SpanshGalaxyRepository(client)


def test_search_systems_maps_spansh_hits() -> None:
    recorder = Recorder()
    repository = make_repository(recorder)

    async def run() -> list[dict[str, Any]]:
        rows = await repository.search_systems(
            query="Test",
            system_id64=None,
            limit=20,
            offset=0,
        )
        await repository.close()
        return [dict(row) for row in rows]

    rows = asyncio.run(run())
    assert rows[0]["system_id64"] == SYSTEM_ID64
    assert rows[0]["name"] == "Test System"
    assert (rows[0]["x"], rows[0]["y"], rows[0]["z"]) == (1.5, -2.5, 3.5)


def test_get_system_maps_fields_and_main_star_spectral_class() -> None:
    recorder = Recorder()
    repository = make_repository(recorder)

    async def run() -> dict[str, Any] | None:
        row = await repository.get_system(SYSTEM_ID64)
        await repository.close()
        return dict(row) if row is not None else None

    row = asyncio.run(run())
    assert row is not None
    assert row["population"] == 12345
    assert row["primary_economy"] == "Extraction"
    assert row["main_star_subtype"] == "G (White-Yellow) Star"
    assert row["main_star_spectral_class"] == "G2"
    assert row["updated_at"].year == 2026


def test_unknown_system_is_none() -> None:
    recorder = Recorder()
    repository = make_repository(recorder)

    async def run() -> Any:
        row = await repository.get_system(999)
        await repository.close()
        return row

    assert asyncio.run(run()) is None


def test_list_bodies_returns_only_stratum_candidates() -> None:
    recorder = Recorder()
    repository = make_repository(recorder)

    async def run() -> list[dict[str, Any]]:
        rows = await repository.list_bodies(
            system_id64=SYSTEM_ID64,
            limit=100,
            offset=0,
        )
        await repository.close()
        return [dict(row) for row in rows]

    rows = asyncio.run(run())
    assert [row["name"] for row in rows] == ["Candidate World"]
    # Bodies arrive from the exact system_id64 search; no rounded id64 is ever
    # sent to /api/body/{id}, which would answer 500 for the wrong body.
    assert recorder.payloads[0]["filters"]["system_id64"]["value"] == SYSTEM_ID64
    assert "/api/bodies/search" in recorder.requests
    assert not any(path.startswith("/api/body/") for path in recorder.requests)


def test_list_candidates_marks_footfall_unknown() -> None:
    recorder = Recorder()
    repository = make_repository(recorder)

    async def run() -> list[dict[str, Any]]:
        rows = await repository.list_candidates(
            system_ids=[SYSTEM_ID64],
            footfall="any",
            limit=100,
            offset=0,
        )
        await repository.close()
        return [dict(row) for row in rows]

    rows = asyncio.run(run())
    assert len(rows) == 1
    row = rows[0]
    assert row["system_name"] == "Test System"
    assert row["was_footfalled"] is None
    assert row["atmosphere_type"] == "Thin Carbon dioxide"
    assert row["x"] == 1.5
    assert row["main_star_spectral_class"] == "G2"
    # 201 K is inside the static predicate but above the high-confidence band.
    assert row["tier"] == "standard"


def test_list_candidates_filters_by_tier() -> None:
    recorder = Recorder()
    repository = make_repository(recorder)

    async def run() -> tuple[Sequence[Mapping[str, Any]], Sequence[Mapping[str, Any]]]:
        high = await repository.list_candidates(
            system_ids=[SYSTEM_ID64],
            footfall="any",
            tier="high",
            limit=100,
            offset=0,
        )
        standard = await repository.list_candidates(
            system_ids=[SYSTEM_ID64],
            footfall="any",
            tier="standard",
            limit=100,
            offset=0,
        )
        await repository.close()
        return high, standard

    high, standard = asyncio.run(run())
    assert high == []
    assert len(standard) == 1


def test_journal_footfall_filters_are_empty_on_spansh() -> None:
    recorder = Recorder()
    repository = make_repository(recorder)

    async def run() -> list[Any]:
        untouched = await repository.list_candidates(
            system_ids=[SYSTEM_ID64],
            footfall="untouched",
            limit=100,
            offset=0,
        )
        visited = await repository.list_candidates(
            system_ids=[SYSTEM_ID64],
            footfall="visited",
            limit=100,
            offset=0,
        )
        await repository.close()
        return [*untouched, *visited]

    assert asyncio.run(run()) == []


def test_repeated_system_lookups_hit_the_cache() -> None:
    recorder = Recorder()
    repository = make_repository(recorder)

    async def run() -> None:
        await repository.get_system(SYSTEM_ID64)
        await repository.get_system(SYSTEM_ID64)
        await repository.close()

    asyncio.run(run())
    assert recorder.requests.count(f"/api/system/{SYSTEM_ID64}") == 1


def test_api_serves_candidates_through_spansh_backend() -> None:
    recorder = Recorder()
    repository = make_repository(recorder)
    app = create_app(
        settings=make_settings(galaxy_backend="spansh"),
        repository=repository,
        spansh_client=FakeSpanshClient(),
        inara_client=FakeInaraClient(),
    )
    with TestClient(app) as client:
        health = client.get("/health")
        assert health.json()["galaxy_backend"] == "spansh"

        system = client.get("/systems", params={"id64": SYSTEM_ID64})
        assert system.status_code == 200
        assert system.json()["items"][0]["name"] == "Test System"

        candidates = client.get(
            "/candidates",
            params={"system_id64": SYSTEM_ID64},
        )
        assert candidates.status_code == 200
        items = candidates.json()["items"]
        assert len(items) == 1
        assert items[0]["footfall_status"] == "unknown"
        assert items[0]["name"] == "Candidate World"

        untouched = client.get(
            "/candidates",
            params={"system_id64": SYSTEM_ID64, "footfall": "untouched"},
        )
        assert untouched.status_code == 200
        assert untouched.json()["items"] == []

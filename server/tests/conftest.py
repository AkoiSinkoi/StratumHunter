"""Shared fakes for API tests.

The phase 0.2 gate is intentionally runnable without PostgreSQL, Docker or live
Inara/Spansh credentials.  Routes depend on protocols, so the tests replace the
production repository and HTTP clients with deterministic fakes.
"""

from __future__ import annotations

from collections.abc import Iterator, Mapping, Sequence
from typing import Any

import pytest
from fastapi.testclient import TestClient

from app.config import Settings
from app.main import create_app
from app.models.galaxy import FootfallFilter, TierFilter
from app.models.inara import InaraCredentials
from app.services.inara import InaraError
from app.services.spansh import SpanshError

API_KEY = "test-api-key"
JWT_SECRET = "test-secret-that-is-long-enough-for-hs256"


SYSTEM_100 = {
    "system_id64": 100,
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
    "body_count": 3,
    "main_star_subtype": "M (Red dwarf) Star",
    "main_star_spectral_class": "M",
    "updated_at": "2026-11-16T10:00:00Z",
}

SYSTEM_200 = {
    "system_id64": 200,
    "name": "Other Test System",
    "x": 10.0,
    "y": 20.0,
    "z": 30.0,
    "allegiance": "Federation",
    "government": "Democracy",
    "primary_economy": "High Tech",
    "secondary_economy": None,
    "security": "High",
    "population": 5000000,
    "body_count": 1,
    "main_star_subtype": "K (Yellow-Orange) Star",
    "main_star_spectral_class": "K",
    "updated_at": None,
}

BODY_100 = {
    "body_id64": 101,
    "system_id64": 100,
    "body_id": 2,
    "name": "Test System 2",
    "type": "Planet",
    "sub_type": "High metal content world",
    "is_landable": True,
    "gravity": 0.31,
    "surface_temperature": 201.0,
    "surface_pressure": 0.041,
    "atmosphere_type": "Thin Ammonia",
    "distance_to_arrival": 500.0,
    "main_star": False,
    "spectral_class": None,
    "luminosity": None,
    "solar_masses": None,
    "solar_radius": None,
    "earth_masses": 1.2,
    "radius": 6000.0,
    "volcanism_type": None,
    "terraforming_state": None,
    "reserve_level": None,
    "was_discovered": None,
    "was_mapped": None,
    "was_footfalled": None,
    "footfall_source": None,
    "updated_at": None,
}

CANDIDATE_UNKNOWN = {
    "body_id64": 101,
    "system_id64": 100,
    "body_id": 2,
    "name": "Test System 2",
    "system_name": "Test System",
    "sub_type": "High metal content world",
    "is_landable": True,
    "gravity": 0.31,
    "surface_temperature": 201.0,
    "surface_pressure": 0.041,
    "atmosphere_type": "Thin Ammonia",
    "distance_to_arrival": 500.0,
    "was_discovered": None,
    "was_mapped": None,
    "was_footfalled": None,
    "footfall_source": None,
    "x": 1.5,
    "y": -2.5,
    "z": 3.5,
    "main_star_subtype": "M (Red dwarf) Star",
    "main_star_spectral_class": "M",
}

CANDIDATE_UNTOUCHED = {
    **CANDIDATE_UNKNOWN,
    "body_id64": 201,
    "system_id64": 200,
    "body_id": 1,
    "name": "Other Test System 1",
    "system_name": "Other Test System",
    "was_footfalled": False,
    "footfall_source": "journal",
    "x": 10.0,
    "y": 20.0,
    "z": 30.0,
}

CANDIDATE_VISITED = {
    **CANDIDATE_UNKNOWN,
    "body_id64": 202,
    "system_id64": 200,
    "body_id": 2,
    "name": "Other Test System 2",
    "system_name": "Other Test System",
    "was_footfalled": True,
    "footfall_source": "journal",
    "x": 10.0,
    "y": 20.0,
    "z": 30.0,
}


class FakeRepository:
    def __init__(self) -> None:
        self.systems = [SYSTEM_100, SYSTEM_200]
        self.bodies = [BODY_100]
        self.candidates = [
            CANDIDATE_UNKNOWN,
            CANDIDATE_UNTOUCHED,
            CANDIDATE_VISITED,
        ]
        self.closed = False

    async def search_systems(
        self,
        *,
        query: str | None,
        system_id64: int | None,
        limit: int,
        offset: int,
    ) -> Sequence[Mapping[str, Any]]:
        rows = self.systems
        if system_id64 is not None:
            rows = [row for row in rows if row["system_id64"] == system_id64]
        if query:
            needle = query.lower()
            rows = [row for row in rows if needle in str(row["name"]).lower()]
        return rows[offset : offset + limit]

    async def get_system(self, system_id64: int) -> Mapping[str, Any] | None:
        return next(
            (row for row in self.systems if row["system_id64"] == system_id64),
            None,
        )

    async def list_bodies(
        self,
        *,
        system_id64: int,
        limit: int,
        offset: int,
    ) -> Sequence[Mapping[str, Any]]:
        rows = [row for row in self.bodies if row["system_id64"] == system_id64]
        return rows[offset : offset + limit]

    async def list_candidates(
        self,
        *,
        system_ids: Sequence[int],
        footfall: FootfallFilter,
        tier: TierFilter = "any",
        limit: int,
        offset: int,
    ) -> Sequence[Mapping[str, Any]]:
        rows = [row for row in self.candidates if row["system_id64"] in system_ids]
        if footfall == "untouched":
            rows = [row for row in rows if row["was_footfalled"] is False]
        elif footfall == "visited":
            rows = [row for row in rows if row["was_footfalled"] is True]
        if tier != "any":
            rows = [row for row in rows if row.get("tier") == tier]
        return rows[offset : offset + limit]

    async def close(self) -> None:
        self.closed = True


class FakeSpanshClient:
    def __init__(self) -> None:
        self.form: dict[str, Any] | None = None
        self.endpoint: str | None = None
        self.job_id: str | None = None
        self.error: SpanshError | None = None
        self.result = {"status": "ok", "route": [{"system_id64": 100}]}

    async def plot_route(
        self,
        form: Mapping[str, Any],
        *,
        endpoint: str = "generic/route",
    ) -> dict[str, Any]:
        if self.error is not None:
            raise self.error
        self.form = dict(form)
        self.endpoint = endpoint
        return {"status": "queued", "job": "job-123"}

    async def get_result(self, job_id: str) -> dict[str, Any]:
        if self.error is not None:
            raise self.error
        self.job_id = job_id
        return self.result

    async def close(self) -> None:
        return None


class FakeInaraClient:
    def __init__(self) -> None:
        self.credentials: InaraCredentials | None = None
        self.events: list[Mapping[str, Any]] = []
        self.error: InaraError | None = None

    async def push(
        self,
        credentials: InaraCredentials,
        events: Sequence[Mapping[str, Any]],
    ) -> list[dict[str, Any]]:
        if self.error is not None:
            raise self.error
        self.credentials = credentials
        self.events = list(events)
        return [{"header": {"status": 200}, "events": [{"status": 200}]}]

    async def close(self) -> None:
        return None


def make_settings(**overrides: Any) -> Settings:
    values: dict[str, Any] = {
        "database_url": "postgresql://unused/stratum_hunter",
        "jwt_secret": JWT_SECRET,
        "api_keys": frozenset({API_KEY}),
        "spansh_base_url": "https://spansh.example/api",
        "inara_base_url": "https://inara.example/api/v1",
    }
    values.update(overrides)
    return Settings(**values)


@pytest.fixture
def repository() -> FakeRepository:
    return FakeRepository()


@pytest.fixture
def spansh_client() -> FakeSpanshClient:
    return FakeSpanshClient()


@pytest.fixture
def inara_client() -> FakeInaraClient:
    return FakeInaraClient()


@pytest.fixture
def client(
    repository: FakeRepository,
    spansh_client: FakeSpanshClient,
    inara_client: FakeInaraClient,
) -> Iterator[TestClient]:
    app = create_app(
        settings=make_settings(),
        repository=repository,
        spansh_client=spansh_client,
        inara_client=inara_client,
    )
    with TestClient(app) as test_client:
        yield test_client


@pytest.fixture
def auth_headers(client: TestClient) -> dict[str, str]:
    response = client.post("/auth", json={"api_key": API_KEY})
    assert response.status_code == 200
    return {"Authorization": f"Bearer {response.json()['access_token']}"}

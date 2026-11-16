"""Tests for the read-only galaxy endpoints."""

from __future__ import annotations

from fastapi.testclient import TestClient

from tests.conftest import FakeRepository


def test_search_systems_by_id(client: TestClient) -> None:
    response = client.get("/systems", params={"id64": 100})
    assert response.status_code == 200
    body = response.json()
    assert body["limit"] == 20
    assert body["offset"] == 0
    assert [item["system_id64"] for item in body["items"]] == [100]
    assert body["items"][0]["name"] == "Test System"


def test_search_systems_by_name(client: TestClient) -> None:
    response = client.get("/systems", params={"q": "test"})
    assert response.status_code == 200
    assert {item["system_id64"] for item in response.json()["items"]} == {100, 200}


def test_search_systems_requires_a_filter(client: TestClient) -> None:
    response = client.get("/systems")
    assert response.status_code == 422
    assert "q or id64" in response.json()["detail"]


def test_get_system_and_missing_system(client: TestClient) -> None:
    response = client.get("/systems/100")
    assert response.status_code == 200
    assert response.json()["name"] == "Test System"

    missing = client.get("/systems/999")
    assert missing.status_code == 404


def test_list_bodies_for_system(client: TestClient) -> None:
    response = client.get("/bodies", params={"system_id64": 100})
    assert response.status_code == 200
    body = response.json()
    assert body["system_id64"] == 100
    assert [item["body_id64"] for item in body["items"]] == [101]
    assert body["items"][0]["was_footfalled"] is None


def test_candidates_unknown_footfall_is_explicit(client: TestClient) -> None:
    response = client.get("/candidates", params={"system_id64": 100})
    assert response.status_code == 200
    body = response.json()
    assert body["footfall"] == "any"
    assert body["system_ids"] == [100]
    assert body["items"][0]["footfall_status"] == "unknown"
    assert body["items"][0]["was_footfalled"] is None


def test_candidates_multiple_systems_and_footfall_filter(client: TestClient) -> None:
    response = client.get(
        "/candidates",
        params={"system_ids": "100,200", "footfall": "untouched"},
    )
    assert response.status_code == 200
    body = response.json()
    assert body["system_ids"] == [100, 200]
    assert [item["footfall_status"] for item in body["items"]] == ["untouched"]
    assert body["items"][0]["was_footfalled"] is False


def test_candidates_visited_filter(client: TestClient) -> None:
    response = client.get(
        "/candidates",
        params={"system_id64": [100, 200], "footfall": "visited"},
    )
    assert response.status_code == 200
    items = response.json()["items"]
    assert len(items) == 1
    assert items[0]["footfall_status"] == "visited"


def test_candidates_require_system_ids(client: TestClient) -> None:
    response = client.get("/candidates")
    assert response.status_code == 422
    assert "at least one system" in response.json()["detail"]


def test_candidates_expose_and_filter_tier(
    client: TestClient,
    repository: FakeRepository,
) -> None:
    response = client.get("/candidates", params={"system_id64": 100})
    assert response.status_code == 200
    body = response.json()
    assert body["tier"] == "any"
    # 201 K / 0.31 g falls outside the high-confidence band.
    assert body["items"][0]["tier"] == "standard"

    repository.candidates[0] = {**repository.candidates[0], "tier": "high"}
    high = client.get("/candidates", params={"system_id64": 100, "tier": "high"})
    assert high.status_code == 200
    assert high.json()["tier"] == "high"
    assert [item["body_id64"] for item in high.json()["items"]] == [101]

    standard = client.get(
        "/candidates",
        params={"system_id64": 100, "tier": "standard"},
    )
    assert standard.json()["items"] == []


def test_candidates_reject_invalid_ids(client: TestClient) -> None:
    response = client.get("/candidates", params={"system_ids": "100,not-a-number"})
    assert response.status_code == 422
    assert "invalid system id" in response.json()["detail"]

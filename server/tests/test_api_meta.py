"""Small smoke tests for meta endpoints and JWT rejection."""

from __future__ import annotations

from fastapi.testclient import TestClient

from tests.conftest import API_KEY


def test_health(client: TestClient) -> None:
    response = client.get("/health")
    assert response.status_code == 200
    assert response.json()["status"] == "ok"


def test_index_lists_known_endpoints(client: TestClient) -> None:
    response = client.get("/")
    assert response.status_code == 200
    assert "/candidates" in response.json()["endpoints"]


def test_tampered_jwt_is_rejected(client: TestClient) -> None:
    token = client.post("/auth", json={"api_key": API_KEY}).json()["access_token"]
    tampered = f"{token[:-1]}{'A' if token[-1] != 'A' else 'B'}"
    response = client.post(
        "/push/inara",
        headers={"Authorization": f"Bearer {tampered}"},
        json={"events": []},
    )
    assert response.status_code == 401

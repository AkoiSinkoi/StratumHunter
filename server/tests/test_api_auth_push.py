"""Tests for API-key auth and the authenticated Inara push endpoint."""

from __future__ import annotations

from fastapi.testclient import TestClient

from app.main import create_app
from app.services.inara import InaraError
from tests.conftest import (
    API_KEY,
    FakeInaraClient,
    FakeRepository,
    FakeSpanshClient,
    make_settings,
)

EVENT = {
    "eventName": "FSDJump",
    "eventTimestamp": "2026-11-16T10:00:00Z",
    "eventData": {"StarSystem": "Test System", "SystemAddress": 100},
}


def test_auth_rejects_missing_and_invalid_keys(client: TestClient) -> None:
    missing = client.post("/auth", json={})
    assert missing.status_code == 422

    invalid = client.post("/auth", json={"api_key": "wrong"})
    assert invalid.status_code == 401
    assert invalid.headers["www-authenticate"] == "Bearer"


def test_auth_returns_bearer_token(client: TestClient) -> None:
    response = client.post("/auth", json={"api_key": API_KEY})
    assert response.status_code == 200
    body = response.json()
    assert body["token_type"] == "bearer"
    assert body["expires_in"] == 3600
    assert body["access_token"].count(".") == 2


def test_auth_is_unavailable_without_configured_keys() -> None:
    app = create_app(
        settings=make_settings(api_keys=frozenset()),
        repository=FakeRepository(),
        spansh_client=FakeSpanshClient(),
        inara_client=FakeInaraClient(),
    )
    with TestClient(app) as client:
        response = client.post("/auth", json={"api_key": API_KEY})
    assert response.status_code == 503


def test_push_requires_bearer_token(client: TestClient) -> None:
    response = client.post("/push/inara", json={"events": [EVENT]})
    assert response.status_code == 401


def test_push_uses_request_credentials(
    client: TestClient,
    inara_client: FakeInaraClient,
    auth_headers: dict[str, str],
) -> None:
    response = client.post(
        "/push/inara",
        headers=auth_headers,
        json={
            "credentials": {
                "api_key": "inara-key",
                "commander_name": "Jameson",
                "commander_frontier_id": "F123",
            },
            "events": [EVENT],
        },
    )
    assert response.status_code == 200
    body = response.json()
    assert body["accepted_events"] == 1
    assert body["batches"] == 1
    assert inara_client.credentials is not None
    assert inara_client.credentials.api_key == "inara-key"
    assert inara_client.events[0]["eventName"] == "FSDJump"
    assert "inara-key" not in response.text


def test_push_uses_server_fallback_credentials() -> None:
    inara_client = FakeInaraClient()
    app = create_app(
        settings=make_settings(
            inara_api_key="server-inara-key",
            inara_commander_name="Server Commander",
            inara_commander_frontier_id="F999",
        ),
        repository=FakeRepository(),
        spansh_client=FakeSpanshClient(),
        inara_client=inara_client,
    )
    with TestClient(app) as client:
        token = client.post("/auth", json={"api_key": API_KEY}).json()["access_token"]
        response = client.post(
            "/push/inara",
            headers={"Authorization": f"Bearer {token}"},
            json={"events": [EVENT]},
        )
    assert response.status_code == 200
    assert inara_client.credentials is not None
    assert inara_client.credentials.api_key == "server-inara-key"


def test_push_without_credentials_is_a_client_error(
    client: TestClient,
    auth_headers: dict[str, str],
) -> None:
    response = client.post(
        "/push/inara",
        headers=auth_headers,
        json={"events": [EVENT]},
    )
    assert response.status_code == 400
    assert "provide credentials" in response.json()["detail"]


def test_push_maps_inara_failure_to_bad_gateway(
    client: TestClient,
    inara_client: FakeInaraClient,
    auth_headers: dict[str, str],
) -> None:
    inara_client.error = InaraError("Inara rejected the batch: bad key")
    response = client.post(
        "/push/inara",
        headers=auth_headers,
        json={
            "credentials": {
                "api_key": "inara-key",
                "commander_name": "Jameson",
                "commander_frontier_id": "F123",
            },
            "events": [EVENT],
        },
    )
    assert response.status_code == 502
    assert "bad key" in response.json()["detail"]


def test_push_validates_event_shape(
    client: TestClient,
    auth_headers: dict[str, str],
) -> None:
    response = client.post(
        "/push/inara",
        headers=auth_headers,
        json={
            "credentials": {
                "api_key": "inara-key",
                "commander_name": "Jameson",
                "commander_frontier_id": "F123",
            },
            "events": [{"eventName": "FSDJump"}],
        },
    )
    assert response.status_code == 422

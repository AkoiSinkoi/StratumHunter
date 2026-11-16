"""Tests for the Spansh route proxy."""

from __future__ import annotations

from fastapi.testclient import TestClient

from app.services.spansh import SpanshError

EXACT_SHIP = {
    "fuel_power": 18.0,
    "fuel_multiplier": 0.012,
    "optimal_mass": 1050.0,
    "base_mass": 350.0,
    "tank_size": 32.0,
    "internal_tank_size": 1.0,
    "max_fuel_per_jump": 5.0,
}


def test_classic_route_forwards_form_values(
    client: TestClient,
    spansh_client: object,
) -> None:
    response = client.post(
        "/route",
        json={
            "mode": "classic",
            "source": 100,
            "destination": 200,
            "range": 30.5,
            "efficiency": 70,
            "via": [150],
            "supercharge_multiplier": 6,
        },
    )
    assert response.status_code == 200
    body = response.json()
    assert body["status"] == "queued"
    assert body["job"] == "job-123"
    assert body["upstream"]["status"] == "queued"
    assert spansh_client.endpoint == "route"  # type: ignore[attr-defined]
    form = spansh_client.form  # type: ignore[attr-defined]
    assert form["from"] == "100"
    assert form["to"] == "200"
    assert form["range"] == "30.5"
    assert form["efficiency"] == "70"
    assert form["via"] == ["150"]
    assert form["supercharge_multiplier"] == "6"


def test_exact_route_forwards_ship_fields(
    client: TestClient,
    spansh_client: object,
) -> None:
    response = client.post(
        "/route",
        json={
            "mode": "exact",
            "source": 100,
            "destination": 200,
            "is_supercharged": True,
            "use_injections": True,
            "ship_build": "build-1",
            **EXACT_SHIP,
        },
    )
    assert response.status_code == 200
    assert spansh_client.endpoint == "generic/route"  # type: ignore[attr-defined]
    form = spansh_client.form  # type: ignore[attr-defined]
    assert form["source"] == "100"
    assert form["destination"] == "200"
    assert form["is_supercharged"] == "1"
    assert form["use_injections"] == "1"
    assert form["fuel_power"] == "18"
    assert form["optimal_mass"] == "1050"
    assert form["ship_build"] == "build-1"
    assert form["algorithm"] == "optimistic"
    assert form["max_time"] == "60"
    assert form["refuel_every_scoopable"] == "1"


def test_plot_route_validates_required_fields(client: TestClient) -> None:
    response = client.post("/route", json={"source": 100})
    assert response.status_code == 422


def test_exact_route_requires_ship_fields(client: TestClient) -> None:
    response = client.post(
        "/route",
        json={"mode": "exact", "source": 100, "destination": 200},
    )
    assert response.status_code == 422
    assert "mode=exact requires these ship fields" in response.text


def test_plot_route_rejects_unknown_algorithm(client: TestClient) -> None:
    response = client.post(
        "/route",
        json={
            "mode": "exact",
            "source": 100,
            "destination": 200,
            "algorithm": "not-a-real-algorithm",
            **EXACT_SHIP,
        },
    )
    assert response.status_code == 422


def test_plot_route_maps_upstream_failure(
    client: TestClient,
    spansh_client: object,
) -> None:
    spansh_client.error = SpanshError("Spansh returned HTTP 500")  # type: ignore[attr-defined]
    response = client.post(
        "/route",
        json={"source": 100, "destination": 200, "range": 30},
    )
    assert response.status_code == 502
    assert "HTTP 500" in response.json()["detail"]


def test_route_result_is_proxied(
    client: TestClient,
    spansh_client: object,
) -> None:
    response = client.get("/route/job-123")
    assert response.status_code == 200
    assert response.json()["result"] == spansh_client.result  # type: ignore[attr-defined]
    assert spansh_client.job_id == "job-123"  # type: ignore[attr-defined]


def test_route_result_rejects_unsafe_job_id(client: TestClient) -> None:
    response = client.get("/route/not%20safe")
    assert response.status_code == 422

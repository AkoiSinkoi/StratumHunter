"""Unit tests for the Spansh and Inara HTTP clients."""

from __future__ import annotations

import asyncio
import json
from collections.abc import Mapping, Sequence
from typing import Any

import httpx
import pytest

from app.models.inara import InaraCredentials
from app.services.inara import InaraClient, InaraError
from app.services.spansh import SpanshClient, SpanshError


def test_spansh_client_posts_form_and_decodes_json() -> None:
    seen: dict[str, Any] = {}

    def handler(request: httpx.Request) -> httpx.Response:
        seen["method"] = request.method
        seen["url"] = str(request.url)
        seen["body"] = request.content.decode()
        return httpx.Response(200, json={"status": "queued", "job": "job-1"})

    async def run() -> dict[str, Any]:
        client = SpanshClient(
            base_url="https://spansh.example/api",
            transport=httpx.MockTransport(handler),
        )
        try:
            return await client.plot_route({"source": "100", "range": "30"})
        finally:
            await client.close()

    result = asyncio.run(run())
    assert result["job"] == "job-1"
    assert seen["method"] == "POST"
    assert seen["url"] == "https://spansh.example/api/generic/route"
    assert "source=100" in seen["body"]
    assert "range=30" in seen["body"]


def test_spansh_client_maps_http_and_shape_errors() -> None:
    def http_error(_: httpx.Request) -> httpx.Response:
        return httpx.Response(503, text="down")

    async def run() -> None:
        client = SpanshClient(
            base_url="https://spansh.example/api",
            transport=httpx.MockTransport(http_error),
        )
        try:
            with pytest.raises(SpanshError, match="HTTP 503"):
                await client.plot_route({"source": "100"})
        finally:
            await client.close()

    asyncio.run(run())


def test_spansh_client_includes_upstream_error_text() -> None:
    def bad_request(_: httpx.Request) -> httpx.Response:
        return httpx.Response(400, json={"error": "ship details are invalid"})

    async def run() -> None:
        client = SpanshClient(
            base_url="https://spansh.example/api",
            transport=httpx.MockTransport(bad_request),
        )
        try:
            with pytest.raises(SpanshError, match="ship details are invalid"):
                await client.plot_route({"source": "100"}, endpoint="generic/route")
        finally:
            await client.close()

    asyncio.run(run())


def test_inara_client_chunks_events_and_sends_header() -> None:
    requests: list[dict[str, Any]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        requests.append(
            {
                "url": str(request.url),
                "body": json.loads(request.content),
            }
        )
        return httpx.Response(
            200,
            json={
                "header": {"status": 200, "statusText": "OK"},
                "events": [{"status": 200}],
            },
        )

    credentials = InaraCredentials(
        api_key="secret",
        commander_name="Jameson",
        commander_frontier_id="F123",
    )
    events: Sequence[Mapping[str, Any]] = [
        {"eventName": "FSDJump", "eventTimestamp": "2026-11-16T10:00:00Z"},
        {"eventName": "Docked", "eventTimestamp": "2026-11-16T10:01:00Z"},
        {"eventName": "Scan", "eventTimestamp": "2026-11-16T10:02:00Z"},
    ]

    async def run() -> list[dict[str, Any]]:
        client = InaraClient(
            base_url="https://inara.example/api/v1",
            max_batch_size=2,
            transport=httpx.MockTransport(handler),
        )
        try:
            return await client.push(credentials, events)
        finally:
            await client.close()

    responses = asyncio.run(run())
    assert len(responses) == 2
    assert [len(item["body"]["events"]) for item in requests] == [2, 1]
    assert requests[0]["url"] == "https://inara.example/api/v1/"
    assert requests[0]["body"]["header"]["APIkey"] == "secret"
    assert requests[0]["body"]["header"]["commanderName"] == "Jameson"
    assert requests[0]["body"]["header"]["isBeingDeveloped"] is False


def test_inara_client_rejects_non_200_header_status() -> None:
    def handler(_: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            json={"header": {"status": 401, "statusText": "Invalid API key"}},
        )

    credentials = InaraCredentials(
        api_key="bad",
        commander_name="Jameson",
        commander_frontier_id="F123",
    )

    async def run() -> None:
        client = InaraClient(
            base_url="https://inara.example/api/v1",
            transport=httpx.MockTransport(handler),
        )
        try:
            with pytest.raises(InaraError, match="Invalid API key"):
                await client.push(
                    credentials,
                    [{"eventName": "FSDJump", "eventTimestamp": "2026-11-16T10:00:00Z"}],
                )
        finally:
            await client.close()

    asyncio.run(run())

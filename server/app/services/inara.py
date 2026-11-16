"""Inara API v1 batch client.

Inara accepts a JSON ``header`` + ``events`` body at ``/api/v1/``.  The API key
and commander identity are supplied per request; they are never persisted in
phase 0.2.  The client splits large batches because Inara's public guidance
recommends small, infrequent requests.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from typing import Any

import httpx

from app.models.inara import InaraCredentials


class InaraError(RuntimeError):
    """Inara rejected a request or returned an invalid response."""


class InaraClient:
    def __init__(
        self,
        *,
        base_url: str,
        timeout: float = 30.0,
        max_batch_size: int = 100,
        app_name: str = "Stratum Hunter",
        app_version: str = "0.2.0",
        being_developed: bool = False,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        if max_batch_size < 1:
            raise ValueError("max_batch_size must be positive")
        self._base_url = base_url.rstrip("/")
        self._max_batch_size = max_batch_size
        self._app_name = app_name
        self._app_version = app_version
        self._being_developed = being_developed
        self._client = httpx.AsyncClient(
            timeout=timeout,
            transport=transport,
            headers={"User-Agent": "StratumHunter/0.2"},
        )

    async def push(
        self,
        credentials: InaraCredentials,
        events: Sequence[Mapping[str, Any]],
    ) -> list[dict[str, Any]]:
        """Send events in chunks and return one response per chunk."""

        responses: list[dict[str, Any]] = []
        for start in range(0, len(events), self._max_batch_size):
            batch = list(events[start : start + self._max_batch_size])
            if not batch:
                continue
            body = {
                "header": {
                    "appName": self._app_name,
                    "appVersion": self._app_version,
                    "isBeingDeveloped": self._being_developed,
                    "APIkey": credentials.api_key,
                    "commanderName": credentials.commander_name,
                    "commanderFrontierID": credentials.commander_frontier_id,
                },
                "events": batch,
            }
            try:
                response = await self._client.post(
                    f"{self._base_url}/",
                    json=body,
                )
            except httpx.HTTPError as exc:
                raise InaraError("could not reach Inara") from exc
            payload = self._decode(response)
            header = payload.get("header")
            if isinstance(header, dict):
                status = header.get("status")
                if isinstance(status, int) and status != 200:
                    message = header.get("statusText") or f"status {status}"
                    raise InaraError(f"Inara rejected the batch: {message}")
            responses.append(payload)
        return responses

    def _decode(self, response: httpx.Response) -> dict[str, Any]:
        if response.status_code >= 400:
            raise InaraError(f"Inara returned HTTP {response.status_code}")
        try:
            payload = response.json()
        except ValueError as exc:
            raise InaraError("Inara returned invalid JSON") from exc
        if not isinstance(payload, dict):
            raise InaraError("Inara returned an unexpected JSON shape")
        return payload

    async def close(self) -> None:
        await self._client.aclose()

"""HTTP client for the Spansh galaxy endpoints.

These endpoints are what the spansh.co.uk frontend uses; they are not in the
public OpenAPI document, so they were verified against the live service:

* ``GET /api/search/systems?q=<name>`` returns ``{"count": ..., "results":
  [{"id64", "name", "x", "y", "z"}]}``.  The search is fuzzy and the server
  returns a fixed page of ten results; ``size``/``offset`` are ignored.
* ``GET /api/system/{id64}`` returns ``{"record": {"bodies": [...]}}`` where the
  bodies are summary objects (no gravity, temperature or pressure).
* ``GET /api/body/{id64}`` returns the full body record, including
  ``gravity``, ``surface_temperature``, ``surface_pressure`` and ``atmosphere``.

A system lookup therefore costs one request plus one request per interesting
body.  The repository filters by ``subtype`` before fetching full records.
"""

from __future__ import annotations

from typing import Any

import httpx

from app.services.spansh import SpanshError, error_detail


class SpanshGalaxyClient:
    """Async client for the Spansh galaxy lookup endpoints."""

    def __init__(
        self,
        *,
        base_url: str,
        timeout: float = 60.0,
        max_result_bytes: int = 5_000_000,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        self._base_url = base_url.rstrip("/")
        self._max_result_bytes = max_result_bytes
        self._client = httpx.AsyncClient(
            timeout=timeout,
            transport=transport,
            headers={"User-Agent": "StratumHunter/0.2"},
        )

    async def search_systems(self, query: str) -> list[dict[str, Any]]:
        payload = await self._get_json(
            "/search/systems",
            params={"q": query},
        )
        if not isinstance(payload, dict):
            return []
        results = payload.get("results")
        if not isinstance(results, list):
            return []
        return [item for item in results if isinstance(item, dict)]

    async def get_system(self, system_id64: int) -> dict[str, Any] | None:
        return await self._get_record(f"/system/{system_id64}")

    async def get_body(self, body_id64: int) -> dict[str, Any] | None:
        return await self._get_record(f"/body/{body_id64}")

    async def _get_record(self, path: str) -> dict[str, Any] | None:
        payload = await self._get_json(path, allow_404=True)
        if not isinstance(payload, dict):
            return None
        record = payload.get("record")
        return record if isinstance(record, dict) else None

    async def _get_json(
        self,
        path: str,
        *,
        params: dict[str, Any] | None = None,
        allow_404: bool = False,
    ) -> Any:
        url = f"{self._base_url}{path}"
        try:
            response = await self._client.get(url, params=params)
        except httpx.HTTPError as exc:
            raise SpanshError("could not reach Spansh") from exc

        if response.status_code == 404 and allow_404:
            return None
        if len(response.content) > self._max_result_bytes:
            raise SpanshError("Spansh response is too large")
        if response.status_code >= 400:
            detail = error_detail(response)
            suffix = f": {detail}" if detail else ""
            raise SpanshError(
                f"Spansh returned HTTP {response.status_code}{suffix}"
            )
        try:
            return response.json()
        except ValueError as exc:
            raise SpanshError("Spansh returned invalid JSON") from exc

    async def close(self) -> None:
        await self._client.aclose()

"""HTTP client for the Spansh galaxy endpoints.

These endpoints are what the spansh.co.uk frontend uses; they are not in the
public OpenAPI document, so they were verified against the live service:

* ``GET /api/search/systems?q=<name>`` returns ``{"count": ..., "results":
  [{"id64", "name", "x", "y", "z"}]}``.  The search is fuzzy and the server
  returns a fixed page of ten results; ``size``/``offset`` are ignored.
* ``GET /api/system/{id64}`` returns ``{"record": {"bodies": [...]}}`` where the
  bodies are summary objects (no gravity, temperature or pressure).
* ``POST /api/bodies/search`` returns full body rows for a filter; filtering by
  ``system_id64`` gives every body of one system in one paginated answer.
* ``GET /api/body/{id}`` returns the full body record.  The path segment is the
  exact ``id`` from a search row, a decimal string: the numeric ``id64`` in a
  system summary is a JSON number and loses its last digits above ``2**53``.

A system lookup therefore costs one request for the record plus one body search
for its bodies; the repository no longer fetches each body separately.
"""

from __future__ import annotations

from typing import Any

import httpx

from app.services.spansh import SpanshError, error_detail

_SEARCH_PAGE_SIZE = 500
_MAX_SEARCH_PAGES = 50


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

    async def get_body(self, body_id: int | str) -> dict[str, Any] | None:
        """One full body record by its exact ``id`` from a search row.

        ``body_id`` must be that exact decimal value.  An ``id64`` taken from a
        system summary is a rounded JSON number and asks for a body that does
        not exist.
        """
        return await self._get_record(f"/body/{body_id}")

    async def bodies_in_system(self, system_id64: int) -> list[dict[str, Any]]:
        """Every body of one system, with exact ids and full fields.

        The body search is the only endpoint that returns a body's exact string
        ``id`` together with gravity, atmosphere, temperature and pressure.
        Filtering by ``system_id64`` keeps the answer to one system; subtype and
        landability are left to the caller because the repository and the
        terraform screen want different sets.  Pages stop at the first short
        answer, exactly like the site's own paging.
        """
        rows: list[dict[str, Any]] = []
        for page in range(_MAX_SEARCH_PAGES):
            payload = await self._post_json(
                "/bodies/search",
                {
                    "size": _SEARCH_PAGE_SIZE,
                    "page": page,
                    "filters": {"system_id64": {"value": system_id64}},
                },
            )
            if not isinstance(payload, dict):
                break
            chunk = payload.get("results")
            if not isinstance(chunk, list) or not chunk:
                break
            rows.extend(item for item in chunk if isinstance(item, dict))
            if len(chunk) < _SEARCH_PAGE_SIZE:
                break
        return rows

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
        return self._decode(response, allow_404=allow_404)

    async def _post_json(
        self,
        path: str,
        payload: dict[str, Any],
        *,
        allow_404: bool = False,
    ) -> Any:
        url = f"{self._base_url}{path}"
        try:
            response = await self._client.post(url, json=payload)
        except httpx.HTTPError as exc:
            raise SpanshError("could not reach Spansh") from exc
        return self._decode(response, allow_404=allow_404)

    def _decode(self, response: httpx.Response, *, allow_404: bool) -> Any:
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

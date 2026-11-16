"""HTTP client for the Spansh Galaxy Plotter API.

The public data API is documented at https://docs.spansh.co.uk.  The plotter
endpoint is not part of that OpenAPI document, so the path and form fields were
verified against the JavaScript client served by spansh.co.uk:

* POST https://spansh.co.uk/api/route          (classic, form encoded)
* POST https://spansh.co.uk/api/generic/route  (exact, form encoded)
* GET  https://spansh.co.uk/api/results/{job}  (result polling)

Spansh queues route calculations.  A successful submit returns
``{"status": "queued", "job": "..."}``; the caller polls the result endpoint.
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any
from urllib.parse import quote

import httpx


class SpanshError(RuntimeError):
    """A Spansh request failed or returned an invalid response."""


class SpanshClient:
    def __init__(
        self,
        *,
        base_url: str,
        timeout: float = 90.0,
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

    async def plot_route(
        self,
        form: Mapping[str, Any],
        *,
        endpoint: str = "generic/route",
    ) -> dict[str, Any]:
        url = f"{self._base_url}/{endpoint.lstrip('/')}"
        try:
            response = await self._client.post(url, data=dict(form))
        except httpx.HTTPError as exc:
            raise SpanshError("could not reach Spansh") from exc
        return self._decode(response)

    async def get_result(self, job_id: str) -> dict[str, Any]:
        url = f"{self._base_url}/results/{quote(job_id, safe='')}"
        try:
            response = await self._client.get(url)
        except httpx.HTTPError as exc:
            raise SpanshError("could not reach Spansh") from exc
        return self._decode(response)

    def _decode(self, response: httpx.Response) -> dict[str, Any]:
        if len(response.content) > self._max_result_bytes:
            raise SpanshError("Spansh response is too large")
        if response.status_code >= 400:
            detail = _error_detail(response)
            suffix = f": {detail}" if detail else ""
            raise SpanshError(
                f"Spansh returned HTTP {response.status_code}{suffix}"
            )
        try:
            payload = response.json()
        except ValueError as exc:
            raise SpanshError("Spansh returned invalid JSON") from exc
        if not isinstance(payload, dict):
            raise SpanshError("Spansh returned an unexpected JSON shape")
        return payload

    async def close(self) -> None:
        await self._client.aclose()


def _error_detail(response: httpx.Response) -> str | None:
    """Extract a short error message from a Spansh error response."""

    try:
        payload = response.json()
    except ValueError:
        return None
    if not isinstance(payload, dict):
        return None
    error = payload.get("error")
    if not isinstance(error, str) or not error:
        return None
    return error[:500]

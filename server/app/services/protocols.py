"""Structural interfaces for injectable service clients."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from typing import Any, Protocol

from app.models.inara import InaraCredentials


class SpanshRouteClient(Protocol):
    async def plot_route(
        self,
        form: Mapping[str, Any],
        *,
        endpoint: str = "generic/route",
    ) -> dict[str, Any]: ...

    async def get_result(self, job_id: str) -> dict[str, Any]: ...

    async def close(self) -> None: ...


class InaraPushClient(Protocol):
    async def push(
        self,
        credentials: InaraCredentials,
        events: Sequence[Mapping[str, Any]],
    ) -> list[dict[str, Any]]: ...

    async def close(self) -> None: ...

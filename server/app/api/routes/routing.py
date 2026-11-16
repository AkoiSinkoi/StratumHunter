"""Spansh Galaxy Plotter proxy endpoints."""

from __future__ import annotations

from typing import Annotated, Any

from fastapi import APIRouter, Depends, HTTPException, Path, status
from pydantic import BaseModel

from app.api.deps import get_spansh_client
from app.models.route import RouteRequest, RouteResponse, RouteResultResponse
from app.services.protocols import SpanshRouteClient
from app.services.spansh import SpanshError

router = APIRouter(tags=["route"])


class _ErrorDetail(BaseModel):
    detail: str


@router.post(
    "/route",
    response_model=RouteResponse,
    responses={502: {"model": _ErrorDetail}},
)
async def plot_route(
    request: RouteRequest,
    client: Annotated[SpanshRouteClient, Depends(get_spansh_client)],
) -> RouteResponse:
    endpoint = "route" if request.mode == "classic" else "generic/route"
    try:
        upstream: dict[str, Any] = await client.plot_route(
            request.to_spansh_form(),
            endpoint=endpoint,
        )
    except SpanshError as exc:
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail=str(exc),
        ) from exc
    job = upstream.get("job")
    error = upstream.get("error")
    return RouteResponse(
        status=str(upstream.get("status", "unknown")),
        job=job if isinstance(job, str) else None,
        error=error if isinstance(error, str) else None,
        upstream=upstream,
    )


@router.get(
    "/route/{job_id}",
    response_model=RouteResultResponse,
    responses={502: {"model": _ErrorDetail}},
)
async def get_route_result(
    job_id: Annotated[str, Path(min_length=1, max_length=128, pattern=r"^[A-Za-z0-9_-]+$")],
    client: Annotated[SpanshRouteClient, Depends(get_spansh_client)],
) -> RouteResultResponse:
    try:
        result = await client.get_result(job_id)
    except SpanshError as exc:
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail=str(exc),
        ) from exc
    return RouteResultResponse(result=result)

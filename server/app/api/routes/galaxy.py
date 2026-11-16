"""Read-only system, body and candidate endpoints."""

from __future__ import annotations

from collections.abc import Mapping
from typing import Annotated, Any

from fastapi import APIRouter, Depends, HTTPException, Path, Query, status

from app.api.deps import get_repository
from app.db.loaders.spansh import tier_from_values
from app.db.repository import GalaxyRepository
from app.models.galaxy import (
    BodyList,
    BodyOut,
    CandidateList,
    CandidateOut,
    FootfallFilter,
    SystemList,
    SystemOut,
    TierFilter,
)

router = APIRouter(tags=["galaxy"])

MAX_SYSTEM_IDS = 100
UNPROCESSABLE = 422


@router.get("/systems", response_model=SystemList)
async def search_systems(
    repository: Annotated[GalaxyRepository, Depends(get_repository)],
    q: Annotated[
        str | None,
        Query(min_length=1, max_length=100, description="Case-insensitive name search"),
    ] = None,
    id64: Annotated[
        int | None,
        Query(gt=0, description="Exact system ID64"),
    ] = None,
    limit: Annotated[int, Query(ge=1, le=100)] = 20,
    offset: Annotated[int, Query(ge=0)] = 0,
) -> SystemList:
    if q is None and id64 is None:
        raise HTTPException(
            status_code=UNPROCESSABLE,
            detail="provide q or id64",
        )
    rows = await repository.search_systems(
        query=q,
        system_id64=id64,
        limit=limit,
        offset=offset,
    )
    return SystemList(
        items=[SystemOut.model_validate(row) for row in rows],
        limit=limit,
        offset=offset,
    )


@router.get("/systems/{system_id64}", response_model=SystemOut)
async def get_system(
    system_id64: Annotated[int, Path(gt=0)],
    repository: Annotated[GalaxyRepository, Depends(get_repository)],
) -> SystemOut:
    row = await repository.get_system(system_id64)
    if row is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="system not found")
    return SystemOut.model_validate(row)


@router.get("/bodies", response_model=BodyList)
async def list_bodies(
    repository: Annotated[GalaxyRepository, Depends(get_repository)],
    system_id64: Annotated[int, Query(gt=0)],
    limit: Annotated[int, Query(ge=1, le=1000)] = 100,
    offset: Annotated[int, Query(ge=0)] = 0,
) -> BodyList:
    rows = await repository.list_bodies(
        system_id64=system_id64,
        limit=limit,
        offset=offset,
    )
    return BodyList(
        items=[BodyOut.model_validate(row) for row in rows],
        system_id64=system_id64,
        limit=limit,
        offset=offset,
    )


@router.get("/candidates", response_model=CandidateList)
async def list_candidates(
    repository: Annotated[GalaxyRepository, Depends(get_repository)],
    system_id64: Annotated[
        list[int] | None,
        Query(description="Repeat for multiple systems"),
    ] = None,
    system_ids: Annotated[
        str | None,
        Query(description="Comma-separated system IDs, e.g. 1,2,3"),
    ] = None,
    footfall: Annotated[
        FootfallFilter,
        Query(description="Filter by journal-known footfall state"),
    ] = "any",
    tier: Annotated[
        TierFilter,
        Query(description="high = narrow high-precision band, standard = rest"),
    ] = "any",
    limit: Annotated[int, Query(ge=1, le=1000)] = 100,
    offset: Annotated[int, Query(ge=0)] = 0,
) -> CandidateList:
    requested = _parse_system_ids(system_id64, system_ids)
    rows = await repository.list_candidates(
        system_ids=requested,
        footfall=footfall,
        tier=tier,
        limit=limit,
        offset=offset,
    )
    return CandidateList(
        items=[_to_candidate(row) for row in rows],
        system_ids=requested,
        footfall=footfall,
        tier=tier,
        limit=limit,
        offset=offset,
    )


def _parse_system_ids(
    repeated: list[int] | None,
    comma_separated: str | None,
) -> list[int]:
    values = list(repeated or [])
    if comma_separated:
        for token in comma_separated.split(","):
            token = token.strip()
            if not token:
                continue
            try:
                values.append(int(token))
            except ValueError as exc:
                raise HTTPException(
                    status_code=UNPROCESSABLE,
                    detail=f"invalid system id: {token!r}",
                ) from exc
    unique = list(dict.fromkeys(values))
    if not unique:
        raise HTTPException(
            status_code=UNPROCESSABLE,
            detail="provide at least one system_id64 or system_ids",
        )
    if any(value <= 0 for value in unique):
        raise HTTPException(
            status_code=UNPROCESSABLE,
            detail="system IDs must be positive",
        )
    if len(unique) > MAX_SYSTEM_IDS:
        raise HTTPException(
            status_code=UNPROCESSABLE,
            detail=f"at most {MAX_SYSTEM_IDS} system IDs are allowed",
        )
    return unique


def _to_candidate(row: Mapping[str, Any]) -> CandidateOut:
    # Repository rows are mappings.  Keep the conversion explicit so the
    # API's three-state footfall contract is visible in one place.
    data = dict(row)
    value = data.get("was_footfalled")
    if value is None:
        data["footfall_status"] = "unknown"
    elif value:
        data["footfall_status"] = "visited"
    else:
        data["footfall_status"] = "untouched"
    if data.get("tier") is None:
        data["tier"] = tier_from_values(
            data.get("gravity"), data.get("surface_temperature")
        )
    return CandidateOut.model_validate(data)

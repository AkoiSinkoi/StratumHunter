"""Authenticated Inara batch push."""

from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, status

from app.api.deps import get_inara_client, get_settings, require_push_scope
from app.config import Settings
from app.models.auth import TokenPayload
from app.models.inara import InaraCredentials, InaraPushRequest, InaraPushResponse
from app.services.inara import InaraError
from app.services.protocols import InaraPushClient

router = APIRouter(tags=["push"])


@router.post(
    "/push/inara",
    response_model=InaraPushResponse,
    responses={
        400: {"description": "Inara credentials are missing"},
        401: {"description": "Missing or invalid JWT"},
        403: {"description": "JWT lacks the push scope"},
        502: {"description": "Inara rejected the request"},
    },
)
async def push_inara(
    request: InaraPushRequest,
    settings: Annotated[Settings, Depends(get_settings)],
    client: Annotated[InaraPushClient, Depends(get_inara_client)],
    _token: Annotated[TokenPayload, Depends(require_push_scope)],
) -> InaraPushResponse:
    credentials = request.credentials or _credentials_from_settings(settings)
    if credentials is None:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=(
                "provide credentials in the request or configure "
                "STRATUM_INARA_API_KEY, STRATUM_INARA_COMMANDER_NAME and "
                "STRATUM_INARA_COMMANDER_FRONTIER_ID"
            ),
        )
    events = [event.model_dump(mode="json") for event in request.events]
    try:
        responses = await client.push(credentials, events)
    except InaraError as exc:
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail=str(exc),
        ) from exc
    return InaraPushResponse(
        accepted_events=len(events),
        batches=len(responses),
        responses=responses,
    )


def _credentials_from_settings(settings: Settings) -> InaraCredentials | None:
    if not (
        settings.inara_api_key
        and settings.inara_commander_name
        and settings.inara_commander_frontier_id
    ):
        return None
    return InaraCredentials(
        api_key=settings.inara_api_key,
        commander_name=settings.inara_commander_name,
        commander_frontier_id=settings.inara_commander_frontier_id,
    )

"""API-key to JWT exchange."""

from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, status

from app.api.deps import get_settings
from app.config import Settings
from app.models.auth import AuthRequest, TokenResponse
from app.services.security import PUSH_SCOPE, authenticate_api_key, create_access_token

router = APIRouter(tags=["auth"])


@router.post(
    "/auth",
    response_model=TokenResponse,
    responses={
        401: {"description": "Invalid API key"},
        503: {"description": "Auth not configured"},
    },
)
async def issue_token(
    request: AuthRequest,
    settings: Annotated[Settings, Depends(get_settings)],
) -> TokenResponse:
    if not settings.api_keys:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="no API keys are configured",
        )
    subject = authenticate_api_key(request.api_key, settings.api_keys)
    if subject is None:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="invalid API key",
            headers={"WWW-Authenticate": "Bearer"},
        )
    token, expires_in = create_access_token(
        settings,
        subject=subject,
        scopes=[PUSH_SCOPE],
    )
    return TokenResponse(access_token=token, expires_in=expires_in)

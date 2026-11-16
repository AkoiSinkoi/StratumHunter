"""FastAPI dependencies shared by the route modules."""

from __future__ import annotations

from typing import Annotated

from fastapi import Depends, HTTPException, Request, status
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer

from app.config import Settings
from app.db.repository import GalaxyRepository
from app.models.auth import TokenPayload
from app.services.protocols import InaraPushClient, SpanshRouteClient
from app.services.security import PUSH_SCOPE, AuthError, decode_access_token

bearer_scheme = HTTPBearer(auto_error=False)


def get_settings(request: Request) -> Settings:
    return request.app.state.settings


def get_repository(request: Request) -> GalaxyRepository:
    return request.app.state.repository


def get_spansh_client(request: Request) -> SpanshRouteClient:
    return request.app.state.spansh_client


def get_inara_client(request: Request) -> InaraPushClient:
    return request.app.state.inara_client


async def require_token(
    credentials: Annotated[
        HTTPAuthorizationCredentials | None,
        Depends(bearer_scheme),
    ],
    settings: Annotated[Settings, Depends(get_settings)],
) -> TokenPayload:
    if credentials is None:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="missing bearer token",
            headers={"WWW-Authenticate": "Bearer"},
        )
    try:
        return decode_access_token(settings, credentials.credentials)
    except AuthError as exc:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail=str(exc),
            headers={"WWW-Authenticate": "Bearer"},
        ) from exc


async def require_push_scope(
    token: Annotated[TokenPayload, Depends(require_token)],
) -> TokenPayload:
    if PUSH_SCOPE not in token.scopes:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail=f"token requires the {PUSH_SCOPE} scope",
        )
    return token

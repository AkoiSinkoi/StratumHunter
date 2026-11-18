"""Authentication models."""

from __future__ import annotations

from pydantic import BaseModel, Field


class AuthRequest(BaseModel):
    api_key: str = Field(min_length=1, max_length=512)


class TokenResponse(BaseModel):
    access_token: str
    token_type: str = "bearer"
    expires_in: int


class TokenPayload(BaseModel):
    sub: str
    scopes: list[str] = Field(default_factory=list)
    exp: int
    iat: int

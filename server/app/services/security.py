"""JWT and API-key helpers.

Phase 0 uses a deliberately small auth model: an operator configures one or
more static API keys, exchanges one for a short-lived JWT at ``POST /auth``,
and uses that JWT for write operations.  Per-user keys can replace the static
list in phase 2 without changing the JWT verification path.
"""

from __future__ import annotations

import hashlib
import hmac
from datetime import UTC, datetime, timedelta

import jwt
from pydantic import ValidationError

from app.config import Settings
from app.models.auth import TokenPayload

PUSH_SCOPE = "push:inara"


class AuthError(ValueError):
    """Raised when an API key or JWT cannot be authenticated."""


def key_subject(api_key: str) -> str:
    """Return a stable, non-reversible identifier for an API key."""

    digest = hashlib.sha256(api_key.encode("utf-8")).hexdigest()
    return f"api-key:{digest[:16]}"


def authenticate_api_key(api_key: str, allowed_keys: frozenset[str]) -> str | None:
    """Return a JWT subject for a matching key, or ``None``.

    ``compare_digest`` avoids leaking the position of the first differing
    character.  The key itself is never logged or returned.
    """

    if not allowed_keys:
        return None
    matched = False
    for candidate in allowed_keys:
        if hmac.compare_digest(api_key, candidate):
            matched = True
    if not matched:
        return None
    return key_subject(api_key)


def create_access_token(
    settings: Settings,
    *,
    subject: str,
    scopes: list[str] | None = None,
) -> tuple[str, int]:
    """Create a signed JWT and return it together with its lifetime."""

    now = datetime.now(UTC)
    expires_at = now + timedelta(seconds=settings.jwt_ttl_seconds)
    payload = {
        "sub": subject,
        "scopes": scopes or [PUSH_SCOPE],
        "iat": int(now.timestamp()),
        "exp": int(expires_at.timestamp()),
    }
    token = jwt.encode(
        payload,
        settings.jwt_secret,
        algorithm=settings.jwt_algorithm,
    )
    return token, settings.jwt_ttl_seconds


def decode_access_token(settings: Settings, token: str) -> TokenPayload:
    """Validate a JWT and return its typed payload."""

    try:
        raw = jwt.decode(
            token,
            settings.jwt_secret,
            algorithms=[settings.jwt_algorithm],
            options={"require": ["exp", "iat", "sub"]},
        )
    except jwt.PyJWTError as exc:
        raise AuthError("invalid or expired token") from exc
    try:
        return TokenPayload.model_validate(raw)
    except ValidationError as exc:
        raise AuthError("invalid token payload") from exc

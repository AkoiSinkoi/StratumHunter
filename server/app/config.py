"""Runtime configuration for the Stratum Hunter API.

The service deliberately keeps configuration in environment variables rather
than a committed settings file: database credentials, JWT secrets and Inara
keys must never end up in Git.
"""

from __future__ import annotations

import os
from dataclasses import dataclass, field

DEFAULT_JWT_SECRET = "dev-only-change-me"


def _env(name: str, default: str) -> str:
    value = os.getenv(name)
    return value if value is not None and value != "" else default


def _env_int(name: str, default: int) -> int:
    raw = os.getenv(name)
    if raw is None or raw == "":
        return default
    try:
        return int(raw)
    except ValueError as exc:
        raise ValueError(f"{name} must be an integer, got {raw!r}") from exc


def _env_float(name: str, default: float) -> float:
    raw = os.getenv(name)
    if raw is None or raw == "":
        return default
    try:
        return float(raw)
    except ValueError as exc:
        raise ValueError(f"{name} must be a number, got {raw!r}") from exc


def _split_csv(raw: str) -> tuple[str, ...]:
    return tuple(item.strip() for item in raw.split(",") if item.strip())


@dataclass(frozen=True, slots=True)
class Settings:
    """All runtime knobs for the API."""

    database_url: str = "postgresql://localhost/stratum_hunter"
    # "postgres" answers from the loaded dump; "spansh" resolves single systems
    # on demand and needs no local database.
    galaxy_backend: str = "postgres"
    jwt_secret: str = DEFAULT_JWT_SECRET
    jwt_algorithm: str = "HS256"
    jwt_ttl_seconds: int = 3600
    api_keys: frozenset[str] = field(default_factory=frozenset)

    spansh_base_url: str = "https://spansh.co.uk/api"
    spansh_timeout_seconds: float = 90.0
    spansh_max_result_bytes: int = 5_000_000
    spansh_galaxy_cache_ttl_seconds: float = 300.0

    inara_base_url: str = "https://inara.cz/api/v1"
    inara_timeout_seconds: float = 30.0
    inara_max_batch_size: int = 100
    inara_app_name: str = "Stratum Hunter"
    inara_app_version: str = "0.2.0"
    inara_being_developed: bool = False
    inara_api_key: str | None = None
    inara_commander_name: str | None = None
    inara_commander_frontier_id: str | None = None

    cors_origins: tuple[str, ...] = (
        "http://localhost:5173",
        "http://127.0.0.1:5173",
    )

    @classmethod
    def from_env(cls) -> Settings:
        """Build settings from the process environment."""

        galaxy_backend = _env("STRATUM_GALAXY_BACKEND", "postgres").strip().lower()
        if galaxy_backend not in {"postgres", "spansh"}:
            raise ValueError(
                "STRATUM_GALAXY_BACKEND must be 'postgres' or 'spansh', "
                f"got {galaxy_backend!r}"
            )

        api_keys = frozenset(
            _split_csv(
                _env(
                    "STRATUM_API_KEYS",
                    _env("API_KEYS", ""),
                )
            )
        )
        cors_origins = _split_csv(
            _env(
                "STRATUM_CORS_ORIGINS",
                "http://localhost:5173,http://127.0.0.1:5173",
            )
        )
        return cls(
            database_url=_env(
                "STRATUM_DATABASE_URL",
                _env("DATABASE_URL", "postgresql://localhost/stratum_hunter"),
            ),
            galaxy_backend=galaxy_backend,
            jwt_secret=_env(
                "STRATUM_JWT_SECRET",
                _env("JWT_SECRET", DEFAULT_JWT_SECRET),
            ),
            jwt_ttl_seconds=_env_int("STRATUM_JWT_TTL_SECONDS", 3600),
            api_keys=api_keys,
            spansh_base_url=_env(
                "STRATUM_SPANSH_BASE_URL",
                "https://spansh.co.uk/api",
            ).rstrip("/"),
            spansh_timeout_seconds=_env_float("STRATUM_SPANSH_TIMEOUT_SECONDS", 90.0),
            spansh_max_result_bytes=_env_int(
                "STRATUM_SPANSH_MAX_RESULT_BYTES",
                5_000_000,
            ),
            spansh_galaxy_cache_ttl_seconds=_env_float(
                "STRATUM_SPANSH_GALAXY_CACHE_TTL_SECONDS",
                300.0,
            ),
            inara_base_url=_env(
                "STRATUM_INARA_BASE_URL",
                "https://inara.cz/api/v1",
            ).rstrip("/"),
            inara_timeout_seconds=_env_float("STRATUM_INARA_TIMEOUT_SECONDS", 30.0),
            inara_max_batch_size=_env_int("STRATUM_INARA_MAX_BATCH_SIZE", 100),
            inara_app_name=_env("STRATUM_INARA_APP_NAME", "Stratum Hunter"),
            inara_app_version=_env("STRATUM_INARA_APP_VERSION", "0.2.0"),
            inara_being_developed=_env(
                "STRATUM_INARA_BEING_DEVELOPED",
                "0",
            ).lower()
            in {"1", "true", "yes"},
            inara_api_key=os.getenv("STRATUM_INARA_API_KEY") or None,
            inara_commander_name=os.getenv("STRATUM_INARA_COMMANDER_NAME") or None,
            inara_commander_frontier_id=(
                os.getenv("STRATUM_INARA_COMMANDER_FRONTIER_ID") or None
            ),
            cors_origins=cors_origins,
        )

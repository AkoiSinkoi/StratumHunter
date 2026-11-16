"""PostgreSQL-backed repository for the read-only galaxy API.

The class imports psycopg lazily so unit tests and dry-run tooling can run on a
machine without a PostgreSQL driver or a running database.  Production
deployments install ``psycopg[binary,pool]`` from ``requirements.txt``.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from typing import Any, Protocol

from app.models.galaxy import FootfallFilter, TierFilter

SYSTEM_COLUMNS = """
    system_id64,
    name,
    x,
    y,
    z,
    allegiance,
    government,
    primary_economy,
    secondary_economy,
    security,
    population,
    body_count,
    main_star_subtype,
    main_star_spectral_class,
    updated_at
"""

BODY_COLUMNS = """
    body_id64,
    system_id64,
    body_id,
    name,
    type,
    sub_type,
    is_landable,
    gravity,
    surface_temperature,
    surface_pressure,
    atmosphere_type,
    distance_to_arrival,
    main_star,
    spectral_class,
    luminosity,
    solar_masses,
    solar_radius,
    earth_masses,
    radius,
    volcanism_type,
    terraforming_state,
    reserve_level,
    was_discovered,
    was_mapped,
    was_footfalled,
    footfall_source,
    updated_at
"""


class GalaxyRepository(Protocol):
    """Read operations required by the phase 0.2 API."""

    async def search_systems(
        self,
        *,
        query: str | None,
        system_id64: int | None,
        limit: int,
        offset: int,
    ) -> Sequence[Mapping[str, Any]]: ...

    async def get_system(
        self,
        system_id64: int,
    ) -> Mapping[str, Any] | None: ...

    async def list_bodies(
        self,
        *,
        system_id64: int,
        limit: int,
        offset: int,
    ) -> Sequence[Mapping[str, Any]]: ...

    async def list_candidates(
        self,
        *,
        system_ids: Sequence[int],
        footfall: FootfallFilter,
        tier: TierFilter = "any",
        limit: int,
        offset: int,
    ) -> Sequence[Mapping[str, Any]]: ...

    async def close(self) -> None: ...


class PostgresRepository:
    """Async psycopg pool with small, parameterised queries."""

    def __init__(
        self,
        dsn: str,
        *,
        min_size: int = 1,
        max_size: int = 10,
    ) -> None:
        self._dsn = dsn
        self._min_size = min_size
        self._max_size = max_size
        self._pool: Any | None = None

    async def _get_pool(self) -> Any:
        if self._pool is None:
            from psycopg_pool import AsyncConnectionPool  # type: ignore[import-not-found]

            pool = AsyncConnectionPool(
                self._dsn,
                min_size=self._min_size,
                max_size=self._max_size,
                open=False,
            )
            await pool.open()
            self._pool = pool
        return self._pool

    async def _fetch_all(
        self,
        query: str,
        params: Mapping[str, Any],
    ) -> list[dict[str, Any]]:
        from psycopg.rows import dict_row  # type: ignore[import-not-found]

        pool = await self._get_pool()
        async with (
            pool.connection() as connection,
            connection.cursor(row_factory=dict_row) as cursor,
        ):
            await cursor.execute(query, params)
            rows = await cursor.fetchall()
        return [dict(row) for row in rows]

    async def _fetch_one(
        self,
        query: str,
        params: Mapping[str, Any],
    ) -> dict[str, Any] | None:
        from psycopg.rows import dict_row

        pool = await self._get_pool()
        async with (
            pool.connection() as connection,
            connection.cursor(row_factory=dict_row) as cursor,
        ):
            await cursor.execute(query, params)
            row = await cursor.fetchone()
        return dict(row) if row is not None else None

    async def search_systems(
        self,
        *,
        query: str | None,
        system_id64: int | None,
        limit: int,
        offset: int,
    ) -> Sequence[Mapping[str, Any]]:
        conditions: list[str] = []
        params: dict[str, Any] = {"limit": limit, "offset": offset}
        if system_id64 is not None:
            conditions.append("system_id64 = %(system_id64)s")
            params["system_id64"] = system_id64
        if query:
            conditions.append("name ILIKE %(name_pattern)s")
            params["name_pattern"] = f"%{query}%"
        where = f" WHERE {' AND '.join(conditions)}" if conditions else ""
        sql = f"""
            SELECT {SYSTEM_COLUMNS}
            FROM systems
            {where}
            ORDER BY name
            LIMIT %(limit)s OFFSET %(offset)s
        """
        return await self._fetch_all(sql, params)

    async def get_system(self, system_id64: int) -> Mapping[str, Any] | None:
        sql = f"SELECT {SYSTEM_COLUMNS} FROM systems WHERE system_id64 = %(system_id64)s"
        return await self._fetch_one(sql, {"system_id64": system_id64})

    async def list_bodies(
        self,
        *,
        system_id64: int,
        limit: int,
        offset: int,
    ) -> Sequence[Mapping[str, Any]]:
        sql = f"""
            SELECT {BODY_COLUMNS}
            FROM bodies
            WHERE system_id64 = %(system_id64)s
            ORDER BY body_id
            LIMIT %(limit)s OFFSET %(offset)s
        """
        return await self._fetch_all(
            sql,
            {"system_id64": system_id64, "limit": limit, "offset": offset},
        )

    async def list_candidates(
        self,
        *,
        system_ids: Sequence[int],
        footfall: FootfallFilter,
        tier: TierFilter = "any",
        limit: int,
        offset: int,
    ) -> Sequence[Mapping[str, Any]]:
        if not system_ids:
            return []
        conditions = ["system_id64 = ANY(%(system_ids)s)"]
        if footfall == "untouched":
            conditions.append("was_footfalled IS FALSE")
        elif footfall == "visited":
            conditions.append("was_footfalled IS TRUE")
        if tier != "any":
            conditions.append("stratum_tier = %(tier)s")
        sql = f"""
            SELECT
                body_id64,
                system_id64,
                body_id,
                name,
                system_name,
                sub_type,
                is_landable,
                gravity,
                surface_temperature,
                surface_pressure,
                atmosphere_type,
                distance_to_arrival,
                was_discovered,
                was_mapped,
                was_footfalled,
                footfall_source,
                x,
                y,
                z,
                main_star_subtype,
                main_star_spectral_class,
                stratum_tier
            FROM v_stratum_candidates
            WHERE {' AND '.join(conditions)}
            ORDER BY system_id64, distance_to_arrival NULLS LAST, name
            LIMIT %(limit)s OFFSET %(offset)s
        """
        return await self._fetch_all(
            sql,
            {
                "system_ids": list(system_ids),
                "tier": tier,
                "limit": limit,
                "offset": offset,
            },
        )

    async def close(self) -> None:
        if self._pool is not None:
            await self._pool.close()
            self._pool = None

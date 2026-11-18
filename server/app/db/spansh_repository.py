"""On-demand galaxy repository backed by the public Spansh API.

Set ``STRATUM_GALAXY_BACKEND=spansh`` to answer single-system questions without
a local PostgreSQL copy of the Spansh dump.  This is a development and
field-checking mode: it costs a few HTTP requests per system and cannot answer
galaxy-wide queries.

The class implements the same :class:`~app.db.repository.GalaxyRepository`
protocol as :class:`~app.db.repository.PostgresRepository`, so routes, models
and tests are unchanged.  Switching to the full database is a single
environment variable, not a code change.

Data caveats in this mode:

* ``/systems?q=`` uses the Spansh fuzzy search, which is not a substring match
  and returns a fixed page of ten results.
* ``bodies`` in PostgreSQL stores only Stratum candidates, so ``/bodies`` and
  ``/candidates`` return candidate bodies only.
* Spansh exposes no journal flags, so ``was_footfalled`` is always ``None``
  (``footfall_status = unknown``).  ``footfall=untouched|visited`` honestly
  returns nothing until journal data exists.
"""

from __future__ import annotations

import math
import time
from collections import OrderedDict
from collections.abc import Mapping, Sequence
from typing import Any

from app.db.loaders.spansh import (
    BodyRecord,
    parse_timestamp,
    stratum_tier,
    tier_from_values,
)
from app.models.galaxy import FootfallFilter, TierFilter
from app.services.spansh import SpanshError
from app.services.spansh_galaxy import SpanshGalaxyClient

HMC_SUBTYPE = "High metal content world"


class _TTLCache:
    """Small bounded cache with per-entry expiry."""

    def __init__(self, ttl_seconds: float, max_entries: int) -> None:
        self._ttl_seconds = ttl_seconds
        self._max_entries = max_entries
        self._items: OrderedDict[Any, tuple[float, Any]] = OrderedDict()

    def get(self, key: Any) -> Any:
        entry = self._items.get(key)
        if entry is None:
            return None
        expires_at, value = entry
        if expires_at < time.monotonic():
            self._items.pop(key, None)
            return None
        self._items.move_to_end(key)
        return value

    def set(self, key: Any, value: Any) -> None:
        if self._max_entries <= 0 or self._ttl_seconds <= 0:
            return
        self._items[key] = (time.monotonic() + self._ttl_seconds, value)
        self._items.move_to_end(key)
        while len(self._items) > self._max_entries:
            self._items.popitem(last=False)

    def clear(self) -> None:
        self._items.clear()


class SpanshGalaxyRepository:
    """Read-only repository that resolves systems on demand from Spansh."""

    def __init__(
        self,
        client: SpanshGalaxyClient,
        *,
        cache_ttl_seconds: float = 300.0,
        cache_max_entries: int = 512,
    ) -> None:
        self._client = client
        self._systems = _TTLCache(cache_ttl_seconds, cache_max_entries)
        self._system_bodies = _TTLCache(cache_ttl_seconds, cache_max_entries)

    # -- GalaxyRepository protocol -----------------------------------------

    async def search_systems(
        self,
        *,
        query: str | None,
        system_id64: int | None,
        limit: int,
        offset: int,
    ) -> Sequence[Mapping[str, Any]]:
        if system_id64 is not None:
            row = await self.get_system(system_id64)
            if row is None or offset > 0:
                return []
            return [row]

        if not query:
            return []

        results = await self._client.search_systems(query)
        rows = [self._search_row(item) for item in results]
        return rows[offset : offset + limit]

    async def get_system(self, system_id64: int) -> Mapping[str, Any] | None:
        record = await self._get_system_record(system_id64)
        if record is None:
            return None
        row = self._system_row(record)
        bodies = await self._get_system_bodies(system_id64)
        row["main_star_spectral_class"] = self._main_star_spectral_class(bodies)
        return row

    async def list_bodies(
        self,
        *,
        system_id64: int,
        limit: int,
        offset: int,
    ) -> Sequence[Mapping[str, Any]]:
        rows = await self._candidate_body_rows(system_id64)
        rows.sort(key=lambda row: row["body_id"])
        return rows[offset : offset + limit]

    async def list_candidates(
        self,
        *,
        system_ids: Sequence[int],
        footfall: FootfallFilter,
        tier: TierFilter = "any",
        limit: int,
        offset: int,
    ) -> Sequence[Mapping[str, Any]]:
        if footfall != "any":
            # Spansh has no journal data, so every body is "unknown".
            return []
        rows: list[dict[str, Any]] = []
        for system_id64 in system_ids:
            rows.extend(await self._candidate_rows(system_id64))
        if tier != "any":
            rows = [row for row in rows if row.get("tier") == tier]
        rows.sort(
            key=lambda row: (
                row["system_id64"],
                row["distance_to_arrival"]
                if row.get("distance_to_arrival") is not None
                else math.inf,
                row["name"],
            )
        )
        return rows[offset : offset + limit]

    async def close(self) -> None:
        self._systems.clear()
        self._system_bodies.clear()
        await self._client.close()

    # -- Spansh access -----------------------------------------------------

    async def _get_system_record(self, system_id64: int) -> dict[str, Any] | None:
        cached = self._systems.get(system_id64)
        if cached is not None:
            return cached
        record = await self._client.get_system(system_id64)
        if record is not None:
            self._systems.set(system_id64, record)
        return record

    async def _get_system_bodies(self, system_id64: int) -> list[dict[str, Any]]:
        """Body-search rows for one system, with exact string ids.

        A system summary cannot supply them: its ``id`` and ``id64`` are JSON
        numbers rounded above ``2**53``, so ``/body/{that number}`` asks for a
        body that does not exist.  The search is cached per system because both
        ``get_system`` and the candidate list need the same rows.
        """
        cached = self._system_bodies.get(system_id64)
        if isinstance(cached, list):
            return cached
        try:
            rows = await self._client.bodies_in_system(system_id64)
        except SpanshError:
            return []
        if rows:
            self._system_bodies.set(system_id64, rows)
        return rows

    @staticmethod
    def _main_star_spectral_class(
        rows: Sequence[Mapping[str, Any]],
    ) -> str | None:
        main_star = _main_star_row(rows)
        if main_star is None:
            return None
        spectral = main_star.get("spectral_class")
        return str(spectral) if spectral else None

    # -- Row mapping -------------------------------------------------------

    @staticmethod
    def _search_row(item: Mapping[str, Any]) -> dict[str, Any]:
        return {
            "system_id64": _optional_int(item.get("id64")) or 0,
            "name": str(item.get("name") or ""),
            "x": _optional_float(item.get("x")) or 0.0,
            "y": _optional_float(item.get("y")) or 0.0,
            "z": _optional_float(item.get("z")) or 0.0,
            "allegiance": None,
            "government": None,
            "primary_economy": None,
            "secondary_economy": None,
            "security": None,
            "population": None,
            "body_count": None,
            "main_star_subtype": None,
            "main_star_spectral_class": None,
            "updated_at": None,
        }

    @staticmethod
    def _system_row(record: Mapping[str, Any]) -> dict[str, Any]:
        main_star = _main_star(record)
        return {
            "system_id64": _optional_int(record.get("id64")) or 0,
            "name": str(record.get("name") or ""),
            "x": _optional_float(record.get("x")) or 0.0,
            "y": _optional_float(record.get("y")) or 0.0,
            "z": _optional_float(record.get("z")) or 0.0,
            "allegiance": _optional_str(record.get("allegiance")),
            "government": _optional_str(record.get("government")),
            "primary_economy": _optional_str(record.get("primary_economy")),
            "secondary_economy": _optional_str(record.get("secondary_economy")),
            "security": _optional_str(record.get("security")),
            "population": _optional_int(record.get("population")),
            "body_count": _optional_int(record.get("body_count")),
            "main_star_subtype": (
                _optional_str(main_star.get("subtype"))
                if main_star is not None
                else None
            ),
            "main_star_spectral_class": None,
            "updated_at": parse_timestamp(record.get("updated_at")),
        }

    @staticmethod
    def _body_row(
        payload: Mapping[str, Any],
        system_id64: int,
    ) -> dict[str, Any] | None:
        body_id64 = _optional_int(payload.get("id")) or _optional_int(
            payload.get("id64")
        )
        body_id = _optional_int(payload.get("body_id"))
        name = _optional_str(payload.get("name"))
        if body_id64 is None or body_id is None or name is None:
            return None
        return {
            "body_id64": body_id64,
            "system_id64": system_id64,
            "body_id": body_id,
            "name": name,
            "type": _optional_str(payload.get("type")),
            "sub_type": _optional_str(payload.get("subtype")),
            "is_landable": _optional_bool(payload.get("is_landable")),
            "gravity": _optional_float(payload.get("gravity")),
            "surface_temperature": _optional_float(
                payload.get("surface_temperature")
            ),
            "surface_pressure": _optional_float(payload.get("surface_pressure")),
            "atmosphere_type": _optional_str(payload.get("atmosphere")),
            "distance_to_arrival": _optional_float(
                payload.get("distance_to_arrival")
            ),
            "main_star": _optional_bool(payload.get("is_main_star")),
            "spectral_class": _optional_str(payload.get("spectral_class")),
            "luminosity": _optional_str(payload.get("luminosity_class")),
            "solar_masses": _optional_float(payload.get("solar_masses")),
            "solar_radius": _optional_float(payload.get("solar_radius")),
            "earth_masses": _optional_float(payload.get("earth_masses")),
            "radius": _optional_float(payload.get("radius")),
            "volcanism_type": _optional_str(payload.get("volcanism_type")),
            "terraforming_state": _optional_str(payload.get("terraforming_state")),
            "reserve_level": _optional_str(payload.get("reserve_level")),
            "was_discovered": None,
            "was_mapped": None,
            "was_footfalled": None,
            "footfall_source": None,
            "updated_at": parse_timestamp(payload.get("updated_at")),
        }

    @staticmethod
    def _candidate_row(
        body_row: Mapping[str, Any],
        context: Mapping[str, Any],
    ) -> dict[str, Any]:
        return {
            "body_id64": body_row["body_id64"],
            "system_id64": body_row["system_id64"],
            "body_id": body_row["body_id"],
            "name": body_row["name"],
            "system_name": context["name"],
            "sub_type": body_row["sub_type"],
            "is_landable": body_row["is_landable"],
            "gravity": body_row["gravity"],
            "surface_temperature": body_row["surface_temperature"],
            "surface_pressure": body_row["surface_pressure"],
            "atmosphere_type": body_row["atmosphere_type"],
            "distance_to_arrival": body_row["distance_to_arrival"],
            "was_discovered": None,
            "was_mapped": None,
            "was_footfalled": None,
            "footfall_source": None,
            "x": context["x"],
            "y": context["y"],
            "z": context["z"],
            "main_star_subtype": context["main_star_subtype"],
            "main_star_spectral_class": context["main_star_spectral_class"],
            "tier": tier_from_values(
                body_row["gravity"],
                body_row["surface_temperature"],
            ),
        }

    # -- Candidate assembly ------------------------------------------------

    async def _candidate_body_rows(
        self,
        system_id64: int,
    ) -> list[dict[str, Any]]:
        rows: list[dict[str, Any]] = []
        for payload in await self._get_system_bodies(system_id64):
            if payload.get("type") != "Planet":
                continue
            if payload.get("subtype") != HMC_SUBTYPE:
                continue
            row = self._body_row(payload, system_id64)
            if row is None:
                continue
            if stratum_tier(BodyRecord(**row)) is None:
                continue
            rows.append(row)
        return rows

    async def _candidate_rows(self, system_id64: int) -> list[dict[str, Any]]:
        body_rows = await self._candidate_body_rows(system_id64)
        if not body_rows:
            return []
        record = await self._get_system_record(system_id64)
        if record is None:
            return []
        bodies = await self._get_system_bodies(system_id64)
        main_star = _main_star_row(bodies) or _main_star(record)
        context = {
            "name": str(record.get("name") or ""),
            "x": _optional_float(record.get("x")) or 0.0,
            "y": _optional_float(record.get("y")) or 0.0,
            "z": _optional_float(record.get("z")) or 0.0,
            "main_star_subtype": (
                _optional_str(main_star.get("subtype"))
                if main_star is not None
                else None
            ),
            "main_star_spectral_class": self._main_star_spectral_class(bodies),
        }
        return [self._candidate_row(row, context) for row in body_rows]


def _bodies(record: Mapping[str, Any]) -> list[Mapping[str, Any]]:
    bodies = record.get("bodies")
    if not isinstance(bodies, list):
        return []
    return [body for body in bodies if isinstance(body, Mapping)]


def _main_star(record: Mapping[str, Any]) -> Mapping[str, Any] | None:
    for body in _bodies(record):
        if body.get("is_main_star") is True:
            return body
    for body in _bodies(record):
        if body.get("type") == "Star":
            return body
    return None


def _main_star_row(
    rows: Sequence[Mapping[str, Any]],
) -> Mapping[str, Any] | None:
    """The main star of a body-search answer, else its first star."""
    for row in rows:
        if row.get("is_main_star") is True:
            return row
    for row in rows:
        if row.get("type") == "Star":
            return row
    return None


def _optional_int(value: Any) -> int | None:
    if value is None or isinstance(value, bool):
        return None
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


def _optional_float(value: Any) -> float | None:
    if value is None or isinstance(value, bool):
        return None
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def _optional_bool(value: Any) -> bool | None:
    if value is None:
        return None
    if isinstance(value, bool):
        return value
    if isinstance(value, (int, float)):
        return bool(value)
    if isinstance(value, str):
        normalized = value.strip().lower()
        if normalized in {"true", "1", "yes"}:
            return True
        if normalized in {"false", "0", "no"}:
            return False
    return None


def _optional_str(value: Any) -> str | None:
    if value is None:
        return None
    text = str(value).strip()
    return text or None

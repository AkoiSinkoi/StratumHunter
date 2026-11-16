"""Galaxy data sources: the Spansh API and a local SQLite built from a dump.

Both implementations answer the same three questions, so the planner and the
scorer never care which one is active:

* ``find_system(name)`` -- resolve a system name to coordinates;
* ``systems_within(point, radius)`` -- what is reachable in one jump;
* ``bodies(system_id64)`` -- the bodies of a system, with the fields the
  predicate and the scorer need.

Bodies are only fetched when they can possibly be a candidate: a landable high
metal content world.  Everything else is dropped before the network round trip,
which is what keeps API mode usable (one to five requests per system instead of
twenty).
"""

from __future__ import annotations

import hashlib
import json
import math
import sqlite3
import time
from collections.abc import Iterable
from dataclasses import asdict, dataclass, fields
from pathlib import Path
from typing import Any, Protocol

import httpx

from .filter import HMC_SUBTYPE, is_hmc_subtype

SPANSH_API = "https://spansh.co.uk/api"
PAGE_SIZE = 100
#: Hard ceiling on paging, so a tiny radius in a dense cube cannot loop forever.
#: Hitting it is reported instead of silently shortening the result.
MAX_PAGES = 10
USER_AGENT = "StratumHunterDesktop/0.1"


class GalaxyError(RuntimeError):
    """The galaxy source failed to answer."""


@dataclass(frozen=True, slots=True)
class SystemRef:
    id64: int
    name: str
    x: float
    y: float
    z: float

    @property
    def position(self) -> tuple[float, float, float]:
        return (self.x, self.y, self.z)

    @property
    def distance_from_sol(self) -> float:
        return math.sqrt(self.x * self.x + self.y * self.y + self.z * self.z)


@dataclass(frozen=True, slots=True)
class Body:
    """The subset of a body record the predicate and the scorer use."""

    id64: int
    system_id64: int
    name: str
    subtype: str = HMC_SUBTYPE
    atmosphere: str = ""
    gravity: float | None = None
    temperature: float | None = None
    pressure: float | None = None
    is_landable: bool = True
    distance_to_arrival: float | None = None
    radius: float | None = None
    earth_masses: float | None = None
    volcanism: str | None = None
    tidally_locked: bool | None = None
    terraformable: bool | None = None
    semi_major_axis: float | None = None

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, payload: dict[str, Any]) -> Body:
        """Rebuild a body from JSON, coercing types.

        The travel journal lives on disk and can be hand-edited; a number that
        came back as a string must not crash the learning step later.
        """
        known = {field.name for field in fields(cls)}
        data = {key: value for key, value in payload.items() if key in known}
        return cls(
            id64=_as_int(data.get("id64")) or 0,
            system_id64=_as_int(data.get("system_id64")) or 0,
            name=str(data.get("name") or ""),
            subtype=str(data.get("subtype") or HMC_SUBTYPE),
            atmosphere=str(data.get("atmosphere") or ""),
            gravity=_as_float(data.get("gravity")),
            temperature=_as_float(data.get("temperature")),
            pressure=_as_float(data.get("pressure")),
            is_landable=_as_bool(data.get("is_landable")) is not False,
            distance_to_arrival=_as_float(data.get("distance_to_arrival")),
            radius=_as_float(data.get("radius")),
            earth_masses=_as_float(data.get("earth_masses")),
            volcanism=_as_str(data.get("volcanism")),
            tidally_locked=_as_bool(data.get("tidally_locked")),
            terraformable=_as_bool(data.get("terraformable")),
            semi_major_axis=_as_float(data.get("semi_major_axis")),
        )

    @classmethod
    def from_spansh(cls, payload: dict[str, Any], system_id64: int) -> Body:
        return cls(
            id64=_as_int(payload.get("id64")) or 0,
            system_id64=system_id64,
            name=str(payload.get("name") or ""),
            subtype=str(payload.get("subtype") or ""),
            atmosphere=str(payload.get("atmosphere") or ""),
            gravity=_as_float(payload.get("gravity")),
            temperature=_as_float(payload.get("surface_temperature")),
            pressure=_as_float(payload.get("surface_pressure")),
            is_landable=bool(payload.get("is_landable")),
            distance_to_arrival=_as_float(payload.get("distance_to_arrival")),
            radius=_as_float(payload.get("radius")),
            earth_masses=_as_float(payload.get("earth_masses")),
            volcanism=_as_str(payload.get("volcanism_type")),
            tidally_locked=_as_bool(
                payload.get("is_rotational_period_tidally_locked")
            ),
            terraformable=_as_terraformable(payload.get("terraforming_state")),
            semi_major_axis=_as_float(payload.get("semi_major_axis")),
        )


class Galaxy(Protocol):
    def find_system(self, name: str) -> SystemRef | None: ...

    def systems_within(
        self, point: tuple[float, float, float], radius_ly: float
    ) -> list[SystemRef]: ...

    def bodies(self, system_id64: int) -> list[Body]: ...

    def describe(self) -> str: ...

    def close(self) -> None: ...


# --------------------------------------------------------------------------- #
# Disk cache
# --------------------------------------------------------------------------- #


class DiskCache:
    """A tiny JSON cache, so a repeated route does not hammer the API."""

    def __init__(self, directory: Path, *, ttl: float = 7 * 24 * 3600) -> None:
        self._directory = directory
        self._ttl = ttl
        self._directory.mkdir(parents=True, exist_ok=True)

    def _path(self, category: str, key: str) -> Path:
        digest = hashlib.sha1(key.encode("utf-8")).hexdigest()
        return self._directory / f"{category}-{digest}.json"

    def get(self, category: str, key: str) -> Any | None:
        path = self._path(category, key)
        try:
            if time.time() - path.stat().st_mtime > self._ttl:
                return None
            with path.open("r", encoding="utf-8") as handle:
                return json.load(handle)
        except (OSError, ValueError):
            return None

    def put(self, category: str, key: str, value: Any) -> None:
        path = self._path(category, key)
        try:
            with path.open("w", encoding="utf-8") as handle:
                json.dump(value, handle)
        except OSError:
            pass


# --------------------------------------------------------------------------- #
# Spansh API
# --------------------------------------------------------------------------- #


class ApiGalaxy:
    """Read-only access to the public Spansh galaxy endpoints."""

    def __init__(
        self,
        *,
        base_url: str = SPANSH_API,
        timeout: float = 30.0,
        cache: DiskCache | None = None,
        client: httpx.Client | None = None,
    ) -> None:
        self._base_url = base_url.rstrip("/")
        self._cache = cache
        self._owns_client = client is None
        self._client = client or httpx.Client(
            timeout=timeout, headers={"User-Agent": USER_AGENT}
        )
        #: Things the caller should tell the user about (truncated paging, etc).
        self.warnings: list[str] = []

    def describe(self) -> str:
        return "Spansh API"

    def close(self) -> None:
        if self._owns_client:
            self._client.close()

    # -- systems ---------------------------------------------------------- #

    def find_system(self, name: str) -> SystemRef | None:
        query = name.strip()
        if not query:
            return None
        cached = self._cache_get("search", query.casefold())
        if cached is None:
            payload = self._get("/search/systems", params={"q": query})
            cached = payload.get("results") if isinstance(payload, dict) else None
            if cached is None:
                cached = []
            self._cache_put("search", query.casefold(), cached)
        if not isinstance(cached, list) or not cached:
            return None
        systems: list[SystemRef] = []
        for item in cached:
            found = _system_from_search(item)
            if found is not None:
                systems.append(found)
        if not systems:
            return None
        for system in systems:
            if system.name.casefold() == query.casefold():
                return system
        return systems[0]

    def systems_within(
        self, point: tuple[float, float, float], radius_ly: float
    ) -> list[SystemRef]:
        rows = self._systems_search(point, radius_ly)
        if rows is None:
            rows = self._systems_via_bodies(point, radius_ly)
        systems: dict[int, SystemRef] = {}
        for row in rows:
            system = _system_from_row(row)
            if system is None:
                continue
            if math.dist(point, system.position) > radius_ly + 1e-6:
                continue
            systems[system.id64] = system
        return sorted(
            systems.values(), key=lambda item: math.dist(point, item.position)
        )

    def _systems_search(
        self, point: tuple[float, float, float], radius_ly: float
    ) -> list[dict[str, Any]] | None:
        """``POST /systems/search``; ``None`` when the endpoint is unavailable."""
        rows: list[dict[str, Any]] = []
        truncated = False
        for page in range(MAX_PAGES):
            try:
                payload = self._post(
                    "/systems/search",
                    {
                        "size": PAGE_SIZE,
                        "page": page,
                        "reference_coords": {"x": point[0], "y": point[1], "z": point[2]},
                        "filters": {
                            "distance": {"min": "0", "max": f"{radius_ly:.2f}"}
                        },
                        "sort": [{"distance": {"direction": "asc"}}],
                    },
                )
            except GalaxyError:
                return None
            chunk = payload.get("results") if isinstance(payload, dict) else None
            if not isinstance(chunk, list) or not chunk:
                break
            rows.extend(item for item in chunk if isinstance(item, dict))
            if len(chunk) < PAGE_SIZE:
                break
            if page == MAX_PAGES - 1:
                truncated = True
        if truncated:
            self._warn(
                f"в радиусе {radius_ly:g} св. лет больше {MAX_PAGES * PAGE_SIZE} "
                "систем — дальние не запрошены"
            )
        return rows

    def _systems_via_bodies(
        self, point: tuple[float, float, float], radius_ly: float
    ) -> list[dict[str, Any]]:
        """Fallback: every system has a main star, so ask for stars instead."""
        rows: list[dict[str, Any]] = []
        truncated = False
        for page in range(MAX_PAGES):
            payload = self._post(
                "/bodies/search",
                {
                    "size": PAGE_SIZE,
                    "page": page,
                    "reference_coords": {
                        "x": point[0],
                        "y": point[1],
                        "z": point[2],
                    },
                    "filters": {
                        "is_main_star": {"value": "true"},
                        "distance": {"min": "0", "max": f"{radius_ly:.2f}"},
                    },
                    "sort": [{"distance": {"direction": "asc"}}],
                },
            )
            chunk = payload.get("results") if isinstance(payload, dict) else None
            if not isinstance(chunk, list) or not chunk:
                break
            rows.extend(item for item in chunk if isinstance(item, dict))
            if len(chunk) < PAGE_SIZE:
                break
            if page == MAX_PAGES - 1:
                truncated = True
        if truncated:
            self._warn(
                f"в радиусе {radius_ly:g} св. лет больше {MAX_PAGES * PAGE_SIZE} "
                "звёзд — дальние системы не запрошены"
            )
        return rows

    def _warn(self, message: str) -> None:
        if message not in self.warnings:
            self.warnings.append(message)

    # -- bodies ----------------------------------------------------------- #

    def bodies(self, system_id64: int) -> list[Body]:
        cached = self._cache_get("bodies", str(system_id64))
        if cached is not None:
            return [Body.from_dict(item) for item in cached]

        record = self._get(f"/system/{system_id64}")
        record = record.get("record") if isinstance(record, dict) else None
        summaries = record.get("bodies") if isinstance(record, dict) else None
        if not isinstance(summaries, list):
            return []

        bodies: list[Body] = []
        for summary in summaries:
            if not isinstance(summary, dict):
                continue
            if not is_hmc_subtype(summary.get("subtype")):
                continue
            if not summary.get("is_landable"):
                continue
            body_id = _as_int(summary.get("id64"))
            if body_id is None:
                continue
            full = self._body_record(body_id)
            if full is None:
                continue
            bodies.append(Body.from_spansh(full, system_id64))

        self._cache_put("bodies", str(system_id64), [b.to_dict() for b in bodies])
        return bodies

    def _body_record(self, body_id64: int) -> dict[str, Any] | None:
        cached = self._cache_get("body", str(body_id64))
        if isinstance(cached, dict):
            return cached
        payload = self._get(f"/body/{body_id64}")
        record = payload.get("record") if isinstance(payload, dict) else None
        if isinstance(record, dict):
            self._cache_put("body", str(body_id64), record)
            return record
        return None

    # -- transport -------------------------------------------------------- #

    def _get(self, path: str, *, params: dict[str, Any] | None = None) -> Any:
        try:
            response = self._client.get(f"{self._base_url}{path}", params=params)
        except httpx.HTTPError as exc:
            raise GalaxyError(f"Spansh недоступен: {exc}") from exc
        return self._decode(response)

    def _post(self, path: str, payload: dict[str, Any]) -> Any:
        try:
            response = self._client.post(f"{self._base_url}{path}", json=payload)
        except httpx.HTTPError as exc:
            raise GalaxyError(f"Spansh недоступен: {exc}") from exc
        return self._decode(response)

    def _decode(self, response: httpx.Response) -> Any:
        if response.status_code >= 400:
            detail = ""
            try:
                body = response.json()
                if isinstance(body, dict) and isinstance(body.get("error"), str):
                    detail = f": {body['error'][:200]}"
            except ValueError:
                pass
            raise GalaxyError(f"Spansh вернул HTTP {response.status_code}{detail}")
        try:
            return response.json()
        except ValueError as exc:
            raise GalaxyError("Spansh вернул не JSON") from exc

    def _cache_get(self, category: str, key: str) -> Any | None:
        return self._cache.get(category, key) if self._cache else None

    def _cache_put(self, category: str, key: str, value: Any) -> None:
        if self._cache:
            self._cache.put(category, key, value)


# --------------------------------------------------------------------------- #
# Local SQLite
# --------------------------------------------------------------------------- #


REQUIRED_TABLES = ("systems", "bodies")


class SqliteGalaxy:
    """Read-only view over a SQLite file built by ``tools/import_spansh_dump.py``."""

    def __init__(self, path: Path | str) -> None:
        self._path = Path(path)
        if not self._path.is_file():
            raise GalaxyError(f"Файл базы не найден: {self._path}")
        try:
            self._connection = sqlite3.connect(
                f"file:{self._path.as_posix()}?mode=ro", uri=True
            )
        except sqlite3.Error as exc:
            raise GalaxyError(f"Не удалось открыть базу: {exc}") from exc
        self._connection.row_factory = sqlite3.Row
        missing = [
            table
            for table in REQUIRED_TABLES
            if not self._has_table(table)
        ]
        if missing:
            self._connection.close()
            raise GalaxyError(
                "В базе нет таблиц " + ", ".join(missing) + ". "
                "Соберите её заново из дампа Spansh."
            )

    def _has_table(self, name: str) -> bool:
        row = self._connection.execute(
            "SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", (name,)
        ).fetchone()
        return row is not None

    def describe(self) -> str:
        return f"Локальная база: {self._path.name}"

    def close(self) -> None:
        self._connection.close()

    def find_system(self, name: str) -> SystemRef | None:
        query = name.strip()
        if not query:
            return None
        row = self._connection.execute(
            "SELECT id64, name, x, y, z FROM systems "
            "WHERE name = ? COLLATE NOCASE LIMIT 1",
            (query,),
        ).fetchone()
        if row is None:
            row = self._connection.execute(
                "SELECT id64, name, x, y, z FROM systems "
                "WHERE name LIKE ? ORDER BY LENGTH(name) LIMIT 1",
                (f"{query}%",),
            ).fetchone()
        return _system_from_sql_row(row)

    def systems_within(
        self, point: tuple[float, float, float], radius_ly: float
    ) -> list[SystemRef]:
        x, y, z = point
        rows = self._connection.execute(
            "SELECT id64, name, x, y, z FROM systems "
            "WHERE x BETWEEN ? AND ? AND y BETWEEN ? AND ? AND z BETWEEN ? AND ?",
            (x - radius_ly, x + radius_ly, y - radius_ly, y + radius_ly,
             z - radius_ly, z + radius_ly),
        ).fetchall()
        systems = [
            system
            for system in (_system_from_sql_row(row) for row in rows)
            if system is not None and math.dist(point, system.position) <= radius_ly
        ]
        systems.sort(key=lambda item: math.dist(point, item.position))
        return systems

    def bodies(self, system_id64: int) -> list[Body]:
        rows = self._connection.execute(
            "SELECT * FROM bodies WHERE system_id64 = ?", (system_id64,)
        ).fetchall()
        return [_body_from_sql_row(row) for row in rows]


def _system_from_sql_row(row: sqlite3.Row | None) -> SystemRef | None:
    if row is None:
        return None
    return SystemRef(
        id64=int(row["id64"]),
        name=str(row["name"]),
        x=float(row["x"]),
        y=float(row["y"]),
        z=float(row["z"]),
    )


def _body_from_sql_row(row: sqlite3.Row) -> Body:
    return Body(
        id64=int(row["id64"]),
        system_id64=int(row["system_id64"]),
        name=str(row["name"]),
        subtype=str(row["subtype"] or ""),
        atmosphere=str(row["atmosphere"] or ""),
        gravity=_as_float(row["gravity"]),
        temperature=_as_float(row["temperature"]),
        pressure=_as_float(row["pressure"]),
        is_landable=bool(row["is_landable"]),
        distance_to_arrival=_as_float(row["distance_to_arrival"]),
        radius=_as_float(row["radius"]),
        earth_masses=_as_float(row["earth_masses"]),
        volcanism=_as_str(row["volcanism"]),
        tidally_locked=_as_bool(row["tidally_locked"]),
        terraformable=_as_bool(row["terraformable"]),
        semi_major_axis=_as_float(row["semi_major_axis"]),
    )


def _system_from_search(item: Any) -> SystemRef | None:
    if not isinstance(item, dict):
        return None
    return _system_from_row(item)


def _system_from_row(item: dict[str, Any]) -> SystemRef | None:
    id64 = _as_int(item.get("id64"))
    if id64 is None:
        id64 = _as_int(item.get("system_id64"))
    name = item.get("name") or item.get("system_name")
    x = _as_float(item.get("x", item.get("system_x")))
    y = _as_float(item.get("y", item.get("system_y")))
    z = _as_float(item.get("z", item.get("system_z")))
    if id64 is None or not name or x is None or y is None or z is None:
        return None
    return SystemRef(id64=id64, name=str(name), x=x, y=y, z=z)


# --------------------------------------------------------------------------- #
# Small helpers
# --------------------------------------------------------------------------- #


def open_galaxy(
    *,
    database: Path | None,
    cache_directory: Path | None = None,
    base_url: str = SPANSH_API,
) -> Galaxy:
    """Return the local database when one is configured, the API otherwise."""
    if database is not None:
        return SqliteGalaxy(database)
    cache = DiskCache(cache_directory) if cache_directory else None
    return ApiGalaxy(base_url=base_url, cache=cache)


def _as_int(value: Any) -> int | None:
    if value is None or isinstance(value, bool):
        return None
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


def _as_float(value: Any) -> float | None:
    if value is None or isinstance(value, bool):
        return None
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def _as_str(value: Any) -> str | None:
    return None if value is None else str(value)


def _as_bool(value: Any) -> bool | None:
    if value is None:
        return None
    if isinstance(value, bool):
        return value
    text = str(value).strip().casefold()
    if text in {"true", "yes", "1"}:
        return True
    if text in {"false", "no", "0"}:
        return False
    return None


def _as_terraformable(value: Any) -> bool | None:
    if value is None:
        return None
    text = str(value).strip().casefold()
    if not text:
        return None
    return text.startswith("terraformable")

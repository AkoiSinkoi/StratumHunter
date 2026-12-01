"""Galaxy data sources: the Spansh API and a local SQLite built from a dump.

Both implementations answer the same three questions, so the planner and the
scorer never care which one is active:

* ``find_system(name)`` -- resolve a system name to coordinates;
* ``systems_within(point, radius)`` -- what is reachable in one jump;
* ``bodies(system_id64)`` -- the bodies of a system, with the fields the
  predicate and the scorer need.

Bodies are only fetched when they can possibly be a candidate: a landable high
metal content world.  The body search filters on the server, so a corridor
system costs one paginated request instead of one request per body.  Its rows
carry the exact ``id`` as a decimal string; the numeric ``id64`` in a system
summary loses the last digits above 2**53 and must never be used as a key.
"""

from __future__ import annotations

import hashlib
import json
import math
import os
import sqlite3
import tempfile
import time
from collections.abc import Iterable
from dataclasses import asdict, dataclass, fields
from pathlib import Path
from typing import TYPE_CHECKING, Any, Protocol

import httpx

from .filter import HMC_SUBTYPE, is_hmc_subtype

if TYPE_CHECKING:
    from .modes import RouteOptions
    from .neutron import ShipProfile

SPANSH_API = "https://spansh.co.uk/api"
#: The prefix index behind the Spansh site's own system autocomplete.
SUGGEST_PATH = "/systems/field_values/system_names"
PAGE_SIZE = 100
#: Hard ceiling on paging, so a tiny radius in a dense cube cannot loop forever.
#: Hitting it is reported instead of silently shortening the result.
MAX_PAGES = 10
#: The bodies endpoint answers 500 rows per page.  One page is 500 landable
#: high-metal worlds with their system coordinates already attached, which is
#: what makes a local bubble search a handful of requests instead of one per
#: system plus one per body.
SEARCH_PAGE_SIZE = 500
#: Spansh refuses to page past 10 000 rows ("Only the first 10000 results can be
#: paged through; narrow the search or change its sort").  A ring that dense
#: holds far more bodies than the ranking needs, and the rows arrive nearest
#: first, so the ceiling is the end of the ring rather than a failure to report.
SEARCH_MAX_RESULTS = 10_000
#: How many pages of :data:`SEARCH_PAGE_SIZE` fit under the ceiling.  A caller
#: that walks pages needs this number: asking for one page more is answered with
#: an empty page, which looks exactly like "the ring has no more rows".
SEARCH_MAX_PAGES = SEARCH_MAX_RESULTS // SEARCH_PAGE_SIZE
USER_AGENT = "StratumHunterDesktop/0.1"


class GalaxyError(RuntimeError):
    """The galaxy source failed to answer."""


def search_page_clamped(page: int, size: int = SEARCH_PAGE_SIZE) -> bool:
    """True when ``page`` starts at or past Spansh's 10 000-row paging ceiling.

    Past the ceiling the endpoint answers HTTP 400 instead of an empty page, so
    a caller walking pages cannot read "no rows" as "the ring ended": the two
    look alike but one is a truncated read.  Every ceiling check in this module
    goes through this one predicate so the answer stays the same everywhere.
    """
    return max(0, int(page)) * max(1, int(size)) >= SEARCH_MAX_RESULTS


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
class RouteWaypoint:
    """One stop of a plotted route: a system, and the jumps it took to reach it.

    A neutron route rarely puts a waypoint at every jump: the ship leaves a
    neutron star, makes several normal jumps, and drops at the next star.  So
    ``jumps`` is not always one, and the elongated leg is what makes a 13 000 ly
    trip fit into 75 jumps instead of 170.
    """

    system: SystemRef
    jumps: int = 0
    neutron_star: bool = False
    distance_jumped: float = 0.0
    distance_left: float = 0.0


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
    #: Genera a detailed surface scan already confirmed on this body, as Spansh
    #: reports them (``$Codex_Ent_Stratum_Genus_Name;`` and friends).  Empty
    #: means "the catalogue has no genuses", which is not the same as "nobody
    #: scanned this": a body nobody DSS'd simply has no entry.
    genuses: tuple[str, ...] = ()
    #: Biological signal count from the last FSS, when the catalogue has it.
    biological_signals: int | None = None
    #: Rings and belts around this body, as ``(name, ring class)``.
    #:
    #: The ring class is what decides which minerals a commander can mine there:
    #: on 381 journals (368 MB) every one of 1 184 Monazite finds happened in a
    #: ``MetalRich`` ring, Platinum came from ``Metalic``, and Musgravite from
    #: ``Rocky``.  That is a measured regularity, not a guess.
    rings: tuple[tuple[str, str], ...] = ()
    #: Planetary mining locations from a surface scan, when the catalogue has it.
    mining_locations: int | None = None
    #: Minerals the catalogue lists per ring: ``((ring name, class), (mineral, count))``.
    #: Spansh publishes these as ring ``signals``; they are the only pre-flight
    #: evidence of what a ring actually holds.
    ring_minerals: tuple[tuple[str, str, int], ...] = ()

    @property
    def ring_classes(self) -> tuple[str, ...]:
        """Distinct ring classes around this body, canonicalised."""
        return tuple(sorted({normalise_ring_class(cls) for _name, cls in self.rings}))

    @property
    def minable(self) -> bool:
        """True when the body has at least one ring or belt."""
        return bool(self.rings)

    @property
    def mineral_names(self) -> tuple[str, ...]:
        """Distinct mineral names listed for this body's rings."""
        return tuple(sorted({name for name, _cls, _count in self.ring_minerals}))

    def has_mineral(self, wanted: str) -> bool:
        """True when any ring of this body lists ``wanted``."""
        target = wanted.strip().casefold()
        return any(name.casefold() == target for name in self.mineral_names)

    @property
    def scanned_by_someone(self) -> bool:
        """True when a DSS report exists, so the first footfall is not ours.

        ``genuses`` is written by ``SAASignalsFound``, which the game emits
        after a detailed surface scan.  A body carrying genuses has therefore
        been scanned by somebody else -- 2026-11-28 showed four bodies offered
        to the tour with five genuses each, Stratum among them, hours after
        that scan was published.
        """
        return bool(self.genuses)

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
            genuses=_genuses(data.get("genuses")),
            biological_signals=_as_int(data.get("biological_signals")),
            rings=_rings(data.get("rings")),
            mining_locations=_as_int(data.get("mining_locations")),
            ring_minerals=_ring_minerals(data.get("ring_minerals")),
        )

    @classmethod
    def from_spansh(cls, payload: dict[str, Any], system_id64: int) -> Body:
        # ``id`` is the exact decimal key; ``id64`` is a JSON number and loses
        # its last digits above 2**53.  Search rows always carry both, so the
        # exact one wins and the rounded one is only a fallback for old data.
        exact_id = _as_int(payload.get("id"))
        return cls(
            id64=(
                exact_id
                if exact_id is not None
                else (_as_int(payload.get("id64")) or 0)
            ),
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
            genuses=_genuses(payload.get("genuses")),
            biological_signals=_biological_signals(payload.get("signals")),
            rings=_rings(payload.get("rings")),
            mining_locations=_mining_locations(payload.get("signals")),
            ring_minerals=_ring_minerals_from_payload(payload.get("rings")),
        )


@dataclass(frozen=True, slots=True)
class BodyHit:
    """A body found by a radius search, with the system it belongs to.

    The bodies search answers rows that already carry ``system_name`` and
    ``system_x/y/z``: the system does not have to be resolved separately, and
    the distance is measured from the reference system the search was anchored
    at.  That is the whole point of the search: the rings are built on the
    server, sorted by that distance.
    """

    body: Body
    system: SystemRef
    distance: float


@dataclass(frozen=True, slots=True)
class BodySearchPage:
    """One page of a body search, plus the server's total for those filters.

    ``total`` is the endpoint's ``count`` for the whole filter, not the size of
    this page.  It is ``None`` when the server did not answer with a number.
    ``clamped`` says the page was cut by the ten-thousand-row ceiling rather
    than by the end of the ring: an empty ``hits`` with ``clamped`` set is a
    truncated read, not an exhausted search.
    """

    hits: tuple[BodyHit, ...]
    total: int | None = None
    page: int = 0
    clamped: bool = False


@dataclass(frozen=True, slots=True)
class MarketEntry:
    """One commodity row of a station market.

    Construction depots expose the required commodities but leave ``demand``
    and ``supply`` at zero: the list is the requirement, not a tonnage.  The
    screen must not turn those zeros into a quantity.
    """

    commodity: str
    category: str = ""
    buy_price: int = 0
    sell_price: int = 0
    demand: int = 0
    supply: int = 0


@dataclass(frozen=True, slots=True)
class Station:
    """A station row from ``/stations/search`` or a system's compact list."""

    id: int
    name: str
    type: str = ""
    system_id64: int = 0
    system_name: str = ""
    distance: float = 0.0
    distance_to_arrival: float | None = None
    has_market: bool = False
    is_planetary: bool = False
    has_large_pad: bool = False
    large_pads: int = 0
    medium_pads: int = 0
    small_pads: int = 0
    services: tuple[str, ...] = ()
    market: tuple[MarketEntry, ...] = ()
    updated_at: str = ""

    @property
    def is_carrier(self) -> bool:
        """Fleet carriers move; everything else is a permanent port."""
        return "carrier" in self.type.casefold()

    @property
    def is_permanent(self) -> bool:
        return not self.is_carrier

    @property
    def is_construction_depot(self) -> bool:
        return "construction depot" in self.type.casefold()

    @property
    def has_colonisation_contact(self) -> bool:
        wanted = {"system colonisation", "system colonization"}
        return any(service.strip().casefold() in wanted for service in self.services)


@dataclass(frozen=True, slots=True)
class SystemHit:
    """A system from a radius search, with the fields colonisation needs.

    ``is_colonised`` and ``is_being_colonised`` are often omitted when they are
    false, so both default to false rather than to an unknown state.  A system
    is claimable by the game's own tests: no population, no flags, no permit,
    and at least one body.  Permanent ports are counted separately because the
    screen hides them by default: a system with a starport is not a new claim.
    """

    system: SystemRef
    distance: float = 0.0
    population: int = 0
    is_colonised: bool = False
    is_being_colonised: bool = False
    needs_permit: bool = False
    body_count: int = 0
    station_count: int = 0
    permanent_station_count: int = 0
    colonisation_contacts: int = 0
    construction_depots: int = 0

    @property
    def inhabited(self) -> bool:
        return self.population > 0

    @property
    def claimable(self) -> bool:
        return (
            self.population <= 0
            and not self.is_colonised
            and not self.is_being_colonised
            and not self.needs_permit
            and self.body_count > 0
        )


@dataclass(frozen=True, slots=True)
class SystemSearchPage:
    """One page of a system search, plus the server's total for the filter.

    ``clamped`` marks a page cut by the ten-thousand-row ceiling rather than by
    the end of the search, exactly as on :class:`BodySearchPage`.
    """

    hits: tuple[SystemHit, ...]
    total: int | None = None
    page: int = 0
    clamped: bool = False


@dataclass(frozen=True, slots=True)
class StationSearchPage:
    """One page of a station search, plus the server's total for the filter.

    ``clamped`` carries the same meaning as on :class:`BodySearchPage`.
    """

    hits: tuple[Station, ...]
    total: int | None = None
    page: int = 0
    clamped: bool = False


class Galaxy(Protocol):
    def find_system(self, name: str) -> SystemRef | None: ...

    def suggest_systems(self, prefix: str, limit: int = 8) -> list[str]:
        """Names that start with ``prefix``, for the route input fields."""
        ...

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
        """Write one entry so a reader never sees half of it.

        Dumping straight into the target left a truncated file behind when the
        process died mid-write, and :meth:`get` then read that file as a
        permanent miss: the TTL never expires what it cannot parse, so the entry
        was dead for good.  The payload is written to a temporary file in the
        same directory and ``os.replace`` -- atomic on Windows and POSIX -- swaps
        it in, so the target is either the previous entry or the whole new one.
        """
        path = self._path(category, key)
        temporary: str | None = None
        try:
            descriptor, temporary = tempfile.mkstemp(
                dir=str(path.parent), prefix=f"{path.name}.", suffix=".tmp"
            )
            with os.fdopen(descriptor, "w", encoding="utf-8") as handle:
                json.dump(value, handle)
            os.replace(temporary, path)
            temporary = None
        except OSError:
            pass
        finally:
            if temporary is not None:
                try:
                    os.unlink(temporary)
                except OSError:
                    pass


# --------------------------------------------------------------------------- #
# Spansh API
# --------------------------------------------------------------------------- #


class ApiGalaxy:
    """Read-only access to the public Spansh galaxy endpoints."""

    #: The HTTP client is stateless and reentrant, so the planner may keep
    #: several spatial queries in flight.  The SQLite fallback shares one
    #: connection and deliberately does not set this.
    thread_safe = True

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
        systems: list[SystemRef] = []
        for item in self._search_results(query):
            found = _system_from_search(item)
            if found is not None:
                systems.append(found)
        if not systems:
            return None
        for system in systems:
            if system.name.casefold() == query.casefold():
                return system
        return systems[0]

    def suggest_systems(self, prefix: str, limit: int = 8) -> list[str]:
        """Prefix completions from the endpoint the Spansh site itself uses.

        ``/search/systems`` is a *fuzzy* search: for ``Ach`` it returns
        ``Pach Kach`` and ``Byaa Aeh``, and for ``HIP 1`` names that do not
        start with it at all.  Filtering that list by prefix therefore left the
        field with no suggestions for perfectly valid beginnings such as
        ``Ach`` (Achenar) or ``Col 2``.  ``/systems/field_values/system_names``
        is the prefix index behind the site's own autocomplete and answers
        with names that really begin with the typed text.

        The fuzzy endpoint stays as a fallback: an older Spansh build without
        the prefix endpoint still completes, just less precisely.
        """
        query = prefix.strip()
        if len(query) < 2:
            return []
        folded = query.casefold()
        candidates: list[Any] | None = self._prefix_names(query)
        if candidates is None:
            candidates = [
                item.get("name") or item.get("system_name")
                for item in self._search_results(query)
                if isinstance(item, dict)
            ]
        exact: list[str] = []
        rest: list[str] = []
        seen: set[str] = set()
        for name in candidates:
            if not isinstance(name, str):
                continue
            key = name.casefold()
            if key in seen or not key.startswith(folded):
                continue
            seen.add(key)
            if key == folded:
                exact.append(name)
            else:
                rest.append(name)
        return (exact + rest)[:limit]

    def _prefix_names(self, query: str) -> list[str] | None:
        """Names beginning with ``query``, or ``None`` if the endpoint is gone."""
        folded = query.casefold()
        cached = self._cache_get("prefix", folded)
        if cached is None:
            try:
                payload = self._get(SUGGEST_PATH, params={"q": query})
            except GalaxyError:
                return None
            values = payload.get("values") if isinstance(payload, dict) else None
            if not isinstance(values, list):
                return None
            cached = [value for value in values if isinstance(value, str)]
            self._cache_put("prefix", folded, cached)
        if not isinstance(cached, list):
            return None
        return [value for value in cached if isinstance(value, str)]

    def _search_results(self, query: str) -> list[Any]:
        """Raw ``/search/systems`` hits, cached for the session and on disk."""
        folded = query.casefold()
        cached = self._cache_get("search", folded)
        if cached is None:
            payload = self._get("/search/systems", params={"q": query})
            cached = payload.get("results") if isinstance(payload, dict) else None
            if cached is None:
                cached = []
            self._cache_put("search", folded, cached)
        return cached if isinstance(cached, list) else []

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

    #: Spatial search pages are cached by point, radius and page.  System
    #: coordinates are static, so a repeated tour can reuse them instead of
    #: asking Spansh for the same neighbourhood again.  The generation is
    #: bumped if the request shape changes, so old pages become unreachable.
    _SYSTEMS_CACHE = "systems1"

    def _systems_search_key(
        self, point: tuple[float, float, float], radius_ly: float, page: int
    ) -> str:
        # The radius is formatted exactly as the request filter: a page cached
        # for 15.00 ly must not answer a query for 15.004 ly.
        return "|".join(
            (
                self._base_url,
                repr(float(point[0])),
                repr(float(point[1])),
                repr(float(point[2])),
                f"{radius_ly:.2f}",
                str(page),
                str(PAGE_SIZE),
            )
        )

    def _systems_search(
        self, point: tuple[float, float, float], radius_ly: float
    ) -> list[dict[str, Any]] | None:
        """``POST /systems/search``; ``None`` when the endpoint is unavailable."""
        rows: list[dict[str, Any]] = []
        truncated = False
        for page in range(MAX_PAGES):
            key = self._systems_search_key(point, radius_ly, page)
            cached = self._cache_get(self._SYSTEMS_CACHE, key)
            if isinstance(cached, list):
                chunk = cached
            else:
                try:
                    payload = self._post(
                        "/systems/search",
                        {
                            "size": PAGE_SIZE,
                            "page": page,
                            "reference_coords": {
                                "x": point[0],
                                "y": point[1],
                                "z": point[2],
                            },
                            "filters": {
                                "distance": {"min": "0", "max": f"{radius_ly:.2f}"}
                            },
                            "sort": [{"distance": {"direction": "asc"}}],
                        },
                    )
                except GalaxyError:
                    return None
                chunk = payload.get("results") if isinstance(payload, dict) else None
                if isinstance(chunk, list):
                    self._cache_put(self._SYSTEMS_CACHE, key, chunk)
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

    #: Cache generation for the per-system body list (the name is also the file
    #: prefix, so it must stay filename-safe).  The first API build filtered on
    #: a landing flag the system summary does not carry, so every system was
    #: cached as "no candidates".  Later builds read the body search instead;
    #: each bump makes the previous shape unreachable instead of trusting it.
    _BODIES_CACHE = "bodies3"

    def bodies(self, system_id64: int) -> list[Body]:
        """Landable high-metal worlds of one system, read in one search.

        A system summary names its bodies but gives neither a landing flag nor
        an exact id: its ``id``/``id64`` are JSON numbers rounded above
        ``2**53``.  Passing the rounded id to ``/body/{id}`` asks for a body
        that does not exist.  The body search filters by the exact
        ``system_id64`` and returns each row with its exact string ``id`` and
        every field the predicate needs, so no per-body request is made.
        """
        cached = self._cache_get(self._BODIES_CACHE, str(system_id64))
        if cached is not None:
            return [Body.from_dict(item) for item in cached]

        rows: list[dict[str, Any]] = []
        truncated = False
        for page in range(MAX_PAGES):
            payload = self._post(
                "/bodies/search",
                {
                    "size": SEARCH_PAGE_SIZE,
                    "page": page,
                    "filters": {
                        "system_id64": {"value": int(system_id64)},
                        "subtype": {"value": [HMC_SUBTYPE], "comparison": "in"},
                        "is_landable": {"value": True},
                    },
                },
            )
            chunk = payload.get("results") if isinstance(payload, dict) else None
            if not isinstance(chunk, list) or not chunk:
                break
            rows.extend(item for item in chunk if isinstance(item, dict))
            if len(chunk) < SEARCH_PAGE_SIZE:
                break
            if page == MAX_PAGES - 1:
                truncated = True
        if truncated:
            self._warn(
                f"в системе больше {MAX_PAGES * SEARCH_PAGE_SIZE} тел — "
                "дальние тела не запрошены"
            )

        bodies: list[Body] = []
        for row in rows:
            # The search filters already, but a page can be stale or the server
            # can round a boundary; the local check keeps the contract exact.
            if row.get("is_landable") is False:
                continue
            if not is_hmc_subtype(row.get("subtype")):
                continue
            body = Body.from_spansh(row, system_id64)
            if body.id64 <= 0:
                continue
            bodies.append(body)

        self._cache_put(
            self._BODIES_CACHE, str(system_id64), [b.to_dict() for b in bodies]
        )
        return bodies

    #: Ring-bearing bodies are cached apart from the HMC bodies: the two
    #: searches answer different questions, and a body can be in both.
    _RINGS_CACHE = "rings1"

    def bodies_with_rings(self, system_id64: int) -> list[Body]:
        """Every body of a system that carries a ring or a belt.

        ``bodies()`` filters to landable high-metal worlds, which is right for
        the Stratum gate and wrong for mining: rings orbit gas giants, metal
        worlds and even stars, and none of them pass that filter.  This search
        asks for bodies with ring or belt signals and keeps the raw ring list,
        so a caller can see which minerals the catalogue lists for each ring.

        The mineral names come from the ring's ``signals`` array: Spansh
        publishes ``[{"name": "Monazite", "count": 1}]`` per ring, which is the
        one place a commander can learn what a ring holds before flying there.
        """
        cached = self._cache_get(self._RINGS_CACHE, str(system_id64))
        if cached is not None:
            return [Body.from_dict(item) for item in cached]

        rows: list[dict[str, Any]] = []
        for page in range(MAX_PAGES):
            try:
                payload = self._post(
                    "/bodies/search",
                    {
                        "size": SEARCH_PAGE_SIZE,
                        "page": page,
                        "filters": {"system_id64": {"value": int(system_id64)}},
                    },
                )
            except GalaxyError:
                break
            chunk = payload.get("results") if isinstance(payload, dict) else None
            if not isinstance(chunk, list) or not chunk:
                break
            rows.extend(item for item in chunk if isinstance(item, dict))
            if len(chunk) < SEARCH_PAGE_SIZE:
                break
            if page == MAX_PAGES - 1:
                break

        bodies: list[Body] = []
        for row in rows:
            box = row.get("rings")
            if not isinstance(box, list) or not box:
                continue
            body = Body.from_spansh(row, system_id64)
            if not body.rings:
                continue
            bodies.append(body)

        self._cache_put(
            self._RINGS_CACHE, str(system_id64), [b.to_dict() for b in bodies]
        )
        return bodies

    def bodies_in_system(self, system_id64: int) -> list[Body]:
        """Every body of a system, with no filter at all.

        Two narrower readers exist and each is right for its own question:
        ``bodies()`` keeps landable high-metal worlds for the Stratum gate, and
        ``bodies_with_rings()`` keeps ringed bodies for ring mining.  Surface
        mining needs a third: the points sit on landable planets that usually
        carry no ring, so asking through ``bodies_with_rings`` returned an
        almost-empty set -- the mode could not work, measured 2026-11-30.

        The search filters only by ``system_id64``; landability and the mining
        count are read from the returned rows, not asked of the server.
        """
        cache_key = f"all-{int(system_id64)}"
        cached = self._cache_get(self._BODIES_CACHE, cache_key)
        if cached is not None:
            return [Body.from_dict(item) for item in cached]

        rows: list[dict[str, Any]] = []
        for page in range(MAX_PAGES):
            try:
                payload = self._post(
                    "/bodies/search",
                    {
                        "size": SEARCH_PAGE_SIZE,
                        "page": page,
                        "filters": {"system_id64": {"value": int(system_id64)}},
                    },
                )
            except GalaxyError:
                break
            chunk = payload.get("results") if isinstance(payload, dict) else None
            if not isinstance(chunk, list) or not chunk:
                break
            rows.extend(item for item in chunk if isinstance(item, dict))
            if len(chunk) < SEARCH_PAGE_SIZE:
                break
            if page == MAX_PAGES - 1:
                break

        bodies = [
            Body.from_spansh(row, system_id64)
            for row in rows
            if isinstance(row, dict)
        ]
        self._cache_put(
            self._BODIES_CACHE, cache_key, [b.to_dict() for b in bodies]
        )
        return bodies

    # -- body search ------------------------------------------------------ #

    #: Body search pages are cached under their own category: one page is a
    #: snapshot of a radius, not a body record, and mixing them would make a
    #: single changed page look like a changed body.
    _SEARCH_CACHE = "search2"

    def search_bodies(
        self,
        reference: SystemRef | str,
        radius_ly: float,
        *,
        page: int = 0,
        size: int = SEARCH_PAGE_SIZE,
    ) -> list[BodyHit]:
        """Landable high-metal worlds within ``radius_ly`` of ``reference``.

        One call is one page of 500 bodies sorted by distance from the
        reference, so the caller can walk the rings outward instead of asking
        for every system in the bubble and then for every body of each system.
        Filtering by subtype and landability happens on the server; the
        atmosphere and gravity windows are applied locally, because the search
        endpoint has no range filters for them and every row is already here
        with the fields the predicate needs.

        ``distance`` in a hit is measured from ``reference``; it is what turns
        the page into rings.

        An empty list is ambiguous: it is both "the ring ended" and "the page
        sits at the ten-thousand-row ceiling".  A caller that walks pages must
        use :meth:`search_bodies_page` instead, which says which of the two it
        hit; this list-only form stays for the many callers that read one page.
        """
        page_result = self.search_bodies_page(
            reference, radius_ly, page=page, size=size
        )
        # The list form is the historical contract: every existing caller
        # iterates or compares against ``[]``, so a tuple would change behaviour
        # without changing a single line at the call site.
        return list(page_result.hits)

    def search_bodies_page(
        self,
        reference: SystemRef | str,
        radius_ly: float,
        *,
        page: int = 0,
        size: int = SEARCH_PAGE_SIZE,
    ) -> BodySearchPage:
        """:meth:`search_bodies`, with the ceiling marked on the page.

        ``clamped`` is set when the page was refused because it starts at or
        past Spansh's 10 000-row paging ceiling, either locally (the page
        number alone is past it) or by the server (the ring grew while its
        pages were being read).  Rows arrive nearest first, so a clamped page is
        the far tail of a ring; the walk stops there but must not call the ring
        read.
        """
        name = reference.name if isinstance(reference, SystemRef) else str(reference)
        name = name.strip()
        first = max(0, int(page))
        size = max(1, int(size))
        #: Anchor the search by coordinates when they are known.
        #:
        #: ``reference_system`` asks Spansh to look the system up by name, and it
        #: answers HTTP 400 for any system it has never heard of -- which is
        #: every system on the frontier, where the commander actually flies.  The
        #: coordinates are already in hand (the journal writes ``StarPos`` on
        #: every jump), and a coordinate search works for unnamed space: measured
        #: 2026-11-29, ``reference_system: "Foett KU-A c29-30"`` returned 400
        #: while the same point as ``reference_coords`` returned 49 bodies.
        coords: tuple[float, float, float] | None = None
        if isinstance(reference, SystemRef):
            candidate = reference.position
            if any(abs(value) > 1e-9 for value in candidate):
                coords = candidate
        if not name and coords is None:
            return BodySearchPage(hits=(), total=None, page=first)
        radius = max(0.0, float(radius_ly))
        if search_page_clamped(first, size):
            # Past the ceiling the endpoint answers HTTP 400 instead of an empty
            # page, so the ring is cut here.  Rows come nearest first, so what
            # is lost is the far tail of a ring that already has thousands of
            # candidates -- the ranking will never reach it, but the caller has
            # to know the ring was not read to its edge.
            return BodySearchPage(hits=(), total=None, page=first, clamped=True)
        anchor = (
            "coords:"
            + ",".join(f"{value:.4f}" for value in coords)
            if coords is not None
            else name.casefold()
        )
        key = "|".join((anchor, f"{radius:g}", str(first), str(size)))
        cached = self._cache_get(self._SEARCH_CACHE, key)
        if not isinstance(cached, list):
            query = {
                "size": size,
                "page": first,
                "filters": {
                    "distance": {"max": f"{radius:.2f}"},
                    "subtype": {
                        "value": [HMC_SUBTYPE],
                        "comparison": "in",
                    },
                    "is_landable": {"value": True},
                },
                "sort": [{"distance": {"direction": "asc"}}],
            }
            if coords is not None:
                # Coordinate anchor: works for a system name the catalogue has
                # never seen, which is the normal case on the frontier.
                query["reference_coords"] = {
                    "x": coords[0],
                    "y": coords[1],
                    "z": coords[2],
                }
            else:
                query["reference_system"] = name
            try:
                payload = self._post("/bodies/search", query)
            except GalaxyError as exc:
                # The ceiling has a second, server-side face: a page that
                # starts below it may still be refused if the ring moved while
                # the pages were being read.  Same answer -- the ring is cut
                # here, and it is a cut, not an end.
                if "10000 results" in str(exc):
                    return BodySearchPage(
                        hits=(), total=None, page=first, clamped=True
                    )
                raise
            rows = payload.get("results") if isinstance(payload, dict) else None
            if not isinstance(rows, list):
                return BodySearchPage(hits=(), total=None, page=first)
            cached = [
                item
                for row in rows
                if isinstance(row, dict)
                if (item := _hit_to_cache(row, radius)) is not None
            ]
            self._cache_put(self._SEARCH_CACHE, key, cached)
        hits = tuple(
            hit
            for item in cached
            if isinstance(item, dict)
            and (hit := _hit_from_cache(item)) is not None
        )
        return BodySearchPage(hits=hits, total=None, page=first)

    # -- terraform search -------------------------------------------------- #

    #: Terraform pages are cached separately: the row set is every subtype and
    #: both landability values, so sharing ``search2`` would mix a page the
    #: tour built with a page the terraform screen built.
    _TERRAFORM_CACHE = "terraform1"

    def terraform_page(
        self,
        reference: SystemRef | str,
        radius_ly: float,
        *,
        page: int = 0,
        size: int = SEARCH_PAGE_SIZE,
        subtype: str | None = None,
        landable: str = "any",
    ) -> BodySearchPage:
        """One page of terraformable bodies within ``radius_ly`` of ``reference``.

        ``terraforming_state`` is the game's own flag, not a heuristic.  The
        filter is case-sensitive on the server: ``Terraformable`` works and
        ``terraformable`` returns nothing, so the value is a constant here
        rather than user input.

        Subtype and landability filters are pushed to the server when asked
        for, but every row is checked again locally: the search endpoint has
        rounded boundaries and a cached page may predate a filter.  The rows
        are not HMC-only and are not dropped for being unlandable -- those two
        gates belong to the Stratum tour, not to this mode.
        """
        name = reference.name if isinstance(reference, SystemRef) else str(reference)
        name = name.strip()
        if not name:
            return BodySearchPage(hits=(), total=None, page=max(0, int(page)))
        radius = max(0.0, float(radius_ly))
        first = max(0, int(page))
        size = max(1, min(int(size), SEARCH_PAGE_SIZE))
        wanted_subtype = _clean_subtype(subtype)
        wanted_landable = (
            landable if landable in {"landable", "not_landable"} else "any"
        )
        if search_page_clamped(first, size):
            return BodySearchPage(
                hits=(), total=None, page=first, clamped=True
            )

        key = "|".join(
            (
                name.casefold(),
                f"{radius:g}",
                str(first),
                str(size),
                wanted_subtype.casefold(),
                wanted_landable,
            )
        )
        cached = self._cache_get(self._TERRAFORM_CACHE, key)
        if not isinstance(cached, dict):
            filters: dict[str, Any] = {
                "distance": {"max": f"{radius:.2f}"},
                "terraforming_state": {
                    "value": ["Terraformable"],
                    "comparison": "in",
                },
            }
            if wanted_subtype:
                filters["subtype"] = {
                    "value": [wanted_subtype],
                    "comparison": "in",
                }
            if wanted_landable == "landable":
                filters["is_landable"] = {"value": True}
            elif wanted_landable == "not_landable":
                filters["is_landable"] = {"value": False}
            query = {
                "size": size,
                "page": first,
                "reference_system": name,
                "filters": filters,
                "sort": [{"distance": {"direction": "asc"}}],
            }
            try:
                payload = self._post("/bodies/search", query)
            except GalaxyError as exc:
                if "10000 results" in str(exc):
                    return BodySearchPage(
                        hits=(), total=None, page=first, clamped=True
                    )
                raise
            rows = payload.get("results") if isinstance(payload, dict) else None
            if not isinstance(rows, list):
                rows = []
            cached_hits = [
                item
                for row in rows
                if isinstance(row, dict)
                if (
                    item := _terraform_hit_to_cache(
                        row,
                        radius,
                        subtype=wanted_subtype,
                        landable=wanted_landable,
                    )
                )
                is not None
            ]
            total = payload.get("count") if isinstance(payload, dict) else None
            cached = {"total": _as_int(total), "hits": cached_hits}
            self._cache_put(self._TERRAFORM_CACHE, key, cached)

        items = cached.get("hits")
        if not isinstance(items, list):
            items = []
        hits = [
            hit
            for item in items
            if isinstance(item, dict)
            and (hit := _hit_from_cache(item)) is not None
        ]
        return BodySearchPage(
            hits=tuple(hits), total=_as_int(cached.get("total")), page=first
        )

    # -- colonisation search ---------------------------------------------- #

    #: Systems and stations are cached under their own generations.  A system
    #: search row is a snapshot of a radius (population and flags move), and a
    #: station page carries markets, so sharing a category would mix shapes.
    _COLONY_CACHE = "colony1"
    _STATIONS_CACHE = "stations1"

    def colonization_systems(
        self,
        reference: SystemRef | str,
        radius_ly: float = 15.0,
        *,
        page: int = 0,
        size: int = SEARCH_PAGE_SIZE,
    ) -> SystemSearchPage:
        """One page of systems within ``radius_ly`` of ``reference``.

        The server filters only by distance and sorts nearest-first.  Claim
        tests -- population, colonisation flags, permit, body count -- are
        applied locally by the mode, because a system row may omit a false
        flag and a server-side ``is_colonised: false`` would be wrong.
        """
        name = reference.name if isinstance(reference, SystemRef) else str(reference)
        name = name.strip()
        origin = reference if isinstance(reference, SystemRef) else None
        if not name:
            return SystemSearchPage(hits=(), total=None, page=max(0, int(page)))
        radius = max(0.0, float(radius_ly))
        first = max(0, int(page))
        size = max(1, min(int(size), SEARCH_PAGE_SIZE))
        if search_page_clamped(first, size):
            return SystemSearchPage(
                hits=(), total=None, page=first, clamped=True
            )

        key = "|".join((name.casefold(), f"{radius:g}", str(first), str(size)))
        cached = self._cache_get(self._COLONY_CACHE, key)
        if not isinstance(cached, dict):
            query = {
                "size": size,
                "page": first,
                "reference_system": name,
                "filters": {"distance": {"max": f"{radius:.2f}"}},
                "sort": [{"distance": {"direction": "asc"}}],
            }
            try:
                payload = self._post("/systems/search", query)
            except GalaxyError as exc:
                if "10000 results" in str(exc):
                    return SystemSearchPage(
                        hits=(), total=None, page=first, clamped=True
                    )
                raise
            rows = payload.get("results") if isinstance(payload, dict) else None
            if not isinstance(rows, list):
                rows = []
            cached_hits = [
                item
                for row in rows
                if isinstance(row, dict)
                if (item := _system_hit_to_cache(row, origin, radius)) is not None
            ]
            total = payload.get("count") if isinstance(payload, dict) else None
            cached = {"total": _as_int(total), "hits": cached_hits}
            self._cache_put(self._COLONY_CACHE, key, cached)

        items = cached.get("hits")
        if not isinstance(items, list):
            items = []
        hits = [
            hit
            for item in items
            if isinstance(item, dict)
            and (hit := _system_hit_from_cache(item)) is not None
        ]
        return SystemSearchPage(
            hits=tuple(hits), total=_as_int(cached.get("total")), page=first
        )

    def stations_in_system(
        self,
        system: SystemRef,
        *,
        page: int = 0,
        size: int = SEARCH_PAGE_SIZE,
    ) -> StationSearchPage:
        """One page of stations whose exact ``system_id64`` matches ``system``.

        The system id is sent as an exact value, not a name: names are not
        unique and a rounded number would miss the station.  Rows carry their
        market when Spansh has one; construction depots list the required
        commodities with zero demand and supply.
        """
        first = max(0, int(page))
        size = max(1, min(int(size), SEARCH_PAGE_SIZE))
        if system.id64 <= 0:
            return StationSearchPage(hits=(), total=None, page=first)
        if search_page_clamped(first, size):
            return StationSearchPage(
                hits=(), total=None, page=first, clamped=True
            )

        key = "|".join(
            (str(system.id64), system.name.casefold(), str(first), str(size))
        )
        cached = self._cache_get(self._STATIONS_CACHE, key)
        if not isinstance(cached, dict):
            query = {
                "size": size,
                "page": first,
                "reference_system": system.name,
                "filters": {"system_id64": {"value": int(system.id64)}},
            }
            try:
                payload = self._post("/stations/search", query)
            except GalaxyError as exc:
                if "10000 results" in str(exc):
                    return StationSearchPage(
                        hits=(), total=None, page=first, clamped=True
                    )
                raise
            rows = payload.get("results") if isinstance(payload, dict) else None
            if not isinstance(rows, list):
                rows = []
            cached_hits = [
                item
                for row in rows
                if isinstance(row, dict)
                if (item := _station_to_cache(row, system)) is not None
            ]
            total = payload.get("count") if isinstance(payload, dict) else None
            cached = {"total": _as_int(total), "hits": cached_hits}
            self._cache_put(self._STATIONS_CACHE, key, cached)

        items = cached.get("hits")
        if not isinstance(items, list):
            items = []
        hits = [
            station
            for item in items
            if isinstance(item, dict)
            and (station := _station_from_cache(item)) is not None
        ]
        return StationSearchPage(
            hits=tuple(hits), total=_as_int(cached.get("total")), page=first
        )

    # -- route ------------------------------------------------------------ #

    def plot_route(
        self,
        start: str,
        end: str,
        range_ly: float,
        *,
        efficiency: int = 60,
        supercharge: bool = True,
        cancel: object | None = None,
        timeout: float = 300.0,
        poll_interval: float = 2.0,
    ) -> list[RouteWaypoint] | None:
        """Spansh's own route plotter: neutron stars, in one request.

        Plotting by hand costs one spatial query per jump -- 168 of them for a
        13 000 ly trip, eight minutes of wall clock for a route that is known
        to fail at the 200 hop ceiling.  The site's plotter answers the same
        question with a single asynchronous job and, with ``supercharge`` on,
        routes through neutron stars and white dwarfs, multiplying the jump
        range where the ship charges its FSD.

        ``supercharge`` is sent as ``use_supercharge``, but this simple plotter
        ignores the ship model and is kept for Stratum.  The neutron mode uses
        :meth:`generic_route`, where the range, the ship and the objective are
        part of the result.

        Returns ``None`` when the plotter is unavailable or the user cancelled,
        so the caller can fall back to the plain march.  A plotted route is
        cached for the cache's TTL: replotting it takes a minute of Spansh's
        CPU, and the coordinates never change.
        """
        key = "|".join(
            (
                start.strip().casefold(),
                end.strip().casefold(),
                f"{range_ly:g}",
                str(efficiency),
                "1" if supercharge else "0",
            )
        )
        cached = self._cache_get("route", key)
        if isinstance(cached, list):
            return [
                waypoint
                for item in cached
                if isinstance(item, dict)
                and (waypoint := _waypoint_from_cache(item)) is not None
            ]

        try:
            submitted = self._post_form(
                "/route",
                {
                    "from": start,
                    "to": end,
                    "range": f"{range_ly:g}",
                    "efficiency": str(efficiency),
                    "use_supercharge": "1" if supercharge else "0",
                    "supercharge_multiplier": "4",
                    "use_injections": "0",
                },
            )
        except GalaxyError:
            return None
        job = submitted.get("job") if isinstance(submitted, dict) else None
        if not isinstance(job, str) or not job:
            return None

        deadline = time.monotonic() + timeout
        while True:
            if _cancelled(cancel):
                return None
            if time.monotonic() > deadline:
                raise GalaxyError(
                    "Spansh не построил маршрут за "
                    f"{int(timeout)} с. Попробуйте ещё раз или уменьшите цель."
                )
            try:
                payload = self._get(f"/results/{job}")
            except GalaxyError:
                # A job that was queued a moment ago is not always readable yet.
                time.sleep(poll_interval)
                continue
            result = payload.get("result") if isinstance(payload, dict) else None
            if isinstance(result, dict):
                waypoints = _waypoints_from_result(result)
                if waypoints is None:
                    return None
                self._cache_put("route", key, [_waypoint_to_cache(w) for w in waypoints])
                return waypoints
            status = str((payload or {}).get("status", "")).casefold()
            if status in {"error", "failed"}:
                raise GalaxyError(
                    f"Spansh не смог построить маршрут: "
                    f"{(payload or {}).get('state') or 'неизвестная ошибка'}"
                )
            time.sleep(poll_interval)

    # -- neutron route ---------------------------------------------------- #

    #: The generic plotter's ship model changes when its calibration changes;
    #: bump this so cached routes made with the old model are not reused.
    _GENERIC_PROFILE_VERSION = "1"

    def generic_route(
        self,
        source: int,
        destination: int,
        ship: ShipProfile,
        options: RouteOptions,
        *,
        cancel: object | None = None,
        timeout: float = 600.0,
        poll_interval: float = 2.0,
    ) -> dict[str, Any] | None:
        """Plot a route with the exact ship model (the neutron plotter).

        Unlike :meth:`plot_route`, this method never falls back to a simpler
        planner: a neutron route that quietly became an ordinary one would cost
        the commander hours while looking like a success.  Every failure is
        either ``None`` (the user cancelled) or :class:`GalaxyError`.

        The endpoint takes a form body, like ``/route``.  ``use_supercharge``
        is the neutron toggle; the remaining fields describe the synthetic
        ship and are echoed back by Spansh in the result.
        """
        if _cancelled(cancel):
            return None
        key = "|".join(
            (
                str(int(source)),
                str(int(destination)),
                "1" if options.use_neutron else "0",
                f"{options.range_ly:g}",
                self._GENERIC_PROFILE_VERSION,
                options.objective,
            )
        )
        cached = self._cache_get("generic_route", key)
        if isinstance(cached, dict) and isinstance(cached.get("jumps"), list):
            return cached

        form = generic_route_form(source, destination, ship, options)
        submitted = self._post_form("/generic/route", form)
        job = submitted.get("job") if isinstance(submitted, dict) else None
        if not isinstance(job, str) or not job:
            raise GalaxyError(
                "Spansh не принял задание нейтронного маршрута: нет номера задачи"
            )

        deadline = time.monotonic() + timeout
        while True:
            if _cancelled(cancel):
                return None
            if time.monotonic() > deadline:
                raise GalaxyError(
                    "Spansh не построил нейтронный маршрут за "
                    f"{int(timeout)} с. Попробуйте ещё раз или уменьшите цель."
                )
            payload = self._get(f"/results/{job}")
            if isinstance(payload, dict):
                result = payload.get("result")
                if isinstance(result, dict) and isinstance(
                    result.get("jumps"), list
                ):
                    self._cache_put("generic_route", key, result)
                    return result
                status = str(payload.get("status", "")).casefold()
                if status in {"error", "failed"}:
                    raise GalaxyError(
                        "Spansh не смог построить нейтронный маршрут: "
                        f"{payload.get('state') or 'неизвестная ошибка'}"
                    )
            time.sleep(poll_interval)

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

    def _post_form(self, path: str, form: dict[str, str]) -> Any:
        # The route plotter takes a form body, not JSON: sending it JSON loses
        # every field and Spansh answers "from, to and range are required".
        try:
            response = self._client.post(f"{self._base_url}{path}", data=form)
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
                # Some refusals are plain text ("Only the first 10000 results can
                # be paged through...").  Dropping it would leave the caller with
                # a bare status code and no way to tell a limit from a typo.
                text = response.text.strip()
                if text:
                    detail = f": {text[:200]}"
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

    def suggest_systems(self, prefix: str, limit: int = 8) -> list[str]:
        """Prefix completions straight from the ``systems_name`` index."""
        query = prefix.strip()
        if len(query) < 2:
            return []
        rows = self._connection.execute(
            "SELECT name FROM systems "
            "WHERE name LIKE ? ESCAPE '\\' "
            "ORDER BY name COLLATE NOCASE LIMIT ?",
            (_like_prefix(query), limit),
        ).fetchall()
        return [str(row["name"]) for row in rows]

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


def _system_from_body_row(item: dict[str, Any]) -> SystemRef | None:
    """The system of a body-search row.

    Unlike a system-search row, the row's ``id64`` is the *body* id, so the
    system is read from ``system_id64`` and its coordinates from
    ``system_x/y/z``.  Using :func:`_system_from_row` here would quietly turn
    every system id into a body id.
    """
    id64 = _as_int(item.get("system_id64"))
    name = item.get("system_name")
    x = _as_float(item.get("system_x"))
    y = _as_float(item.get("system_y"))
    z = _as_float(item.get("system_z"))
    if id64 is None or id64 <= 0 or not name or x is None or y is None or z is None:
        return None
    return SystemRef(id64=id64, name=str(name).strip(), x=x, y=y, z=z)


def _hit_to_cache(item: dict[str, Any], radius_ly: float) -> dict[str, Any] | None:
    """A body-search row reduced to what the tour needs, ready for JSON."""
    if item.get("is_landable") is False:
        return None
    if not is_hmc_subtype(item.get("subtype")):
        return None
    system = _system_from_body_row(item)
    if system is None:
        return None
    body = Body.from_spansh(item, system.id64)
    if body.id64 <= 0:
        return None
    distance = _as_float(item.get("distance"))
    if distance is None:
        distance = math.dist(system.position, (0.0, 0.0, 0.0))
    # The server sorts by distance and filters, but a rounded ``max`` can let a
    # borderline row through; the ring itself must stay exact.
    if distance > radius_ly + 1e-6:
        return None
    return {
        "body": body.to_dict(),
        "system": {
            "id64": system.id64,
            "name": system.name,
            "x": system.x,
            "y": system.y,
            "z": system.z,
        },
        "distance": distance,
    }


def _clean_subtype(value: Any) -> str:
    """Spansh subtypes are display names; collapse stray whitespace only."""
    text = str(value).strip() if value is not None else ""
    return " ".join(text.split())


def _terraform_hit_to_cache(
    item: dict[str, Any],
    radius_ly: float,
    *,
    subtype: str = "",
    landable: str = "any",
) -> dict[str, Any] | None:
    """A terraform-search row reduced to a body hit, ready for JSON.

    Unlike :func:`_hit_to_cache`, this keeps every subtype and both landing
    states: the mode deliberately shows water worlds, earth-likes and bodies a
    commander cannot land on.
    """
    system = _system_from_body_row(item)
    if system is None:
        return None
    body = Body.from_spansh(item, system.id64)
    if body.id64 <= 0 or body.terraformable is not True:
        return None
    if subtype and _clean_subtype(body.subtype).casefold() != subtype.casefold():
        return None
    if landable == "landable" and body.is_landable is not True:
        return None
    if landable == "not_landable" and body.is_landable is not False:
        return None
    distance = _as_float(item.get("distance"))
    if distance is None:
        return None
    if distance > radius_ly + 1e-6:
        return None
    return {
        "body": body.to_dict(),
        "system": {
            "id64": system.id64,
            "name": system.name,
            "x": system.x,
            "y": system.y,
            "z": system.z,
        },
        "distance": distance,
    }


def _hit_from_cache(item: dict[str, Any]) -> BodyHit | None:
    body_payload = item.get("body")
    system_payload = item.get("system")
    if not isinstance(body_payload, dict) or not isinstance(system_payload, dict):
        return None
    system = _system_from_row(system_payload)
    if system is None:
        return None
    distance = _as_float(item.get("distance"))
    return BodyHit(
        body=Body.from_dict(body_payload),
        system=system,
        distance=distance if distance is not None else 0.0,
    )


def _service_names(value: Any) -> tuple[str, ...]:
    """Service names from either search shape: objects or plain strings.

    A system row's compact station list uses ``["Dock", ...]``; a station
    search row uses ``[{"name": "Dock"}, ...]``.  Both mean the same thing.
    """
    if not isinstance(value, (list, tuple)):
        return ()
    names: list[str] = []
    seen: set[str] = set()
    for item in value:
        name = item.get("name") if isinstance(item, dict) else item
        if not isinstance(name, str):
            continue
        text = " ".join(name.split())
        key = text.casefold()
        if text and key not in seen:
            seen.add(key)
            names.append(text)
    return tuple(names)


def _is_colonisation_service(name: str) -> bool:
    return name.strip().casefold() in {
        "system colonisation",
        "system colonization",
    }


def _station_type(value: Any) -> str:
    return " ".join(str(value).split()) if value is not None else ""


def _system_station_counts(stations: Any) -> tuple[int, int, int, int]:
    """``(all, permanent, colonisation contacts, construction depots)``."""
    if not isinstance(stations, list):
        return (0, 0, 0, 0)
    total = 0
    permanent = 0
    contacts = 0
    depots = 0
    for station in stations:
        if not isinstance(station, dict):
            continue
        total += 1
        kind = _station_type(station.get("type"))
        if "carrier" not in kind.casefold():
            permanent += 1
        services = _service_names(station.get("services"))
        if any(_is_colonisation_service(name) for name in services):
            contacts += 1
        if "construction depot" in kind.casefold():
            depots += 1
    return (total, permanent, contacts, depots)


def _system_hit_to_cache(
    item: dict[str, Any],
    origin: SystemRef | None,
    radius_ly: float,
) -> dict[str, Any] | None:
    """A system-search row reduced to the colonisation fields, ready for JSON."""
    system = _system_from_row(item)
    if system is None or system.id64 <= 0:
        return None
    distance = _as_float(item.get("distance"))
    if distance is None:
        if origin is None:
            return None
        distance = math.dist(system.position, origin.position)
    # The server sorts and filters, but a rounded boundary can let a row past;
    # the ring itself has to stay exact.
    if distance > radius_ly + 1e-6:
        return None

    body_count = _as_int(item.get("body_count"))
    bodies = item.get("bodies")
    if (body_count is None or body_count <= 0) and isinstance(bodies, list):
        body_count = len(bodies)
    station_count, permanent, contacts, depots = _system_station_counts(
        item.get("stations")
    )
    return {
        "id64": system.id64,
        "name": system.name,
        "x": system.x,
        "y": system.y,
        "z": system.z,
        "distance": distance,
        "population": max(0, _as_int(item.get("population")) or 0),
        "is_colonised": _as_bool(item.get("is_colonised")) is True,
        "is_being_colonised": _as_bool(item.get("is_being_colonised")) is True,
        "needs_permit": _as_bool(item.get("needs_permit")) is True,
        "body_count": max(0, body_count or 0),
        "station_count": station_count,
        "permanent_station_count": permanent,
        "colonisation_contacts": contacts,
        "construction_depots": depots,
    }


def _system_hit_from_cache(item: dict[str, Any]) -> SystemHit | None:
    system = _system_from_row(item)
    if system is None or system.id64 <= 0:
        return None
    return SystemHit(
        system=system,
        distance=_as_float(item.get("distance")) or 0.0,
        population=max(0, _as_int(item.get("population")) or 0),
        is_colonised=_as_bool(item.get("is_colonised")) is True,
        is_being_colonised=_as_bool(item.get("is_being_colonised")) is True,
        needs_permit=_as_bool(item.get("needs_permit")) is True,
        body_count=max(0, _as_int(item.get("body_count")) or 0),
        station_count=max(0, _as_int(item.get("station_count")) or 0),
        permanent_station_count=max(
            0, _as_int(item.get("permanent_station_count")) or 0
        ),
        colonisation_contacts=max(
            0, _as_int(item.get("colonisation_contacts")) or 0
        ),
        construction_depots=max(
            0, _as_int(item.get("construction_depots")) or 0
        ),
    )


def _market_entry(item: Any) -> MarketEntry | None:
    if not isinstance(item, dict):
        return None
    commodity = item.get("commodity")
    if not isinstance(commodity, str) or not commodity.strip():
        return None
    return MarketEntry(
        commodity=commodity.strip(),
        category=_as_str(item.get("category")) or "",
        buy_price=max(0, _as_int(item.get("buy_price")) or 0),
        sell_price=max(0, _as_int(item.get("sell_price")) or 0),
        demand=max(0, _as_int(item.get("demand")) or 0),
        supply=max(0, _as_int(item.get("supply")) or 0),
    )


def _station_to_cache(
    item: dict[str, Any], system: SystemRef
) -> dict[str, Any] | None:
    """A station-search row reduced to the fields the colonisation card uses."""
    station_id = _as_int(item.get("id"))
    if station_id is None:
        station_id = _as_int(item.get("market_id"))
    name = item.get("name")
    if station_id is None or station_id <= 0:
        return None
    if not isinstance(name, str) or not name.strip():
        return None
    system_id64 = _as_int(item.get("system_id64"))
    if system_id64 is not None and system_id64 != system.id64:
        return None
    market = item.get("market")
    entries = (
        [
            entry
            for row in market
            if (entry := _market_entry(row)) is not None
        ]
        if isinstance(market, list)
        else []
    )
    return {
        "id": station_id,
        "name": name.strip(),
        "type": _station_type(item.get("type")),
        "system_id64": system.id64,
        "system_name": system.name,
        "distance": _as_float(item.get("distance")) or 0.0,
        "distance_to_arrival": _as_float(item.get("distance_to_arrival")),
        "has_market": _as_bool(item.get("has_market")) is True,
        "is_planetary": _as_bool(item.get("is_planetary")) is True,
        "has_large_pad": _as_bool(item.get("has_large_pad")) is True,
        "large_pads": max(0, _as_int(item.get("large_pads")) or 0),
        "medium_pads": max(0, _as_int(item.get("medium_pads")) or 0),
        "small_pads": max(0, _as_int(item.get("small_pads")) or 0),
        "services": list(_service_names(item.get("services"))),
        "market": [
            {
                "commodity": entry.commodity,
                "category": entry.category,
                "buy_price": entry.buy_price,
                "sell_price": entry.sell_price,
                "demand": entry.demand,
                "supply": entry.supply,
            }
            for entry in entries
        ],
        "updated_at": _as_str(item.get("market_updated_at")) or "",
    }


def _station_from_cache(item: dict[str, Any]) -> Station | None:
    station_id = _as_int(item.get("id"))
    name = item.get("name")
    if station_id is None or station_id <= 0:
        return None
    if not isinstance(name, str) or not name.strip():
        return None
    market = item.get("market")
    entries = (
        [
            entry
            for row in market
            if (entry := _market_entry(row)) is not None
        ]
        if isinstance(market, list)
        else []
    )
    return Station(
        id=station_id,
        name=name.strip(),
        type=_station_type(item.get("type")),
        system_id64=max(0, _as_int(item.get("system_id64")) or 0),
        system_name=_as_str(item.get("system_name")) or "",
        distance=_as_float(item.get("distance")) or 0.0,
        distance_to_arrival=_as_float(item.get("distance_to_arrival")),
        has_market=_as_bool(item.get("has_market")) is True,
        is_planetary=_as_bool(item.get("is_planetary")) is True,
        has_large_pad=_as_bool(item.get("has_large_pad")) is True,
        large_pads=max(0, _as_int(item.get("large_pads")) or 0),
        medium_pads=max(0, _as_int(item.get("medium_pads")) or 0),
        small_pads=max(0, _as_int(item.get("small_pads")) or 0),
        services=_service_names(item.get("services")),
        market=tuple(entries),
        updated_at=_as_str(item.get("updated_at")) or "",
    )


def _waypoint_system(item: dict[str, Any]) -> SystemRef | None:
    """A waypoint row names its system under ``system``, unlike search rows."""
    id64 = _as_int(item.get("id64"))
    name = item.get("system") or item.get("name")
    x = _as_float(item.get("x"))
    y = _as_float(item.get("y"))
    z = _as_float(item.get("z"))
    if id64 is None or not isinstance(name, str) or not name.strip():
        return None
    if x is None or y is None or z is None:
        return None
    return SystemRef(id64=id64, name=name.strip(), x=x, y=y, z=z)


def _waypoints_from_result(result: dict[str, Any]) -> list[RouteWaypoint] | None:
    """The plotted route, or ``None`` when Spansh answered with no route."""
    rows = result.get("system_jumps")
    if not isinstance(rows, list):
        return None
    waypoints: list[RouteWaypoint] = []
    for row in rows:
        if not isinstance(row, dict):
            continue
        system = _waypoint_system(row)
        if system is None or system.id64 <= 0:
            continue
        waypoints.append(
            RouteWaypoint(
                system=system,
                jumps=max(0, _as_int(row.get("jumps")) or 0),
                neutron_star=_as_bool(row.get("neutron_star")) is True,
                distance_jumped=_as_float(row.get("distance_jumped")) or 0.0,
                distance_left=_as_float(row.get("distance_left")) or 0.0,
            )
        )
    return waypoints if len(waypoints) >= 2 else None


def _waypoint_to_cache(waypoint: RouteWaypoint) -> dict[str, Any]:
    return {
        "id64": waypoint.system.id64,
        "system": waypoint.system.name,
        "x": waypoint.system.x,
        "y": waypoint.system.y,
        "z": waypoint.system.z,
        "jumps": waypoint.jumps,
        "neutron_star": waypoint.neutron_star,
        "distance_jumped": waypoint.distance_jumped,
        "distance_left": waypoint.distance_left,
    }


def _waypoint_from_cache(item: dict[str, Any]) -> RouteWaypoint | None:
    system = _waypoint_system(item)
    if system is None:
        return None
    return RouteWaypoint(
        system=system,
        jumps=max(0, _as_int(item.get("jumps")) or 0),
        neutron_star=_as_bool(item.get("neutron_star")) is True,
        distance_jumped=_as_float(item.get("distance_jumped")) or 0.0,
        distance_left=_as_float(item.get("distance_left")) or 0.0,
    )


def _cancelled(cancel: object | None) -> bool:
    return cancel is not None and bool(getattr(cancel, "is_set", lambda: False)())


def _form_number(value: float) -> str:
    """A form value without a trailing ``.0`` where Spansh expects an int."""
    return f"{value:g}"


def generic_route_form(
    source: int,
    destination: int,
    ship: "ShipProfile",
    options: "RouteOptions",
) -> dict[str, str]:
    """The body the neutron plotter is asked with.

    Split out from :meth:`ApiGalaxy.generic_route` so the form can be checked
    without a network: the objective and the injection flags are exactly the
    fields the interface used to leave hard-coded, and a test that only drives
    the real method would need a fake HTTP client to see them.

    Two of the plotter's conventions are not obvious:

    * the objective is spelled ``algorithm``, with values ``optimistic`` and
      ``economical`` -- not the setting's ``min_jumps``;
    * ``use_injections`` alone is ignored; ``use_injections_when_required`` must
      be set as well, or the plotter quietly avoids every injection.
    """
    form = {
        "source": str(int(source)),
        "destination": str(int(destination)),
        "use_supercharge": "1" if options.use_neutron else "0",
        "is_supercharged": "0",
        "use_injections": "0",
        "use_injections_when_required": "0",
        "exclude_secondary": "0",
        "refuel_every_scoopable": "1",
        "fuel_power": _form_number(ship.fuel_power),
        "fuel_multiplier": _form_number(ship.fuel_multiplier),
        "optimal_mass": _form_number(ship.optimal_mass),
        "base_mass": _form_number(ship.base_mass),
        "tank_size": _form_number(ship.tank_size),
        "internal_tank_size": _form_number(ship.internal_tank_size),
        "reserve_size": _form_number(ship.reserve_size),
        "max_fuel_per_jump": _form_number(ship.max_fuel_per_jump),
        "range_boost": _form_number(ship.range_boost),
        "ship_build": "",
        "max_time": "0",
        "cargo": str(int(ship.cargo)),
        "algorithm": (
            "economical" if options.objective == "economical" else "optimistic"
        ),
        "supercharge_multiplier": _form_number(ship.supercharge_multiplier),
        "injection_multiplier": "2",
    }
    if options.efficiency is not None:
        form["efficiency"] = str(int(options.efficiency))
    if options.use_injections:
        form["use_injections"] = "1"
        form["use_injections_when_required"] = "1"
    return form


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


def _like_prefix(text: str) -> str:
    """Turn a literal prefix into a safe ``LIKE`` pattern.

    System names can contain ``%`` and ``_``; without escaping, a name such as
    ``100%`` would turn the search into a wildcard query.
    """
    escaped = (
        text.replace("\\", "\\\\")
        .replace("%", "\\%")
        .replace("_", "\\_")
    )
    return f"{escaped}%"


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


def _genuses(value: Any) -> tuple[str, ...]:
    """Genus names from a Spansh row, normalised and de-duplicated.

    Spansh is not consistent about the shape: the search endpoint returns
    ``[{"name": "Stratum"}, ...]`` while the dump returns plain codes such as
    ``"$Codex_Ent_Stratum_Genus_Name;"``.  Both are accepted, and the finished
    tuple is a plain name either way.  An unexpected shape becomes an empty
    tuple: "no genuses" is the honest reading of a field the catalogue did not
    give.
    """
    if not isinstance(value, (list, tuple)):
        return ()
    seen: list[str] = []
    for item in value:
        raw = item.get("name") if isinstance(item, dict) else item
        text = str(raw or "").strip()
        if not text:
            continue
        if text.startswith("$") and text.endswith(";"):
            text = text[1:-1]
        text = text.removeprefix("Codex_Ent_").removesuffix("_Genus_Name")
        text = text.replace("_", " ").strip()
        if text and text not in seen:
            seen.append(text)
    return tuple(seen)


def _rings(value: Any) -> tuple[tuple[str, str], ...]:
    """Ring/belt name and class, from Spansh or from our own JSON.

    Three shapes reach this function and all three must survive:

    * search sends ``[{"name": ..., "type": "Metal Rich"}]``;
    * the dump sends ``RingClass: "eRingClass_MetalRich"``;
    * ``Body.to_dict`` writes the finished ``tuple[tuple[str, str], ...]``.

    The third one was missing: a body read back from the disk cache lost every
    ring, because a ``(name, class)`` pair is not a dict and was skipped.  The
    cache is used for ring searches, so the same query answered differently on
    a cold and a warm run -- the miner silently lost rings with no mineral
    signals, and ``Body.minable`` reported the wrong thing.  Measured
    2026-11-30: ``to_dict`` -> ``(('A Ring', 'MetalRich'),)``, round-trip -> ``()``.
    """
    if not isinstance(value, (list, tuple)):
        return ()
    rings: list[tuple[str, str]] = []
    for item in value:
        if isinstance(item, (list, tuple)):
            # Our own serialised form: (name, class), already canonicalised.
            pair = list(item) + ["", ""]
            name = str(pair[0] or "").strip()
            cls = normalise_ring_class(pair[1])
            if name or cls:
                rings.append((name, cls))
            continue
        if not isinstance(item, dict):
            continue
        name = str(item.get("name") or item.get("Name") or "").strip()
        raw = (
            item.get("type")
            or item.get("RingClass")
            or item.get("ring_class")
            or ""
        )
        cls = normalise_ring_class(raw)
        if name or cls:
            rings.append((name, cls))
    return tuple(rings)


def normalise_ring_class(value: object) -> str:
    """``eRingClass_MetalRich`` and ``Metal Rich`` become ``MetalRich``.

    The game uses ``MetalRich`` and ``Metalic`` (sic, one L) while the search
    endpoint spells them out; the dump uses the code form.  Matching has to be
    case-insensitive anyway, but a stable spelling keeps the UI readable.
    """
    text = str(value or "").strip()
    if not text:
        return ""
    text = text.removeprefix("$").removesuffix(";")
    text = text.removeprefix("eRingClass_")
    # MetalRich, Metalic, Icy, Rocky: one capital, the rest as written.
    compact = text.replace("_", " ").replace(" ", "")
    known = {
        "metalrich": "MetalRich",
        "metalic": "Metalic",
        "metallic": "Metalic",
        "icy": "Icy",
        "rocky": "Rocky",
    }
    return known.get(compact.casefold(), text.replace(" ", ""))



def _ring_minerals_from_payload(value: Any) -> tuple[tuple[str, str, int], ...]:
    """Flatten ring ``signals`` into ``(ring name, ring class, mineral, count)``.

    Spansh sends ``signals: [{"name": "Monazite", "count": 1}]`` inside each
    ring.  That array is the only pre-flight statement of what a ring holds, so
    it is kept verbatim rather than reduced to a count.

    Two shapes exist and both are read, exactly as for the biological and
    mining-location counts: the search endpoint sends a flat list, the dump
    sends ``{"$Monazite_Name;": N}``.  Only the list was handled, so a body
    read from the dump reported "no minerals published" while the data was
    right there -- absence of a mineral silently became a negative.
    """
    if not isinstance(value, (list, tuple)):
        return ()
    out: list[tuple[str, str, int]] = []
    for item in value:
        if not isinstance(item, dict):
            continue
        ring_name = str(item.get("name") or item.get("Name") or "").strip()
        cls = normalise_ring_class(
            item.get("type") or item.get("RingClass") or item.get("ring_class")
        )
        signals = item.get("signals")
        if isinstance(signals, dict):
            # Dump shape: a mapping of mineral code to count.
            for key, raw in signals.items():
                mineral = _mineral_name(key)
                if not mineral:
                    continue
                count = _as_int(raw) or 0
                out.append((ring_name, cls, mineral, count))
            continue
        if not isinstance(signals, list):
            continue
        for signal in signals:
            if not isinstance(signal, dict):
                continue
            mineral = str(signal.get("name") or signal.get("Name") or "").strip()
            if not mineral:
                continue
            count = _as_int(signal.get("count") or signal.get("Count")) or 0
            out.append((ring_name, cls, mineral, count))
    return tuple(out)


def _mineral_name(value: object) -> str:
    """``$Monazite_Name;`` -> ``Monazite``; a plain name passes through."""
    text = str(value or "").strip()
    if not text:
        return ""
    if text.startswith("$"):
        text = text[1:]
    if text.endswith(";"):
        text = text[:-1]
    for suffix in ("_Name", "_name"):
        if text.endswith(suffix):
            text = text[: -len(suffix)]
    # A leading ``Codex_Ent_`` style prefix is not how ring signals arrive, so
    # nothing else is stripped: the mineral name is what the table shows.
    return text.strip()


def _ring_minerals(value: Any) -> tuple[tuple[str, str, int], ...]:
    """Rebuild ``ring_minerals`` from JSON, coercing every field."""
    if not isinstance(value, (list, tuple)):
        return ()
    out: list[tuple[str, str, int]] = []
    for item in value:
        if not isinstance(item, (list, tuple)) or len(item) != 4:
            continue
        ring_name, cls, mineral, count = item
        out.append(
            (
                str(ring_name or ""),
                normalise_ring_class(cls),
                str(mineral or ""),
                _as_int(count) or 0,
            )
        )
    return tuple(out)


def _mining_locations(value: Any) -> int | None:
    """``$PlanetaryMiningLocation_Name;`` count on a body, or ``None``.

    The two Spansh shapes spell the same signal differently: the dump sends the
    code ``$PlanetaryMiningLocation_Name;``, the search sends the readable
    ``"Planetary Mining Location"``.  Matching on ``"PlanetaryMining"`` only
    found the first, so a searched body reported ``None`` -- "no data" -- while
    its count was right there.  Both are compared with spaces removed.
    """
    if value is None:
        return None
    entries: Any = value
    if isinstance(value, dict):
        entries = value.get("signals")
    if isinstance(entries, dict):
        total = 0
        found = False
        for key, raw in entries.items():
            if not _is_mining_signal(key):
                continue
            number = _as_int(raw)
            if number is not None:
                total += number
                found = True
        return total if found else None
    if not isinstance(entries, list):
        return None
    total = 0
    found = False
    for item in entries:
        if not isinstance(item, dict):
            continue
        name = item.get("name") or item.get("Name")
        if not _is_mining_signal(name):
            continue
        # ``0 or X`` would turn a real zero into a missing value: a body with
        # zero points is a fact, not an absence.
        raw_count = item.get("count")
        if raw_count is None:
            raw_count = item.get("Count")
        number = _as_int(raw_count)
        if number is not None:
            total += number
            found = True
    return total if found else None


def _is_mining_signal(value: object) -> bool:
    """True for either spelling of the planetary mining signal."""
    text = str(value or "")
    if not text:
        return False
    return "planetarymining" in text.replace(" ", "").casefold()


def _biological_signals(value: Any) -> int | None:
    """Biological count from a Spansh ``signals`` field, or ``None``.

    Two shapes exist.  The search endpoint sends a flat
    ``[{"name": ..., "count": ...}]``; the dump sends a nested
    ``{"signals": {"$SAA_SignalType_Biological;": N}}``.  Both are counted, and
    mining or geological entries are ignored by their code.
    """
    entries: Any = None
    if isinstance(value, dict):
        entries = value.get("signals")
        if isinstance(entries, dict):
            total = 0
            found = False
            for key, raw in entries.items():
                if "Biological" not in str(key):
                    continue
                number = _as_int(raw)
                if number is not None:
                    total += number
                    found = True
            return total if found else None
    else:
        entries = value
    if not isinstance(entries, list):
        return None
    total = 0
    found = False
    for item in entries:
        if not isinstance(item, dict):
            continue
        name = str(item.get("name") or item.get("Name") or "")
        if "Biological" not in name:
            continue
        number = _as_int(item.get("count") or item.get("Count"))
        if number is not None:
            total += number
            found = True
    return total if found else None

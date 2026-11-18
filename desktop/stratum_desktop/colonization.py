"""The Colonisation workspace: claimable systems within 15 light years.

The game's own rules decide what belongs here:

* a new branch starts at one system and every next hop is at most
  :data:`COLONY_RANGE_LY` light years from the last starport;
* a candidate must have no population, no colonisation flag, no permit and at
  least one body -- a system with a permanent starport is not a new claim.

The server filters only by distance.  Everything else is applied locally,
because Spansh omits a false ``is_colonised`` flag and a server-side
``is_colonised: false`` would be wrong.

The module owns no Tk and no HTTP.  :func:`collect_colony_systems` walks pages
through a caller-supplied ``fetch_page``, and :class:`Branch` validates the
chain, so both are testable without a network or a window.
"""

from __future__ import annotations

import math
from collections.abc import Callable
from dataclasses import dataclass

from .galaxy import MarketEntry, Station, SystemHit, SystemRef, SystemSearchPage

#: The in-game colonisation contact range.  It is a rule, not a knob: a branch
#: that exceeds it is refused rather than silently shortened.
COLONY_RANGE_LY = 15.0
DEFAULT_LIMIT = 50
MAX_LIMIT = 200
DEFAULT_PAGE_SIZE = 500
#: How many raw rows the local claim filter may look at.  A 15 ly ring around a
#: busy system is small, but a ceiling keeps a dense anomaly from walking the
#: server's ten-thousand-row paging limit.
MAX_SCAN = 1_000


@dataclass(frozen=True, slots=True)
class ColonizationQuery:
    """A validated colonisation search around one anchor system."""

    anchor: SystemRef
    radius_ly: float = COLONY_RANGE_LY
    limit: int = DEFAULT_LIMIT
    hide_occupied: bool = True

    def __post_init__(self) -> None:
        if not self.anchor.name.strip() or self.anchor.id64 <= 0:
            raise ValueError("Начальная система колонизации не указана")
        radius = float(self.radius_ly)
        if not math.isfinite(radius) or radius <= 0.0:
            raise ValueError("Радиус колонизации должен быть больше нуля")
        if radius > COLONY_RANGE_LY + 1e-9:
            raise ValueError(
                f"Колонизация возможна только в радиусе "
                f"{COLONY_RANGE_LY:g} св. лет"
            )
        if not 1 <= int(self.limit) <= MAX_LIMIT:
            raise ValueError(f"Лимит результатов должен быть от 1 до {MAX_LIMIT}")
        object.__setattr__(self, "radius_ly", radius)
        object.__setattr__(self, "limit", int(self.limit))


class ColonizationCancelled(Exception):
    """The caller asked the search to stop between pages."""


@dataclass(frozen=True, slots=True)
class ColonizationResult:
    """What one search found, with enough context to be honest about it."""

    query: ColonizationQuery
    hits: tuple[SystemHit, ...]
    scanned: int
    total: int | None
    limit_reached: bool = False
    scan_limited: bool = False

    @property
    def empty(self) -> bool:
        return not self.hits


def collect_colony_systems(
    fetch_page: Callable[[int, int], SystemSearchPage],
    query: ColonizationQuery,
    *,
    page_size: int = DEFAULT_PAGE_SIZE,
    max_scan: int = MAX_SCAN,
    on_page: Callable[[int, int | None, int], None] | None = None,
    cancel: Callable[[], bool] | None = None,
) -> ColonizationResult:
    """Walk pages until the result limit, the scan ceiling or the last page.

    ``fetch_page(page, size)`` returns one :class:`SystemSearchPage`; the
    source is free to be HTTP or a fake.  ``on_page(scanned, total, accepted)``
    is called after every page for a progress line.  ``cancel`` is polled
    before each request, so a stop does not wait for the last page.
    """
    if page_size <= 0:
        raise ValueError("Размер страницы должен быть больше нуля")
    if max_scan <= 0:
        raise ValueError("Предел просмотра должен быть больше нуля")

    accepted: list[SystemHit] = []
    scanned = 0
    total: int | None = None
    page = 0
    server_more = True

    while len(accepted) < query.limit and scanned < max_scan:
        if cancel is not None and cancel():
            raise ColonizationCancelled
        requested = min(page_size, max_scan - scanned)
        chunk = fetch_page(page, requested)
        if cancel is not None and cancel():
            raise ColonizationCancelled
        if total is None and chunk.total is not None:
            total = int(chunk.total)
        rows = list(chunk.hits)
        if not rows:
            server_more = False
            break
        scanned += len(rows)
        accepted.extend(hit for hit in rows if system_hit_matches(hit, query))
        if on_page is not None:
            on_page(scanned, total, len(accepted))
        page += 1
        server_more = len(rows) >= requested

    overflow = len(accepted) > query.limit
    if overflow:
        accepted = accepted[: query.limit]
    limit_reached = overflow or (len(accepted) >= query.limit and server_more)
    scan_limited = (
        scanned >= max_scan and server_more and len(accepted) < query.limit
    )
    return ColonizationResult(
        query=query,
        hits=tuple(accepted),
        scanned=scanned,
        total=total,
        limit_reached=limit_reached,
        scan_limited=scan_limited,
    )


def system_hit_matches(hit: SystemHit, query: ColonizationQuery) -> bool:
    """The local half of the filter: the claim rule and the optional gates."""
    if hit.system.id64 == query.anchor.id64:
        return False
    if hit.distance > query.radius_ly + 1e-6:
        return False
    if not hit.claimable:
        return False
    if query.hide_occupied and hit.permanent_station_count > 0:
        return False
    return True


@dataclass(frozen=True, slots=True)
class Branch:
    """A colonisation chain: every hop is within 15 ly of the previous one.

    The chain is the proof that the next anchor is a completed starport: the
    user selects it from the previous search, so it is not an arbitrary system
    they typed.  The game itself will still refuse a stale or unbuilt chain;
    the tool must not pretend the station already exists.
    """

    systems: tuple[SystemRef, ...]

    def __post_init__(self) -> None:
        systems = tuple(self.systems)
        if not systems:
            raise ValueError("Ветка должна начинаться с системы")
        seen: set[int] = set()
        previous: SystemRef | None = None
        for system in systems:
            if system.id64 <= 0 or not system.name.strip():
                raise ValueError("В ветке есть система без имени или id")
            if system.id64 in seen:
                raise ValueError(f"Система «{system.name}» уже есть в ветке")
            seen.add(system.id64)
            if previous is not None:
                gap = math.dist(previous.position, system.position)
                if gap > COLONY_RANGE_LY + 1e-6:
                    raise ValueError(
                        f"«{previous.name}» → «{system.name}»: {gap:.1f} св. лет, "
                        f"а предел — {COLONY_RANGE_LY:g}"
                    )
            previous = system
        object.__setattr__(self, "systems", systems)

    @classmethod
    def start(cls, system: SystemRef) -> Branch:
        return cls((system,))

    @property
    def last(self) -> SystemRef:
        return self.systems[-1]

    @property
    def length(self) -> int:
        return len(self.systems)

    def contains(self, system: SystemRef) -> bool:
        return any(item.id64 == system.id64 for item in self.systems)

    def extend(self, system: SystemRef) -> Branch:
        """Append ``system`` as the next starport, or refuse the hop."""
        if self.contains(system):
            raise ValueError(f"Система «{system.name}» уже есть в ветке")
        gap = math.dist(self.last.position, system.position)
        if gap > COLONY_RANGE_LY + 1e-6:
            raise ValueError(
                f"До «{system.name}» {gap:.1f} св. лет — больше "
                f"{COLONY_RANGE_LY:g} св. лет"
            )
        return Branch(self.systems + (system,))

    def label(self, separator: str = " → ") -> str:
        return separator.join(system.name for system in self.systems)


@dataclass(frozen=True, slots=True)
class LogisticsDepot:
    """A construction depot and the commodities Spansh publishes for it.

    ``demand`` and ``supply`` are zero on these rows: the commodity list is the
    requirement, not a tonnage.  The screen must show the list without
    inventing quantities.
    """

    station: Station
    commodities: tuple[MarketEntry, ...]


@dataclass(frozen=True, slots=True)
class StationSummary:
    """What the anchor's stations say about contacts, ports and logistics."""

    stations: tuple[Station, ...]
    colonisation_contacts: tuple[Station, ...]
    permanent_ports: tuple[Station, ...]
    construction_depots: tuple[Station, ...]

    @property
    def contact_count(self) -> int:
        return len(self.colonisation_contacts)

    @property
    def permanent_count(self) -> int:
        return len(self.permanent_ports)

    @property
    def depot_count(self) -> int:
        return len(self.construction_depots)

    @property
    def logistics(self) -> tuple[LogisticsDepot, ...]:
        return tuple(
            LogisticsDepot(station=depot, commodities=depot.market)
            for depot in self.construction_depots
        )


def station_summary(stations: tuple[Station, ...] | list[Station]) -> StationSummary:
    """Split a station list into the cards' three questions."""
    rows = tuple(stations)
    return StationSummary(
        stations=rows,
        colonisation_contacts=tuple(
            station for station in rows if station.has_colonisation_contact
        ),
        permanent_ports=tuple(station for station in rows if station.is_permanent),
        construction_depots=tuple(
            station for station in rows if station.is_construction_depot
        ),
    )


__all__ = [
    "Branch",
    "COLONY_RANGE_LY",
    "ColonizationCancelled",
    "ColonizationQuery",
    "ColonizationResult",
    "DEFAULT_LIMIT",
    "DEFAULT_PAGE_SIZE",
    "LogisticsDepot",
    "MAX_LIMIT",
    "MAX_SCAN",
    "StationSummary",
    "collect_colony_systems",
    "station_summary",
    "system_hit_matches",
]

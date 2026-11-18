"""The Terraform workspace: a radius search over the game's own flag.

``terraforming_state`` -- not a heuristic -- decides what belongs here.  The
default search asks the server for ``Terraformable`` only, keeps both landing
states and every subtype, then applies the optional filters locally:

* subtype -- exact display name, case-insensitive;
* landing -- any / landable / not landable;
* distance to arrival -- a ceiling in light seconds, because the body search
  endpoint silently ignores a range on that field.

The module owns no Tk and no HTTP.  :func:`collect_terraform_hits` walks pages
through a caller-supplied ``fetch_page`` so the rules -- limit, scan ceiling,
local filters -- are testable without a network or a window.
"""

from __future__ import annotations

import math
from collections.abc import Callable
from dataclasses import dataclass

from .galaxy import BodyHit, BodySearchPage, SystemRef

#: The game state; the Spansh filter is case-sensitive and the key is
#: ``terraforming_state`` (``terraformable`` alone is ignored).
TERRAFORMABLE_STATE = "Terraformable"

LANDABLE_ANY = "any"
LANDABLE_ONLY = "landable"
LANDABLE_NEVER = "not_landable"
LANDABLE_CHOICES: tuple[tuple[str, str], ...] = (
    ("Любая посадка", LANDABLE_ANY),
    ("Только с посадкой", LANDABLE_ONLY),
    ("Только без посадки", LANDABLE_NEVER),
)
LANDABLE_VALUES = frozenset({LANDABLE_ANY, LANDABLE_ONLY, LANDABLE_NEVER})

#: Display names the Spansh body search uses.  The list is not a whitelist of
#: the galaxy: it is only what the screen offers in its subtype box.
SUBTYPES: tuple[str, ...] = (
    "High metal content world",
    "Water world",
    "Earth-like world",
    "Rocky body",
    "Rocky ice world",
    "Icy body",
    "Metal-rich body",
    "Ammonia world",
)

DEFAULT_RADIUS_LY = 50.0
MAX_RADIUS_LY = 500.0
DEFAULT_LIMIT = 50
MAX_LIMIT = 500
DEFAULT_PAGE_SIZE = 500
#: How many raw rows the local arrival filter may look at.  The server returns
#: them nearest-first, so a very tight arrival ceiling can otherwise walk the
#: whole ten-thousand-row ceiling.
MAX_SCAN = 2_000


@dataclass(frozen=True, slots=True)
class TerraformQuery:
    """A validated terraform search."""

    reference: SystemRef
    radius_ly: float = DEFAULT_RADIUS_LY
    limit: int = DEFAULT_LIMIT
    subtype: str = ""
    landable: str = LANDABLE_ANY
    max_arrival_ls: float | None = None

    def __post_init__(self) -> None:
        radius = float(self.radius_ly)
        if not math.isfinite(radius) or radius <= 0.0:
            raise ValueError("Радиус поиска должен быть числом больше нуля")
        if radius > MAX_RADIUS_LY:
            raise ValueError(
                f"Радиус поиска не должен превышать {MAX_RADIUS_LY:g} св. лет"
            )
        if not 1 <= int(self.limit) <= MAX_LIMIT:
            raise ValueError(
                f"Лимит результатов должен быть от 1 до {MAX_LIMIT}"
            )
        if self.landable not in LANDABLE_VALUES:
            raise ValueError("Неизвестный фильтр посадки")
        if self.max_arrival_ls is not None:
            arrival = float(self.max_arrival_ls)
            if not math.isfinite(arrival) or arrival <= 0.0:
                raise ValueError(
                    "Дальность прибытия должна быть числом больше нуля"
                )
        object.__setattr__(self, "radius_ly", radius)
        object.__setattr__(self, "limit", int(self.limit))
        object.__setattr__(self, "subtype", " ".join(self.subtype.split()))


class TerraformCancelled(Exception):
    """The caller asked the search to stop between pages."""


@dataclass(frozen=True, slots=True)
class TerraformResult:
    """What one search found, with enough context to be honest about it."""

    query: TerraformQuery
    hits: tuple[BodyHit, ...]
    scanned: int
    total: int | None
    limit_reached: bool = False
    scan_limited: bool = False

    @property
    def empty(self) -> bool:
        return not self.hits

    @property
    def arrival_filtered(self) -> bool:
        return self.query.max_arrival_ls is not None


def collect_terraform_hits(
    fetch_page: Callable[[int, int], BodySearchPage],
    query: TerraformQuery,
    *,
    page_size: int = DEFAULT_PAGE_SIZE,
    max_scan: int = MAX_SCAN,
    on_page: Callable[[int, int | None, int], None] | None = None,
    cancel: Callable[[], bool] | None = None,
) -> TerraformResult:
    """Walk pages until the result limit, the scan ceiling or the last page.

    ``fetch_page(page, size)`` returns one :class:`BodySearchPage`; the source
    is free to be HTTP or a fake.  ``on_page(scanned, total, accepted)`` is
    called after each page for a progress line.  ``cancel`` is polled before
    each request, so a stop does not wait for the last page to arrive.
    """
    if page_size <= 0:
        raise ValueError("Размер страницы должен быть больше нуля")
    if max_scan <= 0:
        raise ValueError("Предел просмотра должен быть больше нуля")

    accepted: list[BodyHit] = []
    scanned = 0
    total: int | None = None
    page = 0
    server_more = True

    while len(accepted) < query.limit and scanned < max_scan:
        if cancel is not None and cancel():
            raise TerraformCancelled
        requested = min(page_size, max_scan - scanned)
        chunk = fetch_page(page, requested)
        if cancel is not None and cancel():
            raise TerraformCancelled
        if total is None and chunk.total is not None:
            total = int(chunk.total)
        rows = list(chunk.hits)
        if not rows:
            server_more = False
            break
        scanned += len(rows)
        accepted.extend(hit for hit in rows if hit_matches(hit, query))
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
    return TerraformResult(
        query=query,
        hits=tuple(accepted),
        scanned=scanned,
        total=total,
        limit_reached=limit_reached,
        scan_limited=scan_limited,
    )


def hit_matches(hit: BodyHit, query: TerraformQuery) -> bool:
    """The local half of the filter: exact at the search's rounded edges."""
    body = hit.body
    if body.terraformable is not True:
        return False
    if hit.distance > query.radius_ly + 1e-6:
        return False
    if query.subtype:
        wanted = " ".join(query.subtype.split()).casefold()
        if " ".join(body.subtype.split()).casefold() != wanted:
            return False
    if query.landable == LANDABLE_ONLY and body.is_landable is not True:
        return False
    if query.landable == LANDABLE_NEVER and body.is_landable is not False:
        return False
    if query.max_arrival_ls is not None:
        arrival = body.distance_to_arrival
        if arrival is None or arrival > query.max_arrival_ls:
            return False
    return True

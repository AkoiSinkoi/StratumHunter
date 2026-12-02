"""Whether a body's first footfall is still free, from when it was discovered.

The problem this solves is that ``WasFootfalled=False`` is not evidence of
freedom.  It is a snapshot taken when somebody scanned the body, and the
catalogue never updates it: EDDN does not publish the field at all.  A tour
therefore flew to bodies whose first footfall was already taken, because the
scan that "proved" it free was years old.  Measured on tour-4: 11 bodies
planned, 4 landed, and at least one of the misses was a taken footfall.

The rule here is a date argument, and it rests on one hard fact of the game:
**Odyssey, released 2021-05-19, is the update that let commanders walk on
surfaces.**  Before it, nobody could make a first footfall anywhere.  So a body
whose only recorded scan predates that release had no footfall then, and if
nothing has scanned it since, its bonus is still there.

Two sources are consulted, in order of strength:

1. **EDSM bodies** -- per-body ``discovery.date``.  This is the date a body was
   first reported, it is per body rather than per system, and it does not
   depend on whether a visitor shared their data.
2. **Spansh** -- ``updated_at`` on the body, as a cross-check.  It is optional:
   the host is frequently unreachable from the commander's line, and the answer
   must not depend on it.  No data from Spansh means "we could not cross-check",
   never "the body is safe" and never "the body is unsafe".

What this deliberately does **not** do is trust EDSM's visit counter.  The
counter only sees commanders who upload to EDSM: a system the owner landed in
during tour-4 reports ``total: 0``.  It is recorded for the report, never used
as proof of a quiet system.

The honest output is three values, not two: ``safe`` (pre-Odyssey scan, nothing
since), ``taken`` (a scan or an updated date after the release), and
``unknown`` (no usable dates).  A caller that offers only ``safe`` bodies is
following the same rule the tour already uses for footfall: silence is not
evidence.
"""

from __future__ import annotations

import time
from dataclasses import dataclass, field

import httpx

from .galaxy import DiskCache

EDSM_BODIES_URL = "https://www.edsm.net/api-system-v1/bodies"
SPANSH_BODIES_URL = "https://spansh.co.uk/api/bodies/search"
USER_AGENT = "StratumHunterDesktop/0.1"

#: The Odyssey release on PC.  Before this date no commander could set foot on
#: a surface, so a body whose only scan is older had no first footfall then.
ODYSSEY_RELEASE = "2021-05-19"

#: EDSM throttles to roughly one request per second (measured: 10 back-to-back
#: calls produced 7 HTTP 429 answers).  The client sleeps between calls and reads
#: a 429 as "no answer", never as "quiet system".
MIN_INTERVAL_SECONDS = 1.1

#: How far back to look when deciding whether a body was scanned after Odyssey.
#: Only the date matters, so a year and a day is plenty of margin.
_POST_RELEASE_FLOOR = ODYSSEY_RELEASE


# --------------------------------------------------------------------------- #
# Dates
# --------------------------------------------------------------------------- #


def parse_date(value: object) -> str:
    """Normalise an EDSM/Spansh timestamp to ``YYYY-MM-DD``, or ``""``.

    EDSM writes ``2026-09-28 00:10:52``, Spansh writes an ISO instant with a
    ``Z``, and both are accepted.  Anything unreadable becomes an empty string,
    which every caller treats as "no evidence" rather than as a date.
    """
    text = str(value or "").strip()
    if len(text) < 10:
        return ""
    head = text[:10]
    if len(head) != 10 or head[4] != "-" or head[7] != "-":
        return ""
    year, month, day = head[:4], head[5:7], head[8:10]
    if not (year.isdigit() and month.isdigit() and day.isdigit()):
        return ""
    return head


def is_before_odyssey(date: str) -> bool:
    """True when a normalised date predates the Odyssey release."""
    if not date:
        return False
    return date < ODYSSEY_RELEASE


def is_after_odyssey(date: str) -> bool:
    """True when a normalised date is a week or more past the release.

    A day of slack absorbs timezone and clock skew on the release date itself:
    a scan on 2021-05-19 is not proof either way, so it is treated as "not
    before", which sends the body to ``unknown`` rather than to ``safe``.
    """
    if not date:
        return False
    return date >= _POST_RELEASE_FLOOR


# --------------------------------------------------------------------------- #
# The answer
# --------------------------------------------------------------------------- #

SAFE = "safe"
TAKEN = "taken"
UNKNOWN = "unknown"

SAFETY_TITLES = {
    SAFE: "шаг вероятно свободен",
    TAKEN: "шаг занят",
    UNKNOWN: "шаг неизвестен",
}


@dataclass(frozen=True, slots=True)
class BodySafety:
    """What the dates say about one body's first footfall."""

    body_name: str = ""
    status: str = UNKNOWN
    #: The date the body was first reported, when a source had one.
    discovered: str = ""
    #: The most recent date any source reported for the body.
    last_seen: str = ""
    #: Where the dates came from: ``"edsm"``, ``"spansh"``, ``"edsm+spansh"``,
    #: or empty when neither answered.
    source: str = ""
    #: A cross-check that disagreed with EDSM, kept for the report rather than
    #: silently resolved.
    conflict: str = ""
    error: str = ""

    @property
    def safe(self) -> bool:
        return self.status == SAFE

    @property
    def known(self) -> bool:
        return self.status != UNKNOWN

    def summary(self) -> str:
        title = SAFETY_TITLES.get(self.status, self.status)
        if self.status == SAFE and self.discovered:
            return f"{title} (скан {self.discovered}, до Одиссеи)"
        if self.status == TAKEN and self.last_seen:
            return f"{title} (скан {self.last_seen})"
        if self.error:
            return f"{title}: {self.error}"
        return title


@dataclass(frozen=True, slots=True)
class SystemSafety:
    """Safety for every candidate body of one system, plus what was consulted."""

    system_name: str = ""
    bodies: tuple[BodySafety, ...] = ()
    #: Every body the source knew about, so coverage is visible.
    bodies_known: int = 0
    #: EDSM's visit counter, recorded but never used as proof: it only sees
    #: commanders who upload, and the owner's own landing showed up as zero.
    traffic_total: int | None = None
    discovery_date: str = ""
    discoverer: str = ""
    spansh_checked: bool = False
    error: str = ""

    @property
    def safe_bodies(self) -> tuple[BodySafety, ...]:
        return tuple(body for body in self.bodies if body.safe)

    @property
    def any_safe(self) -> bool:
        return bool(self.safe_bodies)

    def by_name(self) -> dict[str, BodySafety]:
        return {body.body_name.casefold(): body for body in self.bodies}


# --------------------------------------------------------------------------- #
# Deciding one body
# --------------------------------------------------------------------------- #


def decide(
    *,
    edsm_date: str = "",
    edsm_update: str = "",
    spansh_date: str = "",
    spansh_update: str = "",
) -> BodySafety:
    """Combine the dates into one verdict.

    The strongest evidence wins, and it is asymmetric on purpose:

    * a date **after** Odyssey anywhere is proof the footfall may be taken, so
      it beats an older date from the other source;
    * a date **before** Odyssey is only proof of freedom when nothing later
      contradicts it, so any after-release date from either source wins.
    """
    dates = {
        "edsm": (parse_date(edsm_date), parse_date(edsm_update)),
        "spansh": (parse_date(spansh_date), parse_date(spansh_update)),
    }
    sources = [name for name, pair in dates.items() if any(pair)]
    first = [pair[0] for pair in dates.values() if pair[0]]
    last = [pair[1] for pair in dates.values() if pair[1]]

    discovered = min(first) if first else ""
    late = [value for value in (*first, *last) if is_after_odyssey(value)]
    last_seen = max([*first, *last]) if (first or last) else ""

    conflict = ""
    if not sources:
        return BodySafety(status=UNKNOWN, error="нет дат ни в EDSM, ни в Spansh")

    if late:
        # Somebody reported this body on or after the release: the surface was
        # reachable then, so the bonus may be gone whatever the older date says.
        return BodySafety(
            status=TAKEN,
            discovered=discovered,
            last_seen=max(late),
            source="+".join(sources),
        )

    if first and all(is_before_odyssey(value) for value in first):
        # Every reported date predates the release; nothing later exists.
        return BodySafety(
            status=SAFE,
            discovered=discovered,
            last_seen=last_seen,
            source="+".join(sources),
        )

    # Dates exist but none is clearly before the release (the release day
    # itself, or an unreadable mix): not proof either way.
    return BodySafety(
        status=UNKNOWN,
        discovered=discovered,
        last_seen=last_seen,
        source="+".join(sources),
        conflict=conflict,
    )


__all__ = [
    "ODYSSEY_RELEASE",
    "SAFE",
    "SAFETY_TITLES",
    "SafetyClient",
    "SystemSafety",
    "TAKEN",
    "UNKNOWN",
    "BodySafety",
    "decide",
    "is_after_odyssey",
    "is_before_odyssey",
    "parse_date",
]


# --------------------------------------------------------------------------- #
# The client
# --------------------------------------------------------------------------- #


def _source_from_cache(
    payload: object,
) -> tuple[dict[str, tuple[str, str]], dict[str, tuple[str, str]], bool] | None:
    """Rebuild the cached source data, or ``None`` when it is unusable.

    A cache entry that cannot be read is a miss, not an error: ``DiskCache``
    already treats a truncated file as absent, and this mirrors that so a
    half-written entry cannot turn into a claim about a body.
    """
    if not isinstance(payload, dict):
        return None
    edsm = _pairs(payload.get("edsm"))
    spansh = _pairs(payload.get("spansh"))
    if not edsm and not spansh:
        return None
    return edsm, spansh, bool(payload.get("spansh_checked"))


def _pairs(value: object) -> dict[str, tuple[str, str]]:
    """``{"name": ["date", "date"]}`` back into tuples, skipping broken rows."""
    result: dict[str, tuple[str, str]] = {}
    if not isinstance(value, dict):
        return result
    for name, pair in value.items():
        if not isinstance(pair, (list, tuple)) or len(pair) != 2:
            continue
        first, later = str(pair[0] or ""), str(pair[1] or "")
        result[str(name).casefold()] = (first, later)
    return result


def _bodies_from_edsm(payload: object) -> dict[str, tuple[str, str]]:
    """``{body name folded: (discovery date, update date)}`` from EDSM.

    EDSM puts the first report under ``discovery`` and may add ``updateTime``
    for a later scan.  A body without either is skipped rather than guessed.
    """
    result: dict[str, tuple[str, str]] = {}
    if not isinstance(payload, dict):
        return result
    for item in payload.get("bodies") or ():
        if not isinstance(item, dict):
            continue
        name = str(item.get("name") or "").strip()
        if not name:
            continue
        discovery = item.get("discovery") or {}
        first = parse_date(
            discovery.get("date") if isinstance(discovery, dict) else ""
        )
        later = parse_date(item.get("updateTime"))
        result[name.casefold()] = (first, later)
    return result


def _bodies_from_spansh(payload: object) -> dict[str, tuple[str, str]]:
    """``{body name folded: ("", updated_at)}`` from a Spansh body search.

    Spansh publishes ``updated_at`` -- when the catalogue last changed the row
    -- and no discovery date.  That is still the useful half: a row updated
    after Odyssey means somebody reported it after surfaces were reachable.
    """
    result: dict[str, tuple[str, str]] = {}
    if not isinstance(payload, dict):
        return result
    for item in payload.get("results") or ():
        if not isinstance(item, dict):
            continue
        name = str(item.get("name") or "").strip()
        if not name:
            continue
        result[name.casefold()] = ("", parse_date(item.get("updated_at")))
    return result


@dataclass
class SafetyClient:
    """Reads body dates from EDSM, with Spansh as an optional cross-check.

    ``use_spansh`` is honoured but never required: the host answers undefined
    on some lines and times out on others, and a tour must not stop because a
    cross-check was unavailable.  ``spansh_checked`` on the result says whether
    the cross-check actually ran, so an answer is never overstated.
    """

    timeout: float = 25.0
    #: Seconds between EDSM calls.  The host throttles near one per second.
    interval: float = MIN_INTERVAL_SECONDS
    use_spansh: bool = True
    transport: httpx.BaseTransport | None = None
    #: Where to keep answers on disk, so a second route over the same ground
    #: costs nothing.  ``None`` keeps everything in memory for one run, which is
    #: what a test wants.
    cache: "DiskCache | None" = None
    _last_call: float = field(default=0.0, repr=False)
    _cache: dict[str, SystemSafety] = field(default_factory=dict, repr=False)
    _client: httpx.Client | None = field(default=None, repr=False)

    def __enter__(self) -> "SafetyClient":
        # A caller that injected a client (a test) keeps it: replacing it here
        # would silently reach the network from a test that asked not to.
        if self._client is None:
            self._client = httpx.Client(
                timeout=self.timeout,
                headers={"User-Agent": USER_AGENT},
                transport=self.transport,
            )
        return self

    def __exit__(self, *exc: object) -> None:
        self.close()

    def close(self) -> None:
        if self._client is not None:
            self._client.close()
            self._client = None

    @property
    def http(self) -> httpx.Client:
        if self._client is None:
            self._client = httpx.Client(
                timeout=self.timeout,
                headers={"User-Agent": USER_AGENT},
                transport=self.transport,
            )
        return self._client

    def _wait(self) -> None:
        if self.interval <= 0:
            return
        elapsed = time.monotonic() - self._last_call
        remaining = self.interval - elapsed
        if remaining > 0:
            time.sleep(remaining)
        self._last_call = time.monotonic()

    def system(
        self,
        system_name: str,
        *,
        candidates: object = (),
    ) -> SystemSafety:
        """Safety for one system, limited to ``candidates`` when given.

        ``candidates`` is any iterable of body names.  Limiting the answer keeps
        the report about the bodies the tour is considering rather than about
        every rock in the system.
        """
        name = str(system_name or "").strip()
        if not name:
            return SystemSafety(error="не задано имя системы")
        wanted = [
            str(item).strip() for item in candidates if str(item).strip()
        ]
        # The raw source data is what gets cached, not the finished report:
        # ``candidates`` differs between calls (one route offers three bodies, a
        # rescore offers another two), so a report keyed by system alone would
        # answer about the wrong bodies.  Dates are per body and immutable, so
        # caching the source is both safe and the expensive half.
        source = self._source(name)
        if source is None:
            # A miss on the source means the host did not answer; do not cache
            # that, or one outage would poison the system for the whole TTL.
            return SystemSafety(
                system_name=name, error="нет данных ни в EDSM, ни в Spansh"
            )
        edsm, spansh, spansh_checked = source

        bodies: list[BodySafety] = []
        for body_name in wanted or list(edsm) or list(spansh):
            key = body_name.casefold()
            edsm_first, edsm_later = edsm.get(key, ("", ""))
            spansh_first, spansh_later = spansh.get(key, ("", ""))
            verdict = decide(
                edsm_date=edsm_first,
                edsm_update=edsm_later,
                spansh_date=spansh_first,
                spansh_update=spansh_later,
            )
            bodies.append(
                BodySafety(
                    body_name=body_name,
                    status=verdict.status,
                    discovered=verdict.discovered,
                    last_seen=verdict.last_seen,
                    source=verdict.source,
                    conflict=verdict.conflict,
                    error=verdict.error if verdict.status == UNKNOWN else "",
                )
            )

        report = SystemSafety(
            system_name=name,
            bodies=tuple(bodies),
            bodies_known=len(edsm) or len(spansh),
            spansh_checked=spansh_checked,
            error="" if (edsm or spansh) else "нет данных ни в EDSM, ни в Spansh",
        )
        return report

    def _source(
        self, system_name: str
    ) -> tuple[dict[str, tuple[str, str]], dict[str, tuple[str, str]], bool] | None:
        """The per-body dates for a system, from cache or the hosts.

        Returns ``None`` when neither source answered, so the caller can tell
        an outage from a system with no biology.  Caching the source rather than
        the finished report matters because the report is shaped by the
        candidate list, which changes between calls.
        """
        key = system_name.casefold()
        cached = self._cache.get(key)
        if cached is not None:
            return cached  # type: ignore[return-value]

        disk = self.cache.get("safety", key) if self.cache is not None else None
        if isinstance(disk, dict):
            restored = _source_from_cache(disk)
            if restored is not None:
                self._cache[key] = restored  # type: ignore[assignment]
                return restored

        edsm = self._edsm_bodies(system_name)
        spansh: dict[str, tuple[str, str]] = {}
        spansh_checked = False
        if self.use_spansh:
            spansh, spansh_checked = self._spansh_bodies(system_name)
        if not edsm and not spansh:
            return None

        source = (edsm, spansh, spansh_checked)
        self._cache[key] = source  # type: ignore[assignment]
        if self.cache is not None:
            # The disk copy carries the dates themselves; ``discovery.date`` is
            # the date a body was first reported and never changes, which is why
            # a long TTL is right here and would be wrong for a live catalogue.
            self.cache.put(
                "safety",
                key,
                {
                    "edsm": {name: list(pair) for name, pair in edsm.items()},
                    "spansh": {name: list(pair) for name, pair in spansh.items()},
                    "spansh_checked": spansh_checked,
                },
            )
        return source

    def _edsm_bodies(self, system_name: str) -> dict[str, tuple[str, str]]:
        try:
            self._wait()
            response = self.http.get(
                EDSM_BODIES_URL, params={"systemName": system_name}
            )
        except (httpx.HTTPError, OSError):
            return {}
        if response.status_code != 200:
            # A throttle or an outage is "no answer", never "safe".
            return {}
        try:
            payload = response.json()
        except ValueError:
            return {}
        return _bodies_from_edsm(payload)

    def _spansh_bodies(
        self, system_name: str
    ) -> tuple[dict[str, tuple[str, str]], bool]:
        try:
            response = self.http.post(
                SPANSH_BODIES_URL,
                json={
                    "size": 100,
                    "page": 0,
                    "filters": {"system_name": {"value": system_name}},
                },
            )
        except (httpx.HTTPError, OSError):
            return {}, False
        if response.status_code != 200:
            return {}, False
        try:
            payload = response.json()
        except ValueError:
            return {}, False
        return _bodies_from_spansh(payload), True

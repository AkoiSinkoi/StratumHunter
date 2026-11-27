"""How busy a system has been, from EDSM.

Why this exists.  The route's whole promise is finding a body nobody has
landed on yet: the first footfall bonus multiplies a find by five.  Neither
Spansh nor the journal can tell, before the jump, whether a system is
untouched.  The date heuristic in ``docs/center-route.md`` ("nothing updated
since Odyssey") is a proxy; EDSM publishes the actual visit counter:

    GET /api-system-v1/traffic?systemName=<name>
    -> {"traffic": {"total": N, "week": W, "day": D},
        "discovery": {"commander": "...", "date": "..."}}

``total`` counts commanders who shared a visit through EDSM, so zero does not
prove nobody was there -- it proves no EDSM user was.  That is still far
stronger evidence than a date, and the report says so instead of pretending
otherwise.

EDSM answers Cloudflare-protected requests and throttles to roughly one per
second: ten back-to-back requests give seven HTTP 429.  The client below
sleeps between calls and treats a 429 as "no answer", never as "quiet system".
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from typing import Callable

import httpx

TRAFFIC_URL = "https://www.edsm.net/api-system-v1/traffic"
USER_AGENT = "StratumHunterDesktop/0.1"

#: EDSM starts refusing above roughly one request per second.
MIN_INTERVAL_SECONDS = 1.1
#: A system nobody shared a visit for is the best possible answer.
QUIET_TOTAL = 3


@dataclass(frozen=True, slots=True)
class Traffic:
    """Visit counts for one system, as EDSM reported them.

    ``total`` is ``None`` when EDSM did not answer: an unreachable service is
    not the same as a quiet system, and the two must never be confused.
    """

    total: int | None = None
    week: int | None = None
    day: int | None = None
    discoverer: str = ""
    discovered_at: str = ""
    error: str = ""

    @property
    def known(self) -> bool:
        return self.total is not None

    @property
    def quiet(self) -> bool:
        """No more than a handful of visits: a plausible untouched system."""
        return self.total is not None and self.total <= QUIET_TOTAL

    def summary(self) -> str:
        """One line for the route table, or why there is no line."""
        if not self.known:
            return "визиты: нет данных" if not self.error else f"визиты: {self.error}"
        if self.quiet:
            text = f"визитов: {self.total} — вероятно не тронута"
        else:
            text = f"визитов: {self.total}"
        if self.week:
            text += f" (за неделю {self.week})"
        return text


def parse_traffic(payload: object) -> Traffic:
    """Read one EDSM response.  Anything unexpected becomes an unknown."""
    if not isinstance(payload, dict):
        return Traffic(error="пустой ответ")
    raw = payload.get("traffic")
    if not isinstance(raw, dict):
        return Traffic(error="нет счётчика")
    total = _count(raw.get("total"))
    if total is None:
        return Traffic(error="счётчик не число")
    discovery = payload.get("discovery")
    discoverer = ""
    discovered_at = ""
    if isinstance(discovery, dict):
        discoverer = str(discovery.get("commander") or "").strip()
        discovered_at = str(discovery.get("date") or "").strip()
    return Traffic(
        total=total,
        week=_count(raw.get("week")),
        day=_count(raw.get("day")),
        discoverer=discoverer,
        discovered_at=discovered_at,
    )


def _count(value: object) -> int | None:
    if isinstance(value, bool):
        return None
    if isinstance(value, int):
        return value if value >= 0 else None
    if isinstance(value, float) and value.is_integer():
        return int(value) if value >= 0 else None
    return None


class TrafficClient:
    """Polite sequential reader for EDSM's visit counter.

    Sequential on purpose: EDSM's limit is per client, so parallel calls would
    only convert a short wait into a batch of 429s.
    """

    def __init__(
        self,
        *,
        timeout: float = 30.0,
        interval: float = MIN_INTERVAL_SECONDS,
        sleep: Callable[[float], None] = time.sleep,
        transport: httpx.BaseTransport | None = None,
    ) -> None:
        self._timeout = timeout
        self._interval = interval
        self._sleep = sleep
        self._last_call = 0.0
        self._client = httpx.Client(
            timeout=timeout,
            headers={"User-Agent": USER_AGENT},
            transport=transport,
        )

    def close(self) -> None:
        self._client.close()

    def __enter__(self) -> TrafficClient:
        return self

    def __exit__(self, *_exc: object) -> None:
        self.close()

    def traffic(self, system_name: str) -> Traffic:
        """Visit counts for one system, or an unknown result naming why."""
        name = (system_name or "").strip()
        if not name:
            return Traffic(error="пустое имя системы")
        self._wait()
        try:
            response = self._client.get(TRAFFIC_URL, params={"systemName": name})
        except httpx.HTTPError as exc:
            return Traffic(error=f"EDSM недоступен ({type(exc).__name__})")
        if response.status_code == 429:
            # Throttled.  Not an answer about the system: say so.
            return Traffic(error="EDSM ограничил частоту")
        if response.status_code != 200:
            return Traffic(error=f"EDSM ответил {response.status_code}")
        try:
            payload = response.json()
        except ValueError:
            return Traffic(error="ответ не JSON")
        return parse_traffic(payload)

    def many(self, system_names: list[str]) -> dict[str, Traffic]:
        """Sequential lookup for a finished route's systems."""
        result: dict[str, Traffic] = {}
        for name in system_names:
            result[name] = self.traffic(name)
        return result

    def _wait(self) -> None:
        if self._last_call:
            elapsed = time.monotonic() - self._last_call
            remaining = self._interval - elapsed
            if remaining > 0:
                self._sleep(remaining)
        self._last_call = time.monotonic()


__all__ = [
    "MIN_INTERVAL_SECONDS",
    "QUIET_TOTAL",
    "Traffic",
    "TrafficClient",
    "parse_traffic",
]

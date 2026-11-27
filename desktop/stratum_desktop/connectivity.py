"""Reachability checks for the services the project collects data from.

The desktop builds routes from two Spansh endpoints: the search API (systems
and bodies) and the public downloads host (the offline galaxy dump).  The
project also talks to Inara (batch push) and may use EDSM, so the status window
probes those hosts as well even though a desktop route does not need them.

The Frontier row probes the public Frontier API host.  Frontier has no
documented, machine-readable shard-health endpoint, so this is a reachability
signal for Frontier infrastructure rather than a claim about one game shard.

The last line is not a network service at all: the local SQLite base is checked
for a file, a SQLite header and its size.  It is informational and never gates
the Live indicator — an API-mode route works without a downloaded database.

A check is deliberately small: it asks the live endpoints for a status code and
closes the response without downloading the payload.
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

import httpx

SPANSH_API = "https://spansh.co.uk/api"
SPANSH_DOWNLOADS = "https://downloads.spansh.co.uk/galaxy.json.gz"
#: The real endpoint is ``/inapi/v1/``; ``/api/v1/`` is a different path that
#: answers 503, which used to make Inara look offline while it was up.
INARA_API = "https://inara.cz/inapi/v1"
EDSM_API = "https://www.edsm.net/api-v1/system"
FRONTIER_API = "https://api.orerve.net/"
FRONTIER_KEY = "frontier_api"
USER_AGENT = "StratumHunter/0.1 (+connectivity check)"
DEFAULT_TIMEOUT = 6.0
SQLITE_MAGIC = b"SQLite format 3\x00"

#: Frontier is monitored separately from a route check.  Healthy means the
#: public host answered; a broken signal switches to the short interval and
#: raises one notice after the outage crosses the two-minute mark.
FRONTIER_STABLE_SECONDS = 20 * 60.0
FRONTIER_UNSTABLE_SECONDS = 2 * 60.0
FRONTIER_OUTAGE_SECONDS = 2 * 60.0

#: Services the route itself is built from.  A failed check here makes the
#: indicator Offline; Inara/EDSM are extra sources and the local base is not a
#: network service at all.  Frontier is informational too: its outage must not
#: hide a route that Spansh can still build.
REQUIRED_KEYS = frozenset({"spansh_api", "spansh_downloads"})
NETWORK_KEYS = frozenset(
    {"spansh_api", "spansh_downloads", "inara_api", "edsm_api"}
)


@dataclass(frozen=True, slots=True)
class ServiceStatus:
    """One line in the service-status window."""

    key: str
    title: str
    url: str
    checked: bool
    ok: bool
    detail: str
    ok_text: str = "Доступен"
    bad_text: str = "Недоступен"

    @property
    def state_text(self) -> str:
        if not self.checked:
            return "Не проверялся"
        return self.ok_text if self.ok else self.bad_text


@dataclass(slots=True)
class FrontierMonitor:
    """Track a Frontier outage and choose the next check interval.

    ``observe`` returns ``True`` exactly once, when a continuous outage has
    lasted at least :data:`FRONTIER_OUTAGE_SECONDS`.  A successful check
    resets the clock, so a later outage can raise another notice.  The class
    is pure: the window owns the ``after`` timer and the actual dialog.
    """

    down_since: float | None = None
    notified: bool = False
    last_ok: bool | None = None

    def observe(self, ok: bool, *, now: float) -> bool:
        self.last_ok = ok
        if ok:
            self.down_since = None
            self.notified = False
            return False
        if self.down_since is None:
            self.down_since = now
        if (
            not self.notified
            and now - self.down_since >= FRONTIER_OUTAGE_SECONDS
        ):
            self.notified = True
            return True
        return False

    def next_check_seconds(self, *, now: float) -> float:
        """Twenty minutes while healthy, two minutes while the signal is down.

        Before the one-shot notice the delay is shortened when necessary so
        the two-minute threshold is crossed by the next check rather than one
        full interval after it.
        """
        if not self.last_ok:
            if (
                self.last_ok is not None
                and not self.notified
                and self.down_since is not None
            ):
                remaining = FRONTIER_OUTAGE_SECONDS - (
                    now - self.down_since
                )
                return max(
                    1.0, min(FRONTIER_UNSTABLE_SECONDS, remaining)
                )
            return FRONTIER_UNSTABLE_SECONDS
        return FRONTIER_STABLE_SECONDS


def default_statuses(
    *,
    api_url: str = SPANSH_API,
    downloads_url: str = SPANSH_DOWNLOADS,
    inara_url: str = INARA_API,
    edsm_url: str = EDSM_API,
    frontier_url: str = FRONTIER_API,
    database_path: str | Path | None = None,
) -> tuple[ServiceStatus, ...]:
    """The rows shown before the first check."""
    database = str(database_path).strip() if database_path is not None else ""
    return (
        ServiceStatus(
            "spansh_api",
            "Spansh API",
            api_url,
            checked=False,
            ok=False,
            detail="Не проверялся",
        ),
        ServiceStatus(
            "spansh_downloads",
            "Загрузки Spansh",
            downloads_url,
            checked=False,
            ok=False,
            detail="Не проверялся",
        ),
        ServiceStatus(
            "inara_api",
            "Inara API",
            inara_url,
            checked=False,
            ok=False,
            detail="Не проверялся",
        ),
        ServiceStatus(
            "edsm_api",
            "EDSM API",
            edsm_url,
            checked=False,
            ok=False,
            detail="Не проверялся",
        ),
        ServiceStatus(
            FRONTIER_KEY,
            "Серверы Frontier",
            frontier_url,
            checked=False,
            ok=False,
            detail="Не проверялся",
            ok_text="Доступны",
            bad_text="Недоступны",
        ),
        ServiceStatus(
            "local_database",
            "Локальная база",
            database or "—",
            checked=False,
            ok=False,
            detail="Не проверялся",
            ok_text="Найдена",
            bad_text="Не найдена",
        ),
    )


def all_online(
    statuses: tuple[ServiceStatus, ...], *, source: str
) -> bool:
    """Live means API mode *and* every network check answered successfully.

    The local database is not a network service: a missing file must not turn
    an API route Offline.  Both Spansh endpoints have to be present: one
    successful check is not "everything online".
    """
    if source != "api":
        return False
    keys = {item.key for item in statuses}
    if not REQUIRED_KEYS.issubset(keys):
        return False
    return all(
        item.checked and item.ok
        for item in statuses
        if item.key in NETWORK_KEYS
    )


def check_services(
    *,
    api_url: str = SPANSH_API,
    downloads_url: str = SPANSH_DOWNLOADS,
    inara_url: str = INARA_API,
    edsm_url: str = EDSM_API,
    frontier_url: str = FRONTIER_API,
    database_path: str | Path | None = None,
    timeout: float = DEFAULT_TIMEOUT,
    client: httpx.Client | None = None,
) -> tuple[ServiceStatus, ...]:
    """Check the network endpoints and the local base.

    ``client`` exists for tests: pass an ``httpx.Client`` with a mock transport
    and the function never touches the network.
    """
    owns_client = client is None
    http = client or httpx.Client(
        timeout=httpx.Timeout(timeout, connect=min(timeout, 4.0)),
        headers={"User-Agent": USER_AGENT},
        follow_redirects=True,
    )
    try:
        return (
            _check_api(http, api_url, timeout),
            _check_downloads(http, downloads_url, timeout),
            _check_inara(http, inara_url, timeout),
            _check_edsm(http, edsm_url, timeout),
            _check_frontier(http, frontier_url, timeout),
            check_database(database_path),
        )
    finally:
        if owns_client:
            http.close()


def check_database(database_path: str | Path | None) -> ServiceStatus:
    """Report whether a usable SQLite file is configured and present.

    Only the 16-byte header and the file size are read, so checking a
    multi-gigabyte dump is instant.
    """
    raw = str(database_path).strip() if database_path is not None else ""
    if not raw:
        return ServiceStatus(
            "local_database",
            "Локальная база",
            "—",
            True,
            False,
            "файл не выбран",
            ok_text="Найдена",
            bad_text="Не найдена",
        )
    path = Path(raw)
    if not path.is_file():
        return ServiceStatus(
            "local_database",
            "Локальная база",
            str(path),
            True,
            False,
            "файл не найден",
            ok_text="Найдена",
            bad_text="Не найдена",
        )
    try:
        with path.open("rb") as handle:
            header = handle.read(len(SQLITE_MAGIC))
        size = path.stat().st_size
    except OSError as exc:
        return ServiceStatus(
            "local_database",
            "Локальная база",
            str(path),
            True,
            False,
            _short_error(exc),
            ok_text="Найдена",
            bad_text="Не найдена",
        )
    if header != SQLITE_MAGIC:
        return ServiceStatus(
            "local_database",
            "Локальная база",
            str(path),
            True,
            False,
            "не SQLite: заголовок не совпадает",
            ok_text="Найдена",
            bad_text="Не найдена",
        )
    return ServiceStatus(
        "local_database",
        "Локальная база",
        str(path),
        True,
        True,
        f"SQLite · {_format_size(size)}",
        ok_text="Найдена",
        bad_text="Не найдена",
    )


def _check_api(
    client: httpx.Client, api_url: str, timeout: float
) -> ServiceStatus:
    url = api_url.rstrip("/") + "/search/systems"
    try:
        with client.stream(
            "GET", url, params={"q": "Sol"}, timeout=timeout
        ) as response:
            status = response.status_code
        ok = 200 <= status < 400
        detail = f"HTTP {status}" if ok else f"HTTP {status} — сервис недоступен"
        return ServiceStatus("spansh_api", "Spansh API", url, True, ok, detail)
    except Exception as exc:  # network errors are data, not crashes
        return ServiceStatus(
            "spansh_api",
            "Spansh API",
            url,
            True,
            False,
            _short_error(exc),
        )


def _check_downloads(
    client: httpx.Client, downloads_url: str, timeout: float
) -> ServiceStatus:
    try:
        # A ranged GET is safer than HEAD: some CDNs reject HEAD, and closing
        # the stream immediately avoids downloading the multi-gigabyte dump.
        with client.stream(
            "GET",
            downloads_url,
            headers={"Range": "bytes=0-0"},
            timeout=timeout,
        ) as response:
            status = response.status_code
        ok = status in (200, 206, 416)
        detail = f"HTTP {status}" if ok else f"HTTP {status} — загрузки недоступны"
        return ServiceStatus(
            "spansh_downloads",
            "Загрузки Spansh",
            downloads_url,
            True,
            ok,
            detail,
        )
    except Exception as exc:
        return ServiceStatus(
            "spansh_downloads",
            "Загрузки Spansh",
            downloads_url,
            True,
            False,
            _short_error(exc),
        )


def _check_inara(
    client: httpx.Client, inara_url: str, timeout: float
) -> ServiceStatus:
    """Probe the API root without a key.

    Inara answers an unauthenticated request with a 4xx instead of data: that
    still proves the host is up, so any answer except 404 or 5xx counts as
    reachable.  A key cannot be used here because the desktop never stores one.
    """
    url = inara_url.rstrip("/") + "/"
    try:
        with client.stream(
            "GET", url, headers={"Accept": "application/json"}, timeout=timeout
        ) as response:
            status = response.status_code
        if status == 404:
            return ServiceStatus(
                "inara_api",
                "Inara API",
                url,
                True,
                False,
                "HTTP 404 — адрес API не найден",
            )
        if status >= 500:
            return ServiceStatus(
                "inara_api",
                "Inara API",
                url,
                True,
                False,
                f"HTTP {status} — сервис недоступен",
            )
        if status >= 400:
            detail = f"HTTP {status} — API отвечает (нужен ключ)"
        else:
            detail = f"HTTP {status} — API отвечает"
        return ServiceStatus("inara_api", "Inara API", url, True, True, detail)
    except Exception as exc:
        return ServiceStatus(
            "inara_api",
            "Inara API",
            url,
            True,
            False,
            _short_error(exc),
        )


def _check_edsm(
    client: httpx.Client, edsm_url: str, timeout: float
) -> ServiceStatus:
    """Ask EDSM for Sol: the endpoint is public and needs no key."""
    try:
        with client.stream(
            "GET",
            edsm_url,
            params={"systemName": "Sol", "showId": 1},
            timeout=timeout,
        ) as response:
            status = response.status_code
        ok = 200 <= status < 400
        detail = f"HTTP {status}" if ok else f"HTTP {status} — сервис недоступен"
        return ServiceStatus("edsm_api", "EDSM API", edsm_url, True, ok, detail)
    except Exception as exc:
        return ServiceStatus(
            "edsm_api",
            "EDSM API",
            edsm_url,
            True,
            False,
            _short_error(exc),
        )


def _check_frontier(
    client: httpx.Client, frontier_url: str, timeout: float
) -> ServiceStatus:
    """Probe the public Frontier API host.

    The API answers an unauthenticated root request with 2xx, 204 or an auth
    error; all of those prove that Frontier infrastructure is reachable.  A
    404 means the address moved, and 5xx means the service is unusable.  This
    does not read a shard status: Frontier publishes no stable JSON feed for
    that.
    """
    url = frontier_url.rstrip("/") + "/"
    try:
        with client.stream(
            "GET", url, headers={"Accept": "application/json"}, timeout=timeout
        ) as response:
            status = response.status_code
        if status == 404:
            return ServiceStatus(
                FRONTIER_KEY,
                "Серверы Frontier",
                url,
                True,
                False,
                "HTTP 404 — адрес сервера не найден",
                ok_text="Доступны",
                bad_text="Недоступны",
            )
        if status >= 500:
            return ServiceStatus(
                FRONTIER_KEY,
                "Серверы Frontier",
                url,
                True,
                False,
                f"HTTP {status} — серверы недоступны",
                ok_text="Доступны",
                bad_text="Недоступны",
            )
        return ServiceStatus(
            FRONTIER_KEY,
            "Серверы Frontier",
            url,
            True,
            True,
            f"HTTP {status} — сервер отвечает",
            ok_text="Доступны",
            bad_text="Недоступны",
        )
    except Exception as exc:
        return ServiceStatus(
            FRONTIER_KEY,
            "Серверы Frontier",
            url,
            True,
            False,
            _short_error(exc),
            ok_text="Доступны",
            bad_text="Недоступны",
        )


def _format_size(size: int) -> str:
    if size >= 1024**3:
        return f"{size / 1024**3:.1f} ГБ"
    if size >= 1024**2:
        return f"{size / 1024**2:.1f} МБ"
    if size >= 1024:
        return f"{size / 1024:.1f} КБ"
    return f"{size} Б"


def _short_error(exc: Exception) -> str:
    text = f"{type(exc).__name__}: {exc}".strip()
    return text if len(text) <= 180 else text[:177] + "..."


__all__ = [
    "DEFAULT_TIMEOUT",
    "EDSM_API",
    "FRONTIER_API",
    "FRONTIER_KEY",
    "FRONTIER_OUTAGE_SECONDS",
    "FRONTIER_STABLE_SECONDS",
    "FRONTIER_UNSTABLE_SECONDS",
    "INARA_API",
    "SPANSH_API",
    "SPANSH_DOWNLOADS",
    "FrontierMonitor",
    "ServiceStatus",
    "all_online",
    "check_database",
    "check_services",
    "default_statuses",
]

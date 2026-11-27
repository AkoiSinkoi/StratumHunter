"""Service checks: Live means every network endpoint answered.

The checks are pure network code, so the tests use ``httpx.MockTransport`` and
never leave the machine.  They also pin the "range" request that keeps the
multi-gigabyte galaxy dump off the wire and the local SQLite probe, which must
not open the base.
"""

from __future__ import annotations

from pathlib import Path

import httpx
import pytest

from stratum_desktop.connectivity import (
    EDSM_API,
    FRONTIER_API,
    FRONTIER_OUTAGE_SECONDS,
    FRONTIER_STABLE_SECONDS,
    FRONTIER_UNSTABLE_SECONDS,
    INARA_API,
    SPANSH_API,
    SPANSH_DOWNLOADS,
    FrontierMonitor,
    all_online,
    check_database,
    check_services,
    default_statuses,
)

KEYS = [
    "spansh_api",
    "spansh_downloads",
    "inara_api",
    "edsm_api",
    "frontier_api",
    "local_database",
]


def client(handler: object) -> httpx.Client:
    return httpx.Client(transport=httpx.MockTransport(handler))  # type: ignore[arg-type]


def test_check_services_asks_both_endpoints_and_ranges_the_dump() -> None:
    seen: list[tuple[str, str | None]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append((str(request.url), request.headers.get("range")))
        if request.url.path.endswith("/search/systems"):
            return httpx.Response(200, json={"records": []})
        return httpx.Response(206)

    with client(handler) as http:
        statuses = check_services(client=http)

    assert [item.key for item in statuses] == KEYS
    # The base is local, so only the five network rows can be checked here.
    assert all(item.checked and item.ok for item in statuses[:5])
    assert seen[0][0].startswith(SPANSH_API + "/search/systems")
    assert seen[1][0] == SPANSH_DOWNLOADS
    assert seen[1][1] == "bytes=0-0"
    assert seen[2][0] == INARA_API + "/"
    assert seen[3][0].startswith(EDSM_API + "?systemName=Sol")
    assert seen[4][0] == FRONTIER_API


@pytest.mark.parametrize("status", [200, 206, 416])
def test_downloads_accept_partial_or_missing_range(status: int) -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("/search/systems"):
            return httpx.Response(200)
        return httpx.Response(status)

    with client(handler) as http:
        statuses = check_services(client=http)

    assert statuses[1].ok


def test_http_errors_mark_the_service_unavailable() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("/search/systems"):
            return httpx.Response(503)
        return httpx.Response(404)

    with client(handler) as http:
        statuses = check_services(client=http)

    assert [item.ok for item in statuses] == [False] * 6
    assert statuses[0].detail == "HTTP 503 — сервис недоступен"
    assert statuses[1].detail == "HTTP 404 — загрузки недоступны"
    assert statuses[2].detail == "HTTP 404 — адрес API не найден"
    assert statuses[3].detail == "HTTP 404 — сервис недоступен"
    assert statuses[4].detail == "HTTP 404 — адрес сервера не найден"


def test_inara_without_a_key_still_counts_as_reachable() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("/search/systems"):
            return httpx.Response(200)
        if request.url.host == "inara.cz":
            return httpx.Response(401)
        return httpx.Response(200)

    with client(handler) as http:
        statuses = check_services(client=http)

    inara = next(item for item in statuses if item.key == "inara_api")
    assert inara.ok
    assert "нужен ключ" in inara.detail


def test_the_inara_probe_uses_the_real_api_path() -> None:
    # Regression: the constant pointed at /api/v1, which answers 503, so the
    # status window reported Inara offline while Inara itself was up.
    assert INARA_API.rstrip("/").endswith("/inapi/v1")


def test_a_503_at_the_inara_root_is_reported_as_down() -> None:
    # The old wrong path answered exactly this, so it must not read as healthy.
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("/search/systems"):
            return httpx.Response(200)
        if request.url.host == "inara.cz":
            return httpx.Response(503)
        return httpx.Response(200)

    with client(handler) as http:
        statuses = check_services(client=http)

    inara = next(item for item in statuses if item.key == "inara_api")
    assert inara.ok is False


def test_network_errors_are_reported_not_raised() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("no network")

    with client(handler) as http:
        statuses = check_services(client=http)

    assert [item.checked for item in statuses] == [True] * 6
    assert [item.ok for item in statuses] == [False] * 6
    assert all("ConnectError" in item.detail for item in statuses[:5])


def test_default_rows_are_unchecked() -> None:
    statuses = default_statuses()
    assert [item.key for item in statuses] == KEYS
    assert [item.state_text for item in statuses] == ["Не проверялся"] * 6
    assert not all_online(statuses, source="api")


def test_live_requires_api_source_and_every_network_check_to_pass() -> None:
    statuses = tuple(
        item.__class__(
            item.key,
            item.title,
            item.url,
            True,
            True,
            "HTTP 200",
            item.ok_text,
            item.bad_text,
        )
        for item in default_statuses()
    )
    assert all_online(statuses, source="api")
    assert not all_online(statuses, source="database")
    assert not all_online(statuses[:1], source="api")
    assert not all_online((), source="api")


def test_a_frontier_outage_does_not_hide_a_working_route() -> None:
    statuses = tuple(
        item.__class__(
            item.key,
            item.title,
            item.url,
            True,
            item.key != "frontier_api",
            "HTTP 200",
            item.ok_text,
            item.bad_text,
        )
        for item in default_statuses()
    )

    assert all_online(statuses, source="api")


@pytest.mark.parametrize("status", [200, 204, 401, 403])
def test_frontier_auth_answers_still_prove_reachability(status: int) -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.host == "api.orerve.net":
            return httpx.Response(status)
        return httpx.Response(200)

    with client(handler) as http:
        statuses = check_services(client=http)

    frontier = next(item for item in statuses if item.key == "frontier_api")
    assert frontier.checked and frontier.ok
    assert frontier.state_text == "Доступны"
    assert f"HTTP {status}" in frontier.detail


@pytest.mark.parametrize("status", [404, 503])
def test_frontier_missing_address_or_server_error_is_unavailable(
    status: int,
) -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.host == "api.orerve.net":
            return httpx.Response(status)
        return httpx.Response(200)

    with client(handler) as http:
        statuses = check_services(client=http)

    frontier = next(item for item in statuses if item.key == "frontier_api")
    assert frontier.checked and not frontier.ok
    assert frontier.state_text == "Недоступны"
    assert "HTTP" in frontier.detail


def test_frontier_monitor_waits_for_a_sustained_outage() -> None:
    monitor = FrontierMonitor()
    assert monitor.observe(False, now=100.0) is False
    assert monitor.next_check_seconds(now=100.0) == pytest.approx(
        FRONTIER_UNSTABLE_SECONDS
    )

    # A manual check one minute later must not postpone the notice: the next
    # automatic check is moved up to the two-minute threshold.
    assert monitor.observe(False, now=160.0) is False
    assert monitor.next_check_seconds(now=160.0) == pytest.approx(60.0)

    assert monitor.observe(False, now=220.0) is True
    assert monitor.observe(False, now=400.0) is False
    assert monitor.next_check_seconds(now=400.0) == pytest.approx(
        FRONTIER_UNSTABLE_SECONDS
    )


def test_frontier_monitor_resets_after_recovery() -> None:
    monitor = FrontierMonitor()
    assert monitor.observe(False, now=0.0) is False
    assert monitor.observe(False, now=FRONTIER_OUTAGE_SECONDS) is True
    assert monitor.observe(True, now=200.0) is False
    assert monitor.down_since is None
    assert not monitor.notified
    assert monitor.next_check_seconds(now=200.0) == pytest.approx(
        FRONTIER_STABLE_SECONDS
    )

    # A new, independent outage gets its own one-shot notice.
    assert monitor.observe(False, now=300.0) is False
    assert monitor.observe(False, now=420.0) is True


def test_frontier_monitor_uses_the_long_interval_only_after_success() -> None:
    monitor = FrontierMonitor()
    assert not monitor.last_ok
    assert monitor.next_check_seconds(now=0.0) == pytest.approx(
        FRONTIER_UNSTABLE_SECONDS
    )

    assert monitor.observe(True, now=0.0) is False
    assert monitor.next_check_seconds(now=0.0) == pytest.approx(
        FRONTIER_STABLE_SECONDS
    )


def test_a_missing_database_does_not_turn_an_api_route_offline() -> None:
    statuses = tuple(
        item.__class__(
            item.key,
            item.title,
            item.url,
            True,
            item.key != "local_database",
            "HTTP 200",
            item.ok_text,
            item.bad_text,
        )
        for item in default_statuses()
    )
    assert all_online(statuses, source="api")


def test_the_database_row_reports_a_missing_file() -> None:
    status = check_database(None)
    assert status.key == "local_database"
    assert status.checked and not status.ok
    assert status.state_text == "Не найдена"
    assert status.detail == "файл не выбран"

    status = check_database(Path("does-not-exist.db"))
    assert not status.ok
    assert status.detail == "файл не найден"


def test_the_database_row_accepts_a_real_sqlite_file(
    tmp_path: Path,
) -> None:
    database = tmp_path / "spansh.db"
    database.write_bytes(b"SQLite format 3\x00" + b"\x00" * 512)

    status = check_database(database)

    assert status.ok
    assert status.state_text == "Найдена"
    assert status.detail.startswith("SQLite · ")
    assert str(database) == status.url


def test_the_database_row_rejects_a_foreign_file(tmp_path: Path) -> None:
    database = tmp_path / "not-a-base.db"
    database.write_bytes(b"hello")

    status = check_database(database)

    assert not status.ok
    assert "не SQLite" in status.detail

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
    INARA_API,
    SPANSH_API,
    SPANSH_DOWNLOADS,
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
    # The base is local, so only the four network rows can be checked here.
    assert all(item.checked and item.ok for item in statuses[:4])
    assert seen[0][0].startswith(SPANSH_API + "/search/systems")
    assert seen[1][0] == SPANSH_DOWNLOADS
    assert seen[1][1] == "bytes=0-0"
    assert seen[2][0] == INARA_API + "/"
    assert seen[3][0].startswith(EDSM_API + "?systemName=Sol")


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

    assert [item.ok for item in statuses] == [False, False, False, False, False]
    assert statuses[0].detail == "HTTP 503 — сервис недоступен"
    assert statuses[1].detail == "HTTP 404 — загрузки недоступны"
    assert statuses[2].detail == "HTTP 404 — адрес API не найден"
    assert statuses[3].detail == "HTTP 404 — сервис недоступен"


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


def test_network_errors_are_reported_not_raised() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("no network")

    with client(handler) as http:
        statuses = check_services(client=http)

    assert [item.checked for item in statuses] == [True] * 5
    assert [item.ok for item in statuses] == [False] * 5
    assert all("ConnectError" in item.detail for item in statuses[:4])


def test_default_rows_are_unchecked() -> None:
    statuses = default_statuses()
    assert [item.key for item in statuses] == KEYS
    assert [item.state_text for item in statuses] == ["Не проверялся"] * 5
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

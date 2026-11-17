"""Prefix completions must match the *start* of a name, and nothing else.

The completion list is what the commander sees while typing a route, so a
fuzzy hit from the server ("Los" for "Sol") would be worse than no suggestion
at all.  The local database path is checked against a real imported base and
the API path against a mock transport.
"""

from __future__ import annotations

import json
from collections.abc import Iterator
from pathlib import Path

import httpx
import pytest

from stratum_desktop.galaxy import ApiGalaxy, DiskCache, SqliteGalaxy
from stratum_desktop.importer import import_dump

SYSTEMS = [
    (1, "Sol", 0.0),
    (2, "Solaris", 10.0),
    (3, "Solati", 20.0),
    (4, "Alpha", 30.0),
    (5, "Alpha Centauri", 40.0),
    (6, "Alphabet", 50.0),
    (7, "Beta", 60.0),
    (8, "A_B", 70.0),
    (9, "AXB", 80.0),
    (10, "100% Pure", 90.0),
    (11, "100X Pure", 100.0),
]


def _write_dump(directory: Path) -> Path:
    source = directory / "dump.jsonl"
    lines = [
        json.dumps(
            {
                "id64": id64,
                "name": name,
                "coords": {"x": x, "y": 0.0, "z": 0.0},
            }
        )
        for id64, name, x in SYSTEMS
    ]
    source.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return source


@pytest.fixture()
def galaxy(tmp_path: Path) -> Iterator[SqliteGalaxy]:
    database = tmp_path / "galaxy.db"
    import_dump(_write_dump(tmp_path), database)
    local = SqliteGalaxy(database)
    try:
        yield local
    finally:
        local.close()


def test_sqlite_completions_start_with_the_prefix(galaxy: SqliteGalaxy) -> None:
    assert galaxy.suggest_systems("So") == ["Sol", "Solaris", "Solati"]


def test_sqlite_completions_ignore_case(galaxy: SqliteGalaxy) -> None:
    assert galaxy.suggest_systems("ALPHA") == [
        "Alpha",
        "Alpha Centauri",
        "Alphabet",
    ]


def test_sqlite_short_prefixes_are_not_queried(galaxy: SqliteGalaxy) -> None:
    assert galaxy.suggest_systems("S") == []
    assert galaxy.suggest_systems("   ") == []


def test_sqlite_completions_honour_the_limit(galaxy: SqliteGalaxy) -> None:
    assert galaxy.suggest_systems("So", limit=1) == ["Sol"]


def test_sqlite_completions_escape_like_wildcards(galaxy: SqliteGalaxy) -> None:
    # Without ESCAPE, "%" and "_" would match other names ("100X Pure", "AXB").
    assert galaxy.suggest_systems("100%") == ["100% Pure"]
    assert galaxy.suggest_systems("A_") == ["A_B"]


# --------------------------------------------------------------------------- #
# API
# --------------------------------------------------------------------------- #


def _api(
    handler,
) -> tuple[ApiGalaxy, list[str], httpx.Client]:
    calls: list[str] = []

    def recording(request: httpx.Request) -> httpx.Response:
        calls.append(request.url.path)
        return handler(request)

    client = httpx.Client(transport=httpx.MockTransport(recording))
    return ApiGalaxy(client=client), calls, client


PREFIX_PATH = "/api/systems/field_values/system_names"
SEARCH_PATH = "/api/search/systems"


def test_api_completions_come_from_the_prefix_index() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        assert request.url.path == PREFIX_PATH
        return httpx.Response(
            200,
            json={
                "values": [
                    "Solaris",
                    "Sol",
                    "Los",
                    "SOLARA",
                    "Solaris",
                    "Achenar",
                ],
                "min_max": [],
            },
        )

    galaxy, calls, client = _api(handler)
    try:
        assert galaxy.suggest_systems("Sol") == ["Sol", "Solaris", "SOLARA"]
    finally:
        galaxy.close()
        client.close()
    assert calls == [PREFIX_PATH]


def test_api_completions_fall_back_when_the_prefix_index_is_gone() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == PREFIX_PATH:
            return httpx.Response(404, json={"error": "Not Found"})
        return httpx.Response(
            200,
            json={
                "results": [
                    {"id64": 1, "name": "Sol"},
                    {"id64": 2, "name": "Solaris"},
                    {"id64": 3, "name": "Los"},
                ]
            },
        )

    galaxy, calls, client = _api(handler)
    try:
        assert galaxy.suggest_systems("Sol") == ["Sol", "Solaris"]
    finally:
        galaxy.close()
        client.close()
    assert calls == [PREFIX_PATH, SEARCH_PATH]


def test_api_completions_need_two_characters() -> None:
    galaxy, calls, client = _api(
        lambda request: httpx.Response(200, json={"values": []})
    )
    try:
        assert galaxy.suggest_systems("S") == []
    finally:
        galaxy.close()
        client.close()
    assert calls == []


def test_api_completions_reuse_the_disk_cache(tmp_path: Path) -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={"values": ["Sol"]})

    client = httpx.Client(transport=httpx.MockTransport(handler))
    galaxy = ApiGalaxy(client=client, cache=DiskCache(tmp_path))
    try:
        first = galaxy.suggest_systems("Sol")
        second = galaxy.suggest_systems("sol")
    finally:
        galaxy.close()

    assert first == second == ["Sol"]


def test_api_search_still_finds_an_exact_system() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            json={
                "results": [
                    {
                        "id64": 2,
                        "name": "Solaris",
                        "x": 10.0,
                        "y": 0.0,
                        "z": 0.0,
                    },
                    {
                        "id64": 1,
                        "name": "Sol",
                        "x": 0.0,
                        "y": 0.0,
                        "z": 0.0,
                    },
                ]
            },
        )

    galaxy, _calls, client = _api(handler)
    try:
        found = galaxy.find_system("Sol")
    finally:
        galaxy.close()
        client.close()

    assert found is not None
    assert found.name == "Sol"
    assert found.id64 == 1

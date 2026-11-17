"""Journal-discovered hulls: added once, remembered, and never duplicated.

The built-in roster is a module-level list, so every test restores it.  A test
that forgets the restore would leak a fake ship into the next one and hide a
real collision.
"""

from __future__ import annotations

import json
from collections.abc import Callable, Iterator
from pathlib import Path

import pytest

from stratum_desktop import ships
from stratum_desktop.ships import SHIP_PROFILES, SHIPS, ShipStore, ship_profile


@pytest.fixture()
def registry() -> Iterator[Callable[[], None]]:
    """Snapshot the mutable catalogue and return a restore callback."""
    saved_ships = list(SHIPS)
    saved_profiles = dict(SHIP_PROFILES)
    saved_aliases = dict(ships._ALIASES)

    def restore() -> None:
        SHIPS[:] = saved_ships
        SHIP_PROFILES.clear()
        SHIP_PROFILES.update(saved_profiles)
        ships._ALIASES.clear()
        ships._ALIASES.update(saved_aliases)

    yield restore
    restore()


# --------------------------------------------------------------------------- #
# register_ship
# --------------------------------------------------------------------------- #


def test_an_unknown_journal_hull_is_added(registry: Callable[[], None]) -> None:
    before = len(SHIPS)

    profile = ships.register_ship("PantherClipperMkX")

    assert profile is not None
    assert profile.key == "pantherclippermkx"
    assert profile.name == "Panther Clipper Mk X"
    assert len(SHIPS) == before + 1
    assert SHIP_PROFILES[profile.key] is profile
    assert ship_profile("PantherClipperMkX") is profile


def test_a_known_hull_is_not_registered_again(registry: Callable[[], None]) -> None:
    before = len(SHIPS)

    profile = ships.register_ship("Sidewinder")

    assert profile is not None
    assert profile.key == "sidewinder"
    assert len(SHIPS) == before


def test_the_same_identifier_is_registered_once(registry: Callable[[], None]) -> None:
    first = ships.register_ship("PantherClipperMkX")
    second = ships.register_ship("Panther Clipper Mk X")

    assert first is not None
    assert second is first
    assert [ship.key for ship in SHIPS].count(first.key) == 1


def test_blank_identifiers_are_ignored(registry: Callable[[], None]) -> None:
    assert ships.register_ship("") is None
    assert ships.register_ship("   ") is None


def test_the_silhouette_is_stable_for_the_same_identifier(
    registry: Callable[[], None],
) -> None:
    profile = ships.register_ship("PantherClipperMkX")
    assert profile is not None
    hull = profile.hull

    registry()
    again = ships.register_ship("PantherClipperMkX")

    assert again is not None
    assert again.hull == hull


def test_generated_hulls_do_not_collide(registry: Callable[[], None]) -> None:
    first = ships.register_ship("MinerOne")
    second = ships.register_ship("MinerTwo")

    assert first is not None and second is not None
    assert first.hull != second.hull
    assert len({ship.hull for ship in SHIPS}) == len(SHIPS)


def test_a_display_name_is_built_from_the_journal_id(registry: Callable[[], None]) -> None:
    profile = ships.register_ship("TypeX_Miner")

    assert profile is not None
    assert profile.name == "Type X Miner"


def test_a_display_name_collision_gets_a_journal_suffix(
    registry: Callable[[], None],
) -> None:
    profile = ships.register_ship("VultureMkII", name="Vulture")

    assert profile is not None
    assert profile.name == "Vulture (журнал)"
    assert sum(ship.name == "Vulture" for ship in SHIPS) == 1


# --------------------------------------------------------------------------- #
# ShipStore
# --------------------------------------------------------------------------- #


def test_a_new_hull_is_written_and_read_back(
    tmp_path: Path, registry: Callable[[], None]
) -> None:
    path = tmp_path / "ships.json"
    store = ShipStore(path)

    result = store.remember("PantherClipperMkX", name="Panther Clipper Mk X")

    assert result is not None
    assert result[1] is True
    payload = json.loads(path.read_text(encoding="utf-8"))
    assert payload["ships"] == [
        {
            "identifier": "pantherclippermkx",
            "name": "Panther Clipper Mk X",
        }
    ]

    registry()
    assert "pantherclippermkx" not in SHIP_PROFILES

    fresh = ShipStore(path)
    assert fresh.load() == 1
    assert fresh.warnings == []
    assert ship_profile("PantherClipperMkX").name == "Panther Clipper Mk X"


def test_a_known_hull_is_not_written(tmp_path: Path, registry: Callable[[], None]) -> None:
    store = ShipStore(tmp_path / "ships.json")

    result = store.remember("Sidewinder")

    assert result is not None
    assert result[0].key == "sidewinder"
    assert result[1] is False
    assert not store.path.exists()


def test_a_missing_file_is_not_a_warning(
    tmp_path: Path, registry: Callable[[], None]
) -> None:
    store = ShipStore(tmp_path / "ships.json")

    assert store.load() == 0
    assert store.warnings == []


@pytest.mark.parametrize(
    "text",
    ("not json at all", '{"ships": 5}', "[]"),
)
def test_a_broken_file_never_stops_the_app(
    tmp_path: Path, registry: Callable[[], None], text: str
) -> None:
    path = tmp_path / "ships.json"
    path.write_text(text, encoding="utf-8")
    store = ShipStore(path)

    assert store.load() == 0
    assert store.warnings


def test_a_write_failure_is_reported_but_keeps_the_ship(
    tmp_path: Path, registry: Callable[[], None]
) -> None:
    blocker = tmp_path / "blocked"
    blocker.write_text("not a directory", encoding="utf-8")
    store = ShipStore(blocker / "ships.json")

    result = store.remember("PantherClipperMkX")

    assert result is not None
    assert result[1] is True
    assert store.warnings
    assert ship_profile("PantherClipperMkX").name == "Panther Clipper Mk X"


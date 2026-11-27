"""Journal-discovered hulls: added once, remembered, and never duplicated.

The built-in roster is module-level and immutable.  Extra hulls live in a
:class:`~stratum_desktop.ships.ShipRegistry` owned by the store, so a test no
longer has to snapshot and restore module globals: a leak between tests is
structurally impossible.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from stratum_desktop.ships import (
    SHIP_PROFILES,
    SHIPS,
    ShipRegistry,
    ShipStore,
    ship_profile,
)


@pytest.fixture()
def registry() -> ShipRegistry:
    """A registry that starts as the built-in roster and grows on its own."""
    return ShipRegistry()


# --------------------------------------------------------------------------- #
# ShipRegistry.register
# --------------------------------------------------------------------------- #


def test_an_unknown_journal_hull_is_added(registry: ShipRegistry) -> None:
    before = len(registry.ships)

    profile = registry.register("PantherClipperMkX")

    assert profile is not None
    assert profile.key == "pantherclippermkx"
    assert profile.name == "Panther Clipper Mk X"
    assert len(registry.ships) == before + 1
    assert registry.profiles[profile.key] is profile
    assert registry.profile_for("PantherClipperMkX") is profile


def test_a_known_hull_is_not_registered_again(registry: ShipRegistry) -> None:
    before = len(registry.ships)

    profile = registry.register("Sidewinder")

    assert profile is not None
    assert profile.key == "sidewinder"
    assert len(registry.ships) == before


def test_the_same_identifier_is_registered_once(registry: ShipRegistry) -> None:
    first = registry.register("PantherClipperMkX")
    second = registry.register("Panther Clipper Mk X")

    assert first is not None
    assert second is first
    assert [ship.key for ship in registry.ships].count(first.key) == 1


def test_blank_identifiers_are_ignored(registry: ShipRegistry) -> None:
    assert registry.register("") is None
    assert registry.register("   ") is None


def test_the_silhouette_is_stable_for_the_same_identifier() -> None:
    profile = ShipRegistry().register("PantherClipperMkX")
    assert profile is not None
    hull = profile.hull

    again = ShipRegistry().register("PantherClipperMkX")

    assert again is not None
    assert again.hull == hull


def test_generated_hulls_do_not_collide(registry: ShipRegistry) -> None:
    first = registry.register("MinerOne")
    second = registry.register("MinerTwo")

    assert first is not None and second is not None
    assert first.hull != second.hull
    hulls = [ship.hull for ship in registry.ships]
    assert len(set(hulls)) == len(hulls)


def test_a_display_name_is_built_from_the_journal_id(
    registry: ShipRegistry,
) -> None:
    profile = registry.register("TypeX_Miner")

    assert profile is not None
    assert profile.name == "Type X Miner"


def test_a_display_name_collision_gets_a_journal_suffix(
    registry: ShipRegistry,
) -> None:
    profile = registry.register("VultureMkII", name="Vulture")

    assert profile is not None
    assert profile.name == "Vulture (журнал)"
    assert sum(ship.name == "Vulture" for ship in registry.ships) == 1


# --------------------------------------------------------------------------- #
# The built-in roster stays immutable
# --------------------------------------------------------------------------- #


def test_the_builtin_roster_is_read_only(registry: ShipRegistry) -> None:
    assert isinstance(SHIPS, tuple)
    with pytest.raises(TypeError):
        SHIP_PROFILES["not-a-ship"] = registry.ships[0]  # type: ignore[index]


def test_registries_do_not_share_state(registry: ShipRegistry) -> None:
    other = ShipRegistry()
    before_module = len(SHIPS)

    registry.register("PantherClipperMkX")

    assert "pantherclippermkx" not in other.profiles
    assert len(SHIPS) == before_module
    # The module-level helper still answers for the built-in roster only.
    assert ship_profile("PantherClipperMkX").key != "pantherclippermkx"


# --------------------------------------------------------------------------- #
# ShipStore
# --------------------------------------------------------------------------- #


def test_a_new_hull_is_written_and_read_back(tmp_path: Path) -> None:
    path = tmp_path / "ships.json"
    store = ShipStore(path)

    result = store.remember("PantherClipperMkX", name="Panther Clipper Mk X")

    assert result is not None
    assert result[1] is True
    payload = json.loads(path.read_text(encoding="utf-8"))
    assert payload["schema_version"]
    assert payload["ships"] == [
        {
            "identifier": "pantherclippermkx",
            "name": "Panther Clipper Mk X",
        }
    ]

    fresh = ShipStore(path)
    assert fresh.load() == 1
    assert fresh.warnings == []
    assert (
        fresh.registry.profile_for("PantherClipperMkX").name == "Panther Clipper Mk X"
    )


def test_a_known_hull_is_not_written(tmp_path: Path) -> None:
    store = ShipStore(tmp_path / "ships.json")

    result = store.remember("Sidewinder")

    assert result is not None
    assert result[0].key == "sidewinder"
    assert result[1] is False
    assert not store.path.exists()


def test_a_missing_file_is_not_a_warning(tmp_path: Path) -> None:
    store = ShipStore(tmp_path / "ships.json")

    assert store.load() == 0
    assert store.warnings == []


@pytest.mark.parametrize(
    "text",
    ("not json at all", '{"ships": 5}', "[]"),
)
def test_a_broken_file_never_stops_the_app(tmp_path: Path, text: str) -> None:
    path = tmp_path / "ships.json"
    path.write_text(text, encoding="utf-8")
    store = ShipStore(path)

    assert store.load() == 0
    assert store.warnings


def test_a_write_failure_is_reported_but_keeps_the_ship(tmp_path: Path) -> None:
    blocker = tmp_path / "blocked"
    blocker.write_text("not a directory", encoding="utf-8")
    store = ShipStore(blocker / "ships.json")

    result = store.remember("PantherClipperMkX")

    assert result is not None
    assert result[1] is True
    assert store.warnings
    assert (
        store.registry.profile_for("PantherClipperMkX").name
        == "Panther Clipper Mk X"
    )

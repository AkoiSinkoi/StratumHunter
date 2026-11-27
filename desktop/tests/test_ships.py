"""Variant-C emblems: one badge, one silhouette per ship, no game assets.

The shapes are pure data, so these checks run without a display; the Qt badge
reuses ``emblem_geometry`` and is painted by :class:`stratum_qt.widgets.ShipEmblem`.
"""

from __future__ import annotations

import itertools
import json
from pathlib import Path

import pytest

from stratum_desktop.schema import CURRENT_SCHEMA_VERSION
from stratum_desktop.ships import (
    DEFAULT_SHIP,
    SHIPS,
    SHIP_PROFILES,
    ShipStore,
    distance_text,
    emblem_geometry,
    fuel_text,
    guess_ship_key,
    jump_text,
    ship_profile,
)


def test_every_known_ship_has_its_own_profile_and_silhouette() -> None:
    keys = [ship.key for ship in SHIPS]
    hulls = [ship.hull for ship in SHIPS]

    assert len(keys) == len(set(keys)) == len(SHIPS)
    assert len(hulls) == len(set(hulls)) == len(SHIPS)
    assert len(SHIPS) >= 40
    assert all(len(ship.hull) >= 3 for ship in SHIPS)
    assert all(ship.description for ship in SHIPS)


def test_the_unknown_fallback_is_not_one_of_the_catalog_ships() -> None:
    assert DEFAULT_SHIP.key == "unknown"
    assert DEFAULT_SHIP.key not in SHIP_PROFILES


def test_a_journal_identifier_maps_to_the_right_profile() -> None:
    assert guess_ship_key("Sidewinder") == "sidewinder"
    assert guess_ship_key("CobraMkIII") == "cobramkiii"
    assert guess_ship_key("Cobra Mk III") == "cobramkiii"
    assert guess_ship_key("AspExplorer") == "aspexplorer"
    assert guess_ship_key("KraitPhantom") == "kraitphantom"
    assert guess_ship_key("Mandalay") == "mandalay"
    assert guess_ship_key("Anaconda") == "anaconda"


def test_an_unknown_or_empty_identifier_falls_back() -> None:
    assert guess_ship_key(None).startswith("unknown")
    assert guess_ship_key("") == "unknown"
    assert guess_ship_key("Thargoid Scout") == "unknown"
    assert ship_profile("Thargoid Scout") is DEFAULT_SHIP


@pytest.mark.parametrize(
    ("journal_id", "key"),
    [
        ("Empire_Eagle", "imperialeagle"),
        ("DiamondBack", "diamondbackscout"),
        ("DiamondBack_XL", "diamondbackexplorer"),
        ("TypeX", "alliancechieftain"),
        ("TypeX_2", "alliancechallenger"),
        ("TypeX_3", "alliancecrusader"),
        ("Python_NX", "pythonmkii"),
        ("Type9_Military", "type10"),
        ("Type9", "type9"),
        ("Type7", "type7"),
        ("Type6", "type6"),
        ("Type8", "type8"),
        ("Type11", "type11"),
        ("Panther Clipper Mk II", "pantherclippermkii"),
        ("Panther Clipper", "pantherclippermkii"),
        ("Federation_Corvette", "federalcorvette"),
        ("Empire_Trader", "imperialclipper"),
    ],
)
def test_journal_identifiers_of_the_full_roster(journal_id: str, key: str) -> None:
    assert guess_ship_key(journal_id) == key
    assert key in SHIP_PROFILES


def test_geometry_is_a_hex_badge_with_two_rings() -> None:
    geometry = emblem_geometry(SHIPS[0], 200)

    assert len(geometry["badge"]) == 12  # six points, flattened
    assert len(geometry["ring"]) == 12
    assert len(geometry["inner"]) == 12
    assert len(geometry["hull"]) == 2 * len(SHIPS[0].hull)
    assert len(geometry["details"]) == len(SHIPS[0].details)


def test_every_coordinate_stays_inside_the_canvas() -> None:
    for ship in SHIPS:
        geometry = emblem_geometry(ship, 180)
        values = [*geometry["badge"], *geometry["hull"]]
        for line in geometry["details"]:
            values.extend(line)
        assert min(values) >= 0
        assert max(values) <= 180


def test_the_badge_scales_with_the_canvas() -> None:
    small = emblem_geometry(SHIPS[0], 100)
    large = emblem_geometry(SHIPS[0], 200)

    centre_small = small["badge"][0]
    centre_large = large["badge"][0]
    assert centre_large == pytest.approx(centre_small * 2)


def test_tiny_sizes_are_clamped_instead_of_collapsing() -> None:
    geometry = emblem_geometry(SHIPS[0], 1)

    assert all(value >= 0 for value in geometry["badge"])
    assert max(geometry["badge"]) <= 24


def test_no_two_ships_share_a_scaled_hull() -> None:
    shapes = [
        tuple(round(value, 4) for value in emblem_geometry(ship, 100)["hull"])
        for ship in SHIPS
    ]

    for left, right in itertools.combinations(shapes, 2):
        assert left != right


# --------------------------------------------------------------------------- #
# Text formatters
# --------------------------------------------------------------------------- #


def test_fuel_shows_the_capacity_when_known() -> None:
    assert fuel_text(12.5, 32.0) == "12.5 / 32.0 т"
    assert fuel_text(12.5, None) == "12.5 т"
    assert fuel_text(None, 32.0) == "—"


def test_missing_jump_and_distance_are_an_explicit_dash() -> None:
    assert jump_text(None) == "—"
    assert jump_text(31.5) == "31.5 св. лет"
    assert distance_text(None) == "—"
    assert distance_text(12.0) == "12.0 св. лет"


# --------------------------------------------------------------------------- #
# Journal-discovered hulls
# --------------------------------------------------------------------------- #


def test_the_builtin_roster_is_read_only() -> None:
    assert isinstance(SHIPS, tuple)
    with pytest.raises(TypeError):
        SHIP_PROFILES["sidewinder"] = DEFAULT_SHIP  # type: ignore[index]


def test_a_remembered_ship_is_stamped_and_read_back(tmp_path: Path) -> None:
    path = tmp_path / "ships.json"
    store = ShipStore(path)
    result = store.remember("PantherClipperMkX")

    assert result is not None
    assert result[1] is True
    payload = json.loads(path.read_text(encoding="utf-8"))
    assert payload["schema_version"] == CURRENT_SCHEMA_VERSION
    assert payload["ships"] == [
        {"identifier": "pantherclippermkx", "name": "Panther Clipper Mk X"}
    ]

    fresh = ShipStore(path)
    assert fresh.load() == 1
    assert fresh.warnings == []
    assert fresh.registry.profile_for("PantherClipperMkX").name == (
        "Panther Clipper Mk X"
    )


def test_a_ships_file_from_a_newer_build_is_refused(tmp_path: Path) -> None:
    path = tmp_path / "ships.json"
    path.write_text(
        json.dumps(
            {
                "schema_version": CURRENT_SCHEMA_VERSION + 1,
                "ships": [
                    {
                        "identifier": "pantherclippermkx",
                        "name": "Panther Clipper Mk X",
                    }
                ],
            }
        ),
        encoding="utf-8",
    )

    store = ShipStore(path)

    assert store.load() == 0
    assert any("schema_version" in warning for warning in store.warnings)
    assert store.registry.profile_for("PantherClipperMkX") is DEFAULT_SHIP


def test_journal_ships_belong_to_the_store_that_found_them(
    tmp_path: Path,
) -> None:
    builtin_count = len(SHIPS)
    first = ShipStore(tmp_path / "first" / "ships.json")
    second = ShipStore(tmp_path / "second" / "ships.json")

    result = first.remember("PantherClipperMkX")

    assert result is not None
    assert first.registry.key_for("PantherClipperMkX") == "pantherclippermkx"
    assert second.registry.profile_for("PantherClipperMkX") is DEFAULT_SHIP
    assert len(SHIPS) == builtin_count
    assert "pantherclippermkx" not in SHIP_PROFILES

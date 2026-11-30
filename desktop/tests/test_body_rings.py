"""Rings survive the disk cache, and both Spansh signal shapes are read.

Two bugs met here on 2026-11-30.  ``Body.to_dict`` writes rings as
``tuple[tuple[str, str], ...]`` while ``_rings`` accepted only a list of dicts,
so every cached body came back without rings -- a cold search and a warm search
answered differently, and a ring with no mineral signals vanished from the
table.  Separately, the dump sends ring ``signals`` as a mapping while the
search sends a list, and only the list was parsed: published minerals read as
"nothing published".

Both are the same class of mistake the genus module already warns about:
absence of a handled shape must not become a negative.
"""

from __future__ import annotations

import json

from stratum_desktop.galaxy import (
    Body,
    _mineral_name,
    _ring_minerals_from_payload,
    _rings,
    normalise_ring_class,
)

SPANSH_ROW = {
    "id64": 42,
    "system_id64": 7,
    "name": "Test 4 a",
    "subtype": "High metal content world",
    "atmosphere": "No atmosphere",
    "gravity": 0.3,
    "surface_temperature": 180.0,
    "surface_pressure": 0.0,
    "is_landable": True,
    "rings": [
        {
            "name": "Test 4 a A Ring",
            "type": "Metal Rich",
            "signals": [{"name": "Monazite", "count": 2}],
        },
        {"name": "Test 4 a B Ring", "type": "Rocky"},
    ],
}


def _cached(body: Body) -> Body:
    """Round-trip through JSON, exactly as the disk cache does."""
    return Body.from_dict(json.loads(json.dumps(body.to_dict(), ensure_ascii=False)))


# --------------------------------------------------------------------------- #
# Cache round-trip
# --------------------------------------------------------------------------- #


def test_rings_survive_a_json_round_trip() -> None:
    original = Body.from_spansh(SPANSH_ROW, 7)

    restored = _cached(original)

    assert restored.rings == original.rings
    assert restored.rings == (
        ("Test 4 a A Ring", "MetalRich"),
        ("Test 4 a B Ring", "Rocky"),
    )


def test_a_ring_without_signals_survives_the_cache() -> None:
    # The module promises that a ring present but signal-less still earns a
    # row; losing it on the cached read broke that promise silently.
    original = Body.from_spansh(SPANSH_ROW, 7)

    restored = _cached(original)

    assert ("Test 4 a B Ring", "Rocky") in restored.rings


def test_minerals_and_minable_survive_the_cache() -> None:
    original = Body.from_spansh(SPANSH_ROW, 7)

    restored = _cached(original)

    assert restored.ring_minerals == original.ring_minerals
    assert restored.minable == original.minable
    assert restored.minable is True


def test_the_cached_read_matches_the_fresh_read() -> None:
    # The real symptom: the same query answered differently cold and warm.
    fresh = Body.from_spansh(SPANSH_ROW, 7)
    warm = _cached(fresh)

    assert fresh.rings == warm.rings
    assert fresh.ring_minerals == warm.ring_minerals


# --------------------------------------------------------------------------- #
# Both signal shapes
# --------------------------------------------------------------------------- #


def test_a_list_of_signals_is_read() -> None:
    rows = [
        {
            "name": "Ring A",
            "type": "Metal Rich",
            "signals": [{"name": "Monazite", "count": 3}],
        }
    ]

    assert _ring_minerals_from_payload(rows) == (("Ring A", "MetalRich", "Monazite", 3),)


def test_a_mapping_of_signals_is_read() -> None:
    # The dump shape; missing this made published minerals look unpublished.
    rows = [
        {
            "name": "Ring A",
            "type": "Metal Rich",
            "signals": {"$Monazite_Name;": 3},
        }
    ]

    result = _ring_minerals_from_payload(rows)

    assert result == (("Ring A", "MetalRich", "Monazite", 3),)


def test_both_shapes_agree() -> None:
    as_list = _ring_minerals_from_payload(
        [{"name": "R", "type": "Rocky", "signals": [{"name": "Musgravite", "count": 1}]}]
    )
    as_dict = _ring_minerals_from_payload(
        [{"name": "R", "type": "Rocky", "signals": {"$Musgravite_Name;": 1}}]
    )

    assert as_list == as_dict


def test_ring_class_from_the_dump_is_canonicalised() -> None:
    rows = [{"name": "Ring", "RingClass": "eRingClass_MetalRich"}]

    assert _rings(rows) == (("Ring", "MetalRich"),)


# --------------------------------------------------------------------------- #
# Edges
# --------------------------------------------------------------------------- #


def test_an_unknown_ring_class_does_not_crash() -> None:
    assert normalise_ring_class("Weird Stuff") == "WeirdStuff"
    assert _rings([{"name": "R", "type": "Weird Stuff"}]) == (("R", "WeirdStuff"),)


def test_missing_or_broken_rings_are_empty_not_an_error() -> None:
    for value in (None, [], "oops", 5, [1, 2, "x"]):
        assert _ring_minerals_from_payload(value) == ()
        assert _rings(value) == ()


def test_mineral_names_are_unwrapped_from_codes() -> None:
    assert _mineral_name("$Monazite_Name;") == "Monazite"
    assert _mineral_name("Monazite") == "Monazite"
    assert _mineral_name("") == ""
    assert _mineral_name(None) == ""

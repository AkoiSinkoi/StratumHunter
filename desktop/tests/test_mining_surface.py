"""Surface mining: the mode can finally find a body without a ring.

Two defects kept it empty on 2026-11-30.

``find_surface_near`` read bodies through ``bodies_with_rings``, which drops
everything without a ring -- and planetary mining points sit on landable
planets that usually carry none, so the mode searched an almost-empty set.

``_mining_locations`` matched the signal name with ``"PlanetaryMining" in
name``.  The dump spells it ``$PlanetaryMiningLocation_Name;`` and matched; the
search spells it ``"Planetary Mining Location"`` with spaces and did not, so a
searched body reported ``None`` -- "no data" -- while its count was in the row.
"""

from __future__ import annotations

import pytest

from stratum_desktop.galaxy import Body, _mining_locations
from stratum_desktop.mining import surface_hits

SURFACE_ROW = {
    "id64": 1,
    "system_id64": 100,
    "name": "Planet 3",
    "subtype": "High metal content world",
    "is_landable": True,
    "gravity": 0.3,
    "surface_temperature": 200.0,
    "surface_pressure": 0.01,
    "signals": [{"name": "Planetary Mining Location", "count": 5}],
}

DUMP_ROW = {
    "id64": 2,
    "system_id64": 100,
    "name": "Planet 4",
    "isLandable": True,
    "signals": {"signals": {"$PlanetaryMiningLocation_Name;": 7}},
}

RINGED_ROW = {
    "id64": 3,
    "system_id64": 100,
    "name": "Gas Giant 1",
    "subtype": "Class III gas giant",
    "rings": [{"name": "Ring A", "type": "MetalRich"}],
}


# --------------------------------------------------------------------------- #
# Signal parsing: both spellings
# --------------------------------------------------------------------------- #


def test_the_search_spelling_is_read() -> None:
    # "Planetary Mining Location" -- spaces broke the old substring match.
    assert _mining_locations([{"name": "Planetary Mining Location", "count": 5}]) == 5


def test_the_dump_spelling_is_read() -> None:
    assert _mining_locations({"signals": {"$PlanetaryMiningLocation_Name;": 7}}) == 7


def test_both_spellings_agree() -> None:
    search = _mining_locations([{"name": "Planetary Mining Location", "count": 5}])
    dump = _mining_locations({"signals": {"$PlanetaryMiningLocation_Name;": 5}})

    assert search == dump == 5


def test_unrelated_signals_are_not_counted() -> None:
    # A body with biology but no mining points must report no points, not a
    # count borrowed from another signal type.
    assert _mining_locations([{"name": "Biological", "count": 3}]) is None


def test_zero_points_is_distinguishable_from_no_data() -> None:
    # The module promises "no data" and "zero" are different; a missing signal
    # yields None, an explicit zero is a real answer.
    assert _mining_locations([{"name": "Biological", "count": 1}]) is None
    assert _mining_locations([{"name": "Planetary Mining Location", "count": 0}]) == 0


def test_a_body_reads_its_count_from_either_shape() -> None:
    searched = Body.from_spansh(SURFACE_ROW, 100)
    dumped = Body.from_spansh(DUMP_ROW, 100)

    assert searched.mining_locations == 5
    assert dumped.mining_locations == 7


# --------------------------------------------------------------------------- #
# The mode itself
# --------------------------------------------------------------------------- #


def test_a_landable_body_without_a_ring_is_found() -> None:
    # The whole point: this body has no ring, so the old reader dropped it.
    body = Body.from_spansh(SURFACE_ROW, 100)
    assert body.rings == ()

    hits = surface_hits([body], system_name="Test", minimum=1)

    assert len(hits) == 1
    assert hits[0].body_name == "Planet 3"
    assert hits[0].locations == 5


def test_a_ringed_body_without_points_is_not_a_surface_hit() -> None:
    ringed = Body.from_spansh(RINGED_ROW, 100)

    assert surface_hits([ringed], system_name="Test", minimum=1) == []


def test_the_minimum_filters_on_the_count() -> None:
    body = Body.from_spansh(SURFACE_ROW, 100)

    assert len(surface_hits([body], system_name="T", minimum=5)) == 1
    assert surface_hits([body], system_name="T", minimum=6) == []


@pytest.mark.parametrize(
    "value",
    (None, [], {}, "oops", [1, 2], [{"name": None, "count": 3}]),
)
def test_broken_signal_payloads_are_unknown_not_zero(value: object) -> None:
    assert _mining_locations(value) is None

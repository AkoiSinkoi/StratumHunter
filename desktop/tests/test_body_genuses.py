"""A body whose genera the catalogue already lists has been scanned by somebody.

``SAASignalsFound`` is written after a detailed surface scan, so Spansh carrying
``genuses`` for a body proves a DSS happened there.  On 2026-11-28 the tour
offered four bodies of ``Drojeae HK-P c22-13`` that already had five genera
each, Stratum among them, published minutes before the jump: 10 of 12 occupied
bodies that session would have been filtered by this.

The catalogue is not consistent about the shape, so both are parsed: the search
endpoint sends ``[{"name": "Stratum"}]``, the dump sends
``"$Codex_Ent_Stratum_Genus_Name;"``.
"""

from __future__ import annotations

from stratum_desktop.galaxy import Body, _biological_signals, _genuses


def _body(**kwargs) -> Body:
    return Body(id64=1, system_id64=1, name="Drojeae HK-P c22-13 B 4", **kwargs)


# --------------------------------------------------------------------------- #
# Genus parsing
# --------------------------------------------------------------------------- #


def test_genuses_from_the_search_endpoint_are_plain_names() -> None:
    raw = [
        {"name": "Shrubs"},
        {"name": "Stratum"},
        {"name": "Stratum"},
    ]

    assert _genuses(raw) == ("Shrubs", "Stratum")


def test_genuses_from_the_dump_lose_their_code_wrapper() -> None:
    raw = ["$Codex_Ent_Stratum_Genus_Name;", "$Codex_Ent_Bacterial_Genus_Name;"]

    assert _genuses(raw) == ("Stratum", "Bacterial")


def test_an_absent_genuses_field_is_empty_not_wrong() -> None:
    assert _genuses(None) == ()
    assert _genuses([]) == ()
    assert _genuses("Stratum") == ()


# --------------------------------------------------------------------------- #
# Signal parsing
# --------------------------------------------------------------------------- #


def test_biological_signals_from_the_search_shape() -> None:
    raw = [
        {"name": "$SAA_SignalType_Biological;", "count": 5},
        {"name": "$PlanetaryMiningLocation_Name;", "count": 24},
    ]

    assert _biological_signals(raw) == 5


def test_biological_signals_from_the_dump_shape() -> None:
    raw = {
        "signals": {
            "$SAA_SignalType_Biological;": 5,
            "$PlanetaryMiningLocation_Name;": 20,
        }
    }

    assert _biological_signals(raw) == 5


def test_no_biological_entry_means_no_count() -> None:
    assert _biological_signals([{"name": "$PlanetaryMiningLocation_Name;", "count": 9}]) is None
    assert _biological_signals(None) is None


# --------------------------------------------------------------------------- #
# The predicate the planner uses
# --------------------------------------------------------------------------- #


def test_a_body_with_genuses_counts_as_scanned() -> None:
    assert _body(genuses=("Stratum", "Bacterial")).scanned_by_someone is True


def test_a_body_without_genuses_is_not_called_scanned() -> None:
    # Empty means "the catalogue has nothing", which is not proof of a free
    # first footfall -- but it is not proof of a taken one either.
    assert _body(genuses=()).scanned_by_someone is False


def test_genuses_survive_a_round_trip_through_dict() -> None:
    original = _body(genuses=("Stratum",), biological_signals=2)

    restored = Body.from_dict(original.to_dict())

    assert restored.genuses == ("Stratum",)
    assert restored.biological_signals == 2
    assert restored.scanned_by_someone is True

"""Unit tests for the streaming Spansh loader.

These tests deliberately avoid PostgreSQL and psycopg: parsing, filtering and
dry-run statistics must work on a developer machine without a database.
"""

from __future__ import annotations

import bz2
import gzip
import json
from pathlib import Path

import pytest

from app.db.loaders.spansh import (
    CANDIDATE_ATMOSPHERES,
    BodyRecord,
    is_stratum_candidate,
    iter_records,
    load,
    parse_body,
    parse_system,
    stratum_tier,
    tier_from_values,
)

SYSTEM = {
    "id64": 100,
    "name": "Test System",
    "coords": {"x": 1.5, "y": -2.5, "z": 3.5},
    "allegiance": "Independent",
    "government": "Democracy",
    "primaryEconomy": "Extraction",
    "secondaryEconomy": "Industrial",
    "security": "Medium",
    "population": 12345,
    "bodyCount": 3,
    "date": "2026-11-16T10:00:00Z",
    "bodies": [
        {
            "id64": 101,
            "bodyId": 1,
            "name": "Test System A",
            "type": "Star",
            "subType": "M (Red dwarf) Star",
            "mainStar": True,
            "spectralClass": "M",
        },
        {
            "id64": 102,
            "bodyId": 2,
            "name": "Test System 2",
            "type": "Planet",
            "subType": "High metal content world",
            "isLandable": True,
            "gravity": 0.31,
            "surfaceTemperature": 201.0,
            "surfacePressure": 0.041,
            "atmosphereType": "Thin Ammonia",
            "distanceToArrival": 500.0,
            "updateTime": "2026-11-16T10:01:00Z",
        },
        {
            "id64": 103,
            "bodyId": 3,
            "name": "Test System 3",
            "type": "Planet",
            "subType": "Rocky body",
            "isLandable": True,
            "gravity": 0.31,
            "surfaceTemperature": 201.0,
            "surfacePressure": 0.041,
            "atmosphereType": "Thin Ammonia",
        },
    ],
}


def _candidate_body(**overrides: object) -> BodyRecord:
    base = dict(
        body_id64=1,
        system_id64=1,
        body_id=1,
        name="Candidate",
        type="Planet",
        sub_type="High metal content world",
        is_landable=True,
        gravity=0.3,
        surface_temperature=200.0,
        surface_pressure=0.05,
        atmosphere_type="Thin Ammonia",
        distance_to_arrival=None,
        main_star=False,
        spectral_class=None,
        luminosity=None,
        solar_masses=None,
        solar_radius=None,
        earth_masses=None,
        radius=None,
        volcanism_type=None,
        terraforming_state=None,
        reserve_level=None,
        was_discovered=None,
        was_mapped=None,
        was_footfalled=None,
        footfall_source=None,
        updated_at=None,
    )
    base.update(overrides)
    return BodyRecord(**base)  # type: ignore[arg-type]


def test_candidate_filter_accepts_boundaries() -> None:
    assert is_stratum_candidate(_candidate_body(gravity=0.05))
    assert is_stratum_candidate(_candidate_body(gravity=0.61))
    assert is_stratum_candidate(_candidate_body(surface_temperature=165.1))
    assert is_stratum_candidate(_candidate_body(surface_temperature=240.0))
    assert is_stratum_candidate(_candidate_body(surface_pressure=0.089))
    assert is_stratum_candidate(_candidate_body(surface_pressure=0.0999))
    for atmosphere in CANDIDATE_ATMOSPHERES:
        assert is_stratum_candidate(_candidate_body(atmosphere_type=atmosphere))


@pytest.mark.parametrize(
    ("overrides", "reason"),
    [
        ({"is_landable": False}, "not landable"),
        ({"type": "Star"}, "wrong type"),
        ({"sub_type": "Rocky body"}, "wrong subtype"),
        ({"atmosphere_type": "Thin Nitrogen"}, "wrong atmosphere"),
        ({"gravity": 0.049}, "gravity below"),
        ({"gravity": 0.611}, "gravity above"),
        ({"surface_temperature": 165.0}, "temperature is strict"),
        ({"surface_temperature": 240.1}, "temperature above ceiling"),
        ({"surface_pressure": 0.10}, "pressure is strict"),
        ({"was_footfalled": True}, "known visited"),
    ],
)
def test_candidate_filter_rejects(overrides: dict[str, object], reason: str) -> None:
    assert not is_stratum_candidate(_candidate_body(**overrides)), reason


def test_high_confidence_tier_is_the_narrow_band() -> None:
    assert stratum_tier(_candidate_body(surface_temperature=180.0, gravity=0.3)) == "high"
    assert tier_from_values(0.3, 180.0) == "high"
    # Band edges are inclusive.
    assert tier_from_values(0.15, 165.1) == "high"
    assert tier_from_values(0.45, 200.0) == "high"


@pytest.mark.parametrize(
    "overrides",
    [
        {"gravity": 0.14},
        {"gravity": 0.46},
        {"surface_temperature": 200.1},
        {"surface_temperature": 240.0},
    ],
)
def test_high_confidence_tier_falls_back_to_standard(overrides: dict[str, object]) -> None:
    assert stratum_tier(_candidate_body(**overrides)) == "standard"


def test_tier_is_none_outside_the_candidate_filter() -> None:
    assert stratum_tier(_candidate_body(surface_pressure=0.5)) is None
    assert stratum_tier(_candidate_body(was_footfalled=True)) is None


def test_unknown_footfall_is_kept() -> None:
    assert is_stratum_candidate(_candidate_body(was_footfalled=None))


def test_parse_system_and_main_star() -> None:
    parsed = parse_system(SYSTEM)
    assert parsed is not None
    assert parsed.system_id64 == 100
    assert parsed.name == "Test System"
    assert (parsed.x, parsed.y, parsed.z) == (1.5, -2.5, 3.5)
    assert parsed.main_star_subtype == "M (Red dwarf) Star"
    assert parsed.main_star_spectral_class == "M"
    assert parsed.updated_at is not None


def test_parse_body_accepts_journal_style_aliases() -> None:
    payload = {
        "id64": 102,
        "bodyId": 2,
        "name": "Test System 2",
        "type": "Planet",
        "subType": "High metal content world",
        "landable": True,
        "surfaceGravity": 0.31,
        "temperature": 201.0,
        "pressure": 0.041,
        "atmosphere": "Thin Ammonia",
        "WasDiscovered": True,
        "WasMapped": True,
        "WasFootfalled": False,
    }
    body = parse_body(payload, 100)
    assert body is not None
    assert body.is_landable is True
    assert body.gravity == 0.31
    assert body.surface_temperature == 201.0
    assert body.surface_pressure == 0.041
    assert body.atmosphere_type == "Thin Ammonia"
    assert body.was_discovered is True
    assert body.was_mapped is True
    assert body.was_footfalled is False
    assert is_stratum_candidate(body)


def test_iter_records_json_lines(tmp_path: Path) -> None:
    path = tmp_path / "systems.json"
    path.write_text(
        "\n".join(json.dumps({"id64": value, "name": f"S{value}"}) for value in (1, 2)),
        encoding="utf-8",
    )
    assert [record["id64"] for record in iter_records(path)] == [1, 2]


def test_iter_records_pretty_array_gzip(tmp_path: Path) -> None:
    path = tmp_path / "galaxy.json.gz"
    payload = "[\n  " + ",\n  ".join(
        json.dumps({"id64": value, "name": f"S{value}"}) for value in (1, 2)
    ) + "\n]\n"
    with gzip.open(path, "wt", encoding="utf-8") as stream:
        stream.write(payload)
    assert [record["id64"] for record in iter_records(path)] == [1, 2]


def test_iter_records_pretty_array_bz2(tmp_path: Path) -> None:
    path = tmp_path / "galaxy.json.bz2"
    payload = "[\n" + ",\n".join(
        json.dumps({"id64": value, "name": f"S{value}"}) for value in (3, 4)
    ) + "\n]"
    with bz2.open(path, "wt", encoding="utf-8") as stream:
        stream.write(payload)
    assert [record["id64"] for record in iter_records(path)] == [3, 4]


def test_load_dry_run_filters_candidates(tmp_path: Path) -> None:
    path = tmp_path / "galaxy.json"
    path.write_text(json.dumps([SYSTEM]), encoding="utf-8")
    stats = load(
        [(path, "galaxy")],
        dsn=None,
        dry_run=True,
        limit=10,
        progress_every=0,
    )
    assert stats.records_read == 1
    assert stats.systems_written == 1
    assert stats.bodies_written == 1
    assert stats.bodies_skipped == 2


def test_fresh_requires_single_input(tmp_path: Path) -> None:
    path = tmp_path / "galaxy.json"
    path.write_text("[]", encoding="utf-8")
    with pytest.raises(ValueError, match="one input"):
        load(
            [(path, "galaxy"), (path, "systems")],
            dsn="postgresql://unused",
            fresh=True,
            dry_run=False,
        )

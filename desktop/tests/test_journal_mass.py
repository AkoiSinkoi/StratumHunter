"""``Loadout`` carries the mass a jump is really computed from.

``MaxJumpRange`` alone is the unladen figure, so a route plotted from it asks
for jumps a loaded ship cannot make.  The other three fields -- ``UnladenMass``,
``Cargo`` and ``CargoCapacity`` -- are what let the plotter work from the real
hull.  They were not read at all before this.
"""

from __future__ import annotations

import json
from pathlib import Path

from stratum_desktop.journal import JournalReader


def _write(tmp_path: Path, records: list[dict]) -> None:
    path = tmp_path / "Journal.2026-12-01T100000.01.log"
    path.write_text(
        "\n".join(json.dumps(record, ensure_ascii=False) for record in records)
        + "\n",
        encoding="utf-8",
    )


def _loadout(**overrides: object) -> dict:
    record = {
        "event": "Loadout",
        "Ship": "Anaconda",
        "ShipName": "Long Shot",
        "MaxJumpRange": 49.6,
        "FuelLevel": 32.0,
        "FuelCapacity": 32.0,
        "UnladenMass": 1000.0,
        "Cargo": 100,
        "CargoCapacity": 400,
        "timestamp": "2026-12-01T10:00:00Z",
    }
    record.update(overrides)
    return record


def _snapshot(tmp_path: Path, records: list[dict]):
    _write(tmp_path, records)
    return JournalReader().read(tmp_path).snapshot


# --------------------------------------------------------------------------- #
# The fields reach the snapshot
# --------------------------------------------------------------------------- #


def test_the_unladen_mass_is_read(tmp_path: Path) -> None:
    snapshot = _snapshot(tmp_path, [_loadout()])

    assert snapshot is not None
    assert snapshot.unladen_mass == 1000.0


def test_the_cargo_is_read(tmp_path: Path) -> None:
    snapshot = _snapshot(tmp_path, [_loadout()])

    assert snapshot is not None
    assert snapshot.cargo == 100


def test_the_cargo_capacity_is_read(tmp_path: Path) -> None:
    snapshot = _snapshot(tmp_path, [_loadout()])

    assert snapshot is not None
    assert snapshot.cargo_capacity == 400


def test_the_current_mass_is_read_when_the_game_writes_it(tmp_path: Path) -> None:
    snapshot = _snapshot(tmp_path, [_loadout(Mass=1132.0)])

    assert snapshot is not None
    assert snapshot.mass == 1132.0


def test_the_jump_range_is_still_read(tmp_path: Path) -> None:
    # The new fields must not disturb the one that already worked.
    snapshot = _snapshot(tmp_path, [_loadout()])

    assert snapshot is not None
    assert snapshot.max_jump_range == 49.6


# --------------------------------------------------------------------------- #
# Missing fields do not invent numbers
# --------------------------------------------------------------------------- #


def test_a_loadout_without_masses_leaves_them_unset(tmp_path: Path) -> None:
    record = _loadout()
    for key in ("UnladenMass", "Cargo", "CargoCapacity", "Mass"):
        record.pop(key, None)

    snapshot = _snapshot(tmp_path, [record])

    assert snapshot is not None
    assert snapshot.unladen_mass is None
    assert snapshot.mass is None
    # Zero, not absent: the hold is known to be empty when the game says so,
    # and no cargo was ever reported here.
    assert snapshot.cargo == 0
    assert snapshot.cargo_capacity == 0


def test_a_negative_cargo_is_clamped(tmp_path: Path) -> None:
    # A negative hold cannot exist; clamping keeps the profile sane.
    snapshot = _snapshot(tmp_path, [_loadout(Cargo=-5)])

    assert snapshot is not None
    assert snapshot.cargo == 0


def test_a_broken_cargo_value_is_ignored(tmp_path: Path) -> None:
    snapshot = _snapshot(tmp_path, [_loadout(Cargo="not a number")])

    assert snapshot is not None
    assert snapshot.cargo == 0


def test_the_latest_loadout_wins(tmp_path: Path) -> None:
    # Reloading the game writes a fresh Loadout; the newest hold is the real one.
    snapshot = _snapshot(
        tmp_path,
        [
            _loadout(Cargo=100, timestamp="2026-12-01T10:00:00Z"),
            _loadout(Cargo=0, timestamp="2026-12-01T11:00:00Z"),
        ],
    )

    assert snapshot is not None
    assert snapshot.cargo == 0

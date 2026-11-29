"""Топливо корабля против топлива костюма.

Игра пишет `FuelLevel` в `LoadGame` независимо от того, чем управляет командир.
Сохранение на ногах даёт `Ship="ExplorationSuit_Class1"` и `FuelLevel=1.0`, и
раньше это значение попадало в снапшот корабля: полный бак 128 т показывался
как «1.0 / 128.0» или «0.0 / 128.0».  Воспроизведено 2026-11-29.
"""

from __future__ import annotations

import pytest

from stratum_desktop.journal import _JournalState
from stratum_desktop.ships import fuel_text

SHIP = "explorer_nx"


def _loaded(fuel: float = 65.0, capacity: float = 128.0) -> _JournalState:
    state = _JournalState()
    state.apply(
        {
            "event": "LoadGame",
            "Ship": SHIP,
            "FuelLevel": fuel,
            "FuelCapacity": capacity,
        }
    )
    return state


def test_a_load_on_foot_keeps_the_ship_fuel() -> None:
    state = _loaded()
    state.apply(
        {
            "event": "LoadGame",
            "Ship": "ExplorationSuit_Class1",
            "FuelLevel": 1.0,
            "FuelCapacity": 1.0,
        }
    )

    snapshot = state.snapshot()

    assert snapshot.fuel == pytest.approx(65.0)
    assert snapshot.fuel_capacity == pytest.approx(128.0)
    assert snapshot.ship == SHIP


def test_a_load_on_foot_is_reported_as_such() -> None:
    state = _loaded()
    state.apply(
        {
            "event": "LoadGame",
            "Ship": "ExplorationSuit_Class1",
            "FuelLevel": 1.0,
            "FuelCapacity": 1.0,
        }
    )

    snapshot = state.snapshot()

    assert snapshot.on_foot is True
    assert snapshot.vehicle == "foot"


def test_a_load_in_an_srv_is_reported_as_such() -> None:
    state = _loaded()
    state.apply(
        {
            "event": "LoadGame",
            "Ship": "TestBuggy",
            "FuelLevel": 0.5,
            "FuelCapacity": 1.0,
        }
    )

    snapshot = state.snapshot()

    assert snapshot.on_foot is True
    assert snapshot.vehicle == "srv"
    assert snapshot.fuel == pytest.approx(65.0)


def test_embark_returns_the_ship_fuel() -> None:
    state = _loaded()
    state.apply({"event": "LoadGame", "Ship": "ExplorationSuit_Class1", "FuelLevel": 1.0})
    state.apply({"event": "Embark", "OnFoot": False})

    snapshot = state.snapshot()

    assert snapshot.on_foot is False
    assert fuel_text(snapshot.fuel, snapshot.fuel_capacity) == "65.0 / 128.0 т"


def test_disembark_and_a_location_event_keep_the_commander_on_foot() -> None:
    state = _loaded()
    state.apply({"event": "Disembark", "OnFoot": True})
    state.apply({"event": "Location", "StarSystem": "Sifi OO-Z b13-1", "OnFoot": True})

    snapshot = state.snapshot()

    assert snapshot.on_foot is True
    assert fuel_text(snapshot.fuel, snapshot.fuel_capacity, on_foot=True) == "На ногах"


def test_a_jump_from_the_seat_clears_the_on_foot_flag() -> None:
    # Boarding is not always logged before the next jump, so a jump event with
    # OnFoot false means the pilot is back in the seat.
    state = _loaded()
    state.apply({"event": "Disembark", "OnFoot": True})
    state.apply({"event": "FSDJump", "StarSystem": "Next", "OnFoot": False})

    assert state.snapshot().on_foot is False


def test_a_load_in_a_ship_clears_the_on_foot_flag() -> None:
    state = _loaded()
    state.apply({"event": "Disembark", "OnFoot": True})
    state.apply({"event": "LoadGame", "Ship": SHIP, "FuelLevel": 70.0})

    snapshot = state.snapshot()

    assert snapshot.on_foot is False
    assert snapshot.fuel == pytest.approx(70.0)


# --------------------------------------------------------------------------- #
# The tile text
# --------------------------------------------------------------------------- #


def test_the_fuel_tile_names_the_place_instead_of_a_wrong_number() -> None:
    assert fuel_text(1.0, 128.0, on_foot=True) == "На ногах"
    assert fuel_text(None, 128.0, on_foot=True, vehicle="srv") == "В SRV"


def test_the_fuel_tile_still_works_in_the_seat() -> None:
    assert fuel_text(65.07, 128.0) == "65.1 / 128.0 т"
    assert fuel_text(None, 128.0) == "—"

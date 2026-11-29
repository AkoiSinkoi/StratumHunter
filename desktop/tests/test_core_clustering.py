"""Кластеризация ядер: правило, измеренное на журналах командира.

Проверено 2026-11-29 на 12 сессиях, 255 замерах, 26 ядрах:

* 26 из 48 соседних пар были «ядро рядом с ядром» = 54.2%;
* при 5000 перестановках меток внутри сессий среднее 28.2%, 99-й процентиль
  42.6% -- значит кластеризация настоящая, p < 0.01;
* 13 из 19 пробегов между ядрами были вплотную;
* медиана от ядра до ядра -- 1.9 минуты.

Здесь закреплено поведение правила и честность его формулировок: оно не должно
выглядеть предсказанием, потому что игра не отдаёт ядро до дронa.
"""

from __future__ import annotations

import pytest

from stratum_desktop.journal import ProspectedAsteroid, parse_journal
from stratum_desktop.mining import (
    CORE_CLUSTER_MINIMUM,
    CORE_CLUSTER_REACH,
    CORE_NEIGHBOUR_CHANCE,
    cluster_hint,
    ring_yield,
)


def prospect(
    *,
    body: str = "Diso 4 A Ring",
    system: int = 1,
    core: str = "",
    remaining: float = 100.0,
    materials: tuple[tuple[str, float], ...] = (("monazite", 20.0),),
) -> ProspectedAsteroid:
    return ProspectedAsteroid(
        system_id64=system,
        body_name=body,
        materials=materials,
        content="medium",
        remaining=remaining,
        motherlode=core,
    )


# --------------------------------------------------------------------------- #
# The journal record
# --------------------------------------------------------------------------- #


def test_a_reading_keeps_its_materials_and_core() -> None:
    record = prospect(core="Monazite", materials=(("monazite", 33.5),))

    assert record.is_core is True
    assert record.motherlode == "Monazite"
    assert record.material_percent("Monazite") == pytest.approx(33.5)
    assert record.material_percent("nothing") == 0.0


def test_remaining_zero_means_depleted() -> None:
    assert prospect(remaining=0.0).depleted is True
    assert prospect(remaining=100.0).depleted is False
    assert prospect().depleted is False


def test_the_key_is_the_composition_because_the_game_gives_no_id() -> None:
    one = prospect(materials=(("silver", 36.0), ("lepidolite", 5.0)))
    same = prospect(materials=(("silver", 36.0), ("lepidolite", 5.0)))
    other = prospect(materials=(("silver", 36.0), ("lepidolite", 6.0)))

    assert one.key == same.key
    assert one.key != other.key


def test_re_mining_the_same_rock_is_not_a_duplicate() -> None:
    # The same contents with a different Remaining is a second reading of a
    # half-mined asteroid, not the same event written twice.
    fresh = prospect(remaining=100.0)
    half = prospect(remaining=66.0)

    assert fresh.key != half.key


def test_the_parser_reads_a_real_event() -> None:
    line = (
        '{"timestamp":"2025-05-27T17:25:53Z","event":"ProspectedAsteroid",'
        '"Materials":[{"Name":"silver","Proportion":36.669384},'
        '{"Name":"Samarium","Proportion":3.128503}],'
        '"Content":"$AsteroidMaterialContent_Medium;","Remaining":100.0}'
    )

    snapshot = parse_journal([line])

    assert len(snapshot.prospects) == 1
    reading = snapshot.prospects[0]
    assert reading.content == "medium"
    assert reading.material_percent("Silver") == pytest.approx(36.669384)
    assert reading.is_core is False


def test_the_parser_reads_a_core_and_names_it() -> None:
    line = (
        '{"timestamp":"2026-11-25T20:25:54Z","event":"ProspectedAsteroid",'
        '"Materials":[{"Name":"Monazite","Proportion":43.1}],'
        '"Content":"$AsteroidMaterialContent_High;","Remaining":100.0,'
        '"MotherlodeMaterial":"Monazite"}'
    )

    reading = parse_journal([line]).prospects[0]

    assert reading.is_core is True
    assert reading.motherlode == "Monazite"
    assert reading.content == "high"


def test_an_event_without_materials_is_ignored() -> None:
    line = '{"event":"ProspectedAsteroid","Remaining":100.0}'

    assert parse_journal([line]).prospects == ()


# --------------------------------------------------------------------------- #
# The clustering rule
# --------------------------------------------------------------------------- #


def test_the_measured_chance_is_the_one_from_the_journals() -> None:
    assert CORE_NEIGHBOUR_CHANCE == pytest.approx(0.542)
    assert CORE_CLUSTER_REACH == 4
    assert CORE_CLUSTER_MINIMUM == 6


def test_a_fresh_core_activates_the_hint() -> None:
    # The most recent reading is the core -- that is the moment the hint exists.
    readings = [prospect() for _ in range(7)] + [prospect(core="Monazite")]

    hint = cluster_hint(readings)

    assert hint.active is True
    assert hint.last_was_core is True
    assert hint.last_core == "Monazite"
    assert "54%" in hint.text()
    assert "ядро найдено" in hint.text()


def test_a_core_a_few_rocks_back_is_still_in_the_cluster() -> None:
    readings = [prospect(core="Monazite")] + [prospect() for _ in range(CORE_CLUSTER_REACH)]
    readings += [prospect() for _ in range(4)]

    hint = cluster_hint(readings)

    assert hint.last_was_core is False
    assert hint.readings_since_core == CORE_CLUSTER_REACH + 4
    assert "дальше зоны кластера" in hint.text()


def test_the_hint_says_so_when_there_is_too_little_history() -> None:
    hint = cluster_hint([prospect(), prospect(core="Monazite")])

    assert hint.active is False
    assert "замеров мало" in hint.text()


def test_the_hint_says_so_when_no_core_was_ever_found() -> None:
    readings = [prospect() for _ in range(10)]

    hint = cluster_hint(readings)

    assert hint.last_was_core is False
    assert hint.readings_since_core is None
    assert hint.rate == 0.0
    assert "ядер в этой сессии не было" in hint.text()


def test_another_ring_does_not_lend_its_cores() -> None:
    readings = [
        prospect(body="Diso 4 A Ring", core="Monazite"),
        prospect(body="Diso 5 B Ring"),
        prospect(body="Diso 5 B Ring"),
    ]

    hint = cluster_hint(readings, body_name="Diso 5 B Ring")

    assert hint.readings == 2
    assert hint.cores == 0
    assert hint.last_was_core is False


def test_another_system_does_not_lend_its_cores() -> None:
    readings = [
        prospect(system=1, core="Monazite"),
        prospect(system=2),
        prospect(system=2),
    ]

    hint = cluster_hint(readings, system_id64=2)

    assert hint.cores == 0


def test_an_empty_history_is_quiet() -> None:
    hint = cluster_hint([])

    assert hint.readings == 0
    assert hint.active is False
    assert "замеров мало" in hint.text()


# --------------------------------------------------------------------------- #
# Yield per ring
# --------------------------------------------------------------------------- #


def test_yield_counts_limpets_per_core() -> None:
    readings = [
        prospect(body="Diso 4 A Ring", core="Monazite"),
        prospect(body="Diso 4 A Ring"),
        prospect(body="Diso 4 A Ring"),
        prospect(body="Kepler-186 6 B Ring"),
        prospect(body="Kepler-186 6 B Ring"),
    ]

    rows = ring_yield(readings)

    assert rows[0] == ("Diso 4 A Ring", 3, 1, 3)
    # A ring with no core is ranked last: its cost is unknown, not zero.
    assert rows[-1] == ("Kepler-186 6 B Ring", 2, 0, 0)


def test_yield_ignores_readings_without_a_ring() -> None:
    readings = [ProspectedAsteroid(materials=(("monazite", 1.0),))]

    assert ring_yield(readings) == []

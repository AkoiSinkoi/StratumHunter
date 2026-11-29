"""План из локальных сканов: тур должен работать на неисследованной границе.

На границе Spansh не знает ни одного тела: командир сканирует 35 тел, а каталог
отдаёт ноль, и маршрут не строится.  Журнал при этом содержит всё, что нужно
гейту.  Здесь закреплено чтение этих данных и два дефекта, найденные при
первом подключении:

* журнал пишет ``High metal content body``, каталог — ``world``, и проверка
  подтипа знала только второе: **0 кандидатов** из 489 сканов;
* ``SurfaceGravity`` в метрах на секунду в квадрате (``3.62``), а окна гейта в
  g: без деления на 9.80665 каждое тело выглядело в 9.8 раза тяжелее и падало
  из любого окна — ещё 186 отказов.
"""

from __future__ import annotations

import pytest

from stratum_desktop.filter import is_hmc_subtype
from stratum_desktop.journal import (
    PASCAL_PER_ATMOSPHERE,
    MPS2_PER_G,
    parse_journal,
)
from stratum_desktop.model import PriorScorer
from stratum_desktop.planner import bodies_from_scans, score_scanned_bodies


# --------------------------------------------------------------------------- #
# The two unit bugs
# --------------------------------------------------------------------------- #


def test_the_journal_spelling_of_hmc_is_recognised() -> None:
    # The catalogue says "world"; the journal says "body".  Only one of them
    # used to pass, which made every journal-sourced body invisible.
    assert is_hmc_subtype("High metal content body") is True
    assert is_hmc_subtype("High metal content world") is True
    assert is_hmc_subtype("High_Metal_Content_Body") is True
    assert is_hmc_subtype("Rocky body") is False
    assert is_hmc_subtype(None) is False


def test_the_unit_factors_are_the_standard_ones() -> None:
    assert MPS2_PER_G == pytest.approx(9.80665)
    assert PASCAL_PER_ATMOSPHERE == pytest.approx(101325.0)


# --------------------------------------------------------------------------- #
# Reading a scan
# --------------------------------------------------------------------------- #

SCAN = (
    '{"timestamp":"2026-11-29T16:00:00Z","event":"Scan","ScanType":"Detailed",'
    '"BodyName":"Pru Eurk RY-B b13-2 B 4","BodyID":31,'
    '"StarSystem":"Pru Eurk RY-B b13-2","SystemAddress":123,'
    '"PlanetClass":"High metal content body",'
    '"Atmosphere":"thin sulfur dioxide atmosphere",'
    '"SurfaceGravity":3.618164,"SurfaceTemperature":173.121704,'
    '"SurfacePressure":790.5,"Landable":true,"MassEM":0.42,"Radius":2100000.0,'
    '"Volcanism":"","TidalLock":true,"TerraformState":"",'
    '"DistanceFromArrivalLS":1200.5,"WasFootfalled":false,'
    '"Rings":[{"Name":"Body A Ring","RingClass":"eRingClass_MetalRich"}]}'
)


def test_a_scan_becomes_a_body_with_gate_units() -> None:
    snapshot = parse_journal([SCAN])

    assert len(snapshot.scanned_bodies) == 1
    body = snapshot.scanned_bodies[0]

    # Gravity arrives in m/s² and is stored in g.
    assert body.gravity == pytest.approx(3.618164 / 9.80665, rel=1e-6)
    # Pressure arrives in Pa and is stored in atm.
    assert body.pressure == pytest.approx(790.5 / 101325.0, rel=1e-6)
    assert body.temperature == pytest.approx(173.121704)
    assert body.subtype == "High metal content body"
    assert body.is_landable is True
    assert body.footfalled is False
    assert body.rings == (("Body A Ring", "eRingClass_MetalRich"),)


def test_the_scan_keeps_the_body_identity() -> None:
    body = parse_journal([SCAN]).scanned_bodies[0]

    assert body.body_name == "Pru Eurk RY-B b13-2 B 4"
    assert body.body_id == 31
    assert body.system_name == "Pru Eurk RY-B b13-2"
    assert body.system_id64 == 123
    assert body.key == "123|31"


def test_a_star_scan_is_not_a_body() -> None:
    line = (
        '{"event":"Scan","BodyName":"Pru Eurk RY-B b13-2","BodyID":0,'
        '"StarSystem":"Pru Eurk RY-B b13-2","SystemAddress":123,'
        '"StarType":"M","SurfaceTemperature":3000.0}'
    )

    assert parse_journal([line]).scanned_bodies == ()


def test_a_belt_cluster_is_not_a_body() -> None:
    line = (
        '{"event":"Scan","BodyName":"Pru Eurk RY-B b13-2 A Belt Cluster 1",'
        '"BodyID":5,"StarSystem":"Pru Eurk RY-B b13-2","SystemAddress":123}'
    )

    assert parse_journal([line]).scanned_bodies == ()


# --------------------------------------------------------------------------- #
# Building and scoring
# --------------------------------------------------------------------------- #


def test_scans_become_scorable_bodies() -> None:
    snapshot = parse_journal([SCAN])

    bodies = bodies_from_scans(snapshot.scanned_bodies)

    assert len(bodies) == 1
    assert bodies[0].name == "Pru Eurk RY-B b13-2 B 4"
    assert bodies[0].gravity == pytest.approx(0.369, rel=1e-2)
    assert bodies[0].rings == (("Body A Ring", "eRingClass_MetalRich"),)


def test_a_scanned_body_passes_the_gate_and_gets_scored() -> None:
    snapshot = parse_journal([SCAN])

    scored = score_scanned_bodies(snapshot.scanned_bodies, PriorScorer())

    assert len(scored) == 1
    assert 0.0 <= scored[0].probability <= 1.0
    assert scored[0].tier in ("high", "standard")


def test_scans_can_be_filtered_to_one_system() -> None:
    other = SCAN.replace("Pru Eurk RY-B b13-2", "Somewhere Else").replace(
        '"SystemAddress":123', '"SystemAddress":999'
    )
    snapshot = parse_journal([SCAN, other])

    mine = bodies_from_scans(snapshot.scanned_bodies, system_id64=999)

    assert len(mine) == 1
    assert mine[0].system_id64 == 999


def test_a_rocky_body_is_not_scored() -> None:
    rocky = SCAN.replace("High metal content body", "Rocky body")

    scored = score_scanned_bodies(
        parse_journal([rocky]).scanned_bodies, PriorScorer()
    )

    assert scored == []


def test_a_body_outside_the_window_is_not_scored() -> None:
    # 900 K is far above every thin-atmosphere window.
    hot = SCAN.replace('"SurfaceTemperature":173.121704', '"SurfaceTemperature":900.0')

    scored = score_scanned_bodies(parse_journal([hot]).scanned_bodies, PriorScorer())

    assert scored == []


def test_a_body_without_figures_is_not_scored() -> None:
    incomplete = (
        '{"event":"Scan","BodyName":"X 1","BodyID":1,"StarSystem":"X",'
        '"SystemAddress":1,"PlanetClass":"High metal content body",'
        '"Atmosphere":"thin sulfur dioxide atmosphere"}'
    )

    scored = score_scanned_bodies(
        parse_journal([incomplete]).scanned_bodies, PriorScorer()
    )

    assert scored == []


def test_scoring_the_same_scan_twice_does_not_duplicate_it() -> None:
    # The journal writes one Scan per body; a second one must replace, not add.
    snapshot = parse_journal([SCAN, SCAN])

    assert len(snapshot.scanned_bodies) == 1

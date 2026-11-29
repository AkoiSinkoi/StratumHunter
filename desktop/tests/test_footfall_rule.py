"""Строгое правило отбора: доказанная свобода и ровно две биологии.

Владелец сформулировал его однозначно: полумеры не нужны, и «две биологии» —
это **ровно две**, а не «две и больше».  Останавливаться только там, где первый
шаг доказанно свободен (бонус x5 на месте) и на теле ровно два биологических
сигнала: одна проба не окупает посадку, а три и больше — это другой план отбора.

Доказать «свободно» может только журнал: ``WasFootfalled=False`` — единственное
поле во всей цепочке, которое утверждает отрицание.  Spansh не публикует признак
первого шага вовсе (проверено по всем полям строки тела и детальному эндпоинту),
а EDDN доказывает лишь то, что образец **сдан**.
"""

from __future__ import annotations

import pytest

from stratum_desktop.journal import ScannedBody, parse_journal
from stratum_desktop.planner import (
    FOOTFALL_FREE,
    FOOTFALL_TAKEN,
    FOOTFALL_UNKNOWN,
    REQUIRED_BIOLOGICAL_SIGNALS,
    body_is_offerable,
    footfall_status,
    footfall_title,
    has_exact_biology,
    system_is_worth_a_stop,
)


# --------------------------------------------------------------------------- #
# The three-valued answer
# --------------------------------------------------------------------------- #


def test_the_journal_proving_a_footfall_means_taken() -> None:
    assert footfall_status(journal_flag=True) == FOOTFALL_TAKEN


def test_the_journal_proving_no_footfall_means_free() -> None:
    # The only source that can state a negative, and the only proof accepted.
    assert footfall_status(journal_flag=False) == FOOTFALL_FREE


def test_an_eddn_sample_means_taken() -> None:
    # A submitted sample is proof somebody walked the body first.
    assert footfall_status(eddn_sampled=True) == FOOTFALL_TAKEN


def test_silence_is_unknown_not_free() -> None:
    # Spansh has no footfall field, so a body nobody scanned is unknown.
    assert footfall_status() == FOOTFALL_UNKNOWN


def test_a_taken_body_is_never_downgraded_to_free() -> None:
    assert (
        footfall_status(journal_flag=True, eddn_sampled=False) == FOOTFALL_TAKEN
    )


def test_every_status_has_a_title() -> None:
    for status in (FOOTFALL_FREE, FOOTFALL_TAKEN, FOOTFALL_UNKNOWN):
        assert footfall_title(status)


# --------------------------------------------------------------------------- #
# Exactly two genera -- not "at least two"
# --------------------------------------------------------------------------- #


def test_the_required_count_is_two() -> None:
    assert REQUIRED_BIOLOGICAL_SIGNALS == 2


@pytest.mark.parametrize(
    ("signals", "exact"),
    (
        (None, False),
        (0, False),
        (1, False),
        (2, True),
        (3, False),
        (4, False),
        (12, False),
    ),
)
def test_the_count_must_be_exactly_two(signals, exact) -> None:
    assert has_exact_biology(signals) is exact


def test_more_than_two_is_rejected() -> None:
    # The owner was explicit: "не больше не меньше".
    assert has_exact_biology(3) is False
    assert has_exact_biology(6) is False


def test_an_unreported_count_is_rejected() -> None:
    assert has_exact_biology(None) is False


# --------------------------------------------------------------------------- #
# The combined rule
# --------------------------------------------------------------------------- #


@pytest.mark.parametrize(
    ("status", "signals", "offerable"),
    (
        (FOOTFALL_FREE, 2, True),
        (FOOTFALL_FREE, 1, False),
        (FOOTFALL_FREE, 3, False),
        (FOOTFALL_FREE, None, False),
        (FOOTFALL_TAKEN, 2, False),
        (FOOTFALL_UNKNOWN, 2, False),
        (FOOTFALL_UNKNOWN, None, False),
    ),
)
def test_a_body_is_offered_only_when_both_hold(status, signals, offerable) -> None:
    assert body_is_offerable(status, signals) is offerable


def test_a_system_needs_one_proven_free_body_with_exactly_two() -> None:
    assert system_is_worth_a_stop([FOOTFALL_FREE]) is True
    assert system_is_worth_a_stop([FOOTFALL_TAKEN, FOOTFALL_FREE]) is True


def test_a_system_of_unknowns_is_not_worth_a_stop() -> None:
    assert system_is_worth_a_stop([FOOTFALL_UNKNOWN]) is False
    assert system_is_worth_a_stop([FOOTFALL_UNKNOWN, FOOTFALL_UNKNOWN]) is False
    assert system_is_worth_a_stop([]) is False


def test_a_system_of_taken_bodies_is_not_worth_a_stop() -> None:
    assert system_is_worth_a_stop([FOOTFALL_TAKEN]) is False


# --------------------------------------------------------------------------- #
# The journal carries both facts
# --------------------------------------------------------------------------- #


def test_a_scan_keeps_the_footfall_flag() -> None:
    free = (
        '{"event":"Scan","BodyName":"X 1","BodyID":1,"StarSystem":"X",'
        '"SystemAddress":1,"PlanetClass":"High metal content body",'
        '"Atmosphere":"thin carbon dioxide atmosphere","SurfaceGravity":2.0,'
        '"SurfaceTemperature":180.0,"SurfacePressure":3000.0,"WasFootfalled":false}'
    )
    taken = free.replace('"WasFootfalled":false', '"WasFootfalled":true')

    assert parse_journal([free]).scanned_bodies[0].footfalled is False
    assert parse_journal([taken]).scanned_bodies[0].footfalled is True


def test_a_scan_without_the_flag_stays_unknown() -> None:
    line = (
        '{"event":"Scan","BodyName":"X 1","BodyID":1,"StarSystem":"X",'
        '"SystemAddress":1,"PlanetClass":"High metal content body"}'
    )

    body = parse_journal([line]).scanned_bodies[0]
    assert body.footfalled is None
    assert footfall_status(journal_flag=body.footfalled) == FOOTFALL_UNKNOWN


def test_the_fss_reports_the_biological_count() -> None:
    line = (
        '{"event":"FSSBodySignals","BodyID":1,"BodyName":"X 1",'
        '"SystemAddress":1,"Signals":['
        '{"Type":"$SAA_SignalType_Biological;","Count":2},'
        '{"Type":"$PlanetaryMiningLocation_Name;","Count":15}]}'
    )

    snapshot = parse_journal([line])

    assert snapshot.biological_counts == {"1|x 1": 2}


def test_the_fss_count_matches_the_rule() -> None:
    line = (
        '{"event":"FSSBodySignals","BodyID":1,"BodyName":"X 1",'
        '"SystemAddress":1,"Signals":['
        '{"Type":"$SAA_SignalType_Biological;","Count":3}]}'
    )

    counts = parse_journal([line]).biological_counts

    assert counts["1|x 1"] == 3
    assert has_exact_biology(counts["1|x 1"]) is False


def test_a_body_with_one_genus_is_rejected() -> None:
    line = (
        '{"event":"FSSBodySignals","BodyID":1,"BodyName":"X 1",'
        '"SystemAddress":1,"Signals":['
        '{"Type":"$SAA_SignalType_Biological;","Count":1}]}'
    )

    counts = parse_journal([line]).biological_counts

    assert has_exact_biology(counts["1|x 1"]) is False


def test_the_scan_record_keeps_what_the_rule_needs() -> None:
    body = ScannedBody(body_name="X 1", footfalled=False)

    assert body.footfalled is False
    assert hasattr(body, "subtype")

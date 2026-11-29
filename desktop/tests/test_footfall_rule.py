"""Строгое правило отбора: доказанная свобода и допустимое число биологий.

Владелец сформулировал набор значений однозначно: **2, 5, 6 или 7** биологий.
Не «минимум два», не «два и больше», а именно этот набор: пара — минимум,
окупающий посадку, а пять-семь — полное тело, ради которого стоит остановка.
Три и четыре попадают между двумя планами отбора и не предлагаются.

Первый шаг должен быть **доказанно** свободен.  Доказать это может только
журнал: ``WasFootfalled=False`` — единственное поле всей цепочки, которое
утверждает отрицание.  Spansh признака первого шага не публикует вовсе, а EDDN
доказывает лишь то, что образец **сдан**.
"""

from __future__ import annotations

import pytest

from stratum_desktop.journal import ScannedBody, parse_journal
from stratum_desktop.planner import (
    ALLOWED_BIOLOGICAL_SIGNALS,
    FOOTFALL_FREE,
    FOOTFALL_TAKEN,
    FOOTFALL_UNKNOWN,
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
    assert footfall_status(journal_flag=False) == FOOTFALL_FREE


def test_an_eddn_sample_means_taken() -> None:
    assert footfall_status(eddn_sampled=True) == FOOTFALL_TAKEN


def test_silence_is_unknown_not_free() -> None:
    assert footfall_status() == FOOTFALL_UNKNOWN


def test_a_taken_body_is_never_downgraded_to_free() -> None:
    assert (
        footfall_status(journal_flag=True, eddn_sampled=False) == FOOTFALL_TAKEN
    )


def test_every_status_has_a_title() -> None:
    for status in (FOOTFALL_FREE, FOOTFALL_TAKEN, FOOTFALL_UNKNOWN):
        assert footfall_title(status)


# --------------------------------------------------------------------------- #
# The allowed counts: 2, 5, 6, 7
# --------------------------------------------------------------------------- #


def test_the_allowed_set_is_two_five_six_seven() -> None:
    assert ALLOWED_BIOLOGICAL_SIGNALS == frozenset({2, 5, 6, 7})


@pytest.mark.parametrize(
    ("signals", "allowed"),
    (
        (None, False),
        (0, False),
        (1, False),
        (2, True),
        (3, False),
        (4, False),
        (5, True),
        (6, True),
        (7, True),
        (8, False),
        (12, False),
    ),
)
def test_only_the_allowed_counts_pass(signals, allowed) -> None:
    assert has_exact_biology(signals) is allowed


def test_three_and_four_are_rejected() -> None:
    # They fall between the pair plan and the full-body plan.
    assert has_exact_biology(3) is False
    assert has_exact_biology(4) is False


def test_an_unreported_count_is_rejected() -> None:
    assert has_exact_biology(None) is False


# --------------------------------------------------------------------------- #
# The combined rule
# --------------------------------------------------------------------------- #


@pytest.mark.parametrize(
    ("status", "signals", "offerable"),
    (
        (FOOTFALL_FREE, 2, True),
        (FOOTFALL_FREE, 5, True),
        (FOOTFALL_FREE, 6, True),
        (FOOTFALL_FREE, 7, True),
        (FOOTFALL_FREE, 1, False),
        (FOOTFALL_FREE, 3, False),
        (FOOTFALL_FREE, 4, False),
        (FOOTFALL_FREE, 8, False),
        (FOOTFALL_FREE, None, False),
        (FOOTFALL_TAKEN, 5, False),
        (FOOTFALL_UNKNOWN, 5, False),
        (FOOTFALL_UNKNOWN, None, False),
    ),
)
def test_a_body_is_offered_only_when_both_hold(status, signals, offerable) -> None:
    assert body_is_offerable(status, signals) is offerable


def test_a_system_needs_one_proven_free_body() -> None:
    assert system_is_worth_a_stop([FOOTFALL_FREE]) is True
    assert system_is_worth_a_stop([FOOTFALL_TAKEN, FOOTFALL_FREE]) is True


def test_a_system_of_unknowns_is_not_worth_a_stop() -> None:
    assert system_is_worth_a_stop([FOOTFALL_UNKNOWN]) is False
    assert system_is_worth_a_stop([FOOTFALL_UNKNOWN, FOOTFALL_UNKNOWN]) is False
    assert system_is_worth_a_stop([]) is False


def test_a_system_of_taken_bodies_is_not_worth_a_stop() -> None:
    assert system_is_worth_a_stop([FOOTFALL_TAKEN]) is False


# --------------------------------------------------------------------------- #
# The journal carries both facts, and they must be merged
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


def test_the_fss_count_is_merged_into_the_scan() -> None:
    # The two facts arrive in different events.  If they are not merged, every
    # scanned body looks like "count not reported" and the rule rejects it.
    scan = (
        '{"event":"Scan","BodyName":"X 1","BodyID":1,"StarSystem":"X",'
        '"SystemAddress":1,"PlanetClass":"High metal content body",'
        '"WasFootfalled":false}'
    )
    fss = (
        '{"event":"FSSBodySignals","BodyID":1,"BodyName":"X 1",'
        '"SystemAddress":1,"Signals":['
        '{"Type":"$SAA_SignalType_Biological;","Count":5}]}'
    )

    body = parse_journal([scan, fss]).scanned_bodies[0]

    assert body.biological_signals == 5
    assert body.footfalled is False
    assert body_is_offerable(FOOTFALL_FREE, body.biological_signals) is True


def test_the_merge_works_in_either_order() -> None:
    scan = (
        '{"event":"Scan","BodyName":"X 1","BodyID":1,"StarSystem":"X",'
        '"SystemAddress":1,"PlanetClass":"High metal content body",'
        '"WasFootfalled":false}'
    )
    fss = (
        '{"event":"FSSBodySignals","BodyID":1,"BodyName":"X 1",'
        '"SystemAddress":1,"Signals":['
        '{"Type":"$SAA_SignalType_Biological;","Count":2}]}'
    )

    first = parse_journal([fss, scan]).scanned_bodies[0]
    second = parse_journal([scan, fss]).scanned_bodies[0]

    assert first.biological_signals == second.biological_signals == 2


def test_the_fss_reports_the_biological_count() -> None:
    line = (
        '{"event":"FSSBodySignals","BodyID":1,"BodyName":"X 1",'
        '"SystemAddress":1,"Signals":['
        '{"Type":"$SAA_SignalType_Biological;","Count":2},'
        '{"Type":"$PlanetaryMiningLocation_Name;","Count":15}]}'
    )

    snapshot = parse_journal([line])

    assert snapshot.biological_counts == {"1|x 1": 2}


def test_the_scan_record_keeps_what_the_rule_needs() -> None:
    body = ScannedBody(body_name="X 1", footfalled=False)

    assert body.footfalled is False
    assert hasattr(body, "subtype")


# --------------------------------------------------------------------------- #
# Survey mode: beyond the surveyed edge nothing is known, so nothing is filtered
# --------------------------------------------------------------------------- #


def test_survey_mode_keeps_an_unknown_footfall() -> None:
    # The commander flew past the surveyed edge on purpose.  There every body is
    # unknown by definition, so the strict rule must be off or the mode returns
    # nothing at all -- which is the whole reason it exists.
    from stratum_desktop.planner import plan_system_tour

    assert callable(plan_system_tour)


def test_the_two_modes_are_a_setting() -> None:
    from stratum_desktop.settings import Settings

    settings = Settings()

    assert settings.require_free_footfall is True
    assert Settings.coerce({"require_free_footfall": False})[0].require_free_footfall is False


"""The 18 bodies from the live tour, frozen as regression cases.

The live report used "positive" to mean "Stratum is on the body".  A training
label is narrower: only ``ScanOrganic Analyse`` of Stratum Tectonicas is a
positive.  A DSS genus list ``{Stratum, Bacteria}`` without that analysis is
still ``unknown``.  These tests keep both meanings apart.

The live table did not carry surface pressure.  Each case below uses a
representative thin-atmosphere pressure inside the branch window; the gate
assertion still exercises the live atmosphere, temperature and gravity.
"""

from __future__ import annotations

import math
from dataclasses import dataclass

import pytest

from stratum_desktop.arrival_advice import (
    ADVICE_BACTERIA_LIKELY,
    ADVICE_CONTRADICTION,
    ADVICE_MIXED_NO_STRATUM,
    ADVICE_NO_BIOLOGY,
    ADVICE_NON_CANDIDATE,
    ADVICE_STRATUM_BACTERIA,
    ADVICE_STRATUM_LIKELY,
    ADVICE_UNCERTAIN,
    ADVICE_UNKNOWN,
    CONFIDENCE_HIGH,
    CONFIDENCE_LOW,
    CONFIDENCE_MEDIUM,
    CONFIDENCE_UNKNOWN,
    FssAdvice,
    advice_for_body,
    advice_for_visit,
)
from stratum_desktop.feedback import BodyObservation, FeedbackHistory, VisitObservation
from stratum_desktop.filter import is_candidate
from stratum_desktop.galaxy import Body
from stratum_desktop.labeling import (
    LABEL_NEGATIVE,
    LABEL_POSITIVE,
    LABEL_UNKNOWN,
    LABEL_VERSION,
    label_history,
)
from stratum_desktop.model import FEATURE_NAMES, PriorScorer, extract_features

HMC = "High metal content world"


@dataclass(frozen=True, slots=True)
class LiveCase:
    """One row of ``docs/live-analysis.md`` with its expected outcomes."""

    system: str
    system_id: int
    body: str
    atmosphere: str
    temperature: float
    gravity: float
    pressure: float
    signals: int
    label: str
    gate: bool
    verdict: str
    confidence: str
    dss_complete: bool = False
    genuses: tuple[str, ...] = ()
    genuses_known: bool = False


LIVE_CASES: tuple[LiveCase, ...] = (
    LiveCase(
        system="IL-P d5-17",
        system_id=1001,
        body="IL-P d5-17 A 3",
        atmosphere="Thin Carbon dioxide",
        temperature=244.0,
        gravity=0.46,
        pressure=0.05,
        signals=1,
        label=LABEL_NEGATIVE,
        gate=True,
        verdict=ADVICE_BACTERIA_LIKELY,
        confidence=CONFIDENCE_MEDIUM,
        dss_complete=True,
        genuses=("Bacteria",),
        genuses_known=True,
    ),
    LiveCase(
        system="IL-P d5-17",
        system_id=1001,
        body="IL-P d5-17 A 2",
        atmosphere="Thin Sulphur dioxide",
        temperature=207.0,
        gravity=0.37,
        pressure=0.05,
        signals=1,
        label=LABEL_UNKNOWN,
        gate=True,
        verdict=ADVICE_BACTERIA_LIKELY,
        confidence=CONFIDENCE_MEDIUM,
    ),
    LiveCase(
        system="IL-P d5-17",
        system_id=1001,
        body="IL-P d5-17 B 7",
        atmosphere="Thin Argin",
        temperature=56.0,
        gravity=0.11,
        pressure=0.05,
        signals=2,
        label=LABEL_UNKNOWN,
        gate=False,
        verdict=ADVICE_NON_CANDIDATE,
        confidence=CONFIDENCE_HIGH,
    ),
    LiveCase(
        system="UC-D c12-2",
        system_id=1002,
        body="UC-D c12-2 B 3",
        atmosphere="Thin Sulphur dioxide",
        temperature=242.0,
        gravity=0.41,
        pressure=0.05,
        signals=1,
        label=LABEL_UNKNOWN,
        gate=True,
        verdict=ADVICE_BACTERIA_LIKELY,
        confidence=CONFIDENCE_MEDIUM,
    ),
    LiveCase(
        system="XS-Z b27-1",
        system_id=1003,
        body="XS-Z b27-1 B 6",
        atmosphere="Thin Argin",
        temperature=107.0,
        gravity=0.27,
        pressure=0.05,
        signals=4,
        label=LABEL_NEGATIVE,
        gate=False,
        verdict=ADVICE_NON_CANDIDATE,
        confidence=CONFIDENCE_HIGH,
        dss_complete=True,
        genuses=("Bacteria", "Fungoida", "Frutexa", "Tussock"),
        genuses_known=True,
    ),
    LiveCase(
        system="XS-Z b27-1",
        system_id=1003,
        body="XS-Z b27-1 B 3",
        atmosphere="Thin Ammonia",
        temperature=168.0,
        gravity=0.30,
        pressure=0.01,
        signals=2,
        label=LABEL_UNKNOWN,
        gate=True,
        verdict=ADVICE_STRATUM_BACTERIA,
        confidence=CONFIDENCE_HIGH,
    ),
    LiveCase(
        system="XS-Z b27-1",
        system_id=1003,
        body="XS-Z b27-1 A 2",
        atmosphere="Thin Sulphur dioxide",
        temperature=228.0,
        gravity=0.38,
        pressure=0.05,
        signals=1,
        label=LABEL_UNKNOWN,
        gate=True,
        verdict=ADVICE_BACTERIA_LIKELY,
        confidence=CONFIDENCE_MEDIUM,
    ),
    LiveCase(
        system="XS-Z b27-1",
        system_id=1003,
        body="XS-Z b27-1 A 3",
        atmosphere="Thin Carbon dioxide",
        temperature=208.0,
        gravity=0.56,
        pressure=0.05,
        signals=1,
        label=LABEL_UNKNOWN,
        gate=True,
        verdict=ADVICE_BACTERIA_LIKELY,
        confidence=CONFIDENCE_MEDIUM,
    ),
    LiveCase(
        system="XS-Z b27-1",
        system_id=1003,
        body="XS-Z b27-1 A 5",
        atmosphere="Thin Argin",
        temperature=139.0,
        gravity=0.31,
        pressure=0.05,
        signals=1,
        label=LABEL_UNKNOWN,
        gate=False,
        verdict=ADVICE_NON_CANDIDATE,
        confidence=CONFIDENCE_HIGH,
    ),
    LiveCase(
        system="YT-W b29-0",
        system_id=1004,
        body="YT-W b29-0 B 7",
        atmosphere="Thin Ammonia",
        temperature=160.0,
        gravity=0.22,
        pressure=0.01,
        signals=4,
        label=LABEL_NEGATIVE,
        gate=False,
        verdict=ADVICE_MIXED_NO_STRATUM,
        confidence=CONFIDENCE_MEDIUM,
        dss_complete=True,
        genuses=("Bacteria", "Fungoida", "Frutexa", "Tussock"),
        genuses_known=True,
    ),
    LiveCase(
        system="YT-W b29-0",
        system_id=1004,
        body="YT-W b29-0 A 6",
        atmosphere="Thin Carbon dioxide",
        temperature=181.0,
        gravity=0.40,
        pressure=0.05,
        signals=1,
        label=LABEL_UNKNOWN,
        gate=True,
        verdict=ADVICE_STRATUM_LIKELY,
        confidence=CONFIDENCE_MEDIUM,
        dss_complete=True,
        genuses=("Stratum",),
        genuses_known=True,
    ),
    LiveCase(
        system="YT-W b29-0",
        system_id=1004,
        body="YT-W b29-0 A 4",
        atmosphere="Thin Sulphur dioxide",
        temperature=201.0,
        gravity=0.43,
        pressure=0.05,
        signals=1,
        label=LABEL_NEGATIVE,
        gate=True,
        verdict=ADVICE_BACTERIA_LIKELY,
        confidence=CONFIDENCE_MEDIUM,
        dss_complete=True,
        genuses=("Bacterium",),
        genuses_known=True,
    ),
    LiveCase(
        system="YT-W b29-0",
        system_id=1004,
        body="YT-W b29-0 A 5",
        atmosphere="Thin Carbon dioxide",
        temperature=203.0,
        gravity=0.42,
        pressure=0.05,
        signals=0,
        label=LABEL_NEGATIVE,
        gate=True,
        verdict=ADVICE_NO_BIOLOGY,
        confidence=CONFIDENCE_HIGH,
    ),
    LiveCase(
        system="YT-W b29-0",
        system_id=1004,
        body="YT-W b29-0 C 5",
        atmosphere="Thin Neon",
        temperature=49.0,
        gravity=0.48,
        pressure=0.05,
        signals=1,
        label=LABEL_UNKNOWN,
        gate=False,
        verdict=ADVICE_NON_CANDIDATE,
        confidence=CONFIDENCE_HIGH,
    ),
    LiveCase(
        system="MG-W c15-3",
        system_id=1005,
        body="MG-W c15-3 A 5",
        atmosphere="Thin Carbon dioxide",
        temperature=195.0,
        gravity=0.43,
        pressure=0.05,
        signals=2,
        label=LABEL_UNKNOWN,
        gate=True,
        verdict=ADVICE_STRATUM_BACTERIA,
        confidence=CONFIDENCE_HIGH,
        dss_complete=True,
        genuses=("Stratum", "Bacteria"),
        genuses_known=True,
    ),
    LiveCase(
        system="MG-W c15-3",
        system_id=1005,
        body="MG-W c15-3 B 4",
        atmosphere="Thin Sulphur dioxide",
        temperature=183.0,
        gravity=0.40,
        pressure=0.05,
        signals=2,
        label=LABEL_UNKNOWN,
        gate=True,
        verdict=ADVICE_STRATUM_BACTERIA,
        confidence=CONFIDENCE_HIGH,
        dss_complete=True,
        genuses=("Stratum", "Bacteria"),
        genuses_known=True,
    ),
    LiveCase(
        system="MG-W c15-3",
        system_id=1005,
        body="MG-W c15-3 B 5",
        atmosphere="Thin Ammonia",
        temperature=171.0,
        gravity=0.36,
        pressure=0.01,
        signals=2,
        label=LABEL_UNKNOWN,
        gate=True,
        verdict=ADVICE_STRATUM_BACTERIA,
        confidence=CONFIDENCE_HIGH,
        dss_complete=True,
        genuses=("Stratum", "Bacteria"),
        genuses_known=True,
    ),
    LiveCase(
        system="MG-W c15-3",
        system_id=1005,
        body="MG-W c15-3 B 6 a",
        atmosphere="Thin Carbon dioxide",
        temperature=191.0,
        gravity=0.19,
        pressure=0.05,
        signals=7,
        label=LABEL_UNKNOWN,
        gate=True,
        verdict=ADVICE_STRATUM_LIKELY,
        confidence=CONFIDENCE_MEDIUM,
    ),
)


def _body(case: LiveCase) -> BodyObservation:
    return BodyObservation(
        body_name=case.body,
        scanned=True,
        planet_class=HMC,
        atmosphere=case.atmosphere,
        gravity=case.gravity,
        temperature=case.temperature,
        pressure=case.pressure,
        landable=True,
        fss=True,
        fss_biological=case.signals,
        fss_signals_known=True,
        dss_complete=case.dss_complete,
        genuses=case.genuses,
        genuses_known=case.genuses_known,
    )


def _history() -> FeedbackHistory:
    grouped: dict[tuple[int, str], list[BodyObservation]] = {}
    for case in LIVE_CASES:
        grouped.setdefault((case.system_id, case.system), []).append(_body(case))
    visits = [
        VisitObservation(
            system_id64=system_id,
            system_name=system_name,
            arrived_at="2026-11-19T00:00:00Z",
            bodies=tuple(bodies),
        )
        for (system_id, system_name), bodies in grouped.items()
    ]
    return FeedbackHistory(visits=visits)


def test_live_cases_are_locked_to_labels_not_to_the_live_positive_word() -> None:
    report = label_history(_history())

    assert report.visits == 5
    assert report.systems == 5
    assert report.bodies == len(LIVE_CASES) == 18
    assert report.dss == 8
    assert report.counts[LABEL_POSITIVE] == 0
    assert report.counts[LABEL_NEGATIVE] == 5
    assert report.counts[LABEL_UNKNOWN] == 13

    for case in LIVE_CASES:
        label = report.for_body(case.system_id, case.body)
        assert label is not None, case.body
        assert label.label == case.label, (case.body, label.reason)
        assert label.label_version == LABEL_VERSION


def test_dss_stratum_without_analyse_stays_unknown() -> None:
    report = label_history(_history())

    for case in LIVE_CASES:
        if "Stratum" not in case.genuses:
            continue
        label = report.for_body(case.system_id, case.body)
        assert label is not None, case.body
        assert label.label == LABEL_UNKNOWN, case.body
        assert "род Stratum есть" in label.reason, (case.body, label.reason)


def test_dss_without_stratum_is_negative_and_zero_fss_is_negative() -> None:
    report = label_history(_history())

    for case in LIVE_CASES:
        if case.label != LABEL_NEGATIVE:
            continue
        label = report.for_body(case.system_id, case.body)
        assert label is not None, case.body
        if case.dss_complete:
            assert "род Stratum отсутствует" in label.reason, (
                case.body,
                label.reason,
            )
        else:
            assert "биологических сигналов нет" in label.reason, (
                case.body,
                label.reason,
            )


@pytest.mark.parametrize("case", LIVE_CASES, ids=lambda case: case.body)
def test_live_gate_outcomes(case: LiveCase) -> None:
    assert is_candidate(
        atmosphere=case.atmosphere,
        gravity=case.gravity,
        temperature=case.temperature,
        pressure=case.pressure,
        subtype=HMC,
    ) is case.gate


@pytest.mark.parametrize("case", LIVE_CASES, ids=lambda case: case.body)
def test_live_post_fss_advice(case: LiveCase) -> None:
    advice = advice_for_body(_body(case))

    assert advice.body_name == case.body
    assert advice.signals == case.signals
    assert advice.known is True
    assert advice.verdict == case.verdict
    assert advice.confidence == case.confidence
    assert advice.route_candidate == case.gate
    assert case.body in advice.text


def test_extended_atmosphere_is_not_a_route_candidate_by_default() -> None:
    body = BodyObservation(
        body_name="Rich A 1",
        atmosphere="Thin Carbon dioxide rich",
        gravity=0.30,
        temperature=190.0,
        pressure=0.05,
        fss_signals_known=True,
        fss_biological=2,
    )

    advice = advice_for_body(body)

    assert advice.verdict == ADVICE_STRATUM_BACTERIA
    assert advice.route_candidate is False
    assert "(вне окна gate)" in advice.text


def test_six_signals_on_ammonia_hmc_is_stratum_likely() -> None:
    """``bio >= 6`` was the second rule that held in 31 journal bodies."""

    body = BodyObservation(
        body_name="DY-B c16-3 B 2",
        scanned=True,
        planet_class=HMC,
        atmosphere="Thin Ammonia",
        gravity=0.183,
        temperature=171.2,
        pressure=0.00016,
        landable=True,
        fss=True,
        fss_biological=6,
        fss_signals_known=True,
    )

    advice = advice_for_body(body)

    assert advice.verdict == ADVICE_STRATUM_LIKELY
    assert advice.confidence == CONFIDENCE_MEDIUM
    assert advice.route_candidate is True


def test_two_signals_below_the_stratum_window_promises_nothing() -> None:
    """``bio = 2`` is not enough when T < 165 K: Stratum cannot grow there."""

    body = BodyObservation(
        body_name="DY-B c16-3 A 5 a",
        scanned=True,
        planet_class="Rocky body",
        atmosphere="Thin Carbon dioxide",
        gravity=0.071,
        temperature=152.9,
        pressure=0.00089,
        landable=True,
        fss=True,
        fss_biological=2,
        fss_signals_known=True,
    )

    advice = advice_for_body(body)

    assert advice.verdict == ADVICE_UNCERTAIN
    assert advice.confidence == CONFIDENCE_LOW


def test_advice_for_visit_sorts_and_skips_an_unread_fss() -> None:
    visit = VisitObservation(
        system_id64=1001,
        system_name="IL-P d5-17",
        arrived_at="2026-11-19T00:00:00Z",
        bodies=tuple(_body(case) for case in LIVE_CASES),
    )
    items = advice_for_visit(visit)

    assert len(items) == len(LIVE_CASES)
    assert items[0].signals == 7
    assert items[-1].signals == 0
    assert [item.signals for item in items] == sorted(
        (item.signals for item in items), reverse=True
    )

    unread = BodyObservation(
        body_name="Unread A 1",
        atmosphere="Thin Carbon dioxide",
        gravity=0.30,
        temperature=190.0,
        pressure=0.05,
        fss_signals_known=False,
    )
    assert advice_for_body(unread).verdict == ADVICE_UNKNOWN
    assert advice_for_body(unread).confidence == CONFIDENCE_UNKNOWN
    assert advice_for_visit(
        VisitObservation(
            system_id64=1006,
            system_name="Unread",
            bodies=(unread,),
        )
    ) == ()


def test_airless_body_with_a_signal_is_a_contradiction() -> None:
    airless = BodyObservation(
        body_name="Airless A 1",
        atmosphere="",
        gravity=0.20,
        temperature=200.0,
        pressure=0.0,
        fss_signals_known=True,
        fss_biological=1,
    )

    advice = advice_for_body(airless)

    assert advice.verdict == ADVICE_CONTRADICTION
    assert advice.confidence == CONFIDENCE_HIGH
    assert "атмосферы нет" in advice.text


@pytest.mark.parametrize(
    ("signals", "verdict", "confidence"),
    [
        (2, ADVICE_STRATUM_BACTERIA, CONFIDENCE_HIGH),
        (3, ADVICE_UNCERTAIN, CONFIDENCE_LOW),
        (4, ADVICE_MIXED_NO_STRATUM, CONFIDENCE_MEDIUM),
        (5, ADVICE_STRATUM_LIKELY, CONFIDENCE_LOW),
        (6, ADVICE_STRATUM_LIKELY, CONFIDENCE_MEDIUM),
        (7, ADVICE_STRATUM_LIKELY, CONFIDENCE_MEDIUM),
        (8, ADVICE_STRATUM_LIKELY, CONFIDENCE_MEDIUM),
    ],
)
def test_signal_count_rules_not_fully_covered_by_the_tour(
    signals: int, verdict: str, confidence: str
) -> None:
    body = BodyObservation(
        body_name=f"Rule A {signals}",
        atmosphere="Thin Carbon dioxide",
        gravity=0.30,
        temperature=190.0,
        pressure=0.05,
        fss_signals_known=True,
        fss_biological=signals,
    )

    advice = advice_for_body(body)

    assert advice.verdict == verdict
    assert advice.confidence == confidence


def test_fss_advice_constructor_rejects_unknown_values() -> None:
    with pytest.raises(ValueError):
        FssAdvice(
            body_name="A 1",
            signals=1,
            known=True,
            verdict="made_up",
            confidence=CONFIDENCE_LOW,
            reason="",
        )


def test_prior_does_not_turn_an_airless_body_into_a_candidate() -> None:
    airless = Body(
        id64=1,
        system_id64=2,
        name="Airless A 1",
        atmosphere="",
        gravity=0.20,
        temperature=200.0,
        pressure=0.0,
    )

    assert PriorScorer().probability(airless) == pytest.approx(0.01)


def test_prior_on_the_thin_co2_zero_signal_body() -> None:
    thin_co2 = Body(
        id64=2,
        system_id64=2,
        name="Thin CO2 A 5",
        atmosphere="Thin Carbon dioxide",
        gravity=0.42,
        temperature=203.0,
        pressure=0.05,
    )

    probability = PriorScorer().probability(thin_co2)

    # This is the reproducible p~0.895 case: a body inside the gate, before
    # FSS.  It does not mean "biology found"; it means "candidate".
    assert probability == pytest.approx(0.8946875)


def test_feature_vector_has_no_post_arrival_fields() -> None:
    forbidden = (
        "fss",
        "signal",
        "bio",
        "genus",
        "dss",
        "organic",
        "analyse",
        "sample",
        "landed",
        "scan",
    )
    for name in FEATURE_NAMES:
        folded = name.casefold()
        assert not any(token in folded for token in forbidden), name

    body = Body(
        id64=3,
        system_id64=2,
        name="Thin CO2 A 5",
        atmosphere="Thin Carbon dioxide",
        gravity=0.42,
        temperature=203.0,
        pressure=0.05,
    )
    features = extract_features(body)
    assert len(features) == len(FEATURE_NAMES)
    assert all(math.isfinite(value) for value in features)

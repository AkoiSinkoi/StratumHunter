"""The journal writes atmospheres differently from the rule pack.

Game journals spell them ``thin sulfur dioxide atmosphere``: lowercase, the
American ``sulfur``, and a trailing `` atmosphere``.  The rule pack and Spansh
write ``Thin Sulphur dioxide``.  Before this was handled, a journal-sourced body
carried no branch flag at all: ``atm_other`` became 1.0 where ``atm_ammonia``
belonged, the prior returned 0.01 instead of 0.89, and FSS advice answered
"атмосфера вне ветки" for a confirmed Stratum candidate.
"""

from __future__ import annotations

import pytest

from stratum_desktop.arrival_advice import advice_for_body
from stratum_desktop.feedback import BodyObservation
from stratum_desktop.filter import (
    ATMOSPHERE_RULES,
    is_candidate,
    is_candidate_atmosphere,
    normalise_atmosphere,
    rule_for,
)
from stratum_desktop.galaxy import Body
from stratum_desktop.model import FEATURE_NAMES, extract_features


def _body(atmosphere: str) -> Body:
    return Body(
        id64=1,
        system_id64=1,
        name="Drojeae SP-O b39-2 C 5",
        atmosphere=atmosphere,
        gravity=0.30,
        temperature=173.9,
        pressure=0.0041,
        subtype="High metal content world",
    )


@pytest.mark.parametrize(
    ("raw", "expected"),
    (
        ("thin ammonia atmosphere", "Thin Ammonia"),
        ("thin carbon dioxide atmosphere", "Thin Carbon dioxide"),
        ("thin sulfur dioxide atmosphere", "Thin Sulphur dioxide"),
        ("thin sulphur dioxide atmosphere", "Thin Sulphur dioxide"),
        ("Thin Sulfur dioxide", "Thin Sulphur dioxide"),
        ("thin carbon dioxide rich atmosphere", "Thin Carbon dioxide rich"),
        ("Thin Carbon dioxide-rich", "Thin Carbon dioxide rich"),
        ("Thin Ammonia", "Thin Ammonia"),
    ),
)
def test_every_spelling_reaches_its_branch(raw: str, expected: str) -> None:
    assert normalise_atmosphere(raw) == expected


@pytest.mark.parametrize("raw", ("methane atmosphere", "thin nitrogen atmosphere", ""))
def test_non_branches_stay_outside_the_gate(raw: str) -> None:
    assert is_candidate_atmosphere(raw, include_extended=True) is False


def test_the_journal_spelling_yields_the_same_prior_as_the_pack() -> None:
    # Measured before the fix: 0.01 against 0.8938 for the same body.
    from stratum_desktop.model import PriorScorer

    scorer = PriorScorer()
    journal = scorer.probability(_body("thin ammonia atmosphere"))
    pack = scorer.probability(_body("Thin Ammonia"))

    assert journal == pytest.approx(pack)
    assert journal > 0.5


def test_the_journal_spelling_sets_the_branch_flag() -> None:
    features = dict(
        zip(FEATURE_NAMES, extract_features(_body("thin ammonia atmosphere")))
    )

    assert features["atm_ammonia"] == 1.0
    assert features["atm_other"] == 0.0


def test_journal_spelling_now_passes_the_gate() -> None:
    body = _body("thin sulfur dioxide atmosphere")

    assert is_candidate(
        atmosphere=body.atmosphere,
        gravity=body.gravity,
        temperature=190.0,
        pressure=body.pressure,
        subtype=body.subtype,
        include_extended=True,
    )


def test_fss_advice_no_longer_calls_a_candidate_non_candidate() -> None:
    # Before the fix this body was told "атмосфера вне ветки Stratum".
    observation = BodyObservation(
        body_name="Drojeae SP-O b39-2 C 5",
        atmosphere="thin ammonia atmosphere",
        gravity=0.30,
        temperature=173.9,
        pressure=0.0041,
        planet_class="High metal content world",
        fss_biological=2,
        fss_signals_known=True,
    )

    advice = advice_for_body(observation)

    assert advice.route_candidate is True
    assert advice.verdict != "non_candidate"


def test_the_rule_table_still_uses_sulphur() -> None:
    # The canonical spelling is what plans and models store; the normaliser is
    # the only place that accepts the American form.
    assert "Thin Sulphur dioxide" in ATMOSPHERE_RULES
    assert "Thin Sulfur dioxide" not in ATMOSPHERE_RULES
    assert rule_for("thin sulfur dioxide atmosphere") is ATMOSPHERE_RULES[
        "Thin Sulphur dioxide"
    ]

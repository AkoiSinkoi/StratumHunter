"""A plan frozen by another feature version must not lose its row.

``build_feedback_dataset`` used to skip every label whose plan carried a
different ``FEATURES_VERSION``.  That is the right instinct -- stale vectors must
not be mixed -- but the wrong remedy once the observation still holds the raw
numbers: the row was recoverable and was thrown away instead.  Measured on live
data, bumping the version cost 84 rows of 206 before this was fixed.
"""

from __future__ import annotations

from dataclasses import replace

import pytest

import stratum_desktop.publication as publication
from stratum_desktop.feedback import (
    BodyObservation,
    FeedbackHistory,
    OrganicEvidence,
    PlanCandidate,
    PlanSnapshot,
    VisitObservation,
)
from stratum_desktop.galaxy import Body
from stratum_desktop.journal import STRATUM_GENUS, STRATUM_TECTONICAS_SPECIES
from stratum_desktop.model import FEATURE_NAMES, extract_features


def _body(index: int) -> Body:
    return Body(
        id64=1000 + index,
        system_id64=424242,
        name=f"A {index + 1}",
        atmosphere="Thin Ammonia",
        gravity=0.30,
        temperature=173.9,
        pressure=0.0041,
        radius=2000.0,
        earth_masses=0.02,
    )


def _history(plan_version: int) -> FeedbackHistory:
    bodies = [_body(index) for index in range(3)]
    candidates = tuple(
        PlanCandidate(
            body_name=body.name,
            p=0.7,
            rank=index + 1,
            features=extract_features(body),
        )
        for index, body in enumerate(bodies)
    )
    plan = PlanSnapshot(
        system_id64=424242,
        system_name="Drojeae SP-O b39-2",
        created_at="2026-11-28T15:00:00Z",
        candidates=candidates,
        features_version=plan_version,
    )
    observations = tuple(
        BodyObservation(
            body_name=body.name,
            atmosphere=body.atmosphere,
            gravity=body.gravity,
            temperature=body.temperature,
            pressure=body.pressure,
            planet_class="High metal content world",
            organic=(
                OrganicEvidence(
                    genus=STRATUM_GENUS,
                    species=STRATUM_TECTONICAS_SPECIES,
                    scan_type="Analyse",
                ),
            )
            if index == 0
            else (),
            dss_complete=index != 0,
            genuses=() if index == 0 else ("Bacterium",),
            genuses_known=index != 0,
        )
        for index, body in enumerate(bodies)
    )
    visit = VisitObservation(
        system_id64=424242,
        system_name=plan.system_name,
        arrived_at="2026-11-28T15:10:00Z",
        plan_id=plan.plan_id,
        candidates=len(candidates),
        bodies=observations,
    )
    return FeedbackHistory(plans=[plan], visits=[visit])


def test_a_current_plan_uses_its_frozen_vector() -> None:
    dataset = publication.build_feedback_dataset(_history(publication.FEATURES_VERSION))

    assert dataset.used == 3
    assert dataset.rebuilt_from_journal == 0
    assert dataset.from_journal == 0


def test_a_stale_plan_is_rebuilt_instead_of_dropped(monkeypatch: pytest.MonkeyPatch) -> None:
    history = _history(publication.FEATURES_VERSION - 1)
    monkeypatch.setattr(publication, "FEATURES_VERSION", publication.FEATURES_VERSION)

    dataset = publication.build_feedback_dataset(history)

    # Every row survives, and the rebuild is reported, not silent.
    assert dataset.used == 3
    assert dataset.rebuilt_from_journal == 3
    assert dataset.skipped_legacy_features == 0


def test_a_rebuilt_row_keeps_its_label_and_its_numbers() -> None:
    history = _history(publication.FEATURES_VERSION - 1)
    dataset = publication.build_feedback_dataset(history)

    assert dataset.positives == 1
    assert dataset.negatives == 2
    atmosphere = FEATURE_NAMES.index("atm_ammonia")
    assert all(row.features[atmosphere] == 1.0 for row in dataset.rows)


def test_an_unrebuildable_row_is_still_counted_as_legacy() -> None:
    history = _history(publication.FEATURES_VERSION - 1)
    # Strip the numbers the rebuild needs: the row can no longer be rescued.
    stripped = [
        replace(
            visit,
            bodies=tuple(
                replace(body, gravity=None, temperature=None, pressure=None)
                for body in visit.bodies
            ),
        )
        for visit in history.visits
    ]
    history = FeedbackHistory(plans=history.plans, visits=stripped)

    dataset = publication.build_feedback_dataset(history)

    assert dataset.used == 0
    assert dataset.skipped_legacy_features == 3
    assert dataset.rebuilt_from_journal == 0


def test_the_composition_lines_mention_the_rebuild() -> None:
    dataset = publication.build_feedback_dataset(
        _history(publication.FEATURES_VERSION - 1)
    )

    assert any("Пересчитано" in line for line in dataset.composition_lines())

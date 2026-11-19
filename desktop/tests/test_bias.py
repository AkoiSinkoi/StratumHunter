"""L-5: describe selection bias and gate optional IPS training weights."""

from __future__ import annotations

from dataclasses import replace

from stratum_desktop.bias import (
    MIN_USEFUL_LABELS,
    PropensityBucket,
    PropensityReport,
    build_propensity_report,
)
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
from stratum_desktop.model import PriorScorer, extract_features


def body(system_id: int, index: int, *, positive: bool) -> Body:
    return Body(
        id64=system_id * 100 + index,
        system_id64=system_id,
        name=f"A {index}",
        atmosphere="Thin Carbon dioxide",
        gravity=0.56 if positive else 0.20,
        temperature=232.0 if positive else 180.0,
        pressure=0.09 if positive else 0.03,
        radius=2000.0,
        earth_masses=0.02,
    )


def observation(item: Body, *, positive: bool) -> BodyObservation:
    if positive:
        return BodyObservation(
            body_name=item.name,
            organic=(
                OrganicEvidence(
                    genus=STRATUM_GENUS,
                    species=STRATUM_TECTONICAS_SPECIES,
                    scan_type="Analyse",
                ),
            ),
        )
    return BodyObservation(
        body_name=item.name,
        dss_complete=True,
        genuses=("Bacterium",),
        genuses_known=True,
    )


def make_system(
    system_id: int,
    stamp: str,
    specs: list[tuple[int, bool | None]],
) -> tuple[PlanSnapshot, VisitObservation]:
    candidates: list[PlanCandidate] = []
    bodies: list[BodyObservation] = []
    for index, (rank, positive) in enumerate(specs, start=1):
        item = body(system_id, index, positive=bool(positive))
        candidates.append(
            PlanCandidate(
                body_name=item.name,
                p=0.8 if positive else 0.2,
                rank=rank,
                features=extract_features(item),
            )
        )
        if positive is not None:
            bodies.append(observation(item, positive=positive))
    plan = PlanSnapshot(
        system_id64=system_id,
        system_name=f"Test {system_id}",
        created_at=stamp,
        candidates=tuple(candidates),
    )
    visit = VisitObservation(
        system_id64=system_id,
        system_name=plan.system_name,
        arrived_at=stamp,
        plan_id=plan.plan_id,
        candidates=len(candidates),
        bodies=tuple(bodies),
    )
    return plan, visit


def history() -> FeedbackHistory:
    first, first_visit = make_system(
        101,
        "2026-01-01T00:00:00Z",
        [(1, True), (2, False)],
    )
    second, second_visit = make_system(
        102,
        "2026-02-01T00:00:00Z",
        [(1, None)],
    )
    return FeedbackHistory(
        plans=[first, second], visits=[first_visit, second_visit]
    )


def test_the_report_counts_offers_and_decided_labels() -> None:
    report = build_propensity_report(history())

    assert report.plans == 2
    assert report.systems == 2
    assert report.offered == 3
    assert report.labelled == 2
    assert report.positives == 1
    assert report.negatives == 1
    assert report.raw_positive_rate == 0.5
    assert "тел предложено: 3" in report.text()
    assert "размечено: 2" in report.text()
    assert "IPS-оценка" in report.text()
    assert "веса обучения" in report.text()
    assert "не включаются" in report.text()
    assert not report.weights_ready


def test_weights_need_twenty_labels_both_classes_and_an_effective_sample() -> None:
    bucket = PropensityBucket(
        title="#1", offered=100, labelled=MIN_USEFUL_LABELS,
        positives=10, mean_p=0.5,
    )
    ready = PropensityReport(
        offered=100,
        labelled=MIN_USEFUL_LABELS,
        positives=10,
        negatives=10,
        buckets=(bucket,),
        effective_sample=float(MIN_USEFUL_LABELS),
    )

    assert ready.weights_ready
    assert ready.weight_for_rank(1) > 0
    assert ready.weight_for_rank(99) > 0

    thin = replace(ready, labelled=MIN_USEFUL_LABELS - 1)
    assert not thin.weights_ready
    assert f"≥{MIN_USEFUL_LABELS}" in thin.weighting_blocker

    concentrated = replace(ready, effective_sample=1.0)
    assert not concentrated.weights_ready
    assert "эффективная" in concentrated.weighting_blocker

    one_class = replace(ready, negatives=0)
    assert not one_class.weights_ready
    assert "обе метки" in one_class.weighting_blocker


def test_the_top_bucket_shows_the_selection_rate() -> None:
    report = build_propensity_report(history())

    top = report.buckets[0]
    assert top.title == "#1"
    assert top.offered == 2
    assert top.labelled == 1
    assert top.selection_rate == 0.5
    assert 0.3 < top.propensity < 0.6
    assert 1.5 < top.ips_weight < 3.5


def test_an_empty_history_says_so_instead_of_inventing_weights() -> None:
    report = build_propensity_report(FeedbackHistory())

    assert report.offered == 0
    assert report.labelled == 0
    assert report.ips_positive_rate is None
    assert "снимков плана нет" in report.text()


def test_the_prior_scorer_still_has_features_for_a_snapshot() -> None:
    # A guard against a test fixture that silently drops the feature vector:
    # the report must be able to read the same snapshots the planner writes.
    plan, _visit = make_system(103, "2026-03-01T00:00:00Z", [(1, None)])
    assert plan.candidates[0].features == extract_features(
        body(103, 1, positive=False)
    )
    assert PriorScorer().probability(body(103, 1, positive=False)) >= 0.0

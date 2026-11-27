from __future__ import annotations

from dataclasses import replace

from stratum_desktop.feedback import (
    BodyObservation,
    FeedbackHistory,
    OrganicEvidence,
    PlanCandidate,
    PlanSnapshot,
    VisitObservation,
)
from stratum_desktop.galaxy import Body, SystemRef
from stratum_desktop.journal import STRATUM_GENUS, STRATUM_TECTONICAS_SPECIES
from stratum_desktop.labeling import LABEL_VERSION
from stratum_desktop.model import FEATURE_NAMES, PriorScorer, extract_features
from stratum_desktop.planner import BodyScore, RoutePlan, SystemCandidates
from stratum_desktop.publication import (
    build_feedback_dataset,
    evaluate_publication,
    holdout_readiness,
    split_time_holdout,
)
from stratum_desktop.snapshots import snapshot_plans

SYSTEM_BASE = 100000


def _body(system_index: int, index: int, *, positive: bool) -> Body:
    if positive:
        gravity, temperature, pressure = 0.56, 232.0, 0.09
    else:
        gravity, temperature, pressure = 0.20, 180.0, 0.03
    system_id = SYSTEM_BASE + system_index
    return Body(
        id64=system_id * 100 + index,
        system_id64=system_id,
        name=f"A {index + 1}",
        atmosphere="Thin Carbon dioxide",
        gravity=gravity,
        temperature=temperature,
        pressure=pressure,
        radius=2000.0,
        earth_masses=0.02,
    )


def _observation(body: Body, *, positive: bool) -> BodyObservation:
    if positive:
        return BodyObservation(
            body_name=body.name,
            organic=(
                OrganicEvidence(
                    genus=STRATUM_GENUS,
                    species=STRATUM_TECTONICAS_SPECIES,
                    scan_type="Analyse",
                ),
            ),
        )
    return BodyObservation(
        body_name=body.name,
        dss_complete=True,
        genuses=("Bacterium",),
        genuses_known=True,
    )


def _system(
    index: int,
    timestamp: str,
    *,
    positives: int,
    negatives: int,
) -> tuple[PlanSnapshot, VisitObservation]:
    system_id = SYSTEM_BASE + index
    bodies: list[Body] = []
    candidates: list[PlanCandidate] = []
    observations: list[BodyObservation] = []
    for position in range(positives + negatives):
        positive = position < positives
        body = _body(index, position, positive=positive)
        bodies.append(body)
        candidates.append(
            PlanCandidate(
                body_name=body.name,
                p=0.8 if positive else 0.1,
                rank=position + 1,
                features=extract_features(body),
            )
        )
        observations.append(_observation(body, positive=positive))
    plan = PlanSnapshot(
        system_id64=system_id,
        system_name=f"Test {index}",
        created_at=timestamp,
        candidates=tuple(candidates),
    )
    visit = VisitObservation(
        system_id64=system_id,
        system_name=plan.system_name,
        arrived_at=timestamp,
        plan_id=plan.plan_id,
        candidates=len(candidates),
        bodies=tuple(observations),
    )
    return plan, visit


def _history() -> FeedbackHistory:
    # The three newest systems are tiny on purpose: the split has to move a
    # fourth system into the holdout to reach its row target.
    sizes = [
        (0, "2026-01-01T00:00:00Z", 16, 8),
        (1, "2026-02-01T00:00:00Z", 16, 8),
        (2, "2026-03-01T00:00:00Z", 16, 8),
        (3, "2026-04-01T00:00:00Z", 1, 0),
        (4, "2026-05-01T00:00:00Z", 0, 1),
        (5, "2026-06-01T00:00:00Z", 1, 0),
    ]
    plans: list[PlanSnapshot] = []
    visits: list[VisitObservation] = []
    for index, timestamp, positives, negatives in sizes:
        plan, visit = _system(
            index, timestamp, positives=positives, negatives=negatives
        )
        plans.append(plan)
        visits.append(visit)
    return FeedbackHistory(plans=plans, visits=visits)


def test_known_signal_beats_the_prior_on_a_time_holdout() -> None:
    dataset = build_feedback_dataset(_history())

    assert dataset.used == 75
    assert dataset.positives == 50
    assert dataset.negatives == 25
    assert dataset.systems == 6
    outcome = evaluate_publication(dataset.rows, PriorScorer())

    assert outcome.ok
    assert outcome.scorer is not None
    assert outcome.scorer.dataset_hash
    assert outcome.scorer.reason.startswith("published:")
    assert outcome.holdout is not None
    assert outcome.previous is not None
    assert outcome.holdout.brier is not None
    assert outcome.previous.brier is not None
    assert outcome.holdout.brier < outcome.previous.brier
    assert outcome.scorer.holdout is not None


def test_split_keeps_whole_systems_apart() -> None:
    dataset = build_feedback_dataset(_history())

    split = split_time_holdout(dataset.rows)

    assert split is not None
    train_groups = {row.group for row in split.train}
    test_groups = {row.group for row in split.test}
    assert train_groups.isdisjoint(test_groups)
    assert split.groups_test >= 3
    assert split.cutoff


def test_seed_rows_never_enter_the_time_holdout() -> None:
    dataset = build_feedback_dataset(_history())
    seeds = tuple(
        replace(
            dataset.rows[0],
            label=1,
            group=900000 + index,
            observed_at="",
        )
        for index in range(40)
    )

    split = split_time_holdout(dataset.rows + seeds)

    assert split is not None
    assert all(row.observed_at for row in split.test)
    seed_groups = {row.group for row in seeds}
    assert seed_groups.isdisjoint({row.group for row in split.test})
    assert seed_groups <= {row.group for row in split.train}


def test_tiny_or_undated_data_is_refused_with_a_reason() -> None:
    outcome = evaluate_publication([], PriorScorer())

    assert not outcome.ok
    assert "time holdout" in outcome.reason
    assert outcome.readiness is not None
    assert outcome.readiness.dated_rows == 0
    assert any("датированных" in item for item in outcome.readiness.missing)


def test_holdout_readiness_names_the_missing_live_system() -> None:
    plans: list[PlanSnapshot] = []
    visits: list[VisitObservation] = []
    for index, timestamp in enumerate(
        (
            "2026-01-01T00:00:00Z",
            "2026-02-01T00:00:00Z",
            "2026-03-01T00:00:00Z",
        )
    ):
        plan, visit = _system(index, timestamp, positives=4, negatives=4)
        plans.append(plan)
        visits.append(visit)
    dataset = build_feedback_dataset(FeedbackHistory(plans=plans, visits=visits))

    readiness = holdout_readiness(dataset.rows)

    assert not readiness.ready
    assert readiness.dated_rows == 24
    assert readiness.dated_systems == 3
    assert any("≥4" in item for item in readiness.missing)


def test_holdout_readiness_names_a_missing_class() -> None:
    plans: list[PlanSnapshot] = []
    visits: list[VisitObservation] = []
    for index, timestamp in enumerate(
        (
            "2026-01-01T00:00:00Z",
            "2026-02-01T00:00:00Z",
            "2026-03-01T00:00:00Z",
            "2026-04-01T00:00:00Z",
        )
    ):
        plan, visit = _system(index, timestamp, positives=4, negatives=0)
        plans.append(plan)
        visits.append(visit)
    dataset = build_feedback_dataset(FeedbackHistory(plans=plans, visits=visits))

    readiness = holdout_readiness(dataset.rows)

    assert not readiness.ready
    assert readiness.dated_negatives == 0
    assert any("нет negative" in item for item in readiness.missing)


def test_dataset_composition_lines_report_shape_and_skips() -> None:
    dataset = build_feedback_dataset(_history())

    lines = dataset.composition_lines()

    assert any("75" in line for line in lines)
    assert any("+50 / −25" in line for line in lines)
    assert any(f"версия меток: {LABEL_VERSION}" in line for line in lines)
    assert any("Пропущено:" in line for line in lines)
    assert lines[-1] == "Веса IPS: выключены."


def test_ips_weights_are_attached_only_when_the_bias_report_is_ready() -> None:
    plain = build_feedback_dataset(_history())
    weighted = build_feedback_dataset(_history(), weighting=True)

    assert plain.row_weights == ()
    assert weighted.row_weights
    assert len(weighted.row_weights) == weighted.used
    assert "включены" in weighted.weighting_note
    assert any(
        abs(weight - 1.0) > 1e-9 for weight in weighted.row_weights
    )
    assert "включены" in weighted.composition_lines()[-1]


def test_ips_weights_stay_off_below_twenty_labels() -> None:
    plans: list[PlanSnapshot] = []
    visits: list[VisitObservation] = []
    for index, timestamp in enumerate(
        (
            "2026-01-01T00:00:00Z",
            "2026-02-01T00:00:00Z",
        )
    ):
        plan, visit = _system(index, timestamp, positives=4, negatives=4)
        plans.append(plan)
        visits.append(visit)
    dataset = build_feedback_dataset(
        FeedbackHistory(plans=plans, visits=visits), weighting=True
    )

    assert dataset.row_weights == ()
    assert "IPS не включён" in dataset.weighting_note


def test_seed_rows_keep_weight_one_in_a_weighted_dataset() -> None:
    dataset = build_feedback_dataset(_history(), weighting=True)
    seed = replace(
        dataset.rows[0],
        label=1,
        group=900000,
        observed_at="",
    )

    seeded = dataset.with_seed([seed])

    assert len(seeded.row_weights) == seeded.used
    assert seeded.row_weights[-1] == 1.0


def test_weighted_publication_uses_weights_without_weighting_the_holdout() -> None:
    dataset = build_feedback_dataset(_history(), weighting=True)

    plain = evaluate_publication(dataset.rows, PriorScorer())
    weighted = evaluate_publication(
        dataset.rows,
        PriorScorer(),
        sample_weights=dataset.row_weights,
    )

    assert weighted.ok
    assert "IPS weights" in weighted.reason
    assert "holdout metrics unweighted" in weighted.reason
    assert weighted.dataset_hash != plain.dataset_hash


def test_publication_refuses_mismatched_weights() -> None:
    dataset = build_feedback_dataset(_history())

    outcome = evaluate_publication(
        dataset.rows, PriorScorer(), sample_weights=[1.0]
    )

    assert not outcome.ok
    assert "весов" in outcome.reason


def test_a_split_that_consumes_every_live_system_is_refused() -> None:
    plans: list[PlanSnapshot] = []
    visits: list[VisitObservation] = []
    for index, timestamp in enumerate(
        (
            "2026-01-01T00:00:00Z",
            "2026-02-01T00:00:00Z",
            "2026-03-01T00:00:00Z",
        )
    ):
        plan, visit = _system(index, timestamp, positives=4, negatives=4)
        plans.append(plan)
        visits.append(visit)
    dataset = build_feedback_dataset(FeedbackHistory(plans=plans, visits=visits))
    seeds = tuple(
        replace(
            dataset.rows[0],
            label=index % 2,
            group=900000 + index,
            observed_at="",
        )
        for index in range(20)
    )

    split = split_time_holdout(dataset.rows + seeds)
    outcome = evaluate_publication(dataset.rows + seeds, PriorScorer())

    assert split is None
    assert not outcome.ok
    assert "time holdout" in outcome.reason


def test_plans_without_frozen_features_are_counted_not_reconstructed() -> None:
    plan, visit = _system(0, "2026-01-01T00:00:00Z", positives=1, negatives=0)
    legacy = PlanSnapshot(
        system_id64=plan.system_id64,
        system_name=plan.system_name,
        created_at=plan.created_at,
        features_version=0,
        candidates=(
            PlanCandidate(
                body_name=plan.candidates[0].body_name,
                p=plan.candidates[0].p,
                features=(0.0,) * len(FEATURE_NAMES),
            ),
        ),
    )
    visit = VisitObservation(
        system_id64=legacy.system_id64,
        system_name=legacy.system_name,
        arrived_at=visit.arrived_at,
        plan_id=legacy.plan_id,
        bodies=visit.bodies,
    )

    dataset = build_feedback_dataset(
        FeedbackHistory(plans=[legacy], visits=[visit])
    )

    assert dataset.used == 0
    assert dataset.skipped_legacy_features == 1


def test_a_label_written_by_another_rule_version_is_skipped() -> None:
    plan, visit = _system(0, "2026-01-01T00:00:00Z", positives=1, negatives=0)
    stale = replace(
        visit.bodies[0],
        label="positive",
        label_version=LABEL_VERSION + 1,
    )
    visit = replace(visit, bodies=(stale,))

    dataset = build_feedback_dataset(
        FeedbackHistory(plans=[plan], visits=[visit])
    )

    assert dataset.used == 0
    assert dataset.skipped_stale_label == 1


def test_snapshot_freezes_the_vector_at_plan_time() -> None:
    body = _body(0, 0, positive=True)
    system = SystemRef(id64=SYSTEM_BASE, name="Test 0", x=0.0, y=0.0, z=0.0)
    results = [
        SystemCandidates(
            system=system,
            bodies=[BodyScore(body=body, probability=0.77, tier="high")],
            distance_from_start=10.0,
            jumps=1,
        )
    ]
    plan = RoutePlan(
        start=system,
        end=system,
        hops=[],
        systems=[system],
        total_ly=0.0,
        tour=True,
    )

    snapshots = snapshot_plans(plan, results, PriorScorer())

    assert len(snapshots) == 1
    assert snapshots[0].objective == "tour"
    assert snapshots[0].model_version.startswith("prior:")
    assert snapshots[0].candidates[0].features == extract_features(body)
    assert snapshots[0].candidates[0].body_id == 0


# --------------------------------------------------------------------------- #
# Hard negatives from the journal
# --------------------------------------------------------------------------- #


def _outside_gate(system_id: int) -> BodyObservation:
    """A scanned world the route would never offer: wrong atmosphere entirely."""
    return BodyObservation(
        body_name="A 1",
        body_id=system_id * 100 + 1,
        planet_class="High metal content world",
        atmosphere="Thin Oxygen",
        gravity=0.9,
        temperature=500.0,
        pressure=0.5,
        dss_complete=True,
        genuses=("Bacterium",),
        genuses_known=True,
    )


def _history_with_visitor(
    system_id: int, observation: BodyObservation, *, with_plan: bool
) -> FeedbackHistory:
    created = "2026-06-01T00:00:00Z"
    plan = (
        PlanSnapshot(
            system_id64=system_id,
            system_name="Test hard",
            created_at=created,
            candidates=(),
        )
        if with_plan
        else None
    )
    visit = VisitObservation(
        system_id64=system_id,
        system_name="Test hard",
        arrived_at=created,
        plan_id=plan.plan_id if plan is not None else "",
        bodies=(observation,),
    )
    return FeedbackHistory(
        plans=[plan] if plan is not None else [],
        visits=[visit],
    )


def test_a_scanned_body_outside_the_gate_becomes_a_negative_row() -> None:
    system_id = SYSTEM_BASE + 50
    observation = _outside_gate(system_id)
    history = _history_with_visitor(system_id, observation, with_plan=True)

    dataset = build_feedback_dataset(history)

    # The plan never offered this body, so there is no frozen vector; the
    # journal Scan is the only source of features, and without it the row
    # would be skipped as "no candidate".
    assert dataset.from_journal == 1
    assert dataset.negatives == 1
    assert dataset.positives == 0
    assert dataset.skipped_missing_candidate == 0
    row = dataset.rows[0]
    assert row.label == 0
    assert row.group == system_id
    # "Thin Oxygen" is not one of the three default branches, so it lands in
    # the "other atmosphere" bucket of the frozen vector.
    atmosphere_index = FEATURE_NAMES.index("atm_other")
    assert row.features[atmosphere_index] == 1.0


def test_a_journal_negative_needs_no_plan_at_all() -> None:
    system_id = SYSTEM_BASE + 51
    observation = _outside_gate(system_id)
    history = _history_with_visitor(system_id, observation, with_plan=False)

    dataset = build_feedback_dataset(history)

    assert dataset.from_journal == 1
    assert dataset.negatives == 1
    assert dataset.skipped_missing_plan == 0


def test_a_journal_body_without_the_three_numbers_is_still_skipped() -> None:
    system_id = SYSTEM_BASE + 52
    observation = replace(
        _outside_gate(system_id), gravity=None, temperature=None, pressure=None
    )
    history = _history_with_visitor(system_id, observation, with_plan=False)

    dataset = build_feedback_dataset(history)

    assert dataset.from_journal == 0
    assert dataset.rows == ()
    assert dataset.skipped_missing_plan == 1

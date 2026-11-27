from __future__ import annotations

import json
from dataclasses import replace
from datetime import UTC, datetime

import pytest

from stratum_desktop import reviews as reviews_module
from stratum_desktop.arrival import build_arrival_summary
from stratum_desktop.feedback import (
    BodyObservation,
    FeedbackHistory,
    OrganicEvidence,
    PlanCandidate,
    PlanSnapshot,
    VisitObservation,
)
from stratum_desktop.galaxy import Body
from stratum_desktop.journal import (
    JournalSnapshot,
    STRATUM_GENUS,
    STRATUM_TECTONICAS_SPECIES,
)
from stratum_desktop.labeling import label_history
from stratum_desktop.model import extract_features
from stratum_desktop.publication import build_feedback_dataset
from stratum_desktop.reviews import (
    RESOLUTION_MODEL_ERROR,
    RESOLUTION_STALE_DATA,
    ReviewEntry,
    ReviewError,
    ReviewState,
    ReviewStore,
)
from stratum_desktop.schema import CURRENT_SCHEMA_VERSION

SYSTEM_BASE = 200000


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


def _history(*, systems: int = 3) -> FeedbackHistory:
    plans: list[PlanSnapshot] = []
    visits: list[VisitObservation] = []
    for index in range(systems):
        plan, visit = _system(
            index,
            f"2026-0{index + 1}-01T00:00:00Z",
            positives=2,
            negatives=1,
        )
        plans.append(plan)
        visits.append(visit)
    return FeedbackHistory(plans=plans, visits=visits)


# --------------------------------------------------------------------------- #
# Store


def test_a_new_verdict_replaces_the_old_one_without_editing(tmp_path) -> None:
    store = ReviewStore(tmp_path / "surprise-reviews.jsonl")
    first = ReviewEntry(
        kind="unexpected_positive",
        system_id64=7,
        system_name="Test 7",
        body_name="A 1",
        label="positive",
        predicted=0.1,
        resolution=RESOLUTION_MODEL_ERROR,
    )
    second = replace(first, resolution=RESOLUTION_STALE_DATA, note="старый журнал")

    store.record(first)
    store.record(second)
    state = store.load()

    assert len(store.path.read_text(encoding="utf-8").splitlines()) == 2
    assert state.resolution_for("unexpected_positive", 7, "a 1") == (
        RESOLUTION_STALE_DATA
    )
    assert state.entry_for("unexpected_positive", 7, "A 1") is not None
    assert state.reviewed == 1


def test_a_review_line_from_a_newer_build_is_refused(tmp_path) -> None:
    path = tmp_path / "surprise-reviews.jsonl"
    entry = ReviewEntry(
        kind="unexpected_positive",
        system_id64=1,
        body_name="A 1",
        label="positive",
        resolution=RESOLUTION_MODEL_ERROR,
    )
    payload = entry.to_dict()
    payload["schema_version"] = CURRENT_SCHEMA_VERSION + 1
    path.write_text(
        json.dumps(payload, ensure_ascii=False) + "\n", encoding="utf-8"
    )

    state = ReviewStore(path).load()

    assert state.entries == {}
    assert any("schema_version" in warning for warning in state.warnings)


def test_a_review_written_before_versioning_is_still_read(tmp_path) -> None:
    path = tmp_path / "surprise-reviews.jsonl"
    entry = ReviewEntry(
        kind="unexpected_negative",
        system_id64=9,
        body_name="B 2",
        label="negative",
        resolution=RESOLUTION_STALE_DATA,
    )
    payload = entry.to_dict()
    payload.pop("schema_version")
    path.write_text(
        json.dumps(payload, ensure_ascii=False) + "\n", encoding="utf-8"
    )

    state = ReviewStore(path).load()

    assert state.entry_for("unexpected_negative", 9, "B 2") is not None
    assert state.warnings == []


def test_the_reviewed_at_timestamp_uses_the_injected_clock() -> None:
    fixed = datetime(2026, 3, 1, 8, 0, tzinfo=UTC)
    entry = ReviewEntry(
        kind="unexpected_positive",
        system_id64=1,
        body_name="A 1",
        label="positive",
        resolution=RESOLUTION_MODEL_ERROR,
        now=lambda: fixed,
    )

    assert entry.reviewed_at == "2026-03-01T08:00:00+00:00"


def test_a_broken_line_is_skipped_and_reported(tmp_path) -> None:
    path = tmp_path / "surprise-reviews.jsonl"
    good = ReviewEntry(
        kind="unexpected_negative",
        system_id64=9,
        body_name="B 2",
        label="negative",
        resolution=RESOLUTION_MODEL_ERROR,
    )
    path.write_text(
        json.dumps(good.to_dict(), ensure_ascii=False)
        + "\n"
        + "{not json}\n",
        encoding="utf-8",
    )

    state = ReviewStore(path).load()

    assert state.entry_for("unexpected_negative", 9, "B 2") is not None
    assert state.warnings
    assert "строка 2" in state.warnings[0]


def test_the_review_file_may_not_live_in_saved_games(
    tmp_path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(
        reviews_module, "default_journal_directory", lambda: tmp_path
    )

    with pytest.raises(ReviewError):
        ReviewStore(tmp_path / "Saved Games" / "surprise-reviews.jsonl")


def test_only_bad_evidence_excludes_a_row() -> None:
    state = ReviewState(
        entries={
            ("unexpected_positive", 1, "a 1"): ReviewEntry(
                kind="unexpected_positive",
                system_id64=1,
                body_name="A 1",
                label="positive",
                resolution=RESOLUTION_MODEL_ERROR,
            ),
            ("unexpected_negative", 2, "b 2"): ReviewEntry(
                kind="unexpected_negative",
                system_id64=2,
                body_name="B 2",
                label="negative",
                resolution=RESOLUTION_STALE_DATA,
            ),
        }
    )

    assert not state.is_excluded("unexpected_positive", 1, "A 1")
    assert state.is_excluded("unexpected_negative", 2, "B 2")
    assert not state.is_excluded("unexpected_negative", 2, "B 3")


# --------------------------------------------------------------------------- #
# Dataset and labels


def test_a_stale_review_excludes_the_row_from_training() -> None:
    history = _history()
    plan = history.plans[0]
    history.plans[0] = replace(
        plan,
        candidates=(
            replace(plan.candidates[0], p=0.1),
            *plan.candidates[1:],
        ),
    )
    labels = label_history(history)
    surprise = next(
        item
        for item in labels.surprises
        if item.system_id64 == SYSTEM_BASE
    )
    baseline = build_feedback_dataset(history)

    reviewed = build_feedback_dataset(
        history,
        reviews=ReviewState(
            entries={
                surprise.key: ReviewEntry(
                    kind=surprise.kind,
                    system_id64=surprise.system_id64,
                    body_name=surprise.body_name,
                    label=surprise.label,
                    predicted=surprise.predicted,
                    resolution=RESOLUTION_STALE_DATA,
                )
            }
        ),
    )

    assert reviewed.used == baseline.used - 1
    assert reviewed.skipped_reviewed == 1


def test_a_model_error_review_keeps_the_row_trainable() -> None:
    history = _history()
    plan = history.plans[0]
    history.plans[0] = replace(
        plan,
        candidates=(
            replace(plan.candidates[0], p=0.1),
            *plan.candidates[1:],
        ),
    )
    labels = label_history(history)
    surprise = next(
        item
        for item in labels.surprises
        if item.system_id64 == SYSTEM_BASE
    )

    dataset = build_feedback_dataset(
        history,
        reviews=ReviewState(
            entries={
                surprise.key: ReviewEntry(
                    kind=surprise.kind,
                    system_id64=surprise.system_id64,
                    body_name=surprise.body_name,
                    label=surprise.label,
                    resolution=RESOLUTION_MODEL_ERROR,
                )
            }
        ),
    )

    assert dataset.used == build_feedback_dataset(history).used
    assert dataset.skipped_reviewed == 0


def test_label_report_answers_for_one_body() -> None:
    history = _history(systems=1)
    labels = label_history(history)
    first = labels.labels[0]

    found = labels.for_body(first.system_id64, first.body_name)

    assert found is not None
    assert found.key == first.key
    assert labels.for_body(first.system_id64 + 1, first.body_name) is None
    assert labels.for_body(first.system_id64, "no such body") is None


# --------------------------------------------------------------------------- #
# Arrival summary


def test_arrival_summary_uses_the_plan_that_existed_at_arrival() -> None:
    history = _history(systems=1)
    plan, visit = history.plans[0], history.visits[0]
    snapshot = JournalSnapshot(
        system=visit.system_name,
        system_id64=visit.system_id64,
        updated_at=visit.arrived_at,
    )

    summary = build_arrival_summary(snapshot, history, label_history(history))

    assert summary is not None
    assert summary.visit_id == visit.visit_id
    assert summary.plan_id == plan.plan_id
    assert summary.planned == len(plan.candidates)
    assert summary.dss == 1
    assert summary.finds == 2
    assert summary.positives == 2
    assert summary.negatives == 1
    assert summary.contradictions == 0


def test_arrival_summary_does_not_borrow_a_later_plan() -> None:
    history = _history(systems=1)
    visit = history.visits[0]
    later = replace(
        history.plans[0],
        plan_id="",
        created_at="2026-12-01T00:00:00Z",
    )
    history.plans = [later]
    history.visits[0] = replace(visit, plan_id="")
    snapshot = JournalSnapshot(
        system=visit.system_name,
        system_id64=visit.system_id64,
        updated_at=visit.arrived_at,
    )

    summary = build_arrival_summary(snapshot, history, label_history(history))

    assert summary is not None
    assert summary.plan_id == ""
    assert summary.best_body == ""
    assert summary.plan_missing


def test_arrival_summary_ignores_another_system() -> None:
    history = _history(systems=2)
    snapshot = JournalSnapshot(
        system="Somewhere else",
        system_id64=999,
        updated_at="2026-02-01T00:00:00Z",
    )

    summary = build_arrival_summary(snapshot, history, label_history(history))

    assert summary is not None
    assert summary.visit_id == ""
    assert summary.positives == 0

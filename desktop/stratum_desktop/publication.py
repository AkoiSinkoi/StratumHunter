"""L-3: build a time-honest dataset and gate model publication.

The model is not judged on the rows it was fitted on.  A group-aware time
holdout keeps whole systems on one side, so a body from a system used in
training can never inflate the holdout score.  The previous model sees the same
rows, which makes the Brier comparison meaningful.

Nothing here writes a model file.  The caller publishes an approved artifact
through :class:`~stratum_desktop.state.ModelStore`, and a refusal is a normal
result with a human-readable reason.
"""

from __future__ import annotations

import math
import zlib
from dataclasses import dataclass, replace
from typing import Sequence

from .feedback import FeedbackHistory, PlanSnapshot, VisitObservation
from .labeling import (
    LABEL_NEGATIVE,
    LABEL_POSITIVE,
    LABEL_VERSION,
    BodyLabel,
    label_history,
)
from .model import (
    FEATURE_NAMES,
    FEATURES_VERSION,
    LogisticScorer,
    ModelMetrics,
    Scorer,
    TrainingRow,
    evaluate_rows,
    fingerprint,
    fit,
)
from .reviews import ReviewState

#: A publication must beat the previous model on the holdout by more than
#: rounding noise.  A tie is not evidence that the new model is better.
MIN_BRIER_GAIN = 1e-4
#: AUC may wobble a little on a small holdout; it may not collapse.
MAX_AUC_DROP = 0.02
#: Calibration may be slightly worse, but not enough to hide miscalibration.
MAX_ECE_RISE = 0.03
#: The holdout has to contain at least this many systems and rows.
MIN_HOLDOUT_GROUPS = 3
MIN_HOLDOUT_ROWS = 12


@dataclass(frozen=True)
class DatasetReport:
    """Rows built from frozen plan features plus what was skipped and why."""

    rows: tuple[TrainingRow, ...] = ()
    labelled: int = 0
    feedback_rows: int = 0
    seed_rows: int = 0
    skipped_unlabelled: int = 0
    skipped_stale_label: int = 0
    skipped_missing_plan: int = 0
    skipped_missing_candidate: int = 0
    skipped_legacy_features: int = 0
    skipped_missing_features: int = 0
    skipped_reviewed: int = 0
    systems: int = 0
    label_version: int = LABEL_VERSION

    @property
    def used(self) -> int:
        return len(self.rows)

    @property
    def positives(self) -> int:
        return sum(row.label for row in self.rows)

    @property
    def negatives(self) -> int:
        return self.used - self.positives

    @property
    def skipped(self) -> int:
        return (
            self.skipped_unlabelled
            + self.skipped_stale_label
            + self.skipped_missing_plan
            + self.skipped_missing_candidate
            + self.skipped_legacy_features
            + self.skipped_missing_features
            + self.skipped_reviewed
        )

    def with_seed(self, seed_rows: Sequence[TrainingRow]) -> DatasetReport:
        rows = self.rows + tuple(seed_rows)
        return replace(
            self,
            rows=rows,
            seed_rows=len(seed_rows),
            systems=len({row.group for row in rows}),
        )


@dataclass(frozen=True)
class HoldoutSplit:
    """Whole systems before and after the cutoff, never mixed."""

    train: tuple[TrainingRow, ...]
    test: tuple[TrainingRow, ...]
    cutoff: str = ""
    groups_train: int = 0
    groups_test: int = 0


@dataclass(frozen=True)
class PublicationOutcome:
    """A candidate model plus the evidence the gate looked at."""

    scorer: LogisticScorer | None
    reason: str
    dataset_hash: str
    holdout: ModelMetrics | None = None
    previous: ModelMetrics | None = None
    split: HoldoutSplit | None = None
    total_rows: int = 0
    training_rows: int = 0
    test_rows: int = 0

    @property
    def ok(self) -> bool:
        return self.scorer is not None


def _candidate_for(
    plan: PlanSnapshot, body_name: str
) -> tuple[int, float, tuple[float, ...]] | None:
    candidate = plan.candidate_for(body_name)
    if candidate is not None:
        return (candidate.rank, candidate.p, candidate.features)
    wanted = body_name.strip().casefold()
    if not wanted:
        return None
    for item in plan.candidates:
        name = item.body_name.strip().casefold()
        if name.endswith(" " + wanted) or wanted.endswith(" " + name):
            return (item.rank, item.p, item.features)
    return None


def _plan_for_label(
    label: BodyLabel,
    *,
    visits_by_id: dict[str, VisitObservation],
    plans_by_id: dict[str, PlanSnapshot],
    plans_by_system: dict[int, list[PlanSnapshot]],
) -> PlanSnapshot | None:
    for visit_id in label.visit_ids:
        visit = visits_by_id.get(visit_id)
        if visit is None or not visit.plan_id:
            continue
        plan = plans_by_id.get(visit.plan_id)
        if plan is not None and plan.system_id64 == label.system_id64:
            return plan
    plans = plans_by_system.get(label.system_id64, ())
    if not plans:
        return None
    return max(plans, key=lambda plan: (plan.created_at, plan.plan_id))


def _observed_at(label: BodyLabel, visits_by_id: dict[str, VisitObservation]) -> str:
    stamps = [
        visit.arrived_at
        for visit_id in label.visit_ids
        if (visit := visits_by_id.get(visit_id)) is not None
        and visit.arrived_at
    ]
    return max(stamps, default="")


def _stored_label_version(
    label: BodyLabel, visits_by_id: dict[str, VisitObservation]
) -> int:
    """The highest label version actually written into the visit evidence."""
    versions: list[int] = []
    wanted = label.body_name.strip().casefold()
    wanted_id = label.body_id
    for visit_id in label.visit_ids:
        visit = visits_by_id.get(visit_id)
        if visit is None:
            continue
        for body in visit.bodies:
            same_name = wanted and body.body_name.strip().casefold() == wanted
            same_id = bool(wanted_id and body.body_id == wanted_id)
            if (same_name or same_id) and body.label_version:
                versions.append(body.label_version)
    return max(versions, default=0)


def _valid_features(values: Sequence[float]) -> bool:
    return len(values) == len(FEATURE_NAMES) and all(
        math.isfinite(value) for value in values
    )


def build_feedback_dataset(
    history: FeedbackHistory,
    *,
    reviews: ReviewState | None = None,
) -> DatasetReport:
    """Turn decided labels into rows with the features frozen in the plan.

    A label without a plan, a plan without features, or a plan from another
    feature version is skipped and counted.  Reconstructing the vector from the
    current galaxy would leak present-day data into an old decision.

    A contradiction the commander marked as stale, skipped or badly evidenced
    is skipped too: its stored label may be real, but the evidence cannot be
    trusted as a training signal.
    """
    report = label_history(history)
    visits_by_id = {visit.visit_id: visit for visit in history.visits}
    plans_by_id = {plan.plan_id: plan for plan in history.plans}
    plans_by_system: dict[int, list[PlanSnapshot]] = {}
    for snapshot in history.plans:
        plans_by_system.setdefault(snapshot.system_id64, []).append(snapshot)

    rows: list[TrainingRow] = []
    counters = {
        "labelled": 0,
        "unlabelled": 0,
        "stale": 0,
        "no_plan": 0,
        "no_candidate": 0,
        "legacy": 0,
        "no_features": 0,
        "reviewed": 0,
    }
    for label in report.labels:
        if label.label not in (LABEL_POSITIVE, LABEL_NEGATIVE):
            counters["unlabelled"] += 1
            continue
        counters["labelled"] += 1
        if reviews is not None and any(
            reviews.is_excluded(kind, label.system_id64, label.body_name)
            for kind in label.surprise_kinds
        ):
            counters["reviewed"] += 1
            continue
        stored_version = _stored_label_version(label, visits_by_id)
        if stored_version and stored_version != LABEL_VERSION:
            counters["stale"] += 1
            continue
        if label.label_version != LABEL_VERSION:
            counters["stale"] += 1
            continue
        plan = _plan_for_label(
            label,
            visits_by_id=visits_by_id,
            plans_by_id=plans_by_id,
            plans_by_system=plans_by_system,
        )
        if plan is None:
            counters["no_plan"] += 1
            continue
        if plan.features_version != FEATURES_VERSION:
            counters["legacy"] += 1
            continue
        match = _candidate_for(plan, label.body_name)
        if match is None:
            counters["no_candidate"] += 1
            continue
        _, _, features = match
        if not _valid_features(features):
            counters["no_features"] += 1
            continue
        system_id = label.system_id64 or plan.system_id64
        group = system_id or zlib.crc32(label.system_name.encode("utf-8"))
        rows.append(
            TrainingRow(
                features=tuple(features),
                label=1 if label.label == LABEL_POSITIVE else 0,
                group=group,
                observed_at=_observed_at(label, visits_by_id) or plan.created_at,
            )
        )
    rows.sort(key=lambda row: (row.observed_at, row.group, row.label))
    return DatasetReport(
        rows=tuple(rows),
        labelled=counters["labelled"],
        feedback_rows=len(rows),
        skipped_unlabelled=counters["unlabelled"],
        skipped_stale_label=counters["stale"],
        skipped_missing_plan=counters["no_plan"],
        skipped_missing_candidate=counters["no_candidate"],
        skipped_legacy_features=counters["legacy"],
        skipped_missing_features=counters["no_features"],
        skipped_reviewed=counters["reviewed"],
        systems=len({row.group for row in rows}),
    )


def split_time_holdout(
    rows: Sequence[TrainingRow],
    *,
    fraction: float = 0.25,
) -> HoldoutSplit | None:
    """Keep the newest whole systems for testing and everything older for fit.

    Only dated rows choose the cutoff.  Seed rows have no observation time, so
    they always stay in train: letting them inflate the 25% target would move
    live rows (or the seeds themselves) into the holdout and make the gate
    compare two models on invented history.
    """
    if not rows or not 0.0 < fraction < 1.0:
        return None
    dated = [row for row in rows if row.observed_at]
    if not dated:
        return None
    group_time: dict[int, str] = {}
    for row in dated:
        group_time[row.group] = max(group_time.get(row.group, ""), row.observed_at)
    groups = sorted(
        group_time,
        key=lambda group: (group_time[group], group),
        reverse=True,
    )
    if len(groups) < 2:
        return None
    target = max(MIN_HOLDOUT_ROWS, int(len(dated) * fraction))
    chosen: list[int] = []
    test: list[TrainingRow] = []
    for group in groups:
        chosen.append(group)
        test = [row for row in dated if row.group in chosen]
        positives = sum(row.label for row in test)
        if (
            len(test) >= target
            and len(chosen) >= MIN_HOLDOUT_GROUPS
            and 0 < positives < len(test)
        ):
            break
    if not test:
        return None
    test_groups = set(chosen)
    # The split must leave at least one dated system for fitting.  Otherwise
    # the candidate would be trained on seed rows only and judged on every live
    # system: that is not a time holdout, it is a seed model scored on the
    # future.
    if len(test_groups) >= len(groups):
        return None
    train = [row for row in rows if row.group not in test_groups]
    train_positives = sum(row.label for row in train)
    if not train or not 0 < train_positives < len(train):
        return None
    if len(test_groups) < MIN_HOLDOUT_GROUPS or len(test) < MIN_HOLDOUT_ROWS:
        return None
    cutoff = min(
        (row.observed_at for row in test if row.observed_at),
        default="",
    )
    return HoldoutSplit(
        train=tuple(train),
        test=tuple(test),
        cutoff=cutoff,
        groups_train=len({row.group for row in train}),
        groups_test=len(test_groups),
    )


def _metric(value: float | None) -> str:
    return "n/a" if value is None else f"{value:.4f}"


def evaluate_publication(
    rows: Sequence[TrainingRow],
    previous: Scorer,
    *,
    min_brier_gain: float = MIN_BRIER_GAIN,
    max_auc_drop: float = MAX_AUC_DROP,
    max_ece_rise: float = MAX_ECE_RISE,
) -> PublicationOutcome:
    """Fit a candidate, compare it with ``previous`` on a time holdout, gate."""
    material = list(rows)
    dataset_hash = fingerprint(material)
    split = split_time_holdout(material)
    if split is None:
        return PublicationOutcome(
            scorer=None,
            reason=(
                "time holdout: need at least "
                f"{MIN_HOLDOUT_GROUPS} whole systems and {MIN_HOLDOUT_ROWS} "
                "dated rows with both labels in the holdout, plus both labels "
                "left in train; the frozen dataset is too small or lacks dates"
            ),
            dataset_hash=dataset_hash,
            total_rows=len(material),
        )
    provisional = fit(list(split.train))
    if provisional.scorer is None:
        return PublicationOutcome(
            scorer=None,
            reason=f"time holdout: candidate not fitted: {provisional.reason}",
            dataset_hash=dataset_hash,
            split=split,
            total_rows=len(material),
            training_rows=len(split.train),
            test_rows=len(split.test),
        )
    candidate_metrics = evaluate_rows(provisional.scorer, split.test)
    previous_metrics = evaluate_rows(previous, split.test)
    if candidate_metrics.brier is None or previous_metrics.brier is None:
        return PublicationOutcome(
            scorer=None,
            reason="time holdout: Brier could not be computed for both models",
            dataset_hash=dataset_hash,
            holdout=candidate_metrics,
            previous=previous_metrics,
            split=split,
            total_rows=len(material),
            training_rows=len(split.train),
            test_rows=len(split.test),
        )
    gain = previous_metrics.brier - candidate_metrics.brier
    if gain <= min_brier_gain:
        return PublicationOutcome(
            scorer=None,
            reason=(
                "publication refused: time holdout Brier did not improve by "
                f"more than {min_brier_gain:.4f} "
                f"({_metric(previous_metrics.brier)} -> "
                f"{_metric(candidate_metrics.brier)})"
            ),
            dataset_hash=dataset_hash,
            holdout=candidate_metrics,
            previous=previous_metrics,
            split=split,
            total_rows=len(material),
            training_rows=len(split.train),
            test_rows=len(split.test),
        )
    if (
        previous_metrics.auc is not None
        and candidate_metrics.auc is not None
        and candidate_metrics.auc < previous_metrics.auc - max_auc_drop
    ):
        return PublicationOutcome(
            scorer=None,
            reason=(
                "publication refused: time holdout AUC dropped more than "
                f"{max_auc_drop:.2f} "
                f"({_metric(previous_metrics.auc)} -> "
                f"{_metric(candidate_metrics.auc)})"
            ),
            dataset_hash=dataset_hash,
            holdout=candidate_metrics,
            previous=previous_metrics,
            split=split,
            total_rows=len(material),
            training_rows=len(split.train),
            test_rows=len(split.test),
        )
    if (
        previous_metrics.ece is not None
        and candidate_metrics.ece is not None
        and candidate_metrics.ece > previous_metrics.ece + max_ece_rise
    ):
        return PublicationOutcome(
            scorer=None,
            reason=(
                "publication refused: time holdout ECE rose more than "
                f"{max_ece_rise:.2f} "
                f"({_metric(previous_metrics.ece)} -> "
                f"{_metric(candidate_metrics.ece)})"
            ),
            dataset_hash=dataset_hash,
            holdout=candidate_metrics,
            previous=previous_metrics,
            split=split,
            total_rows=len(material),
            training_rows=len(split.train),
            test_rows=len(split.test),
        )
    final = fit(material)
    if final.scorer is None:
        return PublicationOutcome(
            scorer=None,
            reason=f"publication refused: final fit failed: {final.reason}",
            dataset_hash=dataset_hash,
            holdout=candidate_metrics,
            previous=previous_metrics,
            split=split,
            total_rows=len(material),
            training_rows=len(split.train),
            test_rows=len(split.test),
        )
    reason = (
        "published: time holdout "
        f"{len(split.test)} rows / {split.groups_test} systems, "
        f"cutoff {split.cutoff or 'n/a'}; "
        f"Brier {_metric(previous_metrics.brier)} -> "
        f"{_metric(candidate_metrics.brier)}, "
        f"AUC {_metric(previous_metrics.auc)} -> "
        f"{_metric(candidate_metrics.auc)}, "
        f"ECE {_metric(previous_metrics.ece)} -> "
        f"{_metric(candidate_metrics.ece)}"
    )
    scorer = replace(
        final.scorer,
        features_version=FEATURES_VERSION,
        dataset_hash=dataset_hash,
        reason=reason,
        holdout=candidate_metrics,
    )
    return PublicationOutcome(
        scorer=scorer,
        reason=reason,
        dataset_hash=dataset_hash,
        holdout=candidate_metrics,
        previous=previous_metrics,
        split=split,
        total_rows=len(material),
        training_rows=len(split.train),
        test_rows=len(split.test),
    )


__all__ = [
    "DatasetReport",
    "HoldoutSplit",
    "MAX_AUC_DROP",
    "MAX_ECE_RISE",
    "MIN_BRIER_GAIN",
    "MIN_HOLDOUT_GROUPS",
    "MIN_HOLDOUT_ROWS",
    "PublicationOutcome",
    "build_feedback_dataset",
    "evaluate_publication",
    "split_time_holdout",
]

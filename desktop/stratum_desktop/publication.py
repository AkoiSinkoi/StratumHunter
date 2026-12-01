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

import hashlib
import math
import zlib
from dataclasses import dataclass, replace
from typing import Sequence

from .bias import build_propensity_report
from .feedback import BodyObservation, FeedbackHistory, PlanSnapshot, VisitObservation
from .galaxy import HMC_SUBTYPE, Body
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
    extract_features,
    fingerprint,
    fit_candidate,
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
    #: Rows rebuilt from a journal ``Scan`` because the body was never a plan
    #: candidate.  They are how a scanned-and-empty world outside the gate gets
    #: into training at all.
    from_journal: int = 0
    #: Rows mined from Spansh DSS genus lists (ADR-0003).  Genus-level, not
    #: species-level, and kept in their own counter so the training tab can say
    #: which kind of evidence the model actually saw.
    corpus_rows: int = 0
    seed_rows: int = 0
    skipped_unlabelled: int = 0
    skipped_stale_label: int = 0
    skipped_missing_plan: int = 0
    skipped_missing_candidate: int = 0
    skipped_legacy_features: int = 0
    #: Rows whose plan carried another feature version and were rebuilt from the
    #: journal instead of being dropped.  Reported separately so a version bump
    #: is visible in the composition lines rather than silently changing them.
    rebuilt_from_journal: int = 0
    skipped_missing_features: int = 0
    skipped_reviewed: int = 0
    systems: int = 0
    label_version: int = LABEL_VERSION
    #: Parallel to ``rows`` only when IPS weighting is ready and requested.
    row_weights: tuple[float, ...] = ()
    #: Human-readable status of IPS weighting, shown next to the dataset shape.
    weighting_note: str = ""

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
        weights = (
            self.row_weights + (1.0,) * len(seed_rows)
            if self.row_weights
            else ()
        )
        return replace(
            self,
            rows=rows,
            row_weights=weights,
            seed_rows=len(seed_rows),
            systems=len({row.group for row in rows}),
        )

    def with_corpus(self, corpus_rows: Sequence[TrainingRow]) -> DatasetReport:
        """Append the mined genus corpus, counted apart from seed and feedback."""
        rows = self.rows + tuple(corpus_rows)
        weights = (
            self.row_weights + (1.0,) * len(corpus_rows)
            if self.row_weights
            else ()
        )
        return replace(
            self,
            rows=rows,
            row_weights=weights,
            corpus_rows=len(corpus_rows),
            systems=len({row.group for row in rows}),
        )

    def composition_lines(self) -> tuple[str, ...]:
        """The dataset shape the training tab and refusal dialog both show."""
        lines = [
            f"Размечено тел: {self.labelled}; строк обучения: {self.used} "
            f"(seed {self.seed_rows}, корпус Spansh {self.corpus_rows}, "
            f"feedback {self.feedback_rows}, из журнала {self.from_journal}); "
            f"систем: {self.systems}.",
            f"Классы: +{self.positives} / −{self.negatives}.",
            "Пропущено: "
            f"без метки {self.skipped_unlabelled}, "
            f"устаревшая метка {self.skipped_stale_label}, "
            f"без плана {self.skipped_missing_plan}, "
            f"без кандидата {self.skipped_missing_candidate}, "
            f"старые признаки {self.skipped_legacy_features}, "
            f"без признаков {self.skipped_missing_features}, "
            f"разобрано как недоверенное {self.skipped_reviewed}.",
            f"Версия признаков: {FEATURES_VERSION}; "
            f"версия меток: {self.label_version}.",
        ]
        if self.rebuilt_from_journal:
            lines.append(
                f"Пересчитано из журнала после смены версии признаков: "
                f"{self.rebuilt_from_journal}."
            )
        if self.weighting_note:
            lines.append(self.weighting_note)
        else:
            lines.append("Веса IPS: выключены.")
        return tuple(lines)


@dataclass(frozen=True)
class HoldoutSplit:
    """Whole systems before and after the cutoff, never mixed."""

    train: tuple[TrainingRow, ...]
    test: tuple[TrainingRow, ...]
    cutoff: str = ""
    groups_train: int = 0
    groups_test: int = 0


@dataclass(frozen=True)
class HoldoutReadiness:
    """Why the time holdout can or cannot be built, in numbers."""

    total_rows: int = 0
    dated_rows: int = 0
    systems: int = 0
    dated_systems: int = 0
    positives: int = 0
    negatives: int = 0
    dated_positives: int = 0
    dated_negatives: int = 0
    missing: tuple[str, ...] = ()

    @property
    def ready(self) -> bool:
        return not self.missing

    def lines(self) -> tuple[str, ...]:
        lines = [
            f"Строк: {self.total_rows} "
            f"(+{self.positives} / −{self.negatives}), систем: {self.systems}.",
            f"Датированных строк: {self.dated_rows} "
            f"(+{self.dated_positives} / −{self.dated_negatives}), "
            f"систем: {self.dated_systems}.",
        ]
        if self.missing:
            lines.append("Не хватает для time holdout: " + "; ".join(self.missing))
        else:
            lines.append("Time holdout можно построить.")
        return tuple(lines)


@dataclass(frozen=True)
class PublicationOutcome:
    """A candidate model plus the evidence the gate looked at."""

    scorer: LogisticScorer | None
    reason: str
    dataset_hash: str
    holdout: ModelMetrics | None = None
    previous: ModelMetrics | None = None
    split: HoldoutSplit | None = None
    readiness: HoldoutReadiness | None = None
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


def _observation_for(
    label: BodyLabel, visits_by_id: dict[str, VisitObservation]
) -> BodyObservation | None:
    """The journal's own record of the labelled body, when the visit kept one.

    A plan candidate carries the feature vector frozen at prediction time.  A
    body the route never offered has no plan entry at all -- and that is
    exactly the body that makes a hard negative: correct atmosphere and a
    nearly correct T/g/P window, yet no Stratum.  The journal still scanned it,
    so its numbers are on disk.
    """
    wanted = label.body_name.strip().casefold()
    wanted_id = label.body_id
    for visit_id in label.visit_ids:
        visit = visits_by_id.get(visit_id)
        if visit is None:
            continue
        for body in visit.bodies:
            if wanted_id and body.body_id == wanted_id:
                return body
            name = body.body_name.strip().casefold()
            if wanted and name and (
                name == wanted
                or name.endswith(" " + wanted)
                or wanted.endswith(" " + name)
            ):
                return body
    return None


def _features_from_observation(
    body: BodyObservation,
) -> tuple[float, ...] | None:
    """Rebuild the feature vector from a journal ``Scan``, if it can be built.

    :class:`BodyObservation` keeps the same units as :class:`Body`, so the
    ordinary transform applies.  A body missing any of the three numbers the
    model consumes has no usable row and returns ``None``.
    """
    if body.gravity is None or body.temperature is None or body.pressure is None:
        return None
    features = extract_features(
        Body(
            id64=body.body_id,
            system_id64=0,
            name=body.body_name,
            subtype=body.planet_class or HMC_SUBTYPE,
            atmosphere=body.atmosphere,
            gravity=body.gravity,
            temperature=body.temperature,
            pressure=body.pressure,
            is_landable=body.landable is not False,
            distance_to_arrival=body.distance_to_arrival,
            radius=body.radius,
            earth_masses=body.earth_masses,
            volcanism=body.volcanism or None,
            tidally_locked=body.tidally_locked,
            terraformable=body.terraformable,
        )
    )
    return features if _valid_features(features) else None


def build_feedback_dataset(
    history: FeedbackHistory,
    *,
    reviews: ReviewState | None = None,
    weighting: bool = False,
) -> DatasetReport:
    """Turn decided labels into rows with the features frozen in the plan.

    A label without a plan, a plan without features, or a plan from another
    feature version is skipped and counted.  Reconstructing the vector from the
    current galaxy would leak present-day data into an old decision.

    A contradiction the commander marked as stale, skipped or badly evidenced
    is skipped too: its stored label may be real, but the evidence cannot be
    trusted as a training signal.

    ``weighting`` attaches rank-bucket IPS weights only when the bias report is
    ready for them.  Otherwise every row keeps weight 1.0 and the report says
    what is missing, so an early switch cannot silently reweight a sample that
    is too small to support it.
    """
    report = label_history(history)
    propensity = build_propensity_report(history) if weighting else None
    weighting_note = ""
    weighting_ready = propensity is not None and propensity.weights_ready
    if propensity is not None:
        if weighting_ready:
            weighting_note = (
                f"IPS: веса по рангу включены (меток {propensity.labelled}, "
                f"эффективная выборка {propensity.effective_sample:.1f})."
            )
        else:
            weighting_note = (
                "IPS не включён: " + propensity.weighting_blocker + "."
            )
    visits_by_id = {visit.visit_id: visit for visit in history.visits}
    plans_by_id = {plan.plan_id: plan for plan in history.plans}
    plans_by_system: dict[int, list[PlanSnapshot]] = {}
    for snapshot in history.plans:
        plans_by_system.setdefault(snapshot.system_id64, []).append(snapshot)

    entries: list[tuple[TrainingRow, float]] = []
    counters = {
        "labelled": 0,
        "unlabelled": 0,
        "stale": 0,
        "no_plan": 0,
        "no_candidate": 0,
        "legacy": 0,
        "rebuilt": 0,
        "no_features": 0,
        "reviewed": 0,
        "from_journal": 0,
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
        stale_features = plan is not None and plan.features_version != FEATURES_VERSION
        match = _candidate_for(plan, label.body_name) if plan is not None else None
        rank = 0
        features: tuple[float, ...] | None = None
        from_journal = False
        if match is not None and not stale_features:
            rank, _probability, frozen = match
            features = frozen
        else:
            # Either there is no frozen vector (this body was never a candidate
            # of the plan), or the frozen one was built by another feature
            # version.  Rebuilding from the journal is what lets a
            # scanned-and-empty world outside the gate become a negative at all,
            # and it is also what rescues a row whose plan predates a fix: the
            # observation keeps the raw numbers, so the row survives a version
            # bump instead of being thrown away.
            observation = _observation_for(label, visits_by_id)
            features = (
                _features_from_observation(observation)
                if observation is not None
                else None
            )
            if features is None:
                if stale_features:
                    counters["legacy"] += 1
                else:
                    counters["no_plan" if plan is None else "no_candidate"] += 1
                continue
            from_journal = True
            counters["from_journal"] += 1
            if stale_features:
                counters["rebuilt"] += 1
        if not _valid_features(features):
            counters["no_features"] += 1
            continue
        system_id = label.system_id64 or (
            plan.system_id64 if plan is not None else 0
        )
        group = system_id or zlib.crc32(label.system_name.encode("utf-8"))
        row = TrainingRow(
            features=tuple(features),
            label=1 if label.label == LABEL_POSITIVE else 0,
            group=group,
            observed_at=_observed_at(label, visits_by_id)
            or (plan.created_at if plan is not None else ""),
        )
        # A rank weight needs the rank the screen gave the body.  A body that
        # never appeared on the screen has no rank, so it keeps weight 1.0:
        # inventing one would bend the IPS estimate.
        weight = (
            propensity.weight_for_rank(rank)
            if weighting_ready and propensity is not None and not from_journal
            else 1.0
        )
        entries.append((row, weight))
    entries.sort(key=lambda item: (item[0].observed_at, item[0].group, item[0].label))
    rows = [row for row, _ in entries]
    row_weights = (
        tuple(weight for _, weight in entries) if weighting_ready else ()
    )
    return DatasetReport(
        rows=tuple(rows),
        labelled=counters["labelled"],
        feedback_rows=len(rows),
        from_journal=counters["from_journal"],
        skipped_unlabelled=counters["unlabelled"],
        skipped_stale_label=counters["stale"],
        skipped_missing_plan=counters["no_plan"],
        skipped_missing_candidate=counters["no_candidate"],
        skipped_legacy_features=counters["legacy"],
        rebuilt_from_journal=counters["rebuilt"],
        skipped_missing_features=counters["no_features"],
        skipped_reviewed=counters["reviewed"],
        systems=len({row.group for row in rows}),
        row_weights=row_weights,
        weighting_note=weighting_note,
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


def holdout_readiness(rows: Sequence[TrainingRow]) -> HoldoutReadiness:
    """Name every missing condition before the gate refuses a publication.

    The gate itself is unchanged.  This only turns "the frozen dataset is too
    small or lacks dates" into the exact count the commander has to fix.
    """
    material = list(rows)
    dated = [row for row in material if row.observed_at]
    dated_groups = {row.group for row in dated}
    positives = sum(row.label for row in material)
    dated_positives = sum(row.label for row in dated)
    missing: list[str] = []
    if not dated:
        missing.append(
            "нет датированных строк: seed-строки не имеют observed_at"
        )
    else:
        if len(dated_groups) < MIN_HOLDOUT_GROUPS + 1:
            missing.append(
                f"датированных систем {len(dated_groups)}, нужно "
                f"≥{MIN_HOLDOUT_GROUPS + 1} "
                f"({MIN_HOLDOUT_GROUPS} в holdout и хотя бы одна в train)"
            )
        if len(dated) < MIN_HOLDOUT_ROWS:
            missing.append(
                f"датированных строк {len(dated)}, нужно ≥{MIN_HOLDOUT_ROWS}"
            )
        if dated_positives == 0:
            missing.append("в датированных строках нет positive")
        if dated_positives == len(dated):
            missing.append("в датированных строках нет negative")
        if not missing and split_time_holdout(material) is None:
            missing.append(
                "новейшие датированные системы не дают обе классы "
                "в holdout и train"
            )
    return HoldoutReadiness(
        total_rows=len(material),
        dated_rows=len(dated),
        systems=len({row.group for row in material}),
        dated_systems=len(dated_groups),
        positives=positives,
        negatives=len(material) - positives,
        dated_positives=dated_positives,
        dated_negatives=len(dated) - dated_positives,
        missing=tuple(missing),
    )


def _holdout_refusal(readiness: HoldoutReadiness) -> str:
    if not readiness.missing:
        return "time holdout: the frozen dataset cannot be split"
    return (
        "time holdout: "
        + "; ".join(readiness.missing)
        + f" (строк {readiness.total_rows}, "
        f"+{readiness.positives} / −{readiness.negatives}, "
        f"систем {readiness.systems}; датированных строк "
        f"{readiness.dated_rows} в {readiness.dated_systems} системах)."
    )


def evaluate_publication(
    rows: Sequence[TrainingRow],
    previous: Scorer,
    *,
    sample_weights: Sequence[float] | None = None,
    min_brier_gain: float = MIN_BRIER_GAIN,
    max_auc_drop: float = MAX_AUC_DROP,
    max_ece_rise: float = MAX_ECE_RISE,
) -> PublicationOutcome:
    """Fit a candidate, compare it with ``previous`` on a time holdout, gate.

    ``sample_weights`` follow the rows into the candidate fit only.  The
    holdout metrics stay unweighted, so IPS cannot flatter the gate.
    """
    material = list(rows)
    if sample_weights is not None and len(sample_weights) != len(material):
        return PublicationOutcome(
            scorer=None,
            reason="time holdout: число весов не совпадает с числом строк",
            dataset_hash=fingerprint(material),
            total_rows=len(material),
        )
    weight_by_id = (
        {id(row): weight for row, weight in zip(material, sample_weights)}
        if sample_weights is not None
        else None
    )
    dataset_hash = fingerprint(material)
    if sample_weights is not None:
        # The same rows with different IPS weights are a different training
        # sample, even though the labels and features did not move.
        digest = hashlib.sha1(dataset_hash.encode("utf-8"))
        digest.update(
            ",".join(f"{weight:.6f}" for weight in sample_weights).encode("utf-8")
        )
        dataset_hash = digest.hexdigest()
    split = split_time_holdout(material)
    if split is None:
        readiness = holdout_readiness(material)
        return PublicationOutcome(
            scorer=None,
            reason=_holdout_refusal(readiness),
            dataset_hash=dataset_hash,
            readiness=readiness,
            total_rows=len(material),
        )
    train_weights = (
        None
        if weight_by_id is None
        else [weight_by_id[id(row)] for row in split.train]
    )
    # The candidate is the blend, not the bare model: the holdout must measure
    # what would actually be published, or the gate compares the wrong thing.
    # ``fit_candidate`` falls back to the plain model when the weight cannot be
    # learned, and says so in ``reason``.
    provisional = fit_candidate(list(split.train), sample_weights=train_weights)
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
    final = fit_candidate(material, sample_weights=sample_weights)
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
    if sample_weights is not None:
        reason += (
            f"; IPS weights on {len(sample_weights)} training rows, "
            "holdout metrics unweighted"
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
    "HoldoutReadiness",
    "HoldoutSplit",
    "MAX_AUC_DROP",
    "MAX_ECE_RISE",
    "MIN_BRIER_GAIN",
    "MIN_HOLDOUT_GROUPS",
    "MIN_HOLDOUT_ROWS",
    "PublicationOutcome",
    "build_feedback_dataset",
    "evaluate_publication",
    "holdout_readiness",
    "split_time_holdout",
]

"""Turn journal evidence into conservative training labels (L-2).

L-1 stores what the journal said; this module decides what it means.  Only a
completed ``ScanOrganic Analyse`` of the target species is positive.  A DSS is
negative only when the genus list is known and explicitly lacks ``Stratum``.
An explicit FSS signal list with no biological signal is also negative.  An
empty list is ``unknown``: silence is not a negative.  A plan candidate the
journal never touched is ``censored``; an unnamed body is ``excluded``.

Labels merge across visits by ``(system_id64, body_name)``.  Positive outranks
negative, negative outranks unknown, and unknown outranks censored.  The module
never writes ``feedback.jsonl``; :func:`apply_labels` only returns a labelled
copy of the history.
"""

from __future__ import annotations

from dataclasses import dataclass, field, replace
from typing import Any

from .feedback import (
    BodyObservation,
    FeedbackHistory,
    OrganicEvidence,
    PlanCandidate,
    PlanSnapshot,
    VisitObservation,
)
from .journal import is_stratum_genus

#: Version of the labelling rules.  Stored with every label and every training
#: row: when the rules change, old labels must not silently enter a new model.
#: Version 2 adds the explicit FSS-zero negative.
LABEL_VERSION = 2

LABEL_POSITIVE = "positive"
LABEL_NEGATIVE = "negative"
LABEL_UNKNOWN = "unknown"
LABEL_CENSORED = "censored"
LABEL_EXCLUDED = "excluded"

LABELS = (
    LABEL_POSITIVE,
    LABEL_NEGATIVE,
    LABEL_UNKNOWN,
    LABEL_CENSORED,
    LABEL_EXCLUDED,
)

LABEL_ORDER = {
    LABEL_EXCLUDED: 0,
    LABEL_CENSORED: 1,
    LABEL_UNKNOWN: 2,
    LABEL_NEGATIVE: 3,
    LABEL_POSITIVE: 4,
}

SOURCE_JOURNAL = "journal"
SOURCE_MANUAL = "manual"
SOURCE_PLAN = "plan"

SOURCES = (SOURCE_JOURNAL, SOURCE_MANUAL, SOURCE_PLAN)

SURPRISE_RULE_ERROR = "rule_error"
SURPRISE_UNEXPECTED_POSITIVE = "unexpected_positive"
SURPRISE_UNEXPECTED_NEGATIVE = "unexpected_negative"

SURPRISE_KINDS = (
    SURPRISE_RULE_ERROR,
    SURPRISE_UNEXPECTED_POSITIVE,
    SURPRISE_UNEXPECTED_NEGATIVE,
)

SURPRISE_ORDER = {
    SURPRISE_RULE_ERROR: 0,
    SURPRISE_UNEXPECTED_NEGATIVE: 1,
    SURPRISE_UNEXPECTED_POSITIVE: 2,
}

#: A prediction at or above this value is "high"; below it is "low".
SURPRISE_THRESHOLD = 0.5

COVERAGE_DSS = "dss"
COVERAGE_ORGANIC = "organic"
COVERAGE_SIGNALS = "signals"
COVERAGE_FSS = "fss"
COVERAGE_SCAN = "scan"
COVERAGE_LANDED = "landed"
COVERAGE_PLAN = "plan"
COVERAGE_NONE = "none"

COVERAGES = (
    COVERAGE_DSS,
    COVERAGE_ORGANIC,
    COVERAGE_SIGNALS,
    COVERAGE_FSS,
    COVERAGE_SCAN,
    COVERAGE_LANDED,
    COVERAGE_PLAN,
    COVERAGE_NONE,
)


def _fold(value: str) -> str:
    return value.strip().casefold()


def _body_key(system_id64: int, body_name: str, body_id: int = 0) -> tuple[int, str]:
    folded = _fold(body_name)
    if folded:
        return (system_id64, folded)
    if body_id:
        return (system_id64, f"#{body_id}")
    return (system_id64, "")


def _sorted_surprises(kinds: tuple[str, ...]) -> tuple[str, ...]:
    unique = set(kinds)
    unknown = unique.difference(SURPRISE_ORDER)
    if unknown:
        raise ValueError(f"surprise kind: неизвестный вид {sorted(unknown)!r}")
    return tuple(sorted(unique, key=lambda kind: SURPRISE_ORDER[kind]))


def _unique(values: list[str], value: str) -> None:
    if value and value not in values:
        values.append(value)


@dataclass(frozen=True, slots=True)
class BodyLabel:
    """One deduplicated body label, independent of any single visit."""

    system_id64: int
    system_name: str
    body_name: str
    body_id: int = 0
    label: str = LABEL_UNKNOWN
    label_version: int = LABEL_VERSION
    reason: str = ""
    source: str = SOURCE_JOURNAL
    predicted: float | None = None
    rank: int = 0
    gate: str = ""
    coverage: str = COVERAGE_NONE
    visit_ids: tuple[str, ...] = ()
    evidence: tuple[str, ...] = ()
    surprise_kinds: tuple[str, ...] = ()
    contradiction: bool = False

    def __post_init__(self) -> None:
        if self.label not in LABELS:
            raise ValueError(f"label: неизвестная метка {self.label!r}")
        if self.source not in SOURCES:
            raise ValueError(f"source: неизвестный источник {self.source!r}")
        if self.coverage not in COVERAGES:
            raise ValueError(f"coverage: неизвестное покрытие {self.coverage!r}")
        if self.predicted is not None and not 0.0 <= self.predicted <= 1.0:
            raise ValueError("predicted: вероятность должна быть от 0 до 1")
        if self.rank < 0:
            raise ValueError("rank: не может быть отрицательным")
        object.__setattr__(self, "system_name", self.system_name.strip())
        object.__setattr__(self, "body_name", self.body_name.strip())
        object.__setattr__(self, "reason", self.reason.strip())
        object.__setattr__(self, "visit_ids", tuple(self.visit_ids))
        object.__setattr__(self, "evidence", tuple(self.evidence))
        kinds = _sorted_surprises(self.surprise_kinds)
        object.__setattr__(self, "surprise_kinds", kinds)
        if kinds and not self.contradiction:
            object.__setattr__(self, "contradiction", True)

    @property
    def key(self) -> tuple[int, str]:
        return _body_key(self.system_id64, self.body_name, self.body_id)

    def to_dict(self) -> dict[str, Any]:
        return {
            "system_id64": self.system_id64,
            "system_name": self.system_name,
            "body_name": self.body_name,
            "body_id": self.body_id,
            "label": self.label,
            "label_version": self.label_version,
            "reason": self.reason,
            "source": self.source,
            "predicted": self.predicted,
            "rank": self.rank,
            "gate": self.gate,
            "coverage": self.coverage,
            "visit_ids": list(self.visit_ids),
            "evidence": list(self.evidence),
            "surprise_kinds": list(self.surprise_kinds),
            "contradiction": self.contradiction,
        }


@dataclass(frozen=True, slots=True)
class Surprise:
    """A prediction the evidence contradicted."""

    kind: str
    system_id64: int
    system_name: str
    body_name: str
    label: str
    predicted: float | None = None
    rank: int = 0
    gate: str = ""
    reason: str = ""
    evidence: tuple[str, ...] = ()
    visit_ids: tuple[str, ...] = ()

    def __post_init__(self) -> None:
        if self.kind not in SURPRISE_KINDS:
            raise ValueError(f"kind: неизвестный вид {self.kind!r}")
        if self.label not in LABELS:
            raise ValueError(f"label: неизвестная метка {self.label!r}")
        if self.predicted is not None and not 0.0 <= self.predicted <= 1.0:
            raise ValueError("predicted: вероятность должна быть от 0 до 1")
        if self.rank < 0:
            raise ValueError("rank: не может быть отрицательным")
        object.__setattr__(self, "system_name", self.system_name.strip())
        object.__setattr__(self, "body_name", self.body_name.strip())
        object.__setattr__(self, "reason", self.reason.strip())
        object.__setattr__(self, "evidence", tuple(self.evidence))
        object.__setattr__(self, "visit_ids", tuple(self.visit_ids))

    @property
    def key(self) -> tuple[str, int, str]:
        return (self.kind, self.system_id64, _fold(self.body_name))

    def to_dict(self) -> dict[str, Any]:
        return {
            "kind": self.kind,
            "system_id64": self.system_id64,
            "system_name": self.system_name,
            "body_name": self.body_name,
            "label": self.label,
            "predicted": self.predicted,
            "rank": self.rank,
            "gate": self.gate,
            "reason": self.reason,
            "evidence": list(self.evidence),
            "visit_ids": list(self.visit_ids),
        }


@dataclass(frozen=True, slots=True)
class LabelReport:
    """Labels, contradictions and coverage for one history snapshot."""

    labels: tuple[BodyLabel, ...] = ()
    surprises: tuple[Surprise, ...] = ()
    visits: int = 0
    systems: int = 0
    bodies: int = 0
    candidates: int = 0
    dss: int = 0
    planned_visits: int = 0
    warnings: tuple[str, ...] = ()
    version: int = LABEL_VERSION

    @property
    def counts(self) -> dict[str, int]:
        result = {label: 0 for label in LABELS}
        for item in self.labels:
            result[item.label] += 1
        return result

    @property
    def coverage(self) -> dict[str, int]:
        return {
            "visits": self.visits,
            "systems": self.systems,
            "bodies": self.bodies,
            "candidates": self.candidates,
            "dss": self.dss,
            "planned_visits": self.planned_visits,
        }

    def for_body(
        self,
        system_id64: int,
        body_name: str,
        *,
        system_name: str = "",
    ) -> BodyLabel | None:
        """The stored label for one body, or ``None`` when it was never seen.

        The body card asks this for a route planet that may not have been
        visited yet.  A missing label is a normal answer, not an error: it means
        the journal has no evidence and the percentage is still a prediction.
        """
        wanted = _fold(body_name)
        if not wanted:
            return None
        folded_system = _fold(system_name)
        for label in self.labels:
            if system_id64 and label.system_id64 and label.system_id64 != system_id64:
                continue
            if not system_id64 and folded_system and label.system_name:
                if _fold(label.system_name) != folded_system:
                    continue
            name = _fold(label.body_name)
            if name == wanted:
                return label
        # The galaxy dump and the journal occasionally disagree by a suffix
        # (``A 1`` vs ``A 1 a``); the plan matcher already accepts that.
        for label in self.labels:
            if system_id64 and label.system_id64 and label.system_id64 != system_id64:
                continue
            if not system_id64 and folded_system and label.system_name:
                if _fold(label.system_name) != folded_system:
                    continue
            name = _fold(label.body_name)
            if name and (
                name.endswith(" " + wanted) or wanted.endswith(" " + name)
            ):
                return label
        return None

    def to_dict(self) -> dict[str, Any]:
        return {
            "label_version": self.version,
            "counts": self.counts,
            "coverage": self.coverage,
            "labels": [item.to_dict() for item in self.labels],
            "surprises": [item.to_dict() for item in self.surprises],
            "warnings": list(self.warnings),
        }


def _names_match(left: str, right: str) -> bool:
    first = _fold(left)
    second = _fold(right)
    if not first or not second:
        return False
    if first == second:
        return True
    # Spansh sometimes stores the short name ("4 a") while the journal uses
    # the full one.  A whole-token suffix is the same body.
    return first.endswith(" " + second) or second.endswith(" " + first)


def _candidate_match(
    plan: PlanSnapshot, body_name: str, body_id: int
) -> tuple[int, PlanCandidate] | None:
    for index, candidate in enumerate(plan.candidates):
        if body_id and candidate.body_id == body_id:
            return (index, candidate)
    wanted = _fold(body_name)
    if not wanted:
        return None
    for index, candidate in enumerate(plan.candidates):
        if _fold(candidate.body_name) == wanted:
            return (index, candidate)
    for index, candidate in enumerate(plan.candidates):
        if _names_match(candidate.body_name, body_name):
            return (index, candidate)
    return None


def _is_stratum_name(value: str) -> bool:
    text = value.strip()
    if not text:
        return False
    if text.startswith("$"):
        return is_stratum_genus(text, "")
    return is_stratum_genus("", text)


def _coverage(body: BodyObservation) -> str:
    if body.dss_complete:
        return COVERAGE_DSS
    if body.organic or body.sampled:
        return COVERAGE_ORGANIC
    if body.genuses_known:
        return COVERAGE_SIGNALS
    if body.fss:
        return COVERAGE_FSS
    if body.scanned:
        return COVERAGE_SCAN
    if body.landed:
        return COVERAGE_LANDED
    return COVERAGE_NONE


def _organic_text(event: OrganicEvidence) -> str:
    scan = event.scan_type.strip() or "?"
    return f"ScanOrganic {scan}: {event.display_species}"


@dataclass(frozen=True, slots=True)
class _Observation:
    label: str
    reason: str
    source: str
    coverage: str
    evidence: tuple[str, ...]
    predicted: float | None
    rank: int
    gate: str


def _classify_body(
    body: BodyObservation,
    candidate: PlanCandidate | None,
    visit: VisitObservation,
) -> _Observation:
    predicted = body.predicted
    if predicted is None and candidate is not None:
        predicted = candidate.p
    rank = body.rank or (candidate.rank if candidate is not None else 0)
    gate = candidate.gate if candidate is not None else ""
    source = body.source if body.source in (SOURCE_JOURNAL, SOURCE_MANUAL) else SOURCE_JOURNAL
    coverage = _coverage(body)
    name = body.body_name.strip() or (candidate.body_name if candidate is not None else "")
    base: dict[str, Any] = dict(
        source=source,
        coverage=coverage,
        predicted=predicted,
        rank=rank,
        gate=gate,
    )

    if visit.system_id64 <= 0:
        return _Observation(
            label=LABEL_EXCLUDED,
            reason="система не сопоставлена",
            evidence=(),
            **base,
        )
    if not name:
        return _Observation(
            label=LABEL_EXCLUDED,
            reason="имя тела не сопоставлено",
            evidence=(),
            **base,
        )

    target_analyses = tuple(
        event for event in body.organic if event.analyse and event.is_target
    )
    if target_analyses:
        return _Observation(
            label=LABEL_POSITIVE,
            reason="цель проанализирована",
            evidence=tuple(_organic_text(event) for event in target_analyses),
            **base,
        )

    target_seen = tuple(event for event in body.organic if event.is_target)
    if target_seen:
        return _Observation(
            label=LABEL_UNKNOWN,
            reason="цель найдена, но проба не проанализирована",
            evidence=tuple(_organic_text(event) for event in target_seen),
            **base,
        )

    stratum_organic = tuple(
        event for event in body.organic if event.is_stratum and not event.is_target
    )
    stratum_in_dss = any(_is_stratum_name(genus) for genus in body.genuses)

    if (
        body.fss_signals_known
        and body.fss_biological <= 0
        and not body.organic
        and not stratum_in_dss
    ):
        return _Observation(
            label=LABEL_NEGATIVE,
            reason="FSS: биологических сигналов нет",
            evidence=(f"FSS: биологических сигналов {body.fss_biological}",),
            **base,
        )
    if body.dss_complete and not body.genuses_known:
        return _Observation(
            label=LABEL_UNKNOWN,
            reason="DSS завершён, но роды не получены",
            evidence=(),
            **base,
        )
    if body.dss_complete and not body.genuses:
        return _Observation(
            label=LABEL_UNKNOWN,
            reason="DSS завершён, но список родов пуст",
            evidence=(),
            **base,
        )
    if body.dss_complete and body.genuses_known:
        if stratum_in_dss:
            return _Observation(
                label=LABEL_UNKNOWN,
                reason="DSS: род Stratum есть, цель не сдана",
                evidence=(f"DSS: {', '.join(body.genuses)}",),
                **base,
            )
        if stratum_organic:
            # The organic sample says Stratum, DSS says it is absent.  Do not
            # turn a contradiction into a negative.
            return _Observation(
                label=LABEL_UNKNOWN,
                reason="DSS без Stratum, но органика указывает на Stratum",
                evidence=tuple(_organic_text(event) for event in stratum_organic),
                **base,
            )
        return _Observation(
            label=LABEL_NEGATIVE,
            reason="DSS завершён, род Stratum отсутствует",
            evidence=(f"DSS: {', '.join(body.genuses)}",),
            **base,
        )
    if body.genuses_known:
        return _Observation(
            label=LABEL_UNKNOWN,
            reason="есть роды, но DSS не завершён",
            evidence=(f"роды: {', '.join(body.genuses)}",),
            **base,
        )
    if body.organic:
        return _Observation(
            label=LABEL_UNKNOWN,
            reason="органика без завершённого DSS",
            evidence=tuple(_organic_text(event) for event in body.organic),
            **base,
        )
    if body.fss or body.scanned:
        return _Observation(
            label=LABEL_UNKNOWN,
            reason="только FSS/Scan",
            evidence=(),
            **base,
        )
    return _Observation(
        label=LABEL_UNKNOWN,
        reason="недостаточно покрытия",
        evidence=(),
        **base,
    )


@dataclass
class _Aggregate:
    system_id64: int
    system_name: str
    body_name: str
    body_id: int = 0
    label: str = ""
    reason: str = ""
    source: str = ""
    coverage: str = COVERAGE_NONE
    predicted: float | None = None
    rank: int = 0
    gate: str = ""
    visit_ids: list[str] = field(default_factory=list)
    evidence: list[str] = field(default_factory=list)
    surprise_kinds: list[str] = field(default_factory=list)

    def add(self, observation: _Observation, visit: VisitObservation) -> None:
        rank = LABEL_ORDER[observation.label]
        current = LABEL_ORDER.get(self.label, -1)
        was_manual = self.source == SOURCE_MANUAL
        if rank >= current:
            if rank > current:
                self.reason = observation.reason
                self.source = observation.source
                self.coverage = observation.coverage
                if observation.predicted is not None:
                    self.predicted = observation.predicted
                if observation.rank:
                    self.rank = observation.rank
                if observation.gate:
                    self.gate = observation.gate
            else:
                if observation.reason:
                    self.reason = observation.reason
                if observation.predicted is not None:
                    self.predicted = observation.predicted
                if observation.rank:
                    self.rank = observation.rank
                if observation.gate:
                    self.gate = observation.gate
                if observation.coverage:
                    self.coverage = observation.coverage
                if self.source != SOURCE_MANUAL:
                    self.source = observation.source
            self.label = observation.label
        if self.predicted is None and observation.predicted is not None:
            self.predicted = observation.predicted
        if was_manual or observation.source == SOURCE_MANUAL:
            self.source = SOURCE_MANUAL
        _unique(self.visit_ids, visit.visit_id)
        for text in observation.evidence:
            _unique(self.evidence, text)
        for kind in _surprise_kinds(observation):
            _unique(self.surprise_kinds, kind)

    def to_label(self) -> BodyLabel:
        return BodyLabel(
            system_id64=self.system_id64,
            system_name=self.system_name,
            body_name=self.body_name,
            body_id=self.body_id,
            label=self.label or LABEL_UNKNOWN,
            reason=self.reason,
            source=self.source or SOURCE_JOURNAL,
            predicted=self.predicted,
            rank=self.rank,
            gate=self.gate,
            coverage=self.coverage,
            visit_ids=tuple(self.visit_ids),
            evidence=tuple(self.evidence),
            surprise_kinds=tuple(self.surprise_kinds),
            contradiction=bool(self.surprise_kinds),
        )


def _surprise_kinds(observation: _Observation) -> tuple[str, ...]:
    if observation.label == LABEL_POSITIVE:
        if observation.gate and _fold(observation.gate) != "pass":
            return (SURPRISE_RULE_ERROR,)
        if (
            observation.predicted is not None
            and observation.predicted < SURPRISE_THRESHOLD
        ):
            return (SURPRISE_UNEXPECTED_POSITIVE,)
    if observation.label == LABEL_NEGATIVE:
        offered = not observation.gate or _fold(observation.gate) == "pass"
        if (
            offered
            and observation.predicted is not None
            and observation.predicted >= SURPRISE_THRESHOLD
        ):
            return (SURPRISE_UNEXPECTED_NEGATIVE,)
    return ()


def _surprise_reason(kind: str, predicted: float | None) -> str:
    if kind == SURPRISE_RULE_ERROR:
        return "жёсткий gate отбросил тело, а цель найдена"
    if kind == SURPRISE_UNEXPECTED_POSITIVE:
        return f"прогноз {predicted:.0%}, цель найдена" if predicted is not None else "цель найдена"
    if predicted is None:
        return "DSS завершён, рода Stratum нет"
    return f"прогноз {predicted:.0%}, DSS завершён, рода Stratum нет"


@dataclass
class _SurpriseAggregate:
    kind: str
    system_id64: int
    system_name: str
    body_name: str
    label: str
    predicted: float | None = None
    rank: int = 0
    gate: str = ""
    reason: str = ""
    evidence: list[str] = field(default_factory=list)
    visit_ids: list[str] = field(default_factory=list)

    def add(self, observation: _Observation, visit: VisitObservation) -> None:
        if observation.predicted is not None:
            self.predicted = observation.predicted
        if observation.rank:
            self.rank = observation.rank
        if observation.gate:
            self.gate = observation.gate
        self.reason = _surprise_reason(self.kind, self.predicted)
        _unique(self.visit_ids, visit.visit_id)
        for text in observation.evidence:
            _unique(self.evidence, text)

    def to_surprise(self) -> Surprise:
        return Surprise(
            kind=self.kind,
            system_id64=self.system_id64,
            system_name=self.system_name,
            body_name=self.body_name,
            label=self.label,
            predicted=self.predicted,
            rank=self.rank,
            gate=self.gate,
            reason=self.reason,
            evidence=tuple(self.evidence),
            visit_ids=tuple(self.visit_ids),
        )


def _record_surprises(
    surprises: dict[tuple[str, int, str], _SurpriseAggregate],
    observation: _Observation,
    visit: VisitObservation,
    body_name: str,
    system_name: str = "",
) -> None:
    for kind in _surprise_kinds(observation):
        key = (kind, visit.system_id64, _fold(body_name))
        aggregate = surprises.get(key)
        if aggregate is None:
            aggregate = _SurpriseAggregate(
                kind=kind,
                system_id64=visit.system_id64,
                system_name=system_name or visit.system_name,
                body_name=body_name,
                label=observation.label,
            )
            surprises[key] = aggregate
        aggregate.add(observation, visit)


def _plan_for_visit(
    history: FeedbackHistory,
    plans_by_id: dict[str, PlanSnapshot],
    visit: VisitObservation,
) -> PlanSnapshot | None:
    if visit.plan_id:
        plan = plans_by_id.get(visit.plan_id)
        if plan is not None and plan.system_id64 == visit.system_id64:
            return plan
        return None
    return history.plan_for(
        visit.system_id64,
        visit.system_name,
        before=visit.arrived_at,
    )


def _add_observation(
    aggregates: dict[tuple[int, str], _Aggregate],
    key: tuple[int, str],
    visit: VisitObservation,
    system_name: str,
    body_name: str,
    body_id: int,
    observation: _Observation,
) -> None:
    aggregate = aggregates.get(key)
    if aggregate is None:
        aggregate = _Aggregate(
            system_id64=visit.system_id64,
            system_name=system_name or visit.system_name,
            body_name=body_name,
            body_id=body_id,
        )
        aggregates[key] = aggregate
    if not aggregate.body_name and body_name:
        aggregate.body_name = body_name
    if not aggregate.body_id and body_id:
        aggregate.body_id = body_id
    if not aggregate.system_name and system_name:
        aggregate.system_name = system_name
    aggregate.add(observation, visit)


def _censored_observation(candidate: PlanCandidate) -> _Observation:
    return _Observation(
        label=LABEL_CENSORED,
        reason="тело не сканировалось",
        source=SOURCE_PLAN,
        coverage=COVERAGE_PLAN,
        evidence=(f"план: p={candidate.p:.0%}, rank={candidate.rank}",),
        predicted=candidate.p,
        rank=candidate.rank,
        gate=candidate.gate,
    )


def label_history(history: FeedbackHistory) -> LabelReport:
    """Label every body in ``history`` and merge repeated visits."""
    plans_by_id: dict[str, PlanSnapshot] = {
        plan.plan_id: plan for plan in history.plans if plan.plan_id
    }
    aggregates: dict[tuple[int, str], _Aggregate] = {}
    surprises: dict[tuple[str, int, str], _SurpriseAggregate] = {}
    systems: set[tuple[int, str]] = set()
    candidates = 0
    dss = 0
    planned_visits = 0

    ordered = sorted(
        enumerate(history.visits),
        key=lambda item: (item[1].arrived_at, item[0]),
    )
    for _, visit in ordered:
        plan = _plan_for_visit(history, plans_by_id, visit)
        system_name = visit.system_name or (plan.system_name if plan is not None else "")
        system_key = (
            (visit.system_id64, "")
            if visit.system_id64
            else (0, _fold(system_name))
        )
        systems.add(system_key)
        planned_visits += 1 if plan is not None else 0
        candidates += len(plan.candidates) if plan is not None else visit.candidates
        dss += sum(1 for body in visit.bodies if body.dss_complete)

        observed_candidates: set[int] = set()
        for body in visit.bodies:
            match = (
                _candidate_match(plan, body.body_name, body.body_id)
                if plan is not None
                else None
            )
            candidate = match[1] if match is not None else None
            if match is not None:
                observed_candidates.add(match[0])
            body_name = body.body_name.strip() or (
                candidate.body_name if candidate is not None else ""
            )
            key = _body_key(visit.system_id64, body_name, body.body_id)
            observation = _classify_body(body, candidate, visit)
            _add_observation(
                aggregates,
                key,
                visit,
                system_name,
                body_name,
                body.body_id,
                observation,
            )
            _record_surprises(
                surprises, observation, visit, body_name, system_name
            )

        if plan is None:
            continue
        for index, candidate in enumerate(plan.candidates):
            if index in observed_candidates:
                continue
            key = _body_key(visit.system_id64, candidate.body_name, candidate.body_id)
            _add_observation(
                aggregates,
                key,
                visit,
                system_name,
                candidate.body_name,
                candidate.body_id,
                _censored_observation(candidate),
            )

    labels = tuple(
        sorted(
            (aggregate.to_label() for aggregate in aggregates.values()),
            key=lambda item: (
                _fold(item.system_name),
                item.system_id64,
                _fold(item.body_name),
                item.body_id,
            ),
        )
    )
    surprise_list = tuple(
        sorted(
            (aggregate.to_surprise() for aggregate in surprises.values()),
            key=lambda item: (
                SURPRISE_ORDER[item.kind],
                _fold(item.system_name),
                item.system_id64,
                _fold(item.body_name),
            ),
        )
    )
    return LabelReport(
        labels=labels,
        surprises=surprise_list,
        visits=len(history.visits),
        systems=len(systems),
        bodies=len(labels),
        candidates=candidates,
        dss=dss,
        planned_visits=planned_visits,
        warnings=tuple(history.warnings),
    )


def apply_labels(history: FeedbackHistory, report: LabelReport) -> FeedbackHistory:
    """Return a copy of ``history`` with the deduplicated labels written in.

    Bodies that exist only as a plan candidate (``censored``) are not added to
    a visit: the journal never observed them.
    """
    by_name = {label.key: label for label in report.labels}
    by_id: dict[tuple[int, int], BodyLabel] = {}
    for item in report.labels:
        if not item.body_id:
            continue
        id_key = (item.system_id64, item.body_id)
        previous = by_id.get(id_key)
        if previous is None or LABEL_ORDER[item.label] > LABEL_ORDER[previous.label]:
            by_id[id_key] = item
    visits: list[VisitObservation] = []
    for visit in history.visits:
        bodies: list[BodyObservation] = []
        for body in visit.bodies:
            key = _body_key(visit.system_id64, body.body_name, body.body_id)
            chosen = by_name.get(key)
            if body.body_id:
                identified = by_id.get((visit.system_id64, body.body_id))
                if identified is not None and (
                    chosen is None
                    or LABEL_ORDER[identified.label] > LABEL_ORDER[chosen.label]
                ):
                    chosen = identified
            if chosen is None:
                bodies.append(body)
                continue
            bodies.append(
                replace(
                    body,
                    label=chosen.label,
                    label_version=chosen.label_version,
                    source=chosen.source,
                    contradiction=chosen.contradiction,
                )
            )
        visits.append(replace(visit, bodies=tuple(bodies)))
    return FeedbackHistory(
        plans=list(history.plans),
        visits=visits,
        preserved=list(history.preserved),
        warnings=list(history.warnings),
    )

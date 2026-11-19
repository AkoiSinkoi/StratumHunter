"""L-4: the short "what happened here" card shown when the journal arrives.

The card is intentionally small.  It does not train anything and it does not
open a modal window over the route; it only answers three questions: was there
a plan before arrival, what has the journal seen since, and does the evidence
contradict the model?  The heavy review lives on the "Обучение" page.

The plan is chosen exactly the way the labeller chooses it: the visit's frozen
``plan_id`` first, otherwise the newest plan that already existed at
``arrived_at``.  A plan created after arrival is never substituted.
"""

from __future__ import annotations

from dataclasses import dataclass

from .arrival_advice import FssAdvice, advice_for_visit
from .feedback import FeedbackHistory, PlanSnapshot, VisitObservation
from .journal import JournalSnapshot
from .labeling import LABEL_NEGATIVE, LABEL_POSITIVE, LabelReport, _fold


@dataclass(frozen=True, slots=True)
class ArrivalSummary:
    """Everything the arrival card needs, already reduced to numbers."""

    system_id64: int = 0
    system_name: str = ""
    visit_id: str = ""
    arrived_at: str = ""
    plan_id: str = ""
    plan_created_at: str = ""
    planned: int = 0
    best_probability: float | None = None
    best_body: str = ""
    dss: int = 0
    finds: int = 0
    positives: int = 0
    negatives: int = 0
    unknown: int = 0
    contradictions: int = 0
    plan_missing: bool = False
    note: str = ""
    advice: tuple[FssAdvice, ...] = ()

    @property
    def key(self) -> tuple[int, str]:
        """Identity used to keep a dismissed card dismissed for this visit."""
        return (self.system_id64, self.visit_id or self.system_name)


def _same_system(visit: VisitObservation, system_id64: int, name: str) -> bool:
    if system_id64 and visit.system_id64:
        return visit.system_id64 == system_id64
    wanted = _fold(name)
    return bool(wanted) and _fold(visit.system_name) == wanted


def _latest(visits: list[VisitObservation]) -> VisitObservation | None:
    if not visits:
        return None
    return max(visits, key=lambda visit: (visit.arrived_at, visit.visit_id))


def _plan_for_visit(
    history: FeedbackHistory, visit: VisitObservation
) -> PlanSnapshot | None:
    if visit.plan_id:
        for plan in history.plans:
            if (
                plan.plan_id == visit.plan_id
                and plan.system_id64 == visit.system_id64
            ):
                return plan
        return None
    return history.plan_for(
        visit.system_id64,
        visit.system_name,
        before=visit.arrived_at,
    )


def _best(plan: PlanSnapshot) -> tuple[float | None, str]:
    if not plan.candidates:
        return None, ""
    candidate = max(plan.candidates, key=lambda item: (item.p, -item.rank))
    return candidate.p, candidate.body_name


def build_arrival_summary(
    snapshot: JournalSnapshot,
    history: FeedbackHistory,
    report: LabelReport,
) -> ArrivalSummary | None:
    """Summarise the current system, or ``None`` when the journal has no system."""
    name = snapshot.system.strip()
    system_id64 = snapshot.system_id64
    if not name and not system_id64:
        return None

    visits = [
        visit
        for visit in history.visits
        if _same_system(visit, system_id64, name)
    ]
    visit = _latest(visits)
    if visit is not None:
        system_id64 = system_id64 or visit.system_id64
        name = name or visit.system_name

    if visit is not None:
        plan = _plan_for_visit(history, visit)
    else:
        plan = history.plan_for(system_id64, name, before=snapshot.updated_at)

    labels = (
        tuple(
            label
            for label in report.labels
            if visit is not None and visit.visit_id in label.visit_ids
        )
        if visit is not None
        else ()
    )
    positives = sum(1 for label in labels if label.label == LABEL_POSITIVE)
    negatives = sum(1 for label in labels if label.label == LABEL_NEGATIVE)
    contradictions = sum(1 for label in labels if label.contradiction)

    if visit is not None:
        coverage = visit.coverage
        dss = coverage["dss"]
        finds = positives if labels else coverage["analysed"]
        planned = visit.candidates or (len(plan.candidates) if plan else 0)
    else:
        dss = sum(
            1
            for body in snapshot.dss_bodies
            if (system_id64 and body.system_id64 == system_id64)
            or (
                not system_id64
                and _fold(body.system_name) == _fold(snapshot.system)
            )
        )
        finds = sum(
            1
            for scan in snapshot.organic_targets
            if (system_id64 and scan.system_id64 == system_id64)
            or (
                not system_id64
                and _fold(scan.system_name) == _fold(snapshot.system)
            )
        )
        planned = len(plan.candidates) if plan else 0

    best_probability, best_body = _best(plan) if plan is not None else (None, "")
    note = ""
    if visit is None:
        note = "В журнале ещё нет визита в эту систему"
    elif plan is None:
        note = "Плана на момент прилёта не было — сравнивать не с чем"

    advice = advice_for_visit(visit)

    return ArrivalSummary(
        system_id64=system_id64,
        system_name=name,
        visit_id=visit.visit_id if visit is not None else "",
        arrived_at=visit.arrived_at if visit is not None else "",
        plan_id=plan.plan_id if plan is not None else "",
        plan_created_at=plan.created_at if plan is not None else "",
        planned=planned,
        best_probability=best_probability,
        best_body=best_body,
        dss=dss,
        finds=finds,
        positives=positives,
        negatives=negatives,
        unknown=max(0, len(labels) - positives - negatives),
        contradictions=contradictions,
        plan_missing=visit is not None and plan is None,
        note=note,
        advice=advice,
    )


__all__ = ["ArrivalSummary", "build_arrival_summary"]

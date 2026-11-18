"""L-5: pick a body worth checking for the model, not just for the trip.

The commander flies where the model points, so the labels come from the model's
own short list.  That is selection bias, not a random sample.  An honest
learning loop therefore asks for two things before it trusts a refit:

* a **verification stop** -- one extra system, kept outside the main route,
  where the current model is least sure or disagrees with the hand prior;
* a **bias report** (see :mod:`stratum_desktop.bias`) that says how far the
  labelled rows are from the rows the model offered.

The verification stop never reorders the main route.  The planner attaches it
to :class:`~stratum_desktop.planner.RoutePlan` as a separate field, so the
strict ``min_jumps`` walk and every displayed percentage stay exactly what they
were.  A commander who does not enable training mode never sees one.
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from typing import TYPE_CHECKING, Collection, Sequence

from . import filter as predicate
from .galaxy import Body, SystemRef
from .model import PriorScorer, Scorer

if TYPE_CHECKING:
    from .planner import BodyScore, SystemCandidates

#: ``p`` inside this band counts as "the model is not sure".
UNCERTAIN_LOW = 0.35
UNCERTAIN_HIGH = 0.65

#: Binary entropy above this value is high enough to mention separately.
HIGH_ENTROPY = 0.85

#: Prior and learned model differ by at least this much -- a cheap sign that the
#: body type is badly described by one of them.
DIVERGENCE_MIN = 0.15

#: A system is only suggested when its best body clears this score.  Otherwise
#: the honest answer is "no verification stop", not a detour with no lesson.
MIN_VERIFICATION_SCORE = 0.18

_EXTENDED = frozenset(name.casefold() for name in predicate.EXTENDED_ATMOSPHERES)


def binary_entropy(probability: float) -> float:
    """Entropy of a Bernoulli variable, in bits, clamped to ``[0, 1]``."""
    p = min(max(float(probability), 0.0), 1.0)
    if p <= 0.0 or p >= 1.0:
        return 0.0
    return min(1.0, -p * math.log2(p) - (1.0 - p) * math.log2(1.0 - p))


@dataclass(frozen=True, slots=True)
class ActiveBody:
    """One body and the reasons it is worth a second look."""

    body: Body
    probability: float
    prior: float
    entropy: float
    divergence: float
    score: float
    reasons: tuple[str, ...]

    @property
    def body_name(self) -> str:
        return self.body.name

    @property
    def near_threshold(self) -> bool:
        return UNCERTAIN_LOW <= self.probability <= UNCERTAIN_HIGH


@dataclass(frozen=True, slots=True)
class VerificationStop:
    """An extra system, clearly outside the main route."""

    system: SystemRef
    bodies: tuple[ActiveBody, ...]
    score: float
    #: The scored system itself, kept for snapshots and the route table.
    candidates: SystemCandidates

    @property
    def best(self) -> ActiveBody:
        return self.bodies[0]

    @property
    def reasons(self) -> tuple[str, ...]:
        return self.best.reasons


def active_body(
    scored: BodyScore,
    scorer: Scorer,
    *,
    prior: PriorScorer | None = None,
    labelled_system: bool = False,
) -> ActiveBody:
    """Score one candidate by uncertainty, divergence and coverage.

    ``labelled_system`` means the history already has a decided label for this
    system.  The function is deliberately independent of the label *value*: a
    body that was checked is not interesting just because it was a find.
    """
    body = scored.body
    probability = min(max(float(scored.probability), 0.0), 1.0)
    prior_scorer = prior or PriorScorer()
    prior_probability = min(max(prior_scorer.probability(body), 0.0), 1.0)
    entropy = binary_entropy(probability)
    divergence = (
        abs(probability - prior_probability)
        if getattr(scorer, "kind", "prior") != "prior"
        else 0.0
    )

    reasons: list[str] = []
    score = 0.0
    if UNCERTAIN_LOW <= probability <= UNCERTAIN_HIGH:
        reasons.append("вероятность у порога")
        score += 0.45
    if entropy >= HIGH_ENTROPY:
        reasons.append(f"высокая неопределённость ({entropy:.2f})")
        score += 0.20 * entropy
    if divergence >= DIVERGENCE_MIN:
        reasons.append(f"расхождение с приором {divergence:.0%}")
        score += min(0.35, divergence)
    if not labelled_system:
        reasons.append("в системе ещё нет проверенных меток")
        score += 0.10
    atmosphere = predicate.normalise_atmosphere(body.atmosphere)
    if atmosphere.casefold() in _EXTENDED:
        reasons.append("редкая ветка атмосферы")
        score += 0.08

    return ActiveBody(
        body=body,
        probability=probability,
        prior=prior_probability,
        entropy=entropy,
        divergence=divergence,
        score=score,
        reasons=tuple(reasons),
    )


def choose_verification_stop(
    systems: Sequence[SystemCandidates],
    scorer: Scorer,
    *,
    exclude_ids: Collection[int] = (),
    labelled_systems: Collection[int] = (),
    prior: PriorScorer | None = None,
) -> VerificationStop | None:
    """The best spare system to visit for the model.

    ``systems`` is expected to hold candidates *outside* the main route; the
    planner passes the ranked tail it did not choose.  ``exclude_ids`` is a
    second guard, so a caller can never turn a main stop into a "verification"
    stop by accident.
    """
    blocked = set(exclude_ids)
    covered = set(labelled_systems)
    prior_scorer = prior or PriorScorer()
    best: VerificationStop | None = None
    for item in systems:
        if item.system.id64 in blocked or not item.bodies:
            continue
        bodies = tuple(
            sorted(
                (
                    active_body(
                        scored,
                        scorer,
                        prior=prior_scorer,
                        labelled_system=item.system.id64 in covered,
                    )
                    for scored in item.bodies
                ),
                key=lambda candidate: (
                    -candidate.score,
                    -candidate.probability,
                    candidate.body_name.casefold(),
                ),
            )
        )
        if not bodies:
            continue
        stop = VerificationStop(
            system=item.system,
            bodies=bodies,
            score=bodies[0].score,
            candidates=item,
        )
        if best is None or (
            stop.score,
            -stop.system.id64,
        ) > (
            best.score,
            -best.system.id64,
        ):
            best = stop
    if best is None or best.score < MIN_VERIFICATION_SCORE:
        return None
    return best


def labelled_system_ids(labels: object) -> set[int]:
    """Decided systems from a ``LabelReport``-shaped object.

    Kept here so callers do not import labeling constants just to build the
    ``labelled_systems`` set.  Unknown, censored and excluded labels do not
    count: they did not teach the model anything about the system.
    """
    items = getattr(labels, "labels", ())
    result: set[int] = set()
    for item in items:
        if (
            getattr(item, "label", "") in {"positive", "negative"}
            and getattr(item, "system_id64", 0) > 0
        ):
            result.add(int(item.system_id64))
    return result


__all__ = [
    "ActiveBody",
    "DIVERGENCE_MIN",
    "HIGH_ENTROPY",
    "MIN_VERIFICATION_SCORE",
    "UNCERTAIN_HIGH",
    "UNCERTAIN_LOW",
    "VerificationStop",
    "active_body",
    "binary_entropy",
    "choose_verification_stop",
    "labelled_system_ids",
]

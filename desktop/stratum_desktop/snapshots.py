"""Freeze what the route screen offered, before the commander flies it.

A plan snapshot is the only honest source of pre-visit features.  The galaxy
catalogue might change later, the model will certainly change later, and a body
record filled in after a scan would leak the answer.  Therefore the vector is
captured here, once, and stored with the plan.
"""

from __future__ import annotations

from datetime import UTC, datetime

from .feedback import PlanCandidate, PlanSnapshot
from .model import FEATURES_VERSION, LogisticScorer, Scorer, extract_features
from .planner import RoutePlan, SystemCandidates


def model_version(scorer: Scorer) -> str:
    """Stable short id of the model that produced the displayed percentages."""
    if isinstance(scorer, LogisticScorer):
        digest = scorer.dataset_hash[:10] or "n/a"
        return f"learned:v{scorer.version}:{digest}"
    return "prior:v1"


def snapshot_plans(
    plan: RoutePlan,
    results: list[SystemCandidates],
    scorer: Scorer,
    *,
    created_at: str = "",
) -> list[PlanSnapshot]:
    """One snapshot per displayed system, with frozen candidate vectors."""
    stamp = created_at.strip() or datetime.now(UTC).isoformat(timespec="seconds")
    objective = "tour" if getattr(plan, "tour", False) else "min_jumps"
    version = model_version(scorer)
    snapshots: list[PlanSnapshot] = []
    for system in results:
        candidates: list[PlanCandidate] = []
        for rank, scored in enumerate(system.bodies, start=1):
            if not scored.body.name.strip():
                continue
            probability = min(max(scored.probability, 0.0), 1.0)
            candidates.append(
                PlanCandidate(
                    body_name=scored.body.name,
                    p=probability,
                    rank=rank,
                    gate="pass",
                    # Journal ``BodyID`` is a small per-system index, not the
                    # Spansh body id64.  Matching by name avoids a false join.
                    body_id=0,
                    features=extract_features(scored.body),
                )
            )
        if not candidates:
            continue
        snapshots.append(
            PlanSnapshot(
                system_id64=system.system.id64,
                system_name=system.system.name,
                created_at=stamp,
                objective=objective,
                model_version=version,
                features_version=FEATURES_VERSION,
                candidates=tuple(candidates),
            )
        )
    return snapshots


__all__ = ["model_version", "snapshot_plans"]

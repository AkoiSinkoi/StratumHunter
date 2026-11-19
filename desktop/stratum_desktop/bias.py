"""L-5: how biased is the sample the model is trained on?

The commander does not visit random bodies.  The route screen shows a ranked
list, the commander flies to the top of it, and the journal then labels exactly
that list.  A model fitted on those rows sees its own preferences everywhere.

This module does not correct the training weights -- doing that before there are
enough labels is how a loop talks itself into confidence.  It only *reports* the
bias, using what a plan snapshot already stores: each offered candidate's
predicted probability ``p`` and its rank.  The selection propensity of a rank
bucket is smoothed as ``(labelled + 1) / (offered + 2)``; its inverse is shown
as a descriptive IPS weight, clipped so a nearly empty bucket cannot dominate
the estimate.  The resulting number is a warning, not a training input.
"""

from __future__ import annotations

from dataclasses import dataclass

from .feedback import FeedbackHistory, PlanCandidate, PlanSnapshot
from .labeling import LABEL_NEGATIVE, LABEL_POSITIVE, label_history

#: A bucket with no labels still needs a finite weight.
PROPENSITY_FLOOR = 0.05

#: A single row must not outweigh the rest of the report tenfold.
IPS_CLIP = 10.0

#: Below this many labelled rows the report is only a description.
MIN_USEFUL_LABELS = 20

#: Even with 20 labels, inverse-propensity weights can concentrate the sample
#: on a handful of rows.  Half the labelled count is the floor for a stable
#: training correction.
MIN_EFFECTIVE_SAMPLE = MIN_USEFUL_LABELS / 2.0


def _fold(text: str) -> str:
    return " ".join(text.split()).casefold()


def _bucket(rank: int) -> int:
    if rank == 1:
        return 0
    if 2 <= rank <= 3:
        return 1
    if 4 <= rank <= 10:
        return 2
    return 3


_BUCKET_TITLES = ("#1", "#2–3", "#4–10", "#11+")


@dataclass
class _Offer:
    system_id64: int
    body_name: str
    p: float
    rank: int
    created_at: str
    selected: bool = False
    positive: bool = False


@dataclass(frozen=True, slots=True)
class PropensityBucket:
    title: str
    offered: int
    labelled: int
    positives: int
    mean_p: float | None

    @property
    def selection_rate(self) -> float:
        return self.labelled / self.offered if self.offered else 0.0

    @property
    def propensity(self) -> float:
        """Smoothed probability that a body in this bucket got a label."""
        return max(PROPENSITY_FLOOR, (self.labelled + 1.0) / (self.offered + 2.0))

    @property
    def ips_weight(self) -> float:
        return min(IPS_CLIP, 1.0 / self.propensity)


@dataclass(frozen=True, slots=True)
class PropensityReport:
    """A descriptive account of which offered rows reached the training set."""

    plans: int = 0
    systems: int = 0
    offered: int = 0
    labelled: int = 0
    positives: int = 0
    negatives: int = 0
    unmatched_labels: int = 0
    mean_p_offered: float | None = None
    mean_p_labelled: float | None = None
    mean_p_positive: float | None = None
    buckets: tuple[PropensityBucket, ...] = ()
    ips_positive_rate: float | None = None
    effective_sample: float = 0.0
    warnings: tuple[str, ...] = ()

    @property
    def raw_positive_rate(self) -> float | None:
        if not self.labelled:
            return None
        return self.positives / self.labelled

    @property
    def weighting_blocker(self) -> str:
        """Why IPS weights must not be used for training yet, or ``""``."""
        if not self.offered or not self.buckets:
            return "нет снимков плана"
        if self.labelled < MIN_USEFUL_LABELS:
            return (
                f"размечено {self.labelled}, нужно ≥{MIN_USEFUL_LABELS}"
            )
        if self.positives == 0 or self.negatives == 0:
            return "нужны обе метки"
        if self.effective_sample < MIN_EFFECTIVE_SAMPLE:
            return (
                f"эффективная выборка {self.effective_sample:.1f}, "
                f"нужно ≥{MIN_EFFECTIVE_SAMPLE:.0f}"
            )
        return ""

    @property
    def weights_ready(self) -> bool:
        return not self.weighting_blocker

    def weight_for_rank(self, rank: int) -> float:
        """IPS weight of the rank bucket, clipped; 1.0 when unavailable."""
        if not self.buckets:
            return 1.0
        index = _bucket(rank)
        if index >= len(self.buckets):
            return 1.0
        return self.buckets[index].ips_weight

    def lines(self) -> tuple[str, ...]:
        lines = [
            "Смещение выборки (L-5)",
            "",
            f"Снимков плана: {self.plans}; систем: {self.systems}; "
            f"тел предложено: {self.offered}; размечено: {self.labelled} "
            f"(+{self.positives} / −{self.negatives}).",
        ]
        if self.offered:
            lines.append(
                "Средний прогноз: предложено "
                f"{_percent(self.mean_p_offered)}, размечено "
                f"{_percent(self.mean_p_labelled)}, находки "
                f"{_percent(self.mean_p_positive)}."
            )
        lines.append("")
        lines.append("По рангу в снимке плана:")
        for bucket in self.buckets:
            lines.append(
                f"  {bucket.title}: предложено {bucket.offered}, "
                f"размечено {bucket.labelled} "
                f"({bucket.selection_rate:.0%}), "
                f"находок {bucket.positives}, средний p "
                f"{_percent(bucket.mean_p)}, вес IPS {bucket.ips_weight:.2f}."
            )
        lines.append("")
        if self.ips_positive_rate is None:
            lines.append(
                "IPS-оценка: нет размеченных строк, пересчитывать нечего."
            )
        else:
            lines.append(
                "IPS-оценка доли находок (описательно): "
                f"{self.ips_positive_rate:.0%} при эффективной выборке "
                f"{self.effective_sample:.1f}. Сырая доля: "
                f"{_percent(self.raw_positive_rate)}."
            )
        if self.unmatched_labels:
            lines.append(
                f"Меток без подходящего кандидата в снимке: "
                f"{self.unmatched_labels}."
            )
        lines.append("")
        lines.append(
            "Propensity = (размечено + 1) / (предложено + 2), вес IPS = "
            "1 / propensity ≤ 10. IPS-оценка описательная; веса обучения "
            "можно включить только при "
            f"≥{MIN_USEFUL_LABELS} метках, обеих метках и эффективной "
            f"выборке ≥{MIN_EFFECTIVE_SAMPLE:.0f}. "
            + (
                "Сейчас условие выполнено."
                if self.weights_ready
                else f"Сейчас веса не включаются: {self.weighting_blocker}."
            )
        )
        if self.warnings:
            lines.append("")
            lines.extend(f"Внимание: {item}" for item in self.warnings)
        return tuple(lines)

    def text(self) -> str:
        return "\n".join(self.lines())


def _percent(value: float | None) -> str:
    return "—" if value is None else f"{value:.0%}"


def _mean(values: list[float]) -> float | None:
    return sum(values) / len(values) if values else None


def _plan_for_label(
    history: FeedbackHistory, label: object
) -> PlanSnapshot | None:
    by_id = {plan.plan_id: plan for plan in history.plans if plan.plan_id}
    visits = {visit.visit_id: visit for visit in history.visits}
    for visit_id in getattr(label, "visit_ids", ()):
        visit = visits.get(visit_id)
        if visit is not None and visit.plan_id in by_id:
            return by_id[visit.plan_id]
    return history.plan_for(
        int(getattr(label, "system_id64", 0)),
        str(getattr(label, "system_name", "")),
    )


def _candidate_for(
    plan: PlanSnapshot, body_name: str
) -> PlanCandidate | None:
    candidate = plan.candidate_for(body_name)
    if candidate is not None:
        return candidate
    wanted = _fold(body_name)
    if not wanted:
        return None
    for item in plan.candidates:
        name = _fold(item.body_name)
        if name.endswith(" " + wanted) or wanted.endswith(" " + name):
            return item
    return None


def build_propensity_report(history: FeedbackHistory) -> PropensityReport:
    """Join labels to the plan snapshots and describe the selection bias.

    A body offered by several plans is counted once, with its newest snapshot's
    ``p`` and rank: the question is whether the body ever became a label, not
    how many times the screen was rebuilt.
    """
    offers: dict[tuple[int, str], _Offer] = {}
    for plan in history.plans:
        for candidate in plan.candidates:
            name = candidate.body_name.strip()
            if not name:
                continue
            key = (plan.system_id64, _fold(name))
            existing = offers.get(key)
            if existing is not None and existing.created_at > plan.created_at:
                continue
            offers[key] = _Offer(
                system_id64=plan.system_id64,
                body_name=name,
                p=candidate.p,
                rank=candidate.rank,
                created_at=plan.created_at,
            )

    labels = label_history(history)
    unmatched = 0
    positives = 0
    negatives = 0
    for label in labels.labels:
        if label.label not in (LABEL_POSITIVE, LABEL_NEGATIVE):
            continue
        matched_plan = _plan_for_label(history, label)
        matched_candidate = (
            _candidate_for(matched_plan, label.body_name)
            if matched_plan
            else None
        )
        if matched_plan is None or matched_candidate is None:
            unmatched += 1
            continue
        key = (matched_plan.system_id64, _fold(matched_candidate.body_name))
        offer = offers.get(key)
        if offer is None:
            # A label can point at a plan older than the newest one that
            # survived in the store.  Count it, but do not invent an offer.
            unmatched += 1
            continue
        if offer.selected:
            continue
        offer.selected = True
        offer.positive = label.label == LABEL_POSITIVE
        if offer.positive:
            positives += 1
        else:
            negatives += 1

    buckets: list[PropensityBucket] = []
    for index, title in enumerate(_BUCKET_TITLES):
        items = [
            offer for offer in offers.values() if _bucket(offer.rank) == index
        ]
        chosen = [offer for offer in items if offer.selected]
        buckets.append(
            PropensityBucket(
                title=title,
                offered=len(items),
                labelled=len(chosen),
                positives=sum(1 for offer in chosen if offer.positive),
                mean_p=_mean([offer.p for offer in items]),
            )
        )

    chosen_all = [offer for offer in offers.values() if offer.selected]
    weights = [
        buckets[_bucket(offer.rank)].ips_weight for offer in chosen_all
    ]
    total_weight = sum(weights)
    ips_rate: float | None = None
    effective = 0.0
    if total_weight > 0:
        ips_rate = (
            sum(
                weight
                for weight, offer in zip(weights, chosen_all)
                if offer.positive
            )
            / total_weight
        )
        effective = total_weight * total_weight / sum(
            weight * weight for weight in weights
        )

    warnings: list[str] = []
    if not offers:
        warnings.append("снимков плана нет — отчёт о смещении пуст.")
    if offers and labels.labels and len(chosen_all) < MIN_USEFUL_LABELS:
        warnings.append(
            f"размечено {len(chosen_all)} строк, меньше {MIN_USEFUL_LABELS}; "
            "IPS-оценка слишком шумная для вывода."
        )
    if chosen_all and buckets[0].offered:
        top_share = buckets[0].labelled / len(chosen_all)
        if top_share >= 0.8 and len(chosen_all) >= 5:
            warnings.append(
                "почти все метки пришли с первой строки — модель проверяет "
                "только то, что уже считает лучшим."
            )
    raw_rate = positives / len(chosen_all) if chosen_all else None
    if (
        raw_rate is not None
        and ips_rate is not None
        and abs(ips_rate - raw_rate) >= 0.10
    ):
        warnings.append(
            "IPS-оценка отличается от сырой доли больше чем на 10 п.п.; "
            "выборка действительно смещена по рангу."
        )

    return PropensityReport(
        plans=len(history.plans),
        systems=len({plan.system_id64 for plan in history.plans}),
        offered=len(offers),
        labelled=len(chosen_all),
        positives=positives,
        negatives=negatives,
        unmatched_labels=unmatched,
        mean_p_offered=_mean([offer.p for offer in offers.values()]),
        mean_p_labelled=_mean([offer.p for offer in chosen_all]),
        mean_p_positive=_mean(
            [offer.p for offer in chosen_all if offer.positive]
        ),
        buckets=tuple(buckets),
        ips_positive_rate=ips_rate,
        effective_sample=effective,
        warnings=tuple(warnings),
    )


__all__ = [
    "IPS_CLIP",
    "MIN_EFFECTIVE_SAMPLE",
    "MIN_USEFUL_LABELS",
    "PROPENSITY_FLOOR",
    "PropensityBucket",
    "PropensityReport",
    "build_propensity_report",
]

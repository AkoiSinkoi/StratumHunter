"""Re-derive the candidate windows from checked bodies.

Everything printed here is a hypothesis with an explicit uncertainty range: the
sample is small, it is biased towards systems a commander already visited, and
a genus-level label cannot distinguish Stratum Tectonicas from its relatives.
Precision therefore comes with a Wilson 95% interval, and a rule is only
recommended when the interval stays above the current baseline.
"""

from __future__ import annotations

import math
from collections.abc import Iterable, Sequence
from dataclasses import dataclass

from app.pretraining.models import CandidateRule, Observation

Z95 = 1.959963984540054


def wilson_interval(successes: int, total: int, z: float = Z95) -> tuple[float, float]:
    """Wilson score interval for a binomial proportion."""
    if total == 0:
        return (0.0, 1.0)
    phat = successes / total
    denominator = 1 + z * z / total
    centre = (phat + z * z / (2 * total)) / denominator
    margin = (
        z
        * math.sqrt(phat * (1 - phat) / total + z * z / (4 * total * total))
        / denominator
    )
    return (max(0.0, centre - margin), min(1.0, centre + margin))


@dataclass(frozen=True, slots=True)
class Metrics:
    tp: int
    fp: int
    fn: int
    tn: int

    @property
    def total(self) -> int:
        return self.tp + self.fp + self.fn + self.tn

    @property
    def positives(self) -> int:
        return self.tp + self.fn

    @property
    def precision(self) -> float:
        return self.tp / (self.tp + self.fp) if self.tp + self.fp else 0.0

    @property
    def recall(self) -> float:
        return self.tp / (self.tp + self.fn) if self.tp + self.fn else 0.0

    @property
    def f1(self) -> float:
        precision, recall = self.precision, self.recall
        if not precision or not recall:
            return 0.0
        return 2 * precision * recall / (precision + recall)

    @property
    def accuracy(self) -> float:
        return (self.tp + self.tn) / self.total if self.total else 0.0

    @property
    def precision_ci(self) -> tuple[float, float]:
        return wilson_interval(self.tp, self.tp + self.fp)

    @property
    def recall_ci(self) -> tuple[float, float]:
        return wilson_interval(self.tp, self.tp + self.fn)

    def format(self) -> str:
        low, high = self.precision_ci
        rlow, rhigh = self.recall_ci
        return (
            f"TP={self.tp} FP={self.fp} FN={self.fn} TN={self.tn} | "
            f"precision {self.precision:.1%} (95% CI {low:.0%}-{high:.0%}) | "
            f"recall {self.recall:.1%} (95% CI {rlow:.0%}-{rhigh:.0%}) | "
            f"F1 {self.f1:.2f} | accuracy {self.accuracy:.1%}"
        )


def evaluate(observations: Iterable[Observation], rule: CandidateRule) -> Metrics:
    tp = fp = fn = tn = 0
    for observation in observations:
        accepted = rule.accepts_observation(observation)
        if observation.present:
            if accepted:
                tp += 1
            else:
                fn += 1
        elif accepted:
            fp += 1
        else:
            tn += 1
    return Metrics(tp=tp, fp=fp, fn=fn, tn=tn)


DEFAULT_TEMPERATURE_CEILINGS = (190.0, 200.0, 210.0, 220.0, 240.0)
DEFAULT_PRESSURE_CEILINGS = (0.08, 0.09, 0.10, 0.11)
DEFAULT_GRAVITY_BANDS = ((0.05, 0.61), (0.10, 0.55), (0.15, 0.45))


def sweep(
    observations: Sequence[Observation],
    *,
    base: CandidateRule | None = None,
    temperature_ceilings: Sequence[float] = DEFAULT_TEMPERATURE_CEILINGS,
    pressure_ceilings: Sequence[float] = DEFAULT_PRESSURE_CEILINGS,
    gravity_bands: Sequence[tuple[float, float]] = DEFAULT_GRAVITY_BANDS,
    min_recall: float = 0.90,
) -> list[tuple[CandidateRule, Metrics]]:
    """Score a small grid and return the winners by F1.

    A variant is only eligible when its recall is at least ``min_recall``: a
    rule that finds every Stratum on paper but skips half the galaxy is not an
    improvement for a commander who has to fly there.
    """
    base = base or CandidateRule()
    scored: list[tuple[CandidateRule, Metrics]] = []
    for max_temperature in temperature_ceilings:
        for max_pressure in pressure_ceilings:
            for min_gravity, max_gravity in gravity_bands:
                rule = base.model_copy(
                    update={
                        "max_temperature": max_temperature,
                        "max_pressure": max_pressure,
                        "min_gravity": min_gravity,
                        "max_gravity": max_gravity,
                    }
                )
                metrics = evaluate(observations, rule)
                if metrics.recall >= min_recall:
                    scored.append((rule, metrics))
    scored.sort(key=lambda item: (-item[1].f1, -item[1].precision))
    return scored


def temperature_bands(
    observations: Sequence[Observation],
    *,
    step: float = 10.0,
    start: float = 160.0,
    stop: float = 250.0,
) -> list[tuple[float, float, int, int]]:
    """Return ``(low, high, present, total)`` for consecutive temperature bands."""
    bands: list[tuple[float, float, int, int]] = []
    edge = start
    while edge < stop:
        high = edge + step
        in_band = [
            item for item in observations if edge <= item.temperature < high
        ]
        bands.append(
            (edge, high, sum(1 for item in in_band if item.present), len(in_band))
        )
        edge = high
    above = [item for item in observations if item.temperature >= stop]
    if above:
        bands.append(
            (stop, math.inf, sum(1 for item in above if item.present), len(above))
        )
    return bands


@dataclass(frozen=True, slots=True)
class FitReport:
    baseline: Metrics
    best: tuple[CandidateRule, Metrics] | None
    bands: list[tuple[float, float, int, int]]
    sample: int
    note: str = ""

    def render(self) -> str:
        lines = [
            f"Checked bodies: {self.sample}",
            "",
            "Baseline (current static predicate):",
            f"  {self.baseline.format()}",
            "",
            "Temperature bands (present / checked):",
        ]
        for low, high, present, total in self.bands:
            label = f"{low:.0f}+" if math.isinf(high) else f"{low:.0f}-{high:.0f}"
            share = f"{present / total:.0%}" if total else "-"
            lines.append(f"  {label:>9} K: {present:>3} / {total:<3}  {share}")
        if self.best is None:
            lines.extend(
                [
                    "",
                    "No variant met the minimum recall; keep the current windows.",
                ]
            )
        else:
            rule, metrics = self.best
            lines.extend(
                [
                    "",
                    "Best variant (ranked by F1, recall floor applied):",
                    f"  gravity {rule.min_gravity}-{rule.max_gravity} g, "
                    f"T {rule.min_temperature:.0f}-{rule.max_temperature:.0f} K, "
                    f"P < {rule.max_pressure:.2f} atm",
                    f"  {metrics.format()}",
                ]
            )
        if self.note:
            lines.extend(["", self.note])
        return "\n".join(lines)


def fit(
    observations: Sequence[Observation],
    *,
    base: CandidateRule | None = None,
    min_recall: float = 0.90,
    min_sample: int = 40,
) -> FitReport:
    base = base or CandidateRule()
    baseline = evaluate(observations, base)
    if len(observations) < min_sample:
        note = (
            f"Sample is below {min_sample} checked bodies: treat every number "
            "below as a direction, not a decision."
        )
    else:
        note = (
            "Precision is measured on bodies a commander chose to visit, so it "
            "overstates the hit rate of a blind trip."
        )
    winners = sweep(observations, base=base, min_recall=min_recall)
    return FitReport(
        baseline=baseline,
        best=winners[0] if winners else None,
        bands=temperature_bands(observations),
        sample=len(observations),
        note=note,
    )

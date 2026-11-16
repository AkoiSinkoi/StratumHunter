"""The trainable scorer that turns body data into a probability.

Two implementations sit behind the same :class:`Scorer` protocol:

``PriorScorer``
    A hand-written soft version of the candidate window.  It is not calibrated
    and the app says so; it exists so a fresh install can rank bodies instead
    of showing a constant 50%.

``LogisticScorer``
    Logistic regression ``p = sigmoid(w . x + b)`` fitted by IRLS with a ridge
    penalty.  This is what the "Донастроить" button updates.

Why logistic and not a perceptron: a perceptron outputs 0/1 and has no notion of
confidence.  The linear score is the same, but the sigmoid gives a probability
that can be calibrated, compared against a base rate, and reported with an
interval.  The model is deliberately linear: the sample supports roughly a
dozen parameters, not a neural network.

Every number the app shows is a hypothesis.  ``LogisticScorer`` therefore keeps
its training metrics (out-of-fold AUC, Brier score) next to the weights.
"""

from __future__ import annotations

import hashlib
import json
import math
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any, Protocol

from . import filter as predicate
from .galaxy import Body

#: Feature order is part of the model file format: never reorder, only append.
FEATURE_NAMES: tuple[str, ...] = (
    "bias",
    "log_g",
    "log_p",
    "t_centre",
    "t_hot",
    "t_cold",
    "atm_ammonia",
    "atm_co2",
    "atm_so2",
    "atm_other",
    "log_radius",
    "has_radius",
    "log_mass",
    "has_mass",
    "tidal_lock",
    "has_volcanism",
    "terraformed",
)

# Samples below these floors are not enough to claim a fitted model: the app
# keeps the prior instead of publishing numbers nobody should trust.
MIN_POSITIVES = 30
MIN_NEGATIVES = 12

#: Ridge strength.  Small dataset, a dozen parameters -- without this the fit
#: separates the classes perfectly and the weights explode.
DEFAULT_L2 = 2.0


@dataclass(frozen=True, slots=True)
class TrainingRow:
    features: tuple[float, ...]
    label: int
    group: int


def extract_features(body: Body) -> tuple[float, ...]:
    """Turn a body into the fixed-length vector the model consumes.

    Everything here is known *before* the trip: no scan results, no biology
    counts, no mapping value.  Using a post-scan field would leak the answer.
    """
    gravity = body.gravity or 0.0
    pressure = body.pressure or 0.0
    temperature = body.temperature or 0.0

    atmosphere = predicate.normalise_atmosphere(body.atmosphere)
    atm = atmosphere.casefold()
    atm_ammonia = 1.0 if atm == "thin ammonia" else 0.0
    atm_co2 = 1.0 if atm == "thin carbon dioxide" else 0.0
    atm_so2 = 1.0 if atm == "thin sulphur dioxide" else 0.0
    atm_other = 1.0 if (atm_ammonia + atm_co2 + atm_so2) == 0.0 else 0.0

    radius = body.radius
    mass = body.earth_masses
    volcanism = (body.volcanism or "").strip().casefold()
    has_volcanism = 1.0 if volcanism and volcanism != "no volcanism" else 0.0

    return (
        1.0,                                            # bias
        math.log10(gravity) if gravity > 0 else -1.5,    # log_g
        math.log10(max(pressure, 1e-6)),                # log_p
        (temperature - 200.0) / 40.0,                   # t_centre
        max(0.0, temperature - 200.0) / 40.0,           # t_hot
        max(0.0, 165.0 - temperature) / 40.0,           # t_cold
        atm_ammonia,
        atm_co2,
        atm_so2,
        atm_other,
        math.log10(radius / 1000.0) if radius and radius > 0 else 0.0,
        1.0 if radius and radius > 0 else 0.0,
        math.log10(max(mass, 1e-6)) if mass and mass > 0 else 0.0,
        1.0 if mass and mass > 0 else 0.0,
        1.0 if body.tidally_locked else 0.0,
        has_volcanism,
        1.0 if body.terraformable else 0.0,
    )


class Scorer(Protocol):
    @property
    def kind(self) -> str: ...

    def probability(self, body: Body) -> float: ...


# --------------------------------------------------------------------------- #
# Prior: a soft version of the static window
# --------------------------------------------------------------------------- #


def _membership(value: float, low: float, high: float, soft_low: float, soft_high: float) -> float:
    """1 inside ``[low, high]``, linear falloff to 0 at the soft edges."""
    if low <= value <= high:
        return 1.0
    if value <= soft_low or value >= soft_high:
        return 0.0
    if value < low:
        return (value - soft_low) / (low - soft_low)
    return (soft_high - value) / (soft_high - high)


@dataclass(frozen=True, slots=True)
class PriorScorer:
    """Heuristic ranking for a fresh install.

    Weight sums to 1, so the score is bounded; the mapping to a percentage is a
    documented, deliberately conservative stretch (2% .. 92%).  Bodies outside
    the static window stay below that range.  It is *not* calibrated and the
    interface labels it "prior".
    """

    kind: str = "prior"

    def probability(self, body: Body) -> float:
        atmosphere = predicate.normalise_atmosphere(body.atmosphere)
        if not predicate.is_candidate_atmosphere(atmosphere):
            return 0.01
        if body.gravity is None or body.temperature is None or body.pressure is None:
            return 0.01

        t_score = _membership(body.temperature, 175.0, 200.0, 158.0, 248.0)
        g_score = _membership(body.gravity, 0.15, 0.45, 0.03, 0.64)
        p_score = _membership(body.pressure, 0.0, 0.05, -0.001, 0.112)

        score = 0.45 * t_score + 0.35 * g_score + 0.20 * p_score
        if predicate.is_candidate(
            atmosphere=atmosphere,
            gravity=body.gravity,
            temperature=body.temperature,
            pressure=body.pressure,
            subtype=predicate.HMC_SUBTYPE,
        ):
            return min(0.92, 0.02 + 0.90 * score)
        # Outside the gate a body is not a stop at all, so it must rank below
        # every in-gate body regardless of its partial score.
        return min(0.019, 0.002 + 0.02 * score)


# --------------------------------------------------------------------------- #
# Logistic model
# --------------------------------------------------------------------------- #


@dataclass
class ModelMetrics:
    n_positives: int = 0
    n_negatives: int = 0
    auc: float | None = None
    brier: float | None = None
    baseline_auc: float | None = None
    groups: int = 0

    def to_dict(self) -> dict[str, Any]:
        return {
            "n_positives": self.n_positives,
            "n_negatives": self.n_negatives,
            "auc": self.auc,
            "brier": self.brier,
            "baseline_auc": self.baseline_auc,
            "groups": self.groups,
        }

    @classmethod
    def from_dict(cls, payload: dict[str, Any]) -> ModelMetrics:
        return cls(
            n_positives=int(payload.get("n_positives") or 0),
            n_negatives=int(payload.get("n_negatives") or 0),
            auc=_optional_float(payload.get("auc")),
            brier=_optional_float(payload.get("brier")),
            baseline_auc=_optional_float(payload.get("baseline_auc")),
            groups=int(payload.get("groups") or 0),
        )


@dataclass
class LogisticScorer:
    weights: tuple[float, ...]
    metrics: ModelMetrics = field(default_factory=ModelMetrics)
    trained_at: str = ""
    kind: str = "learned"
    feature_names: tuple[str, ...] = FEATURE_NAMES

    def probability(self, body: Body) -> float:
        values = extract_features(body)
        score = 0.0
        for weight, value in zip(self.weights, values):
            score += weight * value
        return _sigmoid(score)

    def to_dict(self) -> dict[str, Any]:
        return {
            "kind": self.kind,
            "feature_names": list(self.feature_names),
            "weights": list(self.weights),
            "metrics": self.metrics.to_dict(),
            "trained_at": self.trained_at,
        }

    @classmethod
    def from_dict(cls, payload: dict[str, Any]) -> LogisticScorer:
        names = tuple(payload.get("feature_names") or FEATURE_NAMES)
        if names != FEATURE_NAMES:
            raise ValueError("Модель сохранена другой версией приложения")
        weights = tuple(float(value) for value in payload.get("weights") or ())
        if len(weights) != len(FEATURE_NAMES):
            raise ValueError("Повреждённый файл модели")
        return cls(
            weights=weights,
            metrics=ModelMetrics.from_dict(payload.get("metrics") or {}),
            trained_at=str(payload.get("trained_at") or ""),
        )


@dataclass
class FitResult:
    scorer: LogisticScorer | None
    metrics: ModelMetrics
    reason: str = ""

    @property
    def ok(self) -> bool:
        return self.scorer is not None


def _sigmoid(value: float) -> float:
    if value >= 0:
        return 1.0 / (1.0 + math.exp(-value))
    exponent = math.exp(value)
    return exponent / (1.0 + exponent)


def _solve(matrix: list[list[float]], vector: list[float]) -> list[float] | None:
    """Gauss-Jordan with partial pivoting; ``None`` when the system is singular."""
    size = len(vector)
    work = [row[:] + [vector[index]] for index, row in enumerate(matrix)]
    for column in range(size):
        pivot = max(range(column, size), key=lambda row: abs(work[row][column]))
        if abs(work[pivot][column]) < 1e-12:
            return None
        work[column], work[pivot] = work[pivot], work[column]
        inverse = 1.0 / work[column][column]
        for index in range(column, size + 1):
            work[column][index] *= inverse
        for row in range(size):
            if row == column:
                continue
            factor = work[row][column]
            if factor:
                for index in range(column, size + 1):
                    work[row][index] -= factor * work[column][index]
    return [work[index][size] for index in range(size)]


@dataclass(frozen=True, slots=True)
class FitOutcome:
    """Raw IRLS result, including whether it actually converged."""

    weights: tuple[float, ...]
    converged: bool
    reason: str = ""


def _objective(
    rows: list[TrainingRow], weights: list[float], l2: float
) -> float:
    """Penalised negative log-likelihood, the quantity IRLS must decrease."""
    total = 0.0
    for row in rows:
        score = sum(weight * value for weight, value in zip(weights, row.features))
        # log(1 + exp(score)), written so it cannot overflow.
        if score >= 0.0:
            total += score + math.log1p(math.exp(-score))
        else:
            total += math.log1p(math.exp(score))
        total -= row.label * score
    return total + 0.5 * l2 * sum(weight * weight for weight in weights[1:])


def _irls(
    rows: list[TrainingRow],
    *,
    l2: float = DEFAULT_L2,
    max_iter: int = 200,
    tolerance: float = 1e-9,
) -> FitOutcome:
    """IRLS fit of a ridge-penalised logistic regression.

    Convergence is decided on the penalised log-likelihood, not on the step
    length: an unpenalised gradient on separable data sends the weights off to
    infinity and the old step test never fired, so a diverging fit could still
    be returned as a model.
    """
    if not rows:
        return FitOutcome((), False, "нет данных для обучения")
    width = len(rows[0].features)
    weights = [0.0] * width
    previous: float | None = None
    converged = False
    for iteration in range(1, max_iter + 1):
        hessian = [[0.0] * width for _ in range(width)]
        gradient = [0.0] * width
        for row in rows:
            score = sum(weight * value for weight, value in zip(weights, row.features))
            probability = _sigmoid(score)
            variance = max(probability * (1.0 - probability), 1e-6)
            residual = row.label - probability
            for i in range(width):
                gradient[i] += residual * row.features[i]
                if row.features[i] == 0.0:
                    continue
                for j in range(width):
                    hessian[i][j] += variance * row.features[i] * row.features[j]
        for index in range(width):
            if index:
                # The ridge penalty belongs to the gradient as well, otherwise
                # the fixed point is the unpenalised maximum and does not exist
                # for separable samples.
                gradient[index] -= l2 * weights[index]
                hessian[index][index] += l2
            else:
                hessian[index][index] += 1e-9
        step = _solve(hessian, gradient)
        if step is None:
            return FitOutcome(
                tuple(weights),
                False,
                "система нормальных уравнений вырождена: все планеты в выборке "
                "слишком похожи, веса определить нельзя",
            )
        candidate = [weight + delta for weight, delta in zip(weights, step)]
        if not all(math.isfinite(weight) for weight in candidate):
            return FitOutcome(
                tuple(candidate),
                False,
                "веса ушли в бесконечность: выборка почти разделима, "
                "нужны пустые системы для баланса",
            )
        objective = _objective(rows, candidate, l2)
        weights = candidate
        if previous is not None:
            improvement = previous - objective
            if improvement < -1e-6:
                return FitOutcome(
                    tuple(weights),
                    False,
                    f"обучение расходится: шаг {iteration} ухудшил правдоподобие",
                )
            if abs(improvement) <= tolerance * max(1.0, abs(previous)):
                converged = True
                break
        previous = objective
    if not converged:
        return FitOutcome(
            tuple(weights),
            False,
            f"обучение не сошлось за {max_iter} шагов",
        )
    if max(abs(weight) for weight in weights) < 1e-9:
        # A model of zeros is sigmoid(0) = 0.5 everywhere: technically fitted,
        # practically useless, and it must not be published as calibrated.
        return FitOutcome(
            tuple(weights),
            False,
            "веса обнулились: признаки не различают находки и пустые планеты",
        )
    return FitOutcome(tuple(weights), True)


def fit_logistic(
    rows: list[TrainingRow],
    *,
    l2: float = DEFAULT_L2,
    max_iter: int = 200,
    tolerance: float = 1e-9,
) -> tuple[float, ...]:
    """IRLS fit of a ridge-penalised logistic regression."""
    return _irls(
        rows, l2=l2, max_iter=max_iter, tolerance=tolerance
    ).weights


def auc(scores: list[float], labels: list[int]) -> float:
    """Rank-based AUC with ties counted as half a win."""
    positives = [score for score, label in zip(scores, labels) if label]
    negatives = [score for score, label in zip(scores, labels) if not label]
    if not positives or not negatives:
        return 0.5
    total = 0.0
    for positive in positives:
        for negative in negatives:
            if positive > negative:
                total += 1.0
            elif positive == negative:
                total += 0.5
    return total / (len(positives) * len(negatives))


def brier(scores: list[float], labels: list[int]) -> float:
    if not scores:
        return 0.0
    return sum((score - label) ** 2 for score, label in zip(scores, labels)) / len(
        scores
    )


def grouped_cv(
    rows: list[TrainingRow],
    *,
    folds: int = 5,
    l2: float = DEFAULT_L2,
    min_negatives: int = MIN_NEGATIVES,
) -> tuple[float | None, float | None, int]:
    """Out-of-fold AUC/Brier, splitting by group so a system never leaks.

    Returns ``(auc, brier, group_count)``.  ``(None, None, 0)`` means the
    labelled sample cannot support cross-validation yet.
    """
    groups = sorted({row.group for row in rows})
    if len(groups) < 3:
        return None, None, len(groups)
    positives = sum(row.label for row in rows)
    negatives = len(rows) - positives
    if positives == 0 or negatives < min_negatives:
        return None, None, len(groups)
    fold_of = {group: index % folds for index, group in enumerate(groups)}
    scores: list[float] = [0.0] * len(rows)
    labels: list[int] = [row.label for row in rows]
    for fold in range(folds):
        train = [row for row in rows if fold_of[row.group] != fold]
        test_indices = [
            index for index, row in enumerate(rows) if fold_of[row.group] == fold
        ]
        if not test_indices:
            continue
        if sum(row.label for row in train) == 0 or (
            len(train) - sum(row.label for row in train) == 0
        ):
            for index in test_indices:
                scores[index] = 0.5
            continue
        weights = fit_logistic(train, l2=l2)
        for index in test_indices:
            scores[index] = _sigmoid(
                sum(
                    weight * value
                    for weight, value in zip(weights, rows[index].features)
                )
            )
    return auc(scores, labels), brier(scores, labels), len(groups)


def fit(
    rows: list[TrainingRow],
    *,
    l2: float = DEFAULT_L2,
) -> FitResult:
    """Fit the scorer, or explain why the sample is not ready."""
    positives = sum(row.label for row in rows)
    negatives = len(rows) - positives
    metrics = ModelMetrics(n_positives=positives, n_negatives=negatives)
    if positives < MIN_POSITIVES:
        return FitResult(
            scorer=None,
            metrics=metrics,
            reason=(
                f"Подтверждённых находок {positives}, нужно не меньше "
                f"{MIN_POSITIVES}."
            ),
        )
    if negatives < MIN_NEGATIVES:
        return FitResult(
            scorer=None,
            metrics=metrics,
            reason=(
                f"Проверенных систем без стратума дают {negatives} планет, "
                f"нужно не меньше {MIN_NEGATIVES}. Отметьте 0 в системах, "
                "которые вы осмотрели и нашли пустыми."
            ),
        )
    outcome = _irls(rows, l2=l2)
    if not outcome.converged:
        return FitResult(
            scorer=None,
            metrics=metrics,
            reason=f"Модель не построена: {outcome.reason}.",
        )
    weights = outcome.weights
    out_of_fold_auc, out_of_fold_brier, group_count = grouped_cv(rows, l2=l2)
    metrics.auc = out_of_fold_auc
    metrics.brier = out_of_fold_brier
    metrics.groups = group_count
    metrics.baseline_auc = grouped_prior_auc(rows, group_count)
    scorer = LogisticScorer(
        weights=weights,
        metrics=metrics,
        trained_at=datetime.now(UTC).isoformat(timespec="seconds"),
    )
    return FitResult(scorer=scorer, metrics=metrics)


def grouped_prior_auc(rows: list[TrainingRow], group_count: int) -> float | None:
    """AUC the hand-written prior would get on the same labels.

    The prior works on raw T/g/P; the training rows only carry the derived
    features, so the inverse transform is applied here.  It is a like-for-like
    number: "does the fitted model beat the heuristic on these very bodies?"
    """
    if group_count < 3:
        return None
    scores: list[float] = []
    for row in rows:
        temperature = 200.0 + 40.0 * row.features[3]
        gravity = 10 ** row.features[1]
        pressure = 10 ** row.features[2]
        t_score = _membership(temperature, 175.0, 200.0, 158.0, 248.0)
        g_score = _membership(gravity, 0.15, 0.45, 0.03, 0.64)
        p_score = _membership(pressure, 0.0, 0.05, -0.001, 0.112)
        scores.append(0.45 * t_score + 0.35 * g_score + 0.20 * p_score)
    return auc(scores, [row.label for row in rows])


def report(scorer: Scorer, *, extra: str = "") -> str:
    """Human-readable state of the model, in the language of the app."""
    lines: list[str] = []
    if isinstance(scorer, LogisticScorer):
        metrics = scorer.metrics
        lines.append("Модель: обученная логистическая регрессия")
        lines.append(
            f"Метки: {metrics.n_positives} положительных, "
            f"{metrics.n_negatives} отрицательных, систем: {metrics.groups}"
        )
        if metrics.auc is not None:
            lines.append(f"AUC вне выборки (по системам): {metrics.auc:.3f}")
        else:
            lines.append("AUC: мало данных для кросс-проверки")
        if metrics.brier is not None:
            lines.append(f"Brier: {metrics.brier:.3f}")
        if metrics.baseline_auc is not None:
            lines.append(f"AUC эвристики-приора: {metrics.baseline_auc:.3f}")
        lines.append(f"Обучена: {scorer.trained_at or 'n/a'}")
        lines.append("")
        lines.append("Веса (вклад признака в лог-шанс):")
        for name, weight in zip(scorer.feature_names, scorer.weights):
            lines.append(f"  {name:<14} {weight:+.3f}")
    else:
        lines.append("Модель: эвристический приор (не обучена)")
        lines.append(
            "Пока приложение не видело ваших результатов, оно ранжирует "
            "планеты по мягкой версии окна кандидата. Проценты здесь — "
            "приоритет, а не вероятность."
        )
    if extra:
        lines.extend(["", extra])
    lines.extend(
        [
            "",
            "Границы поиска (T, g, P, атмосфера) заданы жёстко: модель "
            "упорядочивает планеты внутри окна, но не может объявить "
            "диапазон пустым.",
        ]
    )
    return "\n".join(lines)


def fingerprint(rows: list[TrainingRow]) -> str:
    """Stable id of a training sample, used to avoid needless refits."""
    digest = hashlib.sha1()
    for row in sorted(rows, key=lambda item: (item.group, item.label, item.features)):
        digest.update(repr((row.group, row.label, row.features)).encode("utf-8"))
    return digest.hexdigest()


def _optional_float(value: Any) -> float | None:
    if value is None or isinstance(value, bool):
        return None
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def dump_model(scorer: Scorer) -> str:
    if isinstance(scorer, LogisticScorer):
        return json.dumps(scorer.to_dict(), ensure_ascii=False, indent=2)
    return json.dumps({"kind": "prior"}, ensure_ascii=False, indent=2)


__all__ = [
    "DEFAULT_L2",
    "FEATURE_NAMES",
    "FitResult",
    "LogisticScorer",
    "MIN_NEGATIVES",
    "MIN_POSITIVES",
    "ModelMetrics",
    "PriorScorer",
    "Scorer",
    "TrainingRow",
    "auc",
    "brier",
    "dump_model",
    "extract_features",
    "fit",
    "fit_logistic",
    "grouped_cv",
    "report",
]

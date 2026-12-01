"""The trainable scorer that turns body data into a probability.

Two implementations sit behind the same :class:`Scorer` protocol:

``PriorScorer``
    A hand-written soft version of the candidate window.  It is not calibrated
    and the app says so; it exists so a fresh install can rank bodies instead
    of showing a constant 50%.

``LogisticScorer``
    Logistic regression ``p = sigmoid(w . x + b)`` fitted by IRLS with a ridge
    penalty.  This is what the "Донастроить" button updates.

``Calibration``
    Optional Platt layer ``sigmoid(a * logit(p) + b)`` fitted on out-of-fold
    scores.  It is a separate, versioned artifact: when it does not improve the
    deferred Brier score, the raw model probabilities are published instead and
    the report says why.

Why logistic and not a perceptron: a perceptron outputs 0/1 and has no notion of
confidence.  The linear score is the same, but the sigmoid gives a probability
that can be calibrated, compared against a base rate, and reported with an
interval.  The model is deliberately linear: the sample supports roughly a
dozen parameters, not a neural network.

Every number the app shows is a hypothesis.  ``LogisticScorer`` therefore keeps
its training metrics (out-of-fold AUC, Brier score, ECE) next to the weights.
"""

from __future__ import annotations

import hashlib
import json
import math
from collections.abc import Sequence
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

#: Version of the frozen feature vector.  Bump it whenever ``FEATURE_NAMES``
#: or ``extract_features`` changes meaning: plans and models from another
#: version must not be silently mixed.
#:
#: 2 (2026-11-28): ``normalise_atmosphere`` now strips the journal's
#: " atmosphere" suffix and maps ``sulfur`` to ``sulphur``.  Before this, any
#: body whose atmosphere came from the game journal carried ``atm_other=1``
#: instead of its branch flag -- 175 of 206 live rows.  The numbers are the same
#: physics; the encoding is not, so old vectors cannot be mixed with new ones.
FEATURES_VERSION = 2

# Samples below these floors are not enough to claim a fitted model: the app
# keeps the prior instead of publishing numbers nobody should trust.
MIN_POSITIVES = 30
MIN_NEGATIVES = 12

#: Ridge strength.  Small dataset, a dozen parameters -- without this the fit
#: separates the classes perfectly and the weights explode.
DEFAULT_L2 = 2.0

#: Sample weights (IPS) are clipped before they are normalised to mean 1.  The
#: bias report uses the same ceiling for its descriptive weights.
SAMPLE_WEIGHT_CLIP = 10.0

#: Platt calibration is a separate artifact, versioned on its own: a model can
#: be reloaded with its calibration dropped if the format ever changes.
CALIBRATION_VERSION = 1
CALIBRATION_MIN_ROWS = 60
CALIBRATION_MIN_POSITIVES = 20

#: The calibration must earn its place: on the deferred sample it has to lower
#: the Brier score by more than rounding noise, otherwise raw scores are kept.
CALIBRATION_MIN_IMPROVEMENT = 1e-4

#: Number of equal-width bins in the reliability curve.
RELIABILITY_BINS = 5


@dataclass(frozen=True, slots=True)
class TrainingRow:
    features: tuple[float, ...]
    label: int
    group: int
    #: When the label was observed.  Seed rows are deliberately empty: they are
    #: always older than a live visit and belong to the training side of a
    #: time-based holdout.
    observed_at: str = ""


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


#: The confirmed Stratum envelope ends near 253 K; every seed positive and every
#: confirmed live find is below it.  The branch gate deliberately stays wider --
#: a 400 K carbon-dioxide world is still a legal candidate -- but above this
#: point the prior starts discounting instead of treating the body as equally
#: likely.  This is a soft ranking term, never a hard cut.
STRATUM_SOFT_CEILING = 255.0

_CARBON_BRANCHES = frozenset(
    {"Thin Carbon dioxide", "Thin Sulphur dioxide"}
)


def _temperature_penalty(temperature: float, atmosphere: str) -> float:
    """Linear discount between the observed envelope and the branch ceiling."""
    if atmosphere not in _CARBON_BRANCHES:
        return 1.0
    rule = predicate.rule_for(atmosphere, include_extended=True)
    if rule is None or not math.isfinite(rule.max_temperature):
        return 1.0
    hard = rule.max_temperature
    if temperature <= STRATUM_SOFT_CEILING:
        return 1.0
    if temperature >= hard:
        return 0.0
    return (hard - temperature) / (hard - STRATUM_SOFT_CEILING)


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
        # The scorer ranks every branch the gate can ever admit.  Whether an
        # extended branch is actually a stop is the route setting's business;
        # the probability itself must not depend on it, or the same body would
        # change its score when the commander ticks a filter box.
        if not predicate.is_candidate_atmosphere(
            atmosphere, include_extended=True
        ):
            return 0.01
        if body.gravity is None or body.temperature is None or body.pressure is None:
            return 0.01

        t_score = _membership(body.temperature, 175.0, 200.0, 158.0, 248.0)
        g_score = _membership(body.gravity, 0.15, 0.45, 0.03, 0.64)
        p_score = _membership(body.pressure, 0.0, 0.05, -0.001, 0.112)

        score = 0.45 * t_score + 0.35 * g_score + 0.20 * p_score
        penalty = _temperature_penalty(body.temperature, atmosphere)
        if predicate.is_candidate(
            atmosphere=atmosphere,
            gravity=body.gravity,
            temperature=body.temperature,
            pressure=body.pressure,
            subtype=predicate.HMC_SUBTYPE,
            include_extended=True,
        ):
            return min(0.92, 0.02 + 0.90 * score * penalty)
        # Outside the gate a body is not a stop at all, so it must rank below
        # every in-gate body regardless of its partial score.
        return min(0.019, 0.002 + 0.02 * score)

    def probability_from_features(self, features: Sequence[float]) -> float:
        """The prior applied to a frozen feature vector.

        This is needed to compare a new model against the prior on the very
        same holdout rows.  The plan stores only features, not the original
        ``Body``, so the inverse transform is used.  Plan candidates are always
        inside the atmosphere gate, which is why the branch flags can stand in
        for the atmosphere name here.
        """
        if len(features) != len(FEATURE_NAMES):
            return 0.01
        if not any(features[index] > 0.0 for index in (6, 7, 8, 9)):
            return 0.01
        temperature = 200.0 + 40.0 * features[3]
        gravity = 10 ** features[1]
        pressure = 10 ** features[2]
        t_score = _membership(temperature, 175.0, 200.0, 158.0, 248.0)
        g_score = _membership(gravity, 0.15, 0.45, 0.03, 0.64)
        p_score = _membership(pressure, 0.0, 0.05, -0.001, 0.112)
        score = 0.45 * t_score + 0.35 * g_score + 0.20 * p_score
        penalty = 1.0
        if features[7] > 0.0:
            penalty = _temperature_penalty(temperature, "Thin Carbon dioxide")
        elif features[8] > 0.0:
            penalty = _temperature_penalty(temperature, "Thin Sulphur dioxide")
        return min(0.92, 0.02 + 0.90 * score * penalty)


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
    ece: float | None = None
    calibration_note: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "n_positives": self.n_positives,
            "n_negatives": self.n_negatives,
            "auc": self.auc,
            "brier": self.brier,
            "baseline_auc": self.baseline_auc,
            "groups": self.groups,
            "ece": self.ece,
            "calibration_note": self.calibration_note,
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
            ece=_optional_float(payload.get("ece")),
            calibration_note=str(payload.get("calibration_note") or ""),
        )


@dataclass(frozen=True, slots=True)
class ReliabilityBin:
    """One bucket of the reliability curve: predicted vs observed frequency."""

    lower: float
    upper: float
    count: int
    positives: int
    mean_predicted: float
    observed: float

    def to_dict(self) -> dict[str, Any]:
        return {
            "lower": self.lower,
            "upper": self.upper,
            "count": self.count,
            "positives": self.positives,
            "mean_predicted": self.mean_predicted,
            "observed": self.observed,
        }

    @classmethod
    def from_dict(cls, payload: dict[str, Any]) -> ReliabilityBin:
        return cls(
            lower=float(payload["lower"]),
            upper=float(payload["upper"]),
            count=int(payload["count"]),
            positives=int(payload["positives"]),
            mean_predicted=float(payload["mean_predicted"]),
            observed=float(payload["observed"]),
        )


@dataclass(frozen=True, slots=True)
class Calibration:
    """Platt scaling fitted on out-of-fold scores.

    ``p_calibrated = sigmoid(slope * logit(p_raw) + intercept)``.  It is stored
    next to the weights, but is a separate artifact with its own version and
    sample fingerprint: dropping it never invalidates the model itself.
    """

    version: int
    slope: float
    intercept: float
    rows: int
    positives: int
    sample: str
    fitted_at: str
    brier_before: float
    brier_after: float
    ece_before: float
    ece_after: float
    bins: tuple[ReliabilityBin, ...]

    def apply(self, probability: float) -> float:
        return _sigmoid(self.slope * _logit(probability) + self.intercept)

    def to_dict(self) -> dict[str, Any]:
        return {
            "version": self.version,
            "slope": self.slope,
            "intercept": self.intercept,
            "rows": self.rows,
            "positives": self.positives,
            "sample": self.sample,
            "fitted_at": self.fitted_at,
            "brier_before": self.brier_before,
            "brier_after": self.brier_after,
            "ece_before": self.ece_before,
            "ece_after": self.ece_after,
            "bins": [item.to_dict() for item in self.bins],
        }

    @classmethod
    def from_dict(cls, payload: dict[str, Any]) -> Calibration:
        version = int(payload.get("version") or 0)
        if version != CALIBRATION_VERSION:
            raise ValueError("Калибровка сохранена другой версией приложения")
        return cls(
            version=version,
            slope=float(payload["slope"]),
            intercept=float(payload["intercept"]),
            rows=int(payload["rows"]),
            positives=int(payload["positives"]),
            sample=str(payload.get("sample") or ""),
            fitted_at=str(payload.get("fitted_at") or ""),
            brier_before=float(payload["brier_before"]),
            brier_after=float(payload["brier_after"]),
            ece_before=float(payload["ece_before"]),
            ece_after=float(payload["ece_after"]),
            bins=tuple(
                ReliabilityBin.from_dict(item)
                for item in payload.get("bins") or ()
            ),
        )


@dataclass
class LogisticScorer:
    weights: tuple[float, ...]
    metrics: ModelMetrics = field(default_factory=ModelMetrics)
    trained_at: str = ""
    kind: str = "learned"
    feature_names: tuple[str, ...] = FEATURE_NAMES
    calibration: Calibration | None = None
    features_version: int = FEATURES_VERSION
    dataset_hash: str = ""
    reason: str = ""
    version: int = 0
    holdout: ModelMetrics | None = None

    def raw_probability(self, body: Body) -> float:
        """The model's own sigmoid, before any calibration."""
        return self.raw_probability_from_features(extract_features(body))

    def raw_probability_from_features(self, features: Sequence[float]) -> float:
        """The uncalibrated sigmoid for an already frozen feature vector."""
        score = 0.0
        for weight, value in zip(self.weights, features):
            score += weight * value
        return _sigmoid(score)

    def probability_from_features(self, features: Sequence[float]) -> float:
        raw = self.raw_probability_from_features(features)
        if self.calibration is None:
            return raw
        return self.calibration.apply(raw)

    def probability(self, body: Body) -> float:
        raw = self.raw_probability(body)
        if self.calibration is None:
            return raw
        return self.calibration.apply(raw)

    def to_dict(self) -> dict[str, Any]:
        return {
            "kind": self.kind,
            "feature_names": list(self.feature_names),
            "features_version": self.features_version,
            "weights": list(self.weights),
            "metrics": self.metrics.to_dict(),
            "holdout": (
                self.holdout.to_dict() if self.holdout is not None else None
            ),
            "dataset_hash": self.dataset_hash,
            "version": self.version,
            "reason": self.reason,
            "trained_at": self.trained_at,
            "calibration": (
                self.calibration.to_dict()
                if self.calibration is not None
                else None
            ),
        }

    @classmethod
    def from_dict(cls, payload: dict[str, Any]) -> LogisticScorer:
        names = tuple(payload.get("feature_names") or FEATURE_NAMES)
        if names != FEATURE_NAMES:
            raise ValueError("Модель сохранена другой версией приложения")
        features_version = int(payload.get("features_version") or FEATURES_VERSION)
        if features_version != FEATURES_VERSION:
            raise ValueError("features_version: the model uses another feature version")
        weights = tuple(float(value) for value in payload.get("weights") or ())
        if len(weights) != len(FEATURE_NAMES):
            raise ValueError("Повреждённый файл модели")
        metrics = ModelMetrics.from_dict(payload.get("metrics") or {})
        calibration: Calibration | None = None
        raw_calibration = payload.get("calibration")
        if isinstance(raw_calibration, dict):
            try:
                calibration = Calibration.from_dict(raw_calibration)
            except (KeyError, TypeError, ValueError):
                # The model is still usable uncalibrated; only the extra layer
                # is dropped, and the report says so instead of hiding it.
                calibration = None
                note = "Калибровка отброшена: версия формата не поддерживается."
                metrics.calibration_note = (
                    f"{metrics.calibration_note} {note}".strip()
                )
        raw_holdout = payload.get("holdout")
        holdout = (
            ModelMetrics.from_dict(raw_holdout)
            if isinstance(raw_holdout, dict)
            else None
        )
        return cls(
            weights=weights,
            metrics=metrics,
            trained_at=str(payload.get("trained_at") or ""),
            calibration=calibration,
            features_version=features_version,
            dataset_hash=str(payload.get("dataset_hash") or ""),
            reason=str(payload.get("reason") or ""),
            version=int(payload.get("version") or 0),
            holdout=holdout,
        )


@dataclass(frozen=True, slots=True)
class EnsembleScorer:
    """A learned model blended with the hand-written prior.

    Why this exists.  Measured on the shipped corpus (docs/model-vs-prior.md):
    inside the region the model was trained on, the model alone wins outright.
    On a region it has never seen, the model loses the prior's edge and a
    blend wins:

    ==========  =========  ===========
    scenario    prior      model / 50:50
    ==========  =========  ===========
    same region 0.1859     **0.1591** model
    new region  0.2241     **0.2153** 50:50
    ==========  =========  ===========

    A player flying out of known space is in the second column, so the default
    is a blend.  ``prior_weight`` is learned on out-of-fold data, not guessed:
    it is the value that minimised Brier on the training sample.  ``0.0``
    reproduces the plain model, ``1.0`` the plain prior.
    """

    model: LogisticScorer
    prior_weight: float = 0.5
    kind: str = "ensemble"
    metrics: ModelMetrics = field(default_factory=ModelMetrics)
    holdout: ModelMetrics | None = None
    dataset_hash: str = ""
    reason: str = ""
    version: int = 0
    trained_at: str = ""
    feature_names: tuple[str, ...] = FEATURE_NAMES
    features_version: int = FEATURES_VERSION
    calibration: Calibration | None = None
    #: Brier measured for the ensemble and for each part, so the report can
    #: show whether the blend actually earned its place.
    blend_report: dict[str, float] = field(default_factory=dict)

    def __post_init__(self) -> None:
        if not 0.0 <= self.prior_weight <= 1.0:
            raise ValueError("prior_weight: ожидается от 0 до 1")

    @property
    def _prior(self) -> PriorScorer:
        return _SHARED_PRIOR

    def probability_from_features(self, features: Sequence[float]) -> float:
        """Blend in logit space: averaging probabilities would shrink the tails."""
        weight = self.prior_weight
        if weight <= 0.0:
            return self.model.probability_from_features(features)
        if weight >= 1.0:
            return self._prior.probability_from_features(features)
        learned = self.model.probability_from_features(features)
        prior = self._prior.probability_from_features(features)
        blended = (1.0 - weight) * _logit(learned) + weight * _logit(prior)
        return _sigmoid(blended)

    def probability(self, body: Body) -> float:
        return self.probability_from_features(extract_features(body))

    def to_dict(self) -> dict[str, Any]:
        return {
            "kind": self.kind,
            "model": self.model.to_dict(),
            "prior_weight": self.prior_weight,
            "metrics": self.metrics.to_dict(),
            "holdout": (
                self.holdout.to_dict() if self.holdout is not None else None
            ),
            "dataset_hash": self.dataset_hash,
            "version": self.version,
            "reason": self.reason,
            "trained_at": self.trained_at,
            "feature_names": list(self.feature_names),
            "features_version": self.features_version,
            "blend_report": dict(self.blend_report),
        }

    @classmethod
    def from_dict(cls, payload: dict[str, Any]) -> EnsembleScorer:
        raw_model = payload.get("model")
        if not isinstance(raw_model, dict):
            raise ValueError("Ансамбль без вложенной модели")
        metrics = ModelMetrics.from_dict(payload.get("metrics") or {})
        raw_holdout = payload.get("holdout")
        return cls(
            model=LogisticScorer.from_dict(raw_model),
            prior_weight=float(payload.get("prior_weight", 0.5)),
            metrics=metrics,
            holdout=(
                ModelMetrics.from_dict(raw_holdout)
                if isinstance(raw_holdout, dict)
                else None
            ),
            dataset_hash=str(payload.get("dataset_hash") or ""),
            reason=str(payload.get("reason") or ""),
            version=int(payload.get("version") or 0),
            trained_at=str(payload.get("trained_at") or ""),
            blend_report={
                str(key): float(value)
                for key, value in (payload.get("blend_report") or {}).items()
            },
        )


def blend_weight(
    model_scores: Sequence[float], prior_scores: Sequence[float], labels: Sequence[int]
) -> tuple[float, dict[str, float]]:
    """Pick the prior weight that minimises Brier on these rows.

    The two scores are blended in logit space, so the search is over one real
    parameter.  A grid is used instead of a solver because the objective is
    cheap and a grid cannot diverge; 21 points is one part in twenty, far below
    the resolution the data supports.
    """
    if not model_scores or len(model_scores) != len(prior_scores):
        return 0.0, {}
    best_weight = 0.0
    best_brier = math.inf
    for step in range(21):
        weight = step / 20.0
        scores = [
            _sigmoid((1.0 - weight) * _logit(m) + weight * _logit(p))
            for m, p in zip(model_scores, prior_scores)
        ]
        value = brier(scores, labels)
        if value < best_brier:
            best_brier = value
            best_weight = weight
    return best_weight, {
        "brier_ensemble": best_brier,
        "brier_model": brier(list(model_scores), labels),
        "brier_prior": brier(list(prior_scores), labels),
    }


#: One shared prior instance: it is frozen and stateless, so rebuilding it per
#: call would only cost time.
_SHARED_PRIOR = PriorScorer()


@dataclass
class FitResult:
    #: The fitted scorer.  ``EnsembleScorer`` counts: it wraps a model and adds
    #: the prior, and a caller that ranks bodies does not care which it got --
    #: the probability is the contract, not the class.
    scorer: Scorer | None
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


def _logit(probability: float) -> float:
    """Inverse sigmoid with the edges clipped, so no division by zero."""
    clipped = min(max(probability, 1e-6), 1.0 - 1e-6)
    return math.log(clipped / (1.0 - clipped))


def reliability_bins(
    scores: list[float], labels: list[int], *, count: int = RELIABILITY_BINS
) -> tuple[ReliabilityBin, ...]:
    """Equal-width reliability curve; empty bins are omitted."""
    if not scores:
        return ()
    buckets: list[list[tuple[float, int]]] = [[] for _ in range(count)]
    for score, label in zip(scores, labels):
        index = min(max(int(score * count), 0), count - 1)
        buckets[index].append((score, label))
    bins: list[ReliabilityBin] = []
    for index, items in enumerate(buckets):
        if not items:
            continue
        predicted = sum(score for score, _ in items) / len(items)
        positives = sum(label for _, label in items)
        bins.append(
            ReliabilityBin(
                lower=index / count,
                upper=(index + 1) / count,
                count=len(items),
                positives=positives,
                mean_predicted=predicted,
                observed=positives / len(items),
            )
        )
    return tuple(bins)


def expected_calibration_error(
    bins: tuple[ReliabilityBin, ...], *, total: int | None = None
) -> float:
    """Weighted mean gap between predicted and observed frequency."""
    if not bins:
        return 0.0
    weight = total or sum(item.count for item in bins)
    if weight <= 0:
        return 0.0
    return sum(
        item.count / weight * abs(item.observed - item.mean_predicted)
        for item in bins
    )


def _fit_platt(
    scores: list[float],
    labels: list[int],
    *,
    l2: float = 1e-6,
    max_iter: int = 100,
    tolerance: float = 1e-10,
) -> tuple[float, float] | None:
    """Two-parameter logistic fit of the OOF scores; ``None`` if degenerate."""
    xs = [_logit(score) for score in scores]
    if max(xs) - min(xs) < 1e-9:
        return None
    slope, intercept = 1.0, 0.0
    previous: float | None = None
    converged = False
    for _ in range(max_iter):
        g_slope = g_intercept = 0.0
        h_ss = h_si = h_ii = 0.0
        for x, label in zip(xs, labels):
            probability = _sigmoid(slope * x + intercept)
            variance = max(probability * (1.0 - probability), 1e-9)
            residual = label - probability
            g_slope += residual * x
            g_intercept += residual
            h_ss += variance * x * x
            h_si += variance * x
            h_ii += variance
        g_slope -= l2 * slope
        h_ss += l2
        h_ii += 1e-9
        determinant = h_ss * h_ii - h_si * h_si
        if abs(determinant) < 1e-12:
            return None
        slope += (h_ii * g_slope - h_si * g_intercept) / determinant
        intercept += (-h_si * g_slope + h_ss * g_intercept) / determinant
        if not math.isfinite(slope) or not math.isfinite(intercept):
            return None
        objective = _platt_objective(xs, labels, slope, intercept, l2)
        if previous is not None:
            if abs(previous - objective) <= tolerance * max(1.0, abs(previous)):
                converged = True
                break
        previous = objective
    if not converged:
        return None
    return slope, intercept


def _platt_objective(
    xs: list[float],
    labels: list[int],
    slope: float,
    intercept: float,
    l2: float,
) -> float:
    total = 0.0
    for x, label in zip(xs, labels):
        score = slope * x + intercept
        if score >= 0.0:
            total += score + math.log1p(math.exp(-score))
        else:
            total += math.log1p(math.exp(score))
        total -= label * score
    return total + 0.5 * l2 * slope * slope


def fit_calibration(
    rows: list[TrainingRow], scores: list[float]
) -> tuple[Calibration | None, str]:
    """Fit Platt scaling on deferred scores, or explain why it is not published.

    ``scores`` are the out-of-fold predictions for ``rows``: every score comes
    from a model that did not see that row, so the calibration layer is fitted
    on data it never trained on.  It is still the same OOF set used for the
    Brier comparison, which makes the improvement slightly optimistic; the
    report names the sample instead of presenting the number as a holdout.
    """
    if len(rows) != len(scores):
        raise ValueError("Число строк и предсказаний не совпадает")
    labels = [row.label for row in rows]
    total = len(rows)
    positives = sum(labels)
    if total < CALIBRATION_MIN_ROWS:
        return None, (
            f"не применена: отложенных строк {total}, "
            f"нужно {CALIBRATION_MIN_ROWS}"
        )
    if positives < CALIBRATION_MIN_POSITIVES:
        return None, (
            f"не применена: находок в отложенной выборке {positives}, "
            f"нужно {CALIBRATION_MIN_POSITIVES}"
        )
    if positives == total:
        return None, "не применена: в отложенной выборке нет пустых планет"
    params = _fit_platt(scores, labels)
    if params is None:
        return None, "не применена: калибровка не сошлась на этих данных"
    slope, intercept = params
    if slope <= 0.0:
        return None, (
            "не применена: наклон калибровки не положительный "
            "(предсказания расходятся с метками)"
        )
    calibrated = [
        _sigmoid(slope * _logit(score) + intercept) for score in scores
    ]
    bins_before = reliability_bins(scores, labels)
    bins_after = reliability_bins(calibrated, labels)
    brier_before = brier(scores, labels)
    brier_after = brier(calibrated, labels)
    ece_before = expected_calibration_error(bins_before, total=total)
    ece_after = expected_calibration_error(bins_after, total=total)
    if brier_after > brier_before - CALIBRATION_MIN_IMPROVEMENT:
        return None, (
            "не применена: Brier вне выборки не улучшился "
            f"({brier_before:.3f} -> {brier_after:.3f})"
        )
    calibration = Calibration(
        version=CALIBRATION_VERSION,
        slope=slope,
        intercept=intercept,
        rows=total,
        positives=positives,
        sample=fingerprint(rows)[:12],
        fitted_at=datetime.now(UTC).isoformat(timespec="seconds"),
        brier_before=brier_before,
        brier_after=brier_after,
        ece_before=ece_before,
        ece_after=ece_after,
        bins=bins_after,
    )
    note = (
        f"применена v{calibration.version}: {total} отложенных строк, "
        f"Brier {brier_before:.3f} -> {brier_after:.3f}, "
        f"ECE {ece_before:.3f} -> {ece_after:.3f}"
    )
    return calibration, note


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


def stabilize_sample_weights(
    values: Sequence[float], *, clip: float = SAMPLE_WEIGHT_CLIP
) -> tuple[float, ...] | None:
    """Clip, validate and rescale weights so their mean is 1.

    ``None`` means the weights cannot be used: an empty vector, a non-finite or
    non-positive value, or a non-positive mean.  Rescaling keeps the ridge
    penalty comparable to an unweighted fit; clipping stops one row from
    dominating the likelihood.
    """
    if not values or clip <= 0.0:
        return None
    cleaned: list[float] = []
    for value in values:
        if not math.isfinite(value) or value <= 0.0:
            return None
        cleaned.append(min(float(value), clip))
    total = sum(cleaned)
    if total <= 0.0:
        return None
    mean = total / len(cleaned)
    return tuple(value / mean for value in cleaned)


def _objective(
    rows: list[TrainingRow],
    weights: list[float],
    l2: float,
    sample_weights: Sequence[float] | None = None,
) -> float:
    """Penalised negative log-likelihood, the quantity IRLS must decrease."""
    total = 0.0
    for index, row in enumerate(rows):
        row_weight = 1.0 if sample_weights is None else sample_weights[index]
        score = sum(weight * value for weight, value in zip(weights, row.features))
        # log(1 + exp(score)), written so it cannot overflow.
        if score >= 0.0:
            total += row_weight * (score + math.log1p(math.exp(-score)))
        else:
            total += row_weight * math.log1p(math.exp(score))
        total -= row_weight * row.label * score
    return total + 0.5 * l2 * sum(weight * weight for weight in weights[1:])


def _irls(
    rows: list[TrainingRow],
    *,
    l2: float = DEFAULT_L2,
    max_iter: int = 200,
    tolerance: float = 1e-9,
    sample_weights: Sequence[float] | None = None,
) -> FitOutcome:
    """IRLS fit of a ridge-penalised logistic regression.

    Convergence is decided on the penalised log-likelihood, not on the step
    length: an unpenalised gradient on separable data sends the weights off to
    infinity and the old step test never fired, so a diverging fit could still
    be returned as a model.

    ``sample_weights`` correct the fit only.  They are clipped, normalised and
    applied to the gradient, the Hessian and the objective; the ridge penalty
    is unchanged.
    """
    if not rows:
        return FitOutcome((), False, "нет данных для обучения")
    if sample_weights is not None:
        normalized = stabilize_sample_weights(sample_weights)
        if normalized is None or len(normalized) != len(rows):
            return FitOutcome(
                (),
                False,
                "веса выборки некорректны: нужны конечные положительные "
                "значения по числу строк",
            )
        sample_weights = normalized
    width = len(rows[0].features)
    weights = [0.0] * width
    previous: float | None = None
    converged = False
    for iteration in range(1, max_iter + 1):
        hessian = [[0.0] * width for _ in range(width)]
        gradient = [0.0] * width
        for row_index, row in enumerate(rows):
            row_weight = (
                1.0 if sample_weights is None else sample_weights[row_index]
            )
            score = sum(weight * value for weight, value in zip(weights, row.features))
            probability = _sigmoid(score)
            variance = max(probability * (1.0 - probability), 1e-6)
            residual = (row.label - probability) * row_weight
            for i in range(width):
                gradient[i] += residual * row.features[i]
                if row.features[i] == 0.0:
                    continue
                for j in range(width):
                    hessian[i][j] += (
                        row_weight
                        * variance
                        * row.features[i]
                        * row.features[j]
                    )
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
        objective = _objective(rows, candidate, l2, sample_weights)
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
    sample_weights: Sequence[float] | None = None,
) -> tuple[float, ...]:
    """IRLS fit of a ridge-penalised logistic regression."""
    return _irls(
        rows,
        l2=l2,
        max_iter=max_iter,
        tolerance=tolerance,
        sample_weights=sample_weights,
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


def grouped_oof(
    rows: list[TrainingRow],
    *,
    folds: int = 5,
    l2: float = DEFAULT_L2,
    min_negatives: int = MIN_NEGATIVES,
    sample_weights: Sequence[float] | None = None,
) -> tuple[list[float], list[int], int] | None:
    """Out-of-fold predictions, splitting by group so a system never leaks.

    Returns ``(scores, labels, group_count)``, or ``None`` when the labelled
    sample cannot support cross-validation yet.  The scores are the deferred
    sample the calibration is fitted on.  Sample weights follow their rows into
    each training fold; the returned scores are still unweighted predictions.
    """
    if sample_weights is not None and len(sample_weights) != len(rows):
        return None
    groups = sorted({row.group for row in rows})
    if len(groups) < 3:
        return None
    positives = sum(row.label for row in rows)
    negatives = len(rows) - positives
    if positives == 0 or negatives < min_negatives:
        return None
    fold_of = {group: index % folds for index, group in enumerate(groups)}
    scores: list[float] = [0.0] * len(rows)
    labels: list[int] = [row.label for row in rows]
    for fold in range(folds):
        train_indices = [
            index
            for index, row in enumerate(rows)
            if fold_of[row.group] != fold
        ]
        train = [rows[index] for index in train_indices]
        train_weights = (
            None
            if sample_weights is None
            else [sample_weights[index] for index in train_indices]
        )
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
        weights = fit_logistic(
            train, l2=l2, sample_weights=train_weights
        )
        for index in test_indices:
            scores[index] = _sigmoid(
                sum(
                    weight * value
                    for weight, value in zip(weights, rows[index].features)
                )
            )
    return scores, labels, len(groups)


def grouped_cv(
    rows: list[TrainingRow],
    *,
    folds: int = 5,
    l2: float = DEFAULT_L2,
    min_negatives: int = MIN_NEGATIVES,
    sample_weights: Sequence[float] | None = None,
) -> tuple[float | None, float | None, int]:
    """Out-of-fold AUC/Brier and the number of groups.

    ``(None, None, 0)`` means the labelled sample cannot support
    cross-validation yet.
    """
    out_of_fold = grouped_oof(
        rows,
        folds=folds,
        l2=l2,
        min_negatives=min_negatives,
        sample_weights=sample_weights,
    )
    if out_of_fold is None:
        return None, None, len({row.group for row in rows})
    scores, labels, groups = out_of_fold
    return auc(scores, labels), brier(scores, labels), groups


def fit(
    rows: list[TrainingRow],
    *,
    l2: float = DEFAULT_L2,
    sample_weights: Sequence[float] | None = None,
) -> FitResult:
    """Fit the scorer, or explain why the sample is not ready.

    ``sample_weights`` correct the training selection only.  The readiness
    counts, out-of-fold metrics, baseline AUC and calibration below stay
    unweighted: the gate must compare models on the same observed rows.
    """
    positives = sum(row.label for row in rows)
    negatives = len(rows) - positives
    metrics = ModelMetrics(n_positives=positives, n_negatives=negatives)
    if sample_weights is not None and len(sample_weights) != len(rows):
        return FitResult(
            scorer=None,
            metrics=metrics,
            reason="Число весов выборки не совпадает с числом строк.",
        )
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
    outcome = _irls(rows, l2=l2, sample_weights=sample_weights)
    if not outcome.converged:
        return FitResult(
            scorer=None,
            metrics=metrics,
            reason=f"Модель не построена: {outcome.reason}.",
        )
    weights = outcome.weights
    out_of_fold = grouped_oof(rows, l2=l2, sample_weights=sample_weights)
    calibration: Calibration | None = None
    if out_of_fold is None:
        metrics.groups = len({row.group for row in rows})
        metrics.calibration_note = (
            "не проверена: мало данных для отложенной выборки"
        )
    else:
        scores, labels, group_count = out_of_fold
        metrics.auc = auc(scores, labels)
        metrics.brier = brier(scores, labels)
        metrics.groups = group_count
        metrics.baseline_auc = grouped_prior_auc(rows, group_count)
        metrics.ece = expected_calibration_error(
            reliability_bins(scores, labels), total=len(rows)
        )
        calibration, metrics.calibration_note = fit_calibration(rows, scores)
    scorer = LogisticScorer(
        weights=weights,
        metrics=metrics,
        trained_at=datetime.now(UTC).isoformat(timespec="seconds"),
        calibration=calibration,
    )
    return FitResult(scorer=scorer, metrics=metrics)


def fit_ensemble(
    rows: list[TrainingRow],
    *,
    l2: float = DEFAULT_L2,
    sample_weights: Sequence[float] | None = None,
    prior: Scorer | None = None,
) -> tuple[EnsembleScorer | None, str]:
    """Fit the model and learn how much to trust the prior alongside it.

    The weight is learned on **out-of-fold** predictions, never on in-sample
    ones: in-sample the model has memorised the rows, so any weight above zero
    only adds error and the search collapses to 0.0.  Out of fold, the model
    and the prior are two genuinely different guesses and the weight is real.

    Returns ``(scorer, reason)``.  ``reason`` names what blocked the ensemble
    when it could not be built; the plain model is still available then.
    """
    fitted = fit(rows, l2=l2, sample_weights=sample_weights)
    if fitted.scorer is None:
        return None, fitted.reason
    out_of_fold = grouped_oof(rows, l2=l2, sample_weights=sample_weights)
    if out_of_fold is None:
        return None, "мало данных для отложенной выборки: вес приора не оценить"
    scores, labels, _groups = out_of_fold
    prior_scorer = prior or _SHARED_PRIOR
    prior_scores = [
        prior_scorer.probability_from_features(row.features) for row in rows
    ]
    weight, report = blend_weight(scores, prior_scores, labels)
    ensemble = EnsembleScorer(
        model=fitted.scorer,
        prior_weight=weight,
        metrics=fitted.metrics,
        dataset_hash=fitted.scorer.dataset_hash,
        reason=fitted.scorer.reason,
        trained_at=fitted.scorer.trained_at,
        blend_report=report,
    )
    return ensemble, ""


def fit_candidate(
    rows: list[TrainingRow],
    *,
    l2: float = DEFAULT_L2,
    sample_weights: Sequence[float] | None = None,
    prior: Scorer | None = None,
) -> FitResult:
    """Fit the model with the prior blended in, falling back to the model alone.

    This is what a caller that wants the best available scorer should use.  It
    returns one type either way, so publication and refit do not have to branch:

    * when out-of-fold data exists, the weight is learned and an
      ``EnsembleScorer`` is returned -- measured at 0.25 on the genus corpus,
      and it beat both parts in every region (``docs/model-regions.md``);
    * when there is too little data to estimate the weight, the plain model is
      returned and ``reason`` says why.  A blend with an unmeasurable weight is
      worse than no blend: it would look like a measured decision.
    """
    ensemble, why = fit_ensemble(
        rows, l2=l2, sample_weights=sample_weights, prior=prior
    )
    if ensemble is not None:
        return FitResult(
            scorer=ensemble, metrics=ensemble.metrics, reason=ensemble.reason
        )
    plain = fit(rows, l2=l2, sample_weights=sample_weights)
    if plain.scorer is not None and why:
        plain.reason = (
            f"{plain.reason} (приор не подмешан: {why})" if plain.reason else why
        )
    return plain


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


def score_features(scorer: Scorer, features: Sequence[float]) -> float:
    """Evaluate any supported scorer on a frozen feature vector.

    The ensemble must be listed: falling through to ``0.5`` would make every
    holdout measurement of a published blend a coin flip, and the numbers would
    look plausible while being meaningless.
    """
    if isinstance(scorer, EnsembleScorer):
        return scorer.probability_from_features(features)
    if isinstance(scorer, LogisticScorer):
        return scorer.probability_from_features(features)
    if isinstance(scorer, PriorScorer):
        return scorer.probability_from_features(features)
    return 0.5


def evaluate_rows(scorer: Scorer, rows: Sequence[TrainingRow]) -> ModelMetrics:
    """Brier/AUC/ECE of ``scorer`` on rows, without fitting anything.

    Used for the time holdout: the published model and the previous one see the
    same rows, so their Brier scores are directly comparable.
    """
    labels = [row.label for row in rows]
    positives = sum(labels)
    negatives = len(labels) - positives
    metrics = ModelMetrics(
        n_positives=positives,
        n_negatives=negatives,
        groups=len({row.group for row in rows}),
    )
    if not rows:
        return metrics
    scores = [score_features(scorer, row.features) for row in rows]
    metrics.brier = brier(scores, labels)
    if positives and negatives:
        metrics.auc = auc(scores, labels)
        metrics.ece = expected_calibration_error(
            reliability_bins(scores, labels), total=len(rows)
        )
    return metrics


def report(scorer: Scorer, *, extra: str = "") -> str:
    """Human-readable state of the model, in the language of the app."""
    lines: list[str] = []
    if isinstance(scorer, EnsembleScorer):
        # The blend is a model with the prior mixed in, so the model's own lines
        # are still the useful ones; the weight and the measured gain go on top.
        lines.append(
            f"Модель: обученная регрессия + приор, вес приора "
            f"{scorer.prior_weight:.2f}"
        )
        if scorer.blend_report:
            parts = []
            for key, name in (
                ("brier_model", "модель"),
                ("brier_prior", "приор"),
                ("brier_ensemble", "смесь"),
            ):
                value = scorer.blend_report.get(key)
                if isinstance(value, (int, float)):
                    parts.append(f"{name} {value:.4f}")
            if parts:
                lines.append("Brier на отложенных предсказаниях: " + ", ".join(parts))
        lines.append("")
        lines.append(report(scorer.model, extra=""))
        if extra:
            lines = [*lines, "", extra]
        return "\n".join(lines).rstrip()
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
        if metrics.ece is not None:
            lines.append(f"ECE вне выборки до калибровки: {metrics.ece:.3f}")
        if metrics.calibration_note:
            lines.append(f"Калибровка: {metrics.calibration_note}")
        if scorer.calibration is not None:
            calibration = scorer.calibration
            lines.append(
                f"Калибровка: версия {calibration.version}, отпечаток выборки "
                f"{calibration.sample or 'n/a'}, обучена {calibration.fitted_at or 'n/a'}"
            )
            lines.append(
                f"Калиброванные проценты: sigmoid({calibration.slope:.2f} * "
                f"logit(p) {calibration.intercept:+.2f})"
            )
            lines.append("Надёжность на отложенной выборке (предсказано -> наблюдено):")
            for item in calibration.bins:
                lines.append(
                    f"  {item.lower:.1f}–{item.upper:.1f}  "
                    f"{item.mean_predicted:.3f} -> {item.observed:.3f}  "
                    f"(n={item.count})"
                )
            lines.append(
                "Проценты модели — калиброванная вероятность на отложенных "
                "предсказаниях, а не гарантия находки."
            )
        else:
            lines.append(
                "Проценты модели — ранг без калибровки: это не измеренная "
                "частота находок."
            )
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
    for row in sorted(
        rows,
        key=lambda item: (
            item.group,
            item.label,
            item.observed_at,
            item.features,
        ),
    ):
        digest.update(
            repr(
                (row.group, row.label, row.observed_at, row.features)
            ).encode("utf-8")
        )
    return digest.hexdigest()


def _optional_float(value: Any) -> float | None:
    if value is None or isinstance(value, bool):
        return None
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def dump_model(scorer: Scorer) -> str:
    """Serialise a scorer as JSON.

    The ensemble case is the one that matters: falling through to
    ``{"kind": "prior"}`` for anything that is not a plain ``LogisticScorer``
    silently replaced a fitted blend with the hand-written guess, and the file
    still looked well-formed.  ``ModelStore`` writes through ``to_dict`` and
    never hit this, but the function is exported and a caller would have.

    The prior itself has no parameters, so ``{"kind": "prior"}`` is the correct
    and complete answer for it.
    """
    if isinstance(scorer, EnsembleScorer):
        return json.dumps(scorer.to_dict(), ensure_ascii=False, indent=2)
    if isinstance(scorer, LogisticScorer):
        return json.dumps(scorer.to_dict(), ensure_ascii=False, indent=2)
    return json.dumps({"kind": "prior"}, ensure_ascii=False, indent=2)


__all__ = [
    "CALIBRATION_MIN_POSITIVES",
    "CALIBRATION_MIN_ROWS",
    "CALIBRATION_VERSION",
    "DEFAULT_L2",
    "FEATURE_NAMES",
    "FEATURES_VERSION",
    "FitResult",
    "LogisticScorer",
    "EnsembleScorer",
    "blend_weight",
    "MIN_NEGATIVES",
    "MIN_POSITIVES",
    "ModelMetrics",
    "PriorScorer",
    "Calibration",
    "ReliabilityBin",
    "SAMPLE_WEIGHT_CLIP",
    "Scorer",
    "TrainingRow",
    "auc",
    "brier",
    "dump_model",
    "evaluate_rows",
    "expected_calibration_error",
    "extract_features",
    "fit",
    "fit_calibration",
    "fit_ensemble",
    "fit_logistic",
    "grouped_cv",
    "grouped_oof",
    "reliability_bins",
    "report",
    "score_features",
    "stabilize_sample_weights",
]

from __future__ import annotations

import math

from stratum_desktop.galaxy import Body
from stratum_desktop.model import (
    FEATURE_NAMES,
    MIN_NEGATIVES,
    MIN_POSITIVES,
    LogisticScorer,
    PriorScorer,
    TrainingRow,
    auc,
    brier,
    extract_features,
    fit,
    fit_logistic,
)


def body(**overrides: object) -> Body:
    values: dict[str, object] = {
        "id64": 1,
        "system_id64": 2,
        "name": "Test A 1",
        "atmosphere": "Thin Carbon dioxide",
        "gravity": 0.2,
        "temperature": 181.0,
        "pressure": 0.03,
        "radius": 2100.0,
        "earth_masses": 0.02,
        "volcanism": "No volcanism",
        "tidally_locked": True,
        "terraformable": False,
        "semi_major_axis": 0.19,
    }
    values.update(overrides)
    return Body(**values)  # type: ignore[arg-type]


def test_features_have_fixed_width_and_finite_values() -> None:
    features = extract_features(body())
    assert len(features) == len(FEATURE_NAMES)
    assert all(math.isfinite(value) for value in features)


def test_features_handle_missing_radius_and_mass() -> None:
    features = extract_features(body(radius=None, earth_masses=None))
    assert len(features) == len(FEATURE_NAMES)
    names = dict(zip(FEATURE_NAMES, features))
    assert names["has_radius"] == 0.0
    assert names["has_mass"] == 0.0


def test_prior_prefers_the_middle_of_the_window() -> None:
    prior = PriorScorer()
    # All three bodies are carbon dioxide.  Its branch allows 165..430 K, so the
    # "outside" sample has to leave that window explicitly; 300 K is a valid CO2
    # world and must rank above a hot edge case, not below it.
    middle = prior.probability(body(temperature=185.0, gravity=0.3, pressure=0.04))
    edge = prior.probability(body(temperature=238.0, gravity=0.58, pressure=0.098))
    outside = prior.probability(body(temperature=500.0, gravity=0.3, pressure=0.04))
    assert middle > edge > outside


def test_prior_ranks_a_hot_but_valid_co2_world_above_the_gate_floor() -> None:
    prior = PriorScorer()
    hot = prior.probability(body(temperature=300.0, gravity=0.3, pressure=0.04))
    assert hot > 0.019


def test_prior_rejects_wrong_atmosphere() -> None:
    assert PriorScorer().probability(body(atmosphere="Thick Carbon dioxide")) <= 0.01


def test_prior_probabilities_stay_bounded() -> None:
    prior = PriorScorer()
    for temperature in (150.0, 165.0, 185.0, 240.0, 260.0):
        value = prior.probability(body(temperature=temperature))
        assert 0.0 <= value <= 1.0


def _rows(count: int, *, label: int, offset: int = 0) -> list[TrainingRow]:
    rows: list[TrainingRow] = []
    for index in range(count):
        if label:
            sample = body(
                id64=offset + index,
                system_id64=offset + index,
                temperature=178.0 + (index % 9),
                gravity=0.2 + 0.001 * (index % 4),
                pressure=0.03,
            )
        else:
            sample = body(
                id64=offset + index,
                system_id64=offset + index,
                temperature=232.0 + (index % 6),
                gravity=0.55 + 0.001 * (index % 3),
                pressure=0.09,
            )
        rows.append(
            TrainingRow(
                features=extract_features(sample),
                label=label,
                group=offset + index,
            )
        )
    return rows


def test_fit_refuses_without_negatives() -> None:
    result = fit(_rows(MIN_POSITIVES + 5, label=1))
    assert not result.ok
    assert "пустых" in result.reason or "0" in result.reason


def test_fit_refuses_without_positives() -> None:
    result = fit(_rows(MIN_NEGATIVES + 5, label=0))
    assert not result.ok
    assert str(MIN_POSITIVES) in result.reason


def test_fit_produces_a_usable_scorer() -> None:
    result = fit(_rows(60, label=1) + _rows(60, label=0, offset=500))
    assert result.ok and result.scorer is not None
    scorer = result.scorer
    positive = scorer.probability(body(temperature=181.0, gravity=0.2, pressure=0.03))
    negative = scorer.probability(body(temperature=236.0, gravity=0.56, pressure=0.09))
    assert positive > negative
    assert 0.0 < positive < 1.0


def test_scorer_roundtrip() -> None:
    result = fit(_rows(50, label=1) + _rows(50, label=0, offset=500))
    assert result.scorer is not None
    clone = LogisticScorer.from_dict(result.scorer.to_dict())
    sample = body(temperature=184.0)
    assert clone.probability(sample) == result.scorer.probability(sample)
    assert clone.metrics.n_positives == 50


def test_fit_logistic_returns_weights_per_feature() -> None:
    rows = _rows(20, label=1) + _rows(20, label=0, offset=500)
    weights = fit_logistic(rows)
    assert len(weights) == len(FEATURE_NAMES)


def test_auc_and_brier_sanity() -> None:
    assert auc([0.9, 0.1], [1, 0]) == 1.0
    assert auc([0.1, 0.9], [1, 0]) == 0.0
    assert auc([0.5, 0.5], [1, 0]) == 0.5
    assert brier([1.0, 0.0], [1, 0]) == 0.0
    assert brier([0.0, 1.0], [1, 0]) == 1.0

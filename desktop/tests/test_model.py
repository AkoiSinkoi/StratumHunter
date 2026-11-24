from __future__ import annotations

import math

import pytest

from stratum_desktop.galaxy import Body
from stratum_desktop.model import (
    CALIBRATION_MIN_ROWS,
    FEATURE_NAMES,
    MIN_NEGATIVES,
    MIN_POSITIVES,
    Calibration,
    LogisticScorer,
    PriorScorer,
    TrainingRow,
    auc,
    brier,
    expected_calibration_error,
    extract_features,
    fit,
    fit_calibration,
    fit_logistic,
    reliability_bins,
    stabilize_sample_weights,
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


def test_prior_softly_discounts_hot_carbon_dioxide() -> None:
    prior = PriorScorer()
    cool = prior.probability(body(temperature=200.0, gravity=0.3, pressure=0.04))
    warm = prior.probability(body(temperature=300.0, gravity=0.3, pressure=0.04))
    near_ceiling = prior.probability(
        body(temperature=400.0, gravity=0.3, pressure=0.04)
    )

    assert cool > warm > near_ceiling > 0.019
    # The frozen-vector path must agree with the Body path: the holdout compares
    # the prior and the learned model on the same stored rows.
    for temperature, expected in (
        (200.0, cool),
        (300.0, warm),
        (400.0, near_ceiling),
    ):
        features = extract_features(
            body(temperature=temperature, gravity=0.3, pressure=0.04)
        )
        assert prior.probability_from_features(features) == pytest.approx(expected)


def test_prior_does_not_discount_hot_ammonia() -> None:
    # The soft ceiling belongs to the carbon branches; ammonia has its own
    # physical cap, and the gate already handles that.
    prior = PriorScorer()
    assert prior.probability(
        body(atmosphere="Thin Ammonia", temperature=175.0, gravity=0.3, pressure=0.005)
    ) > 0.5


def test_prior_rejects_wrong_atmosphere() -> None:
    assert PriorScorer().probability(body(atmosphere="Thick Carbon dioxide")) <= 0.01


def test_prior_scores_extended_branches_without_the_route_filter() -> None:
    prior = PriorScorer()
    for atmosphere in ("Thin Carbon dioxide rich", "Thin Oxygen"):
        value = prior.probability(
            body(atmosphere=atmosphere, temperature=180.0, gravity=0.3, pressure=0.03)
        )
        assert value > 0.5, atmosphere
    water = prior.probability(
        body(
            atmosphere="Thin Water",
            temperature=400.0,
            gravity=0.3,
            pressure=0.03,
        )
    )
    assert water > 0.5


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


def test_equal_weights_do_not_change_the_fit() -> None:
    rows = _rows(60, label=1) + _rows(60, label=0, offset=500)

    plain = fit(rows)
    weighted = fit(rows, sample_weights=[1.0] * len(rows))

    assert plain.scorer is not None
    assert weighted.scorer is not None
    assert weighted.scorer.weights == plain.scorer.weights


def test_sample_weights_move_the_boundary() -> None:
    positives = _rows(60, label=1)
    negatives = _rows(60, label=0, offset=500)
    rows = positives + negatives

    plain = fit(rows)
    weighted = fit(
        rows,
        sample_weights=[3.0] * len(positives) + [1.0] * len(negatives),
    )

    assert plain.scorer is not None
    assert weighted.scorer is not None
    assert weighted.scorer.weights != plain.scorer.weights


def test_degenerate_sample_weights_are_rejected() -> None:
    rows = _rows(60, label=1) + _rows(60, label=0, offset=500)

    zero = fit(rows, sample_weights=[0.0] * len(rows))
    short = fit(rows, sample_weights=[1.0])

    assert not zero.ok
    assert "веса" in zero.reason
    assert not short.ok
    assert "Число весов" in short.reason


def test_stabilize_sample_weights_clips_and_normalizes() -> None:
    weights = stabilize_sample_weights([1.0, 100.0])

    assert weights is not None
    assert abs(sum(weights) / len(weights) - 1.0) < 1e-12
    assert weights[1] == 10.0 / 5.5
    assert stabilize_sample_weights([]) is None
    assert stabilize_sample_weights([0.0, 1.0]) is None
    assert stabilize_sample_weights([math.nan, 1.0]) is None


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


# --------------------------------------------------------------------------- #
# P0-5: calibration on deferred (out-of-fold) scores
# --------------------------------------------------------------------------- #


def _calibration_sample(
    count: int = 400, *, slope: float = 2.0, intercept: float = -1.0
) -> tuple[list[TrainingRow], list[float]]:
    """Synthetic OOF scores with labels drawn from a known Platt mapping."""
    rows: list[TrainingRow] = []
    scores: list[float] = []
    for index in range(count):
        raw = 0.05 + 0.9 * (index % 50) / 49.0
        eta = slope * math.log(raw / (1.0 - raw)) + intercept
        truth = 1.0 / (1.0 + math.exp(-eta))
        label = 1 if (index * 0.61803398875) % 1.0 < truth else 0
        scores.append(raw)
        rows.append(
            TrainingRow(
                features=extract_features(body(id64=index, system_id64=index)),
                label=label,
                group=index,
            )
        )
    return rows, scores


def test_reliability_bins_and_ece() -> None:
    scores = [0.05, 0.05, 0.95, 0.95]
    labels = [0, 0, 1, 1]
    bins = reliability_bins(scores, labels)
    assert len(bins) == 2
    assert bins[0].observed == 0.0 and bins[0].count == 2
    assert bins[1].observed == 1.0 and bins[1].count == 2
    # Perfectly separated and near the edges: the gap is the 0.05 calibration.
    assert expected_calibration_error(bins) > 0.0
    assert expected_calibration_error(()) == 0.0


def test_calibration_refuses_a_small_sample() -> None:
    rows, scores = _calibration_sample(CALIBRATION_MIN_ROWS - 1)
    calibration, note = fit_calibration(rows, scores)
    assert calibration is None
    assert "отложенных строк" in note


def test_calibration_refuses_a_negative_slope() -> None:
    rows: list[TrainingRow] = []
    scores: list[float] = []
    for index in range(100):
        label = 0 if index % 2 else 1
        rows.append(
            TrainingRow(
                features=extract_features(body(id64=index, system_id64=index)),
                label=label,
                group=index,
            )
        )
        # High score means "empty" here: the fit must refuse to publish this.
        scores.append(0.9 if label == 0 else 0.1)
    calibration, note = fit_calibration(rows, scores)
    assert calibration is None
    assert "наклон" in note


def test_calibration_recovers_a_known_mapping_and_improves_brier() -> None:
    rows, scores = _calibration_sample()
    calibration, note = fit_calibration(rows, scores)
    assert calibration is not None, note
    assert 1.5 < calibration.slope < 2.5
    assert -1.8 < calibration.intercept < -0.2
    assert calibration.brier_after < calibration.brier_before
    assert calibration.ece_after < calibration.ece_before
    assert calibration.rows == len(rows)
    assert calibration.sample
    assert calibration.bins


def test_calibration_is_stored_next_to_weights_and_survives_roundtrip() -> None:
    weights = tuple([0.0, 1.0] + [0.0] * (len(FEATURE_NAMES) - 2))
    calibration = Calibration(
        version=1,
        slope=2.0,
        intercept=-0.5,
        rows=120,
        positives=40,
        sample="deadbeef",
        fitted_at="2026-11-17T00:00:00+00:00",
        brier_before=0.25,
        brier_after=0.20,
        ece_before=0.10,
        ece_after=0.05,
        bins=(),
    )
    scorer = LogisticScorer(weights=weights, calibration=calibration)
    sample = body(gravity=0.2)
    assert scorer.raw_probability(sample) != scorer.probability(sample)

    clone = LogisticScorer.from_dict(scorer.to_dict())
    assert clone.calibration is not None
    assert clone.calibration.slope == calibration.slope
    assert clone.probability(sample) == scorer.probability(sample)
    assert clone.raw_probability(sample) == scorer.raw_probability(sample)


def test_unknown_calibration_version_is_dropped_but_model_is_kept() -> None:
    weights = tuple([0.0, 1.0] + [0.0] * (len(FEATURE_NAMES) - 2))
    scorer = LogisticScorer(
        weights=weights,
        calibration=Calibration(
            version=1,
            slope=1.5,
            intercept=0.0,
            rows=100,
            positives=30,
            sample="abc",
            fitted_at="now",
            brier_before=0.3,
            brier_after=0.2,
            ece_before=0.1,
            ece_after=0.05,
            bins=(),
        ),
    )
    payload = scorer.to_dict()
    payload["calibration"]["version"] = 99
    clone = LogisticScorer.from_dict(payload)
    assert clone.calibration is None
    assert "Калибровка" in clone.metrics.calibration_note
    assert clone.probability(body(gravity=0.2)) == clone.raw_probability(
        body(gravity=0.2)
    )


def test_report_names_the_calibration_state() -> None:
    from stratum_desktop.model import report

    rows, scores = _calibration_sample()
    calibration, note = fit_calibration(rows, scores)
    assert calibration is not None, note
    weights = tuple([0.0, 1.0] + [0.0] * (len(FEATURE_NAMES) - 2))
    calibrated = report(LogisticScorer(weights=weights, calibration=calibration))
    assert "Калибровка: версия 1" in calibrated
    assert "Надёжность" in calibrated
    plain = report(LogisticScorer(weights=weights))
    assert "без калибровки" in plain

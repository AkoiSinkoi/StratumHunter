"""The blend reaches the caller, the file and the report.

``EnsembleScorer`` existed, was measured, and was unreachable: ``fit`` returned
the bare model, ``dump_model`` wrote ``{"kind": "prior"}`` for anything that was
not a plain model, ``score_features`` answered ``0.5`` for it, and ``report``
described it as a prior.  Every one of those silently degraded a measured blend
into something worse, so each gets a test here.

The measurement behind the blend is in ``docs/model-regions.md``: weight 0.25 on
the genus corpus, and it beat both parts in every region.
"""

from __future__ import annotations

import json
import math
import random

import pytest

from stratum_desktop.model import (
    FEATURE_NAMES,
    MIN_NEGATIVES,
    MIN_POSITIVES,
    EnsembleScorer,
    LogisticScorer,
    PriorScorer,
    TrainingRow,
    dump_model,
    fit,
    fit_candidate,
    report,
    score_features,
)


def _rows(
    positives: int = 120,
    negatives: int = 120,
    *,
    systems: int = 40,
    seed: int = 7,
) -> list[TrainingRow]:
    """Rows with a real signal, so the model can actually learn something.

    The first feature is a bias, so the label is driven by a later one: a
    constant vector would make every model indistinguishable and the tests
    would pass for the wrong reason.
    """
    rng = random.Random(seed)
    rows: list[TrainingRow] = []
    for label, count in ((1, positives), (0, negatives)):
        for index in range(count):
            features = [0.0] * len(FEATURE_NAMES)
            for position in range(1, len(features)):
                features[position] = rng.gauss(0.0, 1.0)
            # Push the signal feature in the label's direction.
            features[3] += 1.2 if label else -1.2
            rows.append(
                TrainingRow(
                    features=tuple(features),
                    label=label,
                    group=index % systems,
                )
            )
    rng.shuffle(rows)
    return rows


# --------------------------------------------------------------------------- #
# dump_model
# --------------------------------------------------------------------------- #


def test_dump_model_keeps_an_ensemble() -> None:
    result = fit_candidate(_rows())
    assert isinstance(result.scorer, EnsembleScorer)

    payload = json.loads(dump_model(result.scorer))

    # The old code wrote {"kind": "prior"} here and the file still looked fine.
    assert payload["kind"] == "ensemble"
    assert "model" in payload
    assert "prior_weight" in payload


def test_dump_model_round_trips_through_from_dict() -> None:
    result = fit_candidate(_rows())
    payload = json.loads(dump_model(result.scorer))

    restored = EnsembleScorer.from_dict(payload)

    assert restored.prior_weight == pytest.approx(result.scorer.prior_weight)


def test_dump_model_still_handles_a_plain_model() -> None:
    result = fit(_rows())
    assert isinstance(result.scorer, LogisticScorer)

    payload = json.loads(dump_model(result.scorer))

    assert payload["kind"] == "learned"


def test_dump_model_still_handles_the_prior() -> None:
    payload = json.loads(dump_model(PriorScorer()))

    assert payload["kind"] == "prior"


# --------------------------------------------------------------------------- #
# fit_candidate
# --------------------------------------------------------------------------- #


def test_fit_candidate_returns_the_blend_when_it_can_be_measured() -> None:
    result = fit_candidate(_rows())

    assert isinstance(result.scorer, EnsembleScorer)
    assert result.reason == ""


def test_the_learned_weight_is_a_real_number() -> None:
    result = fit_candidate(_rows())

    assert 0.0 <= result.scorer.prior_weight <= 1.0
    assert result.scorer.blend_report


def test_fit_candidate_falls_back_to_the_model_on_a_thin_sample() -> None:
    # Two groups is too few to build out-of-fold folds, so the weight cannot be
    # measured; the plain model must come back with a reason rather than a
    # blend whose weight is a guess.
    result = fit_candidate(
        _rows(positives=MIN_POSITIVES, negatives=MIN_NEGATIVES, systems=2)
    )

    assert isinstance(result.scorer, LogisticScorer)
    assert result.reason


def test_fit_candidate_never_returns_none_when_the_model_fits() -> None:
    result = fit_candidate(_rows())

    assert result.scorer is not None
    assert result.metrics is not None


def test_the_blend_is_never_worse_than_the_bare_model() -> None:
    # Not "better": on a sample the model alone already fits perfectly, the
    # learned weight is 0.0 and the blend equals the model.  What must hold is
    # that blending never costs anything, because the weight is chosen to
    # minimise exactly this metric.
    rows = _rows()
    blend = fit_candidate(rows)
    plain = fit(rows)

    assert blend.metrics.brier <= plain.metrics.brier + 1e-9


def test_the_learned_weight_stays_small_when_the_prior_adds_nothing() -> None:
    # The synthetic sample is driven entirely by one feature the model reads, so
    # the prior should earn little.  The weight search uses a 21-point grid, so
    # the smallest non-zero value it can return is 0.05 -- asserting an exact
    # zero would be asserting the grid's resolution, not the data.
    result = fit_candidate(_rows())

    assert result.scorer.prior_weight <= 0.2


# --------------------------------------------------------------------------- #
# score_features
# --------------------------------------------------------------------------- #


def test_score_features_knows_the_ensemble() -> None:
    result = fit_candidate(_rows())
    probe = _rows()[0].features

    value = score_features(result.scorer, probe)

    # 0.5 was the old fall-through and would make every holdout a coin flip.
    assert value != 0.5
    assert 0.0 <= value <= 1.0


def test_score_features_matches_the_scorer_itself() -> None:
    result = fit_candidate(_rows())
    probe = _rows()[0].features

    assert score_features(result.scorer, probe) == pytest.approx(
        result.scorer.probability_from_features(probe)
    )


# --------------------------------------------------------------------------- #
# report
# --------------------------------------------------------------------------- #


def test_report_describes_a_blend_rather_than_a_prior() -> None:
    result = fit_candidate(_rows())

    text = report(result.scorer)

    assert "приор" in text.casefold()
    assert "вес приора" in text.casefold()
    # It must not fall through to the prior description.
    assert "эвристический приор (не обучена)" not in text


def test_report_shows_the_measured_gain() -> None:
    result = fit_candidate(_rows())

    text = report(result.scorer)

    assert "Brier" in text
    assert "смесь" in text


# --------------------------------------------------------------------------- #
# Round trip through the store
# --------------------------------------------------------------------------- #


def test_the_store_keeps_an_ensemble(tmp_path) -> None:
    from stratum_desktop.state import ModelStore

    result = fit_candidate(_rows())
    store = ModelStore(tmp_path / "model.json")
    store.save(result.scorer)

    restored = ModelStore(tmp_path / "model.json").load()

    assert isinstance(restored, EnsembleScorer)
    assert restored.prior_weight == pytest.approx(result.scorer.prior_weight)


def test_a_stored_ensemble_scores_the_same_after_a_reload(tmp_path) -> None:
    from stratum_desktop.state import ModelStore

    result = fit_candidate(_rows())
    probe = _rows()[0].features
    before = result.scorer.probability_from_features(probe)

    store = ModelStore(tmp_path / "model.json")
    store.save(result.scorer)
    after = ModelStore(tmp_path / "model.json").load().probability_from_features(probe)

    assert after == pytest.approx(before, rel=1e-9)

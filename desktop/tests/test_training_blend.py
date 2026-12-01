"""The blend's weight is visible on the training page.

The number existed only inside the long report text, where it is easy to miss,
and ``scorer_kind`` classified a blend as ``prior`` -- so the card said a
hand-written guess was driving the ranking while a measured mixture was.  This
puts the weight on a tile and gives the three Brier scores their own line.
"""

from __future__ import annotations

import random

import pytest
from PySide6.QtWidgets import QApplication

from stratum_desktop.labeling import LabelReport
from stratum_desktop.model import (
    FEATURE_NAMES,
    EnsembleScorer,
    LogisticScorer,
    PriorScorer,
    TrainingRow,
    fit_candidate,
    fit,
)
from stratum_desktop.publication import DatasetReport
from stratum_qt.runtime import (
    TrainingState,
    _blend_note,
    _prior_weight,
    _scorer_kind,
)


@pytest.fixture(scope="session")
def qt_app():
    app = QApplication.instance() or QApplication([])
    yield app


def _rows(seed: int = 7) -> list[TrainingRow]:
    rng = random.Random(seed)
    rows: list[TrainingRow] = []
    for label, count in ((1, 80), (0, 80)):
        for index in range(count):
            features = [0.0] * len(FEATURE_NAMES)
            for position in range(1, len(features)):
                features[position] = rng.gauss(0.0, 1.0)
            features[3] += 1.2 if label else -1.2
            rows.append(
                TrainingRow(
                    features=tuple(features), label=label, group=index % 30
                )
            )
    rng.shuffle(rows)
    return rows


@pytest.fixture(scope="module")
def ensemble() -> EnsembleScorer:
    result = fit_candidate(_rows())
    assert isinstance(result.scorer, EnsembleScorer)
    return result.scorer


# --------------------------------------------------------------------------- #
# Classification
# --------------------------------------------------------------------------- #


def test_a_blend_is_its_own_kind(ensemble: EnsembleScorer) -> None:
    # "learned" would hide that the prior still has a share; "prior" was the
    # bug -- it said the guess was driving when a mixture was.
    assert _scorer_kind(ensemble) == "ensemble"


def test_a_plain_model_stays_learned() -> None:
    result = fit(_rows())
    assert isinstance(result.scorer, LogisticScorer)

    assert _scorer_kind(result.scorer) == "learned"


def test_the_bare_prior_is_still_the_prior() -> None:
    assert _scorer_kind(PriorScorer()) == "prior"


# --------------------------------------------------------------------------- #
# The numbers
# --------------------------------------------------------------------------- #


def test_the_weight_is_reported(ensemble: EnsembleScorer) -> None:
    assert _prior_weight(ensemble) == pytest.approx(ensemble.prior_weight)


def test_a_plain_model_has_no_weight() -> None:
    result = fit(_rows())

    assert _prior_weight(result.scorer) is None


def test_the_note_lists_all_three_brier_scores(ensemble: EnsembleScorer) -> None:
    text = _blend_note(ensemble)

    assert "Brier" in text
    assert "модель" in text
    assert "приор" in text
    assert "смесь" in text


def test_a_plain_model_has_no_blend_note() -> None:
    result = fit(_rows())

    assert _blend_note(result.scorer) == ""


# --------------------------------------------------------------------------- #
# The page
# --------------------------------------------------------------------------- #

class _StubRuntime:
    def __init__(self) -> None:
        from PySide6.QtCore import QObject, Signal

        class _Signals(QObject):
            training_ready = Signal(object)
            training_failed = Signal(str)
            training_busy = Signal(bool)

        # The holder must outlive __init__: a local would be collected and the
        # signals would turn into "signal source has been deleted".
        self._signals = _Signals()
        self.training_ready = self._signals.training_ready
        self.training_failed = self._signals.training_failed
        self.training_busy = self._signals.training_busy
        from stratum_desktop.settings import Settings

        self.settings = Settings()

    def notify(self, _text: str) -> None:
        pass

    #: ``_live_boot`` wires these to the page's own controls; the test drives
    #: the page directly, so they only have to exist and accept the call.
    def set_training_mode(self, _enabled: bool) -> None:
        pass

    def set_ips_weighting(self, _enabled: bool) -> None:
        pass

    def refresh_training(self) -> None:
        pass


def _state(**overrides: object) -> TrainingState:
    values: dict[str, object] = {
        "report": "отчёт",
        "dataset": DatasetReport(),
        "bias": "",
        "label_report": LabelReport(),
    }
    values.update(overrides)
    return TrainingState(**values)  # type: ignore[arg-type]


def _page(qt_app):
    from stratum_qt.training_page import TrainingPage

    return TrainingPage(runtime=_StubRuntime())


def test_the_card_shows_the_weight(qt_app, ensemble: EnsembleScorer) -> None:
    page = _page(qt_app)
    try:
        page._apply_training(
            _state(
                scorer_kind=_scorer_kind(ensemble),
                prior_weight=_prior_weight(ensemble),
                blend_note=_blend_note(ensemble),
            )
        )

        assert page._blend_tile.value.text() == f"{ensemble.prior_weight:.2f}"
    finally:
        page.close()


def test_the_card_shows_the_brier_line(qt_app, ensemble: EnsembleScorer) -> None:
    page = _page(qt_app)
    try:
        page._apply_training(
            _state(
                scorer_kind=_scorer_kind(ensemble),
                prior_weight=_prior_weight(ensemble),
                blend_note=_blend_note(ensemble),
            )
        )

        assert "Brier" in page._blend_note.text()
        assert "смесь" in page._blend_note.text()
    finally:
        page.close()


def test_without_a_blend_the_card_says_so(qt_app) -> None:
    page = _page(qt_app)
    try:
        page._apply_training(_state(scorer_kind="learned"))

        assert page._blend_tile.value.text() == "—"
        assert "Смеси нет" in page._blend_note.text()
    finally:
        page.close()

"""Встроенная модель: стартовая, но не хозяйская.

Релиз должен сразу давать не приор, а обученную модель, и при этом не выдавать
чужие данные за собственные. Три правила, которые здесь закреплены:

* нет личной модели — берётся встроенная;
* модель командира сильнее встроенной и не перезаписывается ею;
* отсутствие или поломка встроенного файла не ломает приложение.
"""

from __future__ import annotations

import json
import shutil
from pathlib import Path

import pytest

from stratum_desktop.model import FEATURES_VERSION, LogisticScorer, PriorScorer
from stratum_desktop.settings import resource_path
from stratum_desktop.state import BUNDLED_MODEL, ModelStore


def _bundled_path() -> Path:
    return resource_path(BUNDLED_MODEL)


def _require_bundled() -> Path:
    path = _bundled_path()
    if not path.is_file():
        pytest.skip("встроенная модель не собрана в этом дереве")
    return path


def test_the_shipped_build_carries_a_trained_model() -> None:
    """The release must not start every commander on the prior."""
    path = _require_bundled()

    payload = json.loads(path.read_text(encoding="utf-8"))

    assert payload["kind"] == "learned"
    assert payload["features_version"] == FEATURES_VERSION
    assert len(payload["weights"]) == len(payload["feature_names"])
    assert payload["metrics"]["n_positives"] > 0
    assert payload["holdout"]["auc"] > payload["metrics"]["baseline_auc"]


def test_a_commander_without_a_model_gets_the_bundled_one(tmp_path: Path) -> None:
    _require_bundled()
    store = ModelStore(tmp_path / "model.json")

    scorer = store.load()

    assert isinstance(scorer, LogisticScorer)
    assert store.warnings, "встроенная модель обязана назвать себя"
    assert any("данных автора" in text for text in store.warnings)


def test_the_bundled_model_is_not_written_into_the_profile(tmp_path: Path) -> None:
    # Loading must not create model.json: the profile stays empty until the
    # commander publishes their own.
    _require_bundled()
    store = ModelStore(tmp_path / "model.json")

    store.load()

    assert not (tmp_path / "model.json").exists()


def test_a_commander_model_wins_over_the_bundled_one(tmp_path: Path) -> None:
    _require_bundled()
    personal = tmp_path / "model.json"
    payload = json.loads(_require_bundled().read_text(encoding="utf-8"))
    payload["version"] = 7
    personal.write_text(json.dumps(payload), encoding="utf-8")

    store = ModelStore(personal)
    scorer = store.load()

    assert isinstance(scorer, LogisticScorer)
    assert scorer.version == 7
    assert store.warnings == []


def test_a_missing_bundle_falls_back_to_the_prior(tmp_path: Path) -> None:
    store = ModelStore(tmp_path / "model.json", bundled=tmp_path / "absent.json")

    scorer = store.load()

    assert isinstance(scorer, PriorScorer)
    assert store.warnings == []


def test_a_broken_bundle_falls_back_to_the_prior(tmp_path: Path) -> None:
    broken = tmp_path / "broken.json"
    broken.write_text("not json", encoding="utf-8")
    store = ModelStore(tmp_path / "model.json", bundled=broken)

    scorer = store.load()

    assert isinstance(scorer, PriorScorer)


def test_the_bundle_has_a_provenance_passport() -> None:
    _require_bundled()
    passport = _bundled_path().with_name("bundled_model.provenance.json")

    assert passport.is_file()
    payload = json.loads(passport.read_text(encoding="utf-8"))
    assert payload["rows"] > 0
    assert payload["features_version"] == FEATURES_VERSION
    assert "автора" in payload["note"]

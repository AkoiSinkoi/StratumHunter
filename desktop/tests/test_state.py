from __future__ import annotations

import json
from pathlib import Path

from stratum_desktop.galaxy import Body
from stratum_desktop.model import (
    FEATURE_NAMES,
    LogisticScorer,
    PriorScorer,
    TrainingRow,
    extract_features,
    fit,
)
from stratum_desktop.state import AppPaths, ModelStore, refit
from stratum_desktop.schema import CURRENT_SCHEMA_VERSION


def body(temperature: float, gravity: float, pressure: float) -> Body:
    return Body(
        id64=1,
        system_id64=1,
        name="Test A 1",
        atmosphere="Thin Carbon dioxide",
        gravity=gravity,
        temperature=temperature,
        pressure=pressure,
        radius=2000.0,
        earth_masses=0.02,
    )


def rows() -> list[TrainingRow]:
    positives = [
        TrainingRow(
            features=extract_features(body(180.0 + index % 5, 0.2, 0.03)),
            label=1,
            group=index,
        )
        for index in range(45)
    ]
    negatives = [
        TrainingRow(
            features=extract_features(body(232.0 + index % 4, 0.56, 0.09)),
            label=0,
            group=500 + index,
        )
        for index in range(15)
    ]
    return positives + negatives


def test_paths_live_in_one_directory(tmp_path: Path) -> None:
    paths = AppPaths(tmp_path / "app").ensure()

    assert paths.directory.is_dir()
    assert paths.cache.is_dir()
    assert paths.settings.name == "settings.json"
    assert paths.observations.name == "observations.jsonl"
    assert paths.model.name == "model.json"


def test_store_without_a_model_returns_the_prior(tmp_path: Path) -> None:
    assert isinstance(ModelStore(tmp_path / "model.json").load(), PriorScorer)


def test_store_saves_and_loads_the_weights(tmp_path: Path) -> None:
    result = fit(rows())
    assert result.scorer is not None
    store = ModelStore(tmp_path / "model.json")

    store.save(result.scorer)
    loaded = store.load()

    assert isinstance(loaded, LogisticScorer)
    assert loaded.weights == result.scorer.weights
    assert loaded.metrics.n_positives == 45
    assert loaded.trained_at


def test_store_does_not_persist_the_prior(tmp_path: Path) -> None:
    store = ModelStore(tmp_path / "model.json")
    store.save(PriorScorer())

    assert not store.path.exists()


def test_store_writes_the_schema_version(tmp_path: Path) -> None:
    result = fit(rows())
    assert result.scorer is not None
    store = ModelStore(tmp_path / "model.json")

    store.save(result.scorer)

    payload = json.loads(store.path.read_text(encoding="utf-8"))
    assert payload["schema_version"] == CURRENT_SCHEMA_VERSION


def test_store_reads_a_legacy_model_and_restamps_it(tmp_path: Path) -> None:
    result = fit(rows())
    assert result.scorer is not None
    store = ModelStore(tmp_path / "model.json")
    store.save(result.scorer)
    payload = json.loads(store.path.read_text(encoding="utf-8"))
    payload.pop("schema_version")
    store.path.write_text(json.dumps(payload), encoding="utf-8")

    loaded = store.load()

    assert isinstance(loaded, LogisticScorer)
    assert store.warnings == []
    store.save(loaded)
    assert (
        json.loads(store.path.read_text(encoding="utf-8"))["schema_version"]
        == CURRENT_SCHEMA_VERSION
    )


def test_store_refuses_a_newer_schema(tmp_path: Path) -> None:
    result = fit(rows())
    assert result.scorer is not None
    store = ModelStore(tmp_path / "model.json")
    payload = result.scorer.to_dict()
    payload["schema_version"] = CURRENT_SCHEMA_VERSION + 1
    store.path.write_text(json.dumps(payload), encoding="utf-8")

    assert isinstance(store.load(), PriorScorer)
    assert any("schema_version" in item for item in store.warnings)


def test_store_ignores_a_model_with_other_features(tmp_path: Path) -> None:
    store = ModelStore(tmp_path / "model.json")
    payload = {
        "kind": "learned",
        "feature_names": list(FEATURE_NAMES[:-1]),
        "weights": [0.0] * (len(FEATURE_NAMES) - 1),
        "metrics": {},
        "trained_at": "",
    }
    store.path.write_text(json.dumps(payload), encoding="utf-8")

    assert isinstance(store.load(), PriorScorer)


def test_store_ignores_broken_json(tmp_path: Path) -> None:
    store = ModelStore(tmp_path / "model.json")
    store.path.write_text("{broken", encoding="utf-8")

    assert isinstance(store.load(), PriorScorer)


def test_store_clear_removes_the_model(tmp_path: Path) -> None:
    result = fit(rows())
    assert result.scorer is not None
    store = ModelStore(tmp_path / "model.json")
    store.save(result.scorer)

    store.clear()

    assert not store.path.exists()
    assert isinstance(store.load(), PriorScorer)


def test_refit_persists_a_good_model(tmp_path: Path) -> None:
    store = ModelStore(tmp_path / "model.json")

    result = refit(store, rows())

    assert result.ok
    assert store.path.is_file()


def test_refit_keeps_the_old_model_when_the_sample_is_too_small(
    tmp_path: Path,
) -> None:
    store = ModelStore(tmp_path / "model.json")
    assert refit(store, rows()).ok
    saved = store.path.read_text(encoding="utf-8")

    result = refit(store, rows()[:5])

    assert not result.ok
    assert result.reason
    assert store.path.read_text(encoding="utf-8") == saved


def test_publish_versions_the_model_and_rollback_restores_the_previous(
    tmp_path: Path,
) -> None:
    store = ModelStore(tmp_path / "model.json")
    first = fit(rows()).scorer
    assert first is not None
    published_first = store.publish(
        first, dataset_hash="sha1:first", reason="first publication"
    )
    published_second = store.publish(
        first, dataset_hash="sha1:second", reason="second publication"
    )

    assert published_first.version == 1
    assert published_second.version == 2
    assert [item.version for item in store.history()] == [1, 2]
    assert isinstance(store.load(), LogisticScorer)
    assert store.load().version == 2  # type: ignore[union-attr]

    outcome = store.rollback(reason="regression on the holdout")

    assert outcome.ok
    assert outcome.from_version == 2
    assert outcome.to_version == 1
    assert outcome.log_written
    assert isinstance(store.load(), LogisticScorer)
    assert store.load().version == 1  # type: ignore[union-attr]
    log = store.rollback_log.read_text(encoding="utf-8").strip().splitlines()
    assert len(log) == 1
    payload = json.loads(log[0])
    assert payload["from_version"] == 2
    assert payload["to_version"] == 1
    assert payload["reason"] == "regression on the holdout"


def test_publish_requires_a_dataset_hash_and_a_reason(tmp_path: Path) -> None:
    store = ModelStore(tmp_path / "model.json")
    scorer = fit(rows()).scorer
    assert scorer is not None

    for dataset_hash, reason in (("", "reason"), ("sha1:x", "   ")):
        try:
            store.publish(scorer, dataset_hash=dataset_hash, reason=reason)
        except ValueError as exc:
            assert "required" in str(exc)
        else:  # pragma: no cover - a missing check is the failure
            raise AssertionError("publish accepted an empty field")


def test_rollback_without_a_previous_version_is_refused(tmp_path: Path) -> None:
    store = ModelStore(tmp_path / "model.json")
    scorer = fit(rows()).scorer
    assert scorer is not None
    store.publish(scorer, dataset_hash="sha1:only", reason="only version")

    outcome = store.rollback()

    assert not outcome.ok
    assert "no previous" in outcome.reason
    assert not store.rollback_log.exists()

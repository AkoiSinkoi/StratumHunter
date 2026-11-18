"""Where the app keeps its files, and how the trained weights are stored."""

from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path

from .model import FitResult, LogisticScorer, PriorScorer, Scorer, TrainingRow, fit
from .schema import UnsupportedSchema, migrate, refusal, stamp
from .settings import SettingsStore


@dataclass(frozen=True)
class AppPaths:
    directory: Path

    @property
    def settings(self) -> Path:
        return self.directory / "settings.json"

    @property
    def observations(self) -> Path:
        return self.directory / "observations.jsonl"

    @property
    def feedback(self) -> Path:
        return self.directory / "feedback.jsonl"

    @property
    def model(self) -> Path:
        return self.directory / "model.json"

    @property
    def stats(self) -> Path:
        return self.directory / "stats.json"

    @property
    def ships(self) -> Path:
        #: Extra hulls discovered in the journal, on top of the built-in roster.
        return self.directory / "ships.json"

    @property
    def cache(self) -> Path:
        return self.directory / "cache"

    def ensure(self) -> AppPaths:
        self.directory.mkdir(parents=True, exist_ok=True)
        self.cache.mkdir(parents=True, exist_ok=True)
        return self

    @classmethod
    def default(cls) -> AppPaths:
        return cls(SettingsStore().directory)


class ModelStore:
    """Serialised weights, versioned by the feature list and schema.

    A model trained by an older build is ignored rather than silently
    misinterpreted: the feature order is part of the format.  A file written
    by a **newer** build is refused with a warning for the same reason.
    """

    def __init__(self, path: Path) -> None:
        self.path = path
        #: Why a saved model was not used, for the caller to display.
        self.warnings: list[str] = []

    def load(self) -> Scorer:
        self.warnings = []
        if not self.path.is_file():
            return PriorScorer()
        try:
            with self.path.open("r", encoding="utf-8") as handle:
                payload = json.load(handle)
        except (OSError, ValueError):
            return PriorScorer()
        if not isinstance(payload, dict):
            return PriorScorer()
        try:
            payload = migrate(payload)
        except UnsupportedSchema as exc:
            self.warnings.append(refusal("файл модели", exc))
            return PriorScorer()
        if payload.get("kind") != "learned":
            return PriorScorer()
        try:
            return LogisticScorer.from_dict(payload)
        except (TypeError, ValueError):
            return PriorScorer()

    def save(self, scorer: Scorer) -> None:
        if not isinstance(scorer, LogisticScorer):
            return
        self.path.parent.mkdir(parents=True, exist_ok=True)
        temporary = self.path.with_suffix(".tmp")
        with temporary.open("w", encoding="utf-8") as handle:
            json.dump(
                stamp(scorer.to_dict()), handle, ensure_ascii=False, indent=2
            )
        temporary.replace(self.path)

    def clear(self) -> None:
        if self.path.exists():
            self.path.unlink()


def refit(
    model_store: ModelStore, rows: list[TrainingRow]
) -> FitResult:
    """Fit and persist, keeping the previous model when the sample is too small."""
    result = fit(rows)
    if result.scorer is not None:
        model_store.save(result.scorer)
    return result


__all__ = ["AppPaths", "ModelStore", "refit"]

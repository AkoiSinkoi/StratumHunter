"""Where the app keeps its files, and how the trained weights are stored."""

from __future__ import annotations

import json
from dataclasses import dataclass, replace
from datetime import UTC, datetime
from pathlib import Path

from .model import (
    FEATURES_VERSION,
    FitResult,
    LogisticScorer,
    PriorScorer,
    Scorer,
    TrainingRow,
    fit,
)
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
    def reviews(self) -> Path:
        return self.directory / "surprise-reviews.jsonl"

    @property
    def model(self) -> Path:
        return self.directory / "model.json"

    @property
    def models(self) -> Path:
        #: Immutable published versions, so the active file can be rolled back.
        return self.directory / "models"

    @property
    def model_rollbacks(self) -> Path:
        return self.directory / "model-rollbacks.jsonl"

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


@dataclass(frozen=True)
class RollbackResult:
    """Outcome of a rollback request, including the reason when it refused."""

    scorer: LogisticScorer | None
    reason: str
    from_version: int = 0
    to_version: int = 0
    dataset_hash: str = ""
    log_written: bool = False

    @property
    def ok(self) -> bool:
        return self.scorer is not None


class ModelStore:
    """Serialised weights, versioned by the feature list and schema.

    A model trained by an older build is ignored rather than silently
    misinterpreted: the feature order is part of the format.  A file written
    by a **newer** build is refused with a warning for the same reason.
    """

    def __init__(
        self,
        path: Path,
        *,
        history_directory: Path | None = None,
        rollback_log: Path | None = None,
    ) -> None:
        self.path = path
        self.history_directory = history_directory or path.parent / "models"
        self.rollback_log = rollback_log or path.parent / "model-rollbacks.jsonl"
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
        """Write the active model and keep an immutable versioned copy.

        ``save`` is the compatibility path used by ``refit`` and old callers.
        Publication should use :meth:`publish`, which additionally demands the
        dataset hash and a reason.
        """
        if not isinstance(scorer, LogisticScorer):
            return
        version = scorer.version or self._next_version()
        artifact = replace(scorer, version=version)
        self._write_active(artifact)
        self._archive(artifact)

    def publish(
        self,
        scorer: LogisticScorer,
        *,
        dataset_hash: str,
        reason: str,
        features_version: int = FEATURES_VERSION,
    ) -> LogisticScorer:
        """Publish a new version only after the caller's gate has approved it."""
        if not isinstance(scorer, LogisticScorer):
            raise ValueError("publish: a learned scorer is required")
        if not dataset_hash.strip():
            raise ValueError("publish: dataset_hash is required")
        if not reason.strip():
            raise ValueError("publish: reason is required")
        version = self._next_version()
        artifact = replace(
            scorer,
            version=version,
            dataset_hash=dataset_hash.strip(),
            reason=reason.strip(),
            features_version=features_version,
        )
        self._write_active(artifact)
        self._archive(artifact)
        return artifact

    def history(self) -> list[LogisticScorer]:
        """Every readable published version, oldest first."""
        found: list[LogisticScorer] = []
        if not self.history_directory.is_dir():
            return found
        for path in sorted(self.history_directory.glob("v*.json")):
            try:
                with path.open("r", encoding="utf-8") as handle:
                    payload = json.load(handle)
                if not isinstance(payload, dict):
                    continue
                payload = migrate(payload)
                if payload.get("kind") != "learned":
                    continue
                found.append(LogisticScorer.from_dict(payload))
            except (OSError, ValueError, TypeError, UnsupportedSchema):
                continue
        return found

    def rollback(self, *, reason: str = "") -> RollbackResult:
        """Restore the previous published version and write an audit line."""
        current = self.load()
        if not isinstance(current, LogisticScorer):
            return RollbackResult(
                scorer=None,
                reason="rollback: there is no active learned model",
            )
        previous = [
            scorer
            for scorer in self.history()
            if scorer.version != current.version and scorer.version > 0
        ]
        if not previous:
            return RollbackResult(
                scorer=None,
                reason=(
                    "rollback: no previous published version is available"
                ),
            )
        target = max(previous, key=lambda scorer: scorer.version)
        self._write_active(target)
        note = reason.strip() or "manual rollback"
        log_error = ""
        try:
            self._append_rollback(current, target, note)
        except OSError as exc:
            log_error = str(exc)
        return RollbackResult(
            scorer=target,
            reason=(
                f"rolled back to v{target.version}; audit log failed: {log_error}"
                if log_error
                else f"rolled back to v{target.version}"
            ),
            from_version=current.version,
            to_version=target.version,
            dataset_hash=target.dataset_hash,
            log_written=not log_error,
        )

    def _write_active(self, scorer: LogisticScorer) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        temporary = self.path.with_suffix(".tmp")
        with temporary.open("w", encoding="utf-8") as handle:
            json.dump(
                stamp(scorer.to_dict()), handle, ensure_ascii=False, indent=2
            )
            handle.flush()
        temporary.replace(self.path)

    def _archive(self, scorer: LogisticScorer) -> None:
        self.history_directory.mkdir(parents=True, exist_ok=True)
        target = self.history_directory / f"v{scorer.version:04d}.json"
        temporary = target.with_suffix(".tmp")
        with temporary.open("w", encoding="utf-8") as handle:
            json.dump(
                stamp(scorer.to_dict()), handle, ensure_ascii=False, indent=2
            )
            handle.flush()
        temporary.replace(target)

    def _next_version(self) -> int:
        versions = [scorer.version for scorer in self.history()]
        current = self.load()
        if isinstance(current, LogisticScorer):
            versions.append(current.version)
        return max(versions, default=0) + 1

    def _append_rollback(
        self,
        current: LogisticScorer,
        target: LogisticScorer,
        reason: str,
    ) -> None:
        self.rollback_log.parent.mkdir(parents=True, exist_ok=True)
        payload = {
            "schema_version": 1,
            "at": datetime.now(UTC).isoformat(timespec="seconds"),
            "from_version": current.version,
            "to_version": target.version,
            "from_dataset_hash": current.dataset_hash,
            "to_dataset_hash": target.dataset_hash,
            "from_brier": current.metrics.brier,
            "to_brier": target.metrics.brier,
            "from_auc": current.metrics.auc,
            "to_auc": target.metrics.auc,
            "reason": reason,
        }
        with self.rollback_log.open("a", encoding="utf-8") as handle:
            handle.write(
                json.dumps(payload, ensure_ascii=False, sort_keys=False)
                + "\n"
            )
            handle.flush()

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


__all__ = ["AppPaths", "ModelStore", "RollbackResult", "refit"]

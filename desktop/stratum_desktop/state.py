"""Where the app keeps its files, and how the trained weights are stored."""

from __future__ import annotations

import json
import re
from collections.abc import Callable
from dataclasses import dataclass, replace
from datetime import UTC, datetime
from pathlib import Path

from .model import (
    FEATURES_VERSION,
    EnsembleScorer,
    FitResult,
    LogisticScorer,
    PriorScorer,
    Scorer,
    TrainingRow,
    fit,
)
from .schema import UnsupportedSchema, atomic_write_json, migrate, refusal, stamp
from .settings import SettingsStore

#: ``v0003.json`` is an archive, ``v0003.tmp`` a half-written one.
_ARCHIVE_NAME = re.compile(r"^v(\d+)\.(?:json|tmp)$")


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
        now: Callable[[], datetime] | None = None,
    ) -> None:
        self.path = path
        self.history_directory = history_directory or path.parent / "models"
        self.rollback_log = rollback_log or path.parent / "model-rollbacks.jsonl"
        #: Injectable UTC clock, so a test can pin the audit-log timestamp.
        self._now = now or (lambda: datetime.now(UTC))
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
        if payload.get("kind") == "ensemble":
            try:
                return EnsembleScorer.from_dict(payload)
            except (TypeError, ValueError):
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
        if not isinstance(scorer, (LogisticScorer, EnsembleScorer)):
            return
        version = scorer.version or self._next_version()
        artifact = replace(scorer, version=version)
        # The archive comes first: if the second write fails, the active file is
        # still the previous model, which has an intact versioned copy.
        self._archive(artifact)
        self._write_active(artifact)

    def publish(
        self,
        scorer: LogisticScorer | EnsembleScorer,
        *,
        dataset_hash: str,
        reason: str,
        features_version: int = FEATURES_VERSION,
    ) -> LogisticScorer | EnsembleScorer:
        """Publish a new version only after the caller's gate has approved it."""
        if not isinstance(scorer, (LogisticScorer, EnsembleScorer)):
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
        # Archive first: a crash between the two renames leaves the previous
        # active model untouched, and the new version is already on disk.
        self._archive(artifact)
        self._write_active(artifact)
        return artifact

    def history(self) -> list[LogisticScorer | EnsembleScorer]:
        """Every readable published version, oldest first."""
        found: list[LogisticScorer | EnsembleScorer] = []
        if not self.history_directory.is_dir():
            return found
        for path in sorted(self.history_directory.glob("v*.json")):
            try:
                with path.open("r", encoding="utf-8") as handle:
                    payload = json.load(handle)
                if not isinstance(payload, dict):
                    continue
                payload = migrate(payload)
                if payload.get("kind") == "ensemble":
                    found.append(EnsembleScorer.from_dict(payload))
                elif payload.get("kind") == "learned":
                    found.append(LogisticScorer.from_dict(payload))
            except (OSError, ValueError, TypeError, UnsupportedSchema):
                continue
        return found

    def rollback(self, *, reason: str = "") -> RollbackResult:
        """Restore the previous published version and write an audit line."""
        current = self.load()
        if not isinstance(current, (LogisticScorer, EnsembleScorer)):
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

    def _write_active(self, scorer: LogisticScorer | EnsembleScorer) -> None:
        atomic_write_json(self.path, stamp(scorer.to_dict()))

    def _archive(self, scorer: LogisticScorer | EnsembleScorer) -> None:
        target = self.history_directory / f"v{scorer.version:04d}.json"
        atomic_write_json(target, stamp(scorer.to_dict()))

    def _next_version(self) -> int:
        """One past every version number on disk, readable or not.

        A previous publish may have died between the two renames, leaving a
        ``vNNNN.tmp`` or a ``vNNNN.json`` this build cannot parse.  Counting
        only the readable archives would hand out a number that is already
        taken, so the version is derived from the names themselves (and from
        the active model, which stays the newest even when its archive is
        unreadable).
        """
        versions: list[int] = []
        if self.history_directory.is_dir():
            for path in self.history_directory.iterdir():
                match = _ARCHIVE_NAME.match(path.name)
                if match is not None:
                    versions.append(int(match.group(1)))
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
            "at": self._now().isoformat(timespec="seconds"),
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

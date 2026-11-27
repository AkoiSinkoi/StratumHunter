"""L-4: the commander's verdict on a contradiction.

A surprise is not automatically a training label change.  The model may have
been wrong, the gate rule may have been wrong, the journal may describe an old
build, or the commander may simply have skipped the body.  This module stores
that verdict separately from the evidence: ``surprise-reviews.jsonl`` is
append-only, and the last line for a key wins.

Only ``unreviewed``, ``model_error`` and ``rule_error`` remain trainable.  A
reviewed contradiction with any other resolution is omitted from the dataset,
because the stored evidence no longer describes a trustworthy label.
"""

from __future__ import annotations

import json
import os
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Mapping

from .journal import default_journal_directory
from .labeling import SURPRISE_KINDS, _fold
from .schema import (
    CURRENT_SCHEMA_VERSION,
    UnsupportedSchema,
    migrate,
    refusal,
    stamp,
)

#: Reviews share the build-wide marker, so a line from a newer build is
#: refused exactly like a newer ``settings.json`` or ``model.json``.
REVIEW_SCHEMA_VERSION = CURRENT_SCHEMA_VERSION

RESOLUTION_UNREVIEWED = "unreviewed"
RESOLUTION_MODEL_ERROR = "model_error"
RESOLUTION_RULE_ERROR = "rule_error"
RESOLUTION_STALE_DATA = "stale_data"
RESOLUTION_PLAYER_SKIPPED = "player_skipped"
RESOLUTION_BAD_EVIDENCE = "bad_evidence"

RESOLUTIONS = (
    RESOLUTION_UNREVIEWED,
    RESOLUTION_MODEL_ERROR,
    RESOLUTION_RULE_ERROR,
    RESOLUTION_STALE_DATA,
    RESOLUTION_PLAYER_SKIPPED,
    RESOLUTION_BAD_EVIDENCE,
)

RESOLUTION_TITLES = {
    RESOLUTION_UNREVIEWED: "не разобрано",
    RESOLUTION_MODEL_ERROR: "ошибка модели",
    RESOLUTION_RULE_ERROR: "ошибка правила",
    RESOLUTION_STALE_DATA: "устаревшие данные",
    RESOLUTION_PLAYER_SKIPPED: "пропущено",
    RESOLUTION_BAD_EVIDENCE: "плохое доказательство",
}

#: Resolutions that keep the row in training.  ``model_error`` and
#: ``rule_error`` are real contradictions the next fit should learn from;
#: the rest describe evidence that must not teach the model.
TRAINABLE_RESOLUTIONS = (
    RESOLUTION_UNREVIEWED,
    RESOLUTION_MODEL_ERROR,
    RESOLUTION_RULE_ERROR,
)
EXCLUDED_RESOLUTIONS = tuple(
    resolution
    for resolution in RESOLUTIONS
    if resolution not in TRAINABLE_RESOLUTIONS
)

SurpriseKey = tuple[str, int, str]


class ReviewError(Exception):
    """A review record or path that cannot be used."""


@dataclass(frozen=True, slots=True)
class ReviewEntry:
    """One commander verdict, keyed like :class:`~stratum_desktop.labeling.Surprise`."""

    kind: str
    system_id64: int
    body_name: str
    resolution: str
    note: str = ""
    reviewed_at: str = ""
    system_name: str = ""
    label: str = ""
    predicted: float | None = None
    #: Injectable UTC clock, so a test can pin ``reviewed_at``.
    now: Callable[[], datetime] | None = field(
        default=None, repr=False, compare=False
    )

    def __post_init__(self) -> None:
        if self.kind not in SURPRISE_KINDS:
            raise ValueError(f"kind: неизвестный вид {self.kind!r}")
        if self.resolution not in RESOLUTIONS:
            raise ValueError(f"resolution: неизвестный разбор {self.resolution!r}")
        if self.system_id64 < 0:
            raise ValueError("system_id64: не может быть отрицательным")
        body = self.body_name.strip()
        if not body:
            raise ValueError("body_name: пустое имя тела")
        if self.predicted is not None and not 0.0 <= self.predicted <= 1.0:
            raise ValueError("predicted: вероятность должна быть от 0 до 1")
        object.__setattr__(self, "body_name", body)
        object.__setattr__(self, "note", self.note.strip())
        object.__setattr__(self, "system_name", self.system_name.strip())
        object.__setattr__(self, "label", self.label.strip())
        if not self.reviewed_at.strip():
            clock = self.now or (lambda: datetime.now(UTC))
            object.__setattr__(
                self,
                "reviewed_at",
                clock().isoformat(timespec="seconds"),
            )

    @property
    def key(self) -> SurpriseKey:
        return (self.kind, self.system_id64, _fold(self.body_name))

    def to_dict(self) -> dict[str, Any]:
        return stamp(
            {
                "kind": self.kind,
                "system_id64": self.system_id64,
                "system_name": self.system_name,
                "body_name": self.body_name,
                "label": self.label,
                "predicted": self.predicted,
                "resolution": self.resolution,
                "note": self.note,
                "reviewed_at": self.reviewed_at,
            }
        )

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> ReviewEntry:
        predicted = data.get("predicted")
        if predicted is not None:
            try:
                predicted = float(predicted)
            except (TypeError, ValueError) as exc:
                raise ValueError("predicted: не число") from exc
        return cls(
            kind=str(data.get("kind", "")).strip(),
            system_id64=_as_int(data.get("system_id64")),
            body_name=str(data.get("body_name", "")).strip(),
            resolution=str(data.get("resolution", "")).strip(),
            note=str(data.get("note", "")).strip(),
            reviewed_at=str(data.get("reviewed_at", "")).strip(),
            system_name=str(data.get("system_name", "")).strip(),
            label=str(data.get("label", "")).strip(),
            predicted=predicted,
        )


@dataclass
class ReviewState:
    """Last verdict per contradiction key."""

    entries: dict[SurpriseKey, ReviewEntry] = field(default_factory=dict)
    warnings: list[str] = field(default_factory=list)

    def entry_for(
        self, kind: str, system_id64: int, body_name: str
    ) -> ReviewEntry | None:
        return self.entries.get((kind, system_id64, _fold(body_name)))

    def resolution_for(
        self, kind: str, system_id64: int, body_name: str
    ) -> str:
        entry = self.entry_for(kind, system_id64, body_name)
        return entry.resolution if entry is not None else RESOLUTION_UNREVIEWED

    def is_excluded(self, kind: str, system_id64: int, body_name: str) -> bool:
        return self.resolution_for(kind, system_id64, body_name) in EXCLUDED_RESOLUTIONS

    @property
    def reviewed(self) -> int:
        return sum(
            1
            for entry in self.entries.values()
            if entry.resolution != RESOLUTION_UNREVIEWED
        )

    def counts(self) -> dict[str, int]:
        result = {resolution: 0 for resolution in RESOLUTIONS}
        for entry in self.entries.values():
            result[entry.resolution] += 1
        return result


def _as_int(value: object) -> int:
    if isinstance(value, int) and not isinstance(value, bool):
        return value
    try:
        return int(str(value))
    except (TypeError, ValueError):
        return 0


class ReviewStore:
    """Append-only ``surprise-reviews.jsonl``.

    A changed verdict is a new line, not an edit.  :meth:`load` keeps the last
    line per key, which makes the file a small audit log and keeps a crash in
    the middle of a rewrite from losing earlier verdicts.
    """

    def __init__(self, path: Path | str) -> None:
        self.path = Path(path)
        self._reject_saved_games()
        self.warnings: list[str] = []

    def _reject_saved_games(self) -> None:
        protected = default_journal_directory()
        if protected is None:
            return
        try:
            self.path.resolve().relative_to(protected.resolve())
        except ValueError:
            return
        raise ReviewError(
            "surprise-reviews.jsonl нельзя писать в Saved Games: "
            "папка игры только для чтения"
        )

    def load(self) -> ReviewState:
        state = ReviewState()
        if not self.path.exists():
            self.warnings = []
            return state
        try:
            lines = self.path.read_text(encoding="utf-8").splitlines()
        except OSError as exc:
            raise ReviewError(f"surprise-reviews.jsonl: не удалось прочитать ({exc})") from exc
        for number, line in enumerate(lines, start=1):
            if not line.strip():
                continue
            try:
                payload = json.loads(line)
            except json.JSONDecodeError as exc:
                state.warnings.append(f"строка {number}: некорректный JSON ({exc})")
                continue
            if not isinstance(payload, dict):
                state.warnings.append(f"строка {number}: ожидался объект")
                continue
            try:
                payload = migrate(payload)
            except UnsupportedSchema as exc:
                # A line written by a newer build must not be reinterpreted.
                state.warnings.append(refusal(f"строка {number}", exc))
                continue
            try:
                entry = ReviewEntry.from_dict(payload)
            except ValueError as exc:
                state.warnings.append(f"строка {number}: {exc}")
                continue
            state.entries[entry.key] = entry
        self.warnings = list(state.warnings)
        return state

    def record(self, entry: ReviewEntry) -> None:
        """Append one verdict; the last line for its key wins on load."""
        self._reject_saved_games()
        self.path.parent.mkdir(parents=True, exist_ok=True)
        data = (
            json.dumps(
                entry.to_dict(),
                ensure_ascii=False,
                sort_keys=False,
                separators=(",", ":"),
            )
            + "\n"
        ).encode("utf-8")
        try:
            with self.path.open("ab") as handle:
                handle.write(data)
                handle.flush()
                os.fsync(handle.fileno())
        except OSError as exc:
            raise ReviewError(
                f"surprise-reviews.jsonl: не удалось записать ({exc})"
            ) from exc

    # A name that reads naturally at the call site.
    save = record


__all__ = [
    "EXCLUDED_RESOLUTIONS",
    "REVIEW_SCHEMA_VERSION",
    "RESOLUTIONS",
    "RESOLUTION_BAD_EVIDENCE",
    "RESOLUTION_MODEL_ERROR",
    "RESOLUTION_PLAYER_SKIPPED",
    "RESOLUTION_RULE_ERROR",
    "RESOLUTION_STALE_DATA",
    "RESOLUTION_TITLES",
    "RESOLUTION_UNREVIEWED",
    "ReviewEntry",
    "ReviewError",
    "ReviewState",
    "ReviewStore",
    "SurpriseKey",
    "TRAINABLE_RESOLUTIONS",
]

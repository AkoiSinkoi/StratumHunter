"""The feedback loop: entered find counts become training labels.

The user does not label planets one by one -- after a trip they enter *how many*
Stratum Tectonicas they found in a system.  That is weak supervision, so the
mapping to per-body labels is deliberately conservative:

* ``found > 0`` -- the ``found`` bodies the scorer ranked highest become
  positives; the rest of the system is **not** labelled, because the commander
  probably flew to the promising ones and skipped the rest;
* ``found == 0`` -- every candidate body the app listed becomes a negative, but
  only if the commander says the system was actually checked (an empty field
  means "did not fly there" and is ignored);
* a positive is a positive: if the count is wrong, the weights are wrong, and
  the app cannot tell.

The seed file ``data/seed_positives.jsonl`` adds the confirmed finds the
project already had (all 208 of them are landable HMC worlds), so the model has
a real positive class from the first run and only has to collect negatives.
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from .galaxy import Body
from .model import PriorScorer, TrainingRow, extract_features
from .settings import resource_path

SEED_FILE = "data/seed_positives.jsonl"


@dataclass
class SystemObservation:
    """One system the commander reported on."""

    system_id64: int
    system_name: str
    found: int
    bodies: list[Body] = field(default_factory=list)
    probabilities: list[float] = field(default_factory=list)
    observed_at: str = field(
        default_factory=lambda: datetime.now(UTC).isoformat(timespec="seconds")
    )

    def to_dict(self) -> dict[str, Any]:
        return {
            "system_id64": self.system_id64,
            "system_name": self.system_name,
            "found": self.found,
            "bodies": [body.to_dict() for body in self.bodies],
            "probabilities": self.probabilities,
            "observed_at": self.observed_at,
        }

    @classmethod
    def from_dict(cls, payload: dict[str, Any]) -> SystemObservation:
        bodies = [
            Body.from_dict(item)
            for item in payload.get("bodies") or []
            if isinstance(item, dict)
        ]
        return cls(
            system_id64=int(payload.get("system_id64") or 0),
            system_name=str(payload.get("system_name") or ""),
            found=max(0, int(payload.get("found") or 0)),
            bodies=bodies,
            probabilities=[
                float(value) for value in payload.get("probabilities") or []
            ],
            observed_at=str(payload.get("observed_at") or ""),
        )


class ObservationStore:
    """Append-only JSONL of reported systems."""

    def __init__(self, path: Path) -> None:
        self.path = path

    def load(self) -> list[SystemObservation]:
        if not self.path.is_file():
            return []
        observations: list[SystemObservation] = []
        try:
            with self.path.open("r", encoding="utf-8-sig") as handle:
                for line in handle:
                    line = line.strip()
                    if not line:
                        continue
                    try:
                        payload = json.loads(line)
                    except ValueError:
                        continue
                    if isinstance(payload, dict):
                        observations.append(SystemObservation.from_dict(payload))
        except OSError:
            return []
        return observations

    def append(self, observation: SystemObservation) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self.path.open("a", encoding="utf-8") as handle:
            handle.write(json.dumps(observation.to_dict(), ensure_ascii=False) + "\n")

    def replace(self, observations: list[SystemObservation]) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        temporary = self.path.with_suffix(".tmp")
        with temporary.open("w", encoding="utf-8") as handle:
            for observation in observations:
                handle.write(
                    json.dumps(observation.to_dict(), ensure_ascii=False) + "\n"
                )
        temporary.replace(self.path)

    def clear(self) -> None:
        if self.path.exists():
            self.path.unlink()


def load_seed(path: Path | None = None) -> list[Body]:
    """The confirmed finds shipped with the app (positives only)."""
    target = path or resource_path(SEED_FILE)
    if not target.is_file():
        return []
    bodies: list[Body] = []
    try:
        with target.open("r", encoding="utf-8-sig") as handle:
            for line in handle:
                line = line.strip()
                if not line:
                    continue
                try:
                    payload = json.loads(line)
                except ValueError:
                    # One damaged line must not cost the whole positive class.
                    continue
                if isinstance(payload, dict):
                    bodies.append(Body.from_dict(payload))
    except OSError:
        return []
    return bodies


def seed_training_rows(bodies: list[Body]) -> list[TrainingRow]:
    rows: list[TrainingRow] = []
    for body in bodies:
        rows.append(
            TrainingRow(
                features=extract_features(body),
                label=1,
                group=body.system_id64 or _group_from_name(body.name),
            )
        )
    return rows


def observation_training_rows(
    observations: list[SystemObservation],
) -> tuple[list[TrainingRow], int]:
    """Turn reported counts into labels; return rows and the number of systems used."""
    rows: list[TrainingRow] = []
    used = 0
    for observation in observations:
        bodies = observation.bodies
        if not bodies:
            continue
        used += 1
        if observation.found <= 0:
            for body in bodies:
                rows.append(
                    TrainingRow(
                        features=extract_features(body),
                        label=0,
                        group=observation.system_id64 or _group_from_name(body.name),
                    )
                )
            continue
        ranking = _rank(bodies, observation.probabilities)
        positives = min(observation.found, len(ranking))
        for position, body in enumerate(ranking):
            if position >= positives:
                continue
            rows.append(
                TrainingRow(
                    features=extract_features(body),
                    label=1,
                    group=observation.system_id64 or _group_from_name(body.name),
                )
            )
    return rows, used


def _rank(bodies: list[Body], probabilities: list[float]) -> list[Body]:
    if len(probabilities) == len(bodies):
        return [
            body
            for _, body in sorted(
                zip(probabilities, bodies), key=lambda item: -item[0]
            )
        ]
    prior = PriorScorer()
    return sorted(bodies, key=lambda body: -prior.probability(body))


def build_training_rows(
    seed: list[Body], observations: list[SystemObservation]
) -> tuple[list[TrainingRow], int]:
    observed_rows, systems_used = observation_training_rows(observations)
    return seed_training_rows(seed) + observed_rows, systems_used


def _group_from_name(name: str) -> int:
    import zlib

    return zlib.crc32(name.casefold().encode("utf-8")) + 1


__all__ = [
    "ObservationStore",
    "SystemObservation",
    "build_training_rows",
    "load_seed",
    "observation_training_rows",
    "seed_training_rows",
]

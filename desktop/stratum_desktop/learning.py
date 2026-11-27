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
project already had.  The raw dataset has 208 finds; the bundled file holds the
204 that survive the filters in ``tools/make_seed.py`` (a duplicate, a non-HMC
subtype or a missing field drops a record).  All 204 are landable HMC worlds, so
the model has a real positive class from the first run and only has to collect
negatives.  See ``docs/seed-provenance.md`` for the audit trail.

Journal confirmations upgrade the weak count label to exact ones.  When
``confirmed_bodies`` is present, those body names -- and only those -- become
positives.  If a name cannot be matched to a body in the system, the
observation is skipped for training instead of guessing a different body.
"""

from __future__ import annotations

import json
import zlib
from collections import defaultdict
from dataclasses import dataclass, field, replace
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from . import filter as predicate
from .filter import normalise_atmosphere
from .galaxy import Body
from .model import (
    STRATUM_SOFT_CEILING,
    PriorScorer,
    TrainingRow,
    extract_features,
)
from .schema import (
    CURRENT_SCHEMA_VERSION,
    UnsupportedSchema,
    migrate,
    stamp,
)
from .settings import resource_path

SEED_FILE = "data/seed_positives.jsonl"

#: Genus-level labels mined from Spansh DSS results; see ADR-0003.
CORPUS_FILE = "data/spansh_genus_labels.jsonl"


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
    #: Which scorer produced ``probabilities``.  ``"learned"`` means the
    #: positives were picked by the model's own ranking, so the label confirms
    #: that ranking instead of correcting it.
    scorer_kind: str = ""
    #: Exact body names confirmed by ``ScanOrganic``.  When set, training uses
    #: these names instead of the top-``found`` ranking.
    confirmed_bodies: list[str] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return {
            "system_id64": self.system_id64,
            "system_name": self.system_name,
            "found": self.found,
            "bodies": [body.to_dict() for body in self.bodies],
            "probabilities": self.probabilities,
            "observed_at": self.observed_at,
            "scorer_kind": self.scorer_kind,
            "confirmed_bodies": self.confirmed_bodies,
        }

    @classmethod
    def from_dict(cls, payload: dict[str, Any]) -> SystemObservation:
        bodies = [
            Body.from_dict(item)
            for item in payload.get("bodies") or []
            if isinstance(item, dict)
        ]
        return cls(
            system_id64=_as_int(payload.get("system_id64")),
            system_name=str(payload.get("system_name") or ""),
            found=max(0, _as_int(payload.get("found"))),
            bodies=bodies,
            probabilities=_as_floats(payload.get("probabilities")),
            observed_at=str(payload.get("observed_at") or ""),
            scorer_kind=str(payload.get("scorer_kind") or ""),
            confirmed_bodies=_as_names(payload.get("confirmed_bodies")),
        )


class ObservationStore:
    """Append-only JSONL of reported systems.

    A line whose ``schema_version`` this build does not understand is skipped
    but kept verbatim in :attr:`_preserved`, so a later ``replace()`` cannot
    erase a newer build's history.
    """

    def __init__(self, path: Path) -> None:
        self.path = path
        #: Problems found while loading, for the caller to display.
        self.warnings: list[str] = []
        self._preserved: list[str] = []

    def load(self) -> list[SystemObservation]:
        self.warnings = []
        self._preserved = []
        if not self.path.is_file():
            return []
        observations: list[SystemObservation] = []
        rejected = 0
        first_version: object = None
        try:
            with self.path.open("r", encoding="utf-8-sig") as handle:
                for raw_line in handle:
                    original = raw_line.rstrip("\r\n")
                    line = raw_line.strip()
                    if not line:
                        continue
                    try:
                        payload = json.loads(line)
                    except ValueError:
                        continue
                    if not isinstance(payload, dict):
                        continue
                    try:
                        payload = migrate(payload)
                    except UnsupportedSchema as exc:
                        # A newer build's line is kept as-is: skipping it is
                        # recoverable, dropping it on the next rewrite is not.
                        rejected += 1
                        if first_version is None:
                            first_version = exc.version
                        self._preserved.append(original)
                        continue
                    try:
                        observations.append(SystemObservation.from_dict(payload))
                    except (TypeError, ValueError):
                        # A hand-edited or half-written line must not take the
                        # whole learning history down with it.
                        continue
        except OSError:
            return []
        if rejected:
            self.warnings.append(
                f"журнал наблюдений: пропущено строк с неподдерживаемой "
                f"schema_version={first_version!r} (текущая "
                f"{CURRENT_SCHEMA_VERSION}): {rejected}; строки сохранены в файле"
            )
        return observations

    def append(self, observation: SystemObservation) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self.path.open("a", encoding="utf-8") as handle:
            handle.write(
                json.dumps(stamp(observation.to_dict()), ensure_ascii=False) + "\n"
            )

    def replace(self, observations: list[SystemObservation]) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        temporary = self.path.with_suffix(".tmp")
        with temporary.open("w", encoding="utf-8") as handle:
            for observation in observations:
                handle.write(
                    json.dumps(
                        stamp(observation.to_dict()), ensure_ascii=False
                    )
                    + "\n"
                )
            for line in self._preserved:
                handle.write(line + "\n")
        temporary.replace(self.path)

    def clear(self) -> None:
        if self.path.exists():
            self.path.unlink()
        self._preserved = []


@dataclass(frozen=True, slots=True)
class GenusLabel:
    """One DSS genus label mined from Spansh (ADR-0003).

    ``body`` carries only the fields known before FSS.  ``label`` is 1 when the
    published genus list contains Stratum and 0 when a completed DSS lists
    genera without it.  A body without a genus list never becomes a label, so
    "no data" stays unknown rather than turning into a negative.
    """

    body: Body
    label: int
    observed_at: str = ""
    region: str = ""


def load_genus_corpus(path: Path | None = None) -> list[GenusLabel]:
    """Read the mined genus corpus shipped next to the seed."""
    target = path or resource_path(CORPUS_FILE)
    if not target.is_file():
        return []
    labels: list[GenusLabel] = []
    try:
        with target.open("r", encoding="utf-8-sig") as handle:
            for line in handle:
                line = line.strip()
                if not line:
                    continue
                try:
                    payload = json.loads(line)
                except ValueError:
                    # One damaged line must not cost the whole corpus.
                    continue
                if not isinstance(payload, dict):
                    continue
                body = Body.from_dict(payload)
                if body.id64 <= 0 or body.system_id64 <= 0:
                    continue
                labels.append(
                    GenusLabel(
                        body=body,
                        label=1 if int(payload.get("label") or 0) else 0,
                        observed_at=str(payload.get("observed_at") or ""),
                        region=str(payload.get("system_region") or ""),
                    )
                )
    except OSError:
        return []
    return labels


def corpus_training_rows(
    labels: list[GenusLabel], *, inside_gate_only: bool = True
) -> list[TrainingRow]:
    """Turn mined genus labels into training rows with the frozen transform.

    ``inside_gate_only`` defaults to true because the scorer never sees a body
    outside the gate: both ``rank_systems`` and ``collect_candidates`` call
    ``is_candidate`` first.  Training on out-of-gate bodies would teach the
    model a distribution it can never be asked about -- measured on the Sol
    corpus, those 100 rows are all negatives clustered just under 165 K and
    they flip the holdout Brier from a win into a loss.  They stay in the file;
    only the training view is restricted, so the decision is reversible and
    testable.
    """
    rows: list[TrainingRow] = []
    for item in labels:
        if inside_gate_only and not _in_gate(item.body):
            continue
        rows.append(
            TrainingRow(
                features=extract_features(item.body),
                label=item.label,
                group=item.body.system_id64 or _group_from_name(item.body.name),
                observed_at=item.observed_at,
            )
        )
    return rows


def _in_gate(body: Body) -> bool:
    """The same gate the planner applies before it scores anything."""
    return predicate.is_candidate(
        atmosphere=body.atmosphere,
        gravity=body.gravity,
        temperature=body.temperature,
        pressure=body.pressure,
        subtype=body.subtype or predicate.HMC_SUBTYPE,
        include_extended=True,
    )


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


@dataclass(frozen=True, slots=True)
class SeedEnvelopeSummary:
    """The observed seed envelope, shared by the audit and the route tab."""

    total: int
    max_temperature: float
    above_soft_ceiling: int
    soft_ceiling: float
    envelopes: dict[str, dict[str, float | int]]


def seed_envelope_summary(bodies: list[Body]) -> SeedEnvelopeSummary:
    """Group confirmed seed bodies by atmosphere and measure their T/g/P box."""
    grouped: dict[str, list[Body]] = defaultdict(list)
    for body in bodies:
        grouped[normalise_atmosphere(body.atmosphere)].append(body)

    envelopes: dict[str, dict[str, float | int]] = {}
    for atmosphere, items in sorted(grouped.items()):
        temperatures = [
            float(item.temperature)
            for item in items
            if item.temperature is not None
        ]
        gravities = [
            float(item.gravity) for item in items if item.gravity is not None
        ]
        pressures = [
            float(item.pressure) for item in items if item.pressure is not None
        ]
        envelopes[atmosphere] = {
            "count": len(items),
            "min_temperature": min(temperatures) if temperatures else 0.0,
            "max_temperature": max(temperatures) if temperatures else 0.0,
            "min_gravity": min(gravities) if gravities else 0.0,
            "max_gravity": max(gravities) if gravities else 0.0,
            "min_pressure": min(pressures) if pressures else 0.0,
            "max_pressure": max(pressures) if pressures else 0.0,
        }

    all_temperatures = [
        float(body.temperature)
        for body in bodies
        if body.temperature is not None
    ]
    return SeedEnvelopeSummary(
        total=len(bodies),
        max_temperature=max(all_temperatures) if all_temperatures else 0.0,
        above_soft_ceiling=sum(
            1
            for body in bodies
            if body.temperature is not None
            and body.temperature > STRATUM_SOFT_CEILING
        ),
        soft_ceiling=STRATUM_SOFT_CEILING,
        envelopes=envelopes,
    )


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
    for observation in merge_observations([], observations):
        bodies = observation.bodies
        if not bodies:
            continue
        if observation.scorer_kind == "journal" and not observation.confirmed_bodies:
            # A journal find whose body name could not be resolved is still a
            # real find for statistics, but it cannot label a planet; falling
            # back to the top-N ranking would invent a label.
            continue
        if observation.confirmed_bodies:
            matched = confirmed_positives(bodies, observation.confirmed_bodies)
            if not matched:
                # Exact labels were supplied but none of them names a body in
                # this system; guessing the top-ranked bodies would poison the
                # dataset with labels the journal never confirmed.
                continue
            used += 1
            for body in matched:
                rows.append(
                    TrainingRow(
                        features=extract_features(body),
                        label=1,
                        group=observation.system_id64 or _group_from_name(body.name),
                    )
                )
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


def confirmed_positives(
    bodies: list[Body], names: list[str]
) -> list[Body]:
    """Bodies whose name matches a journal-confirmed find, without duplicates."""
    matched: list[Body] = []
    seen: set[object] = set()
    for body in bodies:
        if not any(_body_name_matches(body.name, name) for name in names):
            continue
        marker: object = body.id64 if body.id64 else body.name.casefold()
        if marker in seen:
            continue
        seen.add(marker)
        matched.append(body)
    return matched


def _body_name_matches(left: str, right: str) -> bool:
    first = left.strip().casefold()
    second = right.strip().casefold()
    if not first or not second:
        return False
    if first == second:
        return True
    # Spansh sometimes stores the short name ("4 a"); the journal uses the
    # full one ("Synuefe XX-X 4 a").  A whole-token suffix is the same body.
    return first.endswith(" " + second) or second.endswith(" " + first)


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
    seed: list[Body],
    observations: list[SystemObservation],
    corpus: list[GenusLabel] | None = None,
) -> tuple[list[TrainingRow], int]:
    """Seed positives + mined genus labels + the commander's own counts."""
    observed_rows, systems_used = observation_training_rows(observations)
    corpus_rows = corpus_training_rows(corpus or [])
    return seed_training_rows(seed) + corpus_rows + observed_rows, systems_used


def _observation_key(observation: SystemObservation) -> int:
    if observation.system_id64:
        return observation.system_id64
    return _group_from_name(observation.system_name or "?")


def merge_observations(
    existing: list[SystemObservation], added: list[SystemObservation]
) -> list[SystemObservation]:
    """Last write wins per system, except for facts the journal confirmed.

    Pressing "Донастроить" twice with different numbers for the same system
    used to leave two contradicting rows behind: the same features labelled both
    positive and negative.  A repeated report now replaces the earlier one.

    Journal confirmations are history, not a report: the union of
    ``confirmed_bodies`` survives every merge, and ``found`` is raised to at
    least that many bodies.  A journal observation that was written before the
    route results existed keeps the earlier body list instead of wiping it.
    """
    merged: dict[int, SystemObservation] = {}
    order: list[int] = []
    for observation in [*existing, *added]:
        key = _observation_key(observation)
        if key not in merged:
            order.append(key)
            merged[key] = observation
            continue
        previous = merged[key]
        confirmed = _union_names(
            previous.confirmed_bodies, observation.confirmed_bodies
        )
        merged_observation = observation
        if not merged_observation.bodies and previous.bodies:
            merged_observation = replace(
                merged_observation,
                bodies=previous.bodies,
                probabilities=previous.probabilities,
            )
        if not merged_observation.observed_at:
            merged_observation = replace(
                merged_observation,
                observed_at=previous.observed_at,
            )
        if confirmed:
            merged_observation = replace(
                merged_observation,
                confirmed_bodies=confirmed,
                found=max(merged_observation.found, len(confirmed)),
            )
        else:
            merged_observation = replace(
                merged_observation,
                confirmed_bodies=[],
            )
        merged[key] = merged_observation
    return [merged[key] for key in order]


def _union_names(left: list[str], right: list[str]) -> list[str]:
    result: list[str] = []
    seen: set[str] = set()
    for name in [*left, *right]:
        text = name.strip()
        key = text.casefold()
        if not text or key in seen:
            continue
        seen.add(key)
        result.append(text)
    return result


def _group_from_name(name: str) -> int:
    return zlib.crc32(name.casefold().encode("utf-8")) + 1


def _as_int(value: Any) -> int:
    if value is None or isinstance(value, bool):
        return 0
    try:
        return int(value)
    except (TypeError, ValueError):
        return 0


def _as_floats(value: Any) -> list[float]:
    if not isinstance(value, (list, tuple)):
        return []
    result: list[float] = []
    for item in value:
        try:
            result.append(float(item))
        except (TypeError, ValueError):
            result.append(0.0)
    return result


def _as_names(value: Any) -> list[str]:
    if not isinstance(value, (list, tuple)):
        return []
    return [str(item).strip() for item in value if str(item).strip()]


__all__ = [
    "CORPUS_FILE",
    "GenusLabel",
    "ObservationStore",
    "SystemObservation",
    "build_training_rows",
    "confirmed_positives",
    "corpus_training_rows",
    "load_genus_corpus",
    "load_seed",
    "merge_observations",
    "observation_training_rows",
    "seed_training_rows",
]

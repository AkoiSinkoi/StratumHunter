"""Journal evidence for the feedback loop (L-1).

The learning loop needs two things the existing ``JournalSnapshot`` does not
keep: visit boundaries and per-body evidence.  This module stores them without
labelling anything -- L-2 decides what is positive, negative, censored or
excluded.  The split is deliberate: a parser that also guessed labels would
hide a missing ``SAASignalsFound`` behind a convenient "no find".

Read-only by contract.  Journals are opened with ``read_bytes``; the only file
this module writes is the one passed to :class:`FeedbackStore`, and a store
pointing inside ``Saved Games`` is refused outright.
"""

from __future__ import annotations

import hashlib
import json
import math
import os
import re
from collections.abc import Iterable, Sequence
from dataclasses import dataclass, field, replace
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from .filter import normalise_atmosphere
from .journal import (
    STRATUM_SPECIES_NAMES,
    default_journal_directory,
    is_stratum_genus,
    is_target_species,
)
from .model import FEATURE_NAMES, FEATURES_VERSION

FEEDBACK_SCHEMA_VERSION = 2
RECORD_PLAN = "plan"
RECORD_VISIT = "visit"

#: ``Scan`` stores gravity in m/s² and pressure in Pa; :class:`galaxy.Body`
#: stores g and atm.  Converting once here keeps the stored observation in the
#: same units as the frozen feature vector.
STANDARD_GRAVITY = 9.80665
STANDARD_PRESSURE = 101325.0

#: ``Scan`` tokens are camelCase (``thinCarbonDioxide``); the predicate and the
#: scorer only understand spaced names, so the boundary has to be restored.
_CAMEL_BOUNDARY = re.compile(r"(?<=[a-z0-9])(?=[A-Z])|(?<=[A-Z])(?=[A-Z][a-z])")

ARRIVAL_EVENTS = {"Location", "FSDJump", "CarrierJump"}
SESSION_END_EVENTS = {"LoadGame", "Shutdown"}


class FeedbackError(Exception):
    """The feedback file or journal cannot be used safely."""


# --------------------------------------------------------------------------- #
# JSON helpers


def _as_text(value: Any) -> str:
    return value.strip() if isinstance(value, str) else ""


def _as_int(value: Any) -> int:
    if isinstance(value, bool):
        return 0
    if isinstance(value, int):
        return value
    if isinstance(value, float) and value.is_integer():
        return int(value)
    if isinstance(value, str):
        try:
            return int(value.strip())
        except ValueError:
            return 0
    return 0


def _as_float(value: Any) -> float | None:
    if isinstance(value, bool) or value is None:
        return None
    if isinstance(value, (int, float)):
        return float(value)
    if isinstance(value, str):
        try:
            return float(value.strip())
        except ValueError:
            return None
    return None


def _fold(value: str) -> str:
    return value.strip().casefold()


def _as_optional_bool(value: Any) -> bool | None:
    """Read a tri-state field: absent stays ``None``, only real bools count."""
    return value if isinstance(value, bool) else None


def _as_optional_float(value: Any) -> float | None:
    number = _as_float(value)
    return number if number is not None and math.isfinite(number) else None


def _journal_terms(value: Any) -> str:
    """Split a journal token into spaced words (``thinCarbonDioxide``)."""
    text = _as_text(value).replace("_", " ")
    if not text:
        return ""
    if " " not in text:
        text = _CAMEL_BOUNDARY.sub(" ", text)
    return " ".join(text.split())


def _journal_atmosphere(value: Any) -> str:
    """Canonical atmosphere name, accepting journal camelCase tokens."""
    text = _journal_terms(value)
    if not text or text.casefold() in {"none", "no atmosphere", "unknown"}:
        return ""
    return normalise_atmosphere(text)


def _sha1(payload: Any) -> str:
    text = json.dumps(
        payload,
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
        default=str,
    )
    return "sha1:" + hashlib.sha1(text.encode("utf-8")).hexdigest()


def _humanize_code(code: str) -> str:
    text = code.strip()
    if text.startswith("$") and text.endswith(";"):
        text = text[1:-1]
    text = text.removeprefix("Codex_Ent_").removesuffix("_Name")
    return text.replace("_", " ").strip()


def _string_tuple(value: Any) -> tuple[str, ...]:
    if isinstance(value, str):
        value = (value,)
    if not isinstance(value, (list, tuple)):
        return ()
    result: list[str] = []
    for item in value:
        text = _as_text(item)
        if text and text not in result:
            result.append(text)
    return tuple(result)


def _feature_tuple(value: Any) -> tuple[float, ...]:
    """Read a frozen feature vector, rejecting partial or non-finite data."""
    if not isinstance(value, (list, tuple)):
        return ()
    if len(value) != len(FEATURE_NAMES):
        return ()
    result: list[float] = []
    for item in value:
        number = _as_float(item)
        if number is None or not math.isfinite(number):
            return ()
        result.append(number)
    return tuple(result)


# --------------------------------------------------------------------------- #
# Plan snapshot


@dataclass(frozen=True, slots=True)
class PlanCandidate:
    """One body the app offered before the commander arrived."""

    body_name: str
    p: float
    rank: int = 0
    rule_branches: tuple[str, ...] = ()
    gate: str = "pass"
    body_id: int = 0
    #: Frozen ``extract_features`` vector captured when the plan was shown.
    #: Empty means an older record; it is skipped, never reconstructed from
    #: present-day galaxy data.
    features: tuple[float, ...] = ()

    def __post_init__(self) -> None:
        if not self.body_name.strip():
            raise ValueError("body_name: пустое имя тела")
        if not 0.0 <= self.p <= 1.0:
            raise ValueError("p: вероятность должна быть от 0 до 1")
        object.__setattr__(self, "body_name", self.body_name.strip())
        object.__setattr__(self, "rule_branches", _string_tuple(self.rule_branches))
        features = tuple(float(value) for value in self.features)
        if features:
            if len(features) != len(FEATURE_NAMES):
                raise ValueError("features: wrong feature vector length")
            if not all(math.isfinite(value) for value in features):
                raise ValueError("features: non-finite value")
        object.__setattr__(self, "features", features)

    def to_dict(self) -> dict[str, Any]:
        return {
            "body_name": self.body_name,
            "p": self.p,
            "rank": self.rank,
            "rule_branches": list(self.rule_branches),
            "gate": self.gate,
            "body_id": self.body_id,
            "features": list(self.features),
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> PlanCandidate:
        probability = _as_float(data.get("p"))
        if probability is None:
            probability = _as_float(data.get("probability"))
        return cls(
            body_name=_as_text(data.get("body_name")),
            p=0.0 if probability is None else probability,
            rank=_as_int(data.get("rank")),
            rule_branches=_string_tuple(data.get("rule_branches")),
            gate=_as_text(data.get("gate")) or "pass",
            body_id=_as_int(data.get("body_id")),
            features=_feature_tuple(data.get("features")),
        )


@dataclass(frozen=True, slots=True)
class PlanSnapshot:
    """What the screen showed for one system, frozen before the visit.

    ``plan_id`` is content-addressed, so the same plan survives a restart and a
    later edit cannot silently change the prediction the model is judged on.
    """

    system_id64: int
    system_name: str
    created_at: str
    objective: str = "min_jumps"
    model_version: str = ""
    features_version: int = FEATURES_VERSION
    candidates: tuple[PlanCandidate, ...] = ()
    plan_id: str = ""

    def __post_init__(self) -> None:
        if self.system_id64 <= 0:
            raise ValueError("system_id64: нужен идентификатор системы")
        if not self.system_name.strip():
            raise ValueError("system_name: пустое имя системы")
        if not self.created_at.strip():
            raise ValueError("created_at: пустое время снимка")
        object.__setattr__(self, "system_name", self.system_name.strip())
        object.__setattr__(self, "created_at", self.created_at.strip())
        object.__setattr__(self, "candidates", tuple(self.candidates))
        if not self.plan_id:
            object.__setattr__(self, "plan_id", _sha1(self._identity()))

    def _identity(self) -> dict[str, Any]:
        return {
            "system_id64": self.system_id64,
            "system_name": self.system_name,
            "created_at": self.created_at,
            "objective": self.objective,
            "model_version": self.model_version,
            "features_version": self.features_version,
            "candidates": [candidate.to_dict() for candidate in self.candidates],
        }

    def candidate_for(self, body_name: str, body_id: int = 0) -> PlanCandidate | None:
        wanted = _fold(body_name)
        if body_id:
            for candidate in self.candidates:
                if candidate.body_id == body_id:
                    return candidate
        if wanted:
            for candidate in self.candidates:
                if _fold(candidate.body_name) == wanted:
                    return candidate
        return None

    def to_dict(self) -> dict[str, Any]:
        data = self._identity()
        data.update(
            {
                "schema_version": FEEDBACK_SCHEMA_VERSION,
                "record": RECORD_PLAN,
                "plan_id": self.plan_id,
            }
        )
        return data

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> PlanSnapshot:
        raw_candidates = data.get("candidates")
        candidates: list[PlanCandidate] = []
        if isinstance(raw_candidates, list):
            for item in raw_candidates:
                if isinstance(item, dict):
                    candidates.append(PlanCandidate.from_dict(item))
        return cls(
            system_id64=_as_int(data.get("system_id64")),
            system_name=_as_text(data.get("system_name")),
            created_at=_as_text(data.get("created_at")),
            objective=_as_text(data.get("objective")) or "min_jumps",
            model_version=_as_text(data.get("model_version")),
            features_version=(
                FEATURES_VERSION
                if data.get("features_version") is None
                else _as_int(data.get("features_version"))
            ),
            candidates=tuple(candidates),
            plan_id=_as_text(data.get("plan_id")),
        )


# --------------------------------------------------------------------------- #
# Visit evidence


@dataclass(frozen=True, slots=True)
class OrganicEvidence:
    """One ``ScanOrganic`` event; only ``Analyse`` proves a completed sample."""

    genus: str = ""
    genus_name: str = ""
    species: str = ""
    species_name: str = ""
    variant: str = ""
    scan_type: str = ""
    timestamp: str = ""

    @property
    def analyse(self) -> bool:
        return _fold(self.scan_type) == "analyse"

    @property
    def is_stratum(self) -> bool:
        return is_stratum_genus(self.genus, self.genus_name)

    @property
    def is_target(self) -> bool:
        return self.is_stratum and is_target_species(self.species, self.species_name)

    @property
    def display_genus(self) -> str:
        return self.genus_name or _humanize_code(self.genus)

    @property
    def display_species(self) -> str:
        return (
            self.species_name
            or STRATUM_SPECIES_NAMES.get(self.species, "")
            or _humanize_code(self.species)
            or self.display_genus
        )

    @property
    def key(self) -> tuple[str, str, str, str, str]:
        return (
            _fold(self.scan_type),
            _fold(self.genus or self.genus_name),
            _fold(self.species or self.species_name),
            _fold(self.variant),
            self.timestamp,
        )

    def to_dict(self) -> dict[str, Any]:
        return {
            "genus": self.display_genus,
            "genus_code": self.genus,
            "genus_name": self.genus_name,
            "species": self.display_species,
            "species_code": self.species,
            "species_name": self.species_name,
            "variant": self.variant,
            "scan_type": self.scan_type,
            "analyse": self.analyse,
            "is_stratum": self.is_stratum,
            "is_target": self.is_target,
            "timestamp": self.timestamp,
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> OrganicEvidence:
        genus = _as_text(data.get("genus_code"))
        genus_name = _as_text(data.get("genus_name"))
        if not genus and not genus_name:
            genus_name = _as_text(data.get("genus"))
        species = _as_text(data.get("species_code"))
        species_name = _as_text(data.get("species_name"))
        if not species and not species_name:
            species_name = _as_text(data.get("species"))
        scan_type = _as_text(data.get("scan_type"))
        if not scan_type and data.get("analyse") is True:
            scan_type = "Analyse"
        return cls(
            genus=genus,
            genus_name=genus_name,
            species=species,
            species_name=species_name,
            variant=_as_text(data.get("variant")),
            scan_type=scan_type,
            timestamp=_as_text(data.get("timestamp")),
        )


@dataclass(frozen=True, slots=True)
class BodyObservation:
    """Everything the journal said about one body during one visit."""

    body_name: str = ""
    body_id: int = 0
    predicted: float | None = None
    rank: int = 0
    scanned: bool = False
    #: Planet features from ``Scan``.  Units match :class:`galaxy.Body` so the
    #: frozen vector can be rebuilt without converting again: gravity in g,
    #: pressure in atm, temperature in K, radius in km, mass in Earth masses.
    planet_class: str = ""
    atmosphere: str = ""
    gravity: float | None = None
    temperature: float | None = None
    pressure: float | None = None
    volcanism: str = ""
    distance_to_arrival: float | None = None
    landable: bool | None = None
    radius: float | None = None
    earth_masses: float | None = None
    terraformable: bool | None = None
    tidally_locked: bool | None = None
    fss: bool = False
    fss_biological: int = 0
    #: True only when an ``FSSBodySignals`` record carried an explicit signal
    #: list.  Without it ``fss_biological == 0`` means "unknown", not "none".
    fss_signals_known: bool = False
    dss_complete: bool = False
    genuses: tuple[str, ...] = ()
    genuses_known: bool = False
    organic: tuple[OrganicEvidence, ...] = ()
    landed: bool = False
    sampled: bool = False
    analysed: bool = False
    label: str = ""
    label_version: int = 0
    source: str = "journal"
    contradiction: bool = False

    @property
    def key(self) -> str:
        if self.body_id:
            return f"#{self.body_id}"
        return _fold(self.body_name)

    @property
    def has_evidence(self) -> bool:
        return bool(
            self.scanned
            or self.fss
            or self.dss_complete
            or self.landed
            or self.sampled
            or self.organic
            or self.genuses_known
        )

    def to_dict(self) -> dict[str, Any]:
        return {
            "body_name": self.body_name,
            "body_id": self.body_id,
            "predicted": self.predicted,
            "rank": self.rank,
            "scanned": self.scanned,
            "planet_class": self.planet_class,
            "atmosphere": self.atmosphere,
            "gravity": self.gravity,
            "temperature": self.temperature,
            "pressure": self.pressure,
            "volcanism": self.volcanism,
            "distance_to_arrival": self.distance_to_arrival,
            "landable": self.landable,
            "radius": self.radius,
            "earth_masses": self.earth_masses,
            "terraformable": self.terraformable,
            "tidally_locked": self.tidally_locked,
            "fss": self.fss,
            "fss_biological": self.fss_biological,
            "fss_signals_known": self.fss_signals_known,
            "dss_complete": self.dss_complete,
            "genuses": list(self.genuses),
            "genuses_known": self.genuses_known,
            "organic": [item.to_dict() for item in self.organic],
            "landed": self.landed,
            "sampled": self.sampled,
            "analysed": self.analysed,
            "label": self.label,
            "label_version": self.label_version,
            "source": self.source,
            "contradiction": self.contradiction,
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> BodyObservation:
        raw_organic = data.get("organic")
        organic: list[OrganicEvidence] = []
        if isinstance(raw_organic, dict):
            organic.append(OrganicEvidence.from_dict(raw_organic))
        elif isinstance(raw_organic, list):
            for item in raw_organic:
                if isinstance(item, dict):
                    organic.append(OrganicEvidence.from_dict(item))
        probability = _as_float(data.get("predicted"))
        if probability is None:
            probability = _as_float(data.get("p"))
        genuses = _string_tuple(data.get("genuses"))
        known = bool(data.get("genuses_known"))
        if "genuses_known" not in data:
            known = bool(genuses)
        return cls(
            body_name=_as_text(data.get("body_name")),
            body_id=_as_int(data.get("body_id")),
            predicted=probability,
            rank=_as_int(data.get("rank")),
            scanned=bool(data.get("scanned")),
            planet_class=_as_text(data.get("planet_class")),
            atmosphere=_as_text(data.get("atmosphere")),
            gravity=_as_optional_float(data.get("gravity")),
            temperature=_as_optional_float(data.get("temperature")),
            pressure=_as_optional_float(data.get("pressure")),
            volcanism=_as_text(data.get("volcanism")),
            distance_to_arrival=_as_optional_float(
                data.get("distance_to_arrival")
            ),
            landable=_as_optional_bool(data.get("landable")),
            radius=_as_optional_float(data.get("radius")),
            earth_masses=_as_optional_float(data.get("earth_masses")),
            terraformable=_as_optional_bool(data.get("terraformable")),
            tidally_locked=_as_optional_bool(data.get("tidally_locked")),
            fss=bool(data.get("fss")),
            fss_biological=_as_int(data.get("fss_biological")),
            fss_signals_known=bool(data.get("fss_signals_known")),
            dss_complete=bool(data.get("dss_complete")),
            genuses=genuses,
            genuses_known=known,
            organic=tuple(organic),
            landed=bool(data.get("landed")),
            sampled=bool(data.get("sampled")),
            analysed=bool(data.get("analysed")),
            label=_as_text(data.get("label")),
            label_version=_as_int(data.get("label_version")),
            source=_as_text(data.get("source")) or "journal",
            contradiction=bool(data.get("contradiction")),
        )

    def merge(self, other: BodyObservation) -> BodyObservation:
        organic: dict[tuple[str, str, str, str, str], OrganicEvidence] = {
            item.key: item for item in self.organic
        }
        for item in other.organic:
            organic.setdefault(item.key, item)
        genuses = list(self.genuses)
        for genus in other.genuses:
            if genus not in genuses:
                genuses.append(genus)
        return replace(
            self,
            body_name=self.body_name or other.body_name,
            body_id=self.body_id or other.body_id,
            predicted=self.predicted if self.predicted is not None else other.predicted,
            rank=self.rank or other.rank,
            scanned=self.scanned or other.scanned,
            planet_class=self.planet_class or other.planet_class,
            atmosphere=self.atmosphere or other.atmosphere,
            gravity=(
                self.gravity if self.gravity is not None else other.gravity
            ),
            temperature=(
                self.temperature
                if self.temperature is not None
                else other.temperature
            ),
            pressure=(
                self.pressure if self.pressure is not None else other.pressure
            ),
            volcanism=self.volcanism or other.volcanism,
            distance_to_arrival=(
                self.distance_to_arrival
                if self.distance_to_arrival is not None
                else other.distance_to_arrival
            ),
            landable=(
                self.landable if self.landable is not None else other.landable
            ),
            radius=self.radius if self.radius is not None else other.radius,
            earth_masses=(
                self.earth_masses
                if self.earth_masses is not None
                else other.earth_masses
            ),
            terraformable=(
                self.terraformable
                if self.terraformable is not None
                else other.terraformable
            ),
            tidally_locked=(
                self.tidally_locked
                if self.tidally_locked is not None
                else other.tidally_locked
            ),
            fss=self.fss or other.fss,
            fss_biological=max(self.fss_biological, other.fss_biological),
            fss_signals_known=(
                self.fss_signals_known or other.fss_signals_known
            ),
            dss_complete=self.dss_complete or other.dss_complete,
            genuses=tuple(genuses),
            genuses_known=self.genuses_known or other.genuses_known,
            organic=tuple(organic.values()),
            landed=self.landed or other.landed,
            sampled=self.sampled or other.sampled,
            analysed=self.analysed or other.analysed,
            label=self.label or other.label,
            label_version=max(self.label_version, other.label_version),
            source=self.source or other.source,
            contradiction=self.contradiction or other.contradiction,
        )


@dataclass(frozen=True, slots=True)
class VisitObservation:
    """One stay in one system, with only the bodies the journal touched."""

    system_id64: int = 0
    system_name: str = ""
    arrived_at: str = ""
    departed_at: str = ""
    plan_id: str = ""
    journal_file: str = ""
    journal_offset: int = 0
    candidates: int = 0
    bodies: tuple[BodyObservation, ...] = ()
    visit_id: str = ""

    def __post_init__(self) -> None:
        object.__setattr__(self, "bodies", tuple(self.bodies))
        if not self.visit_id:
            object.__setattr__(self, "visit_id", _sha1(self._identity()))

    def _identity(self) -> dict[str, Any]:
        return {
            "journal_file": self.journal_file,
            "system_id64": self.system_id64,
            "system_name": self.system_name,
            "arrived_at": self.arrived_at,
        }

    @property
    def coverage(self) -> dict[str, int]:
        return {
            "candidates": self.candidates,
            "scanned": sum(1 for body in self.bodies if body.scanned),
            "fss": sum(1 for body in self.bodies if body.fss),
            "dss": sum(1 for body in self.bodies if body.dss_complete),
            "landed": sum(1 for body in self.bodies if body.landed),
            "sampled": sum(1 for body in self.bodies if body.sampled),
            "analysed": sum(1 for body in self.bodies if body.analysed),
        }

    def body_for(self, body_name: str, body_id: int = 0) -> BodyObservation | None:
        wanted = _fold(body_name)
        if body_id:
            for body in self.bodies:
                if body.body_id == body_id:
                    return body
        if wanted:
            for body in self.bodies:
                if _fold(body.body_name) == wanted:
                    return body
        return None

    def to_dict(self) -> dict[str, Any]:
        return {
            "schema_version": FEEDBACK_SCHEMA_VERSION,
            "record": RECORD_VISIT,
            "visit_id": self.visit_id,
            "system_id64": self.system_id64,
            "system_name": self.system_name,
            "arrived_at": self.arrived_at,
            "departed_at": self.departed_at,
            "plan_id": self.plan_id,
            "journal_file": self.journal_file,
            "journal_offset": self.journal_offset,
            "coverage": self.coverage,
            "bodies": [body.to_dict() for body in self.bodies],
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> VisitObservation:
        raw_bodies = data.get("bodies")
        bodies: list[BodyObservation] = []
        if isinstance(raw_bodies, list):
            for item in raw_bodies:
                if isinstance(item, dict):
                    bodies.append(BodyObservation.from_dict(item))
        coverage = data.get("coverage")
        candidates = _as_int(data.get("candidates"))
        if not candidates and isinstance(coverage, dict):
            candidates = _as_int(coverage.get("candidates"))
        return cls(
            system_id64=_as_int(data.get("system_id64")),
            system_name=_as_text(data.get("system_name")),
            arrived_at=_as_text(data.get("arrived_at")),
            departed_at=_as_text(data.get("departed_at")),
            plan_id=_as_text(data.get("plan_id")),
            journal_file=_as_text(data.get("journal_file")),
            journal_offset=_as_int(data.get("journal_offset")),
            candidates=candidates,
            bodies=tuple(bodies),
            visit_id=_as_text(data.get("visit_id")),
        )

    def merge(self, other: VisitObservation) -> VisitObservation:
        bodies: dict[str, BodyObservation] = {body.key: body for body in self.bodies}
        for body in other.bodies:
            existing = bodies.get(body.key)
            bodies[body.key] = body if existing is None else existing.merge(body)
        arrived = _earlier(self.arrived_at, other.arrived_at)
        departed = _later(self.departed_at, other.departed_at)
        return replace(
            self,
            system_id64=self.system_id64 or other.system_id64,
            system_name=self.system_name or other.system_name,
            arrived_at=arrived,
            departed_at=departed,
            plan_id=self.plan_id or other.plan_id,
            journal_file=self.journal_file or other.journal_file,
            journal_offset=self.journal_offset or other.journal_offset,
            candidates=max(self.candidates, other.candidates),
            bodies=tuple(bodies.values()),
        )


def _earlier(left: str, right: str) -> str:
    if not left:
        return right
    if not right:
        return left
    return min(left, right)


def _later(left: str, right: str) -> str:
    if not left:
        return right
    if not right:
        return left
    return max(left, right)


def _as_datetime(value: str) -> datetime | None:
    """Parse journal or plan timestamps, accepting ``Z`` and offset forms."""
    text = value.strip()
    if not text:
        return None
    if text.endswith("Z"):
        text = text[:-1] + "+00:00"
    try:
        parsed = datetime.fromisoformat(text)
    except ValueError:
        return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=UTC)
    return parsed


def _newest_plan(
    plans: Sequence[PlanSnapshot], *, before: str = ""
) -> PlanSnapshot | None:
    """Newest plan that already existed at ``before``; no cutoff = newest."""
    if not plans:
        return None
    cutoff = _as_datetime(before)
    if cutoff is None:
        return max(plans, key=lambda plan: (plan.created_at, plan.plan_id))
    eligible: list[tuple[datetime, PlanSnapshot]] = []
    for plan in plans:
        created = _as_datetime(plan.created_at)
        if created is not None and created <= cutoff:
            eligible.append((created, plan))
    if not eligible:
        return None
    return max(eligible, key=lambda item: (item[0], item[1].plan_id))[1]


@dataclass
class FeedbackHistory:
    """The loaded store: plans, visits and lines from an unknown newer build."""

    plans: list[PlanSnapshot] = field(default_factory=list)
    visits: list[VisitObservation] = field(default_factory=list)
    preserved: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)

    def plan_for(
        self,
        system_id64: int,
        system_name: str = "",
        *,
        before: str = "",
    ) -> PlanSnapshot | None:
        """The newest plan for a system that already existed at ``before``."""
        matches = [plan for plan in self.plans if plan.system_id64 == system_id64]
        if not matches:
            wanted = _fold(system_name)
            if wanted:
                matches = [
                    plan for plan in self.plans if _fold(plan.system_name) == wanted
                ]
        return _newest_plan(matches, before=before)


# --------------------------------------------------------------------------- #
# Parser


@dataclass
class _VisitState:
    system_id64: int
    system_name: str
    arrived_at: str
    journal_offset: int
    plan: PlanSnapshot | None = None
    departed_at: str = ""
    bodies: dict[str, BodyObservation] = field(default_factory=dict)
    body_names: dict[int, str] = field(default_factory=dict)

    def observation(self) -> VisitObservation:
        bodies = _coalesce_bodies(self.bodies.values())
        return VisitObservation(
            system_id64=self.system_id64,
            system_name=self.system_name,
            arrived_at=self.arrived_at,
            departed_at=self.departed_at,
            plan_id=self.plan.plan_id if self.plan else "",
            journal_file=self.journal_file,
            journal_offset=self.journal_offset,
            candidates=len(self.plan.candidates) if self.plan else 0,
            bodies=bodies,
        )

    journal_file: str = ""


def _coalesce_bodies(bodies: Iterable[BodyObservation]) -> tuple[BodyObservation, ...]:
    by_name: dict[str, BodyObservation] = {}
    anonymous: list[BodyObservation] = []
    for body in bodies:
        if not body.body_name:
            anonymous.append(body)
            continue
        key = _fold(body.body_name)
        existing = by_name.get(key)
        by_name[key] = body if existing is None else existing.merge(body)
    merged = list(by_name.values()) + anonymous
    merged.sort(key=lambda body: (_fold(body.body_name), body.body_id))
    return tuple(merged)


class _FeedbackState:
    def __init__(
        self,
        *,
        journal_file: str,
        plans: Sequence[PlanSnapshot],
    ) -> None:
        self.journal_file = journal_file
        self.plans_by_id: dict[int, list[PlanSnapshot]] = {}
        self.plans_by_name: dict[str, list[PlanSnapshot]] = {}
        for plan in plans:
            self._remember_plan(plan)
        self.visits: list[VisitObservation] = []
        self.current: _VisitState | None = None
        self.last_timestamp = ""

    def _remember_plan(self, plan: PlanSnapshot) -> None:
        self.plans_by_id.setdefault(plan.system_id64, []).append(plan)
        folded = _fold(plan.system_name)
        if folded:
            self.plans_by_name.setdefault(folded, []).append(plan)

    def _plan_for(
        self, system_id64: int, system_name: str, at: str = ""
    ) -> PlanSnapshot | None:
        matches = self.plans_by_id.get(system_id64, [])
        if not matches:
            folded = _fold(system_name)
            if folded:
                matches = self.plans_by_name.get(folded, [])
        return _newest_plan(matches, before=at)

    def apply_line(self, line: str, offset: int) -> None:
        line = line.strip()
        if not line:
            return
        try:
            record = json.loads(line)
        except json.JSONDecodeError:
            return
        if not isinstance(record, dict):
            return
        self.apply_record(record, offset)

    def apply_record(self, record: dict[str, Any], offset: int) -> None:
        event = _as_text(record.get("event"))
        timestamp = _as_text(record.get("timestamp"))
        if timestamp:
            self.last_timestamp = timestamp
        if event in SESSION_END_EVENTS:
            self._close(timestamp)
            return
        if event in ARRIVAL_EVENTS:
            self._arrive(record, timestamp, offset)
            return
        if not event:
            return

        if event in {"Docked", "Undocked"}:
            self._ensure_current(record, timestamp, offset)
            return
        if self.current is None:
            self._ensure_current(record, timestamp, offset)
        if self.current is None:
            return

        if event == "Scan":
            self._scan(record)
        elif event == "FSSBodySignals":
            self._fss_body_signals(record)
        elif event == "SAAScanComplete":
            self._dss_complete(record)
        elif event == "SAASignalsFound":
            self._signals_found(record)
        elif event == "Touchdown" or event == "Disembark":
            self._touchdown(record)
        elif event == "ScanOrganic":
            self._scan_organic(record, timestamp)

    def _arrive(self, record: dict[str, Any], timestamp: str, offset: int) -> None:
        system_id = _as_int(record.get("SystemAddress"))
        system_name = _as_text(record.get("StarSystem"))
        same_system = bool(
            self.current is not None
            and (
                (system_id and self.current.system_id64 == system_id)
                or (
                    not system_id
                    and system_name
                    and _fold(system_name) == _fold(self.current.system_name)
                )
            )
        )
        if same_system and self.current is not None:
            if not self.current.system_name and system_name:
                self.current.system_name = system_name
            return
        self._close(timestamp)
        if not system_id and not system_name:
            return
        at = timestamp or self.last_timestamp
        plan = self._plan_for(system_id, system_name, at)
        self.current = _VisitState(
            system_id64=system_id,
            system_name=system_name,
            arrived_at=at,
            journal_offset=offset,
            journal_file=self.journal_file,
            plan=plan,
        )

    def _ensure_current(self, record: dict[str, Any], timestamp: str, offset: int) -> None:
        system_id = _as_int(record.get("SystemAddress"))
        system_name = _as_text(record.get("StarSystem"))
        at = timestamp or self.last_timestamp
        if self.current is None:
            if system_id or system_name:
                plan = self._plan_for(system_id, system_name, at)
                self.current = _VisitState(
                    system_id64=system_id,
                    system_name=system_name,
                    arrived_at=at,
                    journal_offset=offset,
                    journal_file=self.journal_file,
                    plan=plan,
                )
            return
        if system_id and self.current.system_id64 and system_id != self.current.system_id64:
            self._close(timestamp)
            plan = self._plan_for(system_id, system_name, at)
            self.current = _VisitState(
                system_id64=system_id,
                system_name=system_name,
                arrived_at=at,
                journal_offset=offset,
                journal_file=self.journal_file,
                plan=plan,
            )
        elif system_name and not self.current.system_name:
            self.current.system_name = system_name

    def _close(self, timestamp: str) -> None:
        if self.current is None:
            return
        self.current.departed_at = timestamp or self.last_timestamp
        self.visits.append(self.current.observation())
        self.current = None

    def finish(self) -> list[VisitObservation]:
        self._close("")
        return list(self.visits)

    # -- body events ----------------------------------------------------- #

    def _ensure_body(
        self,
        *,
        body_name: str = "",
        body_id: int = 0,
        system_id: int = 0,
        system_name: str = "",
    ) -> BodyObservation | None:
        if self.current is None:
            return None
        if system_id and self.current.system_id64 and system_id != self.current.system_id64:
            return None
        if body_name and not self.current.system_name and system_name:
            self.current.system_name = system_name
        name = body_name or (self.current.body_names.get(body_id, "") if body_id else "")
        key = f"#{body_id}" if body_id else _fold(name)
        if not key:
            return None
        body = self.current.bodies.get(key)
        if body is None:
            body = BodyObservation(body_name=name, body_id=body_id)
            body = self._link_plan(body)
        elif name and not body.body_name:
            body = replace(body, body_name=name)
            body = self._link_plan(body)
        self.current.bodies[key] = body
        if body_id and name:
            self.current.body_names[body_id] = name
        return body

    def _link_plan(self, body: BodyObservation) -> BodyObservation:
        if self.current is None or self.current.plan is None:
            return body
        candidate = self.current.plan.candidate_for(body.body_name, body.body_id)
        if candidate is None:
            return body
        return replace(body, predicted=candidate.p, rank=candidate.rank)

    def _update(self, body: BodyObservation, **changes: Any) -> None:
        if self.current is None:
            return
        updated = replace(body, **changes)
        self.current.bodies[updated.key] = updated
        if updated.body_id and updated.body_name:
            self.current.body_names[updated.body_id] = updated.body_name

    def _scan(self, record: dict[str, Any]) -> None:
        body = self._ensure_body(
            body_name=_as_text(record.get("BodyName")),
            body_id=_as_int(record.get("BodyID")),
            system_id=_as_int(record.get("SystemAddress")),
            system_name=_as_text(record.get("StarSystem")),
        )
        if body is None:
            return
        changes: dict[str, Any] = {"scanned": True}
        planet_class = _as_text(record.get("PlanetClass"))
        if planet_class:
            changes["planet_class"] = planet_class
        atmosphere = _journal_atmosphere(record.get("Atmosphere"))
        if atmosphere:
            changes["atmosphere"] = atmosphere
        gravity = _as_optional_float(record.get("SurfaceGravity"))
        if gravity is not None:
            changes["gravity"] = gravity / STANDARD_GRAVITY
        temperature = _as_optional_float(record.get("SurfaceTemperature"))
        if temperature is not None:
            changes["temperature"] = temperature
        pressure = _as_optional_float(record.get("SurfacePressure"))
        if pressure is not None:
            changes["pressure"] = pressure / STANDARD_PRESSURE
        if isinstance(record.get("Volcanism"), str):
            changes["volcanism"] = _as_text(record.get("Volcanism"))
        distance = _as_optional_float(record.get("DistanceFromArrivalLS"))
        if distance is not None:
            changes["distance_to_arrival"] = distance
        landable = _as_optional_bool(record.get("Landable"))
        if landable is not None:
            changes["landable"] = landable
        radius = _as_optional_float(record.get("Radius"))
        if radius is not None:
            changes["radius"] = radius / 1000.0
        earth_masses = _as_optional_float(record.get("MassEM"))
        if earth_masses is not None:
            changes["earth_masses"] = earth_masses
        terraformable = _as_optional_bool(record.get("Terraformable"))
        if terraformable is None and isinstance(record.get("TerraformState"), str):
            terraformable = bool(_as_text(record.get("TerraformState")))
        if terraformable is not None:
            changes["terraformable"] = terraformable
        tidally_locked = _as_optional_bool(record.get("TidalLock"))
        if tidally_locked is not None:
            changes["tidally_locked"] = tidally_locked
        self._update(body, **changes)

    def _fss_body_signals(self, record: dict[str, Any]) -> None:
        body = self._ensure_body(
            body_name=_as_text(record.get("BodyName")),
            body_id=_as_int(record.get("BodyID")),
            system_id=_as_int(record.get("SystemAddress")),
            system_name=_as_text(record.get("StarSystem")),
        )
        if body is None:
            return
        signals = record.get("Signals")
        known = isinstance(signals, list)
        biological = _biological_signal_count(signals)
        self._update(
            body,
            fss=True,
            fss_biological=max(body.fss_biological, biological),
            fss_signals_known=body.fss_signals_known or known,
        )

    def _dss_complete(self, record: dict[str, Any]) -> None:
        body = self._ensure_body(
            body_name=_as_text(record.get("BodyName")),
            body_id=_as_int(record.get("BodyID")),
            system_id=_as_int(record.get("SystemAddress")),
            system_name=_as_text(record.get("StarSystem")),
        )
        if body is not None:
            self._update(body, dss_complete=True)

    def _signals_found(self, record: dict[str, Any]) -> None:
        body = self._ensure_body(
            body_name=_as_text(record.get("BodyName")),
            body_id=_as_int(record.get("BodyID")),
            system_id=_as_int(record.get("SystemAddress")),
            system_name=_as_text(record.get("StarSystem")),
        )
        if body is None:
            return
        genuses = _parse_genuses(record)
        if not genuses:
            # An empty or unreadable ``Genuses`` is unknown, never "no genus".
            self._update(body, genuses_known=False)
            return
        merged = list(body.genuses)
        for genus in genuses:
            if genus not in merged:
                merged.append(genus)
        self._update(body, genuses=tuple(merged), genuses_known=True)

    def _touchdown(self, record: dict[str, Any]) -> None:
        body = self._ensure_body(
            body_name=_as_text(record.get("BodyName")),
            body_id=_as_int(record.get("BodyID")),
            system_id=_as_int(record.get("SystemAddress")),
            system_name=_as_text(record.get("StarSystem")),
        )
        if body is not None:
            self._update(body, landed=True)

    def _scan_organic(self, record: dict[str, Any], timestamp: str) -> None:
        body_id = _as_int(record.get("Body"))
        body = self._ensure_body(
            body_name=_as_text(record.get("BodyName")),
            body_id=body_id,
            system_id=_as_int(record.get("SystemAddress")),
            system_name=_as_text(record.get("StarSystem")),
        )
        if body is None:
            return
        evidence = OrganicEvidence(
            genus=_as_text(record.get("Genus")),
            genus_name=_as_text(record.get("Genus_Localised")),
            species=_as_text(record.get("Species")),
            species_name=_as_text(record.get("Species_Localised")),
            variant=_as_text(record.get("Variant")),
            scan_type=_as_text(record.get("ScanType")),
            timestamp=timestamp,
        )
        if not (evidence.genus or evidence.genus_name or evidence.species):
            return
        organic = {item.key: item for item in body.organic}
        organic.setdefault(evidence.key, evidence)
        self._update(
            body,
            organic=tuple(organic.values()),
            sampled=True,
            analysed=body.analysed or evidence.analyse,
        )


def _biological_signal_count(value: Any) -> int:
    if not isinstance(value, list):
        return 0
    total = 0
    for signal in value:
        if not isinstance(signal, dict):
            continue
        kind = _fold(_as_text(signal.get("Type")))
        if "biological" in kind:
            total += max(0, _as_int(signal.get("Count")))
    return total


def _parse_genuses(record: dict[str, Any]) -> tuple[str, ...]:
    raw = record.get("Genuses")
    if not isinstance(raw, (list, tuple)):
        return ()
    result: list[str] = []
    for item in raw:
        if isinstance(item, str):
            name = item.strip()
        elif isinstance(item, dict):
            name = (
                _as_text(item.get("Genus_Localised"))
                or _as_text(item.get("Genus"))
                or _as_text(item.get("Name"))
            )
        else:
            continue
        if name and name not in result:
            result.append(name)
    return tuple(result)


def parse_feedback(
    lines: Iterable[str],
    *,
    journal_file: str = "",
    plan_snapshots: Sequence[PlanSnapshot] = (),
    start_offset: int = 0,
) -> list[VisitObservation]:
    """Parse journal lines into visits; labels are deliberately not assigned."""
    state = _FeedbackState(journal_file=journal_file, plans=plan_snapshots)
    offset = start_offset
    for line in lines:
        text = line.rstrip("\r\n")
        if text.strip():
            state.apply_line(text, offset)
        offset += len(text.encode("utf-8")) + 1
    return state.finish()


def read_feedback(
    path: Path | str,
    *,
    plan_snapshots: Sequence[PlanSnapshot] = (),
    start_offset: int = 0,
) -> list[VisitObservation]:
    """Read one journal file.  The file is never opened for writing."""
    journal = Path(path)
    data = journal.read_bytes()
    text = data.decode("utf-8-sig", errors="replace")
    return parse_feedback(
        text.splitlines(),
        journal_file=journal.name,
        plan_snapshots=plan_snapshots,
        start_offset=start_offset,
    )


# --------------------------------------------------------------------------- #
# Storage


class FeedbackStore:
    """Append-only ``feedback.jsonl`` with atomic replacement.

    The in-memory merge is what makes a repeated journal read harmless: visits
    are keyed by ``visit_id``, bodies by id/name, and organic events by their
    event key.  Rewriting the file keeps one canonical line per visit instead of
    appending a second copy of the same stay.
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
        raise FeedbackError(
            "feedback.jsonl нельзя писать в Saved Games: папка игры только для чтения"
        )

    def load(self) -> FeedbackHistory:
        history = FeedbackHistory()
        self.warnings = []
        if not self.path.exists():
            history.warnings = list(self.warnings)
            return history
        data = self.path.read_bytes()
        text = data.decode("utf-8-sig", errors="replace")
        plans: dict[str, PlanSnapshot] = {}
        visits: dict[str, VisitObservation] = {}
        for raw in text.splitlines():
            line = raw.strip()
            if not line:
                continue
            try:
                record = json.loads(line)
            except json.JSONDecodeError:
                history.preserved.append(raw)
                self.warnings.append("feedback.jsonl: строка не JSON, сохранена как есть")
                continue
            if not isinstance(record, dict):
                history.preserved.append(raw)
                self.warnings.append("feedback.jsonl: запись не объект, сохранена как есть")
                continue
            version = _as_int(record.get("schema_version"))
            if version > FEEDBACK_SCHEMA_VERSION:
                history.preserved.append(raw)
                self.warnings.append(
                    f"feedback.jsonl: схема {version} новее {FEEDBACK_SCHEMA_VERSION}; "
                    "строка сохранена без изменений"
                )
                continue
            kind = _record_kind(record)
            try:
                if kind == RECORD_PLAN:
                    plan = PlanSnapshot.from_dict(record)
                    plans.setdefault(plan.plan_id, plan)
                elif kind == RECORD_VISIT:
                    visit = VisitObservation.from_dict(record)
                    previous = visits.get(visit.visit_id)
                    visits[visit.visit_id] = (
                        visit if previous is None else previous.merge(visit)
                    )
                else:
                    history.preserved.append(raw)
                    self.warnings.append("feedback.jsonl: неизвестный тип записи")
            except (TypeError, ValueError) as error:
                history.preserved.append(raw)
                self.warnings.append(f"feedback.jsonl: запись отклонена ({error})")
        history.plans = list(plans.values())
        history.visits = list(visits.values())
        history.warnings = list(self.warnings)
        return history

    def merge(
        self,
        *,
        plans: Sequence[PlanSnapshot] = (),
        visits: Sequence[VisitObservation] = (),
    ) -> FeedbackHistory:
        history = self.load()
        known_plans = {plan.plan_id: plan for plan in history.plans}
        for plan in plans:
            known_plans.setdefault(plan.plan_id, plan)
        history.plans = list(known_plans.values())

        known_visits = {visit.visit_id: visit for visit in history.visits}
        for visit in visits:
            previous = known_visits.get(visit.visit_id)
            known_visits[visit.visit_id] = (
                visit if previous is None else previous.merge(visit)
            )
        history.visits = list(known_visits.values())
        self.save(history)
        return history

    def ingest(
        self,
        journal_path: Path | str,
        *,
        plan_snapshots: Sequence[PlanSnapshot] = (),
    ) -> FeedbackHistory:
        """Read a journal and link its visits to the plans already stored.

        Linking here matters: the snapshot was saved when the route was shown,
        long before the journal line existed.  Without passing those plans back
        to the parser, every visit would have an empty ``plan_id`` and L-3
        could not use the frozen feature vector.
        """
        known = {plan.plan_id: plan for plan in self.load().plans}
        for plan in plan_snapshots:
            known.setdefault(plan.plan_id, plan)
        plans = list(known.values())
        visits = read_feedback(journal_path, plan_snapshots=plans)
        return self.merge(plans=plans, visits=visits)

    def save(self, history: FeedbackHistory) -> None:
        self._reject_saved_games()
        self.path.parent.mkdir(parents=True, exist_ok=True)
        lines: list[str] = []
        for plan in history.plans:
            lines.append(_json_line(plan.to_dict()))
        for visit in history.visits:
            lines.append(_json_line(visit.to_dict()))
        lines.extend(line for line in history.preserved if line.strip())
        data = ("\n".join(lines) + ("\n" if lines else "")).encode("utf-8")
        temp = self.path.with_name(self.path.name + ".tmp")
        try:
            with temp.open("wb") as handle:
                handle.write(data)
                handle.flush()
                os.fsync(handle.fileno())
            os.replace(temp, self.path)
        except OSError as error:
            try:
                temp.unlink(missing_ok=True)
            except OSError:
                pass
            raise FeedbackError(f"feedback.jsonl: не удалось записать ({error})") from error


def _record_kind(record: dict[str, Any]) -> str:
    kind = _as_text(record.get("record") or record.get("kind"))
    if kind:
        return kind
    if "visit_id" in record or "bodies" in record:
        return RECORD_VISIT
    if "plan_id" in record or "candidates" in record:
        return RECORD_PLAN
    return ""


def _json_line(data: dict[str, Any]) -> str:
    return json.dumps(data, ensure_ascii=False, sort_keys=False, separators=(",", ":"))


__all__ = [
    "BodyObservation",
    "FEEDBACK_SCHEMA_VERSION",
    "FeedbackError",
    "FeedbackHistory",
    "FeedbackStore",
    "OrganicEvidence",
    "PlanCandidate",
    "PlanSnapshot",
    "VisitObservation",
    "parse_feedback",
    "read_feedback",
]



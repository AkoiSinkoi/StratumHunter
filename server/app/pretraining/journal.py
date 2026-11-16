"""Rebuild observations from Elite Dangerous journal files.

The journal is the cheapest source of labels: the commander already flew there,
so the files contain the exact planet data plus the biology the DSS reported.

Two events matter:

``Scan``            planet class, atmosphere, gravity, temperature, pressure;
``SAASignalsFound`` the genus list after a detailed surface scan;
``ScanOrganic``     the analysed species, when the commander went down there.

A body is recorded only when it is in scope (landable HMC with one of the thin
atmospheres).  Presence is ``True`` when an analysed species mentions
``Tectonicas``, ``False`` when the DSS reported biology without a Stratum
genus.  Bodies whose DSS scan has no biology at all are recorded as ``False``
too, because that is exactly the "arrived and found nothing" case the model
needs.
"""

from __future__ import annotations

import json
from collections.abc import Iterable, Iterator
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any

from app.pretraining.models import CandidateRule, Observation

STANDARD_GRAVITY = 9.80665
SCOPE_ATMOSPHERES = frozenset(
    {"Thin Ammonia", "Thin Carbon dioxide", "Thin Sulphur dioxide"}
)
HMC_PLANET_CLASS = "High metal content world"


@dataclass(slots=True)
class _BodyState:
    body_name: str
    system_name: str
    planet_class: str | None = None
    atmosphere: str | None = None
    landable: bool | None = None
    gravity: float | None = None
    temperature: float | None = None
    pressure: float | None = None
    distance_to_arrival: float | None = None
    body_id64: int | None = None
    species: list[str] = field(default_factory=list)
    genus: list[str] = field(default_factory=list)
    dss_seen: bool = False
    timestamp: datetime | None = None


def iter_json_lines(paths: Iterable[Path | str]) -> Iterator[dict[str, Any]]:
    for path in paths:
        with Path(path).open("r", encoding="utf-8") as handle:
            for line in handle:
                line = line.strip()
                if not line.startswith("{"):
                    continue
                try:
                    payload = json.loads(line)
                except json.JSONDecodeError:
                    continue
                if isinstance(payload, dict):
                    yield payload


def _key(event: dict[str, Any]) -> tuple[Any, Any]:
    return (event.get("SystemAddress"), event.get("BodyID"))


def _as_float(value: Any) -> float | None:
    if value is None or isinstance(value, bool):
        return None
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def _system_name(event: dict[str, Any]) -> str:
    return str(
        event.get("StarSystem")
        or event.get("SystemName")
        or event.get("SystemAddress")
        or ""
    )


def _genus_names(event: dict[str, Any]) -> list[str]:
    names: list[str] = []
    for item in event.get("Genuses") or []:
        if not isinstance(item, dict):
            continue
        raw = item.get("Genus_Localised") or item.get("Genus") or ""
        names.append(str(raw))
    return names


def _species_name(event: dict[str, Any]) -> str | None:
    for key in ("Species_Localised", "Species"):
        value = event.get(key)
        if value:
            return str(value)
    return None


def collect_bodies(events: Iterable[dict[str, Any]]) -> dict[tuple[Any, Any], _BodyState]:
    bodies: dict[tuple[Any, Any], _BodyState] = {}
    for event in events:
        name = event.get("event")
        key = _key(event)
        if name == "Scan":
            body_name = str(event.get("BodyName") or "")
            if not body_name:
                continue
            state = bodies.setdefault(
                key, _BodyState(body_name=body_name, system_name=_system_name(event))
            )
            state.planet_class = event.get("PlanetClass") or state.planet_class
            state.atmosphere = event.get("Atmosphere") or state.atmosphere
            landable = event.get("Landable")
            if isinstance(landable, bool):
                state.landable = landable
            gravity = _as_float(event.get("SurfaceGravity"))
            if gravity is not None:
                state.gravity = gravity / STANDARD_GRAVITY
            state.temperature = _as_float(event.get("SurfaceTemperature"))
            state.pressure = _as_float(event.get("SurfacePressure"))
            state.distance_to_arrival = _as_float(
                event.get("DistanceFromArrivalLS")
            )
            body_id64 = event.get("BodyID64") or event.get("SystemAddress")
            if body_id64 is not None:
                try:
                    state.body_id64 = int(body_id64)
                except (TypeError, ValueError):
                    pass
            state.timestamp = _parse_time(event.get("timestamp"))
        elif name in {"SAASignalsFound", "FSSBodySignals"}:
            found = bodies.get(key)
            if found is None:
                continue
            found.dss_seen = True
            found.genus.extend(_genus_names(event))
        elif name == "ScanOrganic":
            analysed = bodies.get(key)
            if analysed is None:
                continue
            analysed.dss_seen = True
            species = _species_name(event)
            if species:
                analysed.species.append(species)
            analysed.genus.extend(_genus_names(event))
    return bodies


def _parse_time(value: Any) -> datetime | None:
    if not isinstance(value, str):
        return None
    try:
        return datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None


def _label(state: _BodyState) -> bool:
    if any("tectonicas" in item.casefold() for item in state.species):
        return True
    return any("stratum" in item.casefold() for item in state.genus)


def observations_from_states(
    bodies: Iterable[_BodyState],
    *,
    rule: CandidateRule | None = None,
    require_dss: bool = True,
) -> list[Observation]:
    rule = rule or CandidateRule()
    observations: list[Observation] = []
    for state in bodies:
        if state.planet_class != HMC_PLANET_CLASS:
            continue
        if state.atmosphere not in rule.atmospheres:
            continue
        if state.gravity is None or state.temperature is None or state.pressure is None:
            continue
        if require_dss and not state.dss_seen:
            # No DSS scan means "not checked", not "empty".
            continue
        observations.append(
            Observation.model_validate(
                {
                    "system_name": state.system_name,
                    "body_name": state.body_name,
                    "atmosphere": state.atmosphere,
                    "gravity": state.gravity,
                    "temperature": state.temperature,
                    "pressure": state.pressure,
                    "present": _label(state),
                    "genus": sorted(set(state.genus)),
                    "body_id64": state.body_id64,
                    "distance_to_arrival": state.distance_to_arrival,
                    "source": "journal",
                    **(
                        {"observed_at": state.timestamp}
                        if state.timestamp is not None
                        else {}
                    ),
                }
            )
        )
    return observations


def iter_journal_observations(
    paths: Iterable[Path | str],
    *,
    rule: CandidateRule | None = None,
) -> list[Observation]:
    return observations_from_states(collect_bodies(iter_json_lines(paths)).values(), rule=rule)

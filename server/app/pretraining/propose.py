"""Ask Spansh for systems worth a trip and turn them into a flight sheet.

This is the only module in the package that needs network access, so it is
meant to run on the machine with outbound connectivity.  The Spansh bodies
search is a ``POST`` with a filter document; the shapes below were verified
against ``spansh.co.uk``:

* a single value is a string, several values are a list (OR);
* numbers use ``{"value": ["lo", "hi"], "comparison": "between"}``;
* booleans use ``{"value": "true"}``;
* ``distance`` from a reference point uses ``{"min": ..., "max": ...}``;
* ``size`` above 100 is silently clamped, so the caller paginates instead.
"""

from __future__ import annotations

import json
import math
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any

import httpx

from app.pretraining.models import CandidateRule

SEARCH_PATH = "/bodies/search"
PAGE_SIZE = 100


@dataclass(slots=True)
class BodyCandidate:
    name: str
    body_id64: int
    body_id: int | None
    atmosphere: str
    gravity: float
    temperature: float
    pressure: float
    distance_to_arrival: float | None
    signal_count: int | None
    signals_updated_at: str | None
    terraforming_state: str | None

    @classmethod
    def from_spansh(cls, payload: Mapping[str, Any]) -> BodyCandidate:
        return cls(
            name=str(payload.get("name") or ""),
            body_id64=int(payload["id64"]),
            body_id=_optional_int(payload.get("body_id")),
            atmosphere=str(payload.get("atmosphere") or ""),
            gravity=float(payload.get("gravity") or 0.0),
            temperature=float(payload.get("surface_temperature") or 0.0),
            pressure=float(payload.get("surface_pressure") or 0.0),
            distance_to_arrival=_optional_float(
                payload.get("distance_to_arrival")
            ),
            signal_count=_optional_int(payload.get("signal_count")),
            signals_updated_at=_optional_str(payload.get("signals_updated_at")),
            terraforming_state=_optional_str(payload.get("terraforming_state")),
        )

    @property
    def biology_known(self) -> bool:
        """True when Spansh already knows the biology count for this body."""
        return self.signal_count is not None


@dataclass(slots=True)
class SystemCandidate:
    system_id64: int
    name: str
    x: float
    y: float
    z: float
    bodies: list[BodyCandidate] = field(default_factory=list)

    @property
    def distance_from_sol(self) -> float:
        return math.sqrt(self.x * self.x + self.y * self.y + self.z * self.z)

    @property
    def arrival(self) -> float:
        values = [
            body.distance_to_arrival
            for body in self.bodies
            if body.distance_to_arrival is not None
        ]
        return min(values) if values else math.inf

    @property
    def blind_bodies(self) -> int:
        return sum(1 for body in self.bodies if not body.biology_known)


def build_filters(
    rule: CandidateRule,
    *,
    distance_ly: tuple[float, float],
) -> dict[str, Any]:
    """Translate a :class:`CandidateRule` into the Spansh filter document."""
    low, high = distance_ly
    return {
        "subtype": {"value": "High metal content world"},
        "is_landable": {"value": "true"},
        "atmosphere": {"value": list(rule.atmospheres)},
        "gravity": {
            "value": [str(rule.min_gravity), str(rule.max_gravity)],
            "comparison": "between",
        },
        "surface_temperature": {
            "value": [str(rule.min_temperature), str(rule.max_temperature)],
            "comparison": "between",
        },
        "surface_pressure": {
            "value": ["0", str(rule.max_pressure)],
            "comparison": "between",
        },
        "distance": {"min": str(low), "max": str(high)},
    }


class SpanshBodiesSearch:
    """Thin paginating wrapper over ``POST /bodies/search``."""

    def __init__(
        self,
        *,
        base_url: str = "https://spansh.co.uk/api",
        client: httpx.Client | None = None,
        timeout: float = 120.0,
    ) -> None:
        self._owns_client = client is None
        self._client = client or httpx.Client(
            base_url=base_url.rstrip("/"),
            timeout=timeout,
            headers={"User-Agent": "stratum-hunter/0.1 (pre-training)"},
        )

    def close(self) -> None:
        if self._owns_client:
            self._client.close()

    def search(
        self,
        filters: Mapping[str, Any],
        *,
        pages: int = 1,
        page_size: int = PAGE_SIZE,
    ) -> list[Mapping[str, Any]]:
        results: list[Mapping[str, Any]] = []
        for page in range(pages):
            response = self._client.post(
                SEARCH_PATH,
                json={
                    "size": page_size,
                    "page": page,
                    "reference_coords": {"x": 0, "y": 0, "z": 0},
                    "filters": filters,
                    "sort": [{"distance": {"direction": "asc"}}],
                },
            )
            response.raise_for_status()
            chunk = response.json().get("results") or []
            if not chunk:
                break
            results.extend(chunk)
        return results


def collect_systems(
    payloads: Iterable[Mapping[str, Any]],
    rule: CandidateRule,
) -> list[SystemCandidate]:
    """Group Spansh body rows into systems, re-applying the rule locally.

    The server-side filter is not trusted blindly: Spansh silently ignores
    unknown filter keys, so every row is checked again with :class:`CandidateRule`.
    """
    systems: dict[int, SystemCandidate] = {}
    for payload in payloads:
        body = BodyCandidate.from_spansh(payload)
        if not rule.accepts(
            atmosphere=body.atmosphere,
            gravity=body.gravity,
            temperature=body.temperature,
            pressure=body.pressure,
        ):
            continue
        system_id64 = int(payload["system_id64"])
        system = systems.get(system_id64)
        if system is None:
            system = SystemCandidate(
                system_id64=system_id64,
                name=str(payload.get("system_name") or ""),
                x=float(payload.get("system_x") or 0.0),
                y=float(payload.get("system_y") or 0.0),
                z=float(payload.get("system_z") or 0.0),
            )
            systems[system_id64] = system
        system.bodies.append(body)
    for system in systems.values():
        system.bodies.sort(key=lambda body: body.distance_to_arrival or math.inf)
    return list(systems.values())


def densest_neighbourhood(
    systems: Sequence[SystemCandidate],
    *,
    radius_ly: float,
) -> list[SystemCandidate]:
    """Return the largest set of systems that fit inside ``radius_ly``.

    Ties are broken by the mean distance from the seed, so the chosen
    neighbourhood is also the tightest one.
    """
    if not systems:
        return []
    best: tuple[int, float, int] | None = None
    best_members: list[SystemCandidate] = []
    for seed in systems:
        members = [
            other
            for other in systems
            if math.dist(
                (seed.x, seed.y, seed.z), (other.x, other.y, other.z)
            )
            <= radius_ly
        ]
        distances = [
            math.dist((seed.x, seed.y, seed.z), (other.x, other.y, other.z))
            for other in members
        ]
        mean = sum(distances) / len(distances)
        score = (len(members), -mean, seed.system_id64)
        if best is None or score > best:
            best = score
            best_members = members
    return best_members


def rank_systems(systems: Iterable[SystemCandidate]) -> list[SystemCandidate]:
    """Order by observation throughput, then by supercruise time."""
    return sorted(
        systems,
        key=lambda system: (
            -len(system.bodies),
            system.arrival,
            system.distance_from_sol,
        ),
    )


def select_batch(
    systems: Sequence[SystemCandidate],
    *,
    count: int = 10,
    radius_ly: float = 150.0,
    compact: bool = True,
    max_arrival: float = 5000.0,
) -> list[SystemCandidate]:
    """Pick ``count`` systems, optionally from one compact neighbourhood.

    ``max_arrival`` drops systems whose closest candidate is a long
    supercruise away: a 40 000 ls trip costs more time than three nearby
    systems and yields a single observation.
    """
    pool = [
        system
        for system in systems
        if system.arrival <= max_arrival and system.bodies
    ]
    if compact:
        pool = densest_neighbourhood(pool, radius_ly=radius_ly)
    return rank_systems(pool)[:count]


def render_markdown(
    batch: Sequence[SystemCandidate],
    *,
    rule: CandidateRule,
    distance_ly: tuple[float, float],
    generated_at: str | None = None,
) -> str:
    low, high = distance_ly
    total_bodies = sum(len(system.bodies) for system in batch)
    lines = [
        "# Pre-training batch",
        "",
        f"Generated: {generated_at or 'n/a'}",
        f"Filter: {rule.min_gravity}-{rule.max_gravity} g, "
        f"{rule.min_temperature}-{rule.max_temperature} K, "
        f"pressure < {rule.max_pressure} atm",
        f"Shell: {low:.0f}-{high:.0f} ly from Sol",
        f"Systems: {len(batch)}; bodies to check: {total_bodies}",
        "",
        "| # | System | Distance, ly | Bodies | Closest arrival, ls |",
        "|---|---|---|---|---|",
    ]
    for index, system in enumerate(batch, start=1):
        lines.append(
            f"| {index} | {system.name} | {system.distance_from_sol:.0f} | "
            f"{len(system.bodies)} | {system.arrival:.0f} |"
        )
    lines.extend(["", "## Bodies", ""])
    for index, system in enumerate(batch, start=1):
        lines.append(f"### {index}. {system.name}")
        lines.append("")
        lines.append("| Body | Atmosphere | g | T, K | P, atm | Biology |")
        lines.append("|---|---|---|---|---|---|")
        for body in system.bodies:
            biology = (
                f"{body.signal_count} signals"
                if body.biology_known
                else "unknown"
            )
            lines.append(
                f"| {body.name} | {body.atmosphere} | {body.gravity:.3f} | "
                f"{body.temperature:.1f} | {body.pressure:.5f} | {biology} |"
            )
        lines.append("")
    lines.append(
        "Report format: `body | atmosphere | g | T | P | yes/no | genus`"
    )
    return "\n".join(lines)


def batch_to_json(batch: Sequence[SystemCandidate]) -> str:
    payload = [
        {
            "system": system.name,
            "system_id64": system.system_id64,
            "distance_from_sol": round(system.distance_from_sol, 1),
            "bodies": [
                {
                    "name": body.name,
                    "body_id64": body.body_id64,
                    "atmosphere": body.atmosphere,
                    "gravity": round(body.gravity, 4),
                    "temperature": round(body.temperature, 2),
                    "pressure": round(body.pressure, 5),
                    "distance_to_arrival": body.distance_to_arrival,
                    "signal_count": body.signal_count,
                }
                for body in system.bodies
            ],
        }
        for system in batch
    ]
    return json.dumps(payload, indent=2)


def _optional_int(value: Any) -> int | None:
    if value is None or isinstance(value, bool):
        return None
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


def _optional_float(value: Any) -> float | None:
    if value is None or isinstance(value, bool):
        return None
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def _optional_str(value: Any) -> str | None:
    return None if value is None else str(value)


__all__ = [
    "BodyCandidate",
    "SpanshBodiesSearch",
    "SystemCandidate",
    "batch_to_json",
    "build_filters",
    "collect_systems",
    "densest_neighbourhood",
    "rank_systems",
    "render_markdown",
    "select_batch",
]

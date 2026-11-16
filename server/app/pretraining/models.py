"""Observation records for the pre-training loop.

One record is one *checked* body: a landable body the commander actually
looked at, together with whether it turned out to host Stratum Tectonicas.
Bodies the commander skipped are not observations and must not be recorded --
a missing row means "not checked", never "not present".
"""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator

LabelSource = Literal["gaze", "dss-genus", "journal"]
"""How the presence flag was established.

``gaze``       the commander opened the planet data and read the biology list;
``dss-genus``  a DSS scan reported the genus (weaker: other Stratum species
               also show the Stratum genus);
``journal``    reconstructed from an Elite Dangerous journal file.
"""


class Observation(BaseModel):
    """A single checked body."""

    model_config = ConfigDict(extra="ignore", str_strip_whitespace=True)

    system_name: str
    body_name: str
    atmosphere: str
    gravity: float = Field(description="Surface gravity in G")
    temperature: float = Field(description="Surface temperature in K")
    pressure: float = Field(description="Surface pressure in atm")
    present: bool = Field(description="Stratum Tectonicas found on the body")
    genus: list[str] = Field(default_factory=list)
    system_id64: int | None = None
    body_id64: int | None = None
    distance_to_arrival: float | None = None
    notes: str | None = None
    source: LabelSource = "gaze"
    observed_at: datetime = Field(default_factory=lambda: datetime.now(UTC))

    @field_validator("atmosphere")
    @classmethod
    def _normalise_atmosphere(cls, value: str) -> str:
        return " ".join(value.replace("_", " ").split())

    @field_validator("genus")
    @classmethod
    def _clean_genus(cls, value: list[str]) -> list[str]:
        return [item.strip() for item in value if item.strip()]

    @property
    def key(self) -> str:
        """Stable identity of the observation: the body name is galaxy-unique."""
        return self.body_name.casefold()

    def to_jsonl(self) -> str:
        return self.model_dump_json()


class CandidateRule(BaseModel):
    """A parameterised copy of the static Stratum candidate predicate."""

    model_config = ConfigDict(frozen=True)

    min_gravity: float = 0.05
    max_gravity: float = 0.61
    min_temperature: float = 165.0
    max_temperature: float = 240.0
    max_pressure: float = 0.10
    atmospheres: tuple[str, ...] = (
        "Thin Ammonia",
        "Thin Carbon dioxide",
        "Thin Sulphur dioxide",
    )

    def accepts(
        self,
        *,
        atmosphere: str,
        gravity: float,
        temperature: float,
        pressure: float,
    ) -> bool:
        return (
            atmosphere in self.atmospheres
            and self.min_gravity <= gravity <= self.max_gravity
            and self.min_temperature < temperature <= self.max_temperature
            and pressure < self.max_pressure
        )

    def accepts_observation(self, observation: Observation) -> bool:
        return self.accepts(
            atmosphere=observation.atmosphere,
            gravity=observation.gravity,
            temperature=observation.temperature,
            pressure=observation.pressure,
        )

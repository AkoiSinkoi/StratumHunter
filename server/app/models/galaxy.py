"""Models for systems, bodies and Stratum candidates."""

from __future__ import annotations

from datetime import datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict

FootfallStatus = Literal["unknown", "untouched", "visited"]
FootfallFilter = Literal["any", "untouched", "visited"]
CandidateTier = Literal["high", "standard"]
TierFilter = Literal["any", "high", "standard"]


class SystemOut(BaseModel):
    model_config = ConfigDict(extra="ignore")

    system_id64: int
    name: str
    x: float
    y: float
    z: float
    allegiance: str | None = None
    government: str | None = None
    primary_economy: str | None = None
    secondary_economy: str | None = None
    security: str | None = None
    population: int | None = None
    body_count: int | None = None
    main_star_subtype: str | None = None
    main_star_spectral_class: str | None = None
    updated_at: datetime | None = None


class BodyOut(BaseModel):
    model_config = ConfigDict(extra="ignore")

    body_id64: int
    system_id64: int
    body_id: int
    name: str
    type: str | None = None
    sub_type: str | None = None
    is_landable: bool | None = None
    gravity: float | None = None
    surface_temperature: float | None = None
    surface_pressure: float | None = None
    atmosphere_type: str | None = None
    distance_to_arrival: float | None = None
    main_star: bool | None = None
    spectral_class: str | None = None
    luminosity: str | None = None
    solar_masses: float | None = None
    solar_radius: float | None = None
    earth_masses: float | None = None
    radius: float | None = None
    volcanism_type: str | None = None
    terraforming_state: str | None = None
    reserve_level: str | None = None
    was_discovered: bool | None = None
    was_mapped: bool | None = None
    was_footfalled: bool | None = None
    footfall_source: str | None = None
    updated_at: datetime | None = None


class CandidateOut(BaseModel):
    model_config = ConfigDict(extra="ignore")

    body_id64: int
    system_id64: int
    body_id: int
    name: str
    system_name: str
    sub_type: str
    is_landable: bool
    gravity: float
    surface_temperature: float
    surface_pressure: float
    atmosphere_type: str
    distance_to_arrival: float | None = None
    was_discovered: bool | None = None
    was_mapped: bool | None = None
    was_footfalled: bool | None = None
    footfall_source: str | None = None
    footfall_status: FootfallStatus
    x: float
    y: float
    z: float
    main_star_subtype: str | None = None
    main_star_spectral_class: str | None = None
    tier: CandidateTier = "standard"


class SystemList(BaseModel):
    items: list[SystemOut]
    limit: int
    offset: int


class BodyList(BaseModel):
    items: list[BodyOut]
    system_id64: int
    limit: int
    offset: int


class CandidateList(BaseModel):
    items: list[CandidateOut]
    system_ids: list[int]
    footfall: FootfallFilter
    tier: TierFilter = "any"
    limit: int
    offset: int

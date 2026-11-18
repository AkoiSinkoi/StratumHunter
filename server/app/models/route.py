"""Models for the Spansh route proxy."""

from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

RouteMode = Literal["classic", "exact"]

_EXACT_REQUIRED = (
    "fuel_power",
    "fuel_multiplier",
    "optimal_mass",
    "base_mass",
    "tank_size",
    "internal_tank_size",
    "max_fuel_per_jump",
)


class RouteRequest(BaseModel):
    """A request for either Spansh route endpoint.

    Spansh has two related plotters:

    * ``POST /api/route`` (``mode=classic``) takes ``from``, ``to``, ``range``
      and ``efficiency``.  This is the simplest mode and is the default.
    * ``POST /api/generic/route`` (``mode=exact``) takes the ship's fuel and
      mass parameters instead of a range.  The caller must supply the values
      normally calculated by Spansh's JavaScript client from a ship build.

    The field names and form encoding were verified against the public Spansh
    web client.  Unknown fields are rejected so a typo cannot silently change
    a route.
    """

    model_config = ConfigDict(extra="forbid")

    mode: RouteMode = "classic"
    source: int = Field(gt=0, description="Source system ID64")
    destination: int = Field(gt=0, description="Destination system ID64")

    # Classic plotter fields.
    range: float | None = Field(
        default=None,
        gt=0,
        le=1000,
        description="Jump range in light years (required for classic)",
    )
    efficiency: int = Field(default=60, ge=1, le=100)
    via: list[int] = Field(default_factory=list)

    # Shared / exact-plotter fields.
    is_supercharged: bool = False
    use_supercharge: bool = True
    use_injections: bool = False
    use_injections_when_required: bool = False
    exclude_secondary: bool = False
    refuel_every_scoopable: bool = True

    fuel_power: float | None = Field(default=None, ge=0)
    fuel_multiplier: float | None = Field(default=None, ge=0)
    optimal_mass: float | None = Field(default=None, ge=0)
    base_mass: float | None = Field(default=None, ge=0)
    tank_size: float | None = Field(default=None, ge=0)
    internal_tank_size: float | None = Field(default=None, ge=0)
    reserve_size: float = Field(default=0.0, ge=0)
    max_fuel_per_jump: float | None = Field(default=None, ge=0)
    range_boost: float = Field(default=0.0, ge=0)
    ship_build: str | None = Field(default=None, max_length=256)
    max_time: int = Field(default=60, ge=60, le=3600)
    cargo: int = Field(default=0, ge=0)
    algorithm: Literal[
        "fuel",
        "fuel_jumps",
        "guided",
        "optimistic",
        "pessimistic",
    ] = "optimistic"
    supercharge_multiplier: float = Field(default=4.0, ge=0)
    injection_multiplier: float = Field(default=2.0, ge=0)

    @model_validator(mode="after")
    def _validate_mode(self) -> RouteRequest:
        if self.mode == "classic":
            if self.range is None:
                raise ValueError("range is required when mode=classic")
            if any(value <= 0 for value in self.via):
                raise ValueError("via system IDs must be positive")
            return self

        missing = [
            name
            for name in _EXACT_REQUIRED
            if getattr(self, name) is None
        ]
        if missing:
            raise ValueError(
                "mode=exact requires these ship fields: " + ", ".join(missing)
            )
        return self

    def to_spansh_form(self) -> dict[str, Any]:
        """Convert the request to the form values Spansh expects."""

        if self.mode == "classic":
            range_ly = self.range
            if range_ly is None:  # pragma: no cover - guarded by the validator
                raise ValueError("range is required when mode=classic")
            form: dict[str, Any] = {
                "from": str(self.source),
                "to": str(self.destination),
                "range": _format_number(range_ly),
                "efficiency": str(self.efficiency),
                "supercharge_multiplier": _format_number(
                    self.supercharge_multiplier
                ),
            }
            if self.via:
                form["via"] = [str(value) for value in self.via]
            return form

        form = {
            "source": str(self.source),
            "destination": str(self.destination),
            "is_supercharged": _flag(self.is_supercharged),
            "use_supercharge": _flag(self.use_supercharge),
            "use_injections": _flag(self.use_injections),
            "use_injections_when_required": _flag(
                self.use_injections_when_required
            ),
            "exclude_secondary": _flag(self.exclude_secondary),
            "refuel_every_scoopable": _flag(self.refuel_every_scoopable),
            "fuel_power": _format_number(self.fuel_power or 0.0),
            "fuel_multiplier": _format_number(self.fuel_multiplier or 0.0),
            "optimal_mass": _format_number(self.optimal_mass or 0.0),
            "base_mass": _format_number(self.base_mass or 0.0),
            "tank_size": _format_number(self.tank_size or 0.0),
            "internal_tank_size": _format_number(
                self.internal_tank_size or 0.0
            ),
            "reserve_size": _format_number(self.reserve_size),
            "max_fuel_per_jump": _format_number(
                self.max_fuel_per_jump or 0.0
            ),
            "range_boost": _format_number(self.range_boost),
            "max_time": str(self.max_time),
            "cargo": str(self.cargo),
            "algorithm": self.algorithm,
            "supercharge_multiplier": _format_number(
                self.supercharge_multiplier
            ),
            "injection_multiplier": _format_number(
                self.injection_multiplier
            ),
        }
        if self.ship_build is not None:
            form["ship_build"] = self.ship_build
        return form


class RouteResponse(BaseModel):
    status: str
    job: str | None = None
    error: str | None = None
    upstream: dict[str, Any] = Field(default_factory=dict)


class RouteResultResponse(BaseModel):
    result: dict[str, Any]


def _flag(value: bool) -> str:
    return "1" if value else "0"


def _format_number(value: float) -> str:
    if value.is_integer():
        return str(int(value))
    return repr(value)

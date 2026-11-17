"""The static Stratum Tectonicas candidate predicate.

This mirrors ``server/app/db/loaders/spansh.py``: the same atmosphere names and
the same idea of a hard gate.  It is kept as a separate copy because the desktop
app has to build into a standalone executable and must not import the server
package.

The gate is atmosphere-specific.  A single T/g/P box was wrong in both
directions: it admitted ammonia worlds far beyond the physical ceiling of that
branch, and it cut carbon-dioxide/sulphur-dioxide worlds that the branch rules
allow.  The constants below come from the SrvSurvey Tectonicas branch rules
(``docs/srvsurvey-review.md``) and the physical ceiling of the ammonia branch.

The predicate is a *gate*, not a probability: it decides which bodies are worth
scoring at all.  Ranking inside the gate is the scorer's job.
"""

from __future__ import annotations

from dataclasses import dataclass

HMC_SUBTYPE = "High metal content world"

CANDIDATE_ATMOSPHERES: tuple[str, ...] = (
    "Thin Ammonia",
    "Thin Carbon dioxide",
    "Thin Sulphur dioxide",
)

#: Global envelope.  Branch-specific rules can narrow it, never widen it.
MIN_GRAVITY = 0.05
MAX_GRAVITY = 0.62
MIN_TEMPERATURE = 165.0
MAX_TEMPERATURE = 450.0
MAX_PRESSURE = 0.10

#: Default high-confidence sub-band; a branch may override it.
HIGH_MAX_TEMPERATURE = 200.0
HIGH_MIN_GRAVITY = 0.15
HIGH_MAX_GRAVITY = 0.45


@dataclass(frozen=True, slots=True)
class AtmosphereRule:
    """The hard window for one Tectonicas atmosphere branch."""

    name: str
    max_temperature: float
    max_gravity: float
    min_gravity: float = MIN_GRAVITY
    max_pressure: float = MAX_PRESSURE
    high_max_temperature: float = HIGH_MAX_TEMPERATURE
    high_min_gravity: float = HIGH_MIN_GRAVITY
    high_max_gravity: float = HIGH_MAX_GRAVITY

    def matches(
        self, *, gravity: float, temperature: float, pressure: float
    ) -> bool:
        return (
            self.min_gravity <= gravity <= self.max_gravity
            and MIN_TEMPERATURE < temperature <= self.max_temperature
            and 0.0 <= pressure < self.max_pressure
        )

    def is_high(
        self, *, gravity: float, temperature: float, pressure: float
    ) -> bool:
        return (
            temperature <= self.high_max_temperature
            and self.high_min_gravity <= gravity <= self.high_max_gravity
            and 0.0 < pressure < self.max_pressure
        )


#: Branch rules for the three atmospheres that cover 97.4% of Tectonicas finds.
#:
#: * Ammonia: the SrvSurvey rule gives only ``temp >= 165``; the physical ceiling
#:   of the branch (176.7 K, 0.376 g, 0.0133 MPa) is used as a safety cap.
#: * Carbon dioxide: ``165..430 K``, ``g <= 0.61``.
#: * Sulphur dioxide: ``165..450 K``, ``0.28 <= g <= 0.62``.
ATMOSPHERE_RULES: dict[str, AtmosphereRule] = {
    "Thin Ammonia": AtmosphereRule(
        name="Thin Ammonia",
        max_temperature=176.7,
        max_gravity=0.376,
        max_pressure=0.0133,
        high_max_temperature=176.7,
        high_max_gravity=0.376,
    ),
    "Thin Carbon dioxide": AtmosphereRule(
        name="Thin Carbon dioxide",
        max_temperature=430.0,
        max_gravity=0.61,
    ),
    "Thin Sulphur dioxide": AtmosphereRule(
        name="Thin Sulphur dioxide",
        max_temperature=450.0,
        min_gravity=0.28,
        max_gravity=0.62,
        high_min_gravity=0.28,
    ),
}

#: Case-insensitive lookup, because the sources disagree on capitalisation
#: ("Thin Carbon Dioxide" in one export, "Thin Carbon dioxide" in another).
_ATMOSPHERE_LOOKUP: dict[str, str] = {
    name.casefold(): name for name in ATMOSPHERE_RULES
}

#: Same problem for the subtype: the dump, the API and older exports disagree
#: on capitalisation, so an exact string comparison would silently turn every
#: route into "no candidates found" the day Spansh changes a word's case.
_HMC_LOOKUP = HMC_SUBTYPE.casefold()


def is_hmc_subtype(value: object) -> bool:
    """True when ``value`` names a high metal content world, in any casing."""
    if value is None:
        return False
    text = " ".join(str(value).replace("_", " ").split())
    return text.casefold() == _HMC_LOOKUP


def normalise_atmosphere(value: object) -> str:
    """Return the canonical atmosphere name, or the cleaned text if unknown."""
    if value is None:
        return ""
    text = " ".join(str(value).replace("_", " ").split())
    return _ATMOSPHERE_LOOKUP.get(text.casefold(), text)


def is_candidate_atmosphere(atmosphere: object) -> bool:
    return normalise_atmosphere(atmosphere).casefold() in _ATMOSPHERE_LOOKUP


def rule_for(atmosphere: object) -> AtmosphereRule | None:
    """Return the branch rule for ``atmosphere``, or ``None``."""
    return ATMOSPHERE_RULES.get(normalise_atmosphere(atmosphere))


def is_candidate(
    *,
    atmosphere: object,
    gravity: float | None,
    temperature: float | None,
    pressure: float | None,
    subtype: object = HMC_SUBTYPE,
) -> bool:
    """True when the body passes the static window of its atmosphere branch."""
    if subtype is not None and not is_hmc_subtype(subtype):
        return False
    if gravity is None or temperature is None or pressure is None:
        return False
    rule = rule_for(atmosphere)
    if rule is None:
        return False
    return rule.matches(
        gravity=gravity,
        temperature=temperature,
        pressure=pressure,
    )


def tier(
    *,
    gravity: float,
    temperature: float,
    pressure: float,
    atmosphere: object,
) -> str:
    """``"high"`` for the tight sub-band, ``"standard"`` for the rest."""
    if not is_candidate(
        atmosphere=atmosphere,
        gravity=gravity,
        temperature=temperature,
        pressure=pressure,
    ):
        return "none"
    rule = rule_for(atmosphere)
    if rule is not None and rule.is_high(
        gravity=gravity,
        temperature=temperature,
        pressure=pressure,
    ):
        return "high"
    return "standard"


__all__ = [
    "ATMOSPHERE_RULES",
    "AtmosphereRule",
    "CANDIDATE_ATMOSPHERES",
    "HMC_SUBTYPE",
    "HIGH_MAX_GRAVITY",
    "HIGH_MAX_TEMPERATURE",
    "HIGH_MIN_GRAVITY",
    "MAX_GRAVITY",
    "MAX_PRESSURE",
    "MAX_TEMPERATURE",
    "MIN_GRAVITY",
    "MIN_TEMPERATURE",
    "is_candidate",
    "is_candidate_atmosphere",
    "is_hmc_subtype",
    "normalise_atmosphere",
    "rule_for",
    "tier",
]

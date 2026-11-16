"""The static Stratum Tectonicas candidate predicate.

This mirrors ``server/app/db/loaders/spansh.py``: the same thresholds, the same
atmosphere names.  It is kept as a separate copy because the desktop app has to
build into a standalone executable and must not import the server package.

The predicate is a *gate*, not a probability: it decides which bodies are worth
scoring at all.  Ranking inside the gate is the scorer's job.
"""

from __future__ import annotations

HMC_SUBTYPE = "High metal content world"

CANDIDATE_ATMOSPHERES: tuple[str, ...] = (
    "Thin Ammonia",
    "Thin Carbon dioxide",
    "Thin Sulphur dioxide",
)

MIN_GRAVITY = 0.05
MAX_GRAVITY = 0.61
MIN_TEMPERATURE = 165.0
MAX_TEMPERATURE = 240.0
MAX_PRESSURE = 0.10

# High-confidence sub-band derived from the 208 confirmed finds: 165 < T <= 200 K
# and 0.15 <= g <= 0.45 g was the tightest window that kept recall above 85%.
HIGH_MAX_TEMPERATURE = 200.0
HIGH_MIN_GRAVITY = 0.15
HIGH_MAX_GRAVITY = 0.45

#: Case-insensitive lookup, because the sources disagree on capitalisation
#: ("Thin Carbon Dioxide" in one export, "Thin Carbon dioxide" in another).
_ATMOSPHERE_LOOKUP: dict[str, str] = {
    name.casefold(): name for name in CANDIDATE_ATMOSPHERES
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
    """Return the canonical atmosphere name, or ``""`` for an empty value."""
    if value is None:
        return ""
    text = " ".join(str(value).replace("_", " ").split())
    return _ATMOSPHERE_LOOKUP.get(text.casefold(), text)


def is_candidate_atmosphere(atmosphere: object) -> bool:
    return normalise_atmosphere(atmosphere).casefold() in _ATMOSPHERE_LOOKUP


def is_candidate(
    *,
    atmosphere: object,
    gravity: float | None,
    temperature: float | None,
    pressure: float | None,
    subtype: object = HMC_SUBTYPE,
) -> bool:
    """True when the body passes the static candidate window."""
    if subtype is not None and not is_hmc_subtype(subtype):
        return False
    if gravity is None or temperature is None or pressure is None:
        return False
    return (
        is_candidate_atmosphere(atmosphere)
        and MIN_GRAVITY <= gravity <= MAX_GRAVITY
        and MIN_TEMPERATURE < temperature <= MAX_TEMPERATURE
        and 0.0 <= pressure < MAX_PRESSURE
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
    if (
        temperature <= HIGH_MAX_TEMPERATURE
        and HIGH_MIN_GRAVITY <= gravity <= HIGH_MAX_GRAVITY
        and 0.0 < pressure < MAX_PRESSURE
    ):
        return "high"
    return "standard"


__all__ = [
    "CANDIDATE_ATMOSPHERES",
    "HMC_SUBTYPE",
    "HIGH_MAX_TEMPERATURE",
    "MAX_GRAVITY",
    "MAX_PRESSURE",
    "MAX_TEMPERATURE",
    "MIN_GRAVITY",
    "MIN_TEMPERATURE",
    "is_candidate",
    "is_candidate_atmosphere",
    "is_hmc_subtype",
    "normalise_atmosphere",
    "tier",
]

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

Three extended atmospheres -- carbon-dioxide-rich, oxygen and water -- are in
the same rule pack but are off by default.  They are rare enough that including
them silently would drown the default route in low-value stops; the commander
opts in through ``Settings.extended_atmospheres``.  Their windows are copied
from the pack, including the unbounded fields the source leaves open.

The predicate is a *gate*, not a probability: it decides which bodies are worth
scoring at all.  Ranking inside the gate is the scorer's job.
"""

from __future__ import annotations

import math
from dataclasses import dataclass

HMC_SUBTYPE = "High metal content world"

#: Every spelling of the same subtype that reaches this module.
#:
#: Spansh writes "High metal content world"; the journal writes "High metal
#: content body" (its ``PlanetClass``).  Matching only the catalogue spelling
#: silently dropped every body read from a journal -- verified 2026-11-29, when
#: a system with 45 scanned high-metal worlds produced zero candidates.
_HMC_SPELLINGS: frozenset[str] = frozenset(
    {
        "high metal content world",
        "high metal content body",
        "hmc",
        "high metal content",
    }
)

#: The three branches every route screens by default.
CANDIDATE_ATMOSPHERES: tuple[str, ...] = (
    "Thin Ammonia",
    "Thin Carbon dioxide",
    "Thin Sulphur dioxide",
)

#: Branches from the pack that stay off until the commander opts in.
EXTENDED_ATMOSPHERES: tuple[str, ...] = (
    "Thin Carbon dioxide rich",
    "Thin Oxygen",
    "Thin Water",
)

#: Every branch the gate knows, default first.
ALL_ATMOSPHERES: tuple[str, ...] = (
    *CANDIDATE_ATMOSPHERES,
    *EXTENDED_ATMOSPHERES,
)

#: Default envelope of the three original branches.  Extended branches use the
#: exact windows of the rule pack instead; the source leaves some fields open.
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
    max_temperature: float = math.inf
    max_gravity: float = math.inf
    min_gravity: float = MIN_GRAVITY
    min_temperature: float = MIN_TEMPERATURE
    min_temperature_inclusive: bool = False
    min_pressure: float = 0.0
    max_pressure: float = MAX_PRESSURE
    high_max_temperature: float = HIGH_MAX_TEMPERATURE
    high_min_gravity: float = HIGH_MIN_GRAVITY
    high_max_gravity: float = HIGH_MAX_GRAVITY

    def matches(
        self, *, gravity: float, temperature: float, pressure: float
    ) -> bool:
        if self.min_temperature_inclusive:
            warm_enough = temperature >= self.min_temperature
        else:
            warm_enough = temperature > self.min_temperature
        return (
            self.min_gravity <= gravity <= self.max_gravity
            and warm_enough
            and temperature <= self.max_temperature
            and self.min_pressure <= pressure < self.max_pressure
        )

    def is_high(
        self, *, gravity: float, temperature: float, pressure: float
    ) -> bool:
        return (
            temperature <= self.high_max_temperature
            and self.high_min_gravity <= gravity <= self.high_max_gravity
            and 0.0 < pressure < self.max_pressure
        )


#: Branch rules.  The first three are always active; the extended three are
#: consulted only when :func:`rule_for` is asked for them explicitly.
#:
#: * Ammonia: the SrvSurvey rule gives only ``temp >= 165``; the physical ceiling
#:   of the branch (176.7 K, 0.376 g, 0.0133 MPa) is used as a safety cap.
#: * Carbon dioxide: ``165..430 K``, ``g <= 0.61``.
#: * Sulphur dioxide: ``165..450 K``, ``0.28 <= g <= 0.62``.
#: * Carbon dioxide rich: ``165 < T <= 246``, ``0.05 <= g <= 0.61``,
#:   ``0.007 <= P < 0.10``.
#: * Oxygen: ``T > 165``, ``g <= 0.52``, ``0.02 <= P < 0.10``; the source sets
#:   no upper temperature and no lower gravity.
#: * Water: ``T >= 390``; the source sets no gravity or pressure bound.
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
    "Thin Carbon dioxide rich": AtmosphereRule(
        name="Thin Carbon dioxide rich",
        max_temperature=246.0,
        max_gravity=0.61,
        min_pressure=0.007,
    ),
    "Thin Oxygen": AtmosphereRule(
        name="Thin Oxygen",
        min_gravity=0.0,
        max_gravity=0.52,
        min_pressure=0.02,
    ),
    "Thin Water": AtmosphereRule(
        name="Thin Water",
        min_gravity=0.0,
        min_temperature=390.0,
        min_temperature_inclusive=True,
        max_pressure=math.inf,
    ),
}

#: Case-insensitive lookup, because the sources disagree on capitalisation
#: ("Thin Carbon Dioxide" in one export, "Thin Carbon dioxide" in another).
_ATMOSPHERE_LOOKUP: dict[str, str] = {
    name.casefold(): name for name in ATMOSPHERE_RULES
}

#: Extended branch names, casefolded, so a lookup can refuse them by default
#: without a second table.
_EXTENDED_LOOKUP: frozenset[str] = frozenset(
    name.casefold() for name in EXTENDED_ATMOSPHERES
)

#: Same problem for the subtype: the dump, the API and the journal disagree --
#: the journal writes "body" where the catalogue writes "world" -- so the check
#: goes through :data:`_HMC_SPELLINGS` rather than one exact string.


def is_hmc_subtype(value: object) -> bool:
    """True when ``value`` names a high metal content world, in any casing.

    Both spellings count: the catalogue says "world", the journal says "body".
    """
    if value is None:
        return False
    text = " ".join(str(value).replace("_", " ").split())
    return text.casefold() in _HMC_SPELLINGS


def normalise_atmosphere(value: object) -> str:
    """Return the canonical atmosphere name, or the cleaned text if unknown.

    Three spellings of the same branch reach this function, and all three used
    to miss the rule table:

    * the rule pack writes ``Thin Sulphur dioxide``;
    * the journal writes ``thin sulfur dioxide atmosphere`` -- lowercase, the
      American ``sulfur``, and a trailing `` atmosphere``.  A journal-sourced
      body therefore collapsed to ``atm_other`` in ``extract_features``, scored
      0.01 from the prior instead of 0.89, and was told "атмосфера вне ветки"
      after FSS.  Measured on 2026-11-28: 90 of 205 feedback rows were encoded
      that way, 184 of them as ``atm_other``;
    * Spansh writes the rich branches with a hyphen (``Thin Carbon dioxide-rich``,
      ``Thin Water-rich``) while the rule pack uses a space.

    Collapsing separators, the `` atmosphere`` suffix and the sulphur/sulfur
    spelling here keeps the gate from silently dropping real candidates.
    """
    if value is None:
        return ""
    text = " ".join(str(value).replace("_", " ").replace("-", " ").split())
    folded = text.casefold()
    # The journal appends " atmosphere" to every value ("thin ammonia
    # atmosphere"); the rule table never carries it.
    folded = folded.removesuffix(" atmosphere").strip()
    # IUPAC spells it sulfur, the rule pack and Spansh use sulphur.
    folded = folded.replace("sulfur", "sulphur")
    return _ATMOSPHERE_LOOKUP.get(folded, text)


def is_candidate_atmosphere(
    atmosphere: object, *, include_extended: bool = False
) -> bool:
    """True for a branch the gate screens, extended ones only on request."""
    return rule_for(atmosphere, include_extended=include_extended) is not None


def rule_for(
    atmosphere: object, *, include_extended: bool = False
) -> AtmosphereRule | None:
    """Return the branch rule for ``atmosphere``, or ``None``.

    ``include_extended`` defaults to ``False``: the three extended branches are
    known names (so they normalise and can be shown in the body card) but are
    not candidates until the commander enables them.
    """
    name = normalise_atmosphere(atmosphere)
    folded = name.casefold()
    if folded not in _ATMOSPHERE_LOOKUP:
        return None
    if not include_extended and folded in _EXTENDED_LOOKUP:
        return None
    return ATMOSPHERE_RULES.get(name)


def is_candidate(
    *,
    atmosphere: object,
    gravity: float | None,
    temperature: float | None,
    pressure: float | None,
    subtype: object = HMC_SUBTYPE,
    include_extended: bool = False,
) -> bool:
    """True when the body passes the static window of its atmosphere branch."""
    if subtype is not None and not is_hmc_subtype(subtype):
        return False
    if gravity is None or temperature is None or pressure is None:
        return False
    rule = rule_for(atmosphere, include_extended=include_extended)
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
    include_extended: bool = False,
) -> str:
    """``"high"`` for the tight sub-band, ``"standard"`` for the rest."""
    if not is_candidate(
        atmosphere=atmosphere,
        gravity=gravity,
        temperature=temperature,
        pressure=pressure,
        include_extended=include_extended,
    ):
        return "none"
    rule = rule_for(atmosphere, include_extended=include_extended)
    if rule is not None and rule.is_high(
        gravity=gravity,
        temperature=temperature,
        pressure=pressure,
    ):
        return "high"
    return "standard"


__all__ = [
    "ALL_ATMOSPHERES",
    "ATMOSPHERE_RULES",
    "AtmosphereRule",
    "CANDIDATE_ATMOSPHERES",
    "EXTENDED_ATMOSPHERES",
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

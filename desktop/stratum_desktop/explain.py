"""Why a body is on the short list: its branches and the factors behind them.

The rule pack answers "does this body satisfy this branch?" with a single
boolean.  That is enough for a gate, but not for a card: the commander has to
see *which* branch accepted the planet and *which* values carried it there, or
the percentage stays a number without a reason.

This module is the bridge between :mod:`stratum_desktop.rules` and the UI.  It
does not change the gate and does not touch the model: it re-reads one body
against the rules of its atmosphere and returns a small, testable structure.

Three states describe a branch:

``matched``
    Every condition the catalogue can supply is satisfied.  Composition (and
    volcanism, when the body has no value) may still be unchecked; those are
    listed as unverified instead of being silently treated as passed.

``possible``
    Nothing contradicts the branch, but a required numeric value is missing, so
    the branch cannot be confirmed.

``rejected``
    A known condition fails: another atmosphere, another body type, a value
    outside its window or a volcanism type the branch does not allow.

Composition stays unverified on purpose.  ``galaxy.Body`` carries no gas
fractions, and inventing them would turn a caveat into a false confirmation
(``docs/srvsurvey-review.md``, section 6).
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Literal

from .filter import normalise_atmosphere, tier as gate_tier
from .galaxy import Body
from .rules import Bound, RulePack, VariantRule

OK = "ok"
MISS = "miss"
UNKNOWN = "unknown"

BranchState = Literal["matched", "possible", "rejected"]

_FIELD_TITLES = {
    "temperature": "Температура",
    "gravity": "Гравитация",
    "pressure": "Давление",
}
_FIELD_SYMBOLS = {
    "temperature": "T",
    "gravity": "g",
    "pressure": "P",
}
_FIELD_UNITS = {
    "temperature": "K",
    "gravity": "g",
    "pressure": "атм",
}

_NO_VOLCANISM = frozenset({"none", "no volcanism", "нет"})


@dataclass(frozen=True, slots=True)
class Factor:
    """One condition of one branch, with the body's value and the verdict."""

    title: str
    actual: str
    window: str
    verdict: str
    comment: str = ""

    @property
    def ok(self) -> bool:
        return self.verdict == OK

    @property
    def failed(self) -> bool:
        return self.verdict == MISS

    @property
    def unknown(self) -> bool:
        return self.verdict == UNKNOWN


@dataclass(frozen=True, slots=True)
class BranchVerdict:
    """One variant rule read against the body."""

    rule: VariantRule
    state: BranchState
    factors: tuple[Factor, ...]

    @property
    def matched(self) -> bool:
        return self.state == "matched"

    @property
    def possible(self) -> bool:
        return self.state == "possible"

    @property
    def rejected(self) -> bool:
        return self.state == "rejected"

    @property
    def misses(self) -> tuple[Factor, ...]:
        return tuple(factor for factor in self.factors if factor.failed)

    @property
    def unknowns(self) -> tuple[Factor, ...]:
        return tuple(factor for factor in self.factors if factor.unknown)

    @property
    def missing(self) -> tuple[Factor, ...]:
        """Unknown factors a confirmation actually waits for.

        Composition is never in the catalogue and a missing volcanism value is
        a caveat, not a reason to call the branch unconfirmed.
        """
        return tuple(
            factor
            for factor in self.unknowns
            if factor.title not in {"Состав", "Вулканизм"}
        )


@dataclass(frozen=True, slots=True)
class Explanation:
    """Everything the body card needs about one body."""

    body: Body
    atmosphere: str
    tier: str
    branches: tuple[BranchVerdict, ...]
    unverified: tuple[str, ...]
    pack_title: str
    pack_version: str
    source_name: str
    reviewed: str

    @property
    def matched(self) -> tuple[BranchVerdict, ...]:
        return tuple(item for item in self.branches if item.matched)

    @property
    def possible(self) -> tuple[BranchVerdict, ...]:
        return tuple(item for item in self.branches if item.possible)

    @property
    def rejected(self) -> tuple[BranchVerdict, ...]:
        return tuple(item for item in self.branches if item.rejected)

    @property
    def primary(self) -> BranchVerdict | None:
        """The branch to put first: a confirmed one, else a possible one."""
        for item in self.branches:
            if item.matched:
                return item
        for item in self.branches:
            if item.possible:
                return item
        return None


def explain_body(
    body: Body,
    pack: RulePack,
    *,
    include_optional: bool = False,
) -> Explanation:
    """Read ``body`` against every branch of its atmosphere in ``pack``."""
    atmosphere = normalise_atmosphere(body.atmosphere)
    rules = pack.rules_for_atmosphere(
        atmosphere, include_optional=include_optional
    )
    branches = tuple(_verdict(body, rule) for rule in rules)

    unverified: list[str] = []
    if not rules:
        unverified.append(
            f"В наборе правил нет ветки для атмосферы «{atmosphere or '—'}»."
        )
    elif any(rule.composition_any for rule in rules):
        unverified.append(
            "Состав атмосферы: в каталоге маршрута нет долей газов, поэтому "
            "условие состава не проверено."
        )
    if _volcanism_missing(body) and any(
        rule.volcanism is not None for rule in rules
    ):
        unverified.append(
            "Вулканизм: поле тела пустое, ограничение ветки не проверено."
        )

    return Explanation(
        body=body,
        atmosphere=atmosphere,
        tier=_tier(body),
        branches=branches,
        unverified=tuple(unverified),
        pack_title=pack.title,
        pack_version=pack.version,
        source_name=pack.source.name,
        reviewed=pack.source.reviewed,
    )


def _verdict(body: Body, rule: VariantRule) -> BranchVerdict:
    factors: list[Factor] = []
    blocking_unknown = False
    failed = False

    # The branch was selected by atmosphere, so this factor is normally true;
    # it is kept because a body card should show the first condition too.
    same_atmosphere = _plain(normalise_atmosphere(body.atmosphere)) == _plain(
        rule.atmosphere
    )
    factors.append(
        Factor(
            title="Атмосфера",
            actual=normalise_atmosphere(body.atmosphere) or "—",
            window=rule.atmosphere,
            verdict=OK if same_atmosphere else MISS,
        )
    )
    failed = failed or not same_atmosphere

    if rule.body_types:
        subtype = _plain(body.subtype)
        if not subtype:
            verdict = UNKNOWN
            blocking_unknown = True
            comment = "тип тела не указан"
        else:
            allowed = any(subtype == _plain(item) for item in rule.body_types)
            verdict = OK if allowed else MISS
            failed = failed or not allowed
            comment = "" if allowed else "не входит в ветку"
        factors.append(
            Factor(
                title="Тип тела",
                actual=body.subtype or "—",
                window=" / ".join(rule.body_types),
                verdict=verdict,
                comment=comment,
            )
        )

    values = {
        "temperature": body.temperature,
        "gravity": body.gravity,
        "pressure": body.pressure,
    }
    for bound in rule.bounds:
        factor = _bound_factor(bound, values[bound.field])
        factors.append(factor)
        if factor.failed:
            failed = True
        elif factor.unknown:
            blocking_unknown = True

    if rule.volcanism is not None:
        factor = _volcanism_factor(body, rule)
        factors.append(factor)
        if factor.failed:
            failed = True

    if rule.composition_any:
        factors.append(
            Factor(
                title="Состав",
                actual="нет данных",
                window=_composition_text(rule),
                verdict=UNKNOWN,
                comment="в каталоге нет долей газов",
            )
        )

    if failed:
        state: BranchState = "rejected"
    elif blocking_unknown:
        state = "possible"
    else:
        state = "matched"
    return BranchVerdict(rule=rule, state=state, factors=tuple(factors))


def _bound_factor(bound: Bound, value: float | None) -> Factor:
    title = _FIELD_TITLES.get(bound.field, bound.field)
    window = _window_text(bound)
    if value is None:
        return Factor(
            title=title,
            actual="—",
            window=window,
            verdict=UNKNOWN,
        )
    if bound.contains(value):
        return Factor(
            title=title,
            actual=_value_text(bound.field, value),
            window=window,
            verdict=OK,
        )
    return Factor(
        title=title,
        actual=_value_text(bound.field, value),
        window=window,
        verdict=MISS,
        comment=_distance_text(bound, value),
    )


def _volcanism_factor(body: Body, rule: VariantRule) -> Factor:
    allowed = " / ".join(rule.volcanism or ())
    raw = (body.volcanism or "").strip()
    if not raw:
        return Factor(
            title="Вулканизм",
            actual="—",
            window=allowed,
            verdict=UNKNOWN,
        )
    ok = any(
        _volcanism_key(raw) == _volcanism_key(item)
        for item in (rule.volcanism or ())
    )
    return Factor(
        title="Вулканизм",
        actual=raw,
        window=allowed,
        verdict=OK if ok else MISS,
        comment="" if ok else "не входит в список ветки",
    )


def _tier(body: Body) -> str:
    if (
        body.gravity is None
        or body.temperature is None
        or body.pressure is None
    ):
        return "none"
    return gate_tier(
        gravity=body.gravity,
        temperature=body.temperature,
        pressure=body.pressure,
        atmosphere=body.atmosphere,
    )


def _plain(value: object) -> str:
    return " ".join(str(value).replace("_", " ").split()).casefold()


def _volcanism_key(value: str) -> str:
    key = _plain(value)
    return "none" if key in _NO_VOLCANISM else key


def _volcanism_missing(body: Body) -> bool:
    return not (body.volcanism or "").strip()


def _value_text(field: str, value: float) -> str:
    unit = _FIELD_UNITS.get(field, "")
    if field == "temperature":
        number = f"{value:.1f}"
    elif field == "gravity":
        number = f"{value:.3f}"
    elif field == "pressure":
        number = f"{value:.4f}"
    else:
        number = f"{value:g}"
    return f"{number} {unit}".strip()


def _window_text(bound: Bound) -> str:
    symbol = _FIELD_SYMBOLS.get(bound.field, bound.field)
    if bound.minimum is not None and bound.maximum is not None:
        left = "≤" if bound.min_inclusive else "<"
        right = "≤" if bound.max_inclusive else "<"
        return (
            f"{bound.minimum:g} {left} {symbol} {right} "
            f"{bound.maximum:g}"
        )
    if bound.minimum is not None:
        sign = "≥" if bound.min_inclusive else ">"
        return f"{symbol} {sign} {bound.minimum:g}"
    if bound.maximum is not None:
        sign = "≤" if bound.max_inclusive else "<"
        return f"{symbol} {sign} {bound.maximum:g}"
    return "не задано"


def _distance_text(bound: Bound, value: float) -> str:
    unit = _FIELD_UNITS.get(bound.field, "")
    if bound.minimum is not None and value < bound.minimum:
        return f"ниже минимума на {_short(bound.minimum - value)} {unit}".strip()
    if bound.maximum is not None and value > bound.maximum:
        return f"выше максимума на {_short(value - bound.maximum)} {unit}".strip()
    return "вне окна"


def _short(value: float) -> str:
    return f"{value:.4g}"


def _composition_text(rule: VariantRule) -> str:
    groups: list[str] = []
    for group in rule.composition_any:
        terms = " и ".join(
            f"{term.gas} ≥ {term.min_percent:g} %" for term in group
        )
        groups.append(terms)
    return " или ".join(groups)


__all__ = [
    "BranchState",
    "BranchVerdict",
    "Explanation",
    "Factor",
    "explain_body",
]

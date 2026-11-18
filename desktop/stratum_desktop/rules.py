"""The versioned rule pack of Stratum Tectonicas branches.

The pack is a read-only JSON resource (``data/rule_pack.json``) that carries
what the app knows about the species *before* any statistics: which atmospheres
the branch occurs in, the temperature/gravity/pressure window of each variant,
the volcanism and composition the source rule names, where the knowledge came
from and when it was reviewed.

Three layers stay separate on purpose:

* the **pack** is data -- it can be updated without touching the code;
* the **gate** (:mod:`stratum_desktop.filter`) is the fast predicate the
  planner calls for the three default atmospheres;
* the **model** ranks bodies inside the gate.

The loader is strict.  A misspelled condition field would otherwise widen the
gate silently, so unknown keys, unknown field names, inverted ranges, duplicate
ids and a newer ``schema_version`` are refused with a message that names the
offending path.  A missing or damaged pack must be handled by the caller; it
never falls back to "no rules" on its own.

Composition and volcanism are carried but not evaluated yet: ``galaxy.Body``
does not parse the atmosphere mix, the star type or the galactic region
(``docs/srvsurvey-review.md``, section 6).  Evaluating them now would mean
inventing the missing inputs, so :meth:`VariantRule.matches` uses the numeric
window and the atmosphere only, and the rest is kept for P1-2.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path
from typing import Any, NoReturn

from .filter import HMC_SUBTYPE, normalise_atmosphere
from .settings import resource_path

PACK_FILE = "data/rule_pack.json"
PACK_SCHEMA_VERSION = 1

#: Condition fields the evaluator can read from ``galaxy.Body`` today.
SUPPORTED_FIELDS = ("temperature", "gravity", "pressure")

_TOP_LEVEL_KEYS = frozenset({"schema_version", "pack", "rules"})
_PACK_KEYS = frozenset(
    {"id", "version", "title", "genus", "species", "source", "notes"}
)
_SOURCE_KEYS = frozenset({"name", "url", "reviewed", "reference"})
_RULE_KEYS = frozenset(
    {
        "id",
        "variant",
        "atmosphere",
        "bounds",
        "body_types",
        "volcanism",
        "composition_any",
        "enabled_by_default",
        "hits",
        "note",
    }
)
_BOUND_KEYS = frozenset({"field", "min", "max", "min_inclusive", "max_inclusive"})
_COMPOSITION_TERM_KEYS = frozenset({"gas", "min_percent"})


class RulePackError(ValueError):
    """The pack cannot be read, or it does not match the declared schema."""


def _fail(where: str, message: str) -> NoReturn:
    raise RulePackError(f"{where}: {message}")


def _object(value: Any, where: str) -> dict[str, Any]:
    if not isinstance(value, dict):
        _fail(where, f"ожидался объект, получено {type(value).__name__}")
    return value


def _only(payload: dict[str, Any], allowed: frozenset[str], where: str) -> None:
    unknown = sorted(set(payload) - allowed)
    if unknown:
        _fail(where, "неизвестные поля: " + ", ".join(unknown))


def _required(payload: dict[str, Any], key: str, where: str) -> Any:
    if key not in payload:
        _fail(where, f"обязательное поле «{key}» отсутствует")
    return payload[key]


def _text(payload: dict[str, Any], key: str, where: str) -> str:
    value = _required(payload, key, where)
    if not isinstance(value, str) or not value.strip():
        _fail(f"{where}.{key}", f"ожидался непустой текст, получено {value!r}")
    return value.strip()


def _optional_text(payload: dict[str, Any], key: str, where: str) -> str:
    if key not in payload:
        return ""
    value = payload[key]
    if not isinstance(value, str):
        _fail(f"{where}.{key}", f"ожидался текст, получено {value!r}")
    return value.strip()


def _number(value: Any, where: str) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        _fail(where, f"ожидалось число, получено {value!r}")
    result = float(value)
    if result != result or result in (float("inf"), float("-inf")):
        _fail(where, "значение должно быть конечным числом")
    return result


def _optional_number(payload: dict[str, Any], key: str, where: str) -> float | None:
    if key not in payload:
        return None
    return _number(payload[key], f"{where}.{key}")


def _optional_bool(payload: dict[str, Any], key: str, where: str, default: bool) -> bool:
    if key not in payload:
        return default
    value = payload[key]
    if not isinstance(value, bool):
        _fail(f"{where}.{key}", f"ожидалось true или false, получено {value!r}")
    return value


def _optional_count(payload: dict[str, Any], key: str, where: str) -> int | None:
    if key not in payload:
        return None
    value = payload[key]
    if isinstance(value, bool) or not isinstance(value, int) or value < 0:
        _fail(f"{where}.{key}", f"ожидалось целое >= 0, получено {value!r}")
    return value


def _text_list(value: Any, where: str, *, allow_empty: bool) -> tuple[str, ...]:
    if not isinstance(value, list):
        _fail(where, f"ожидался список строк, получено {type(value).__name__}")
    if not value and not allow_empty:
        _fail(where, "список не должен быть пустым")
    items: list[str] = []
    for index, item in enumerate(value):
        if not isinstance(item, str) or not item.strip():
            _fail(f"{where}[{index}]", f"ожидалась непустая строка, получено {item!r}")
        items.append(item.strip())
    return tuple(items)


@dataclass(frozen=True, slots=True)
class Bound:
    """One inclusive/exclusive numeric window on a body property."""

    field: str
    minimum: float | None = None
    maximum: float | None = None
    min_inclusive: bool = True
    max_inclusive: bool = True

    def contains(self, value: float | None) -> bool:
        """True when ``value`` is inside the window; ``None`` never is."""
        if value is None:
            return False
        if self.minimum is not None:
            if value < self.minimum:
                return False
            if value == self.minimum and not self.min_inclusive:
                return False
        if self.maximum is not None:
            if value > self.maximum:
                return False
            if value == self.maximum and not self.max_inclusive:
                return False
        return True


@dataclass(frozen=True, slots=True)
class CompositionTerm:
    """A minimum percentage of one gas, e.g. ``NH3 >= 100``."""

    gas: str
    min_percent: float


@dataclass(frozen=True, slots=True)
class VariantRule:
    """One variant of a species: atmosphere, numeric window, extras.

    ``volcanism`` is ``None`` when the source does not constrain it; a tuple
    lists the allowed values (``"None"`` means "no volcanism").  An empty tuple
    is a real constraint -- nothing is allowed.

    ``composition_any`` is a disjunction of conjunctions: the outer tuple is
    "or", each inner tuple is "and".  It is data only for now; see the module
    docstring.
    """

    id: str
    variant: str
    atmosphere: str
    bounds: tuple[Bound, ...]
    body_types: tuple[str, ...] = (HMC_SUBTYPE,)
    volcanism: tuple[str, ...] | None = None
    composition_any: tuple[tuple[CompositionTerm, ...], ...] = ()
    enabled_by_default: bool = True
    hits: int | None = None
    note: str = ""

    def bound(self, field: str) -> Bound | None:
        for item in self.bounds:
            if item.field == field:
                return item
        return None

    def matches(
        self,
        *,
        atmosphere: object,
        gravity: float | None,
        temperature: float | None,
        pressure: float | None,
        subtype: object = None,
    ) -> bool:
        """True when the body falls inside the evaluated part of the rule."""
        if not _same_atmosphere(atmosphere, self.atmosphere):
            return False
        if subtype is not None and self.body_types:
            text = _plain(subtype)
            if not any(text == _plain(item) for item in self.body_types):
                return False
        values = {
            "temperature": temperature,
            "gravity": gravity,
            "pressure": pressure,
        }
        return all(bound.contains(values[bound.field]) for bound in self.bounds)


@dataclass(frozen=True, slots=True)
class RuleSource:
    """Where the pack came from and when it was last reviewed."""

    name: str
    reviewed: str
    reference: str
    url: str = ""


@dataclass(frozen=True, slots=True)
class RulePack:
    """A loaded, validated pack."""

    pack_id: str
    version: str
    title: str
    genus: str
    species: str
    source: RuleSource
    rules: tuple[VariantRule, ...]
    schema_version: int = PACK_SCHEMA_VERSION
    notes: str = ""

    @property
    def default_rules(self) -> tuple[VariantRule, ...]:
        return tuple(rule for rule in self.rules if rule.enabled_by_default)

    @property
    def optional_rules(self) -> tuple[VariantRule, ...]:
        return tuple(rule for rule in self.rules if not rule.enabled_by_default)

    def rule(self, rule_id: str) -> VariantRule | None:
        for rule in self.rules:
            if rule.id == rule_id:
                return rule
        return None

    def rules_for_atmosphere(
        self, atmosphere: object, *, include_optional: bool = False
    ) -> tuple[VariantRule, ...]:
        pool = self.rules if include_optional else self.default_rules
        return tuple(
            rule for rule in pool if _same_atmosphere(atmosphere, rule.atmosphere)
        )

    def matching(
        self,
        *,
        atmosphere: object,
        gravity: float | None,
        temperature: float | None,
        pressure: float | None,
        subtype: object = None,
        include_optional: bool = False,
    ) -> tuple[VariantRule, ...]:
        """Every rule that accepts the body, in pack order."""
        pool = self.rules if include_optional else self.default_rules
        return tuple(
            rule
            for rule in pool
            if rule.matches(
                atmosphere=atmosphere,
                gravity=gravity,
                temperature=temperature,
                pressure=pressure,
                subtype=subtype,
            )
        )


def _plain(value: object) -> str:
    """Case- and underscore-insensitive text, as the sources disagree."""
    return " ".join(str(value).replace("_", " ").split()).casefold()


def _same_atmosphere(left: object, right: object) -> bool:
    """Compare names the way the gate does, but without knowing every branch."""
    return _plain(normalise_atmosphere(left)) == _plain(right)


def _parse_bound(raw: Any, where: str) -> Bound:
    payload = _object(raw, where)
    _only(payload, _BOUND_KEYS, where)
    field = _text(payload, "field", where)
    if field not in SUPPORTED_FIELDS:
        _fail(
            f"{where}.field",
            f"неизвестное поле {field!r}; поддерживаются: "
            + ", ".join(SUPPORTED_FIELDS),
        )
    minimum = _optional_number(payload, "min", where)
    maximum = _optional_number(payload, "max", where)
    if minimum is None and maximum is None:
        _fail(where, "нужен хотя бы один предел: «min» или «max»")
    if minimum is not None and maximum is not None and minimum > maximum:
        _fail(where, f"нижний предел {minimum} больше верхнего {maximum}")
    return Bound(
        field=field,
        minimum=minimum,
        maximum=maximum,
        min_inclusive=_optional_bool(payload, "min_inclusive", where, True),
        max_inclusive=_optional_bool(payload, "max_inclusive", where, True),
    )


def _parse_composition(
    raw: Any, where: str
) -> tuple[tuple[CompositionTerm, ...], ...]:
    if not isinstance(raw, list) or not raw:
        _fail(where, "ожидался непустой список групп")
    groups: list[tuple[CompositionTerm, ...]] = []
    for group_index, group_raw in enumerate(raw):
        group_where = f"{where}[{group_index}]"
        if not isinstance(group_raw, list) or not group_raw:
            _fail(group_where, "ожидался непустой список газов")
        terms: list[CompositionTerm] = []
        for term_index, term_raw in enumerate(group_raw):
            term_where = f"{group_where}[{term_index}]"
            term = _object(term_raw, term_where)
            _only(term, _COMPOSITION_TERM_KEYS, term_where)
            gas = _text(term, "gas", term_where)
            min_percent = _number(
                _required(term, "min_percent", term_where),
                f"{term_where}.min_percent",
            )
            if min_percent < 0:
                _fail(
                    f"{term_where}.min_percent",
                    "доля не может быть отрицательной",
                )
            terms.append(CompositionTerm(gas=gas, min_percent=min_percent))
        groups.append(tuple(terms))
    return tuple(groups)


def _parse_rule(raw: Any, where: str) -> VariantRule:
    payload = _object(raw, where)
    _only(payload, _RULE_KEYS, where)
    bounds_raw = payload.get("bounds")
    if not isinstance(bounds_raw, list) or not bounds_raw:
        _fail(f"{where}.bounds", "ожидался непустой список условий")
    bounds = tuple(
        _parse_bound(item, f"{where}.bounds[{index}]")
        for index, item in enumerate(bounds_raw)
    )
    fields = [bound.field for bound in bounds]
    duplicates = sorted({field for field in fields if fields.count(field) > 1})
    if duplicates:
        _fail(f"{where}.bounds", "поле встречается дважды: " + ", ".join(duplicates))
    body_types = (
        _text_list(
            payload["body_types"], f"{where}.body_types", allow_empty=False
        )
        if "body_types" in payload
        else (HMC_SUBTYPE,)
    )
    volcanism = (
        _text_list(payload["volcanism"], f"{where}.volcanism", allow_empty=True)
        if "volcanism" in payload
        else None
    )
    composition = (
        _parse_composition(payload["composition_any"], f"{where}.composition_any")
        if "composition_any" in payload
        else ()
    )
    return VariantRule(
        id=_text(payload, "id", where),
        variant=_text(payload, "variant", where),
        atmosphere=normalise_atmosphere(_text(payload, "atmosphere", where)),
        bounds=bounds,
        body_types=body_types,
        volcanism=volcanism,
        composition_any=composition,
        enabled_by_default=_optional_bool(
            payload, "enabled_by_default", where, True
        ),
        hits=_optional_count(payload, "hits", where),
        note=_optional_text(payload, "note", where),
    )


def parse_rule_pack(payload: Any) -> RulePack:
    """Validate a decoded JSON payload and build a :class:`RulePack`."""
    top = _object(payload, "rule pack")
    _only(top, _TOP_LEVEL_KEYS, "rule pack")
    version = top.get("schema_version")
    if (
        isinstance(version, bool)
        or not isinstance(version, int)
        or version != PACK_SCHEMA_VERSION
    ):
        _fail(
            "rule pack",
            f"schema_version={version!r} не поддерживается "
            f"(нужна {PACK_SCHEMA_VERSION})",
        )
    pack = _object(_required(top, "pack", "rule pack"), "pack")
    _only(pack, _PACK_KEYS, "pack")
    source = _object(_required(pack, "source", "pack"), "pack.source")
    _only(source, _SOURCE_KEYS, "pack.source")
    raw_rules = _required(top, "rules", "rule pack")
    if not isinstance(raw_rules, list) or not raw_rules:
        _fail("rules", "ожидался непустой список правил")
    rules = tuple(
        _parse_rule(item, f"rules[{index}]")
        for index, item in enumerate(raw_rules)
    )
    ids = [rule.id for rule in rules]
    duplicates = sorted({rule_id for rule_id in ids if ids.count(rule_id) > 1})
    if duplicates:
        _fail("rules", "повторяющиеся id: " + ", ".join(duplicates))
    return RulePack(
        pack_id=_text(pack, "id", "pack"),
        version=_text(pack, "version", "pack"),
        title=_text(pack, "title", "pack"),
        genus=_text(pack, "genus", "pack"),
        species=_text(pack, "species", "pack"),
        source=RuleSource(
            name=_text(source, "name", "pack.source"),
            reviewed=_text(source, "reviewed", "pack.source"),
            reference=_text(source, "reference", "pack.source"),
            url=_optional_text(source, "url", "pack.source"),
        ),
        rules=rules,
        notes=_optional_text(pack, "notes", "pack"),
    )


def load_rule_pack(path: Path | None = None) -> RulePack:
    """Read and validate a pack; ``None`` means the bundled resource."""
    target = path if path is not None else resource_path(PACK_FILE)
    try:
        text = target.read_text(encoding="utf-8-sig")
    except OSError as exc:
        raise RulePackError(f"файл правил не прочитан: {target} ({exc})") from exc
    try:
        payload = json.loads(text)
    except ValueError as exc:
        raise RulePackError(
            f"файл правил не разобран как JSON: {target} ({exc})"
        ) from exc
    try:
        return parse_rule_pack(payload)
    except RulePackError as exc:
        raise RulePackError(f"{target}: {exc}") from exc


__all__ = [
    "Bound",
    "CompositionTerm",
    "PACK_FILE",
    "PACK_SCHEMA_VERSION",
    "RulePack",
    "RulePackError",
    "RuleSource",
    "SUPPORTED_FIELDS",
    "VariantRule",
    "load_rule_pack",
    "parse_rule_pack",
]

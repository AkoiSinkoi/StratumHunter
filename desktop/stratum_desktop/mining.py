"""Где искать минералы: кольца с известным составом и поверхностные точки.

Два разных вопроса, поэтому и два режима.

**Кольца.** Spansh публикует список минералов для каждого кольца
(``rings[].signals``), и это единственное свидетельство до вылета: командир
видит «в этом кольце Моноцит» и летит туда, а не наугад.  Проверено 2026-11-29
на 381 журнале (368 МБ): из 1 184 находок Монацита **все** пришлись на кольца
класса ``MetalRich``, Платина — на ``Metalic``, Мусгравит — на ``Rocky``.
Класс кольца полезен как подсказка, но список минералов сильнее: он называет
конкретный минерал.

**Поверхность.** ``$PlanetaryMiningLocation_Name;`` даёт только **число**
точек добычи на теле, без указания минерала.  Поэтому в этом режиме честная
формулировка — «здесь N точек», а не «здесь Моноцит».  Минерал становится
известен только после посадки и сбора, и до тех пор его нельзя предсказать ни
по Spansh, ни по EDDN (проверено: EDDN минералов не публикует).

Модуль ничего не пишет и не кеширует сам: он читает каталог и возвращает
готовые строки для таблицы.
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field

from .galaxy import Body, Galaxy, SystemRef, normalise_ring_class

#: Целевые минералы и класс кольца, где они встречались в живых журналах.
#: ``None`` значит «класс неизвестен»: по Грандиериту данных нет вовсе.
TARGET_MINERALS: dict[str, str | None] = {
    "Monazite": "MetalRich",
    "Musgravite": "Rocky",
    "Grandidierite": None,
}

#: Русские названия, чтобы таблица читалась без словаря.
MINERAL_TITLES: dict[str, str] = {
    "Monazite": "Монацит",
    "Musgravite": "Мусгравит",
    "Grandidierite": "Грандиерит",
    "Platinum": "Платина",
    "Painite": "Пейнит",
    "Rhodplumsite": "Родплумсайт",
    "Serendibite": "Серендибит",
    "Benitoite": "Бенитоит",
}

#: Классы колец, которые вообще имеют смысл для добычи.
RING_CLASSES: tuple[str, ...] = ("MetalRich", "Metalic", "Rocky", "Icy")


def mineral_title(name: str) -> str:
    return MINERAL_TITLES.get(name, name)


@dataclass(frozen=True, slots=True)
class RingHit:
    """Одно кольцо с минералами, найденное в системе."""

    system_name: str
    body_name: str
    body_subtype: str
    ring_name: str
    ring_class: str
    minerals: tuple[str, ...]
    distance_to_arrival: float | None = None
    distance_from_sol: float = 0.0
    distance_from_start: float = 0.0

    @property
    def has_target(self) -> bool:
        return any(name in TARGET_MINERALS for name in self.minerals)

    def mineral_text(self) -> str:
        if not self.minerals:
            return "состав не указан"
        return ", ".join(mineral_title(name) for name in self.minerals)

    def summary(self) -> str:
        return (
            f"{self.system_name} · {self.ring_name} "
            f"({self.ring_class}): {self.mineral_text()}"
        )


@dataclass(frozen=True, slots=True)
class SurfaceHit:
    """Тело с точками поверхностной добычи.

    ``minerals`` почти всегда пусто: каталог не знает, что в точках.  Поле
    остаётся, чтобы позже можно было дописать наблюдения командира.
    """

    system_name: str
    body_name: str
    body_subtype: str
    locations: int
    distance_to_arrival: float | None = None
    distance_from_sol: float = 0.0
    distance_from_start: float = 0.0
    minerals: tuple[str, ...] = ()

    def summary(self) -> str:
        found = (
            ", ".join(mineral_title(name) for name in self.minerals)
            if self.minerals
            else "состав неизвестен"
        )
        return f"{self.system_name} · {self.body_name}: {self.locations} точек ({found})"


@dataclass(slots=True)
class MiningReport:
    """Что нашлось в одном расчёте, плюс честные причины пустоты."""

    rings: list[RingHit] = field(default_factory=list)
    surface: list[SurfaceHit] = field(default_factory=list)
    systems_checked: int = 0
    systems_with_rings: int = 0
    notes: list[str] = field(default_factory=list)

    @property
    def empty(self) -> bool:
        return not self.rings and not self.surface


def _distance(a: tuple[float, float, float], b: tuple[float, float, float]) -> float:
    return math.dist(a, b)


def _class_matches(actual: str, wanted: str) -> bool:
    return normalise_ring_class(actual).casefold() == normalise_ring_class(wanted).casefold()


def ring_hits(
    bodies: list[Body],
    *,
    system_name: str,
    system_position: tuple[float, float, float] | None = None,
    start_position: tuple[float, float, float] | None = None,
    wanted_class: str = "",
    wanted_minerals: tuple[str, ...] = (),
    require_known: bool = False,
) -> list[RingHit]:
    """Кольца одного тела-системы, отфильтрованные как нужно.

    ``require_known`` отбрасывает кольца, для которых каталог не назвал ни
    одного минерала: пустой список означает «никто не публиковал состав», а
    это не то же самое, что «пустое кольцо», и смешивать их нельзя.
    """
    hits: list[RingHit] = []
    wanted = {name.casefold() for name in wanted_minerals}
    for body in bodies:
        by_ring: dict[tuple[str, str], list[str]] = {}
        for ring_name, cls, mineral, _count in body.ring_minerals:
            by_ring.setdefault((ring_name, cls), []).append(mineral)
        # A ring present in `rings` but without signals still deserves a row:
        # it is a real place to mine, the catalogue simply never said what for.
        for ring_name, cls in body.rings:
            by_ring.setdefault((ring_name, cls), [])
        for (ring_name, cls), minerals in sorted(by_ring.items()):
            if wanted_class and not _class_matches(cls, wanted_class):
                continue
            names = tuple(dict.fromkeys(minerals))
            if wanted and not (wanted & {name.casefold() for name in names}):
                continue
            if require_known and not names:
                continue
            hits.append(
                RingHit(
                    system_name=system_name,
                    body_name=body.name,
                    body_subtype=body.subtype,
                    ring_name=ring_name,
                    ring_class=normalise_ring_class(cls),
                    minerals=names,
                    distance_to_arrival=body.distance_to_arrival,
                    distance_from_sol=(
                        _distance(system_position, (0.0, 0.0, 0.0))
                        if system_position
                        else 0.0
                    ),
                    distance_from_start=(
                        _distance(system_position, start_position)
                        if system_position and start_position
                        else 0.0
                    ),
                )
            )
    return hits


def surface_hits(
    bodies: list[Body],
    *,
    system_name: str,
    system_position: tuple[float, float, float] | None = None,
    start_position: tuple[float, float, float] | None = None,
    minimum: int = 1,
) -> list[SurfaceHit]:
    """Тела системы с точками поверхностной добычи."""
    hits: list[SurfaceHit] = []
    for body in bodies:
        locations = body.mining_locations or 0
        if locations < max(1, minimum):
            continue
        hits.append(
            SurfaceHit(
                system_name=system_name,
                body_name=body.name,
                body_subtype=body.subtype,
                locations=locations,
                distance_to_arrival=body.distance_to_arrival,
                distance_from_sol=(
                    _distance(system_position, (0.0, 0.0, 0.0))
                    if system_position
                    else 0.0
                ),
                distance_from_start=(
                    _distance(system_position, start_position)
                    if system_position and start_position
                    else 0.0
                ),
            )
        )
    return hits


def scan_system(
    galaxy: Galaxy,
    system: SystemRef,
    *,
    start_position: tuple[float, float, float] | None = None,
    wanted_class: str = "",
    wanted_minerals: tuple[str, ...] = (),
    require_known: bool = False,
    include_surface: bool = True,
    minimum_surface: int = 1,
) -> tuple[list[RingHit], list[SurfaceHit]]:
    """Один прогон по системе: кольца и (по желанию) поверхностные точки."""
    positional = getattr(galaxy, "bodies_with_rings", None)
    rings: list[RingHit] = []
    surface: list[SurfaceHit] = []
    if callable(positional):
        bodies = positional(system.id64)
        rings = ring_hits(
            bodies,
            system_name=system.name,
            system_position=system.position,
            start_position=start_position,
            wanted_class=wanted_class,
            wanted_minerals=wanted_minerals,
            require_known=require_known,
        )
        if include_surface:
            surface = surface_hits(
                bodies,
                system_name=system.name,
                system_position=system.position,
                start_position=start_position,
                minimum=minimum_surface,
            )
    return rings, surface


def find_surface_near(
    galaxy: Galaxy,
    centre: SystemRef,
    radius_ly: float,
    *,
    limit_systems: int = 40,
    minimum: int = 1,
    cancel: object | None = None,
) -> MiningReport:
    """Тела с точками поверхностной добычи вокруг ``centre``.

    Каталог даёт только число точек: какой минерал в них, неизвестно никому до
    посадки.  Отчёт называет это прямо, вместо того чтобы подразумевать.
    """
    report = MiningReport()
    start = centre.position
    try:
        systems = galaxy.systems_within(start, radius_ly)
    except Exception as exc:  # noqa: BLE001 - reported, never swallowed
        report.notes.append(f"поиск систем не удался: {type(exc).__name__}: {exc}")
        return report

    report.systems_checked = len(systems)
    checked = 0
    positional = getattr(galaxy, "bodies_with_rings", None)
    if not callable(positional):
        report.notes.append(
            "источник не умеет читать тела по системе: нужен Spansh API"
        )
        return report

    for system in systems:
        if _is_cancelled(cancel):
            report.notes.append("поиск отменён")
            break
        if checked >= limit_systems:
            report.notes.append(
                f"проверено {checked} систем из {len(systems)}: "
                "достигнут предел просмотра"
            )
            break
        if _distance(system.position, start) > radius_ly:
            continue
        checked += 1
        bodies = positional(system.id64)
        hits = surface_hits(
            bodies,
            system_name=system.name,
            system_position=system.position,
            start_position=start,
            minimum=minimum,
        )
        if hits:
            report.surface.extend(hits)

    report.surface.sort(key=lambda hit: (hit.distance_from_start, hit.system_name))
    if not report.surface:
        report.notes.append(
            "тел с точками добычи не найдено; в каталоге может не быть данных "
            "по этому району"
        )
    return report


def _is_cancelled(cancel: object | None) -> bool:
    if cancel is None:
        return False
    marker = getattr(cancel, "is_set", None)
    if callable(marker):
        return bool(marker())
    return bool(cancel)


def find_rings_near(
    galaxy: Galaxy,
    centre: SystemRef,
    radius_ly: float,
    *,
    wanted_class: str = "",
    wanted_minerals: tuple[str, ...] = (),
    require_known: bool = False,
    limit_systems: int = 40,
) -> MiningReport:
    """Кольца в системах вокруг ``centre``, с честным отчётом о покрытии.

    The radius is a box in the search API, not a sphere, so every system comes
    back with exact coordinates and the true distance decides.  ``limit_systems``
    is a budget, not a promise: it is reported when it truncates the result.
    """
    report = MiningReport()
    start = centre.position
    try:
        systems = galaxy.systems_within(start, radius_ly)
    except Exception as exc:  # noqa: BLE001 - reported, never swallowed
        report.notes.append(f"поиск систем не удался: {type(exc).__name__}: {exc}")
        return report

    report.systems_checked = len(systems)
    checked = 0
    for system in systems:
        if checked >= limit_systems:
            report.notes.append(
                f"проверено {checked} систем из {len(systems)}: "
                "достигнут предел просмотра"
            )
            break
        distance = _distance(system.position, start)
        if distance > radius_ly:
            continue
        checked += 1
        rings, _surface = scan_system(
            galaxy,
            system,
            start_position=start,
            wanted_class=wanted_class,
            wanted_minerals=wanted_minerals,
            require_known=require_known,
            include_surface=False,
        )
        if rings:
            report.systems_with_rings += 1
            report.rings.extend(rings)

    report.rings.sort(
        key=lambda hit: (hit.distance_from_start, hit.system_name, hit.ring_name)
    )
    if not report.rings:
        report.notes.append(
            "колец с подходящим составом не найдено; "
            "в каталоге может не быть данных по этому району"
        )
    return report


__all__ = [
    "MINERAL_TITLES",
    "MiningReport",
    "RING_CLASSES",
    "RingHit",
    "SurfaceHit",
    "TARGET_MINERALS",
    "find_rings_near",
    "find_surface_near",
    "mineral_title",
    "ring_hits",
    "scan_system",
    "surface_hits",
]

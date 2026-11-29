"""Variant-C ship emblems: a hex badge, contour rings and a top-down wireframe.

Every ship gets its own hand-drawn silhouette.  These are original shapes, not
assets extracted from the game: the emblem is a small badge with a hexagonal
frame, two contour rings and a wireframe hull seen from above.  Coordinates are
normalised to ``[-1, 1]`` with the nose at ``y = -1`` and are scaled into the
badge at draw time, so one profile works at any size.
"""

from __future__ import annotations

import hashlib
import json
import math
import re
from collections.abc import Mapping
from dataclasses import dataclass, field
from pathlib import Path
from types import MappingProxyType
from typing import TypedDict

from .schema import (
    UnsupportedSchema,
    atomic_write_json,
    migrate,
    refusal,
    stamp,
)

Point = tuple[float, float]


class EmblemGeometry(TypedDict):
    badge: list[float]
    ring: list[float]
    inner: list[float]
    hull: list[float]
    details: list[list[float]]

HEX_ANGLES = tuple(math.radians(-90 + 60 * index) for index in range(6))


@dataclass(frozen=True)
class ShipProfile:
    key: str
    name: str
    role: str
    description: str
    hull: tuple[Point, ...]
    details: tuple[tuple[Point, ...], ...] = field(default_factory=tuple)


@dataclass(frozen=True)
class ShipContext:
    """What the ship window shows; built by the app from journal and route."""

    profile: ShipProfile
    custom_name: str = ""
    system: str = ""
    jump_range: float | None = None
    fuel: float | None = None
    fuel_capacity: float | None = None
    next_leg_ly: float | None = None
    source: str = ""
    note: str = ""


SIDEWINDER = ShipProfile(
    key="sidewinder",
    name="Sidewinder",
    role="стартовый разведчик",
    description=(
        "Маленький и дешёвый корабль, с которого начинают почти все. "
        "Прыгает недалеко и берёт мало топлива, зато садится где угодно."
    ),
    hull=(
        (0.0, -0.95),
        (0.45, -0.10),
        (0.75, 0.55),
        (0.25, 0.35),
        (0.15, 0.80),
        (-0.15, 0.80),
        (-0.25, 0.35),
        (-0.75, 0.55),
        (-0.45, -0.10),
    ),
    details=(
        ((0.0, -0.75), (0.0, 0.45)),
        ((-0.35, -0.05), (0.35, -0.05)),
    ),
)

COBRA_MK_III = ShipProfile(
    key="cobramkiii",
    name="Cobra Mk III",
    role="универсал",
    description=(
        "Классика дальних вылетов: быстрый, вместительный и достаточно "
        "дальнобойный, чтобы добраться до окраин пузыря."
    ),
    hull=(
        (0.0, -0.95),
        (0.50, -0.15),
        (0.95, 0.50),
        (0.55, 0.45),
        (0.40, 0.80),
        (0.12, 0.55),
        (-0.12, 0.55),
        (-0.40, 0.80),
        (-0.55, 0.45),
        (-0.95, 0.50),
        (-0.50, -0.15),
    ),
    details=(
        ((0.0, -0.70), (0.0, 0.50)),
        ((-0.55, 0.05), (0.55, 0.05)),
        ((-0.30, 0.62), (-0.18, 0.30)),
        ((0.30, 0.62), (0.18, 0.30)),
    ),
)

ASP_EXPLORER = ShipProfile(
    key="aspexplorer",
    name="Asp Explorer",
    role="исследователь",
    description=(
        "Рабочая лошадка исследователя: огромный обзор из кабины и честная "
        "дальность прыжка при скромной цене."
    ),
    hull=(
        (0.0, -1.00),
        (0.28, -0.35),
        (0.85, -0.10),
        (0.95, 0.35),
        (0.50, 0.30),
        (0.35, 0.75),
        (0.12, 0.45),
        (-0.12, 0.45),
        (-0.35, 0.75),
        (-0.50, 0.30),
        (-0.95, 0.35),
        (-0.85, -0.10),
        (-0.28, -0.35),
    ),
    details=(
        ((0.0, -0.82), (0.0, 0.55)),
        ((-0.62, 0.08), (-0.28, 0.22)),
        ((0.62, 0.08), (0.28, 0.22)),
        ((-0.15, -0.55), (0.15, -0.55)),
    ),
)

KRAIT_PHANTOM = ShipProfile(
    key="kraitphantom",
    name="Krait Phantom",
    role="дальний разведчик",
    description=(
        "Угловатый и тихий: много внутренних слотов под сканеры и "
        "достаточная дальность, чтобы не возвращаться в пузырь."
    ),
    hull=(
        (0.0, -0.90),
        (0.22, -0.25),
        (0.95, 0.15),
        (0.55, 0.30),
        (0.40, 0.85),
        (0.10, 0.50),
        (-0.10, 0.50),
        (-0.40, 0.85),
        (-0.55, 0.30),
        (-0.95, 0.15),
        (-0.22, -0.25),
    ),
    details=(
        ((0.0, -0.65), (0.0, 0.45)),
        ((-0.70, 0.15), (-0.30, 0.28)),
        ((0.70, 0.15), (0.30, 0.28)),
        ((-0.18, 0.55), (0.18, 0.55)),
    ),
)

MANDALAY = ShipProfile(
    key="mandalay",
    name="Mandalay",
    role="экспедиционный",
    description=(
        "Новый дальний исследователь: узкий силуэт, хорошая дальность и "
        "посадка на неровный рельеф."
    ),
    hull=(
        (0.0, -1.00),
        (0.18, -0.30),
        (0.80, 0.50),
        (0.50, 0.42),
        (0.30, 0.80),
        (0.08, 0.50),
        (-0.08, 0.50),
        (-0.30, 0.80),
        (-0.50, 0.42),
        (-0.80, 0.50),
        (-0.18, -0.30),
    ),
    details=(
        ((0.0, -0.80), (0.0, 0.45)),
        ((-0.55, 0.42), (-0.22, 0.20)),
        ((0.55, 0.42), (0.22, 0.20)),
    ),
)

ANACONDA = ShipProfile(
    key="anaconda",
    name="Anaconda",
    role="тяжёлый исследователь",
    description=(
        "Большой корпус с рекордной дальностью для своего класса. Медленнее "
        "и дороже, зато увозит весь набор оборудования."
    ),
    hull=(
        (0.0, -1.00),
        (0.35, -0.50),
        (0.55, -0.10),
        (0.70, 0.10),
        (0.65, 0.45),
        (0.45, 0.70),
        (0.30, 0.95),
        (-0.30, 0.95),
        (-0.45, 0.70),
        (-0.65, 0.45),
        (-0.70, 0.10),
        (-0.55, -0.10),
        (-0.35, -0.50),
    ),
    details=(
        ((0.0, -0.80), (0.0, 0.60)),
        ((-0.45, 0.02), (0.45, 0.02)),
        ((-0.35, 0.55), (0.35, 0.55)),
    ),
)

UNKNOWN = ShipProfile(
    key="unknown",
    name="Неизвестный корабль",
    role="профиль не выбран",
    description=(
        "Журнал не найден или корабль не опознан. Выберите корабль вручную, "
        "чтобы увидеть его эмблему и описание."
    ),
    hull=(
        (0.0, -0.85),
        (0.60, 0.20),
        (0.30, 0.75),
        (0.0, 0.55),
        (-0.30, 0.75),
        (-0.60, 0.20),
    ),
    details=(
        ((0.0, -0.60), (0.0, 0.40)),
        ((-0.35, 0.30), (0.35, 0.30)),
    ),
)

def _hull_shape(
    *,
    nose: float,
    shoulder: float,
    waist: float,
    wing: float,
    tail: float,
    notch: float,
    half: float,
) -> tuple[Point, ...]:
    """A symmetric top-down polygon for the ships added after the first six.

    The six original profiles keep their hand-drawn hulls. The rest of the
    roster is generated from seven numbers, so every ship still has its own
    silhouette without copying game assets or repeating a shape.
    """
    return (
        (0.0, nose),
        (half * 0.35, shoulder),
        (half, waist),
        (half * 0.62, wing),
        (half * 0.38, tail),
        (notch, tail - 0.18),
        (-notch, tail - 0.18),
        (-half * 0.38, tail),
        (-half * 0.62, wing),
        (-half, waist),
        (-half * 0.35, shoulder),
    )


def _extra_profile(
    key: str,
    name: str,
    role: str,
    description: str,
    shape: tuple[float, float, float, float, float, float, float],
) -> ShipProfile:
    nose, shoulder, waist, wing, tail, notch, half = shape
    hull = _hull_shape(
        nose=nose,
        shoulder=shoulder,
        waist=waist,
        wing=wing,
        tail=tail,
        notch=notch,
        half=half,
    )
    return ShipProfile(
        key=key,
        name=name,
        role=role,
        description=description,
        hull=hull,
        details=(
            ((0.0, nose + 0.30), (0.0, tail - 0.35)),
            ((-half * 0.45, waist + 0.12), (half * 0.45, waist + 0.12)),
        ),
    )


_Shape = tuple[float, float, float, float, float, float, float]
_ExtraRow = tuple[str, str, str, str, _Shape]

_EXTRA_SHIP_ROWS: tuple[_ExtraRow, ...] = (
    # -- малые --------------------------------------------------------- #
    (
        "eagle",
        "Eagle",
        "малый истребитель",
        "Юркий и дешёвый истребитель: скорость и разворот важнее брони.",
        (-0.95, -0.15, 0.50, 0.70, 1.00, 0.08, 0.45),
    ),
    (
        "imperialeagle",
        "Imperial Eagle",
        "имперский перехватчик",
        "Быстрый имперский перехватчик: хорош в бою, но тесен для дальних рейсов.",
        (-1.00, -0.25, 0.40, 0.65, 0.95, 0.09, 0.42),
    ),
    (
        "hauler",
        "Hauler",
        "малый грузовик",
        "Самый доступный грузовик: скромный трюм, зато честная цена.",
        (-0.85, -0.05, 0.55, 0.80, 1.05, 0.10, 0.52),
    ),
    (
        "adder",
        "Adder",
        "малый универсал",
        "Небольшой универсал с грузовым отсеком для первых торговых рейсов.",
        (-0.80, 0.00, 0.45, 0.75, 0.95, 0.11, 0.48),
    ),
    (
        "vipermkiii",
        "Viper Mk III",
        "малый истребитель",
        "Классический боевой корабль малого класса: манёвренный и недорогой.",
        (-1.00, -0.40, 0.35, 0.85, 0.90, 0.12, 0.50),
    ),
    (
        "vipermkiv",
        "Viper Mk IV",
        "малый истребитель",
        "Более тяжёлая «Гадюка»: больше слотов и брони ценой части скорости.",
        (-0.95, -0.45, 0.40, 0.80, 0.95, 0.13, 0.55),
    ),
    (
        "cobramkiv",
        "Cobra Mk IV",
        "малый универсал",
        "Расширенная «Кобра» с дополнительными слотами для торговли и рейсов.",
        (-0.90, -0.10, 0.50, 0.85, 1.00, 0.14, 0.60),
    ),
    (
        "diamondbackscout",
        "Diamondback Scout",
        "малый разведчик",
        "Лёгкий разведчик с отличным обзором и скромным трюмом.",
        (-1.00, -0.30, 0.30, 0.60, 0.85, 0.15, 0.40),
    ),
    (
        "diamondbackexplorer",
        "Diamondback Explorer",
        "дальний разведчик",
        "Дальний разведчик с большим прыжком; популярен у исследователей.",
        (-1.05, -0.20, 0.45, 0.70, 0.95, 0.16, 0.45),
    ),
    (
        "dolphin",
        "Dolphin",
        "малый лайнер",
        "Тихий пассажирский лайнер: комфорт и неожиданная дальность.",
        (-0.90, -0.15, 0.55, 0.75, 0.90, 0.17, 0.42),
    ),
    (
        "vulture",
        "Vulture",
        "тяжёлый истребитель",
        "Два больших орудия на компактном корпусе: медленный, но опасный.",
        (-1.00, -0.35, 0.45, 0.90, 0.85, 0.18, 0.55),
    ),
    (
        "imperialcourier",
        "Imperial Courier",
        "имперский курьер",
        "Имперский курьер: скорость, стиль и щиты, но мало места под груз.",
        (-1.00, -0.20, 0.35, 0.70, 0.90, 0.19, 0.38),
    ),
    (
        "cobramkv",
        "Cobra Mk V",
        "малый универсал",
        "Новейшая «Кобра»: больше слотов и дальности при компактном корпусе.",
        (-0.95, -0.20, 0.50, 0.90, 1.00, 0.20, 0.58),
    ),
    (
        "corsair",
        "Corsair",
        "средний универсал",
        "Имперский средний универсал: быстрый, вместительный, дальнобойный.",
        (-0.90, -0.10, 0.60, 0.95, 1.05, 0.21, 0.62),
    ),
    (
        "pantherclippermkii",
        "Panther Clipper Mk II",
        "сверхтяжёлый грузовик",
        "Огромный грузовик нового поколения: рекордный трюм и дальность.",
        (-1.00, -0.05, 0.65, 1.00, 1.10, 0.22, 0.70),
    ),
    # -- средние ------------------------------------------------------- #
    (
        "aspscout",
        "Asp Scout",
        "средний разведчик",
        "Облегчённый «Асп»: дешевле исследователя, но уступает в дальности.",
        (-1.00, -0.25, 0.40, 0.65, 0.90, 0.23, 0.45),
    ),
    (
        "kraitmkii",
        "Krait Mk II",
        "средний универсал",
        "Многоцелевой «Крайт» с ангаром истребителя: бой и дальние вылеты.",
        (-1.00, -0.30, 0.50, 0.95, 0.90, 0.24, 0.58),
    ),
    (
        "python",
        "Python",
        "средний универсал",
        "Эталон среднего универсала: много слотов и посадка на средние площадки.",
        (-1.00, -0.15, 0.55, 0.90, 1.00, 0.25, 0.60),
    ),
    (
        "pythonmkii",
        "Python Mk II",
        "средний истребитель",
        "Более быстрый «Питон» с упором на бой: груз принесён в жертву.",
        (-1.05, -0.30, 0.45, 0.95, 0.95, 0.26, 0.62),
    ),
    (
        "ferdelance",
        "Fer-de-Lance",
        "средний истребитель",
        "Дорогой охотник с мощным вооружением и слабым трюмом.",
        (-1.05, -0.40, 0.40, 1.00, 0.90, 0.27, 0.65),
    ),
    (
        "mamba",
        "Mamba",
        "средний истребитель",
        "Самый быстрый средний корабль: скорость и огонь, но тесные отсеки.",
        (-1.05, -0.35, 0.45, 1.00, 0.95, 0.28, 0.62),
    ),
    (
        "alliancechieftain",
        "Alliance Chieftain",
        "средний боевой",
        "Боевой корабль Альянса: прочный корпус, манёвренность и обзор.",
        (-1.00, -0.35, 0.50, 0.85, 0.95, 0.29, 0.55),
    ),
    (
        "alliancechallenger",
        "Alliance Challenger",
        "средний боевой",
        "Усиленный «Вождь» с дополнительным вооружением, но тяжелее.",
        (-1.00, -0.40, 0.55, 0.90, 1.00, 0.30, 0.60),
    ),
    (
        "alliancecrusader",
        "Alliance Crusader",
        "средний боевой",
        "Тяжёлый вариант линейки Альянса с ангаром истребителя.",
        (-0.95, -0.35, 0.60, 0.95, 1.00, 0.31, 0.62),
    ),
    (
        "federaldropship",
        "Federal Dropship",
        "средний десантный",
        "Федеральный десантный корабль: броня и груз в ущерб прыжку.",
        (-0.95, -0.20, 0.65, 0.90, 1.05, 0.32, 0.68),
    ),
    (
        "federalassaultship",
        "Federal Assault Ship",
        "средний штурмовик",
        "Скоростной федеральный штурмовик: манёвренность и огневая мощь.",
        (-1.00, -0.40, 0.45, 0.95, 0.90, 0.33, 0.58),
    ),
    (
        "federalgunship",
        "Federal Gunship",
        "средний боевой",
        "Тяжёлая федеральная платформа: максимум оружия, минимум скорости.",
        (-1.05, -0.30, 0.60, 1.00, 1.00, 0.34, 0.65),
    ),
    (
        "type6",
        "Type-6 Transporter",
        "средний грузовик",
        "Недорогой средний грузовик: честный трюм и средние площадки.",
        (-0.95, -0.05, 0.60, 0.85, 1.10, 0.35, 0.62),
    ),
    (
        "keelback",
        "Keelback",
        "средний грузовик",
        "Грузовик с ангаром истребителя: редкое сочетание торговли и защиты.",
        (-0.95, -0.10, 0.55, 0.90, 1.05, 0.36, 0.60),
    ),
    (
        "type8",
        "Type-8 Transporter",
        "средний грузовик",
        "Современный средний грузовик с большим трюмом и дальностью.",
        (-1.00, 0.00, 0.65, 0.95, 1.15, 0.37, 0.68),
    ),
    (
        "type11",
        "Type-11 Prospector",
        "средний шахтёр",
        "Специализированный шахтёрский корабль под оборудование добычи.",
        (-1.00, -0.05, 0.70, 1.00, 1.10, 0.38, 0.70),
    ),
    # -- большие ------------------------------------------------------- #
    (
        "imperialclipper",
        "Imperial Clipper",
        "большой клипер",
        "Изящный имперский клипер: скорость и груз, но только крупные площадки.",
        (-1.05, -0.15, 0.55, 1.00, 1.00, 0.39, 0.60),
    ),
    (
        "orca",
        "Orca",
        "большой лайнер",
        "Пассажирский лайнер с хорошим прыжком для требовательных клиентов.",
        (-1.00, -0.10, 0.60, 0.95, 1.05, 0.40, 0.55),
    ),
    (
        "beluga",
        "Beluga Liner",
        "большой лайнер",
        "Самый большой пассажирский лайнер: много кают, но тяжёлый ход.",
        (-1.05, 0.00, 0.65, 1.05, 1.15, 0.41, 0.62),
    ),
    (
        "federalcorvette",
        "Federal Corvette",
        "большой боевой",
        "Флагман Федерации: тяжёлая броня и орудия, слабая дальность.",
        (-1.05, -0.25, 0.60, 1.00, 1.00, 0.42, 0.70),
    ),
    (
        "imperialcutter",
        "Imperial Cutter",
        "большой флагман",
        "Имперский флагман: огромный трюм и щиты, но инерция и цена.",
        (-1.05, -0.10, 0.65, 1.05, 1.10, 0.43, 0.72),
    ),
    (
        "type7",
        "Type-7 Transporter",
        "большой грузовик",
        "Крупный грузовик с хорошим трюмом; требует больших станций.",
        (-0.95, -0.10, 0.70, 0.95, 1.20, 0.44, 0.66),
    ),
    (
        "type9",
        "Type-9 Heavy",
        "тяжёлый грузовик",
        "Рабочая лошадка торговли: рекордный трюм при скромной скорости.",
        (-1.00, 0.00, 0.75, 1.00, 1.20, 0.45, 0.74),
    ),
    (
        "type10",
        "Type-10 Defender",
        "тяжёлый защитник",
        "Бронированный «Тип-10»: турели, щиты и защита от таргоидов.",
        (-1.05, -0.05, 0.80, 1.05, 1.25, 0.46, 0.78),
    ),
)

EXTRA_SHIPS: tuple[ShipProfile, ...] = tuple(
    _extra_profile(*row) for row in _EXTRA_SHIP_ROWS
)

#: The built-in catalogue.  It is immutable on purpose: hulls discovered in the
#: journal belong to the :class:`ShipStore` that found them, never to module
#: state, so one profile cannot leak into another store or a later test.
SHIPS: tuple[ShipProfile, ...] = (
    SIDEWINDER,
    COBRA_MK_III,
    ASP_EXPLORER,
    KRAIT_PHANTOM,
    MANDALAY,
    ANACONDA,
    *EXTRA_SHIPS,
)
_BY_KEY: dict[str, ShipProfile] = {ship.key: ship for ship in SHIPS}
#: Read-only view of the built-in roster, kept for the callers that import it.
SHIP_PROFILES: Mapping[str, ShipProfile] = MappingProxyType(_BY_KEY)
DEFAULT_SHIP = UNKNOWN


def _normalise(identifier: str) -> str:
    return "".join(ch for ch in identifier.casefold() if ch.isalnum())


# Journal ``Ship`` values, plus the short names people type by hand.  The
# aliases come first and win over names generated from the catalogue below.
_JOURNAL_ALIASES = {
    "sidewinder": "sidewinder",
    "eagle": "eagle",
    "empireeagle": "imperialeagle",
    "imperialeagle": "imperialeagle",
    "hauler": "hauler",
    "adder": "adder",
    "viper": "vipermkiii",
    "vipermkiii": "vipermkiii",
    "viper3": "vipermkiii",
    "vipermkiv": "vipermkiv",
    "viper4": "vipermkiv",
    "cobra": "cobramkiii",
    "cobramk3": "cobramkiii",
    "cobramkiii": "cobramkiii",
    "cobramk4": "cobramkiv",
    "cobramkiv": "cobramkiv",
    "cobramkv": "cobramkv",
    "diamondback": "diamondbackscout",
    "diamondbackscout": "diamondbackscout",
    "diamondbackxl": "diamondbackexplorer",
    "diamondbackexplorer": "diamondbackexplorer",
    "dolphin": "dolphin",
    "vulture": "vulture",
    "empirecourier": "imperialcourier",
    "imperialcourier": "imperialcourier",
    "mandalay": "mandalay",
    "corsair": "corsair",
    "pantherclipper": "pantherclippermkii",
    "pantherclippermkii": "pantherclippermkii",
    "asp": "aspexplorer",
    "aspexplorer": "aspexplorer",
    "aspscout": "aspscout",
    "krait": "kraitphantom",
    "kraitphantom": "kraitphantom",
    "kraitmkii": "kraitmkii",
    "kraitmk2": "kraitmkii",
    "python": "python",
    "pythonmkii": "pythonmkii",
    "python2": "pythonmkii",
    "pythonnx": "pythonmkii",
    "ferdelance": "ferdelance",
    "mamba": "mamba",
    "typex": "alliancechieftain",
    "alliancechieftain": "alliancechieftain",
    "typex2": "alliancechallenger",
    "alliancechallenger": "alliancechallenger",
    "typex3": "alliancecrusader",
    "alliancecrusader": "alliancecrusader",
    "federationdropship": "federaldropship",
    "feddropship": "federaldropship",
    "federaldropship": "federaldropship",
    "federationassaultship": "federalassaultship",
    "fedassaultship": "federalassaultship",
    "federalassaultship": "federalassaultship",
    "federationgunship": "federalgunship",
    "fedgunship": "federalgunship",
    "federalgunship": "federalgunship",
    "type6": "type6",
    "type6transporter": "type6",
    "keelback": "keelback",
    "type8": "type8",
    "type8transporter": "type8",
    "type11": "type11",
    "type11prospector": "type11",
    "empiretrader": "imperialclipper",
    "imperialclipper": "imperialclipper",
    "clipper": "imperialclipper",
    "orca": "orca",
    "beluga": "beluga",
    "belugaliner": "beluga",
    "anaconda": "anaconda",
    "federationcorvette": "federalcorvette",
    "fedcorvette": "federalcorvette",
    "federalcorvette": "federalcorvette",
    "corvette": "federalcorvette",
    "cutter": "imperialcutter",
    "imperialcutter": "imperialcutter",
    "type7": "type7",
    "type7transporter": "type7",
    "type9": "type9",
    "type9heavy": "type9",
    "type9military": "type10",
    "type10": "type10",
    "type10defender": "type10",
}

_BUILTIN_ALIASES: Mapping[str, str] = MappingProxyType(
    {
        **{_normalise(ship.name): ship.key for ship in SHIPS},
        **{ship.key: ship.key for ship in SHIPS},
        **_JOURNAL_ALIASES,
    }
)


def guess_ship_key(identifier: str | None) -> str:
    """Map a journal ``Ship`` value such as ``CobraMkIII`` to a profile key."""
    if not identifier:
        return DEFAULT_SHIP.key
    return _BUILTIN_ALIASES.get(_normalise(identifier), DEFAULT_SHIP.key)


def ship_profile(identifier: str | None) -> ShipProfile:
    return SHIP_PROFILES.get(guess_ship_key(identifier), DEFAULT_SHIP)


# --------------------------------------------------------------------------- #
# Ships discovered in the journal
# --------------------------------------------------------------------------- #

_DISPLAY_SPLIT_LOWER = re.compile(r"(?<=[a-z0-9])(?=[A-Z])")
_DISPLAY_SPLIT_ACRONYM = re.compile(r"(?<=[A-Z])(?=[A-Z][a-z])")


def _display_name(identifier: str) -> str:
    """Turn a journal id such as ``PantherClipperMkII`` into a readable name."""
    text = identifier.strip().replace("_", " ")
    text = _DISPLAY_SPLIT_LOWER.sub(" ", text)
    text = _DISPLAY_SPLIT_ACRONYM.sub(" ", text)
    text = re.sub(r"\s+", " ", text).strip()
    return text or "Неизвестный корабль"


def _generated_shape(seed: str) -> _Shape:
    """A stable silhouette seed: the same journal id always looks the same."""
    digest = hashlib.sha256(seed.encode("utf-8")).digest()

    def unit(index: int) -> float:
        return digest[index] / 255.0

    nose = -0.90 - 0.20 * unit(0)
    shoulder = -0.50 + 0.40 * unit(1)
    waist = 0.25 + 0.30 * unit(2)
    wing = waist + 0.12 + 0.25 * unit(3)
    tail = wing + 0.10 + 0.22 * unit(4)
    half = 0.38 + 0.40 * unit(5)
    notch = 0.06 + min(0.32, half * 0.45) * unit(6)
    return (
        round(nose, 3),
        round(shoulder, 3),
        round(waist, 3),
        round(wing, 3),
        round(tail, 3),
        round(notch, 3),
        round(half, 3),
    )


class ShipRegistry:
    """The built-in roster plus the hulls one store discovered in a journal.

    The module-level names above stay the immutable built-in catalogue; each
    registry starts as a copy of it and grows on its own.  The store owns the
    registry, so journal data can no longer leak between stores or tests.
    """

    def __init__(self) -> None:
        self._ships: list[ShipProfile] = list(SHIPS)
        self._profiles: dict[str, ShipProfile] = dict(_BY_KEY)
        self._aliases: dict[str, str] = dict(_BUILTIN_ALIASES)

    @property
    def ships(self) -> tuple[ShipProfile, ...]:
        return tuple(self._ships)

    @property
    def profiles(self) -> Mapping[str, ShipProfile]:
        return MappingProxyType(self._profiles)

    def key_for(self, identifier: str | None) -> str:
        if not identifier:
            return DEFAULT_SHIP.key
        return self._aliases.get(_normalise(identifier), DEFAULT_SHIP.key)

    def profile_for(self, identifier: str | None) -> ShipProfile:
        return self._profiles.get(self.key_for(identifier), DEFAULT_SHIP)

    def register(
        self, identifier: str, *, name: str | None = None
    ) -> ShipProfile | None:
        """Add a ship that is not in this registry yet and return its profile.

        Called when the journal reports a hull we do not know.  The shape is
        derived from the identifier, so the same ship keeps the same emblem
        after a restart and no two registered ships share a hull.
        """
        clean = (identifier or "").strip()
        if not clean:
            return None

        normalised = _normalise(clean)
        known = self._aliases.get(normalised)
        if known is not None:
            return self._profiles.get(known, DEFAULT_SHIP)

        base = normalised or "ship"
        key = base
        suffix = 2
        while key in self._profiles:
            key = f"{base}{suffix}"
            suffix += 1

        display = (name or "").strip() or _display_name(clean)
        while any(ship.name == display for ship in self._ships):
            display = f"{display} (журнал)"

        profile: ShipProfile | None = None
        for attempt in range(128):
            shape = _generated_shape(f"{key}#{attempt}")
            candidate = _extra_profile(
                key,
                display,
                "корабль из журнала",
                (
                    f"«{display}» встретился в журнале и добавлен в список "
                    f"автоматически (идентификатор {clean}). Силуэт построен по "
                    "этому идентификатору."
                ),
                shape,
            )
            if all(candidate.hull != ship.hull for ship in self._ships):
                profile = candidate
                break

        if profile is None:
            profile = candidate

        self._ships.append(profile)
        self._profiles[key] = profile
        self._aliases[normalised] = key
        return profile


class ShipStore:
    """Remembers journal-discovered ships between launches.

    The module-level catalogue is the immutable built-in roster; this store
    owns the extra hulls in :attr:`registry`, so they survive a restart without
    leaking into module state.  A broken file never stops the app: it is
    reported through :attr:`warnings` and ignored.
    """

    def __init__(self, path: Path) -> None:
        self.path = path
        self.warnings: list[str] = []
        self._entries: dict[str, str] = {}
        #: The extra hulls belong to this store, not to the module.
        self.registry = ShipRegistry()

    def load(self) -> int:
        try:
            with self.path.open("r", encoding="utf-8-sig") as handle:
                payload = json.load(handle)
        except FileNotFoundError:
            return 0
        except (OSError, ValueError) as exc:
            self.warnings.append(
                f"список кораблей не прочитан ({type(exc).__name__}), "
                "взяты только встроенные"
            )
            return 0

        if isinstance(payload, dict):
            try:
                payload = migrate(payload)
            except UnsupportedSchema as exc:
                # A file written by a newer build must not be guessed at.
                self.warnings.append(refusal("файл ships.json", exc))
                return 0

        ships = payload.get("ships") if isinstance(payload, dict) else None
        if not isinstance(ships, list):
            self.warnings.append(
                "файл ships.json повреждён: нет списка кораблей, "
                "взяты только встроенные"
            )
            return 0

        before = len(self.registry.ships)
        for item in ships:
            if not isinstance(item, dict):
                continue
            identifier = item.get("identifier")
            if not isinstance(identifier, str) or not identifier.strip():
                continue
            raw_name = item.get("name")
            display = raw_name if isinstance(raw_name, str) and raw_name.strip() else None
            profile = self.registry.register(identifier, name=display)
            if profile is not None:
                self._entries[_normalise(identifier)] = profile.name
        return len(self.registry.ships) - before

    def remember(
        self, identifier: str, *, name: str | None = None
    ) -> tuple[ShipProfile, bool] | None:
        """Register ``identifier`` and persist it if it was not known before."""
        before = len(self.registry.ships)
        profile = self.registry.register(identifier, name=name)
        if profile is None:
            return None
        created = len(self.registry.ships) != before
        if not created:
            return profile, False

        self._entries[_normalise(identifier)] = profile.name
        try:
            self._write()
        except OSError as exc:
            self.warnings.append(
                f"новый корабль «{profile.name}» не сохранён "
                f"({type(exc).__name__}); в этом запуске он останется в списке"
            )
        return profile, True

    def _write(self) -> None:
        atomic_write_json(
            self.path,
            stamp(
                {
                    "ships": [
                        {"identifier": identifier, "name": display}
                        for identifier, display in sorted(self._entries.items())
                    ]
                }
            ),
        )


def _hex_points(size: float, radius: float) -> list[float]:
    centre = size / 2.0
    points: list[float] = []
    for angle in HEX_ANGLES:
        points.extend(
            (
                centre + math.cos(angle) * radius,
                centre + math.sin(angle) * radius,
            )
        )
    return points


def _scale(profile: ShipProfile, size: float) -> tuple[list[float], list[list[float]]]:
    extent = max(
        max(abs(x), abs(y))
        for x, y in (*profile.hull, *(point for line in profile.details for point in line))
    )
    scale = (size * 0.27) / extent if extent else 1.0
    centre = size / 2.0

    def mapped(points: tuple[Point, ...]) -> list[float]:
        flat: list[float] = []
        for x, y in points:
            flat.extend((centre + x * scale, centre + y * scale))
        return flat

    return mapped(profile.hull), [mapped(line) for line in profile.details]


def emblem_geometry(
    profile: ShipProfile, size: int
) -> EmblemGeometry:
    """Pure geometry, so the badge can be checked without a display."""
    dimension = float(max(24, size))
    hull, details = _scale(profile, dimension)
    return {
        "badge": _hex_points(dimension, dimension * 0.47),
        "ring": _hex_points(dimension, dimension * 0.38),
        "inner": _hex_points(dimension, dimension * 0.32),
        "hull": hull,
        "details": details,
    }


def fuel_text(
    fuel: float | None,
    capacity: float | None,
    *,
    on_foot: bool = False,
    vehicle: str = "",
) -> str:
    """The fuel tile.

    A commander on foot or in an SRV has no ship fuel reading at all: the
    journal's ``FuelLevel`` then belongs to the suit or the buggy, and carrying
    it here turned a full 128-ton tank into "1.0 / 128.0".  Saying where they are
    is more useful than a number that means something else.
    """
    if on_foot:
        return "На ногах" if vehicle != "srv" else "В SRV"
    if fuel is None:
        return "—"
    if capacity:
        return f"{fuel:.1f} / {capacity:.1f} т"
    return f"{fuel:.1f} т"


def jump_text(value: float | None) -> str:
    return "—" if value is None else f"{value:.1f} св. лет"


def distance_text(value: float | None) -> str:
    return "—" if value is None else f"{value:.1f} св. лет"


__all__ = [
    "DEFAULT_SHIP",
    "SHIPS",
    "SHIP_PROFILES",
    "ShipContext",
    "ShipProfile",
    "ShipRegistry",
    "ShipStore",
    "distance_text",
    "emblem_geometry",
    "fuel_text",
    "guess_ship_key",
    "jump_text",
    "ship_profile",
]

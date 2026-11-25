"""The bubble guard: refuse a start system too close to Sol.

Inside roughly 3000 ly almost every planet has already been visited, so the
first-footfall bonus the tour promises is not available there.  The rule lives
in the domain, not in a shell, because both the Qt route page and the self-test
must state the same refusal.
"""

from __future__ import annotations

from .galaxy import SystemRef

#: Inside this radius a first footfall is almost never available.
MIN_TARGET_DISTANCE_FROM_SOL = 3000.0


def bubble_warning(system: SystemRef) -> str:
    """The refusal text for a start inside the bubble, else ``""``."""
    if system.distance_from_sol > MIN_TARGET_DISTANCE_FROM_SOL:
        return ""
    return (
        f"«{system.name}» в {system.distance_from_sol:.0f} св. лет от Солнца.\n\n"
        f"Маршрут не построен: внутри {MIN_TARGET_DISTANCE_FROM_SOL:.0f} св. лет "
        "почти все планеты уже кем-то посещены, и первый шаг там не "
        "подтверждён.  Сомнительные системы отбрасываются сразу, даже "
        "прибыльные: лучше короткий маршрут со стопроцентной ставкой, чем "
        "облёт, где часть планет окажется уже посещённой.\n\n"
        f"Перебазируйтесь за {MIN_TARGET_DISTANCE_FROM_SOL:.0f} св. лет от "
        "Солнца и повторите расчёт."
    )


__all__ = ["MIN_TARGET_DISTANCE_FROM_SOL", "bubble_warning"]

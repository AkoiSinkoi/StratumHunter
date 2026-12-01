"""The four workspace modes and the route options they share.

This module is deliberately free of Tk, HTTP and application imports: the
registry only says what a mode needs, not how a page looks.  ``app.py`` maps a
:class:`ModeSpec.page` to a tab class, exactly as ADR-0002 requires.

A mode is selected by ``Settings.mode``.  Unknown values never raise: they
resolve to ``stratum`` plus a message the settings loader can show as a
warning, because a broken ``settings.json`` must not stop the app.
"""

from __future__ import annotations

import math
from collections.abc import Iterator
from dataclasses import dataclass, replace
from typing import Literal, cast

ModeKey = Literal["stratum", "neutron", "terraform", "colonization"]
#: What the plotter optimises.
#:
#: ``min_jumps`` is the shortest route in jump count, which is what a neutron
#: chain is for.  ``economical`` trades jumps for fuel: it prefers a slightly
#: longer path that reaches more scoopable stars, which is the honest answer for
#: a ship close to its limit or a commander who would rather not strand.
Objective = Literal["min_jumps", "economical"]


@dataclass(frozen=True, slots=True)
class RouteOptions:
    """What a mode passes to the route builder.

    ``efficiency`` belongs to ``economical``: 100 asks for the least fuel, 0 for
    the closest to the jump-count optimum.  It is rejected for ``min_jumps``,
    where it would silently do nothing.

    ``use_injections`` was refused in stage 1 because the screen did not offer
    it; the setting exists now, so refusing it here would make the setting lie.
    """

    use_neutron: bool = True
    objective: Objective = "min_jumps"
    range_ly: float = 20.0
    efficiency: int | None = None
    use_injections: bool = False

    def __post_init__(self) -> None:
        if not isinstance(self.use_neutron, bool):
            raise ValueError("use_neutron: ожидалось логическое значение")
        if self.objective not in ("min_jumps", "economical"):
            raise ValueError(
                "objective: поддерживается «min_jumps» или «economical», "
                f"а не {self.objective!r}"
            )
        if isinstance(self.range_ly, bool) or not isinstance(
            self.range_ly, (int, float)
        ):
            raise ValueError("range_ly: ожидалось конечное число больше нуля")
        range_ly = float(self.range_ly)
        if not math.isfinite(range_ly) or range_ly <= 0:
            raise ValueError("range_ly: ожидалось конечное число больше нуля")
        if self.efficiency is not None and (
            isinstance(self.efficiency, bool)
            or not isinstance(self.efficiency, int)
            or not 0 <= self.efficiency <= 100
        ):
            raise ValueError("efficiency: ожидалось целое число от 0 до 100")
        if self.efficiency is not None and self.objective != "economical":
            # Passing a percentage to a mode that does not read it would look
            # like it took effect; refusing says plainly that it would not.
            raise ValueError(
                "efficiency: имеет смысл только для objective=«economical»"
            )
        if not isinstance(self.use_injections, bool):
            raise ValueError("use_injections: ожидалось логическое значение")
        object.__setattr__(self, "range_ly", range_ly)


@dataclass(frozen=True, slots=True)
class ModeSpec:
    key: ModeKey
    title: str
    page: str
    needs_destination: bool
    needs_ship: bool
    uses_route_options: bool
    settings_section: str
    #: Filled only by :func:`mode_spec` when the stored key was unknown.
    problem: str = ""

    def __iter__(self) -> Iterator[ModeSpec | str]:
        """Allow ``spec, problem = mode_spec(value)`` as well as ``.page``."""
        yield self
        yield self.problem


MODE_SPECS: dict[ModeKey, ModeSpec] = {
    "stratum": ModeSpec(
        key="stratum",
        title="Stratum",
        page="route",
        needs_destination=False,
        needs_ship=True,
        uses_route_options=False,
        settings_section="stratum",
    ),
    "neutron": ModeSpec(
        key="neutron",
        title="Нейтронный маршрут",
        page="neutron",
        needs_destination=True,
        needs_ship=True,
        uses_route_options=True,
        settings_section="neutron",
    ),
    "terraform": ModeSpec(
        key="terraform",
        title="Терраформируемые",
        page="terraform",
        needs_destination=False,
        needs_ship=False,
        uses_route_options=False,
        settings_section="terraform",
    ),
    "colonization": ModeSpec(
        key="colonization",
        title="Колонизация",
        page="colonization",
        needs_destination=False,
        needs_ship=False,
        uses_route_options=False,
        settings_section="colonization",
    ),
}


def mode_spec(value: object) -> ModeSpec:
    """Resolve an untrusted stored value to a mode.

    A known key returns its registry entry.  Anything else returns ``stratum``
    with :attr:`ModeSpec.problem` set; callers turn that into a warning.
    """
    if isinstance(value, str):
        known = MODE_SPECS.get(cast(ModeKey, value))
        if known is not None:
            return known
    return replace(
        MODE_SPECS["stratum"],
        problem=f"«mode»: неизвестный режим {value!r}, взят «stratum»",
    )


__all__ = [
    "MODE_SPECS",
    "ModeKey",
    "ModeSpec",
    "Objective",
    "RouteOptions",
    "mode_spec",
]

"""A deterministic galaxy for the self-test and the Qt demo adapter.

Seven systems on a straight line, two candidate bodies each.  It is deliberately
Tk-free so the Qt package can build its offline template without importing a
GUI toolkit that is no longer part of the product.
"""

from __future__ import annotations

import math

from .galaxy import Body, SystemRef


class FakeGalaxy:
    """Seven systems on a straight line, two candidate bodies each."""

    def __init__(self) -> None:
        self._systems = [
            SystemRef(id64=100 + index, name=f"Test {index}", x=10.0 * index, y=0.0, z=0.0)
            for index in range(7)
        ]

    def describe(self) -> str:
        return "fake"

    def close(self) -> None:
        pass

    def find_system(self, name: str) -> SystemRef | None:
        for system in self._systems:
            if system.name.casefold() == name.strip().casefold():
                return system
        return None

    def suggest_systems(self, prefix: str, limit: int = 8) -> list[str]:
        folded = prefix.strip().casefold()
        if len(folded) < 2:
            return []
        return [
            system.name
            for system in self._systems
            if system.name.casefold().startswith(folded)
        ][:limit]

    def systems_within(
        self, point: tuple[float, float, float], radius_ly: float
    ) -> list[SystemRef]:
        return [
            system
            for system in self._systems
            if math.dist(point, system.position) <= radius_ly
        ]

    def bodies(self, system_id64: int) -> list[Body]:
        return [
            Body(
                id64=system_id64 * 10,
                system_id64=system_id64,
                name=f"Test {system_id64} A 1",
                atmosphere="Thin Carbon dioxide",
                gravity=0.2,
                temperature=181.0,
                pressure=0.03,
                distance_to_arrival=420.0,
                radius=2100.0,
                earth_masses=0.02,
                volcanism="No volcanism",
                tidally_locked=True,
                terraformable=False,
                semi_major_axis=0.19,
            ),
            Body(
                id64=system_id64 * 10 + 1,
                system_id64=system_id64,
                name=f"Test {system_id64} A 2",
                atmosphere="Thin Carbon dioxide",
                gravity=0.2,
                temperature=310.0,
                pressure=0.03,
            ),
        ]


__all__ = ["FakeGalaxy"]

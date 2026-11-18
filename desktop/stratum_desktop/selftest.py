"""Headless checks that an EXE build is healthy.

A GUI app cannot be tested by starting it and looking at it, and the packaged
executable has no console to print to.  ``--selftest`` therefore builds the
window without showing it, walks a synthetic route through a fake galaxy, fits
the model on synthetic labels, and writes a report file plus an exit code.
"""

from __future__ import annotations

import math
import os
import sys
import tempfile
import tkinter as tk
from pathlib import Path

from .galaxy import Body, SystemRef
from .learning import SystemObservation, build_training_rows, load_seed
from .model import PriorScorer, TrainingRow, extract_features, fit
from .planner import collect_candidates, plan_route, top_planets
from .rules import RulePackError, load_rule_pack
from .theme import contrast_ratio, get_theme


class FakeGalaxy:
    """Seven systems on a straight line, one candidate body each."""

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


def run_selftest(report_path: str | None = None) -> int:
    directory = Path(tempfile.mkdtemp(prefix="stratum-selftest-"))
    os.environ["STRATUM_DATA_DIR"] = str(directory)
    checks: list[tuple[str, bool, str]] = []

    def check(name: str, condition: bool, detail: str = "") -> None:
        checks.append((name, bool(condition), detail))

    try:
        galaxy = FakeGalaxy()
        start = galaxy.find_system("Test 0")
        end = galaxy.find_system("Test 6")
        check("fake galaxy resolves names", start is not None and end is not None)
        assert start is not None and end is not None

        plan = plan_route(galaxy, start, end, 15.0)
        check("route has hops", plan.total_jumps >= 2, f"jumps={plan.total_jumps}")

        results, _notes = collect_candidates(galaxy, plan, PriorScorer())
        check("candidates found", bool(results), f"systems={len(results)}")
        picks = top_planets(results, limit=10)
        check("top-10 planets selected", 0 < len(picks) <= 10, f"picks={len(picks)}")
        check(
            "picks are ordered by probability",
            all(picks[i].probability >= picks[i + 1].probability for i in range(len(picks) - 1)),
        )

        observations = [
            SystemObservation(
                system_id64=results[0].system.id64,
                system_name=results[0].system.name,
                found=1,
                bodies=[scored.body for scored in results[0].bodies],
                probabilities=[scored.probability for scored in results[0].bodies],
            ),
            SystemObservation(
                system_id64=results[-1].system.id64,
                system_name=results[-1].system.name,
                found=0,
                bodies=[scored.body for scored in results[-1].bodies],
                probabilities=[scored.probability for scored in results[-1].bodies],
            ),
        ]
        rows, used = build_training_rows([], observations)
        check("counts become labels", used == 2 and len(rows) >= 2, f"rows={len(rows)}")

        positives = [
            TrainingRow(
                features=extract_features(
                    Body(
                        id64=index,
                        system_id64=index,
                        name=f"P{index}",
                        atmosphere="Thin Carbon dioxide",
                        gravity=0.2 + 0.001 * (index % 5),
                        temperature=180.0 + (index % 7),
                        pressure=0.03,
                        radius=2100.0,
                        earth_masses=0.02,
                    )
                ),
                label=1,
                group=index,
            )
            for index in range(40)
        ]
        negatives = [
            TrainingRow(
                features=extract_features(
                    Body(
                        id64=1000 + index,
                        system_id64=1000 + index,
                        name=f"N{index}",
                        atmosphere="Thin Ammonia",
                        gravity=0.5 + 0.01 * (index % 3),
                        temperature=230.0 + (index % 5),
                        pressure=0.08,
                        radius=1200.0,
                        earth_masses=0.005,
                    )
                ),
                label=0,
                group=1000 + index,
            )
            for index in range(20)
        ]
        result = fit(positives + negatives)
        check("model fits with enough labels", result.ok, result.reason)
        if result.scorer is not None:
            probability = result.scorer.probability(
                Body(
                    id64=1,
                    system_id64=1,
                    name="x",
                    atmosphere="Thin Carbon dioxide",
                    gravity=0.2,
                    temperature=181.0,
                    pressure=0.03,
                )
            )
            check("probability is in (0,1)", 0.0 < probability < 1.0, f"{probability:.3f}")

        seed = load_seed()
        check("seed data bundled", len(seed) > 0, f"seed={len(seed)}")

        try:
            pack = load_rule_pack()
        except RulePackError as exc:
            check("rule pack bundled", False, str(exc))
        else:
            check(
                "rule pack bundled",
                len(pack.rules) == 6 and len(pack.default_rules) == 3,
                f"rules={len(pack.rules)} default={len(pack.default_rules)}",
            )

        root = tk.Tk()
        root.withdraw()
        from .app import (
            MIN_TARGET_DISTANCE_FROM_SOL,
            StratumApp,
            bubble_warning,
        )

        app = StratumApp(root)
        app._show_results(plan, results, picks, "")
        root.update_idletasks()
        check("window renders results", app.route_tab.summary_var.get() != "")

        # 3.1 -- a start inside the bubble is refused: the tour promises the
        # first step at every stop, and no catalogue can confirm it there.
        near = SystemRef(
            id64=1, name="Bubble", x=MIN_TARGET_DISTANCE_FROM_SOL / 2, y=0.0, z=0.0
        )
        warning = bubble_warning(near)
        check(
            "bubble start refused",
            MIN_TARGET_DISTANCE_FROM_SOL >= 3000.0
            and "3000" in warning
            and "первый шаг" in warning
            and "Перебазируйтесь" in warning,
            "refusal text",
        )
        far = SystemRef(id64=2, name="Far", x=8000.0, y=0.0, z=0.0)
        check("far start accepted", bubble_warning(far) == "", "no warning")

        # 1.4/1.5 -- a bad count is reported, never silently clamped.
        first_count = app.route_tab._render_variables[0]["found"]
        first_count.set("-3")
        try:
            app.route_tab.entries()
        except ValueError:
            check("negative count refused", True)
        else:
            check("negative count refused", False, "no error raised")
        first_count.set("1")

        # Theme switching rebuilds the window; the results must come back.
        app._on_theme_changed("light")
        root.update_idletasks()
        light = get_theme("light")
        check(
            "light theme applied",
            app.theme.name == "light"
            and contrast_ratio(light.text_fg, light.cell_bg) >= 4.5,
            f"text/cell contrast={contrast_ratio(light.text_fg, light.cell_bg):.2f}",
        )
        check(
            "results survive a theme switch",
            app.route_tab.summary_var.get() != ""
            and bool(app.route_tab.entries() or app.results),
        )
        check(
            "typed counts survive a theme switch",
            bool(app.route_tab.found_texts()),
            str(app.route_tab.found_texts()),
        )
        app._on_theme_changed("dark")
        root.update_idletasks()
        dark = get_theme("dark")
        check(
            "dark theme applied",
            app.theme.name == "dark"
            and contrast_ratio(dark.text_fg, dark.cell_bg) >= 4.5,
            f"text/cell contrast={contrast_ratio(dark.text_fg, dark.cell_bg):.2f}",
        )
        root.destroy()
    except Exception as exc:  # noqa: BLE001 - the report is the point
        checks.append((f"exception: {type(exc).__name__}", False, str(exc)))

    failed = [item for item in checks if not item[1]]
    lines = [
        f"Stratum Hunter self-test (Python {sys.version.split()[0]})",
        f"Data directory: {directory}",
        "",
    ]
    for name, ok, detail in checks:
        lines.append(f"[{'OK' if ok else 'FAIL'}] {name}" + (f" — {detail}" if detail else ""))
    lines.extend(["", f"Result: {'FAIL' if failed else 'PASS'} ({len(checks) - len(failed)}/{len(checks)})"])

    text = "\n".join(lines)
    target = Path(report_path) if report_path else Path(tempfile.gettempdir()) / "stratum_selftest.txt"
    try:
        target.write_text(text, encoding="utf-8")
    except OSError:
        pass
    try:
        print(text)
    except Exception:
        pass
    return 1 if failed else 0


__all__ = ["FakeGalaxy", "run_selftest"]

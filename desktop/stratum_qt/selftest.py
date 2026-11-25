"""Headless checks that a packaged Qt build is healthy.

A GUI app cannot be tested by starting it and looking at it, and the packaged
executable has no console to print to.  ``--selftest`` therefore builds the
window without showing it, walks a synthetic route through a fake galaxy, fits
the model on synthetic labels, switches the theme, and writes a report file
plus an exit code.
"""

from __future__ import annotations

import os
import sys
import tempfile
from pathlib import Path

from stratum_desktop.bubble import (
    MIN_TARGET_DISTANCE_FROM_SOL,
    bubble_warning,
)
from stratum_desktop.fake_galaxy import FakeGalaxy
from stratum_desktop.galaxy import Body, SystemRef
from stratum_desktop.journal import JournalReadResult
from stratum_desktop.learning import (
    SystemObservation,
    build_training_rows,
    load_seed,
)
from stratum_desktop.model import (
    PriorScorer,
    TrainingRow,
    extract_features,
    fit,
)
from stratum_desktop.planner import collect_candidates, plan_route, top_planets
from stratum_desktop.rules import RulePackError, load_rule_pack
from stratum_desktop.settings import SettingsStore
from stratum_desktop.theme import contrast_ratio, get_theme

from . import theme


class _EmptyJournalReader:
    """The self-test must never read the commander's ``Saved Games``."""

    snapshot = None

    def read(self, directory=None, *, force: bool = False) -> JournalReadResult:
        return JournalReadResult(snapshot=None)


def _configure_application():
    """Create the QApplication the same way the normal entry point does."""
    from PySide6.QtCore import Qt
    from PySide6.QtGui import QFont
    from PySide6.QtWidgets import QApplication

    QApplication.setHighDpiScaleFactorRoundingPolicy(
        Qt.HighDpiScaleFactorRoundingPolicy.PassThrough
    )
    app = QApplication.instance() or QApplication([])
    app.setApplicationName("Stratum Hunter")
    app.setOrganizationName("StratumHunter")
    theme.use_theme(SettingsStore().load().theme)
    app.setStyle("Fusion")
    app.setFont(QFont(theme.BODY, 9))
    app.setStyleSheet(theme.stylesheet())
    return app


def run_selftest(report_path: str | None = None) -> int:
    directory = Path(tempfile.mkdtemp(prefix="stratum-selftest-"))
    os.environ["STRATUM_DATA_DIR"] = str(directory)
    checks: list[tuple[str, bool, str]] = []
    runtime = None
    window = None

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
        check(
            "top-10 planets selected",
            0 < len(picks) <= 10,
            f"picks={len(picks)}",
        )
        check(
            "picks are ordered by probability",
            all(
                picks[index].probability >= picks[index + 1].probability
                for index in range(len(picks) - 1)
            ),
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
        check(
            "counts become labels",
            used == 2 and len(rows) >= 2,
            f"rows={len(rows)}",
        )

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
            check(
                "probability is in (0,1)",
                0.0 < probability < 1.0,
                f"{probability:.3f}",
            )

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

        # 3.1 -- a start inside the bubble is refused: the tour promises the
        # first step at every stop, and no catalogue can confirm it there.
        near = SystemRef(
            id64=1,
            name="Bubble",
            x=MIN_TARGET_DISTANCE_FROM_SOL / 2,
            y=0.0,
            z=0.0,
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

        app = _configure_application()
        from .runtime import RouteOutcome, StratumRuntime

        runtime = StratumRuntime(journal_reader=_EmptyJournalReader())
        runtime.plan = plan
        runtime.results = results
        runtime.picks = picks

        from .window import MainWindow

        window = MainWindow(runtime=runtime)
        check(
            "window has all seven pages",
            window._stack.count() == 7,
            f"pages={window._stack.count()}",
        )

        runtime.route_ready.emit(RouteOutcome(plan, results, picks))
        app.processEvents()
        page = window.route_page
        check(
            "window renders results",
            page.snapshot is not None
            and page.results._planets.model().rowCount() > 0,
        )
        summary = page.route_card.summary.text()
        check(
            "route summary names both systems",
            start.name in summary and end.name in summary,
            summary,
        )
        exported = page.results.rows_for_export()
        check(
            "CSV export has every scored body",
            bool(exported) and len(exported[0]) == 12,
            f"rows={len(exported)}",
        )

        # 1.4/1.5 -- a bad count is reported, never silently clamped.
        first_id = results[0].system.id64
        page.results._found_counts[first_id] = "-3"
        try:
            page.results.entries(runtime.confirmations)
        except ValueError:
            check("negative count refused", True)
        else:
            check("negative count refused", False, "no error raised")
        page.results._found_counts[first_id] = "1"

        # Theme switching rebuilds the window; the results must come back.
        page.results._found_counts[first_id] = "1"
        window._apply_theme("light")
        app.processEvents()
        light = get_theme("light")
        check(
            "light theme applied",
            theme.PALETTE.name == "light"
            and contrast_ratio(light.text_fg, light.cell_bg) >= 4.5,
            f"text/cell contrast={contrast_ratio(light.text_fg, light.cell_bg):.2f}",
        )
        page = window.route_page
        check(
            "results survive a theme switch",
            page.snapshot is not None
            and page.results._planets.model().rowCount() > 0,
        )
        check(
            "typed counts survive a theme switch",
            page.results._found_counts.get(first_id) == "1",
            str(page.results._found_counts.get(first_id, "")),
        )
        window._apply_theme("dark")
        app.processEvents()
        dark = get_theme("dark")
        check(
            "dark theme applied",
            theme.PALETTE.name == "dark"
            and contrast_ratio(dark.text_fg, dark.cell_bg) >= 4.5,
            f"text/cell contrast={contrast_ratio(dark.text_fg, dark.cell_bg):.2f}",
        )
    except Exception as exc:  # noqa: BLE001 - the report is the point
        checks.append((f"exception: {type(exc).__name__}", False, str(exc)))
    finally:
        if window is not None:
            window.close()
        if runtime is not None:
            runtime.stop()
            runtime.deleteLater()
        try:
            from PySide6.QtWidgets import QApplication

            app = QApplication.instance()
            if app is not None:
                app.processEvents()
        except Exception:  # noqa: BLE001 - report writing still matters
            pass

    failed = [item for item in checks if not item[1]]
    lines = [
        f"Stratum Hunter self-test (Python {sys.version.split()[0]})",
        f"Data directory: {directory}",
        "",
    ]
    for name, ok, detail in checks:
        lines.append(
            f"[{'OK' if ok else 'FAIL'}] {name}"
            + (f" — {detail}" if detail else "")
        )
    lines.extend(
        [
            "",
            f"Result: {'FAIL' if failed else 'PASS'} "
            f"({len(checks) - len(failed)}/{len(checks)})",
        ]
    )

    text = "\n".join(lines)
    target = (
        Path(report_path)
        if report_path
        else Path(tempfile.gettempdir()) / "stratum_selftest.txt"
    )
    try:
        target.write_text(text, encoding="utf-8")
    except OSError:
        pass
    try:
        print(text)
    except Exception:  # noqa: BLE001 - a windowed EXE has no console
        pass
    return 1 if failed else 0


__all__ = ["run_selftest"]

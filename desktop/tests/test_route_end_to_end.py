"""The whole route, end to end, with the hosts stubbed.

This exists because of a defect that no unit test could see.  ``plan_system_tour``
drops every body whose first footfall is not proven free, and the date check ran
*after* the plan, on the bodies the filter had already kept.  Each half was
tested and each half passed; the seam between them was the bug, and the owner hit
it as "no systems in range" at the frontier.

So this test drives the real ``_calculate_route`` -- the same method the button
calls -- and asserts on the thing the commander actually sees: a non-empty plan.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from PySide6.QtWidgets import QApplication

from stratum_desktop.galaxy import Body, BodyHit, SystemRef
from stratum_desktop.journal import JournalReadResult
from stratum_desktop.labeling import LabelReport
from stratum_desktop.model import PriorScorer
from stratum_desktop.settings import Settings, SettingsStore


@pytest.fixture(scope="session")
def qt_app():
    app = QApplication.instance() or QApplication([])
    yield app


#: Far enough from Sol that the bubble guard allows a route: the tour refuses to
#: start inside 3000 ly on purpose, and a test that starts at the origin would
#: only ever exercise that refusal.
START = SystemRef(id64=100, name="Start System", x=8000.0, y=0.0, z=0.0)
TARGET = SystemRef(id64=200, name="Target System", x=8015.0, y=0.0, z=0.0)


def _body(name: str = "Target System 4 a") -> Body:
    return Body(
        id64=2,
        system_id64=200,
        name=name,
        subtype="High metal content world",
        atmosphere="Thin Carbon dioxide",
        gravity=0.3,
        temperature=180.0,
        pressure=0.03,
        is_landable=True,
        biological_signals=2,
    )


class _Galaxy:
    """A catalogue with one reachable system and one candidate body."""

    def __init__(self, body: Body | None = None) -> None:
        self.body = body or _body()
        self.warnings: list[str] = []

    def find_system(self, name: str) -> SystemRef | None:
        return START if name.casefold() == START.name.casefold() else None

    def search_bodies(self, reference, radius, **kwargs):
        return [BodyHit(body=self.body, system=TARGET, distance=15.0)]

    def systems_within(self, point, radius):
        return [TARGET]

    def bodies(self, system_id: int):
        return [self.body] if system_id == TARGET.id64 else []

    def describe(self) -> str:
        return "stub catalogue"

    def close(self) -> None:
        pass


class _EddnDown:
    """EDDN unreachable, which is the normal state on the owner's line."""

    def __enter__(self):
        raise OSError("eddn unreachable")

    def __exit__(self, *exc):
        return False


def _history():
    return _EmptyHistory()


class _EmptyHistory:
    files = 0
    footfalled: set = set()
    analysed: set = set()


def _runtime(qt_app, tmp_path: Path):
    from stratum_qt.runtime import StratumRuntime

    class _EmptyJournalReader:
        snapshot = None

        def read(self, directory=None, *, force: bool = False):
            return JournalReadResult(snapshot=None)

    return StratumRuntime(
        settings_store=SettingsStore(tmp_path / "config"),
        journal_reader=_EmptyJournalReader(),
    )


def _settings() -> Settings:
    return Settings(source="api", require_free_footfall=True)


# --------------------------------------------------------------------------- #
# The seam: date resolver consulted, plan non-empty
# --------------------------------------------------------------------------- #


def test_a_fresh_route_with_dates_produces_a_plan(
    qt_app, tmp_path: Path, monkeypatch
) -> None:
    """The defect: before the fix this returned an empty plan and a refusal."""
    from stratum_qt import runtime as runtime_module

    monkeypatch.setattr(runtime_module, "open_galaxy", lambda **kw: _Galaxy())
    monkeypatch.setattr(runtime_module, "read_journal_history", lambda *a, **k: _history())
    monkeypatch.setattr(runtime_module, "EddnClient", _EddnDown)

    class _SafeClient:
        def __init__(self, *args, **kwargs):
            self.cache = None

        def __enter__(self):
            return self

        def __exit__(self, *exc):
            return False

        def close(self):
            pass

        def system(self, name, candidates=()):
            from stratum_desktop.frontier_safety import (
                SAFE,
                BodySafety,
                SystemSafety,
            )

            return SystemSafety(
                system_name=name,
                bodies=(
                    BodySafety(body_name="Target System 4 a", status=SAFE),
                ),
                bodies_known=1,
            )

    monkeypatch.setattr(runtime_module, "SafetyClient", _SafeClient)

    runtime = _runtime(qt_app, tmp_path)
    try:
        outcome = runtime._calculate_route(
            _settings(), START.name, 20.0, PriorScorer(), None, LabelReport()
        )
    finally:
        runtime.stop()

    assert outcome.plan is not None
    assert outcome.plan.systems, "the plan must not be empty with dates proven"
    assert outcome.results, "the results table must carry the system"
    names = [body.body.name for body in outcome.results[0].bodies]
    assert names == ["Target System 4 a"]


def test_a_route_without_dates_is_refused(
    qt_app, tmp_path: Path, monkeypatch
) -> None:
    """The other half: no proof anywhere means no plan, and it says so."""
    from stratum_desktop.planner import PlannerError
    from stratum_qt import runtime as runtime_module

    monkeypatch.setattr(runtime_module, "open_galaxy", lambda **kw: _Galaxy())
    monkeypatch.setattr(runtime_module, "read_journal_history", lambda *a, **k: _history())
    monkeypatch.setattr(runtime_module, "EddnClient", _EddnDown)

    class _UnknownClient:
        def __init__(self, *args, **kwargs):
            self.cache = None

        def __enter__(self):
            return self

        def __exit__(self, *exc):
            return False

        def close(self):
            pass

        def system(self, name, candidates=()):
            from stratum_desktop.frontier_safety import SystemSafety

            return SystemSafety(system_name=name, error="нет данных")

    monkeypatch.setattr(runtime_module, "SafetyClient", _UnknownClient)

    runtime = _runtime(qt_app, tmp_path)
    try:
        with pytest.raises(PlannerError):
            runtime._calculate_route(
                _settings(), START.name, 20.0, PriorScorer(), None, LabelReport()
            )
    finally:
        runtime.stop()


def test_an_edsm_outage_does_not_lose_a_journal_proof(
    qt_app, tmp_path: Path, monkeypatch
) -> None:
    """A proven body survives even when the host is down."""
    from stratum_desktop.journal import JournalSnapshot
    from stratum_qt import runtime as runtime_module

    monkeypatch.setattr(runtime_module, "open_galaxy", lambda **kw: _Galaxy())
    monkeypatch.setattr(runtime_module, "read_journal_history", lambda *a, **k: _history())
    monkeypatch.setattr(runtime_module, "EddnClient", _EddnDown)

    class _DownClient:
        def __init__(self, *args, **kwargs):
            self.cache = None

        def __enter__(self):
            return self

        def __exit__(self, *exc):
            return False

        def close(self):
            pass

        def system(self, name, candidates=()):
            raise OSError("edsm down")

    monkeypatch.setattr(runtime_module, "SafetyClient", _DownClient)

    # The journal itself proves the body free, so the resolver is never needed.
    from stratum_desktop.journal import ScannedBody

    scanned = ScannedBody(
        system_name=TARGET.name,
        system_id64=TARGET.id64,
        body_name="Target System 4 a",
        body_id=2,
        subtype="High metal content world",
        atmosphere="Thin Carbon dioxide",
        gravity=0.3,
        temperature=180.0,
        pressure=0.03,
        is_landable=True,
        biological_signals=2,
        footfalled=False,
    )
    snapshot = JournalSnapshot(
        system=START.name,
        system_id64=START.id64,
        scanned_bodies=(scanned,),
    )

    runtime = _runtime(qt_app, tmp_path)
    try:
        outcome = runtime._calculate_route(
            _settings(), START.name, 20.0, PriorScorer(), snapshot, LabelReport()
        )
    finally:
        runtime.stop()

    assert outcome.plan.systems
    assert outcome.results


def test_survey_mode_returns_bodies_without_asking(
    qt_app, tmp_path: Path, monkeypatch
) -> None:
    """Survey mode filters nothing, so it must not depend on the resolver."""
    from stratum_qt import runtime as runtime_module

    monkeypatch.setattr(runtime_module, "open_galaxy", lambda **kw: _Galaxy())
    monkeypatch.setattr(runtime_module, "read_journal_history", lambda *a, **k: _history())
    monkeypatch.setattr(runtime_module, "EddnClient", _EddnDown)

    class _ExplodingClient:
        def __init__(self, *args, **kwargs):
            self.cache = None

        def __enter__(self):
            raise AssertionError("the resolver must not be asked in survey mode")

        def __exit__(self, *exc):
            return False

    monkeypatch.setattr(runtime_module, "SafetyClient", _ExplodingClient)

    runtime = _runtime(qt_app, tmp_path)
    try:
        outcome = runtime._calculate_route(
            Settings(source="api", require_free_footfall=False),
            START.name,
            20.0,
            PriorScorer(),
            None,
            LabelReport(),
        )
    finally:
        runtime.stop()

    assert outcome.plan.systems
    assert outcome.results

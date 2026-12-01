"""The fuel verdict reaches the neutron page, and survives a theme switch.

A plotted route is not automatically flyable: a neutron star cannot be scooped,
so "refuel here" at one strands the ship.  The page must say so before the
commander commits, and the note must not vanish when the theme is rebuilt.
"""

from __future__ import annotations

import pytest
from PySide6.QtCore import QObject, Signal
from PySide6.QtWidgets import QApplication

from stratum_desktop.fuel_plan import analyze
from stratum_desktop.galaxy import SystemRef
from stratum_desktop.neutron import NeutronJump, NeutronRoute
from stratum_desktop.settings import Settings


@pytest.fixture(scope="session")
def qt_app():
    app = QApplication.instance() or QApplication([])
    yield app


class _StubRuntime(QObject):
    """Just enough runtime for the page to build and receive a result."""

    neutron_ready = Signal(object)
    neutron_failed = Signal(str)
    neutron_cancelled = Signal()
    neutron_progress = Signal(object, str)
    busy_changed = Signal(bool)

    def __init__(self) -> None:
        super().__init__()
        self.settings = Settings()
        self.notices: list[str] = []

    def notify(self, text: str) -> None:
        self.notices.append(text)

    def start_neutron(self, *_args, **_kwargs) -> bool:
        return True


def _system(name: str) -> SystemRef:
    return SystemRef(id64=abs(hash(name)) % 10**12 or 1, name=name, x=0.0, y=0.0, z=0.0)


def _jump(
    name: str,
    *,
    scoopable: bool = False,
    neutron: bool = False,
    must_refuel: bool = False,
) -> NeutronJump:
    return NeutronJump(
        system=_system(name),
        distance_ly=40.0,
        distance_left_ly=0.0,
        fuel_in_tank=20.0,
        fuel_used=2.0,
        has_neutron=neutron,
        is_scoopable=scoopable,
        must_refuel=must_refuel,
        must_inject=False,
    )


def _route(*jumps: NeutronJump) -> NeutronRoute:
    return NeutronRoute(
        start=jumps[0].system,
        end=jumps[-1].system,
        jumps=jumps,
        total_ly=sum(row.distance_ly for row in jumps),
        total_jumps=len(jumps),
        neutron_count=sum(1 for row in jumps if row.has_neutron),
        refuel_count=sum(1 for row in jumps if row.must_refuel),
    )


def _page(qt_app):
    from stratum_qt.neutron_page import NeutronPage

    runtime = _StubRuntime()
    return NeutronPage(runtime), runtime


# --------------------------------------------------------------------------- #
# A route that cannot be flown
# --------------------------------------------------------------------------- #


def test_a_stranding_route_shows_the_problem(qt_app) -> None:
    from stratum_qt.runtime import NeutronOutcome

    route = _route(
        _jump("Start"),
        _jump("Neutron X", neutron=True, must_refuel=True),
        _jump("End"),
    )
    page, _ = _page(qt_app)
    try:
        page._on_ready(NeutronOutcome(route, analyze(route)))

        assert not page.warning.isHidden()
        assert "невозможна" in page.warning.text()
    finally:
        page.close()


def test_the_toast_leads_with_the_problem(qt_app) -> None:
    from stratum_qt.runtime import NeutronOutcome

    route = _route(
        _jump("Start"),
        _jump("Neutron X", neutron=True, must_refuel=True),
    )
    page, _ = _page(qt_app)
    notices: list[str] = []
    # The page reports through its own signal; the window is the real listener,
    # so the test listens there too rather than to a stub of the runtime.
    page.notified.connect(notices.append)
    try:
        page._on_ready(NeutronOutcome(route, analyze(route)))

        assert any("невозможна" in note for note in notices)
    finally:
        page.close()


# --------------------------------------------------------------------------- #
# A route that can be flown
# --------------------------------------------------------------------------- #


def test_a_healthy_route_hides_the_warning(qt_app) -> None:
    from stratum_qt.runtime import NeutronOutcome

    route = _route(
        _jump("Start"),
        _jump("Fuel", scoopable=True, must_refuel=True),
        _jump("End"),
    )
    page, _ = _page(qt_app)
    try:
        page._on_ready(NeutronOutcome(route, analyze(route)))

        assert page.warning.isHidden()
    finally:
        page.close()


# --------------------------------------------------------------------------- #
# The verdict is part of the result, not a transient hint
# --------------------------------------------------------------------------- #


def test_the_fuel_verdict_survives_a_theme_switch(qt_app) -> None:
    from stratum_qt.runtime import NeutronOutcome

    route = _route(
        _jump("Start"),
        _jump("Neutron X", neutron=True, must_refuel=True),
    )
    page, _ = _page(qt_app)
    try:
        page._on_ready(NeutronOutcome(route, analyze(route)))
        state = page.theme_state()

        assert "fuel" in state
        # Rebuild the page the way a theme switch does.
        page.restore_theme_state(state)

        assert "невозможна" in page.warning.text()
        assert not page.warning.isHidden()
    finally:
        page.close()


def test_a_route_without_a_verdict_still_renders(qt_app) -> None:
    # An older caller (or a cached route) may arrive without the verdict; the
    # page must not break.
    from stratum_qt.runtime import NeutronOutcome

    route = _route(_jump("Start"), _jump("End"))
    page, _ = _page(qt_app)
    try:
        page._on_ready(NeutronOutcome(route, None))

        assert page.warning.isHidden()
    finally:
        page.close()

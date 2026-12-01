"""The objective the plotter is asked for, and the injections it may use.

Both were settings that did nothing: ``neutron_objective`` was hard-coded to
``min_jumps`` in the call, and ``use_injections`` was refused outright by
``RouteOptions``.  A commander could change neither, and the screen said
otherwise.

``economical`` trades jump count for fuel and reaches more scoopable stars,
which is the honest answer for a ship close to its limit or a route that
otherwise strands.
"""

from __future__ import annotations

import pytest

from stratum_desktop.modes import RouteOptions


# --------------------------------------------------------------------------- #
# RouteOptions
# --------------------------------------------------------------------------- #


def test_min_jumps_is_still_the_default() -> None:
    assert RouteOptions().objective == "min_jumps"


def test_economical_is_accepted() -> None:
    options = RouteOptions(objective="economical", range_ly=49.6)

    assert options.objective == "economical"


def test_an_unknown_objective_is_refused() -> None:
    with pytest.raises(ValueError):
        RouteOptions(objective="fastest")  # type: ignore[arg-type]


def test_injections_are_allowed_now() -> None:
    # The setting exists, so refusing it here would make the setting lie.
    options = RouteOptions(use_injections=True)

    assert options.use_injections is True


def test_injections_must_be_a_bool() -> None:
    with pytest.raises(ValueError):
        RouteOptions(use_injections="yes")  # type: ignore[arg-type]


# --------------------------------------------------------------------------- #
# Efficiency belongs to the economical objective only
# --------------------------------------------------------------------------- #


def test_efficiency_is_accepted_for_economical() -> None:
    assert RouteOptions(objective="economical", efficiency=80).efficiency == 80


def test_efficiency_is_refused_for_min_jumps() -> None:
    # Passing a percentage to a mode that does not read it would look like it
    # took effect; refusing says plainly that it would not.
    with pytest.raises(ValueError):
        RouteOptions(objective="min_jumps", efficiency=80)


def test_efficiency_is_bounded() -> None:
    for bad in (-1, 101):
        with pytest.raises(ValueError):
            RouteOptions(objective="economical", efficiency=bad)


def test_efficiency_may_be_omitted() -> None:
    assert RouteOptions(objective="economical").efficiency is None


# --------------------------------------------------------------------------- #
# What the form sends to the plotter
# --------------------------------------------------------------------------- #


def _form(options: RouteOptions) -> dict[str, str]:
    from stratum_desktop.galaxy import generic_route_form
    from stratum_desktop.neutron import ShipProfile

    return generic_route_form(1, 2, ShipProfile(), options)


def test_the_form_asks_for_the_economical_algorithm() -> None:
    form = _form(RouteOptions(objective="economical", efficiency=75))

    # The plotter's own name for it, not the setting's.
    assert form.get("algorithm") == "economical"
    assert form.get("efficiency") == "75"


def test_the_form_keeps_the_fast_algorithm_by_default() -> None:
    form = _form(RouteOptions())

    assert form.get("algorithm") == "optimistic"
    assert "efficiency" not in form


def test_the_form_asks_for_injections_when_enabled() -> None:
    # Both fields are needed: the plotter ignores the first on its own.
    form = _form(RouteOptions(use_injections=True))

    assert form.get("use_injections") == "1"
    assert form.get("use_injections_when_required") == "1"


def test_the_form_leaves_injections_off_by_default() -> None:
    form = _form(RouteOptions())

    assert form.get("use_injections") == "0"
    assert form.get("use_injections_when_required") == "0"


# --------------------------------------------------------------------------- #
# Settings that feed the options
# --------------------------------------------------------------------------- #


def test_the_objective_setting_is_read_and_defaulted() -> None:
    from stratum_desktop.settings import Settings
    from stratum_qt.runtime import _efficiency, _objective

    assert _objective(Settings(neutron_objective="economical")) == "economical"
    assert _objective(Settings(neutron_objective="min_jumps")) == "min_jumps"
    # An unrecognised value must not stop a route from being plotted.
    assert _objective(Settings(neutron_objective="bogus")) == "min_jumps"
    assert _efficiency(Settings(neutron_objective="economical")) == 50


def test_efficiency_is_dropped_for_the_fast_objective() -> None:
    # ``RouteOptions`` refuses it there, so passing it would raise the moment
    # the commander presses Plot.
    from stratum_desktop.settings import Settings
    from stratum_qt.runtime import _efficiency

    settings = Settings(neutron_objective="min_jumps", neutron_efficiency=90)

    assert _efficiency(settings) is None


def test_efficiency_is_clamped() -> None:
    from stratum_desktop.settings import Settings
    from stratum_qt.runtime import _efficiency

    assert (
        _efficiency(Settings(neutron_objective="economical", neutron_efficiency=500))
        == 100
    )
    assert (
        _efficiency(Settings(neutron_objective="economical", neutron_efficiency=-5))
        == 0
    )

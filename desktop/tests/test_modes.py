from __future__ import annotations

import math

import pytest

from stratum_desktop.modes import MODE_SPECS, RouteOptions, mode_spec


def test_all_four_modes_have_a_unique_page() -> None:
    assert set(MODE_SPECS) == {"stratum", "neutron", "terraform", "colonization"}
    pages = [spec.page for spec in MODE_SPECS.values()]
    assert len(pages) == len(set(pages))


def test_every_spec_names_its_own_settings_section() -> None:
    assert {key: spec.settings_section for key, spec in MODE_SPECS.items()} == {
        "stratum": "stratum",
        "neutron": "neutron",
        "terraform": "terraform",
        "colonization": "colonization",
    }


def test_mode_spec_resolves_a_known_key() -> None:
    assert mode_spec("neutron").page == "neutron"
    assert mode_spec("neutron").problem == ""


def test_mode_spec_falls_back_to_stratum_with_a_problem() -> None:
    spec, problem = mode_spec("unknown")
    assert spec.key == "stratum"
    assert spec.page == "route"
    assert "unknown" in problem


@pytest.mark.parametrize("value", [None, 42, "Stratum", ""])
def test_mode_spec_refuses_anything_but_an_exact_key(value: object) -> None:
    assert mode_spec(value).key == "stratum"
    assert mode_spec(value).problem


def test_route_options_accept_the_only_supported_objective() -> None:
    options = RouteOptions(use_neutron=True, objective="min_jumps", range_ly=49.6)
    assert options.objective == "min_jumps"
    assert options.range_ly == pytest.approx(49.6)
    assert options.use_injections is False


@pytest.mark.parametrize("objective", ["fastest", "fewest", ""])
def test_route_options_reject_unknown_objectives(objective: str) -> None:
    with pytest.raises(ValueError):
        RouteOptions(objective=objective)  # type: ignore[arg-type]


@pytest.mark.parametrize("range_ly", [0, -1, math.nan, math.inf, -math.inf, True])
def test_route_options_reject_a_non_positive_or_non_finite_range(
    range_ly: object,
) -> None:
    with pytest.raises(ValueError):
        RouteOptions(range_ly=range_ly)  # type: ignore[arg-type]


def test_route_options_validate_efficiency() -> None:
    # Efficiency is a percentage for the economical objective; it is refused
    # for min_jumps, where it would silently do nothing.
    assert RouteOptions(objective="economical", efficiency=0).efficiency == 0
    assert RouteOptions(objective="economical", efficiency=100).efficiency == 100
    for bad in (-1, 101, 50.0, True):
        with pytest.raises(ValueError):
            RouteOptions(objective="economical", efficiency=bad)  # type: ignore[arg-type]
    with pytest.raises(ValueError):
        RouteOptions(objective="min_jumps", efficiency=50)


def test_injections_can_be_enabled_now() -> None:
    # Stage 1 refused them because the screen did not offer the switch; the
    # setting exists, so refusing here would make the setting lie.
    assert RouteOptions(use_injections=True).use_injections is True


def test_route_options_require_real_booleans() -> None:
    with pytest.raises(ValueError):
        RouteOptions(use_neutron="true")  # type: ignore[arg-type]

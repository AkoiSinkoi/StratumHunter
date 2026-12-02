"""The date check runs before the filter, not after it.

The bug this covers came from ordering.  ``plan_system_tour`` drops every body
whose first footfall is not proven free; the date check used to run *after* the
plan, on the bodies the filter had already kept.  On a fresh route the journal
knows nothing, so the filter dropped everything, the check saw an empty list,
and the tour returned "no systems in range" -- which is exactly what the owner
hit at the frontier.

The fix is a resolver the planner consults while the body is still a candidate.
"""

from __future__ import annotations

import pytest

from stratum_desktop.galaxy import Body, BodyHit, SystemRef
from stratum_desktop.model import PriorScorer
from stratum_desktop.planner import PlannerError, plan_system_tour

START = SystemRef(id64=100, name="Start System", x=0.0, y=0.0, z=0.0)
TARGET = SystemRef(id64=200, name="Target System", x=15.0, y=0.0, z=0.0)


def _body(
    *,
    name: str = "Target System 4 a",
    system_id64: int = 200,
    signals: int | None = 2,
) -> Body:
    return Body(
        id64=2,
        system_id64=system_id64,
        name=name,
        subtype="High metal content world",
        atmosphere="Thin Carbon dioxide",
        gravity=0.3,
        temperature=180.0,
        pressure=0.03,
        is_landable=True,
        biological_signals=signals,
    )


class _Galaxy:
    def __init__(self, body: Body | None = None, system: SystemRef = TARGET) -> None:
        self.body = body or _body()
        self.system = system

    def search_bodies(self, reference, radius, **kwargs):
        return [BodyHit(body=self.body, system=self.system, distance=15.0)]

    def systems_within(self, point, radius):
        return [self.system]

    def bodies(self, system_id):
        return [self.body] if system_id == self.system.id64 else []

    def describe(self):
        return "fake"

    def close(self):
        pass


def _plan(galaxy=None, resolver=None, **overrides):
    values = {
        "jump_range": 20.0,
        "scorer": PriorScorer(),
        "require_free_footfall": True,
        "free_resolver": resolver,
        "max_systems": 5,
        "time_budget": 5.0,
    }
    values.update(overrides)
    return plan_system_tour(galaxy or _Galaxy(), START, **values)


# --------------------------------------------------------------------------- #
# The defect itself
# --------------------------------------------------------------------------- #


def test_without_a_resolver_an_unproven_body_is_dropped() -> None:
    # This is the behaviour that produced "no systems in range" for the owner.
    with pytest.raises(PlannerError):
        _plan()


def test_a_resolver_can_prove_a_body_the_journal_could_not() -> None:
    seen: list[tuple[int, str, str]] = []

    def resolver(system_id: int, system_name: str, body_name: str) -> bool:
        seen.append((system_id, system_name, body_name))
        return True

    plan, results, _notes = _plan(resolver=resolver)

    assert len(plan.systems) == 1
    assert results
    assert [body.body.name for body in results[0].bodies] == ["Target System 4 a"]


def test_the_resolver_is_asked_before_the_body_is_dropped() -> None:
    # The whole point: the callback sees a candidate, not a survivor.
    asked: list[str] = []

    def resolver(system_id: int, system_name: str, body_name: str) -> bool:
        asked.append(body_name)
        return True

    _plan(resolver=resolver)

    assert asked == ["Target System 4 a"]


def test_the_system_name_is_passed_so_the_source_can_be_asked() -> None:
    # EDSM indexes by name, not by id, so the callback needs both.
    seen: list[tuple[int, str]] = []

    def resolver(system_id: int, system_name: str, body_name: str) -> bool:
        seen.append((system_id, system_name))
        return True

    _plan(resolver=resolver)

    assert seen == [(200, "Target System")]


# --------------------------------------------------------------------------- #
# What a resolver may and may not say
# --------------------------------------------------------------------------- #


def test_a_resolver_that_cannot_answer_leaves_the_body_dropped() -> None:
    # False means "not proven", never "proven taken": the planner has no way to
    # tell the two apart, and must not treat silence as a rejection.
    with pytest.raises(PlannerError):
        _plan(resolver=lambda *args: False)


def test_a_raising_resolver_does_not_break_the_plan() -> None:
    def resolver(*args):
        raise RuntimeError("host down")

    # The tour still ends with the same honest refusal instead of a traceback.
    with pytest.raises(PlannerError):
        _plan(resolver=resolver)


def test_a_resolver_is_not_asked_when_the_journal_already_proves_it() -> None:
    asked: list[str] = []

    def resolver(system_id: int, system_name: str, body_name: str) -> bool:
        asked.append(body_name)
        return False

    # The journal proved this body free, so the resolver has nothing to add.
    plan, results, _notes = _plan(
        resolver=resolver,
        free_bodies=[(200, "target system 4 a")],
    )

    assert asked == []
    assert results


def test_survey_mode_never_asks_the_resolver() -> None:
    # Survey mode filters nothing by design; asking would only cost requests.
    asked: list[str] = []

    def resolver(system_id: int, system_name: str, body_name: str) -> bool:
        asked.append(body_name)
        return False

    plan, results, _notes = _plan(
        resolver=resolver, require_free_footfall=False
    )

    assert asked == []
    assert results


def test_a_body_may_still_be_dropped_for_its_genus_count() -> None:
    # Proving the footfall does not excuse a body whose FSS count is wrong.
    with pytest.raises(PlannerError):
        _plan(galaxy=_Galaxy(body=_body(signals=3)), resolver=lambda *args: True)

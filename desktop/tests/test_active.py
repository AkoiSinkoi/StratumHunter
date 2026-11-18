"""L-5: what makes a body worth a verification stop.

These tests pin the honest part of the active-learning loop: a stop is only
suggested when there is a real signal, it never comes from the main route, and
a decided label in the system removes the coverage bonus.
"""

from __future__ import annotations

from types import SimpleNamespace

from stratum_desktop.active import (
    MIN_VERIFICATION_SCORE,
    active_body,
    binary_entropy,
    choose_verification_stop,
    labelled_system_ids,
)
from stratum_desktop.galaxy import Body, SystemRef
from stratum_desktop.model import PriorScorer
from stratum_desktop.planner import BodyScore, SystemCandidates


def system(index: int) -> SystemRef:
    return SystemRef(
        id64=index, name=f"S{index}", x=float(index), y=0.0, z=0.0
    )


def uncertain_body(
    index: int, sid: int, *, atmosphere: str = "Thin Carbon dioxide"
) -> Body:
    # The prior lands near 50% for this mix, so both entropy and the
    # threshold band fire.
    return Body(
        id64=index,
        system_id64=sid,
        name=f"A {index}",
        atmosphere=atmosphere,
        gravity=0.52,
        temperature=220.0,
        pressure=0.09,
    )


def certain_body(index: int, sid: int) -> Body:
    return Body(
        id64=index,
        system_id64=sid,
        name=f"B {index}",
        atmosphere="Thin Carbon dioxide",
        gravity=0.2,
        temperature=181.0,
        pressure=0.03,
    )


def scored(body: Body, probability: float) -> BodyScore:
    return BodyScore(body=body, probability=probability, tier="candidate")


def candidates(
    sid: int, bodies: list[BodyScore]
) -> SystemCandidates:
    return SystemCandidates(
        system=system(sid), bodies=bodies, distance_from_start=1.0, jumps=1
    )


def test_entropy_is_one_at_the_coin_flip_and_zero_at_the_edges() -> None:
    assert binary_entropy(0.5) == 1.0
    assert binary_entropy(0.0) == 0.0
    assert binary_entropy(1.0) == 0.0
    assert binary_entropy(2.0) == 0.0
    assert binary_entropy(-1.0) == 0.0


def test_an_uncertain_body_names_every_signal() -> None:
    item = active_body(
        scored(uncertain_body(1, 10), 0.52),
        PriorScorer(),
        labelled_system=False,
    )

    assert item.near_threshold
    assert item.entropy > 0.9
    assert any("у порога" in reason for reason in item.reasons)
    assert any("нет проверенных меток" in reason for reason in item.reasons)
    assert item.score >= MIN_VERIFICATION_SCORE


def test_a_decided_label_removes_the_coverage_bonus() -> None:
    uncovered = active_body(
        scored(uncertain_body(1, 10), 0.52),
        PriorScorer(),
        labelled_system=False,
    )
    covered = active_body(
        scored(uncertain_body(1, 10), 0.52),
        PriorScorer(),
        labelled_system=True,
    )

    assert covered.score < uncovered.score
    assert not any("нет проверенных меток" in reason for reason in covered.reasons)


def test_a_certain_body_is_not_a_verification_stop() -> None:
    stop = choose_verification_stop(
        [candidates(1, [scored(certain_body(11, 1), 0.92)])],
        PriorScorer(),
    )

    assert stop is None


def test_the_best_spare_wins_and_the_route_is_excluded() -> None:
    quiet = candidates(1, [scored(uncertain_body(11, 1), 0.52)])
    loud = candidates(
        2,
        [
            scored(
                uncertain_body(21, 2, atmosphere="Thin Water"),
                0.55,
            )
        ],
    )

    stop = choose_verification_stop([quiet, loud], PriorScorer())
    assert stop is not None
    assert stop.system.id64 == loud.system.id64

    blocked = choose_verification_stop(
        [quiet, loud], PriorScorer(), exclude_ids={loud.system.id64}
    )
    assert blocked is not None
    assert blocked.system.id64 == quiet.system.id64

    none = choose_verification_stop(
        [quiet, loud],
        PriorScorer(),
        exclude_ids={quiet.system.id64, loud.system.id64},
    )
    assert none is None


def test_labelled_system_ids_counts_decided_labels_only() -> None:
    labels = SimpleNamespace(
        labels=[
            SimpleNamespace(label="positive", system_id64=1),
            SimpleNamespace(label="negative", system_id64=2),
            SimpleNamespace(label="unknown", system_id64=3),
            SimpleNamespace(label="positive", system_id64=0),
        ]
    )

    assert labelled_system_ids(labels) == {1, 2}
    assert labelled_system_ids(None) == set()

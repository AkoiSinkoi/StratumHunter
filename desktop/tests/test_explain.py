"""The body card's domain layer: which branches fit, and why.

The rules themselves are tested in ``test_rules.py``.  Here the question is
different: given one body, does the explanation name the branch, the factors
that carried it and the conditions the catalogue cannot check -- without ever
turning "no data" into "passed".
"""

from __future__ import annotations

from dataclasses import replace

import pytest

from stratum_desktop.explain import BranchVerdict, Factor, explain_body
from stratum_desktop.galaxy import Body
from stratum_desktop.rules import RulePack, load_rule_pack

HMC = "High metal content world"


@pytest.fixture(scope="module")
def pack() -> RulePack:
    return load_rule_pack()


def body(**overrides: object) -> Body:
    """An ammonia body that matches its branch unless a test overrides it."""
    base = Body(
        id64=1,
        system_id64=2,
        name="A 1",
        subtype=HMC,
        atmosphere="Thin Ammonia",
        gravity=0.2,
        temperature=170.0,
        pressure=0.005,
        volcanism="None",
    )
    return replace(base, **overrides)


def factor(verdict: BranchVerdict, title: str) -> Factor:
    for item in verdict.factors:
        if item.title == title:
            return item
    raise AssertionError(f"нет фактора {title!r}: {[f.title for f in verdict.factors]}")


def test_an_ammonia_body_matches_its_branch(pack: RulePack) -> None:
    explanation = explain_body(body(), pack)

    assert [item.rule.id for item in explanation.matched] == ["ammonia"]
    assert not explanation.possible
    assert not explanation.rejected
    assert explanation.primary is not None
    assert explanation.primary.rule.id == "ammonia"


def test_every_evaluated_factor_is_shown_with_the_body_value(
    pack: RulePack,
) -> None:
    verdict = explain_body(body(), pack).matched[0]

    assert factor(verdict, "Атмосфера").actual == "Thin Ammonia"
    assert factor(verdict, "Тип тела").actual == HMC
    assert factor(verdict, "Температура").actual == "170.0 K"
    assert factor(verdict, "Гравитация").actual == "0.200 g"
    assert factor(verdict, "Давление").actual == "0.0050 атм"
    assert factor(verdict, "Вулканизм").verdict == "ok"


def test_a_window_is_written_with_its_strict_and_inclusive_edges(
    pack: RulePack,
) -> None:
    verdict = explain_body(body(), pack).matched[0]

    assert factor(verdict, "Температура").window == "165 < T ≤ 176.7"
    assert factor(verdict, "Гравитация").window == "0.05 ≤ g ≤ 0.376"
    assert factor(verdict, "Давление").window == "0 ≤ P < 0.0133"


def test_a_value_outside_the_window_rejects_the_branch(pack: RulePack) -> None:
    explanation = explain_body(body(temperature=180.0), pack)

    assert not explanation.matched
    verdict = explanation.rejected[0]
    temperature = factor(verdict, "Температура")
    assert temperature.verdict == "miss"
    assert "выше максимума" in temperature.comment
    assert "3.3" in temperature.comment
    assert explanation.primary is None


def test_a_missing_required_value_leaves_the_branch_possible(
    pack: RulePack,
) -> None:
    explanation = explain_body(body(temperature=None), pack)

    assert explanation.possible
    assert not explanation.matched
    verdict = explanation.possible[0]
    assert verdict.state == "possible"
    assert factor(verdict, "Температура").verdict == "unknown"
    assert factor(verdict, "Температура").actual == "—"
    assert explanation.tier == "none"


def test_volcanism_is_checked_when_the_body_has_it(pack: RulePack) -> None:
    explanation = explain_body(body(volcanism="Water Magma"), pack)

    assert not explanation.matched
    verdict = explanation.rejected[0]
    volcanism = factor(verdict, "Вулканизм")
    assert volcanism.verdict == "miss"
    assert "не входит" in volcanism.comment


def test_missing_volcanism_is_unverified_not_a_pass(pack: RulePack) -> None:
    explanation = explain_body(body(volcanism=None), pack)

    assert explanation.matched
    verdict = explanation.matched[0]
    assert factor(verdict, "Вулканизм").verdict == "unknown"
    assert any("Вулканизм" in note for note in explanation.unverified)


@pytest.mark.parametrize("value", ["None", "No volcanism", "no volcanism"])
def test_the_sources_spell_no_volcanism_differently(
    pack: RulePack, value: str
) -> None:
    explanation = explain_body(body(volcanism=value), pack)

    assert explanation.matched
    assert factor(explanation.matched[0], "Вулканизм").verdict == "ok"


def test_composition_is_unverified_not_passed(pack: RulePack) -> None:
    explanation = explain_body(body(), pack)

    composition = factor(explanation.matched[0], "Состав")
    assert composition.verdict == "unknown"
    assert composition.actual == "нет данных"
    assert "NH3" in composition.window
    assert "SO2" in composition.window
    assert any("Состав атмосферы" in note for note in explanation.unverified)


def test_the_tight_sub_band_is_the_high_tier(pack: RulePack) -> None:
    assert explain_body(body(), pack).tier == "high"
    standard = body(
        atmosphere="Thin Carbon dioxide", temperature=300.0, pressure=0.03
    )
    assert explain_body(standard, pack).tier == "standard"


def test_a_non_hmc_body_is_rejected_by_the_body_type(pack: RulePack) -> None:
    explanation = explain_body(body(subtype="Rocky body"), pack)

    assert not explanation.matched
    assert factor(explanation.rejected[0], "Тип тела").verdict == "miss"


def test_an_optional_branch_is_hidden_until_it_is_asked_for(
    pack: RulePack,
) -> None:
    oxygen = body(
        atmosphere="Thin Oxygen",
        temperature=300.0,
        gravity=0.3,
        pressure=0.03,
        volcanism="None",
    )

    assert not explain_body(oxygen, pack).branches
    assert any(
        "нет ветки" in note for note in explain_body(oxygen, pack).unverified
    )

    included = explain_body(oxygen, pack, include_optional=True)
    assert [item.rule.id for item in included.matched] == ["oxygen"]


def test_a_water_branch_with_one_bound_still_checks_it(pack: RulePack) -> None:
    water = body(
        atmosphere="Thin Water",
        temperature=400.0,
        gravity=0.2,
        pressure=0.03,
        volcanism="None",
    )

    explanation = explain_body(water, pack, include_optional=True)
    verdict = explanation.matched[0]
    assert verdict.rule.id == "water"
    assert factor(verdict, "Температура").window == "T ≥ 390"


def test_the_explanation_carries_the_pack_provenance(pack: RulePack) -> None:
    explanation = explain_body(body(), pack)

    assert explanation.pack_title == pack.title
    assert explanation.pack_version == pack.version
    assert explanation.source_name == pack.source.name
    assert explanation.reviewed == pack.source.reviewed

from __future__ import annotations

import json
import math
from pathlib import Path
from typing import Any

import pytest

from stratum_desktop.filter import (
    ATMOSPHERE_RULES,
    CANDIDATE_ATMOSPHERES,
    EXTENDED_ATMOSPHERES,
    MIN_TEMPERATURE,
)
from stratum_desktop.learning import load_seed
from stratum_desktop.rules import (
    PACK_SCHEMA_VERSION,
    RulePack,
    RulePackError,
    load_rule_pack,
    parse_rule_pack,
)

DATA = Path(__file__).resolve().parents[1] / "stratum_desktop" / "data"
PACK = DATA / "rule_pack.json"


def payload() -> dict[str, Any]:
    return json.loads(PACK.read_text(encoding="utf-8"))


@pytest.fixture(scope="module")
def pack() -> RulePack:
    return load_rule_pack()


def test_the_bundled_pack_loads(pack: RulePack) -> None:
    assert pack.schema_version == PACK_SCHEMA_VERSION
    assert pack.pack_id == "stratum-tectonicas"
    assert pack.species == "Stratum Tectonicas"
    assert pack.version
    assert len(pack.rules) == 6
    assert len({rule.id for rule in pack.rules}) == 6


def test_provenance_names_the_review_and_the_source(pack: RulePack) -> None:
    assert pack.source.reference == "docs/srvsurvey-review.md"
    assert pack.source.reviewed == "2026-11-17"
    assert "SrvSurvey" in pack.source.name
    assert "SrvSurvey" in pack.source.url


def test_default_rules_are_the_three_gated_atmospheres(pack: RulePack) -> None:
    assert {rule.atmosphere for rule in pack.default_rules} == set(
        CANDIDATE_ATMOSPHERES
    )
    assert {rule.atmosphere for rule in pack.optional_rules} == {
        "Thin Carbon dioxide rich",
        "Thin Oxygen",
        "Thin Water",
    }
    assert all(not rule.enabled_by_default for rule in pack.optional_rules)


def test_branch_hits_are_pinned_to_the_review(pack: RulePack) -> None:
    hits = {rule.id: rule.hits for rule in pack.rules}
    assert hits == {
        "ammonia": 20_586,
        "carbon-dioxide": 27_811,
        "carbon-dioxide-rich": 724,
        "oxygen": 334,
        "sulphur-dioxide": 29_993,
        "water": 1_060,
    }


@pytest.mark.parametrize("atmosphere", CANDIDATE_ATMOSPHERES)
def test_default_bounds_match_the_gate(
    pack: RulePack, atmosphere: str
) -> None:
    rule = pack.rules_for_atmosphere(atmosphere)[0]
    gate = ATMOSPHERE_RULES[atmosphere]
    gravity = rule.bound("gravity")
    temperature = rule.bound("temperature")
    pressure = rule.bound("pressure")
    assert gravity is not None
    assert temperature is not None
    assert pressure is not None
    assert gravity.minimum == pytest.approx(gate.min_gravity)
    assert gravity.maximum == pytest.approx(gate.max_gravity)
    assert temperature.minimum == pytest.approx(MIN_TEMPERATURE)
    assert temperature.min_inclusive is False
    assert temperature.maximum == pytest.approx(gate.max_temperature)
    assert pressure.maximum == pytest.approx(gate.max_pressure)
    assert pressure.max_inclusive is False


@pytest.mark.parametrize("atmosphere", EXTENDED_ATMOSPHERES)
def test_optional_bounds_match_the_gate(
    pack: RulePack, atmosphere: str
) -> None:
    rule = pack.rules_for_atmosphere(atmosphere, include_optional=True)[0]
    gate = ATMOSPHERE_RULES[atmosphere]
    gravity = rule.bound("gravity")
    temperature = rule.bound("temperature")
    pressure = rule.bound("pressure")
    assert temperature is not None
    assert temperature.minimum == pytest.approx(gate.min_temperature)
    assert temperature.min_inclusive is gate.min_temperature_inclusive
    if temperature.maximum is None:
        assert math.isinf(gate.max_temperature)
    else:
        assert temperature.maximum == pytest.approx(gate.max_temperature)
    if gravity is None:
        # No source bound: the gate must not invent one.
        assert gate.min_gravity == pytest.approx(0.0)
        assert math.isinf(gate.max_gravity)
    else:
        expected_min = 0.0 if gravity.minimum is None else gravity.minimum
        assert gate.min_gravity == pytest.approx(expected_min)
        if gravity.maximum is None:
            assert math.isinf(gate.max_gravity)
        else:
            assert gate.max_gravity == pytest.approx(gravity.maximum)
    if pressure is None:
        assert gate.min_pressure == pytest.approx(0.0)
        assert math.isinf(gate.max_pressure)
    else:
        expected_min = 0.0 if pressure.minimum is None else pressure.minimum
        assert gate.min_pressure == pytest.approx(expected_min)
        assert gate.max_pressure == pytest.approx(pressure.maximum)
        assert pressure.max_inclusive is False


def test_matches_uses_the_numeric_window(pack: RulePack) -> None:
    ammonia = pack.rule("ammonia")
    assert ammonia is not None
    assert ammonia.matches(
        atmosphere="Thin Ammonia",
        gravity=0.30,
        temperature=170.0,
        pressure=0.005,
    )
    assert not ammonia.matches(
        atmosphere="Thin Ammonia",
        gravity=0.30,
        temperature=230.0,
        pressure=0.005,
    )
    assert not ammonia.matches(
        atmosphere="Thin Ammonia",
        gravity=0.50,
        temperature=170.0,
        pressure=0.005,
    )
    assert not ammonia.matches(
        atmosphere="Thin Carbon dioxide",
        gravity=0.30,
        temperature=170.0,
        pressure=0.005,
    )
    assert not ammonia.matches(
        atmosphere="Thin Ammonia",
        gravity=None,
        temperature=170.0,
        pressure=0.005,
    )


def test_atmosphere_and_subtype_are_case_insensitive(pack: RulePack) -> None:
    dioxide = pack.rule("carbon-dioxide")
    assert dioxide is not None
    assert dioxide.matches(
        atmosphere="thin carbon DIOXIDE",
        gravity=0.20,
        temperature=180.0,
        pressure=0.030,
        subtype="high_metal_content_world",
    )
    assert not dioxide.matches(
        atmosphere="Thin Carbon dioxide",
        gravity=0.20,
        temperature=180.0,
        pressure=0.030,
        subtype="Rocky body",
    )


def test_every_seed_body_matches_a_default_rule(pack: RulePack) -> None:
    seed = load_seed()
    assert len(seed) == 204
    for body in seed:
        assert pack.matching(
            atmosphere=body.atmosphere,
            gravity=body.gravity,
            temperature=body.temperature,
            pressure=body.pressure,
            subtype=body.subtype,
        ), body.name


def test_optional_rules_are_opt_in(pack: RulePack) -> None:
    water = pack.rule("water")
    assert water is not None
    window: dict[str, Any] = {
        "atmosphere": "Thin Water",
        "gravity": 0.80,
        "temperature": 400.0,
        "pressure": 0.20,
    }
    assert pack.matching(**window) == ()
    assert [rule.id for rule in pack.matching(**window, include_optional=True)] == [
        "water"
    ]
    assert water.composition_any[0][0].gas == "H2O"


def test_lookup_helpers(pack: RulePack) -> None:
    assert pack.rule("oxygen") is not None
    assert pack.rule("nope") is None
    assert [rule.id for rule in pack.rules_for_atmosphere("THIN WATER", include_optional=True)] == [
        "water"
    ]
    assert pack.rules_for_atmosphere("Thin Water") == ()


def test_newer_schema_is_refused() -> None:
    data = payload()
    data["schema_version"] = PACK_SCHEMA_VERSION + 1
    with pytest.raises(RulePackError, match="schema_version"):
        parse_rule_pack(data)


def test_misspelled_field_is_refused() -> None:
    data = payload()
    data["rules"][0]["bounds"][0]["field"] = "temprature"
    with pytest.raises(RulePackError, match="temprature"):
        parse_rule_pack(data)


def test_unknown_rule_key_is_refused() -> None:
    data = payload()
    data["rules"][0]["temprature"] = 170
    with pytest.raises(RulePackError, match="неизвестные поля"):
        parse_rule_pack(data)


def test_duplicate_rule_id_is_refused() -> None:
    data = payload()
    data["rules"][1]["id"] = data["rules"][0]["id"]
    with pytest.raises(RulePackError, match="повторяющиеся id"):
        parse_rule_pack(data)


def test_inverted_range_is_refused() -> None:
    data = payload()
    data["rules"][0]["bounds"][0]["min"] = 500
    with pytest.raises(RulePackError, match="больше верхнего"):
        parse_rule_pack(data)


def test_bound_without_limits_is_refused() -> None:
    data = payload()
    data["rules"][0]["bounds"][0].pop("min")
    data["rules"][0]["bounds"][0].pop("max")
    with pytest.raises(RulePackError, match="предел"):
        parse_rule_pack(data)


def test_missing_file_is_reported(tmp_path: Path) -> None:
    with pytest.raises(RulePackError, match="не прочитан"):
        load_rule_pack(tmp_path / "absent.json")


def test_broken_json_is_reported(tmp_path: Path) -> None:
    path = tmp_path / "pack.json"
    path.write_text("{not json", encoding="utf-8")
    with pytest.raises(RulePackError, match="JSON"):
        load_rule_pack(path)

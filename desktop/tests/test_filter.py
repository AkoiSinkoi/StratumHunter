from __future__ import annotations

import json
from pathlib import Path

import pytest

from stratum_desktop.filter import (
    ATMOSPHERE_RULES,
    is_candidate,
    normalise_atmosphere,
    rule_for,
    tier,
)


@pytest.mark.parametrize(
    ("atmosphere", "temperature", "gravity", "pressure", "expected"),
    [
        # Ammonia: 165..176.7 K, 0.05..0.376 g, P < 0.0133.
        ("Thin Ammonia", 170.0, 0.30, 0.005, True),
        ("Thin Ammonia", 230.0, 0.30, 0.030, False),
        ("Thin Ammonia", 170.0, 0.50, 0.005, False),
        ("Thin Ammonia", 170.0, 0.30, 0.020, False),
        # Carbon dioxide: 165..430 K, g <= 0.61, P < 0.10.
        ("Thin Carbon dioxide", 400.0, 0.50, 0.050, True),
        ("Thin Carbon dioxide", 440.0, 0.50, 0.050, False),
        ("Thin Carbon dioxide", 170.0, 0.70, 0.050, False),
        ("Thin Carbon dioxide", 180.0, 0.20, 0.100, False),
        # Sulphur dioxide: 165..450 K, 0.28..0.62 g, P < 0.10.
        ("Thin Sulphur dioxide", 400.0, 0.40, 0.050, True),
        ("Thin Sulphur dioxide", 170.0, 0.20, 0.050, False),
        ("Thin Sulphur dioxide", 170.0, 0.65, 0.050, False),
        ("Thin Sulphur dioxide", 460.0, 0.40, 0.050, False),
        # Not a branch, not a HMC, or missing values.
        ("Thick Carbon dioxide", 180.0, 0.20, 0.030, False),
        ("Thin Ammonia", 170.0, 0.30, 0.005, True),
    ],
)
def test_branch_gate(
    atmosphere: str,
    temperature: float,
    gravity: float,
    pressure: float,
    expected: bool,
) -> None:
    assert (
        is_candidate(
            atmosphere=atmosphere,
            temperature=temperature,
            gravity=gravity,
            pressure=pressure,
        )
        is expected
    )


def test_non_hmc_is_rejected() -> None:
    assert not is_candidate(
        atmosphere="Thin Carbon dioxide",
        temperature=180.0,
        gravity=0.20,
        pressure=0.030,
        subtype="Rocky body",
    )


def test_missing_values_are_rejected() -> None:
    assert not is_candidate(
        atmosphere="Thin Carbon dioxide",
        temperature=None,
        gravity=0.20,
        pressure=0.030,
    )
    assert not is_candidate(
        atmosphere="Thin Carbon dioxide",
        temperature=180.0,
        gravity=None,
        pressure=0.030,
    )
    assert not is_candidate(
        atmosphere="Thin Carbon dioxide",
        temperature=180.0,
        gravity=0.20,
        pressure=None,
    )


def test_unknown_atmosphere_is_rejected() -> None:
    assert not is_candidate(
        atmosphere="Thin Oxygen",
        temperature=180.0,
        gravity=0.20,
        pressure=0.030,
    )


def test_atmosphere_names_are_case_insensitive() -> None:
    assert normalise_atmosphere("Thin Carbon Dioxide") == "Thin Carbon dioxide"
    assert normalise_atmosphere("thin ammonia") == "Thin Ammonia"
    assert rule_for("THIN SULPHUR DIOXIDE") is ATMOSPHERE_RULES["Thin Sulphur dioxide"]


@pytest.mark.parametrize(
    ("atmosphere", "temperature", "gravity", "pressure", "expected"),
    [
        ("Thin Ammonia", 170.0, 0.30, 0.005, "high"),
        ("Thin Ammonia", 176.5, 0.36, 0.005, "high"),
        ("Thin Ammonia", 176.8, 0.30, 0.005, "none"),
        ("Thin Carbon dioxide", 190.0, 0.20, 0.030, "high"),
        ("Thin Carbon dioxide", 250.0, 0.20, 0.030, "standard"),
        ("Thin Carbon dioxide", 180.0, 0.20, 0.000, "standard"),
        ("Thin Sulphur dioxide", 190.0, 0.30, 0.050, "high"),
        ("Thin Sulphur dioxide", 190.0, 0.50, 0.050, "standard"),
        ("Thin Sulphur dioxide", 170.0, 0.20, 0.050, "none"),
        ("Thick Carbon dioxide", 180.0, 0.20, 0.030, "none"),
    ],
)
def test_tier_respects_the_branch(
    atmosphere: str,
    temperature: float,
    gravity: float,
    pressure: float,
    expected: str,
) -> None:
    assert (
        tier(
            atmosphere=atmosphere,
            temperature=temperature,
            gravity=gravity,
            pressure=pressure,
        )
        == expected
    )


def test_all_seed_finds_pass_the_branch_gate() -> None:
    seed = (
        Path(__file__).resolve().parents[1]
        / "stratum_desktop"
        / "data"
        / "seed_positives.jsonl"
    )
    rows = [
        json.loads(line)
        for line in seed.read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]

    assert len(rows) == 204
    for row in rows:
        assert is_candidate(
            atmosphere=row["atmosphere"],
            temperature=row["temperature"],
            gravity=row["gravity"],
            pressure=row["pressure"],
            subtype=row.get("subtype"),
        ), row["name"]

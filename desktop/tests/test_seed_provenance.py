from __future__ import annotations

import hashlib
import json
from pathlib import Path
from typing import Any

from stratum_desktop.filter import is_candidate
from stratum_desktop.learning import load_seed

DATA = Path(__file__).resolve().parents[1] / "stratum_desktop" / "data"
SEED = DATA / "seed_positives.jsonl"
PROVENANCE = DATA / "seed_provenance.json"


def rows() -> list[dict[str, Any]]:
    return [
        json.loads(line)
        for line in SEED.read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]


def provenance() -> dict[str, Any]:
    return json.loads(PROVENANCE.read_text(encoding="utf-8"))


def test_the_shipped_count_is_pinned() -> None:
    payload = provenance()

    assert len(rows()) == 204
    assert payload["rows"] == 204
    assert len(load_seed()) == 204
    assert payload["source"]["raw_confirmed_finds"] - payload["delta"]["count"] == 204


def test_the_hash_matches_the_normalised_file() -> None:
    payload = provenance()
    normalised = SEED.read_bytes().replace(b"\r\n", b"\n")

    assert hashlib.sha256(normalised).hexdigest() == payload["sha256"]


def test_bodies_and_systems_are_unique() -> None:
    payload = provenance()
    records = rows()

    assert len({row["id64"] for row in records}) == payload["unique_bodies"]
    assert len({row["system_id64"] for row in records}) == payload["systems"]


def test_every_seed_body_is_a_landable_hmc_inside_the_gate() -> None:
    for row in rows():
        assert row["subtype"] == "High metal content world", row["name"]
        assert row["is_landable"] is True, row["name"]
        assert is_candidate(
            atmosphere=row["atmosphere"],
            temperature=row["temperature"],
            gravity=row["gravity"],
            pressure=row["pressure"],
            subtype=row["subtype"],
        ), row["name"]

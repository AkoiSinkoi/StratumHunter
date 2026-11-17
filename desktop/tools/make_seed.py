"""Build ``stratum_desktop/data/seed_positives.jsonl`` from a finds dataset.

The desktop app needs a positive class from the first launch, otherwise a
logistic fit has nothing to separate.  The project's raw dataset has 208
confirmed finds (landable HMC worlds whose reported biology includes Stratum);
this script copies their pre-trip fields into the bundled seed file.

The shipped file has 204 rows, not 208: the filters below drop four raw
records (a repeated body name, a non-HMC subtype, or a missing id/system/
gravity/temperature).  ``seed_provenance.json`` records the counts, hash and
explanation; ``docs/seed-provenance.md`` is the human-readable audit trail.
204 is the authoritative denominator for the desktop app.

Usage::

    python tools/make_seed.py path/to/bodies.jsonl

The input is a JSONL where each line is either a Spansh body record (with
``genuses``) or ``{"record": {...}}``.  Bodies without a Stratum genus are
skipped: absence of a genus is *not* a verified negative.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any

FIELDS = (
    "id64",
    "system_id64",
    "name",
    "subtype",
    "atmosphere",
    "gravity",
    "temperature",
    "pressure",
    "is_landable",
    "distance_to_arrival",
    "radius",
    "earth_masses",
    "volcanism",
    "tidally_locked",
    "terraformable",
    "semi_major_axis",
)


def convert(record: dict[str, Any]) -> dict[str, Any] | None:
    genuses = record.get("genuses") or []
    names = {
        str(item.get("name"))
        for item in genuses
        if isinstance(item, dict) and item.get("name")
    }
    if "Stratum" not in names:
        return None
    if str(record.get("subtype") or "") != "High metal content world":
        return None
    payload: dict[str, Any] = {
        "id64": record.get("id64"),
        "system_id64": record.get("system_id64"),
        "name": record.get("name"),
        "subtype": record.get("subtype"),
        "atmosphere": record.get("atmosphere") or "",
        "gravity": record.get("gravity"),
        "temperature": record.get("surface_temperature"),
        "pressure": record.get("surface_pressure"),
        "is_landable": bool(record.get("is_landable")),
        "distance_to_arrival": record.get("distance_to_arrival"),
        "radius": record.get("radius"),
        "earth_masses": record.get("earth_masses"),
        "volcanism": record.get("volcanism_type"),
        "tidally_locked": record.get("is_rotational_period_tidally_locked"),
        "terraformable": str(record.get("terraforming_state") or "").strip()
        == "Terraformable",
        "semi_major_axis": record.get("semi_major_axis"),
    }
    if payload["id64"] is None or payload["system_id64"] is None:
        return None
    if payload["gravity"] is None or payload["temperature"] is None:
        return None
    return {key: payload[key] for key in FIELDS}


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source", type=Path)
    parser.add_argument(
        "--target",
        type=Path,
        default=Path(__file__).resolve().parent.parent
        / "stratum_desktop"
        / "data"
        / "seed_positives.jsonl",
    )
    args = parser.parse_args(argv)

    rows: list[dict[str, object]] = []
    seen: set[str] = set()
    with args.source.open("r", encoding="utf-8-sig") as handle:
        for line in handle:
            line = line.strip()
            if not line:
                continue
            payload = json.loads(line)
            record = payload.get("record") if isinstance(payload, dict) else None
            if not isinstance(record, dict):
                record = payload
            converted = convert(record)
            if converted is None:
                continue
            key = str(converted["name"]).casefold()
            if key in seen:
                continue
            seen.add(key)
            rows.append(converted)

    args.target.parent.mkdir(parents=True, exist_ok=True)
    with args.target.open("w", encoding="utf-8", newline="\n") as handle:
        for row in rows:
            handle.write(json.dumps(row, ensure_ascii=False) + "\n")
    print(f"written {len(rows)} bodies to {args.target}")
    if not rows:
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))

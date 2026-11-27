"""Mine genus-level labels for HMC worlds from the public Spansh API.

ADR-0003 explains why: the learning loop is blocked on live labels, while
Spansh already publishes the DSS genus list of every body another commander
scanned.  A non-empty ``genuses`` is a completed DSS, so the list is evidence:
``Stratum`` present means the genus is there, ``Stratum`` absent means it is
not.  A body without ``genuses`` has no DSS evidence and is skipped -- absence
of data is not a negative.

The tool walks rings around a reference system, keeps every HMC landable body
that carries a genus list, and writes one JSONL row per body with the planet
fields the model consumes plus ``label``, ``observed_at`` and the region.

Usage::

    python tools/mine_spansh_labels.py --out ../desktop/stratum_desktop/data/spansh_genus_labels.jsonl

The corpus is bootstrap data, not ground truth: it is genus-level (eight
Stratum species are indistinguishable), and players DSS what interests them,
so the sample is biased.  Both facts are recorded in the provenance file.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import sys
import time
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import httpx

BASE_URL = "https://spansh.co.uk/api"
SEARCH_PAGE_SIZE = 500
#: Spansh refuses pages at or past this ceiling instead of serving them.
SEARCH_MAX_RESULTS = 10_000
HMC_SUBTYPE = "High metal content world"
TARGET_GENUS = "Stratum"
USER_AGENT = "StratumHunterLabels/0.1"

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


def _number(value: Any) -> float | None:
    if isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        return float(value)
    return None


def _text(value: Any) -> str:
    return "" if value is None else str(value)


def genus_names(record: dict[str, Any]) -> set[str]:
    """The genus names Spansh reported for one body, casefolded."""
    genuses = record.get("genuses") or []
    if not isinstance(genuses, list):
        return set()
    return {
        _text(item.get("name")).strip().casefold()
        for item in genuses
        if isinstance(item, dict) and _text(item.get("name")).strip()
    }


def convert(record: dict[str, Any]) -> dict[str, Any] | None:
    """One Spansh search row to one corpus row, or ``None`` when unusable.

    ``None`` covers three different things on purpose: no DSS evidence, a
    missing identity, and an incomplete planet envelope.  None of them is a
    negative label, so none of them may be written as one.
    """
    names = genus_names(record)
    if not names:
        return None
    if str(record.get("subtype") or "") != HMC_SUBTYPE:
        return None
    id64 = record.get("id64")
    system_id64 = record.get("system_id64")
    if id64 is None or system_id64 is None:
        return None
    gravity = _number(record.get("gravity"))
    temperature = _number(record.get("surface_temperature"))
    pressure = _number(record.get("surface_pressure"))
    if gravity is None or temperature is None or pressure is None:
        return None
    observed_at = (
        _text(record.get("signals_updated_at"))
        or _text(record.get("updated_at"))
    )
    payload: dict[str, Any] = {
        "id64": int(id64),
        "system_id64": int(system_id64),
        "name": _text(record.get("name")),
        "subtype": HMC_SUBTYPE,
        "atmosphere": _text(record.get("atmosphere")),
        "gravity": gravity,
        "temperature": temperature,
        "pressure": pressure,
        "is_landable": bool(record.get("is_landable")),
        "distance_to_arrival": _number(record.get("distance_to_arrival")),
        "radius": _number(record.get("radius")),
        "earth_masses": _number(record.get("earth_masses")),
        "volcanism": _text(record.get("volcanism_type")) or None,
        "tidally_locked": record.get("is_rotational_period_tidally_locked"),
        "terraformable": _text(record.get("terraforming_state")).strip()
        == "Terraformable",
        "semi_major_axis": _number(record.get("semi_major_axis")),
        "label": 1 if TARGET_GENUS.casefold() in names else 0,
        "observed_at": observed_at,
        "system_region": _text(record.get("system_region")),
    }
    return {key: payload[key] for key in (*FIELDS, "label", "observed_at", "system_region")}


def _request(
    client: httpx.Client, reference: str, radius: float, page: int
) -> list[dict[str, Any]]:
    query = {
        "size": SEARCH_PAGE_SIZE,
        "page": page,
        "reference_system": reference,
        "filters": {
            "distance": {"max": f"{radius:.2f}"},
            "subtype": {"value": [HMC_SUBTYPE], "comparison": "in"},
            "is_landable": {"value": True},
        },
        "sort": [{"distance": {"direction": "asc"}}],
    }
    response = client.post(f"{BASE_URL}/bodies/search", json=query)
    response.raise_for_status()
    payload = response.json()
    rows = payload.get("results") if isinstance(payload, dict) else None
    return rows if isinstance(rows, list) else []


def mine(
    references: list[str],
    *,
    radius: float,
    step: float,
    max_pages: int,
    pause: float,
) -> dict[int, dict[str, Any]]:
    """Walk expanding rings around every reference and collect labelled bodies.

    Several references give the corpus geographic spread: one bubble produces a
    sample dominated by "the commander went there and found Stratum", which
    raises the base rate far above the galaxy average and makes the
    calibration gate noisy.
    """
    found: dict[int, dict[str, Any]] = {}
    page_cap = SEARCH_MAX_RESULTS // SEARCH_PAGE_SIZE
    with httpx.Client(
        timeout=90.0, headers={"User-Agent": USER_AGENT}
    ) as client:
        for reference in references:
            ring = step
            while ring <= radius + 1e-9:
                for page in range(min(max_pages, page_cap)):
                    rows = _request(client, reference, ring, page)
                    for row in rows:
                        converted = convert(row)
                        if converted is not None:
                            found[converted["id64"]] = converted
                    if len(rows) < SEARCH_PAGE_SIZE:
                        break
                    if pause:
                        time.sleep(pause)
                print(
                    f"{reference} ring {ring:.0f} ly: corpus rows so far {len(found)}",
                    file=sys.stderr,
                )
                ring += step
    return found


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--reference",
        action="append",
        dest="references",
        metavar="SYSTEM",
        help="reference system; repeat for a wider corpus (default: Sol)",
    )
    parser.add_argument("--radius", type=float, default=100.0)
    parser.add_argument("--step", type=float, default=20.0)
    parser.add_argument("--max-pages", type=int, default=12)
    parser.add_argument("--pause", type=float, default=0.2)
    parser.add_argument(
        "--out",
        type=Path,
        default=Path(__file__).resolve().parent.parent
        / "stratum_desktop"
        / "data"
        / "spansh_genus_labels.jsonl",
    )
    args = parser.parse_args(argv)

    if args.step <= 0 or args.radius <= 0:
        parser.error("--step and --radius must be positive")

    rows = mine(
        args.references or ["Sol"],
        radius=args.radius,
        step=args.step,
        max_pages=args.max_pages,
        pause=args.pause,
    )
    ordered = sorted(rows.values(), key=lambda item: (item["system_id64"], item["id64"]))

    args.out.parent.mkdir(parents=True, exist_ok=True)
    body = "".join(
        json.dumps(row, ensure_ascii=False, sort_keys=True) + "\n" for row in ordered
    )
    args.out.write_text(body, encoding="utf-8", newline="\n")

    positives = sum(row["label"] for row in ordered)
    provenance = {
        "version": 1,
        "file": args.out.name,
        "generated_at": datetime.now(UTC).isoformat(timespec="seconds"),
        "rows": len(ordered),
        "positives": positives,
        "negatives": len(ordered) - positives,
        "systems": len({row["system_id64"] for row in ordered}),
        "sha256": hashlib.sha256(body.encode("utf-8")).hexdigest(),
        "reference": args.references or ["Sol"],
        "radius_ly": args.radius,
        "step_ly": args.step,
        "genus": TARGET_GENUS,
        "source": {
            "name": "Spansh public API",
            "endpoint": f"{BASE_URL}/bodies/search",
            "filter": "non-empty genuses (completed DSS), HMC landable worlds",
        },
        "limits": [
            "genus level: the eight Stratum species are indistinguishable",
            "no DSS completion flag exists; a non-empty genus list is the evidence",
            "players DSS what interests them, so the sample is biased",
        ],
    }
    provenance_path = args.out.with_suffix(".provenance.json")
    provenance_path.write_text(
        json.dumps(provenance, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
        newline="\n",
    )

    print(
        f"written {len(ordered)} rows "
        f"({positives} positive / {provenance['negatives']} negative, "
        f"{provenance['systems']} systems) to {args.out}"
    )
    print(f"provenance: {provenance_path}")
    return 0 if ordered else 1


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))

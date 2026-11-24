"""Audit the data behind the route-accuracy stages.

This is deliberately read-only.  It answers three questions with numbers:

* does every confirmed seed positive still pass the hard candidate gate;
* how far above the observed Stratum envelope does the gate still reach;
* are there local feedback labels and a time holdout, or are stages B--D
  blocked by missing data?

The output is both printed and written as ``docs/route-accuracy-facts.js`` so
the status page can show a fresh audit instead of a hand-written claim.
"""

from __future__ import annotations

import argparse
import json
import subprocess
import sys
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

DESKTOP_ROOT = Path(__file__).resolve().parents[1]
REPO_ROOT = DESKTOP_ROOT.parent
if str(DESKTOP_ROOT) not in sys.path:
    sys.path.insert(0, str(DESKTOP_ROOT))

from stratum_desktop.filter import HMC_SUBTYPE, is_candidate
from stratum_desktop.feedback import FeedbackStore
from stratum_desktop.labeling import label_history
from stratum_desktop.learning import load_seed, seed_envelope_summary
from stratum_desktop.model import (
    CALIBRATION_MIN_POSITIVES,
    CALIBRATION_MIN_ROWS,
    MIN_NEGATIVES,
    MIN_POSITIVES,
)
from stratum_desktop.publication import build_feedback_dataset, holdout_readiness
from stratum_desktop.settings import default_data_directory
from stratum_desktop.state import AppPaths


def _git_head() -> str:
    try:
        result = subprocess.run(
            ["git", "-C", str(REPO_ROOT), "rev-parse", "--short", "HEAD"],
            check=True,
            capture_output=True,
            text=True,
            timeout=10,
        )
    except (OSError, subprocess.SubprocessError):
        return "unknown"
    return result.stdout.strip() or "unknown"


def _git_dirty() -> bool:
    try:
        result = subprocess.run(
            ["git", "-C", str(REPO_ROOT), "status", "--porcelain"],
            check=True,
            capture_output=True,
            text=True,
            timeout=10,
        )
    except (OSError, subprocess.SubprocessError):
        return False
    return bool(result.stdout.strip())


def seed_audit() -> dict[str, Any]:
    bodies = load_seed()
    summary = seed_envelope_summary(bodies)
    failed: list[dict[str, Any]] = []
    for body in bodies:
        if is_candidate(
            atmosphere=body.atmosphere,
            gravity=body.gravity,
            temperature=body.temperature,
            pressure=body.pressure,
            subtype=body.subtype or HMC_SUBTYPE,
        ):
            continue
        failed.append(
            {
                "name": body.name,
                "atmosphere": body.atmosphere,
                "temperature": body.temperature,
                "gravity": body.gravity,
                "pressure": body.pressure,
                "subtype": body.subtype,
            }
        )
    return {
        "total": summary.total,
        "passed": len(bodies) - len(failed),
        "failed": failed,
        "pass_rate": (len(bodies) - len(failed)) / len(bodies) if bodies else 0.0,
        "max_temperature": summary.max_temperature,
        "above_soft_ceiling": summary.above_soft_ceiling,
        "soft_ceiling": summary.soft_ceiling,
        "envelopes": summary.envelopes,
    }


def feedback_audit() -> dict[str, Any]:
    paths = AppPaths(default_data_directory())
    store = FeedbackStore(paths.feedback)
    history = store.load()
    labels = label_history(history)
    dataset = build_feedback_dataset(history)
    readiness = holdout_readiness(dataset.rows)
    counts = labels.counts
    positives = int(counts.get("positive", 0))
    negatives = int(counts.get("negative", 0))
    return {
        "exists": paths.feedback.is_file(),
        "path": str(paths.feedback),
        "warnings": list(store.warnings),
        "label_counts": dict(sorted(counts.items())),
        "labels": {
            "total": len(labels.labels),
            "positive": positives,
            "negative": negatives,
            "effective_sample": min(positives, negatives),
        },
        "coverage": labels.coverage,
        "dataset": {
            "rows": dataset.used,
            "positives": dataset.positives,
            "negatives": dataset.negatives,
            "systems": dataset.systems,
            "skipped": dataset.skipped,
        },
        "holdout": {
            "ready": readiness.ready,
            "total_rows": readiness.total_rows,
            "dated_rows": readiness.dated_rows,
            "systems": readiness.systems,
            "dated_systems": readiness.dated_systems,
            "positives": readiness.positives,
            "negatives": readiness.negatives,
            "missing": list(readiness.missing),
        },
    }


def build_facts() -> dict[str, Any]:
    seed = seed_audit()
    feedback = feedback_audit()
    positive_rows = int(feedback["dataset"]["positives"])
    negative_rows = int(feedback["dataset"]["negatives"])
    rows = int(feedback["dataset"]["rows"])
    model_ready = (
        positive_rows >= MIN_POSITIVES
        and negative_rows >= MIN_NEGATIVES
    )
    calibration_inputs_ready = (
        rows >= CALIBRATION_MIN_ROWS
        and positive_rows >= CALIBRATION_MIN_POSITIVES
    )
    return {
        "updated": datetime.now(UTC).isoformat(timespec="seconds"),
        "head": _git_head(),
        "dirty": _git_dirty(),
        "seed": seed,
        "feedback": feedback,
        "thresholds": {
            "model_positives": MIN_POSITIVES,
            "model_negatives": MIN_NEGATIVES,
            "calibration_rows": CALIBRATION_MIN_ROWS,
            "calibration_positives": CALIBRATION_MIN_POSITIVES,
            "holdout_systems": 4,
            "holdout_rows": 12,
        },
        "gates": {
            "stage_b_model_ready": model_ready,
            "stage_b_calibration_ready": calibration_inputs_ready,
            "stage_b_ready": model_ready and calibration_inputs_ready,
            "stage_c_ready": feedback["holdout"]["ready"],
            "stage_d_ready": False,
        },
    }


def _render_js(facts: dict[str, Any]) -> str:
    payload = json.dumps(facts, ensure_ascii=False, indent=2)
    return (
        "// Generated by desktop/tools/route_accuracy_report.py.\n"
        "// Read-only audit data for route-accuracy.html.\n"
        f"window.ROUTE_ACCURACY_FACTS = {payload};\n"
    )


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--output",
        type=Path,
        default=REPO_ROOT / "docs" / "route-accuracy-facts.js",
        help="JavaScript status-data file to write",
    )
    parser.add_argument(
        "--no-write",
        action="store_true",
        help="print the audit without updating the status page data",
    )
    args = parser.parse_args(argv)

    facts = build_facts()
    text = json.dumps(facts, ensure_ascii=False, indent=2)
    print(text)
    if not args.no_write:
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(_render_js(facts), encoding="utf-8")
        print(f"\nЗаписано: {args.output}", file=sys.stderr)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

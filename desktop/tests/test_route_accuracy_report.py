"""The seed replay is a real audit, not a decorative status line."""

from __future__ import annotations

import importlib.util
from pathlib import Path

REPORT = Path(__file__).resolve().parents[1] / "tools" / "route_accuracy_report.py"


def _report_module():
    spec = importlib.util.spec_from_file_location("route_accuracy_report", REPORT)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_seed_replay_keeps_every_confirmed_positive() -> None:
    audit = _report_module().seed_audit()

    assert audit["total"] == 204
    assert audit["passed"] == 204
    assert audit["failed"] == []
    assert audit["pass_rate"] == 1.0


def test_seed_replay_supports_the_soft_temperature_ceiling() -> None:
    audit = _report_module().seed_audit()

    assert audit["max_temperature"] < audit["soft_ceiling"]
    assert audit["above_soft_ceiling"] == 0
    assert set(audit["envelopes"]) == {
        "Thin Ammonia",
        "Thin Carbon dioxide",
        "Thin Sulphur dioxide",
    }

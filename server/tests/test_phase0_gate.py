"""Tests for the phase 0 gate helpers."""

from __future__ import annotations

from scripts.phase0_gate import LatencyResult, build_probes


def test_p95_uses_sorted_samples() -> None:
    result = LatencyResult(
        endpoint="/health",
        samples=[0.001, 0.002, 0.003, 0.004, 0.005] * 4,
    )
    assert result.median_ms == 3.0
    assert result.p95_ms == 5.0
    assert result.max_ms == 5.0


def test_p95_ignores_sample_order() -> None:
    ordered = LatencyResult(endpoint="/a", samples=[0.01, 0.02, 0.03])
    shuffled = LatencyResult(endpoint="/a", samples=[0.03, 0.01, 0.02])
    assert ordered.p95_ms == shuffled.p95_ms


def test_build_probes_without_system_ids() -> None:
    probes = build_probes(())
    assert "/health" in probes
    assert any(probe.startswith("/systems?") for probe in probes)
    assert not any(probe.startswith("/candidates") for probe in probes)


def test_build_probes_with_system_ids() -> None:
    probes = build_probes((1, 2, 3))
    candidates = next(probe for probe in probes if probe.startswith("/candidates"))
    assert "system_ids=1,2,3" in candidates
    assert any(probe.startswith("/bodies?system_id64=1") for probe in probes)

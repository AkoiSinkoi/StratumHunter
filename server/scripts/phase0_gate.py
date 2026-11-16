"""Phase 0 acceptance gate for Stratum Hunter.

The gate has two hard requirements from the project plan:

* API latency below 100 ms (we check the 95th percentile);
* more than 100 Stratum candidate bodies in a real, loaded database.

The script measures both against a *running* service and a real PostgreSQL
database, so it must run on the deployment machine after the Spansh dumps are
loaded.  It never writes to the database.

Usage
-----
::

    python scripts/phase0_gate.py \
        --base-url http://127.0.0.1:8000 \
        --dsn "postgresql://stratum@localhost/stratum_hunter"

Run ``--help`` for the tuning knobs (sample count, percentiles, thresholds).

Exit code is 0 when the gate passes and 1 otherwise, so the script can be used
as a deployment smoke check in CI or a wrapper script.
"""

from __future__ import annotations

import argparse
import statistics
import sys
import time
from collections.abc import Sequence
from dataclasses import dataclass

import httpx

DEFAULT_THRESHOLD_MS = 100.0
DEFAULT_MIN_CANDIDATES = 100
DEFAULT_SAMPLES = 20
DEFAULT_WARMUP = 2


@dataclass(frozen=True, slots=True)
class LatencyResult:
    """Latency statistics for one endpoint probe."""

    endpoint: str
    samples: list[float]

    @property
    def median_ms(self) -> float:
        return statistics.median(self.samples) * 1000

    @property
    def p95_ms(self) -> float:
        ordered = sorted(self.samples)
        index = min(len(ordered) - 1, max(0, round(0.95 * (len(ordered) - 1))))
        return ordered[index] * 1000

    @property
    def max_ms(self) -> float:
        return max(self.samples) * 1000


@dataclass(frozen=True, slots=True)
class DatabaseStats:
    """Row counts used to decide whether the galaxy is actually loaded."""

    systems: int
    bodies: int
    candidates: int
    sample_system_ids: tuple[int, ...]


def fetch_database_stats(dsn: str, sample_size: int) -> DatabaseStats:
    import psycopg  # type: ignore[import-not-found]

    with psycopg.connect(dsn, autocommit=True) as conn:
        with conn.cursor() as cursor:
            cursor.execute("SELECT count(*) FROM systems")
            systems = int(cursor.fetchone()[0])
            cursor.execute("SELECT count(*) FROM bodies")
            bodies = int(cursor.fetchone()[0])
            cursor.execute("SELECT count(*) FROM v_stratum_candidates")
            candidates = int(cursor.fetchone()[0])
            cursor.execute(
                """
                SELECT system_id64
                FROM v_stratum_candidates
                GROUP BY system_id64
                ORDER BY count(*) DESC, system_id64
                LIMIT %s
                """,
                (sample_size,),
            )
            sample_ids = tuple(int(row[0]) for row in cursor.fetchall())
    return DatabaseStats(
        systems=systems,
        bodies=bodies,
        candidates=candidates,
        sample_system_ids=sample_ids,
    )


def measure(
    client: httpx.Client,
    endpoint: str,
    *,
    samples: int,
    warmup: int,
) -> LatencyResult:
    for _ in range(warmup):
        _ = client.get(endpoint)
    latencies: list[float] = []
    for _ in range(samples):
        started = time.perf_counter()
        response = client.get(endpoint)
        elapsed = time.perf_counter() - started
        response.raise_for_status()
        latencies.append(elapsed)
    return LatencyResult(endpoint=endpoint, samples=latencies)


def build_probes(system_ids: Sequence[int]) -> list[str]:
    probes = [
        "/health",
        "/systems?q=Sol&limit=20",
        "/systems?q=Col&limit=20",
    ]
    if system_ids:
        joined = ",".join(str(value) for value in system_ids)
        probes.append(f"/candidates?system_ids={joined}&limit=1000")
        probes.append(f"/bodies?system_id64={system_ids[0]}&limit=1000")
    return probes


def _print_table(results: Sequence[LatencyResult], threshold_ms: float) -> bool:
    print(f"{'endpoint':<52} {'median':>9} {'p95':>9} {'max':>9} {'verdict':>8}")
    print("-" * 92)
    passed = True
    for result in results:
        ok = result.p95_ms < threshold_ms
        passed = passed and ok
        verdict = "ok" if ok else "SLOW"
        print(
            f"{result.endpoint:<52} "
            f"{result.median_ms:>8.1f} "
            f"{result.p95_ms:>8.1f} "
            f"{result.max_ms:>8.1f} "
            f"{verdict:>8}"
        )
    return passed


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Verify the Stratum Hunter phase 0 performance and data gate."
    )
    parser.add_argument(
        "--base-url",
        default="http://127.0.0.1:8000",
        help="Running service root (default: http://127.0.0.1:8000).",
    )
    parser.add_argument(
        "--dsn",
        default=None,
        help="PostgreSQL DSN. Without it, only HTTP latency is measured.",
    )
    parser.add_argument(
        "--samples",
        type=int,
        default=DEFAULT_SAMPLES,
        help=f"Requests per endpoint (default: {DEFAULT_SAMPLES}).",
    )
    parser.add_argument(
        "--warmup",
        type=int,
        default=DEFAULT_WARMUP,
        help=f"Discarded warm-up requests per endpoint (default: {DEFAULT_WARMUP}).",
    )
    parser.add_argument(
        "--threshold-ms",
        type=float,
        default=DEFAULT_THRESHOLD_MS,
        help=f"Maximum allowed p95 latency in ms (default: {DEFAULT_THRESHOLD_MS}).",
    )
    parser.add_argument(
        "--min-candidates",
        type=int,
        default=DEFAULT_MIN_CANDIDATES,
        help=f"Minimum candidate bodies (default: {DEFAULT_MIN_CANDIDATES}).",
    )
    parser.add_argument(
        "--system-ids",
        default=None,
        help="Comma-separated system IDs to probe; otherwise taken from the DB.",
    )
    parser.add_argument(
        "--timeout",
        type=float,
        default=30.0,
        help="HTTP timeout in seconds (default: 30).",
    )
    args = parser.parse_args(argv)

    if args.samples <= 0:
        parser.error("--samples must be positive")

    db_stats: DatabaseStats | None = None
    if args.dsn:
        try:
            db_stats = fetch_database_stats(args.dsn, sample_size=3)
        except Exception as exc:  # noqa: BLE001 - reported as a gate failure
            print(f"FAIL: cannot read database stats: {exc}")
            return 1

    if args.system_ids:
        system_ids = tuple(
            int(token.strip())
            for token in args.system_ids.split(",")
            if token.strip()
        )
    else:
        system_ids = db_stats.sample_system_ids if db_stats else ()

    probes = build_probes(system_ids)

    data_ok = True
    if db_stats is not None:
        print(
            f"database: systems={db_stats.systems:,} "
            f"bodies={db_stats.bodies:,} "
            f"candidates={db_stats.candidates:,}"
        )
        data_ok = db_stats.candidates >= args.min_candidates
        print(
            f"candidate gate ({args.min_candidates}): "
            f"{'ok' if data_ok else 'FAIL'}"
        )
        print()

    try:
        with httpx.Client(base_url=args.base_url, timeout=args.timeout) as client:
            results = [
                measure(
                    client,
                    probe,
                    samples=args.samples,
                    warmup=args.warmup,
                )
                for probe in probes
            ]
    except httpx.HTTPError as exc:
        print(f"FAIL: HTTP probe error: {exc}")
        return 1

    print(f"latency gate (p95 < {args.threshold_ms:.0f} ms)")
    latency_ok = _print_table(results, args.threshold_ms)
    print()

    if latency_ok and data_ok:
        print("PASS: phase 0 gate satisfied")
        return 0
    print("FAIL: phase 0 gate not satisfied")
    return 1


if __name__ == "__main__":
    sys.exit(main())

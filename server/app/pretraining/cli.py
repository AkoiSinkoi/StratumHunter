r"""Command line entry point for the pre-training loop.

::

    python -m app.pretraining propose --distance-min 3000 --distance-max 3400 \
        --markdown docs/pretraining_batch_02.md
    python -m app.pretraining ingest --file flight_report.txt
    python -m app.pretraining ingest-journal "C:/Users/me/Saved Games/.../Elite Dangerous"
    python -m app.pretraining fit
    python -m app.pretraining stats
"""

from __future__ import annotations

import argparse
import sys
from datetime import UTC, datetime
from pathlib import Path

from app.pretraining import journal, propose, report, rules
from app.pretraining.models import CandidateRule, Observation
from app.pretraining.store import DEFAULT_PATH, ObservationStore


def _store(args: argparse.Namespace) -> ObservationStore:
    return ObservationStore(Path(args.store))


def _dedupe(observations: list[Observation]) -> list[Observation]:
    seen: dict[str, Observation] = {}
    for observation in observations:
        seen[observation.key] = observation
    return list(seen.values())


def cmd_propose(args: argparse.Namespace) -> int:
    rule = CandidateRule(
        min_gravity=args.min_gravity,
        max_gravity=args.max_gravity,
        min_temperature=args.min_temperature,
        max_temperature=args.max_temperature,
        max_pressure=args.max_pressure,
    )
    distance = (args.distance_min, args.distance_max)
    filters = propose.build_filters(rule, distance_ly=distance)
    search = propose.SpanshBodiesSearch(base_url=args.base_url)
    try:
        payloads = search.search(filters, pages=args.pages, page_size=args.page_size)
    finally:
        search.close()
    systems = propose.collect_systems(payloads, rule)
    batch = propose.select_batch(
        systems,
        count=args.count,
        radius_ly=args.radius,
        compact=not args.no_compact,
        max_arrival=args.max_arrival,
    )
    if not batch:
        print("No system matched the filter; widen the shell or the bands.")
        return 1
    markdown = propose.render_markdown(
        batch,
        rule=rule,
        distance_ly=distance,
        generated_at=datetime.now(UTC).strftime("%Y-%m-%d %H:%M UTC"),
    )
    if args.markdown:
        Path(args.markdown).write_text(markdown, encoding="utf-8")
        print(f"wrote {args.markdown}")
    if args.json:
        Path(args.json).write_text(propose.batch_to_json(batch), encoding="utf-8")
        print(f"wrote {args.json}")
    if not args.markdown and not args.json:
        print(markdown)
    return 0


def cmd_ingest(args: argparse.Namespace) -> int:
    observations = report.parse_report_file(args.file, source=args.source)
    store = _store(args)
    written = store.append(_dedupe(observations))
    stats = store.stats()
    print(f"parsed {len(observations)}, wrote {written}")
    print(
        f"store: {stats['total']} bodies, {stats['present']} present, "
        f"{stats['absent']} absent, {stats['systems']} systems"
    )
    return 0


def cmd_ingest_journal(args: argparse.Namespace) -> int:
    paths: list[Path] = []
    for entry in args.paths:
        path = Path(entry).expanduser()
        if path.is_dir():
            paths.extend(sorted(path.glob("Journal*.log")))
        elif path.exists():
            paths.append(path)
        else:
            print(f"skipping missing path: {path}", file=sys.stderr)
    observations = journal.iter_journal_observations(paths)
    if not observations:
        print("No in-scope bodies with a DSS scan were found.")
        return 1
    store = _store(args)
    written = store.append(_dedupe(observations))
    stats = store.stats()
    print(f"journal files: {len(paths)}; observations: {len(observations)}")
    print(f"wrote {written}")
    print(
        f"store: {stats['total']} bodies, {stats['present']} present, "
        f"{stats['absent']} absent, {stats['systems']} systems"
    )
    return 0


def cmd_fit(args: argparse.Namespace) -> int:
    observations = _store(args).load()
    if not observations:
        print("Store is empty; ingest a report or journal first.")
        return 1
    fit_report = rules.fit(
        observations,
        min_recall=args.min_recall,
        min_sample=args.min_sample,
    )
    print(fit_report.render())
    return 0


def cmd_stats(args: argparse.Namespace) -> int:
    store = _store(args)
    observations = store.load()
    stats = store.stats()
    print(
        f"{stats['total']} checked bodies in {stats['systems']} systems "
        f"({stats['present']} with Stratum, {stats['absent']} without)"
    )
    if not observations:
        return 0
    by_source: dict[str, int] = {}
    for observation in observations:
        by_source[observation.source] = by_source.get(observation.source, 0) + 1
    for source, count in sorted(by_source.items()):
        print(f"  {source}: {count}")
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="python -m app.pretraining",
        description="Pre-training loop: propose systems, ingest findings, refit.",
    )
    parser.add_argument(
        "--store",
        default=str(DEFAULT_PATH),
        help=f"observation log (default: {DEFAULT_PATH})",
    )
    subparsers = parser.add_subparsers(dest="command", required=True)

    propose_parser = subparsers.add_parser("propose", help="ask Spansh for a batch")
    propose_parser.add_argument("--base-url", default="https://spansh.co.uk/api")
    propose_parser.add_argument("--distance-min", type=float, default=3000.0)
    propose_parser.add_argument("--distance-max", type=float, default=3400.0)
    propose_parser.add_argument("--pages", type=int, default=25)
    propose_parser.add_argument("--page-size", type=int, default=100)
    propose_parser.add_argument("--count", type=int, default=10)
    propose_parser.add_argument("--radius", type=float, default=150.0)
    propose_parser.add_argument(
        "--max-arrival",
        type=float,
        default=5000.0,
        help="drop systems whose closest candidate is further than this (ls)",
    )
    propose_parser.add_argument("--no-compact", action="store_true")
    propose_parser.add_argument("--min-gravity", type=float, default=0.15)
    propose_parser.add_argument("--max-gravity", type=float, default=0.45)
    propose_parser.add_argument("--min-temperature", type=float, default=165.0)
    propose_parser.add_argument("--max-temperature", type=float, default=200.0)
    propose_parser.add_argument("--max-pressure", type=float, default=0.10)
    propose_parser.add_argument("--markdown", help="write the flight sheet here")
    propose_parser.add_argument("--json", help="write the batch as JSON here")
    propose_parser.set_defaults(func=cmd_propose)

    ingest_parser = subparsers.add_parser("ingest", help="add a pasted report")
    ingest_parser.add_argument("--file", required=True)
    ingest_parser.add_argument("--source", default="gaze")
    ingest_parser.set_defaults(func=cmd_ingest)

    journal_parser = subparsers.add_parser(
        "ingest-journal", help="add observations from journal files"
    )
    journal_parser.add_argument("paths", nargs="+")
    journal_parser.set_defaults(func=cmd_ingest_journal)

    fit_parser = subparsers.add_parser("fit", help="refit windows and print metrics")
    fit_parser.add_argument("--min-recall", type=float, default=0.90)
    fit_parser.add_argument("--min-sample", type=int, default=40)
    fit_parser.set_defaults(func=cmd_fit)

    stats_parser = subparsers.add_parser("stats", help="summarise the store")
    stats_parser.set_defaults(func=cmd_stats)

    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    return int(args.func(args))


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())

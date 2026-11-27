"""Train a model from the shipped Spansh genus corpus and publish it.

The in-app publication gate refuses this candidate: its ECE rises on the time
holdout, because the corpus ``observed_at`` is a Spansh update stamp and not a
scan time (see ADR-0003).  That refusal is correct and is not bypassed here.
This tool exists for one narrow, explicit purpose: produce a *model.json* so a
route can be computed by a learned scorer instead of the hand-written prior,
while recording that the model is bootstrap-grade.

What it does:

1. loads the seed positives and the mined genus corpus;
2. fits the ordinary logistic model on all of it;
3. writes ``model.json`` through ``ModelStore.publish`` with a reason that
   names the limitation;
4. prints the holdout numbers the in-app gate would have used, so the decision
   to use it stays informed.

Usage::

    python tools/train_bootstrap_model.py            # fit and publish
    python tools/train_bootstrap_model.py --dry-run  # fit and report only

The published model is not calibrated and is trained on genus-level labels
(Stratum, not Stratum Tectonicas).  Live ``ScanOrganic Analyse`` labels still
take priority: publishing a newer model from the app replaces this one.
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from stratum_desktop.learning import (  # noqa: E402
    corpus_training_rows,
    load_genus_corpus,
    load_seed,
    seed_training_rows,
)
from stratum_desktop.model import (  # noqa: E402
    PriorScorer,
    evaluate_rows,
    fit,
)
from stratum_desktop.publication import (  # noqa: E402
    evaluate_publication,
    split_time_holdout,
)
from stratum_desktop.settings import default_data_directory  # noqa: E402
from stratum_desktop.state import AppPaths, ModelStore  # noqa: E402


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--dry-run", action="store_true")
    parser.add_argument(
        "--data-dir",
        type=Path,
        default=None,
        help="profile directory (default: %%APPDATA%%\\StratumHunter)",
    )
    args = parser.parse_args(argv)

    seed_rows = seed_training_rows(load_seed())
    corpus_rows = corpus_training_rows(load_genus_corpus())
    rows = seed_rows + corpus_rows
    positives = sum(row.label for row in rows)
    print(f"rows: {len(rows)} (seed {len(seed_rows)}, corpus {len(corpus_rows)})")
    print(f"classes: +{positives} / -{len(rows) - positives}")

    split = split_time_holdout(rows)
    if split is not None:
        provisional = fit(list(split.train))
        if provisional.scorer is not None:
            candidate = evaluate_rows(provisional.scorer, split.test)
            prior = evaluate_rows(PriorScorer(), split.test)
            print(
                f"time holdout: candidate Brier {candidate.brier:.4f} / "
                f"AUC {candidate.auc:.3f} / ECE {candidate.ece:.4f}"
            )
            print(
                f"              prior     Brier {prior.brier:.4f} / "
                f"AUC {prior.auc:.3f} / ECE {prior.ece:.4f}"
            )

    outcome = evaluate_publication(rows, PriorScorer())
    print(f"\nin-app gate: {'would publish' if outcome.ok else 'would refuse'}")
    print(f"reason: {outcome.reason or '(accepted)'}")

    fitted = fit(rows)
    if fitted.scorer is None:
        print(f"\nfit failed: {fitted.reason}", file=sys.stderr)
        return 1
    metrics = fitted.metrics
    print(
        f"\nfitted: n+={metrics.n_positives} n-={metrics.n_negatives} "
        f"AUC={metrics.auc} Brier={metrics.brier}"
    )

    if args.dry_run:
        print("\ndry run: nothing written")
        return 0

    directory = args.data_dir or default_data_directory()
    paths = AppPaths(directory).ensure()
    store = ModelStore(paths.model)
    reason = (
        "bootstrap: обучено на родовом корпусе Spansh (род Stratum, не вид), "
        "гейт калибровки не пройден; см. docs/adr/0003"
    )
    saved = store.publish(
        fitted.scorer,
        dataset_hash=outcome.dataset_hash,
        reason=reason,
    )
    print(f"\npublished v{saved.version} to {paths.model}")
    print(f"reason: {saved.reason}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))

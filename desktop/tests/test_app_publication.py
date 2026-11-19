"""The app must stage a candidate first and publish only after a confirmation."""

from __future__ import annotations

import tkinter as tk
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest

from stratum_desktop import app as app_module
from stratum_desktop.app import StratumApp
from stratum_desktop.journal import JournalReadResult, JournalScan
from stratum_desktop.labeling import LabelReport
from stratum_desktop.model import FEATURE_NAMES, LogisticScorer
from stratum_desktop.publication import DatasetReport, PublicationOutcome


class QuietJournalReader:
    """Never touch ``Saved Games`` in a UI test."""

    def probe(self, directory: Any = None, *, force: bool = False) -> JournalScan:
        return JournalScan(path=Path("journal.log"), reload=False)

    def read(self, directory: Any = None, *, force: bool = False) -> JournalReadResult:
        return JournalReadResult(
            snapshot=None,
            changed=False,
            reloaded=False,
            bytes_read=0,
        )


@pytest.fixture()
def root() -> Iterator[tk.Tk]:
    try:
        window = tk.Tk()
    except tk.TclError as exc:
        pytest.skip(f"Tk недоступен: {exc}")
    window.withdraw()
    try:
        yield window
    finally:
        window.destroy()


def test_learning_only_stages_a_candidate_and_apply_confirms(
    root: tk.Tk, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """The first action stages a candidate; only "yes" writes model.json."""
    monkeypatch.setenv("STRATUM_DATA_DIR", str(tmp_path))
    app = StratumApp(
        root,
        service_checker=lambda **_kwargs: (),
        journal_reader=QuietJournalReader(),
    )
    scorer = LogisticScorer(weights=(0.0,) * len(FEATURE_NAMES))
    outcome = PublicationOutcome(
        scorer=scorer,
        reason="holdout пройден",
        dataset_hash="dataset-hash",
    )
    dataset = DatasetReport()
    shown: list[tuple[Any, ...]] = []
    warnings: list[tuple[Any, ...]] = []

    monkeypatch.setattr(app.route_tab, "entries", lambda: [])
    monkeypatch.setattr(app, "results", [object()])
    monkeypatch.setattr(
        app, "_learning_dataset", lambda: ([], dataset, LabelReport())
    )
    monkeypatch.setattr(
        app_module,
        "evaluate_publication",
        lambda _rows, _scorer, **_kwargs: outcome,
    )
    monkeypatch.setattr(app, "_refresh_report", lambda: None)
    monkeypatch.setattr(app, "_refresh_stats", lambda: None)
    monkeypatch.setattr(
        app_module.messagebox,
        "showinfo",
        lambda *args, **_kwargs: shown.append(args),
    )
    monkeypatch.setattr(
        app_module.messagebox,
        "showwarning",
        lambda *args, **_kwargs: warnings.append(args),
    )

    app._on_learn()

    assert warnings == []
    assert app._pending_publication is outcome
    assert app._pending_dataset is dataset
    assert not app.paths.model.exists()

    # A declined confirmation is not a publication.
    monkeypatch.setattr(
        app_module.messagebox, "askyesno", lambda *_args, **_kwargs: False
    )
    app._on_apply_model()

    assert app._pending_publication is outcome
    assert not app.paths.model.exists()

    # Only the explicit "yes" writes the active model.
    monkeypatch.setattr(
        app_module.messagebox, "askyesno", lambda *_args, **_kwargs: True
    )
    app.results = []
    app._on_apply_model()

    assert app._pending_publication is None
    assert app._pending_dataset is None
    assert app.paths.model.exists()
    assert isinstance(app.scorer, LogisticScorer)
    assert app.scorer.version == 1
    assert app.scorer.dataset_hash == "dataset-hash"
    assert any("опубликована" in str(args[0]) for args in shown)


def test_training_mode_is_saved_and_never_invents_a_stop(
    root: tk.Tk, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.setenv("STRATUM_DATA_DIR", str(tmp_path))
    app = StratumApp(
        root,
        service_checker=lambda **_kwargs: (),
        journal_reader=QuietJournalReader(),
    )
    app.plan = None

    app._on_training_mode(True)

    assert app.settings.training_mode is True
    assert app.settings_store.load().training_mode is True
    assert app.training_tab.training_mode is True
    assert "включён" in app.route_tab.status_var.get()
    assert "Режим обучения выключен" not in app.route_tab.verification_hint_var.get()

    app._on_training_mode(False)

    assert app.settings.training_mode is False
    assert app.settings_store.load().training_mode is False
    assert "выключен" in app.route_tab.status_var.get()


def test_ips_weighting_is_saved_but_the_dataset_guard_stays_in_charge(
    root: tk.Tk, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.setenv("STRATUM_DATA_DIR", str(tmp_path))
    app = StratumApp(
        root,
        service_checker=lambda **_kwargs: (),
        journal_reader=QuietJournalReader(),
    )

    app._on_ips_weighting(True)

    assert app.settings.ips_weighting is True
    assert app.settings_store.load().ips_weighting is True
    assert app.training_tab.ips_weighting is True
    _rows, dataset, _labels = app._learning_dataset()
    assert dataset.row_weights == ()
    assert "IPS не включён" in dataset.weighting_note
    assert "IPS не применяется" in app.training_tab.ips_hint_var.get()

    app._on_ips_weighting(False)

    assert app.settings.ips_weighting is False
    assert app.settings_store.load().ips_weighting is False
    assert app.training_tab.ips_weighting is False

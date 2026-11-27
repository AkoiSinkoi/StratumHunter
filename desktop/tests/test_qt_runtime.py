"""Tests for the Qt runtime's job lifecycle and its journal hand-off.

The runtime is the only object in the shell that owns threads, so these tests
pin the contract the window relies on:

* ``stop`` is bounded and drains the pool;
* ``cancel()`` still works with no arguments, and a named cancel is additive;
* a cancelled result never reaches a page;
* the journal parse and the store writes happen on the worker, not on the
  window thread, and the window only receives the immutable outcome.

The profile never leaves ``tmp_path``: ``STRATUM_DATA_DIR`` and the settings
store are redirected, and the journal reader is a stub, exactly as in
``test_qt_pages.py``.  The real ``%APPDATA%`` is never touched.
"""

from __future__ import annotations

import os
import threading
import time

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest

pytest.importorskip(
    "PySide6", reason="the Qt spike uses the optional PySide6 environment"
)

from PySide6.QtWidgets import QApplication

from stratum_desktop.journal import (
    JournalReadResult,
    JournalSnapshot,
    OrganicScan,
)
from stratum_desktop.planner import PlanCancelled
from stratum_desktop.settings import SettingsStore
from stratum_qt.runtime import (
    ColonizationOutcome,
    JournalUpdate,
    NeutronOutcome,
    RouteOutcome,
    StratumRuntime,
    TerraformOutcome,
    _Task,
)


@pytest.fixture(scope="session")
def qt_app():
    app = QApplication.instance() or QApplication([])
    yield app


class _EmptyJournalReader:
    """Journal reader for window tests: no game directory, no filesystem."""

    snapshot = None

    def read(self, directory=None, *, force: bool = False) -> JournalReadResult:
        return JournalReadResult(snapshot=None)


class _SnapshotReader:
    """One fixed snapshot per read; counts the reads the runtime issued."""

    def __init__(self, snapshot: JournalSnapshot) -> None:
        self.snapshot = snapshot
        self.reads = 0

    def read(self, directory=None, *, force: bool = False) -> JournalReadResult:
        self.reads += 1
        return JournalReadResult(
            snapshot=self.snapshot, changed=True, reloaded=True
        )


def _make_runtime(
    tmp_path,
    monkeypatch,
    reader=None,
) -> StratumRuntime:
    monkeypatch.setenv("STRATUM_DATA_DIR", str(tmp_path / "appdata"))
    return StratumRuntime(
        settings_store=SettingsStore(tmp_path / "config"),
        journal_reader=reader or _EmptyJournalReader(),
    )


@pytest.fixture
def runtime(qt_app, tmp_path, monkeypatch):
    """A runtime whose profile lives entirely in ``tmp_path``."""
    instance = _make_runtime(tmp_path, monkeypatch)
    assert instance.paths.directory.is_relative_to(tmp_path)
    try:
        yield instance
    finally:
        instance.stop()
        instance.deleteLater()
        qt_app.processEvents()


def _wait_for(predicate, qt_app, timeout: float = 3.0) -> bool:
    """Pump the event loop until a worker result has been delivered."""
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        qt_app.processEvents()
        if predicate():
            return True
        time.sleep(0.01)
    return predicate()


def _close(instance: StratumRuntime, qt_app) -> None:
    instance.stop()
    instance.deleteLater()
    qt_app.processEvents()


# ----------------------------------------------------------------- cancel


def test_cancel_still_accepts_no_arguments(runtime) -> None:
    """The four pages call ``cancel()`` bare; that contract is frozen."""
    assert runtime.cancel() is None  # idle: no-op

    runtime._set_busy(True)
    runtime._active_job = "route"
    runtime._cancel.clear()

    runtime.cancel("neutron")  # a named cancel for another job: ignored
    assert not runtime._cancel.is_set()

    runtime.cancel()  # the legacy call site: cancels the active job
    assert runtime._cancel.is_set()

    runtime._set_busy(False)
    assert runtime._active_job is None


# ------------------------------------------------------------------- stop


def test_stop_is_bounded_and_leaves_no_live_thread(qt_app, runtime) -> None:
    """``stop`` gets the cancel flag through but never waits forever."""
    runtime.SHUTDOWN_WAIT_MS = 300
    started = threading.Event()
    finished = threading.Event()

    def worker() -> None:
        started.set()
        runtime._cancel.wait(3.0)
        finished.set()
        return None

    runtime._launch(_Task(worker))
    assert started.wait(2.0)
    began = time.monotonic()
    runtime.stop()
    elapsed = time.monotonic() - began

    assert elapsed < 1.5, f"stop blocked for {elapsed:.2f}s"
    assert runtime._timer.isActive() is False
    assert finished.wait(2.0), "the worker did not observe the cancel flag"
    assert _wait_for(
        lambda: runtime._pool.activeThreadCount() == 0, qt_app
    )


def test_stop_drops_queued_tasks_without_touching_deleted_runnables(
    qt_app, runtime
) -> None:
    """Cleared runnables are dropped, not run, and their wrappers are released."""
    runtime.SHUTDOWN_WAIT_MS = 100
    runtime._pool.setMaxThreadCount(1)
    started = threading.Event()
    release = threading.Event()
    ran: list[str] = []

    def blocker() -> None:
        started.set()
        release.wait(5.0)
        return None

    def queued() -> None:
        ran.append("queued")
        return None

    runtime._launch(_Task(blocker))
    assert started.wait(2.0)
    runtime._launch(_Task(queued))
    assert runtime._tasks, "the queued wrapper must be owned until delivery"

    began = time.monotonic()
    runtime.stop()
    assert time.monotonic() - began < 1.0
    assert runtime._tasks == set()

    release.set()
    assert _wait_for(
        lambda: runtime._pool.activeThreadCount() == 0, qt_app
    )
    qt_app.processEvents()
    assert ran == []


# ------------------------------------------------------------ _Task lifetime


def test_task_ownership_releases_the_wrapper_after_delivery(qt_app, runtime) -> None:
    """The runtime owns the runnable and drops it only after the value landed."""
    seen: list[int] = []
    task = _Task(lambda: 21 * 2)
    assert task.autoDelete() is False
    task.signals.finished.connect(seen.append)

    runtime._launch(task)
    assert task in runtime._tasks
    assert _wait_for(lambda: seen == [42], qt_app)
    assert _wait_for(lambda: not runtime._tasks, qt_app)

    #: A late second release is harmless and never touches a dead C++ object.
    runtime._release_task(task)
    qt_app.processEvents()
    assert seen == [42]


# -------------------------------------------------------- cancelled results


@pytest.mark.parametrize(
    ("slot", "ready_name", "cancelled_name", "outcome", "attribute"),
    [
        (
            "_neutron_finished",
            "neutron_ready",
            "neutron_cancelled",
            NeutronOutcome(route=object()),
            "neutron_route",
        ),
        (
            "_terraform_finished",
            "terraform_ready",
            "terraform_cancelled",
            TerraformOutcome(result=object()),
            "terraform_result",
        ),
        (
            "_colonization_finished",
            "colonization_ready",
            "colonization_cancelled",
            ColonizationOutcome(result=object(), branch=object()),
            "colonization_result",
        ),
        (
            "_route_finished",
            "route_ready",
            "route_cancelled",
            RouteOutcome(plan=object(), results=[], picks=[]),
            "plan",
        ),
    ],
)
def test_a_cancelled_result_is_not_applied(
    qt_app, runtime, slot, ready_name, cancelled_name, outcome, attribute
) -> None:
    ready: list[object] = []
    cancelled: list[bool] = []
    getattr(runtime, ready_name).connect(ready.append)
    getattr(runtime, cancelled_name).connect(lambda: cancelled.append(True))

    runtime._set_busy(True)
    runtime._cancel.set()
    getattr(runtime, slot)(outcome)

    assert ready == [], "a cancelled run repainted its page as a success"
    assert cancelled == [True]
    assert runtime.busy is False
    assert getattr(runtime, attribute) is None


def test_a_live_result_is_applied(qt_app, runtime) -> None:
    """The cancel check must not swallow a result the user is waiting for."""
    route = object()
    outcome = NeutronOutcome(route=route)
    seen: list[object] = []
    cancelled: list[bool] = []
    runtime.neutron_ready.connect(seen.append)
    runtime.neutron_cancelled.connect(lambda: cancelled.append(True))

    runtime._set_busy(True)
    runtime._cancel.clear()
    runtime._neutron_finished(outcome)

    assert seen == [outcome]
    assert cancelled == []
    assert runtime.neutron_route is route
    assert runtime.busy is False


# ------------------------------------------------------------ journal worker


def _snapshot_with_a_target(journal_file) -> tuple[JournalSnapshot, int]:
    """One confirmed Stratum Tectonicas on a body, plus its system key."""
    system_id64 = 10477373803
    scan = OrganicScan(
        system_name="Sol",
        system_id64=system_id64,
        body_name="Sol 3",
        body_id=3,
        genus="$Codex_Ent_Stratum_Genus_Name;",
        species="$Codex_Ent_Stratum_07_Name;",
        timestamp="2026-01-01T00:00:00+00:00",
    )
    snapshot = JournalSnapshot(
        ship="Anaconda",
        system="Sol",
        system_id64=system_id64,
        max_jump_range=50.0,
        organic=(scan,),
        journal_file=str(journal_file),
    )
    return snapshot, system_id64


def test_the_journal_poll_parses_and_persists_on_the_worker(
    qt_app, tmp_path, monkeypatch
) -> None:
    """Disk work and the training snapshot are done before the window adopts it."""
    journal_file = tmp_path / "Journal.2026-01-01T000000.01.log"
    journal_file.write_text("", encoding="utf-8")
    snapshot, system_key = _snapshot_with_a_target(journal_file)
    reader = _SnapshotReader(snapshot)
    instance = _make_runtime(tmp_path, monkeypatch, reader)

    main_thread = threading.get_ident()
    saved_threads: list[int] = []
    snapshot_adopted_at_save: list[bool] = []
    original_save = instance.stats_store.save

    def recording_save() -> None:
        saved_threads.append(threading.get_ident())
        snapshot_adopted_at_save.append(instance.journal_snapshot is None)
        original_save()

    monkeypatch.setattr(instance.stats_store, "save", recording_save)
    updates: list[JournalUpdate] = []
    stats: list[object] = []
    training: list[object] = []
    instance.journal_ready.connect(updates.append)
    instance.stats_ready.connect(stats.append)
    instance.training_ready.connect(training.append)

    try:
        instance.refresh_journal(force=True)
        assert _wait_for(lambda: updates, qt_app)

        #: The confirmation was written on the pool, before the slot adopted
        #: the snapshot, so the 1.75 s poll no longer parses on the GUI thread.
        assert saved_threads
        assert all(item != main_thread for item in saved_threads)
        assert snapshot_adopted_at_save == [True]

        update = updates[-1]
        assert update.confirmations == {system_key: (1, ("Sol 3",))}
        assert instance.journal_snapshot is snapshot
        assert instance.confirmations == update.confirmations
        assert instance.paths.stats.is_file()
        assert instance.paths.observations.is_file()
        assert stats, "the worker prepared a statistics snapshot"
        assert training, "the worker prepared the training snapshot"
    finally:
        _close(instance, qt_app)


# ------------------------------------------------------------ question wait


def test_the_question_wait_ends_on_cancel(qt_app, runtime) -> None:
    runtime.QUESTION_TIMEOUT_SECONDS = 30.0
    runtime._cancel.set()
    with pytest.raises(PlanCancelled):
        runtime._ask_more_time(1, 5)


def test_the_question_wait_ends_on_its_deadline(qt_app, runtime) -> None:
    runtime.QUESTION_TIMEOUT_SECONDS = 0.15
    began = time.monotonic()
    assert runtime._ask_more_time(1, 5) is False
    assert time.monotonic() - began < 2.0


def test_stop_answers_a_waiting_question(qt_app, runtime) -> None:
    runtime.QUESTION_TIMEOUT_SECONDS = 30.0
    asked: list[str] = []
    runtime.question_requested.connect(asked.append)
    result: list[object] = []

    def waiter() -> None:
        try:
            result.append(runtime._ask_more_time(1, 5))
        except PlanCancelled:
            result.append("cancelled")

    thread = threading.Thread(target=waiter, name="question-waiter")
    thread.start()
    try:
        assert _wait_for(lambda: asked, qt_app)
        runtime.stop()
        thread.join(2.0)
        assert not thread.is_alive()
        assert result == ["cancelled"]
    finally:
        thread.join(1.0)

"""The update check runs off the window thread.

``updater.check`` makes two HTTPS requests with a 30 s timeout.  Called on the
window thread it froze the whole application whenever GitHub was slow or the
network was down -- the longest remaining stall in the app, and a bug rather
than a decision, because the download beside it already ran off-thread.

The tests measure the property that matters: the call returns immediately, and
closing the window does not wait for a dead socket.
"""

from __future__ import annotations

import time
from pathlib import Path

import pytest
from PySide6.QtWidgets import QApplication

import stratum_desktop.updater as updater_module
from stratum_desktop.settings import SettingsStore


@pytest.fixture(scope="session")
def qt_app():
    app = QApplication.instance() or QApplication([])
    yield app


@pytest.fixture
def page(qt_app, tmp_path: Path):
    from stratum_qt.settings_page import SettingsPage

    return SettingsPage(store=SettingsStore(tmp_path))


def test_checking_returns_immediately(page, monkeypatch) -> None:
    # A three-second "network" must not be three seconds of frozen window.
    def slow(version, build="", *, timeout=30.0):
        time.sleep(3.0)
        return updater_module.UpdateState(
            current_version=version, message="готово"
        )

    monkeypatch.setattr(updater_module, "check", slow)

    started = time.monotonic()
    page._check_updates()
    elapsed = time.monotonic() - started

    assert elapsed < 0.5, f"_check_updates blocked the window for {elapsed:.2f}s"
    page.stop_workers()


def test_the_button_is_disabled_and_the_status_explains_the_wait(
    page, monkeypatch
) -> None:
    monkeypatch.setattr(
        updater_module,
        "check",
        lambda *a, **k: updater_module.UpdateState(message="готово"),
    )

    page._check_updates()

    assert not page.update_button.isEnabled()
    assert "GitHub" in page.update_status.text()
    page.stop_workers()


def test_a_second_click_does_not_start_a_second_thread(page, monkeypatch) -> None:
    calls: list[int] = []

    def counted(version, build="", *, timeout=30.0):
        calls.append(1)
        time.sleep(0.5)
        return updater_module.UpdateState(message="готово")

    monkeypatch.setattr(updater_module, "check", counted)

    page._check_updates()
    page._check_updates()  # ignored while the first is running
    page.stop_workers()

    assert len(calls) <= 1


def test_the_answer_lands_on_the_card(qt_app, page, monkeypatch) -> None:
    monkeypatch.setattr(
        updater_module,
        "check",
        lambda *a, **k: updater_module.UpdateState(
            current_version="0.2.9", message="установлена последняя версия"
        ),
    )

    page._check_updates()
    deadline = time.monotonic() + 5.0
    while time.monotonic() < deadline and page._update_check is not None:
        qt_app.processEvents()
        time.sleep(0.01)
    qt_app.processEvents()

    assert page.update_button.isEnabled()
    assert "последняя версия" in page.update_status.text()


# --------------------------------------------------------------------------- #
# Closing the window does not wait for a dead socket
# --------------------------------------------------------------------------- #


def test_stopping_workers_is_bounded(page, monkeypatch) -> None:
    # ``requestInterruption`` cannot interrupt a blocked ``urlopen``; the worker
    # therefore uses a short timeout of its own, so a close during a dead
    # network waits one short request instead of thirty seconds.
    def slow(version, build="", *, timeout=30.0):
        time.sleep(min(timeout, 8.0))
        return updater_module.UpdateState(message="готово")

    monkeypatch.setattr(updater_module, "check", slow)
    page._check_updates()

    started = time.monotonic()
    page.stop_workers()
    elapsed = time.monotonic() - started

    assert elapsed < 1.0, f"stop_workers waited {elapsed:.2f}s"
    assert page._update_check is None


def test_the_worker_uses_a_shorter_timeout_than_the_shared_default() -> None:
    from stratum_qt.settings_page import _UpdateCheck

    assert _UpdateCheck.TIMEOUT < updater_module.REQUEST_TIMEOUT


def test_stopping_with_nothing_running_is_harmless(page) -> None:
    page.stop_workers()
    page.stop_workers()


def test_check_accepts_a_timeout() -> None:
    # The worker passes one; the shared default stays for command-line use.
    import inspect

    signature = inspect.signature(updater_module.check)

    assert "timeout" in signature.parameters

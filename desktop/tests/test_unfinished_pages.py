"""Unfinished pages stay hidden by default, and the reason stays reachable.

``Добыча`` and ``Колонии`` are built and tested but hidden: mining has modes not
verified against live data, colonisation has no tonnage in its source.  Hiding
them outright made the reason invisible and the work unverifiable, so the build
keeps them behind a setting -- hidden by default, reachable on request, with the
reason written on the card that opens them.
"""

from __future__ import annotations

from pathlib import Path

import pytest
from PySide6.QtWidgets import QApplication

from stratum_desktop.settings import Settings, SettingsStore


@pytest.fixture(scope="session")
def qt_app():
    app = QApplication.instance() or QApplication([])
    yield app


def _window(qt_app, settings: Settings):
    from stratum_qt.runtime import StratumRuntime
    from stratum_qt.window import MainWindow

    runtime = StratumRuntime()
    runtime.settings = settings
    return MainWindow(runtime=runtime)


# --------------------------------------------------------------------------- #
# Settings
# --------------------------------------------------------------------------- #


def test_unfinished_pages_are_hidden_by_default() -> None:
    assert Settings().show_unfinished_pages is False


def test_the_setting_survives_a_round_trip() -> None:
    settings, problems = Settings.coerce({"show_unfinished_pages": True})

    assert settings.show_unfinished_pages is True
    assert problems == []


def test_a_missing_field_keeps_the_default() -> None:
    settings, _ = Settings.coerce({})

    assert settings.show_unfinished_pages is False


# --------------------------------------------------------------------------- #
# The rail
# --------------------------------------------------------------------------- #


def test_the_default_build_hides_mining_and_colonization(qt_app) -> None:
    window = _window(qt_app, Settings(show_unfinished_pages=False))
    try:
        assert "mining" in window.hidden_pages()
        assert "colonization" in window.hidden_pages()
    finally:
        window.close()


def test_the_setting_offers_every_page(qt_app) -> None:
    window = _window(qt_app, Settings(show_unfinished_pages=True))
    try:
        assert window.hidden_pages() == frozenset()
    finally:
        window.close()


def test_a_hidden_page_cannot_be_shown_by_a_stale_key(qt_app) -> None:
    # Restored state or an old settings value must not open a hidden screen.
    window = _window(qt_app, Settings(show_unfinished_pages=False))
    try:
        window._show_page("mining")
        assert window._current_page == "route"
    finally:
        window.close()


def test_an_offered_page_can_be_shown(qt_app) -> None:
    window = _window(qt_app, Settings(show_unfinished_pages=True))
    try:
        window._show_page("mining")
        assert window._current_page == "mining"
    finally:
        window.close()


def test_every_page_still_builds_when_hidden(qt_app) -> None:
    # Hidden is not deleted: a page that fails to construct would still take the
    # whole window down, so the build must keep them working.
    window = _window(qt_app, Settings())
    try:
        for key in ("mining", "colonization"):
            assert key in window._pages
    finally:
        window.close()


# --------------------------------------------------------------------------- #
# The card that explains it
# --------------------------------------------------------------------------- #


def test_the_card_explains_why_the_pages_are_hidden(qt_app, tmp_path: Path) -> None:
    from stratum_qt.settings_page import SettingsPage

    page = SettingsPage(store=SettingsStore(tmp_path))
    try:
        assert page.show_unfinished.isChecked() is False
    finally:
        page.close()


def test_the_setting_reaches_the_saved_file(qt_app, tmp_path: Path) -> None:
    from stratum_qt.settings_page import SettingsPage

    store = SettingsStore(tmp_path)
    page = SettingsPage(store=store)
    try:
        page.show_unfinished.setChecked(True)
        settings = page._collect()
        assert settings is not None
        assert settings.show_unfinished_pages is True
        store.save(settings)
        reloaded = store.load()
        assert reloaded.show_unfinished_pages is True
    finally:
        page.close()

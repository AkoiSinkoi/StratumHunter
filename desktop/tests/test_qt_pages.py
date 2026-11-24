"""Tests for the PySide6 template pages.

The pages use the real domain modules and a labelled demo adapter, so these
tests exercise the same validation and state transitions the window wires up.
They never touch the user's settings: the settings page gets its own store in
``tmp_path``.
"""

from __future__ import annotations

import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest

pytest.importorskip(
    "PySide6", reason="the Qt spike uses the optional PySide6 environment"
)

from PySide6.QtWidgets import QApplication, QLabel

from stratum_desktop.reviews import RESOLUTION_MODEL_ERROR
from stratum_desktop.settings import SettingsStore
from stratum_qt.colonization_page import ColonizationPage
from stratum_qt.demo import neutron_route
from stratum_qt.neutron_page import NeutronPage
from stratum_qt.settings_page import SettingsPage
from stratum_qt.stats_page import StatsPage
from stratum_qt.terraform_page import TerraformPage
from stratum_qt.training_page import TrainingPage
from stratum_qt.window import MainWindow


@pytest.fixture(scope="session")
def qt_app():
    app = QApplication.instance() or QApplication([])
    yield app


def _messages(page) -> list[str]:
    messages: list[str] = []
    page.notified.connect(messages.append)
    return messages


def _close(page) -> None:
    if hasattr(page, "_timer"):
        page._timer.stop()
    page.close()
    page.deleteLater()


def test_the_window_holds_all_seven_pages(qt_app) -> None:
    window = MainWindow()
    try:
        keys = [key for key, _ in window.PAGES]
        assert keys == [
            "route",
            "neutron",
            "terraform",
            "colonization",
            "stats",
            "training",
            "settings",
        ]
        assert window._stack.count() == 7
    finally:
        window.close()
        window.deleteLater()


def test_the_rail_has_no_logo_tile(qt_app) -> None:
    window = MainWindow()
    try:
        rail = window._rail
        assert rail.findChildren(QLabel) == []
        assert len(rail._buttons) == 7
        assert rail._buttons["route"].isChecked() is True
    finally:
        window.close()
        window.deleteLater()


def test_the_shell_switches_to_one_column_below_the_breakpoint(qt_app) -> None:
    window = MainWindow()
    window.show()
    try:
        window.resize(1280, 900)
        qt_app.processEvents()
        window._show_page("neutron")
        qt_app.processEvents()
        assert window.neutron_page.shell._stacked is False

        window.resize(980, 900)
        qt_app.processEvents()
        for key in ("neutron", "terraform", "colonization", "stats", "training", "settings"):
            window._show_page(key)
            qt_app.processEvents()
            page = window._stack.currentWidget()
            assert page.shell._stacked is True, key
    finally:
        window.close()
        window.deleteLater()


def test_neutron_validation_and_route_shape(qt_app) -> None:
    page = NeutronPage()
    messages = _messages(page)
    try:
        page.start_edit.setText("")
        page._calculate()
        assert "укажите" in messages[-1].lower()

        page.start_edit.setText("Sol")
        page.jump_edit.setText("0")
        page._calculate()
        assert "1 до 200" in messages[-1]

        page.jump_edit.setText("50")
        page._calculate()
        for _ in range(12):
            page._tick()
        assert page.table.model().rowCount() == 15
        assert "14 прыжков" in page.status.text()
    finally:
        _close(page)


def test_neutron_demo_steps_respect_the_ship_range() -> None:
    route = neutron_route("Sol", "VY Canis Majoris", 50.0, use_neutron=True)
    assert route.total_jumps == 14
    assert route.total_ly == pytest.approx(sum(j.distance_ly for j in route.jumps))
    for jump in route.jumps:
        if jump.has_neutron:
            assert jump.distance_ly <= 50.0 * 4.0
        else:
            assert jump.distance_ly <= 50.0
    assert route.neutron_count > 0


def test_terraform_validation_search_and_selection(qt_app) -> None:
    page = TerraformPage()
    messages = _messages(page)
    try:
        page.start_edit.setText("")
        page._search()
        assert "укажите" in messages[-1].lower()

        page.start_edit.setText("Sol")
        page.radius_edit.setText("0")
        page._search()
        assert "радиус" in messages[-1].lower()

        page.radius_edit.setText("600")
        page._search()
        assert "500" in messages[-1]

        page.radius_edit.setText("50")
        page.limit_edit.setText("0")
        page._search()
        assert "лимит" in messages[-1].lower()

        page.limit_edit.setText("50")
        page.arrival_edit.setText("-5")
        page._search()
        assert "прибытия" in messages[-1].lower()

        page.arrival_edit.setText("")
        page._search()
        for _ in range(12):
            page._tick()
        assert page.table.model().rowCount() == 12
        page._select_row(page.table.model().index(0, 0))
        assert "Sol" in page.detail.text()
    finally:
        _close(page)


def test_colonization_branch_extension_and_occupancy_toggle(qt_app) -> None:
    page = ColonizationPage()
    messages = _messages(page)
    try:
        page._continue_branch()
        assert "выберите систему" in messages[-1].lower()

        page._select_row(page.table.model().index(0, 0))
        page._continue_branch()
        for _ in range(12):
            page._tick()
        assert page.branch.length == 2
        assert "Ветка:" in messages[-1]

        hidden = page.table.model().rowCount()
        page.hide_check.setChecked(False)
        qt_app.processEvents()
        assert page.table.model().rowCount() > hidden
    finally:
        _close(page)


def test_stats_credits_and_new_session(qt_app) -> None:
    page = StatsPage()
    messages = _messages(page)
    try:
        page.credits_edit.setText("abc")
        page._save_credits()
        assert "целым числом" in messages[-1]

        page.credits_edit.setText("-1")
        page._save_credits()
        assert "отрицательной" in messages[-1]

        page.credits_edit.setText("1000000")
        page._save_credits()
        assert page.snapshot.credits_per_stratum == 1_000_000

        page._new_session()
        assert page.snapshot.session_finds == 0
        assert "Новая сессия" in messages[-1]
    finally:
        _close(page)


def test_training_review_resolution_keeps_apply_gated(qt_app) -> None:
    page = TrainingPage()
    messages = _messages(page)
    try:
        assert page.review_table.model().rowCount() == 3
        assert page.apply_button.isEnabled() is False

        page._resolve(RESOLUTION_MODEL_ERROR)
        assert "Выберите" in messages[-1]

        page._select_review(page.review_table.model().index(0, 0))
        page._resolve(RESOLUTION_MODEL_ERROR)
        assert page.review_table.model().index(0, 6).data() == "ошибка модели"
        assert page.apply_button.isEnabled() is False
    finally:
        _close(page)


def test_settings_validation_and_persistence(qt_app, tmp_path) -> None:
    store = SettingsStore(tmp_path / "data")
    page = SettingsPage(store=store)
    messages = _messages(page)
    try:
        assert page.settings.jump_range == 20.0

        page.jump_edit.setText("0")
        page._save()
        assert "не меньше 1" in messages[-1]
        assert not store.path.exists()

        page.jump_edit.setText("20")
        page.neutron_jump_edit.setText("999")
        page._save()
        assert "1 до 200" in messages[-1]

        page.neutron_jump_edit.setText("20")
        page.terraform_radius_edit.setText("900")
        page._save()
        assert "1 до 500" in messages[-1]

        page.terraform_radius_edit.setText("50")
        page.terraform_arrival_edit.setText("")
        page.theme_light.setChecked(True)
        page.mode_select.setCurrentIndex(
            page.mode_select.findData("terraform")
        )
        page._save()
        assert store.path.exists()
        saved = store.load()
        assert saved.theme == "light"
        assert saved.mode == "terraform"
        assert saved.terraform_max_arrival_ls == 0.0
        assert any("после перезапуска" in message for message in messages)
    finally:
        _close(page)

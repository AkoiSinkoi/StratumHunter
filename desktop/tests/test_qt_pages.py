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

from PySide6.QtCore import QObject, Signal
from PySide6.QtWidgets import QApplication, QLabel

from stratum_desktop.active import ActiveBody, VerificationStop
from stratum_desktop.arrival import ArrivalSummary
from stratum_desktop.reviews import RESOLUTION_MODEL_ERROR
from stratum_desktop.rules import load_rule_pack
from stratum_desktop.settings import Settings, SettingsStore
from stratum_qt.body_card import BodyCardDialog
from stratum_qt.cards import ResultsCard
from stratum_qt.colonization_page import ColonizationPage
from stratum_qt.data import build_snapshot
from stratum_qt.demo import neutron_route
from stratum_qt.neutron_page import NeutronPage
from stratum_qt.route_page import ArrivalCard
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


class _StubRuntime(QObject):
    """Just enough runtime for the three search pages' validation tests."""

    neutron_ready = Signal(object)
    neutron_failed = Signal(str)
    neutron_cancelled = Signal()
    neutron_progress = Signal(object, str)
    terraform_ready = Signal(object)
    terraform_failed = Signal(str)
    terraform_cancelled = Signal()
    terraform_progress = Signal(object, str)
    colonization_ready = Signal(object)
    colonization_failed = Signal(str)
    colonization_cancelled = Signal()
    colonization_progress = Signal(object, str)
    busy_changed = Signal(bool)

    def __init__(self) -> None:
        super().__init__()
        self.settings = Settings()
        self.started: list[tuple] = []
        self.cancelled = False

    def start_neutron(self, *args) -> bool:
        self.started.append(("neutron",) + args)
        return False

    def start_terraform(self, *args, **kwargs) -> bool:
        self.started.append(("terraform",) + args + (kwargs,))
        return False

    def start_colonization(self, *args, **kwargs) -> bool:
        self.started.append(("colonization",) + args + (kwargs,))
        return False

    def cancel(self) -> None:
        self.cancelled = True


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


def test_neutron_validation_precedes_the_network(qt_app) -> None:
    runtime = _StubRuntime()
    page = NeutronPage(runtime)
    messages = _messages(page)
    try:
        page.start_edit.setText("")
        page.end_edit.setText("VY Canis Majoris")
        page._calculate()
        assert "начальную" in messages[-1].lower()

        page.start_edit.setText("Sol")
        page.end_edit.setText("")
        page._calculate()
        assert "конечную" in messages[-1].lower()

        page.end_edit.setText("Sol")
        page._calculate()
        assert "совпадают" in messages[-1].lower()

        page.end_edit.setText("VY Canis Majoris")
        page.jump_edit.setText("0")
        page._calculate()
        assert "1 до 200" in messages[-1]
        page.jump_edit.setText("нет")
        page._calculate()
        assert "числом" in messages[-1].lower()
        assert runtime.started == []

        page.jump_edit.setText("50")
        page._calculate()
        assert runtime.started[0][0] == "neutron"
        assert runtime.started[0][1:3] == ("Sol", "VY Canis Majoris")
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


def test_terraform_validation_precedes_the_network(qt_app) -> None:
    runtime = _StubRuntime()
    page = TerraformPage(runtime)
    messages = _messages(page)
    try:
        page.start_edit.setText("")
        page._search()
        assert "стартовую" in messages[-1].lower()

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
        assert runtime.started == []

        page.arrival_edit.setText("")
        page._search()
        assert runtime.started[0][0] == "terraform"
        assert runtime.started[0][1:4] == ("Sol", 50.0, 50)
        assert runtime.started[0][4]["max_arrival_ls"] is None
    finally:
        _close(page)


def test_colonization_validation_precedes_the_network(qt_app) -> None:
    runtime = _StubRuntime()
    page = ColonizationPage(runtime)
    messages = _messages(page)
    try:
        page.start_edit.setText("")
        page._new_branch()
        assert "начальную" in messages[-1].lower()

        page.start_edit.setText("Sol")
        page.limit_edit.setText("0")
        page._new_branch()
        assert "лимит" in messages[-1].lower()
        assert runtime.started == []

        page.limit_edit.setText("50")
        page._new_branch()
        assert runtime.started[0][0] == "colonization"
        assert runtime.started[0][1:3] == ("Sol", 50)
        assert runtime.started[0][3] is True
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


def test_training_focus_review_opens_the_contradictions_tab(qt_app) -> None:
    page = TrainingPage()
    try:
        page.focus_review()
        assert page.stack.currentIndex() == 2
        assert page.review_table.currentIndex().row() == 0
    finally:
        _close(page)


def test_body_card_renders_the_rule_factors(qt_app) -> None:
    snapshot = build_snapshot()
    dialog = BodyCardDialog(
        None,
        pack=load_rule_pack(),
        picks=snapshot.picks,
        selected=snapshot.picks[0],
        label_for=lambda _pick: None,
    )
    try:
        assert dialog.factor_rows
        assert dialog.factors.model().rowCount() == len(dialog.factor_rows)
        assert dialog.pick_box.count() == len(snapshot.picks)
        assert "Метка журнала: нет наблюдений" in dialog.status_label.text()

        dialog.select(1)
        assert dialog.name_label.text() == snapshot.picks[1].body.name
        assert dialog.explanation is not None
        dialog.set_include_optional(True)
    finally:
        dialog.close()
        dialog.deleteLater()


def test_arrival_card_shows_the_plan_and_dismisses(qt_app) -> None:
    card = ArrivalCard()
    reviews: list[ArrivalSummary] = []
    dismissed: list[ArrivalSummary] = []
    card.review_requested.connect(reviews.append)
    card.dismiss_requested.connect(dismissed.append)
    summary = ArrivalSummary(
        system_name="Test",
        planned=3,
        best_body="Test 1",
        best_probability=0.75,
        dss=1,
        finds=2,
        positives=1,
        negatives=1,
        contradictions=1,
    )
    try:
        card.set_summary(summary)
        assert card.isHidden() is False
        assert card._title.text() == "Test"
        assert "План на прилёт: 3 тел" in card._detail.text()
        assert "противоречий: 1" in card._detail.text()

        card._review()
        card._dismiss()
        assert reviews == [summary]
        assert dismissed == [summary]

        card.clear()
        assert card.isHidden() is True
        assert card._detail.text() == ""
    finally:
        card.close()
        card.deleteLater()


def test_verification_tab_renders_stop_and_mode_states(qt_app) -> None:
    snapshot = build_snapshot()
    card = ResultsCard()
    try:
        card.set_snapshot(snapshot)
        assert card._verification.model().rowCount() == 0
        assert "Режим обучения выключен" in card._verification_hint.text()

        pick = snapshot.picks[0]
        body = ActiveBody(
            body=pick.body,
            probability=0.5,
            prior=0.3,
            entropy=0.9,
            divergence=0.2,
            score=1.0,
            reasons=("низкая уверенность", "расхождение с приором"),
        )
        snapshot.plan.verification = VerificationStop(
            system=snapshot.plan.start,
            bodies=(body,),
            score=1.0,
            candidates=snapshot.results[0],
        )
        snapshot.training_mode = True
        card.set_snapshot(snapshot)
        model = card._verification.model()
        assert model.rowCount() == 1
        assert snapshot.plan.start.name in card._verification_hint.text()
        assert 0 in model.warn_rows
        assert model.index(0, 1).data() == "50%"
        assert model.index(0, 2).data() == "30%"
        assert "низкая уверенность" in model.index(0, 4).data()

        card.set_training_mode(False)
        assert card._verification.model().rowCount() == 0
        assert "Режим обучения выключен" in card._verification_hint.text()
        card.set_training_mode(True)
        assert card._verification.model().rowCount() == 1
    finally:
        card.close()
        card.deleteLater()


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

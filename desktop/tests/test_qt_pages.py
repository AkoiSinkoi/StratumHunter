"""Tests for the PySide6 template pages.

The pages use the real domain modules and a labelled demo adapter, so these
tests exercise the same validation and state transitions the window wires up.
They never touch the user's settings: the settings page gets its own store in
``tmp_path``.
"""

from __future__ import annotations

import csv
import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest

pytest.importorskip(
    "PySide6", reason="the Qt spike uses the optional PySide6 environment"
)

from PySide6.QtCore import QObject, Qt, Signal
from PySide6.QtGui import QGuiApplication
from PySide6.QtWidgets import QApplication, QFileDialog, QLabel

from stratum_desktop.active import ActiveBody, VerificationStop
from stratum_desktop.arrival import ArrivalSummary
from stratum_desktop.connectivity import ServiceStatus
from stratum_desktop.journal import JournalReadResult
from stratum_desktop.reviews import RESOLUTION_MODEL_ERROR
from stratum_desktop.rules import load_rule_pack
from stratum_desktop.settings import Settings, SettingsStore
from stratum_qt.body_card import BodyCardDialog
from stratum_qt.cards import ResultsCard
from stratum_qt.colonization_page import (
    SYSTEM_COLUMNS as COLONY_COLUMNS,
    ColonizationPage,
)
from stratum_qt.data import DEFAULT_SHIP, build_snapshot
from stratum_qt.demo import neutron_route
from stratum_qt.job_page import JobPage, progress_percent
from stratum_qt.models import (
    CSV_COLUMNS,
    PLANET_COLUMNS,
    SYSTEM_COLUMNS,
    Column,
    DataTable,
)
from stratum_qt.neutron_page import JUMP_COLUMNS, NeutronPage
from stratum_qt.page_shell import PageScroll
from stratum_qt.route_page import ArrivalCard, RoutePage
from stratum_qt.runtime import RouteOutcome, ShipChoice, StratumRuntime
from stratum_qt.services_dialog import ServicesDialog
from stratum_qt.settings_page import SettingsPage
from stratum_qt.stats_page import StatsPage
from stratum_qt.terraform_page import BODY_COLUMNS, TerraformPage
from stratum_qt.training_page import TrainingPage
from stratum_qt.mining_page import CORE_COLUMNS, MiningPage
from stratum_qt.widgets import NO_DATA
from stratum_qt.window import MainWindow


@pytest.fixture(scope="session")
def qt_app():
    app = QApplication.instance() or QApplication([])
    yield app


class _EmptyJournalReader:
    """Journal reader for window tests: no game directory, no filesystem."""

    snapshot = None

    def read(self, directory=None, *, force: bool = False) -> JournalReadResult:
        return JournalReadResult(snapshot=None)


@pytest.fixture
def isolated_runtime(qt_app, tmp_path, monkeypatch):
    """A real runtime whose settings, cache and journal never leave ``tmp_path``."""
    monkeypatch.setenv("STRATUM_DATA_DIR", str(tmp_path / "appdata"))
    runtime = StratumRuntime(
        settings_store=SettingsStore(tmp_path / "config"),
        journal_reader=_EmptyJournalReader(),
    )
    assert runtime.paths.directory.is_relative_to(tmp_path)
    try:
        yield runtime
    finally:
        runtime.stop()
        runtime.deleteLater()
        qt_app.processEvents()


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
    mining_ready = Signal(object)
    mining_failed = Signal(str)
    mining_cancelled = Signal()
    mining_progress = Signal(object, str)
    stats_ready = Signal(object)
    busy_changed = Signal(bool)

    def __init__(self) -> None:
        super().__init__()
        self.settings = Settings()
        self.started: list[tuple] = []
        self.cancelled = False
        self.journal_snapshot = None

    def start_neutron(self, *args) -> bool:
        self.started.append(("neutron",) + args)
        return False

    def start_terraform(self, *args, **kwargs) -> bool:
        self.started.append(("terraform",) + args + (kwargs,))
        return False

    def start_colonization(self, *args, **kwargs) -> bool:
        self.started.append(("colonization",) + args + (kwargs,))
        return False

    def start_mining(self, *args, **kwargs) -> bool:
        self.started.append(("mining",) + args + (kwargs,))
        return False

    def refresh_stats(self) -> None:
        self.started.append(("stats",))

    def cancel(self) -> None:
        self.cancelled = True


class _RouteRuntime(QObject):
    """Runtime surface the live route page needs, without network or threads."""

    journal_ready = Signal(object)
    route_ready = Signal(object)
    route_failed = Signal(str)
    route_cancelled = Signal()
    route_progress = Signal(object, str)
    busy_changed = Signal(bool)
    ship_state = Signal(object)
    settings_changed = Signal(object)
    confirmations_ready = Signal(object)
    results_rescored = Signal(object)
    arrival_ready = Signal(object)

    def __init__(self) -> None:
        super().__init__()
        snapshot = build_snapshot()
        self.settings = Settings()
        self.seed_summary = snapshot.seed
        self.journal_snapshot = None
        self.arrival_summary = None
        self.scorer = object()
        self.started: list[tuple[str, float]] = []
        self.cancelled = False
        self._ship = ShipChoice(
            key=DEFAULT_SHIP.key,
            profile=DEFAULT_SHIP.profile,
            jump_range=DEFAULT_SHIP.jump_range,
            fuel=DEFAULT_SHIP.fuel,
            fuel_capacity=DEFAULT_SHIP.fuel_capacity,
        )

    def ship_choices(self) -> list[ShipChoice]:
        return [self._ship]

    def current_ship(self) -> ShipChoice:
        return self._ship

    def journal_jump_range(self) -> float | None:
        return None

    def start_route(self, start: str, jump: float) -> bool:
        self.started.append((start, jump))
        return True

    def cancel(self) -> None:
        self.cancelled = True


def test_the_window_holds_all_eight_pages(qt_app, isolated_runtime) -> None:
    # The pages exist even when the rail hides two of them: the release offers
    # six destinations, the tree still builds and tests all eight.
    window = MainWindow(runtime=isolated_runtime)
    try:
        assert window.runtime is isolated_runtime
        keys = [key for key, _ in window.PAGES]
        assert keys == [
            "route",
            "neutron",
            "terraform",
            "colonization",
            "mining",
            "stats",
            "training",
            "settings",
        ]
        assert window._stack.count() == 8
    finally:
        window.close()
        window.deleteLater()


def test_the_rail_has_no_logo_tile(qt_app, isolated_runtime) -> None:
    window = MainWindow(runtime=isolated_runtime)
    try:
        rail = window._rail
        assert rail.findChildren(QLabel) == []
        assert rail._buttons["route"].isChecked() is True
    finally:
        window.close()


def test_the_rail_hides_the_pages_that_are_not_finished(
    qt_app, isolated_runtime
) -> None:
    window = MainWindow(runtime=isolated_runtime)
    try:
        rail = window._rail

        assert MainWindow.HIDE_INCOMPLETE is True
        assert MainWindow.HIDDEN_PAGES == frozenset({"mining", "colonization"})
        assert "mining" not in rail._buttons
        assert "colonization" not in rail._buttons
        # The six finished destinations are all there, settings last.
        assert rail.visible_keys() == [
            "route",
            "neutron",
            "terraform",
            "stats",
            "training",
            "settings",
        ]
    finally:
        window.close()
        window.deleteLater()


def test_a_hidden_page_cannot_be_reached_through_state(
    qt_app, isolated_runtime
) -> None:
    # A saved theme state can name the page that was open before the switch; if
    # that page is hidden, the window must land on the route instead of showing
    # a screen the rail does not offer.
    window = MainWindow(runtime=isolated_runtime)
    try:
        window._show_page("mining")
        assert window._current_page == "route"

        window._show_page("settings")
        assert window._current_page == "settings"
    finally:
        window.close()
        window.deleteLater()


def test_every_hidden_page_is_a_real_page(qt_app, isolated_runtime) -> None:
    # Hiding a key that is not in PAGES would be a silent no-op, and the page
    # would stay visible under a typo'd name.
    known = {key for key, _ in MainWindow.PAGES}
    assert MainWindow.HIDDEN_PAGES <= known


def test_the_shell_switches_to_one_column_below_the_breakpoint(
    qt_app, isolated_runtime
) -> None:
    window = MainWindow(runtime=isolated_runtime)
    window.show()
    try:
        window.resize(1280, 900)
        qt_app.processEvents()
        window._show_page("neutron")
        qt_app.processEvents()
        assert window.neutron_page.shell._stacked is False
        assert window.route_page.shell._stacked is False

        window.resize(980, 900)
        qt_app.processEvents()
        for key in (
            "route",
            "neutron",
            "terraform",
            "colonization",
            "stats",
            "training",
            "settings",
        ):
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


def test_route_page_applies_a_live_outcome(qt_app) -> None:
    runtime = _RouteRuntime()
    page = RoutePage(runtime=runtime)
    messages = _messages(page)
    try:
        page.route_card.start_edit.setText("Sol")
        page.route_card.jump_edit.setText("50")
        page._calculate()
        assert runtime.started == [("Sol", 50.0)]
        assert page.route_card.cancel_button.isEnabled() is True

        snapshot = build_snapshot()
        runtime.busy_changed.emit(False)
        runtime.route_ready.emit(
            RouteOutcome(snapshot.plan, snapshot.results, snapshot.picks)
        )

        assert page.snapshot is not None
        assert page.snapshot.plan is snapshot.plan
        assert page.route_card.summary.text()
        assert page.route_card.cancel_button.isEnabled() is False
        assert messages
    finally:
        _close(page)


def test_route_page_reports_a_live_failure(qt_app) -> None:
    runtime = _RouteRuntime()
    page = RoutePage(runtime=runtime)
    messages = _messages(page)
    try:
        page.route_card.start_edit.setText("Sol")
        page.route_card.jump_edit.setText("50")
        page._calculate()
        runtime.route_failed.emit("Spansh недоступен: тест")

        assert page.snapshot is None
        assert "Spansh недоступен" in page.route_card.summary.text()
        assert "Spansh недоступен" in messages[-1]
        assert page.route_card.calculate_button.isEnabled() is True
    finally:
        _close(page)


def test_route_page_cancels_a_live_calculation(qt_app) -> None:
    runtime = _RouteRuntime()
    page = RoutePage(runtime=runtime)
    messages = _messages(page)
    try:
        page.route_card.start_edit.setText("Sol")
        page.route_card.jump_edit.setText("50")
        page._calculate()
        page._cancel()
        assert runtime.cancelled is True

        runtime.route_cancelled.emit()
        assert page.snapshot is None
        assert "Расчёт отменён" in messages
        assert page.route_card.cancel_button.isEnabled() is False
        assert page.route_card.calculate_button.isEnabled() is True
    finally:
        _close(page)


def _journal_update(system: str):
    """A journal poll that reports ``system`` as the current one."""
    from stratum_desktop.journal import JournalSnapshot
    from stratum_qt.runtime import JournalUpdate
    from stratum_desktop.journal import JournalReadResult

    snapshot = JournalSnapshot(system=system)
    return JournalUpdate(
        result=JournalReadResult(snapshot=snapshot),
        confirmations={},
        status=f"Журнал: {system}",
    )


def test_a_jump_moves_the_tour_and_copies_the_next_system(qt_app) -> None:
    # The point of the automation: the commander jumps, the page follows, and
    # the system to type into the galaxy map is already on the clipboard.
    from PySide6.QtGui import QGuiApplication

    runtime = _RouteRuntime()
    page = RoutePage(runtime=runtime)
    try:
        page.route_card.start_edit.setText("Sol")
        page.route_card.jump_edit.setText("50")
        page._calculate()
        snapshot = build_snapshot()
        runtime.route_ready.emit(
            RouteOutcome(snapshot.plan, snapshot.results, snapshot.picks)
        )
        hops = snapshot.plan.hops
        page._leg = 0
        page.route_card.show_leg(0)

        runtime.journal_ready.emit(_journal_update(hops[1].system.name))
        qt_app.processEvents()

        assert page._leg == 1
        assert page.route_card.system_select.currentIndex() == 1
        assert QGuiApplication.clipboard().text() == hops[2].system.name
        assert hops[2].system.name in page.route_card.buffer.text()
    finally:
        _close(page)


def test_a_journal_system_off_the_route_changes_nothing(qt_app) -> None:
    # A jump somewhere else must not silently rewrite the tour.
    runtime = _RouteRuntime()
    page = RoutePage(runtime=runtime)
    messages = _messages(page)
    try:
        page.route_card.start_edit.setText("Sol")
        page.route_card.jump_edit.setText("50")
        page._calculate()
        snapshot = build_snapshot()
        runtime.route_ready.emit(
            RouteOutcome(snapshot.plan, snapshot.results, snapshot.picks)
        )
        page._leg = 0
        page.route_card.show_leg(0)

        runtime.journal_ready.emit(_journal_update("Somewhere Else AA-A a1"))
        qt_app.processEvents()

        assert page._leg == 0
        assert page.route_card.system_select.currentIndex() == 0
        assert not any("переключено" in text for text in messages)
    finally:
        _close(page)


def test_a_detour_reports_the_new_leg_without_copying(qt_app) -> None:
    # On the route but not adjacent: move there, but do not claim the next
    # system is the target -- the commander may still be flying a detour.
    from PySide6.QtGui import QGuiApplication

    runtime = _RouteRuntime()
    page = RoutePage(runtime=runtime)
    messages = _messages(page)
    try:
        page.route_card.start_edit.setText("Sol")
        page.route_card.jump_edit.setText("50")
        page._calculate()
        snapshot = build_snapshot()
        runtime.route_ready.emit(
            RouteOutcome(snapshot.plan, snapshot.results, snapshot.picks)
        )
        hops = snapshot.plan.hops
        assert len(hops) > 3
        page._leg = 0
        page.route_card.show_leg(0)
        QGuiApplication.clipboard().setText("sentinel")

        runtime.journal_ready.emit(_journal_update(hops[3].system.name))
        qt_app.processEvents()

        assert page._leg == 3
        assert QGuiApplication.clipboard().text() == "sentinel"
        assert any("переключено" in text for text in messages)
    finally:
        _close(page)


def test_tables_show_headers_before_the_first_result(qt_app) -> None:
    route = RoutePage(runtime=_RouteRuntime())
    try:
        systems = route.results._systems.model()
        assert systems.rowCount() == 0
        assert systems.columnCount() == len(SYSTEM_COLUMNS)
        assert systems.headerData(0, Qt.Horizontal) == SYSTEM_COLUMNS[0].title

        planets = route.results._planets.model()
        assert planets.rowCount() == 0
        assert planets.columnCount() == len(PLANET_COLUMNS)
        assert planets.headerData(0, Qt.Horizontal) == PLANET_COLUMNS[0].title
    finally:
        _close(route)

    runtime = _StubRuntime()
    pages = (
        (NeutronPage, JUMP_COLUMNS),
        (TerraformPage, BODY_COLUMNS),
        (ColonizationPage, COLONY_COLUMNS),
    )
    for page_class, columns in pages:
        page = page_class(runtime=runtime)
        try:
            model = page.table.model()
            assert model.rowCount() == 0
            assert model.columnCount() == len(columns)
            assert model.headerData(0, Qt.Horizontal) == columns[0].title
        finally:
            _close(page)


def test_empty_totals_use_an_honest_placeholder(qt_app) -> None:
    runtime = _StubRuntime()
    pages = (
        (
            NeutronPage,
            ("jumps_tile", "ly_tile", "neutron_tile", "refuel_tile"),
        ),
        (TerraformPage, ("found_tile", "scanned_tile", "radius_tile")),
        (ColonizationPage, ("found_tile", "scanned_tile", "branch_tile")),
    )
    for page_class, tile_names in pages:
        page = page_class(runtime=runtime)
        try:
            for tile_name in tile_names:
                assert getattr(page, tile_name).value.text() == NO_DATA
        finally:
            _close(page)

    stats = StatsPage(runtime=_StubRuntime())
    try:
        for tile in (
            stats.session_credits,
            stats.first_credits,
            stats.total_credits,
            stats.best_day,
        ):
            assert tile.value.text() == NO_DATA
    finally:
        _close(stats)


def test_route_csv_refuses_an_empty_snapshot(qt_app, monkeypatch) -> None:
    page = RoutePage(runtime=_RouteRuntime())
    messages = _messages(page)
    opened: list[bool] = []
    monkeypatch.setattr(
        QFileDialog,
        "getSaveFileName",
        lambda *args, **kwargs: opened.append(True) or ("", ""),
    )
    try:
        page._export()
        assert opened == []
        assert messages[-1] == "Сначала рассчитайте маршрут"
    finally:
        _close(page)


def test_route_csv_exports_every_body_like_tk(
    qt_app, tmp_path, monkeypatch
) -> None:
    page = RoutePage()
    messages = _messages(page)
    target = tmp_path / "route.csv"
    monkeypatch.setattr(
        QFileDialog,
        "getSaveFileName",
        lambda *args, **kwargs: (str(target), "CSV (*.csv)"),
    )
    try:
        snapshot = page.snapshot
        assert snapshot is not None
        page._export()

        raw = target.read_bytes()
        assert raw.startswith(b"\xef\xbb\xbf")
        with target.open("r", encoding="utf-8-sig", newline="") as handle:
            rows = list(csv.reader(handle, delimiter=";"))

        assert rows[0] == [column.title for column in CSV_COLUMNS]
        bodies = [
            scored
            for system in snapshot.results
            for scored in system.bodies
        ]
        assert len(rows) == len(bodies) + 1 == 15
        assert all(len(row) == len(CSV_COLUMNS) for row in rows)

        probabilities = [float(row[8]) for row in rows[1:]]
        assert probabilities == sorted(probabilities, reverse=True)
        assert rows[1][8] == f"{max(s.probability for s in bodies):.4f}"
        assert rows[1][11] == "1"
        assert {row[11] for row in rows[1:] if row[11]} == {
            str(rank) for rank in range(1, 11)
        }
        assert all(
            isinstance(row[9], str) and row[9]
            for row in rows[1:]
        )
        assert messages[-1].startswith("Сохранено планет: 14 ")
    finally:
        _close(page)


def test_route_top_ten_matches_tk_and_keeps_the_buffer_hint(qt_app) -> None:
    page = RoutePage()
    messages = _messages(page)
    clipboard = QGuiApplication.clipboard()
    clipboard.setText("прежнее")
    try:
        snapshot = page.snapshot
        assert snapshot is not None
        assert snapshot.picks
        buffer_before = page.route_card.buffer.text()
        page._copy_top()

        first = snapshot.picks[0]
        lines = clipboard.text().splitlines()
        assert len(lines) == len(snapshot.picks)
        assert lines[0] == (
            f"{first.rank}. {first.system.name} — {first.body.name} — "
            f"{first.probability:.0%}"
        )
        assert page.route_card.buffer.text() == buffer_before
        assert messages[-1] == (
            f"Топ-{len(snapshot.picks)} скопирован в буфер обмена"
        )
    finally:
        _close(page)


def test_settings_find_journal_fills_the_first_usable_candidate(
    qt_app, tmp_path, monkeypatch
) -> None:
    from stratum_qt import settings_page as module

    store = SettingsStore(tmp_path / "data")
    page = SettingsPage(store=store)
    found = tmp_path / "Saved Games" / "Elite Dangerous"
    found.mkdir(parents=True)
    (found / "Journal.2026-11-25T120000.01.log").write_text(
        "{}", encoding="utf-8"
    )
    missing = tmp_path / "no-saved-games"
    monkeypatch.setattr(
        module, "journal_candidates", lambda: [missing, found]
    )
    try:
        page._find_journal()
        assert page.journal_edit.text() == str(found)
        assert "последний: Journal." in page.journal_status.text()

        monkeypatch.setattr(module, "journal_candidates", lambda: [missing])
        page._find_journal()
        assert "не найдены" in page.journal_status.text()
    finally:
        _close(page)


def test_training_apply_stays_above_the_report(qt_app) -> None:
    page = TrainingPage()
    try:
        actions = page.apply_button.parentWidget()
        column = actions.parentWidget().layout()
        assert column.indexOf(actions) < column.indexOf(page._report_text)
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
        assert messages[-1] == "Настройки сохранены"
    finally:
        _close(page)


def test_theme_switch_works_before_a_route_is_calculated(
    qt_app, isolated_runtime
) -> None:
    from stratum_qt import theme

    window = MainWindow(runtime=isolated_runtime)
    try:
        window._apply_theme("light")
        qt_app.processEvents()
        assert theme.PALETTE.name == "light"
        assert window.route_page.snapshot is None
        assert window.route_page.results._systems.model().rowCount() == 0
        assert window._stack.count() == 8
    finally:
        theme.use_theme("dark")
        qt_app.setStyleSheet(theme.stylesheet())
        window.close()
        window.deleteLater()


def test_theme_switch_applies_live_and_keeps_state(
    qt_app, isolated_runtime
) -> None:
    from stratum_qt import theme

    window = MainWindow(runtime=isolated_runtime)
    window.show()
    try:
        snapshot = build_snapshot()
        window.route_page._apply_snapshot(snapshot)
        window.route_page.route_card.start_edit.setText("Sol")
        window.route_page.route_card.jump_edit.setText("22")
        window.neutron_page.start_edit.setText("Sol")
        window.neutron_page.end_edit.setText("VY Canis Majoris")
        window.neutron_page.jump_edit.setText("50")

        old_route = window.route_page
        old_settings = window.settings_page
        stylesheet = qt_app.styleSheet()

        window._show_page("settings")
        window.settings_page.jump_edit.setText("22")
        window.settings_page.theme_light.setChecked(True)
        window.settings_page._save()
        qt_app.processEvents()

        assert theme.PALETTE.name == "light"
        assert qt_app.styleSheet() != stylesheet
        assert window._current_page == "settings"
        assert window.route_page is not old_route
        assert window.settings_page is not old_settings
        assert window._stack.count() == 8

        assert window.route_page.route_card.start_edit.text() == "Sol"
        assert float(window.route_page.route_card.jump_edit.text()) == 22.0
        assert window.route_page.snapshot is not None
        assert window.route_page.snapshot.plan is not None
        assert window.route_page.results._systems.model().rowCount() > 0
        assert window.neutron_page.end_edit.text() == "VY Canis Majoris"
        assert window.settings_page.jump_edit.text() == "22"
        assert window.settings_page.theme_light.isChecked()
    finally:
        #: The palette is process-wide: always restore it for the next test.
        theme.use_theme("dark")
        qt_app.setStyleSheet(theme.stylesheet())
        window.close()
        window.deleteLater()


# ----------------------------------------------------------------- services


def _wait_for(predicate, qt_app, timeout: float = 3.0) -> bool:
    """Pump the event loop until a worker result has been delivered."""
    import time

    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        qt_app.processEvents()
        if predicate():
            return True
        time.sleep(0.01)
    return predicate()


def _service_fixtures() -> tuple[ServiceStatus, ...]:
    return (
        ServiceStatus(
            "spansh_api",
            "Spansh API",
            "https://spansh.co.uk/api",
            True,
            True,
            "HTTP 200",
        ),
        ServiceStatus(
            "spansh_downloads",
            "Spansh downloads",
            "https://downloads.spansh.co.uk/galaxy.json.gz",
            True,
            False,
            "HTTP 503",
        ),
        ServiceStatus(
            "local_database",
            "Локальная база",
            "—",
            False,
            False,
            "Файл не выбран",
        ),
    )


def test_the_service_check_runs_off_the_ui_thread(
    qt_app, isolated_runtime, monkeypatch
) -> None:
    import stratum_qt.runtime as qt_runtime

    checked = _service_fixtures()
    calls: list[dict] = []

    def fake_check_services(**kwargs):
        calls.append(kwargs)
        return checked

    monkeypatch.setattr(
        qt_runtime, "check_services", fake_check_services
    )
    seen: list[tuple] = []
    isolated_runtime.services_ready.connect(seen.append)

    isolated_runtime.refresh_services()
    assert isolated_runtime.service_checking is True
    assert _wait_for(
        lambda: not isolated_runtime.service_checking, qt_app
    )
    assert calls and calls[0]["timeout"] == 6.0
    assert isolated_runtime.service_statuses == checked
    assert seen and seen[-1] == checked
    #: spansh_downloads failed, so the route source is not "Live".
    assert isolated_runtime.service_online() is False


def test_the_service_check_requires_the_route_endpoints(
    qt_app, isolated_runtime, monkeypatch
) -> None:
    import stratum_qt.runtime as qt_runtime

    checked = (
        ServiceStatus(
            "spansh_api",
            "Spansh API",
            "https://spansh.co.uk/api",
            True,
            True,
            "HTTP 200",
        ),
        ServiceStatus(
            "spansh_downloads",
            "Spansh downloads",
            "https://downloads.spansh.co.uk/galaxy.json.gz",
            True,
            True,
            "HTTP 200",
        ),
    )
    monkeypatch.setattr(
        qt_runtime, "check_services", lambda **_kwargs: checked
    )

    isolated_runtime.refresh_services()
    assert _wait_for(
        lambda: not isolated_runtime.service_checking, qt_app
    )
    assert isolated_runtime.service_online() is True


def test_the_services_dialog_mirrors_the_tk_rows(qt_app) -> None:
    statuses = _service_fixtures()
    dialog = ServicesDialog(
        statuses=statuses,
        online=False,
        checking=False,
        source="api",
    )
    try:
        assert dialog.windowTitle() == (
            "Stratum Hunter — доступность сервисов"
        )
        assert dialog._rows["spansh_api"].state.text() == "Доступен"
        assert "HTTP 200" in dialog._rows["spansh_api"].detail.text()
        assert dialog._rows["spansh_downloads"].state.text() == "Недоступен"
        assert (
            dialog._rows["local_database"].state.text()
            == "Не проверялся"
        )
        assert dialog.pill._label.text() == "Offline"
        assert dialog.check_button.text() == "Проверить доступ"
        assert dialog.check_button.isEnabled()
        assert "Spansh API" in dialog.mode.text()

        dialog.set_state(
            statuses, online=True, checking=True, source="api"
        )
        assert dialog.pill._label.text() == "Live"
        assert dialog.check_button.text() == "Проверяю..."
        assert dialog.check_button.isEnabled() is False
        assert dialog.hint_label.text() == "Проверяю сервисы..."

        dialog.set_state(
            statuses, online=False, checking=False, source="database"
        )
        assert "локальная база" in dialog.mode.text()
        assert dialog.check_button.text() == "Проверить доступ"
        assert dialog.check_button.isEnabled()
    finally:
        dialog.close()
        dialog.deleteLater()


def test_the_offline_pill_opens_one_reusable_services_window(
    qt_app, isolated_runtime, monkeypatch
) -> None:
    from PySide6.QtTest import QTest

    calls: list[bool] = []
    monkeypatch.setattr(
        isolated_runtime,
        "refresh_services",
        lambda: calls.append(True),
    )
    window = MainWindow(runtime=isolated_runtime)
    window.show()
    try:
        qt_app.processEvents()
        assert window._services_dialog is None

        QTest.mouseClick(window.top_bar.offline, Qt.LeftButton)
        qt_app.processEvents()

        dialog = window._services_dialog
        assert dialog is not None
        assert dialog.isVisible()
        #: Nothing has been checked yet, so opening the window starts a check.
        assert calls == [True]
        assert len(dialog._rows) == len(
            isolated_runtime.service_statuses
        )

        QTest.mouseClick(window.top_bar.offline, Qt.LeftButton)
        qt_app.processEvents()
        assert window._services_dialog is dialog
        assert calls == [True]
    finally:
        window.close()
        window.deleteLater()
        qt_app.processEvents()


def test_the_settings_button_opens_the_services_window(
    qt_app, isolated_runtime, monkeypatch
) -> None:
    calls: list[bool] = []
    monkeypatch.setattr(
        isolated_runtime,
        "refresh_services",
        lambda: calls.append(True),
    )
    window = MainWindow(runtime=isolated_runtime)
    window.show()
    try:
        qt_app.processEvents()
        window._show_page("settings")
        qt_app.processEvents()

        window.settings_page.services_requested.emit()
        qt_app.processEvents()

        assert window._services_dialog is not None
        assert window._services_dialog.isVisible()
        assert calls == [True]
    finally:
        window.close()
        window.deleteLater()
        qt_app.processEvents()


def test_saving_api_settings_starts_a_service_check(
    qt_app, isolated_runtime, monkeypatch
) -> None:
    calls: list[bool] = []
    monkeypatch.setattr(
        isolated_runtime,
        "refresh_services",
        lambda: calls.append(True),
    )
    page = SettingsPage(runtime=isolated_runtime)
    messages: list[str] = []
    page.notified.connect(messages.append)
    try:
        page.source_api.setChecked(True)
        page.database_edit.setText("")
        page._save()

        assert calls == [True]
        assert messages == ["Настройки сохранены"]
    finally:
        _close(page)


def test_a_theme_switch_drops_the_services_window(
    qt_app, isolated_runtime, monkeypatch
) -> None:
    from stratum_qt import theme

    monkeypatch.setattr(
        isolated_runtime, "refresh_services", lambda: None
    )
    window = MainWindow(runtime=isolated_runtime)
    window.show()
    try:
        qt_app.processEvents()
        window._open_services()
        qt_app.processEvents()
        assert window._services_dialog is not None

        window._apply_theme("light")
        qt_app.processEvents()

        assert window._services_dialog is None
        assert theme.PALETTE.name == "light"
        assert window.top_bar.offline._label.text() == "Offline"
    finally:
        theme.use_theme("dark")
        qt_app.setStyleSheet(theme.stylesheet())
        window.close()
        window.deleteLater()
        qt_app.processEvents()


# ------------------------------------------------------------------ training


def test_learning_stages_a_candidate_and_apply_publishes(
    isolated_runtime, monkeypatch
) -> None:
    """``learn`` only stages; ``apply_model`` writes model.json."""
    import stratum_qt.runtime as qt_runtime
    from stratum_desktop.labeling import LabelReport
    from stratum_desktop.model import FEATURE_NAMES, LogisticScorer
    from stratum_desktop.publication import (
        DatasetReport,
        PublicationOutcome,
    )

    runtime = isolated_runtime
    runtime.results = [object()]
    scorer = LogisticScorer(weights=(0.0,) * len(FEATURE_NAMES))
    outcome = PublicationOutcome(
        scorer=scorer,
        reason="holdout пройден",
        dataset_hash="dataset-hash",
    )
    dataset = DatasetReport()
    monkeypatch.setattr(
        runtime, "learning_dataset", lambda: ([], dataset, LabelReport())
    )
    monkeypatch.setattr(
        qt_runtime,
        "evaluate_publication",
        lambda *_args, **_kwargs: outcome,
    )
    monkeypatch.setattr(runtime, "refresh_training", lambda: None)
    monkeypatch.setattr(runtime, "refresh_stats", lambda: None)

    assert runtime.learn([]) is True
    assert runtime._pending_publication is outcome
    assert runtime._pending_dataset is dataset
    assert not runtime.paths.model.exists()

    runtime.results = []
    assert runtime.apply_model() is True
    assert runtime.paths.model.is_file()
    saved = runtime.model_store.load()
    assert isinstance(saved, LogisticScorer)
    assert saved.version == 1
    assert saved.dataset_hash == "dataset-hash"
    assert runtime._pending_publication is None


def test_training_mode_and_ips_are_saved_without_a_network_check(
    isolated_runtime, monkeypatch
) -> None:
    runtime = isolated_runtime
    monkeypatch.setattr(runtime, "refresh_journal", lambda **_kwargs: None)
    monkeypatch.setattr(runtime, "refresh_services", lambda: None)

    runtime.set_training_mode(True)
    assert runtime.settings.training_mode is True
    assert runtime.settings_store.load().training_mode is True

    runtime.set_ips_weighting(True)
    assert runtime.settings.ips_weighting is True
    assert runtime.settings_store.load().ips_weighting is True

    #: IPS stays off until there is a feedback history to weight; the saved
    #: checkbox alone must not turn the guard into a silent no-op.
    _rows, dataset, _labels = runtime.learning_dataset()
    assert dataset.row_weights == ()
    assert "IPS не включён" in dataset.weighting_note


# ------------------------------------------------------- shared page pieces


def test_the_job_pages_share_one_scaffolding(qt_app) -> None:
    """The live job pages inherit the slots instead of copying them."""
    runtime = _StubRuntime()
    pages = (
        (NeutronPage, "calculate_button", "neutron"),
        (TerraformPage, "search_button", "terraform"),
        (ColonizationPage, "new_button", "colonization"),
    )
    for page_class, primary_name, group in pages:
        page = page_class(runtime=runtime)
        try:
            assert isinstance(page, JobPage)
            for slot in (
                "_cancel",
                "_set_busy",
                "_on_progress",
                "_on_failed",
                "_on_cancelled",
            ):
                assert getattr(page_class, slot) is getattr(JobPage, slot), (
                    page_class.__name__,
                    slot,
                )

            primary = getattr(page, primary_name)
            runtime.cancelled = False
            runtime.busy_changed.emit(True)
            assert primary.isEnabled() is False
            assert page.cancel_button.isEnabled() is True
            runtime.busy_changed.emit(False)
            assert primary.isEnabled() is True
            assert page.cancel_button.isEnabled() is False

            getattr(runtime, f"{group}_progress").emit(0.42, "сорок два")
            assert page.progress.bar.value() == 42
            assert page.status.text() == "сорок два"
            assert page.progress.isHidden() is False

            getattr(runtime, f"{group}_failed").emit("нет сети")
            assert "нет сети" in page.status.text()
            assert page.progress.isHidden() is True

            runtime.busy_changed.emit(True)
            page.cancel_button.click()
            assert runtime.cancelled is True
            getattr(runtime, f"{group}_cancelled").emit()
            assert page.status.text() == page.STATUS_CANCELLED
        finally:
            _close(page)

    assert progress_percent(None) == 0
    assert progress_percent(-1.0) == 0
    assert progress_percent(0.425) == 42
    assert progress_percent(2.0) == 100


def test_the_route_page_uses_the_shared_page_shell(qt_app) -> None:
    page = RoutePage(runtime=_RouteRuntime())
    try:
        assert isinstance(page.shell, PageScroll)
        assert page.route_card.parent() is page.shell.left
        assert page.ship_card.parent() is page.shell.right
    finally:
        _close(page)


def test_refreshes_reuse_one_table_model(qt_app) -> None:
    table = DataTable()
    try:
        model = table.set_spec(
            [Column("A", 80), Column("B", 80)], [["1", "2"]]
        )
        assert table.set_rows([["3", "4"]]) is model
        assert table.model() is model
        assert model.rowCount() == 1
        assert model.index(0, 0).data() == "3"
    finally:
        table.deleteLater()

    stats = StatsPage()
    try:
        stats_model = stats.table.model()
        stats._refresh()
        assert stats.table.model() is stats_model
        assert stats_model.rowCount() > 0
    finally:
        _close(stats)

    training = TrainingPage()
    try:
        review_model = training.review_table.model()
        training._refresh_reviews()
        assert training.review_table.model() is review_model
    finally:
        _close(training)

    card = ResultsCard()
    try:
        snapshot = build_snapshot()
        card.set_snapshot(snapshot)
        systems = card._systems.model()
        planets = card._planets.model()
        card.set_snapshot(snapshot)
        assert card._systems.model() is systems
        assert card._planets.model() is planets
        assert systems.rowCount() > 0
        assert planets.rowCount() > 0
    finally:
        card.close()
        card.deleteLater()


def test_stats_keeps_a_focused_credits_edit(qt_app) -> None:
    page = StatsPage()
    messages = _messages(page)
    page.show()
    try:
        qt_app.processEvents()
        page.credits_edit.setFocus()
        qt_app.processEvents()
        assert page.credits_edit.hasFocus()

        page.credits_edit.setText("777")
        page._new_session()
        assert page.credits_edit.text() == "777"

        page.credits_edit.clearFocus()
        qt_app.processEvents()
        assert page.snapshot.credits_per_stratum == 777
        assert any("777" in message for message in messages)
    finally:
        page.hide()
        _close(page)


# --------------------------------------------------------------------------- #
# Mining page: the core card
# --------------------------------------------------------------------------- #


def _prospects_for_page() -> tuple:
    """Eight readings in one ring, the seventh of them a core."""
    from stratum_desktop.journal import ProspectedAsteroid

    readings = []
    for index in range(8):
        readings.append(
            ProspectedAsteroid(
                system_id64=1,
                body_name="Diso 4 A Ring",
                materials=(("monazite", 20.0),),
                content="medium",
                remaining=100.0,
                motherlode="Monazite" if index == 6 else "",
            )
        )
    return tuple(readings)


def test_mining_page_shows_the_core_card_from_the_journal(qt_app) -> None:
    from stratum_desktop.journal import JournalSnapshot

    runtime = _StubRuntime()
    runtime.journal_snapshot = JournalSnapshot(prospects=_prospects_for_page())
    page = MiningPage(runtime=runtime)
    try:
        page.refresh_cores()

        assert page.core_tile.value.text() == "8"
        assert page.cores_tile.value.text() == "1"
        assert page.cost_tile.value.text() == "8.0"
        assert "зоне кластера" in page.core_hint.text()
        assert page.core_table.model().rowCount() == 1
    finally:
        _close(page)


def test_mining_page_core_table_lists_the_ring_cost(qt_app) -> None:
    from stratum_desktop.journal import JournalSnapshot

    runtime = _StubRuntime()
    runtime.journal_snapshot = JournalSnapshot(prospects=_prospects_for_page())
    page = MiningPage(runtime=runtime)
    try:
        page.refresh_cores()
        model = page.core_table.model()

        assert model.rowCount() == 1
        assert model.columnCount() == len(CORE_COLUMNS)
        assert model.index(0, 0).data() == "Diso 4 A Ring"
        assert model.index(0, 1).data() == "8"
        assert model.index(0, 2).data() == "1"
        assert model.index(0, 3).data() == "8"
    finally:
        _close(page)


def test_mining_page_without_readings_says_so(qt_app) -> None:
    runtime = _StubRuntime()
    page = MiningPage(runtime=runtime)
    try:
        page.refresh_cores()

        assert page.core_tile.value.text() == NO_DATA
        assert page.cores_tile.value.text() == NO_DATA
        assert "замеров мало" in page.core_hint.text()
        assert page.core_table.model().rowCount() == 0
    finally:
        _close(page)


def test_the_core_card_does_not_promise_what_the_game_hides(qt_app) -> None:
    # The wording must stay a measurement, never a prediction: the game reveals
    # a core only after the limpet lands, so "will be" would be a lie.
    from stratum_desktop.journal import JournalSnapshot

    runtime = _StubRuntime()
    runtime.journal_snapshot = JournalSnapshot(prospects=_prospects_for_page())
    page = MiningPage(runtime=runtime)
    try:
        page.refresh_cores()
        text = page.core_hint.text().casefold()

        assert "по вашим журналам" in text or "зоне кластера" in text
        assert "гарант" not in text
        assert "точно" not in text
    finally:
        _close(page)

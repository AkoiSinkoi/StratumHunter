"""Main window shell for the Qt application."""

from __future__ import annotations

import math

from PySide6.QtCore import QPointF, Qt, QTimer
from PySide6.QtGui import QColor, QIcon, QPainter, QPixmap, QPolygonF
from PySide6.QtWidgets import (
    QApplication,
    QHBoxLayout,
    QMainWindow,
    QMessageBox,
    QStackedWidget,
    QVBoxLayout,
    QWidget,
)

from . import theme
from .chrome import IconRail, Toast, TopBar
from stratum_desktop.overlay_model import overlay_view
from stratum_desktop.updater import clear_update_log, read_update_log
from .colonization_page import ColonizationPage
from .neutron_page import NeutronPage
from .route_page import RoutePage
from .runtime import StratumRuntime
from .services_dialog import ServicesDialog
from .settings_page import SettingsPage
from .stats_page import StatsPage
from .mining_page import MiningPage
from .overlay_window import Overlay, available, game_window_handle
from .terraform_page import TerraformPage
from .theme import PALETTE
from .training_page import TrainingPage
from .widgets import Backdrop
from . import __version__


def app_icon() -> QIcon:
    pixmap = QPixmap(64, 64)
    pixmap.fill(Qt.transparent)
    painter = QPainter(pixmap)
    painter.setRenderHint(QPainter.Antialiasing, True)
    polygon = QPolygonF(
        [
            QPointF(
                32 + 28 * math.cos(math.radians(-90 + 60 * i)),
                32 + 28 * math.sin(math.radians(-90 + 60 * i)),
            )
            for i in range(6)
        ]
    )
    painter.setBrush(QColor(PALETTE.panel_bg))
    painter.setPen(QColor(PALETTE.accent_fg))
    painter.drawPolygon(polygon)
    painter.setPen(QColor(PALETTE.accent_fg))
    painter.drawLine(22, 32, 42, 32)
    painter.drawLine(32, 22, 32, 42)
    painter.end()
    return QIcon(pixmap)


class MainWindow(QMainWindow):
    PAGES = (
        ("route", 0),
        ("neutron", 1),
        ("terraform", 2),
        ("colonization", 3),
        ("mining", 4),
        ("stats", 5),
        ("training", 6),
        ("settings", 7),
    )

    #: Pages whose functionality is not finished.  They stay in the tree and in
    #: ``PAGES`` so the code keeps compiling and the tests keep covering it, but
    #: the release hides them from the rail: a page that half-works is worse than
    #: a page that is not there, because the commander cannot tell which half.
    #:
    #: * ``mining`` — rings are exact (Spansh names the minerals), but the
    #:   surface mode can only count locations, never the mineral inside;
    #: * ``colonization`` — the claim rules and the branch work, but logistics
    #:   cannot say a tonnage, because the market rows are empty in the data.
    HIDDEN_PAGES: frozenset[str] = frozenset({"mining", "colonization"})

    #: Set to False to show every page, for development and for the self-test.
    HIDE_INCOMPLETE = True

    def __init__(self, runtime: StratumRuntime | None = None) -> None:
        super().__init__()
        self.setWindowTitle(f"Stratum Hunter {__version__}")
        self.setWindowIcon(app_icon())
        self.resize(1320, 900)
        self.setMinimumSize(980, 640)

        #: Tests inject a runtime with a temporary data directory and an empty
        #: journal reader; the normal entry point still owns its runtime.
        self.runtime = runtime if runtime is not None else StratumRuntime(self)
        self._current_page = "route"
        self._shell: QWidget | None = None
        self._pages: dict[str, QWidget] = {}
        self._services_dialog: ServicesDialog | None = None

        self._backdrop = Backdrop(self)
        self.setCentralWidget(self._backdrop)
        self._root = QHBoxLayout(self._backdrop)
        self._root.setContentsMargins(0, 0, 0, 0)
        self._root.setSpacing(0)
        self._toast = Toast(self._backdrop)

        self._build_shell("route")

        #: Stable runtime wiring belongs to the window, not to a shell that a
        #: theme switch may replace.  Rebuilds keep sending through these
        #: indirections so a fresh top bar or toast still receives the events.
        self.runtime.notified.connect(self._notify)
        self.runtime.question_requested.connect(self._ask_more_time)
        self.runtime.stream_state.connect(self._stream_state)
        self.runtime.services_ready.connect(self._services_ready)
        self.runtime.services_checking.connect(self._services_checking)
        self.runtime.journal_ready.connect(self._refresh_overlay)
        self._overlay = None
        self._overlay_ready = False
        #: The previous update's helper log, kept when it failed.
        self._last_update_lines: tuple[str, ...] = ()
        self._update_failure = None
        self.runtime.start()
        # Deferred by a tick: the swap helper runs after this process exits, so
        # its verdict can only be read on the next start, and the window must be
        # up before a toast can be placed on it.
        QTimer.singleShot(700, self._report_last_update)

    # ------------------------------------------------------------------ shell

    @classmethod
    def default_hidden_pages(cls) -> frozenset[str]:
        """The pages this build hides by default, or nothing when complete."""
        return cls.HIDDEN_PAGES if cls.HIDE_INCOMPLETE else frozenset()

    def hidden_pages(self) -> frozenset[str]:
        """Pages the rail does not offer, honouring the commander's override.

        The pages are hidden because they are unfinished, not because they are
        broken: hiding one with no way to reach it makes the reason invisible
        and the work unverifiable.  A setting that offers them is honest about
        both facts.
        """
        hidden = self.default_hidden_pages()
        if not hidden:
            return frozenset()
        settings = getattr(self.runtime, "settings", None)
        if getattr(settings, "show_unfinished_pages", False):
            return frozenset()
        return hidden
    def _build_shell(self, current_page: str) -> None:
        """Create the rail, top bar, pages and per-shell connections."""
        shell = QWidget(self._backdrop)
        layout = QHBoxLayout(shell)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)

        self._rail = IconRail(hidden=self.hidden_pages())
        layout.addWidget(self._rail)

        main = QWidget()
        main_column = QVBoxLayout(main)
        main_column.setContentsMargins(0, 0, 0, 0)
        main_column.setSpacing(0)
        self.top_bar = TopBar()
        main_column.addWidget(self.top_bar)
        self._stack = QStackedWidget()
        main_column.addWidget(self._stack, stretch=1)
        layout.addWidget(main, stretch=1)

        self.route_page = RoutePage(runtime=self.runtime)
        self.neutron_page = NeutronPage(runtime=self.runtime)
        self.terraform_page = TerraformPage(runtime=self.runtime)
        self.colonization_page = ColonizationPage(runtime=self.runtime)
        self.mining_page = MiningPage(runtime=self.runtime)
        self.stats_page = StatsPage(runtime=self.runtime)
        self.training_page = TrainingPage(runtime=self.runtime)
        self.settings_page = SettingsPage(runtime=self.runtime)
        self._pages = {
            "route": self.route_page,
            "neutron": self.neutron_page,
            "terraform": self.terraform_page,
            "colonization": self.colonization_page,
            "mining": self.mining_page,
            "stats": self.stats_page,
            "training": self.training_page,
            "settings": self.settings_page,
        }
        for page in self._pages.values():
            self._stack.addWidget(page)

        self._rail.selected.connect(self._show_page)
        self.route_page.review_requested.connect(self._open_training_review)
        self.settings_page.saved.connect(self._settings_saved)
        #: The updater must close the application for the swap helper to run:
        #: Windows keeps the running EXE locked, so the file cannot be replaced
        #: while this process is alive.
        self.settings_page.graceful_quit = self._quit_for_update
        self.settings_page.services_requested.connect(self._open_services)
        self.top_bar.services_requested.connect(self._open_services)
        for page in self._pages.values():
            page.notified.connect(self._notify)

        #: Reflect the state the runtime already has; a rebuild must not look
        #: like the journal went away.
        self.top_bar.set_journal_state(
            self.runtime.journal_snapshot is not None, False
        )
        self.top_bar.set_api_state(self.runtime.service_online())
        self._rail.set_active(current_page)
        self._show_page(current_page)
        self._toast.raise_()

        old = self._shell
        self._root.addWidget(shell)
        self._shell = shell
        if old is not None:
            self._root.removeWidget(old)
            old.hide()
            #: Deferred, because the settings page emits ``saved`` from inside
            #: its own slot; deleting it synchronously would crash.
            old.deleteLater()

    def _notify(self, text: str) -> None:
        self._toast.show_message(text)

    def _stream_state(self, online: bool, reading: bool = False) -> None:
        self.top_bar.set_journal_state(online, reading)

    def _services_ready(self, statuses) -> None:  # noqa: ANN001 - tuple
        """Paint the Live/Offline pill and refresh an open status window."""
        self.top_bar.set_api_state(self.runtime.service_online())
        dialog = self._services_dialog
        if dialog is not None:
            dialog.set_state(
                statuses,
                online=self.runtime.service_online(),
                checking=self.runtime.service_checking,
                source=self.runtime.service_source(),
            )

    def _services_checking(self, checking: bool) -> None:
        dialog = self._services_dialog
        if dialog is not None:
            dialog.set_state(
                self.runtime.service_statuses,
                online=self.runtime.service_online(),
                checking=checking,
                source=self.runtime.service_source(),
            )

    def _open_services(self) -> None:
        """Open the non-modal window Tk shows from its Offline pill."""
        dialog = self._services_dialog
        if dialog is not None:
            dialog.show()
            dialog.raise_()
            dialog.activateWindow()
            self._services_ready(self.runtime.service_statuses)
            return
        dialog = ServicesDialog(
            self,
            statuses=self.runtime.service_statuses,
            online=self.runtime.service_online(),
            checking=self.runtime.service_checking,
            source=self.runtime.service_source(),
        )
        dialog.check_requested.connect(self.runtime.refresh_services)
        dialog.finished.connect(self._services_closed)
        self._services_dialog = dialog
        dialog.show()
        if (
            not any(
                item.checked for item in self.runtime.service_statuses
            )
            and not self.runtime.service_checking
        ):
            self.runtime.refresh_services()

    def _services_closed(self, _result: int = 0) -> None:
        dialog = self._services_dialog
        self._services_dialog = None
        if dialog is not None:
            #: The window is non-modal and may be reopened many times; drop
            #: the closed copy instead of leaving a hidden child behind.
            dialog.deleteLater()

    # ------------------------------------------------------------------ theme

    def _settings_saved(self, settings) -> None:  # noqa: ANN001 - Settings
        """Apply a theme the settings page just persisted."""
        if settings.theme != theme.PALETTE.name:
            self._apply_theme(settings.theme)

    def _quit_for_update(self) -> None:
        """Let the pending swap helper replace this executable.

        Deferred by a moment so the toast that says "closing for the update"
        reaches the screen before the window disappears.  The helper is already
        running and waits for this PID to exit.
        """
        QTimer.singleShot(600, self._quit_now)

    def _quit_now(self) -> None:
        app = QApplication.instance()
        if app is not None:
            app.quit()
        else:  # pragma: no cover - only when the window runs without an app
            self.close()

    def _capture_theme_state(self) -> dict[str, object]:
        pages: dict[str, object] = {}
        for key, page in self._pages.items():
            capture = getattr(page, "theme_state", None)
            if callable(capture):
                pages[key] = capture()
        return {
            "page": self._current_page,
            "pages": pages,
            "toast": self._toast.text(),
        }

    def _restore_theme_state(self, state: dict[str, object]) -> None:
        saved_pages = state.get("pages", {})
        for key, page_state in saved_pages.items():  # type: ignore[union-attr]
            page = self._pages.get(key)
            restore = getattr(page, "restore_theme_state", None)
            if callable(restore):
                restore(page_state)
        page_key = str(state.get("page", "route"))
        self._show_page(page_key)
        toast = str(state.get("toast", ""))
        if toast:
            self._notify(toast)

    def _apply_theme(self, name: str) -> None:
        """Swap the palette and rebuild the shell without losing user state."""
        state = self._capture_theme_state()
        if self._services_dialog is not None:
            #: Tk drops the status window on a rebuild; the dialog is bound to
            #: the old palette, so it is reopened fresh from the new pill.
            self._services_dialog.close()
            self._services_dialog = None
        theme.use_theme(name)
        app = QApplication.instance()
        if app is not None:
            app.setStyleSheet(theme.stylesheet())
        self.setWindowIcon(app_icon())
        self._toast.restyle()
        self._backdrop.update()
        self._build_shell(str(state["page"]))
        self._restore_theme_state(state)
        self._notify(f"Тема интерфейса: {theme.PALETTE.title}")

    # --------------------------------------------------------------- handlers

    def _ask_more_time(self, text: str) -> None:
        answer = QMessageBox.question(
            self,
            "Продолжить поиск",
            text,
            QMessageBox.Yes | QMessageBox.No,
            QMessageBox.No,
        )
        self.runtime.answer_question(answer == QMessageBox.Yes)

    def closeEvent(self, event) -> None:  # noqa: ANN001 - Qt override
        #: ``stop`` is bounded: it cancels the running job, answers a waiting
        #: question and drains the pool for at most ``SHUTDOWN_WAIT_MS``, so a
        #: stuck network call cannot freeze the close.
        self._close_overlay()
        page = getattr(self, "settings_page", None)
        if page is not None and hasattr(page, "stop_workers"):
            page.stop_workers()
        self.runtime.stop()
        super().closeEvent(event)

    # ---------------------------------------------------------------- overlay

    def _refresh_overlay(self, update: object) -> None:
        """Repaint the HUD from the latest journal poll.

        Built lazily: a commander who never turns the overlay on never pays for
        a second topmost window, and the settings value can change without a
        restart because this is re-read on every poll.
        """
        settings = self.runtime.settings
        if not getattr(settings, "overlay_enabled", False):
            self._close_overlay()
            return
        snapshot = getattr(update, "snapshot", None)
        view = overlay_view(
            snapshot,
            limit=int(getattr(settings, "overlay_max_rows", 8) or 8),
        )
        if self._overlay is None:
            if not available():
                return
            self._overlay = Overlay()
            handle = 0
            if getattr(settings, "overlay_follow_game", True):
                handle = game_window_handle()
            self._overlay.attach_game(handle)
        self._overlay.set_view(view)

    def _close_overlay(self) -> None:
        if self._overlay is not None:
            self._overlay.close()
            self._overlay = None

    def _report_last_update(self) -> None:
        """Tell the commander how the previous update went.

        The helper runs after the application exits, so this is the only place
        its result can reach a human.  Before this the failure mode was silent:
        the window closed, the swap failed, and the next start looked normal.
        The log is cleared once shown, so a single failure is not announced on
        every start afterwards.
        """
        outcome = read_update_log()
        if not outcome.ran:
            return
        message = outcome.message()
        if message:
            self._notify(message)
        if outcome.failed and outcome.lines:
            # The reason is the useful part of a failure and the helper already
            # wrote it; keep it reachable instead of dropping it with the toast.
            self._last_update_lines = outcome.lines
            self._update_failure = outcome
        page = getattr(self, "settings_page", None)
        if page is not None and hasattr(page, "show_previous_update"):
            page.show_previous_update(outcome)
        clear_update_log()

    def _show_page(self, key: str) -> None:
        #: A hidden page must not be reachable even through restored state or a
        #: stale settings value: fall back to the route page instead of showing
        #: a screen the rail does not offer.
        if key in self.hidden_pages():
            key = "route"
        for page_key, index in self.PAGES:
            if page_key == key:
                self._stack.setCurrentIndex(index)
                self._rail.set_active(key)
                self._current_page = key
                return

    def _open_training_review(self) -> None:
        self._show_page("training")
        self.training_page.focus_review()

    def resizeEvent(self, event) -> None:  # noqa: ANN001 - Qt override
        super().resizeEvent(event)
        if hasattr(self, "_toast"):
            self._toast._reposition()


__all__ = ["MainWindow", "app_icon"]

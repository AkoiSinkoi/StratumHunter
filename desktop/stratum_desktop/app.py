"""Window, worker threads and the learning loop glue."""

from __future__ import annotations

import csv
import os
import queue
import threading
import time
import tkinter as tk
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from tkinter import filedialog, messagebox, simpledialog, ttk
from typing import Any
from urllib.parse import urlparse

from . import __version__
from .connectivity import (
    FRONTIER_KEY,
    SPANSH_DOWNLOADS,
    FrontierMonitor,
    ServiceStatus,
    all_online,
    check_database,
    check_services,
    default_statuses,
)
from .active import labelled_system_ids
from .downloader import DownloadCancelled, DownloadError, download
from .arrival import ArrivalSummary, build_arrival_summary
from .bias import build_propensity_report
from .feedback import FeedbackError, FeedbackHistory, FeedbackStore
from .labeling import (
    BodyLabel,
    LabelReport,
    Surprise,
    apply_labels,
    label_history,
)
from .galaxy import (
    ApiGalaxy,
    BodySearchPage,
    Galaxy,
    GalaxyError,
    RouteWaypoint,
    StationSearchPage,
    SystemRef,
    SystemSearchPage,
    open_galaxy,
)
from .colonization import (
    Branch,
    ColonizationCancelled,
    ColonizationQuery,
    ColonizationResult,
    collect_colony_systems,
)
from .importer import DumpError, ImportCancelled, import_dump
from .journal import (
    JournalProbe,
    JournalReadResult,
    JournalReader,
    JournalSnapshot,
    default_journal_directory,
    journal_candidates,
    probe_directory,
)
from .learning import (
    ObservationStore,
    SystemObservation,
    load_seed,
    merge_observations,
    seed_training_rows,
)
from .model import (
    FEATURES_VERSION,
    LogisticScorer,
    PriorScorer,
    Scorer,
    TrainingRow,
    report,
)
from .modes import RouteOptions, mode_spec
from .neutron import (
    NeutronRoute,
    NeutronRouteError,
    profile_for_range,
    route_from_payload,
)
from .planner import (
    TOUR_SYSTEMS,
    TOUR_TIME_BUDGET,
    BodyScore,
    PlanCancelled,
    PlannerError,
    PlanetPick,
    RoutePlan,
    SystemCandidates,
    collect_candidates,
    plan_from_waypoints,
    plan_route,
    plan_system_tour,
    top_planets,
)
from .publication import (
    DatasetReport,
    PublicationOutcome,
    build_feedback_dataset,
    evaluate_publication,
)
from .reviews import (
    RESOLUTION_UNREVIEWED,
    ReviewEntry,
    ReviewError,
    ReviewState,
    ReviewStore,
)
from .rules import RulePack, RulePackError, load_rule_pack
from .services_window import ServicesWindow
from .settings import Settings, SettingsStore, default_data_directory
from .ships import ShipContext, ShipStore, ship_profile
from .snapshots import snapshot_plans
from .state import AppPaths, ModelStore
from .stats import Confirmation, StatsStore, observation_key
from .tabs_route import RouteTab
from .tabs_colonization import ColonizationTab
from .tabs_neutron import NeutronTab
from .tabs_settings import SettingsTab
from .tabs_stats import StatsTab
from .tabs_terraform import TerraformTab
from .tabs_training import TrainingTab
from .terraform import (
    TerraformCancelled,
    TerraformQuery,
    TerraformResult,
    collect_terraform_hits,
)
from .theme import DISPLAY_FONT_FAMILY, get_theme
from .widgets import (
    GradientCanvas,
    NavEntry,
    NavigationRail,
    PageScroller,
    StatusPill,
    SystemMenu,
    add_backdrop,
    apply_styles,
)
from .window_chrome import WINDOW_ALPHA, apply_window_alpha, apply_window_chrome

#: The bubble's edge, in light years from Sol.  Inside it almost every planet
#: has already been visited by somebody, so a Stratum found there is a find
#: without the first-footfall bonus.  The tour promises that bonus at every stop,
#: so a start inside the bubble is refused with an explanation -- there is no
#: weaker route on offer.
MIN_TARGET_DISTANCE_FROM_SOL = 3000.0

#: The journal is a local text file that grows while the game runs.  Polling it
#: every few seconds is enough for the route marker; the dashboard polls its own
#: ``status.json`` on a slower five-second timer.
JOURNAL_POLL_MS = 3000

#: The Live/Offline pill blinks at 650 ms.  The journal stream lamp uses the
#: same rhythm while connected and twice as fast while a read is in progress.
STREAM_BLINK_MS = 325
STREAM_IDLE_BLINK_MS = 650

#: Reading the file is synchronous and finishes long before the eye can see
#: it.  Hold the fast pulse briefly so the event is actually visible.
STREAM_READ_HOLD_MS = 1200

#: Above this many bytes a read runs on a worker thread.  Incremental deltas
#: are normally a few kilobytes; the first read of an existing journal, or a
#: rotation to a full one, is the case that must not freeze the window.
JOURNAL_ASYNC_BYTES = 1024 * 1024


@dataclass
class _JournalGroup:
    """Confirmed finds of one system inside the current journal snapshot."""

    system_id64: int = 0
    system_name: str = ""
    markers: set[str] = field(default_factory=set)
    names: dict[str, str] = field(default_factory=dict)
    observed_at: str = ""


def bubble_warning(system: SystemRef) -> str:
    """The refusal text for a start inside the bubble, else ``""``.

    A Stratum inside 3000 ly is nearly always a rediscovery: the region has been
    mapped by other commanders, so the body was landed on before and the find
    brings no first-footfall bonus.  The tour promises that every stop still has
    its first step, and the galaxy-wide footfall flag is a journal field no
    catalogue publishes -- the distance from Sol is the only guard there is.  A
    start inside it therefore cannot be routed without a doubt, and a doubtful
    route is refused outright rather than quietly degraded.
    """
    if system.distance_from_sol > MIN_TARGET_DISTANCE_FROM_SOL:
        return ""
    return (
        f"«{system.name}» в {system.distance_from_sol:.0f} св. лет от Солнца.\n\n"
        f"Маршрут не построен: внутри {MIN_TARGET_DISTANCE_FROM_SOL:.0f} св. лет "
        "почти все планеты уже кем-то посещены, и первый шаг там не "
        "подтверждён.  Сомнительные системы отбрасываются сразу, даже "
        "прибыльные: лучше короткий маршрут со стопроцентной ставкой, чем "
        "облёт, где часть планет окажется уже посещённой.\n\n"
        f"Перебазируйтесь за {MIN_TARGET_DISTANCE_FROM_SOL:.0f} св. лет от "
        "Солнца и повторите расчёт."
    )


@dataclass
class PendingQuestion:
    """A modal question a worker asks the window thread and waits for.

    Only the window thread may open a dialog, and the worker's only line to it
    is the queue, so the two are joined by an event: the worker posts the
    question and waits, ``_drain_queue`` shows it and fills ``answer``.
    """

    text: str
    title: str = "Продолжить поиск"
    answer: bool = False
    done: threading.Event = field(default_factory=threading.Event)



class StratumApp:
    def __init__(
        self,
        root: tk.Tk,
        *,
        service_checker: Callable[..., tuple[ServiceStatus, ...]] = check_services,
        journal_reader: JournalReader | None = None,
    ) -> None:
        self.root = root
        self._service_checker = service_checker
        self._journal_reader = journal_reader or JournalReader()
        self.paths = AppPaths(default_data_directory()).ensure()
        self.settings_store = SettingsStore(self.paths.directory)
        self.settings = self.settings_store.load()
        #: Problems found in the profile files before the window existed.
        self.startup_warnings = list(self.settings_store.warnings)
        self.theme = get_theme(self.settings.theme)
        self.observations = ObservationStore(self.paths.observations)
        self.feedback_store: FeedbackStore | None = None
        self._feedback_error = ""
        try:
            self.feedback_store = FeedbackStore(self.paths.feedback)
        except FeedbackError as exc:
            self.startup_warnings.append(f"feedback.jsonl отключён: {exc}")
        self.review_store: ReviewStore | None = None
        self.reviews = ReviewState()
        try:
            self.review_store = ReviewStore(self.paths.reviews)
            self.reviews = self.review_store.load()
            self.startup_warnings.extend(
                f"surprise-reviews.jsonl: {warning}"
                for warning in self.reviews.warnings
            )
        except ReviewError as exc:
            self.startup_warnings.append(f"surprise-reviews.jsonl отключён: {exc}")
        self.model_store = ModelStore(self.paths.model)
        self.scorer: Scorer = self.model_store.load()
        self.startup_warnings.extend(self.model_store.warnings)
        self.stats_store = StatsStore(self.paths.stats)
        self.stats_store.load()
        self.startup_warnings.extend(self.stats_store.warnings)
        self.ship_store = ShipStore(self.paths.ships)
        self.ship_store.load()
        self.startup_warnings.extend(self.ship_store.warnings)
        self._ship_store_error = ""
        self.seed = load_seed()
        #: The species rules behind the body card.  A damaged pack must not stop
        #: the planner: the gate is independent, and the card says why it cannot
        #: explain a body instead of pretending there are no branches.
        self.rule_pack: RulePack | None = None
        self._rule_pack_error = ""
        try:
            self.rule_pack = load_rule_pack()
        except RulePackError as exc:
            self._rule_pack_error = str(exc)
            self.startup_warnings.append(f"правила не загружены: {exc}")

        self.plan: RoutePlan | None = None
        self.results: list[SystemCandidates] = []
        self.picks: list[PlanetPick] = []
        self._last_note = ""
        self._last_fit_reason = ""
        #: A candidate built by "Донастроить" waits here until "Применить".
        #: It is never written to ``model.json`` on its own.
        self._pending_publication: PublicationOutcome | None = None
        self._pending_dataset: DatasetReport | None = None
        self.label_report: LabelReport | None = None
        self._feedback_history = FeedbackHistory()
        #: Arrival cards are dismissed per visit, not globally.
        self._arrival_dismissed = ""

        self.services_window: ServicesWindow | None = None
        self.status_pill: StatusPill | None = None
        self._service_statuses = default_statuses(
            database_path=self._database_for_check()
        )
        self._service_checking = False
        self._service_worker: threading.Thread | None = None
        self._service_monitor_id: str | None = None
        self._frontier_monitor = FrontierMonitor()
        self.manual_ship: str | None = None
        self.current_page = mode_spec(self.settings.mode).page
        self.neutron_route: NeutronRoute | None = None
        self.terraform_result: TerraformResult | None = None
        self.colonization_result: ColonizationResult | None = None
        self.colonization_branch: Branch | None = None
        self.colonization_stations: StationSearchPage | None = None
        self.colonization_station_note = ""
        self._pages: dict[str, Any] = {}
        self._page_titles = {
            "route": "Маршрут",
            "neutron": "Нейтронный маршрут",
            "terraform": "Терраформируемые",
            "colonization": "Колонизация",
            "stats": "Статистика",
            "training": "Обучение",
            "settings": "Настройки",
        }

        self._queue: queue.Queue[tuple[str, Any]] = queue.Queue()
        self._worker: threading.Thread | None = None
        self._cancel = threading.Event()
        self._busy = False
        #: When the current run started, for the "…, 12 с" counter; and the last
        #: whole half-second already shown, so the label is not rewritten on
        #: every 120 ms poll of the queue.
        self._run_started: float | None = None
        self._elapsed_shown = -1
        #: Prefix completions already fetched, keyed by source and prefix.
        self._suggestion_cache: dict[tuple[str, str, str, str], tuple[str, ...]] = {}

        # Journal state.  The reader keeps a byte offset, so a poll parses only
        # what the game appended; the snapshot is kept so the ship card and a
        # theme rebuild do not touch the file at all.
        self._journal_snapshot: JournalSnapshot | None = None
        self._journal_error = ""
        self._journal_announced = False
        self._journal_reading = False
        self._journal_refresh_pending = False
        self._journal_worker: threading.Thread | None = None
        self._journal_poll_id: str | None = None
        self._stream_idle_id: str | None = None
        self.stream_pill: StatusPill | None = None
        #: ``system id -> (confirmed count, body names)`` for the route table.
        self._journal_confirmations: dict[int, tuple[int, tuple[str, ...]]] = {}

        self._build()
        self._restore_form()
        self._refresh_report()
        self._refresh_journal(force=True)
        self._refresh_stats()
        self._schedule_journal_poll()
        if self.startup_warnings:
            self.route_tab.set_status(
                "Настройки прочитаны с замечаниями: "
                + "; ".join(self.startup_warnings[:2])
            )
        self._apply_service_statuses(self._service_statuses)
        if self.settings.source == "api":
            self.root.after(250, self._start_service_check)
        self.root.after(120, self._drain_queue)

    # ------------------------------------------------------------------ #
    # Layout
    # ------------------------------------------------------------------ #

    def _build(self) -> None:
        apply_styles(self.root, self.theme)
        self.root.title(f"Stratum Hunter {__version__}")
        self.root.geometry("1280x880")
        self.root.minsize(980, 640)
        self.root.protocol("WM_DELETE_WINDOW", self._on_close)
        apply_window_alpha(self.root, WINDOW_ALPHA)

        # One gradient under the whole window: the page backdrops paint the
        # gaps inside a page, and this layer keeps the margins around the
        # header and the scroller from turning into flat black strips.  It is
        # created first and lowered, so every opaque child paints over it.
        self._window_backdrop = add_backdrop(self.root, self.theme)

        # The header sits directly on that backdrop: there is no opaque frame
        # around it, so the glow runs all the way to the window edge.  The
        # brand sits on the dark diagonal, the status pills on the bright
        # top-right corner.
        top = GradientCanvas(
            self.root, theme=self.theme, height=44, window_aligned=True
        )
        top.pack(fill="x", padx=18, pady=(14, 0))

        # The pill is packed before the brand: if the window is narrower than
        # the title, the title is the one that gets clipped, not the live
        # indicator.  The extra right margin keeps it clear of the window edge
        # when the window sits against the edge of a small screen.
        self.status_pill = StatusPill(
            top,
            theme=self.theme,
            online=False,
            text="Offline",
            command=self._on_open_services_window,
            glow=True,
            transparent=True,
        )
        self.status_pill.pack(side="right", pady=(5, 0), padx=(0, 12))

        # Packed after the Live/Offline pill, so it lands immediately to its
        # left.  It is green while a journal snapshot is available and pulses
        # twice as fast while that journal is being read.
        self.stream_pill = StatusPill(
            top,
            theme=self.theme,
            online=False,
            text="OnStream",
            width=132,
            glow=True,
            transparent=True,
            blink_ms=STREAM_IDLE_BLINK_MS,
        )
        self.stream_pill.pack(side="right", pady=(5, 0), padx=(0, 8))

        # The brand is also the anchor of the keyboard-only system menu: the
        # visible hamburger is gone, but F10 still opens the same dropdown
        # under the title.
        self._brand_label = tk.Label(
            top,
            text=f"STRATUM HUNTER  {__version__}",
            background=self.theme.window_bg,
            foreground=self.theme.accent_fg,
            font=(DISPLAY_FONT_FAMILY, 15, "bold"),
            anchor="w",
        )
        self._brand_label.pack(side="left", padx=(4, 0), pady=(2, 0))

        self._build_system_menu()
        self.root.bind("<F10>", lambda _event: self._open_system_menu())

        # The rail and the page scroller share one board.  The frame around
        # them paints the same window-aligned glow, so the gutter between the
        # rail and the page never turns into a flat strip.
        shell = tk.Frame(self.root, background=self.theme.window_bg)
        shell.pack(fill="both", expand=True, padx=(18, 12), pady=(10, 12))
        self._shell_backdrop = add_backdrop(shell, self.theme)
        self._rail = NavigationRail(
            shell,
            theme=self.theme,
            items=(
                NavEntry("route", "◈", "Маршрут"),
                NavEntry("neutron", "✦", "Нейтрон"),
                NavEntry("terraform", "◉", "Терраформ"),
                NavEntry("colonization", "⬡", "Колонии"),
                NavEntry("stats", "▤", "Статистика"),
                NavEntry("training", "◫", "Обучение"),
                NavEntry("settings", "⚙", "Настройки"),
            ),
            on_select=self.show_page,
            active=self.current_page,
        )
        self._rail.pack(side="left", fill="y", padx=(0, 12))
        self.page_scroller = PageScroller(
            shell, theme=self.theme, background=self.theme.window_bg
        )
        self.page_scroller.pack(side="left", fill="both", expand=True)
        self.page_host = self.page_scroller.body

        self.route_tab = RouteTab(
            self.page_host,
            on_calculate=self._on_calculate,
            on_cancel=self._on_cancel,
            on_learn=self._on_learn,
            on_export=self._on_export,
            on_copy_planets=self._on_copy_planets,
            theme=self.theme,
            on_progress_changed=self._on_route_progress,
            on_ship_reload=self._on_reload_journal,
            on_ship_pick=self._on_ship_picked,
            on_suggest=self._suggest_systems,
            rule_pack=self.rule_pack,
            rule_pack_error=self._rule_pack_error,
            include_optional=self.settings.extended_atmospheres,
            on_review_arrival=self._on_review_arrival,
            on_arrival_dismiss=self._on_arrival_dismiss,
            label_for=self._label_for_pick,
        )
        self.neutron_tab = NeutronTab(
            self.page_host,
            on_calculate=self._on_neutron_calculate,
            on_cancel=self._on_cancel,
            on_suggest=self._suggest_systems,
            theme=self.theme,
        )
        self.stats_tab = StatsTab(
            self.page_host,
            on_refresh=self._refresh_stats,
            on_new_session=self._on_new_session,
            on_credits_changed=self._on_credits_changed,
            theme=self.theme,
        )
        self.settings_tab = SettingsTab(
            self.page_host,
            on_browse_database=self._on_browse_database,
            on_import_dump=self._on_import_dump,
            on_open_data_directory=self._on_open_data_directory,
            on_save=self._on_save_settings,
            on_theme_changed=self._on_theme_changed,
            on_download_database=self._on_download_database,
            on_cancel_download=self._on_cancel,
            on_open_services=self._on_open_services_window,
            on_source_changed=self._on_source_changed,
            on_browse_journal=self._on_browse_journal,
            on_find_journal=self._on_find_journal,
            on_check_journal=self._on_check_journal,
            on_mode_changed=self._on_mode_changed,
            data_directory=str(self.paths.directory),
            theme=self.theme,
        )
        self.terraform_tab = TerraformTab(
            self.page_host,
            on_search=self._on_terraform_search,
            on_cancel=self._on_cancel,
            on_suggest=self._suggest_systems,
            theme=self.theme,
        )
        self.colonization_tab = ColonizationTab(
            self.page_host,
            on_new_branch=self._on_colonization_new,
            on_continue_branch=self._on_colonization_continue,
            on_cancel=self._on_cancel,
            on_suggest=self._suggest_systems,
            theme=self.theme,
        )
        self.training_tab = TrainingTab(
            self.page_host,
            on_refresh=self._refresh_report,
            on_reset=self._on_reset_model,
            on_rollback=self._on_rollback_model,
            on_open_observations=self._on_open_observations,
            on_apply=self._on_apply_model,
            on_resolve=self._on_resolve_review,
            on_training_mode=self._on_training_mode,
            on_ips_weighting=self._on_ips_weighting,
            training_mode=self.settings.training_mode,
            ips_weighting=self.settings.ips_weighting,
            theme=self.theme,
        )
        self._pages = {
            "route": self.route_tab,
            "neutron": self.neutron_tab,
            "terraform": self.terraform_tab,
            "colonization": self.colonization_tab,
            "stats": self.stats_tab,
            "settings": self.settings_tab,
            "training": self.training_tab,
        }
        for page in self._pages.values():
            page.grid(row=0, column=0, sticky="nsew")
            page.grid_remove()
        self.show_page(self.current_page)
        # DWM needs the top-level frame to exist before it can be tinted.  A
        # short delay lets Tk map the window first; the call is idempotent and
        # is repeated after every theme rebuild.
        self.root.after(50, self._refresh_window_chrome)

    def _refresh_window_chrome(self) -> None:
        try:
            if not self.root.winfo_exists():
                return
        except tk.TclError:
            return
        apply_window_alpha(self.root, WINDOW_ALPHA)
        apply_window_chrome(self.root, self.theme)

    def _build_system_menu(self) -> None:
        """Build the themed dropdown opened by the command-panel button.

        The dropdown is our own popup, not a ``tk.Menu``: a native menu cannot
        put a thin frame around a single item, and its edge would be the OS
        default.  The ship card lives on the route page, so there is no
        separate "Корабль" page here.
        """
        self._sections_menu = SystemMenu(
            self.root,
            theme=self.theme,
            heading="Система",
            items=(
                ("Маршрут", lambda: self.show_page("route")),
                ("Нейтронный маршрут", lambda: self.show_page("neutron")),
                ("Терраформируемые", lambda: self.show_page("terraform")),
                ("Колонизация", lambda: self.show_page("colonization")),
                ("Статистика", lambda: self.show_page("stats")),
                ("Обучение", lambda: self.show_page("training")),
                ("Настройки", lambda: self.show_page("settings")),
                (None, None),
                ("Выход", self._on_close),
            ),
        )

    def _open_system_menu(self) -> None:
        self._sections_menu.toggle(self._brand_label)

    def _restore_form(self) -> None:
        self.settings_tab.apply(self.settings)
        self.route_tab.start_var.set(self.settings.start_system)
        self.route_tab.end_var.set(self.settings.end_system)
        self.route_tab.set_jump_range(self.settings.jump_range)
        self.neutron_tab.apply(self.settings)
        self.terraform_tab.apply(self.settings)
        self.colonization_tab.apply(self.settings)

    def _rebuild_ui(self) -> None:
        """Recreate the window contents after a theme switch."""
        typed = self.route_tab.found_texts()
        previous_page = self.current_page
        neutron_values = (
            self.neutron_tab.start_system(),
            self.neutron_tab.end_system(),
            self.neutron_tab.jump_var.get(),
            self.neutron_tab.use_neutron(),
        )
        terraform_values = self.terraform_tab.form_state()
        colonization_values = self.colonization_tab.form_state()
        self.services_window = None
        for child in self.root.winfo_children():
            child.destroy()
        self._build()
        self._restore_form()
        self.neutron_tab.start_var.set(neutron_values[0])
        self.neutron_tab.end_var.set(neutron_values[1])
        self.neutron_tab.jump_var.set(neutron_values[2])
        self.neutron_tab.neutron_var.set(neutron_values[3])
        self.terraform_tab.restore_form_state(terraform_values)
        self.colonization_tab.restore_form_state(colonization_values)
        self._update_service_views()
        if typed:
            self.route_tab.restore_found_texts(typed)
        if self.plan is not None and self.results:
            self.route_tab.show_results(
                self.plan, self.results, self.picks, note=self._last_note
            )
        if self.neutron_route is not None:
            self.neutron_tab.show_route(self.neutron_route)
        if self.terraform_result is not None:
            self.terraform_tab.show_result(self.terraform_result)
        if (
            self.colonization_result is not None
            and self.colonization_branch is not None
        ):
            self.colonization_tab.show_result(
                self.colonization_result,
                self.colonization_branch,
                self.colonization_stations,
                self.colonization_station_note,
            )
        self.show_page(previous_page)
        self._refresh_report()
        self._refresh_stats()
        self._refresh_journal(force=True, reapply=True)
        self._schedule_journal_poll()
        self.route_tab.set_status(f"Тема интерфейса: {self.theme.title}")

    def show_page(self, name: str) -> None:
        """Raise a page; the route stays the home page but is not special."""
        page = self._pages.get(name)
        if page is None:
            return
        # Only the visible page is gridded: the page host inside the scroller
        # takes its height from the content, so a short page must not inherit
        # the height of the tallest one.
        for other in self._pages.values():
            if other is not page:
                other.grid_remove()
        page.grid(row=0, column=0, sticky="nsew")
        page.tkraise()
        self.current_page = name
        rail = getattr(self, "_rail", None)
        if rail is not None:
            rail.set_active(name)
        self.page_scroller.scroll_to_top()
        if name == "stats":
            self._refresh_stats()

    # ------------------------------------------------------------------ #
    # Service availability
    # ------------------------------------------------------------------ #

    def _service_source(self) -> str:
        return self.settings.source if self.settings.source in {
            "api",
            "database",
        } else "api"

    def _service_online(self) -> bool:
        return all_online(self._service_statuses, source=self._service_source())

    def _base_url_for_check(self) -> str:
        if hasattr(self, "settings_tab"):
            typed = self.settings_tab.base_url_var.get().strip()
            if typed:
                return typed
        return self.settings.base_url or "https://spansh.co.uk/api"

    def _database_for_check(self) -> Path | None:
        """The SQLite file the status window should report on.

        A database-mode profile uses the configured file; an API-mode profile
        may still have a downloaded base lying in the data directory.
        """
        if self.settings.source == "database" and self.settings.database:
            return self.settings.database
        typed = self.settings.database_path.strip()
        if typed:
            return Path(typed)
        for name in ("spansh.db", "spansh-offline.db"):
            candidate = self.paths.directory / name
            if candidate.is_file():
                return candidate
        return None

    def _suggest_systems(self, prefix: str) -> list[str]:
        """Prefix completions for the two system fields, from the active source.

        This runs on a worker thread, so it reads only the saved settings and
        never touches a Tk variable.  The same disk cache that serves
        ``find_system`` is reused, which makes repeated prefixes instant.
        """
        query = prefix.strip()
        if len(query) < 2:
            return []
        settings = self.settings
        database = settings.database
        if settings.source == "database" and database is None:
            database = self._database_for_check()
        base_url = (settings.base_url or "").strip() or "https://spansh.co.uk/api"
        key = (settings.source, str(database or ""), base_url, query.casefold())
        cached = self._suggestion_cache.get(key)
        if cached is not None:
            return list(cached)
        galaxy: Galaxy | None = None
        try:
            if database is None:
                galaxy = open_galaxy(
                    database=None,
                    cache_directory=self.paths.cache,
                    base_url=base_url,
                )
            else:
                galaxy = open_galaxy(database=database)
            names = galaxy.suggest_systems(query, limit=8)
        except Exception:
            # A suggestion is a convenience: an unreachable API or a broken
            # base must leave the field usable, not raise into the worker.
            return []
        finally:
            if galaxy is not None:
                try:
                    galaxy.close()
                except Exception:
                    pass
        if names:
            if len(self._suggestion_cache) >= 256:
                self._suggestion_cache.clear()
            self._suggestion_cache[key] = tuple(names)
        return names

    def _refresh_database_status(self) -> None:
        """Replace only the local-base row, keeping the network results."""
        others = tuple(
            item
            for item in self._service_statuses
            if item.key != "local_database"
        )
        self._service_statuses = others + (
            check_database(self._database_for_check()),
        )

    def _on_source_changed(self, source: str) -> None:
        self.settings.source = "database" if source == "database" else "api"
        self._refresh_database_status()
        self._update_service_views()
        if self.settings.source == "api":
            self._start_service_check()
        else:
            self._cancel_service_monitor()

    def _on_open_services_window(self) -> None:
        self._refresh_database_status()
        window = self.services_window
        if window is not None:
            try:
                if window.winfo_exists():
                    window.deiconify()
                    window.lift()
                    window.focus_set()
                    self._update_service_views()
                    return
            except tk.TclError:
                pass
        self.services_window = ServicesWindow(
            self.root,
            theme=self.theme,
            statuses=self._service_statuses,
            online=self._service_online(),
            source=self._service_source(),
            on_check=self._start_service_check,
            on_close=self._on_services_window_closed,
        )
        self._update_service_views()
        if (
            not any(item.checked for item in self._service_statuses)
            and not self._service_checking
        ):
            self._start_service_check()

    def _on_services_window_closed(self) -> None:
        self.services_window = None

    def _start_service_check(self) -> None:
        self._cancel_service_monitor()
        if self._service_checking:
            return
        self._service_checking = True
        api_url = self._base_url_for_check()
        downloads_url = SPANSH_DOWNLOADS
        database_path = self._database_for_check()
        self._update_service_views()

        def worker() -> None:
            try:
                statuses = self._service_checker(
                    api_url=api_url,
                    downloads_url=downloads_url,
                    database_path=database_path,
                    timeout=6.0,
                )
            except Exception as exc:  # defensive: a check must never crash
                statuses = tuple(
                    ServiceStatus(
                        item.key,
                        item.title,
                        item.url,
                        True,
                        False,
                        f"{type(exc).__name__}: {exc}",
                        item.ok_text,
                        item.bad_text,
                    )
                    for item in self._service_statuses
                )
            self._post("services", statuses)

        self._service_worker = threading.Thread(target=worker, daemon=True)
        self._service_worker.start()

    def _apply_service_statuses(
        self, statuses: tuple[ServiceStatus, ...]
    ) -> None:
        self._service_statuses = tuple(statuses)
        self._service_checking = False
        self._update_service_views()
        self._observe_frontier(statuses)

    def _observe_frontier(
        self, statuses: tuple[ServiceStatus, ...]
    ) -> None:
        """Update the outage clock and schedule the next Frontier check."""
        if self._service_source() != "api":
            self._cancel_service_monitor()
            return
        frontier = next(
            (item for item in statuses if item.key == FRONTIER_KEY), None
        )
        if frontier is None or not frontier.checked:
            return
        should_notify = self._frontier_monitor.observe(
            frontier.ok, now=time.monotonic()
        )
        self._schedule_service_check()
        if should_notify:
            self._notify_frontier_unavailable()

    def _schedule_service_check(self) -> None:
        """Schedule the next automatic check, stable or unstable."""
        self._cancel_service_monitor()
        if self._service_source() != "api":
            return
        delay = self._frontier_monitor.next_check_seconds(
            now=time.monotonic()
        )
        try:
            self._service_monitor_id = self.root.after(
                max(1, int(delay * 1000)), self._periodic_service_check
            )
        except tk.TclError:
            self._service_monitor_id = None

    def _periodic_service_check(self) -> None:
        self._service_monitor_id = None
        if self._service_source() != "api":
            return
        self._start_service_check()

    def _cancel_service_monitor(self) -> None:
        if self._service_monitor_id is None:
            return
        try:
            self.root.after_cancel(self._service_monitor_id)
        except tk.TclError:
            pass
        self._service_monitor_id = None

    def _notify_frontier_unavailable(self) -> None:
        messagebox.showwarning(
            "Серверы Frontier",
            "Серверы Frontier временно недоступны.\n\n"
            "Сигнал не восстанавливается более 2 минут. "
            "Это может быть плановое обслуживание или сбой сети.",
        )

    def _update_service_views(self) -> None:
        online = self._service_online()
        if self.status_pill is not None:
            self.status_pill.set_status(
                online, "Live" if online else "Offline"
            )
        window = self.services_window
        if window is None:
            return
        try:
            if not window.winfo_exists():
                self.services_window = None
                return
            window.set_state(
                self._service_statuses,
                online=online,
                checking=self._service_checking,
                source=self._service_source(),
            )
        except tk.TclError:
            self.services_window = None

    # ------------------------------------------------------------------ #
    # Settings
    # ------------------------------------------------------------------ #

    def _collect_settings(self) -> Settings:
        # collect() mutates the object it is given; work on a copy so a bad trip
        # through the form cannot corrupt what is already saved.
        settings = Settings.from_dict(self.settings.to_dict())
        settings = self.settings_tab.collect(settings)
        try:
            settings.jump_range = self.route_tab.jump_range()
        except ValueError:
            raise ValueError("Дистанция прыжка должна быть числом") from None
        settings.start_system = self.route_tab.start_system()
        settings.end_system = self.route_tab.end_system()
        if self.current_page == "neutron":
            settings.neutron_start_system = self.neutron_tab.start_system()
            settings.neutron_end_system = self.neutron_tab.end_system()
            settings.neutron_jump_range = self.neutron_tab.jump_range()
            settings.neutron_use_neutron = self.neutron_tab.use_neutron()
        if self.current_page == "terraform":
            settings.terraform_start_system = self.terraform_tab.start_system()
            settings.terraform_radius_ly = self.terraform_tab.radius_ly()
            settings.terraform_limit = self.terraform_tab.limit()
            settings.terraform_subtype = self.terraform_tab.subtype()
            settings.terraform_landable = self.terraform_tab.landable()
            arrival = self.terraform_tab.max_arrival_ls()
            settings.terraform_max_arrival_ls = arrival or 0.0
        if self.current_page == "colonization":
            settings.colonization_start_system = (
                self.colonization_tab.start_system()
            )
            settings.colonization_limit = self.colonization_tab.limit()
            settings.colonization_hide_occupied = (
                self.colonization_tab.hide_occupied()
            )
        return settings

    def _on_save_settings(self) -> None:
        try:
            self.settings = self._collect_settings()
        except ValueError as exc:
            messagebox.showerror("Настройки", str(exc))
            return
        try:
            self.settings_store.save(self.settings)
        except OSError as exc:
            messagebox.showerror("Настройки", f"Не удалось сохранить: {exc}")
            return
        self.settings_tab.set_status("Сохранено")
        self.route_tab.set_status("Настройки сохранены")
        self.route_tab.set_include_optional(self.settings.extended_atmospheres)
        self._refresh_database_status()
        self._update_service_views()
        if self.settings.source == "api" and not self._service_checking:
            self._start_service_check()
        elif self.settings.source != "api":
            self._cancel_service_monitor()
        self._refresh_report()
        # A newly chosen journal folder has to take effect now, not on the
        # next three-second tick.
        self._refresh_journal(force=True)

    def _on_mode_changed(self, mode: str) -> None:
        """Save the chosen mode at once and open the page it belongs to."""
        spec = mode_spec(mode)
        self.settings.mode = spec.key
        self.settings_tab.mode_var.set(spec.key)
        self.show_page(spec.page)
        try:
            self.settings_store.save(self.settings)
        except OSError as exc:
            self.settings_tab.set_status(f"Режим не сохранён: {exc}")
            return
        self.settings_tab.set_status(f"Режим: {spec.title}")

    def _on_theme_changed(self, name: str) -> None:
        theme = get_theme(name)
        if theme.name == self.theme.name:
            return
        try:
            settings = self._collect_settings()
        except ValueError:
            settings = Settings.from_dict(self.settings.to_dict())
        settings.theme = theme.name
        self.settings = settings
        self.theme = theme
        self._rebuild_ui()
        try:
            self.settings_store.save(settings)
        except OSError as exc:
            messagebox.showerror("Тема", f"Не удалось сохранить настройки: {exc}")

    def _on_browse_database(self) -> None:
        path = filedialog.askopenfilename(
            title="Файл базы SQLite",
            filetypes=[("SQLite", "*.db *.sqlite *.sqlite3"), ("Все файлы", "*.*")],
        )
        if path:
            self.settings_tab.database_var.set(path)
            self.settings_tab.source_var.set("database")
            self.settings_tab._sync_state()

    def _on_open_data_directory(self) -> None:
        try:
            os.startfile(self.paths.directory)
        except OSError as exc:
            messagebox.showerror("Папка данных", str(exc))

    # ------------------------------------------------------------------ #
    # Journal folder
    # ------------------------------------------------------------------ #

    def _on_browse_journal(self) -> None:
        current = self._journal_directory()
        path = filedialog.askdirectory(
            title="Папка журналов Elite Dangerous",
            initialdir=(
                str(current)
                if current is not None and current.is_dir()
                else None
            ),
            mustexist=True,
        )
        if not path:
            return
        self.settings_tab.journal_var.set(path)
        self._on_check_journal()

    def _on_find_journal(self) -> None:
        """Probe the usual places and keep the first folder with a journal."""
        for candidate in journal_candidates():
            probe = probe_directory(candidate)
            if probe.usable:
                self.settings_tab.journal_var.set(probe.directory)
                self._set_journal_status(probe)
                self._refresh_journal(force=True)
                return
        self.settings_tab.set_journal_status(
            "Журналы не найдены в стандартных папках — укажите путь вручную"
        )

    def _on_check_journal(self) -> None:
        """Say what the typed folder offers, and re-read it if it offers any."""
        probe = probe_directory(self.settings_tab.journal_var.get().strip())
        self._set_journal_status(probe)
        if probe.usable:
            self._refresh_journal(force=True)

    def _on_open_observations(self) -> None:
        path = self.paths.observations
        try:
            if path.is_file():
                os.startfile(path)
            else:
                os.startfile(self.paths.directory)
        except OSError as exc:
            messagebox.showerror("Журнал наблюдений", str(exc))

    # ------------------------------------------------------------------ #
    # Import
    # ------------------------------------------------------------------ #

    def _on_import_dump(self) -> None:
        if self._busy:
            messagebox.showinfo(
                "Импорт", "Дождитесь завершения текущей операции"
            )
            return
        source = filedialog.askopenfilename(
            title="Дамп Spansh",
            filetypes=[
                ("Дамп Spansh", "*.json.gz *.jsonl.gz *.jsonl *.json"),
                ("Все файлы", "*.*"),
            ],
        )
        if not source:
            return
        target = filedialog.asksaveasfilename(
            title="Куда сохранить базу SQLite",
            defaultextension=".db",
            filetypes=[("SQLite", "*.db"), ("Все файлы", "*.*")],
            initialfile="spansh.db",
        )
        if not target:
            return
        self._start_import(Path(source), Path(target))

    def _start_import(self, source: Path, target: Path) -> None:
        self._cancel.clear()
        self._set_busy(True)
        self.route_tab.set_status(f"Импорт {source.name}...")
        self.settings_tab.set_status(f"Импорт {source.name}...")

        def worker() -> None:
            try:
                stats = import_dump(
                    source,
                    target,
                    progress=lambda _read, message: self._post("progress", message),
                    cancel=self._cancel,
                )
                self._post("import_done", (str(target), stats.summary()))
            except ImportCancelled:
                self._post("import_cancelled", None)
            except (DumpError, OSError) as exc:
                self._post("error", f"Импорт не удался: {exc}")
            except Exception as exc:  # pragma: no cover - defensive
                self._post("error", f"Импорт не удался: {type(exc).__name__}: {exc}")
            finally:
                self._post("finished", None)

        self._worker = threading.Thread(target=worker, daemon=True)
        self._worker.start()

    # ------------------------------------------------------------------ #
    # Optional offline database download
    # ------------------------------------------------------------------ #

    def _on_download_database(self) -> None:
        if self._busy:
            messagebox.showinfo("Офлайн-база", "Дождитесь завершения текущей операции")
            return
        url = simpledialog.askstring(
            "Скачать базу для офлайна",
            "Адрес дампа Spansh (galaxy.json.gz) или готовой базы SQLite:",
            initialvalue="https://downloads.spansh.co.uk/galaxy.json.gz",
            parent=self.root,
        )
        if not url:
            return
        target = filedialog.asksaveasfilename(
            title="Куда сохранить локальную базу",
            defaultextension=".db",
            filetypes=[("SQLite", "*.db"), ("Все файлы", "*.*")],
            initialfile="spansh-offline.db",
            initialdir=str(self.paths.directory),
        )
        if not target:
            return
        self._start_download(url.strip(), Path(target))

    def _start_download(self, url: str, target: Path) -> None:
        self._cancel.clear()
        self._set_busy(True, downloading=True)
        self.settings_tab.set_download_progress("Подключение к серверу...")
        target.parent.mkdir(parents=True, exist_ok=True)
        suffix = Path(urlparse(url).path).suffix.casefold()
        direct_database = suffix in {".db", ".sqlite", ".sqlite3"}
        dump_path = (
            target
            if direct_database
            else target.with_name("spansh-dump" + (suffix or ".json.gz"))
        )

        def worker() -> None:
            try:
                downloaded = download(
                    url,
                    dump_path,
                    progress=lambda _read, _total, message: self._post(
                        "download_progress", message
                    ),
                    cancel=self._cancel,
                )
                if direct_database:
                    summary = "Готовая база SQLite скачана"
                else:
                    self._post(
                        "download_progress",
                        f"{downloaded.name} скачан. Собираю базу...",
                    )
                    stats = import_dump(
                        downloaded,
                        target,
                        progress=lambda _read, message: self._post(
                            "download_progress", message
                        ),
                        cancel=self._cancel,
                    )
                    summary = stats.summary()
                self._post("import_done", (str(target), summary))
            except DownloadCancelled:
                self._post("download_cancelled", None)
            except ImportCancelled:
                self._post("download_cancelled", None)
            except (DownloadError, DumpError, OSError) as exc:
                self._post("download_error", str(exc))
            except Exception as exc:  # pragma: no cover - defensive
                self._post(
                    "download_error",
                    f"{type(exc).__name__}: {exc}",
                )
            finally:
                self._post("finished", None)

        self._worker = threading.Thread(target=worker, daemon=True)
        self._worker.start()

    def _on_new_session(self) -> None:
        self.stats_store.start_session()
        try:
            self.stats_store.save()
        except OSError as exc:
            self.stats_tab.set_status(f"Статистика не сохранена: {exc}")
            return
        self._refresh_stats()
        self.stats_tab.set_status("Новая сессия начата")

    def _on_credits_changed(self, value: int) -> None:
        self.stats_store.set_credits_per_stratum(value)
        try:
            self.stats_store.save()
        except OSError as exc:
            self.stats_tab.set_status(f"Статистика не сохранена: {exc}")
            return
        self._refresh_stats()

    def _refresh_stats(self) -> None:
        if not hasattr(self, "stats_tab"):
            return
        try:
            observations = self.observations.load()
            snapshot = self.stats_store.snapshot(observations)
        except (OSError, ValueError) as exc:
            self.stats_tab.set_status(f"Статистика не прочитана: {exc}")
            return
        self.stats_tab.set_snapshot(snapshot)

    # ------------------------------------------------------------------ #
    # Journal polling
    # ------------------------------------------------------------------ #

    def _journal_directory(self) -> Path | None:
        """Where the poll reads: the typed folder, the saved one, the default.

        The field is honoured before saving, the same way the API address is,
        so "Проверить" can answer about a path the user just picked.
        """
        typed = ""
        if hasattr(self, "settings_tab"):
            typed = self.settings_tab.journal_var.get().strip()
        typed = typed or self.settings.journal_directory.strip()
        return Path(typed) if typed else default_journal_directory()

    def _set_journal_status(self, probe: JournalProbe) -> None:
        """Tell the settings card which file the app would read, or why not."""
        if not hasattr(self, "settings_tab"):
            return
        if not probe.usable:
            self.settings_tab.set_journal_status(f"Журнал: {probe.error}")
            return
        stamp = datetime.fromtimestamp(probe.updated).strftime("%d.%m.%Y %H:%M")
        self.settings_tab.set_journal_status(
            f"Журнал: {Path(probe.journal).name} — обновлён {stamp}"
        )

    def _set_stream_status(
        self,
        connected: bool,
        *,
        reading: bool = False,
        hold: bool = True,
    ) -> None:
        """Paint the journal-stream lamp and pick its pulse rate.

        ``connected`` means a journal snapshot is available; ``reading`` is set
        while an actual read is in progress.  The lamp is green only while
        connected, and the fast rhythm is used only for a read, never for an
        idle stream.  ``hold`` keeps the fast pulse briefly after a quick read;
        a long worker read passes ``hold=False`` so the pulse stays fast for as
        long as the parse takes.
        """
        pill = self.stream_pill
        if pill is None:
            return
        pill.set_status(connected, "OnStream")
        if reading:
            pill.set_blink_interval(STREAM_BLINK_MS)
            if hold:
                self._hold_stream_blink()
            else:
                self._cancel_stream_hold()
            return
        self._cancel_stream_hold()
        pill.set_blink_interval(STREAM_IDLE_BLINK_MS)

    def _hold_stream_blink(self) -> None:
        """Keep the fast pulse visible after a read finishes."""
        self._cancel_stream_hold()
        try:
            self._stream_idle_id = self.root.after(
                STREAM_READ_HOLD_MS, self._stream_idle
            )
        except tk.TclError:
            self._stream_idle_id = None

    def _cancel_stream_hold(self) -> None:
        if self._stream_idle_id is None:
            return
        try:
            self.root.after_cancel(self._stream_idle_id)
        except tk.TclError:
            pass
        self._stream_idle_id = None

    def _stream_idle(self) -> None:
        self._stream_idle_id = None
        pill = self.stream_pill
        if pill is not None:
            pill.set_blink_interval(STREAM_IDLE_BLINK_MS)

    def _schedule_journal_poll(self) -> None:
        if self._journal_poll_id is not None:
            try:
                self.root.after_cancel(self._journal_poll_id)
            except tk.TclError:
                pass
            self._journal_poll_id = None
        try:
            self._journal_poll_id = self.root.after(
                JOURNAL_POLL_MS, self._poll_journal
            )
        except tk.TclError:
            # The window is closing; no next poll is needed.
            self._journal_poll_id = None

    def _poll_journal(self) -> None:
        self._journal_poll_id = None
        try:
            self._refresh_journal()
        except Exception as exc:  # pragma: no cover - defensive UI timer
            self._journal_error = (
                f"Журнал не прочитан: {type(exc).__name__}: {exc}"
            )
            self._set_stream_status(False)
            self.route_tab.set_journal_status(self._journal_error)
        try:
            alive = bool(self.root.winfo_exists())
        except tk.TclError:
            alive = False
        if alive:
            self._schedule_journal_poll()

    def _refresh_journal(
        self, *, force: bool = False, reapply: bool = False
    ) -> JournalSnapshot | None:
        """Apply newly appended journal lines to the cached snapshot.

        The reader keeps a byte offset, so an idle poll costs one ``stat`` and
        an active game only parses the lines it has just written.  ``force``
        re-reads the whole file (reload button, theme rebuild, settings save).
        A big re-read runs on a worker thread; the delta polls are small enough
        to stay on the window thread and keep the callers synchronous.

        ``reapply`` pushes the cached confirmations into a freshly built route
        table without touching the file.
        """
        directory = self._journal_directory()
        self._set_journal_status(probe_directory(directory))

        if self._journal_reading:
            # One read at a time: the reader's offset must not be advanced by
            # two workers, and probing it while a worker mutates the offset
            # would race.  A reload asked for meanwhile runs right after.
            if force:
                self._journal_refresh_pending = True
            if reapply and self._journal_snapshot is not None:
                self._apply_journal(self._journal_snapshot, reapply=True)
            return self._journal_snapshot

        scan = self._journal_reader.probe(directory, force=force)

        if (
            not force
            and not scan.error
            and scan.path
            and not scan.reload
            and scan.pending_bytes == 0
        ):
            self._set_stream_status(self._journal_snapshot is not None)
            if reapply and self._journal_snapshot is not None:
                self._apply_journal(self._journal_snapshot, reapply=True)
            return self._journal_snapshot

        if reapply and self._journal_snapshot is not None:
            self._apply_journal(self._journal_snapshot, reapply=True)

        work = scan.size if scan.reload else scan.pending_bytes
        if work > JOURNAL_ASYNC_BYTES:
            self._start_journal_read(directory, force=force, reapply=reapply)
            return self._journal_snapshot

        # The fast pulse marks an actual read.  The hold keeps it visible even
        # though a delta parse is a few hundred microseconds long.
        self._set_stream_status(self._journal_snapshot is not None, reading=True)
        try:
            result = self._journal_reader.read(directory, force=force)
        except OSError as exc:
            result = JournalReadResult(
                snapshot=self._journal_snapshot,
                error=f"Журнал не прочитан: {exc}",
            )
        self._apply_journal_result(result, reapply=reapply, force=force)
        return self._journal_snapshot

    def _start_journal_read(
        self, directory: Path | None, *, force: bool, reapply: bool
    ) -> None:
        """Parse a large journal on a worker thread."""
        if self._journal_reading:
            if force:
                self._journal_refresh_pending = True
            return
        self._journal_reading = True
        self._set_stream_status(
            self._journal_snapshot is not None, reading=True, hold=False
        )

        def worker() -> None:
            try:
                result = self._journal_reader.read(directory, force=force)
            except Exception as exc:  # defensive: a poll must not crash
                result = JournalReadResult(
                    snapshot=self._journal_reader.snapshot,
                    error=f"Журнал не прочитан: {type(exc).__name__}: {exc}",
                )
            self._post("journal", (result, reapply, force))

        self._journal_worker = threading.Thread(target=worker, daemon=True)
        self._journal_worker.start()

    def _apply_journal_result(
        self,
        result: JournalReadResult,
        *,
        reapply: bool = False,
        force: bool = False,
    ) -> None:
        """Install a read result on the window thread."""
        self._journal_reading = False
        snapshot = result.snapshot
        previous_jump_range = self._ship_jump_range()
        changed = snapshot != self._journal_snapshot
        self._journal_error = result.error
        self._journal_snapshot = snapshot

        if snapshot is None:
            self._set_stream_status(False)
            if changed or force or result.error or not self._journal_announced:
                self.route_tab.set_journal_status(
                    result.error
                    or "Журнал: не найден — отметки вводятся вручную"
                )
                self._refresh_ship_panel()
            self._journal_announced = True
        else:
            jump_range = self._ship_jump_range()
            if jump_range is not None and (
                force
                or previous_jump_range is None
                or abs(jump_range - previous_jump_range) > 1e-9
            ):
                # A journal ship is more trustworthy than the stored default,
                # but a range the commander typed for this route must survive
                # ordinary polls: only a new ship/loadout or an explicit reload
                # replaces it.
                self.route_tab.set_jump_range(jump_range)
            if result.error:
                self.route_tab.set_journal_status(result.error)
            else:
                self._remember_journal_ship(snapshot.ship)
                if (
                    changed
                    or result.changed
                    or result.reloaded
                    or force
                    or reapply
                ):
                    self._apply_journal(
                        snapshot, reapply=reapply or force
                    )
                if result.changed or result.reloaded or force:
                    self._ingest_feedback(snapshot)
            if changed or force or result.error:
                self._refresh_ship_panel()
            self._set_stream_status(
                not result.error,
                reading=not result.error
                and (result.changed or result.reloaded or force),
            )
            self._journal_announced = True

        if self._journal_refresh_pending:
            self._journal_refresh_pending = False
            self._start_journal_read(
                self._journal_directory(), force=True, reapply=False
            )

    def _ingest_feedback(self, snapshot: JournalSnapshot) -> None:
        """Collect evidence, seal labels and keep write errors non-fatal."""
        if self.feedback_store is None or not snapshot.journal_file:
            self._refresh_arrival()
            return
        try:
            history = self.feedback_store.ingest(snapshot.journal_file)
            labelled = apply_labels(history, label_history(history))
            self.feedback_store.save(labelled)
            self._feedback_error = ""
        except (OSError, FeedbackError) as exc:
            self._feedback_error = str(exc)
        self._refresh_report()
        self._refresh_arrival()

    def _apply_journal(
        self, snapshot: JournalSnapshot, *, reapply: bool = False
    ) -> None:
        """Move the marker, count confirmations and write the training labels."""
        if snapshot.system:
            self.route_tab.follow_system(
                snapshot.system, snapshot.system_id64
            )

        bodies: dict[int, set[str]] = {}
        names: dict[int, dict[str, str]] = {}
        new_confirmations = 0
        for scan in snapshot.organic_targets:
            confirmation = Confirmation(
                key=scan.key,
                system_id64=scan.system_id64,
                system_name=scan.system_name,
                observed_at=scan.timestamp,
            )
            if self.stats_store.confirm(confirmation):
                new_confirmations += 1
            key = confirmation.system_key
            marker = (
                scan.body_name.casefold()
                if scan.body_name
                else f"#{scan.body_id}"
            )
            bodies.setdefault(key, set()).add(marker)
            if scan.body_name:
                names.setdefault(key, {})[
                    scan.body_name.casefold()
                ] = scan.body_name

        route_confirmations = {
            key: (
                len(markers),
                tuple(names.get(key, {}).values()),
            )
            for key, markers in bodies.items()
        }
        if reapply or route_confirmations != self._journal_confirmations:
            self._journal_confirmations = route_confirmations
            self.route_tab.set_confirmations(route_confirmations)

        if new_confirmations:
            try:
                self.stats_store.save()
            except OSError as exc:
                if hasattr(self, "stats_tab"):
                    self.stats_tab.set_status(
                        f"Статистика не сохранена: {exc}"
                    )
            self._refresh_stats()

        self._record_journal_observations(snapshot)
        self.route_tab.set_journal_status(self._journal_status(snapshot))

    def _journal_status(self, snapshot: JournalSnapshot) -> str:
        parts = [f"Журнал: {snapshot.system or 'система не определена'}"]
        targets = snapshot.organic_targets
        if not targets:
            parts.append("подтверждённых находок нет")
            return " · ".join(parts)
        systems = {
            scan.system_name or str(scan.system_id64) for scan in targets
        }
        parts.append(
            f"Stratum Tectonicas: {len(targets)} в {len(systems)} сист."
        )
        return " · ".join(parts)

    def _matching_result(
        self, system_id64: int, system_name: str
    ) -> SystemCandidates | None:
        folded = system_name.strip().casefold()
        for system in self.results:
            if system_id64 and system.system.id64 == system_id64:
                return system
            if (
                not system_id64
                and folded
                and system.system.name.strip().casefold() == folded
            ):
                return system
        return None

    def _record_journal_observations(
        self, snapshot: JournalSnapshot
    ) -> None:
        """Exact journal labels become training observations.

        A find is written once: a repeated poll with the same names and count is
        a no-op.  The route body list is attached when the system is on screen,
        so the journal body name can be matched to its features.  An unmatched
        name is filtered out later by :func:`observation_training_rows` instead
        of guessing a different body.
        """
        groups: dict[str, _JournalGroup] = {}
        for scan in snapshot.organic_targets:
            key = (
                str(scan.system_id64)
                if scan.system_id64
                else scan.system_name.strip().casefold()
            )
            if not key:
                continue
            group = groups.setdefault(
                key,
                _JournalGroup(
                    system_id64=scan.system_id64,
                    system_name=scan.system_name,
                ),
            )
            marker = (
                scan.body_name.casefold()
                if scan.body_name
                else f"#{scan.body_id}"
            )
            group.markers.add(marker)
            if scan.body_name:
                group.names[scan.body_name.casefold()] = scan.body_name
            if scan.timestamp > group.observed_at:
                group.observed_at = scan.timestamp
        if not groups:
            return

        try:
            observations = self.observations.load()
        except OSError as exc:
            self.route_tab.set_journal_status(
                f"Журнал: находки не прочитаны из обучения ({exc})"
            )
            return
        existing = {observation_key(item): item for item in observations}
        added: list[SystemObservation] = []
        for group in groups.values():
            matched = self._matching_result(
                group.system_id64, group.system_name
            )
            confirmed = tuple(group.names.values())
            observation = SystemObservation(
                system_id64=(
                    group.system_id64
                    or (matched.system.id64 if matched else 0)
                ),
                system_name=(
                    group.system_name
                    or (matched.system.name if matched else "")
                ),
                found=len(group.markers),
                bodies=(
                    [scored.body for scored in matched.bodies]
                    if matched
                    else []
                ),
                probabilities=(
                    [scored.probability for scored in matched.bodies]
                    if matched
                    else []
                ),
                observed_at=group.observed_at,
                scorer_kind="journal",
                confirmed_bodies=list(confirmed),
            )
            current = existing.get(observation_key(observation))
            if current is not None:
                current_names = {
                    name.casefold() for name in current.confirmed_bodies
                }
                new_names = {name.casefold() for name in confirmed}
                if (
                    new_names <= current_names
                    and current.found >= observation.found
                ):
                    continue
            added.append(observation)
        if not added:
            return

        try:
            self.observations.replace(
                merge_observations(observations, added)
            )
        except OSError as exc:
            self.route_tab.set_journal_status(
                f"Журнал: находки не записаны в обучение ({exc})"
            )
            return
        self._refresh_report()
        self._refresh_stats()

    # ------------------------------------------------------------------ #
    # Ship card
    # ------------------------------------------------------------------ #

    def _on_ship_picked(self, key: str) -> None:
        self.manual_ship = key
        self._refresh_ship_panel()

    def _on_reload_journal(self) -> None:
        self.manual_ship = None
        self._refresh_journal(force=True)
        self._refresh_ship_panel()

    def _on_route_progress(self, _name: str, _leg_ly: float | None) -> None:
        self._refresh_ship_panel()

    def _remember_journal_ship(self, identifier: str) -> None:
        """Add a hull seen in the journal to the roster and the manual list."""
        if not identifier:
            return
        before = len(self.ship_store.warnings)
        result = self.ship_store.remember(identifier)
        if result is None:
            return
        _profile, created = result
        if created:
            self.route_tab.ship_panel.refresh_choices()
        warnings = self.ship_store.warnings
        if len(warnings) > before:
            self._ship_store_error = warnings[-1]

    def _refresh_ship_panel(self) -> None:
        """Refresh the ship card that shares the route page."""
        self.route_tab.set_ship_context(self._ship_context())

    def _ship_jump_range(self) -> float | None:
        """The current hull's maximum jump from the journal, if it is known."""
        snapshot = self._journal_snapshot
        if snapshot is None or snapshot.max_jump_range is None:
            return None
        value = snapshot.max_jump_range
        return value if value > 0 else None

    def _ship_context(self) -> ShipContext:
        note = self._journal_error or self._ship_store_error
        snapshot = self._journal_snapshot
        if self.manual_ship is not None:
            profile = ship_profile(self.manual_ship)
            source = "Корабль выбран вручную"
        elif snapshot is not None and snapshot.ship:
            profile = ship_profile(snapshot.ship)
            source = "Из журнала Elite Dangerous"
        else:
            profile = ship_profile(None)
            source = "Журнал не найден — выберите корабль вручную"
        jump_range = self._ship_jump_range()
        if jump_range is None:
            jump_range = self.settings.jump_range
        system = self.route_tab.current_system_name()
        if snapshot is not None and snapshot.system:
            system = snapshot.system
        return ShipContext(
            profile=profile,
            custom_name=snapshot.ship_name if snapshot is not None else "",
            system=system,
            jump_range=jump_range,
            fuel=snapshot.fuel if snapshot is not None else None,
            fuel_capacity=(
                snapshot.fuel_capacity if snapshot is not None else None
            ),
            next_leg_ly=self.route_tab.next_leg_ly(),
            source=source if not note else note,
        )

    # ------------------------------------------------------------------ #
    # Calculation
    # ------------------------------------------------------------------ #

    def _on_calculate(self) -> None:
        if self._busy:
            return
        try:
            settings = self._collect_settings()
        except ValueError as exc:
            messagebox.showerror("Расчёт", str(exc))
            return
        # Silently switching to the API when the chosen database has no path
        # hides a configuration mistake and then blames the network.
        if settings.source == "database" and settings.database is None:
            messagebox.showerror(
                "Источник данных",
                "Выбран локальный источник, но файл базы не указан.\n"
                "Выберите файл на вкладке «Настройки» или переключитесь на "
                "Spansh API.",
            )
            return
        if settings.source == "database" and not (
            settings.database and settings.database.is_file()
        ):
            messagebox.showerror(
                "Источник данных",
                f"Файл базы не найден:\n{settings.database_path}\n\n"
                "Соберите базу из дампа или укажите другой файл.",
            )
            return
        start = self.route_tab.start_system()
        end = self.route_tab.end_system()
        if not start:
            messagebox.showwarning("Расчёт", "Укажите начальную систему")
            return
        self.settings = settings
        try:
            self.settings_store.save(settings)
        except OSError as exc:
            messagebox.showerror("Настройки", f"Не удалось сохранить: {exc}")
            return

        self._cancel.clear()
        self._set_busy(True)
        self._run_started = time.monotonic()
        self._elapsed_shown = -1
        self.route_tab.set_progress(None, "Соединение с источником данных…")
        self.plan = None
        self.results = []
        self.picks = []
        self._last_note = ""
        self.route_tab.clear_results("Идёт расчёт...")

        self._worker = threading.Thread(
            target=self._calculate_worker,
            args=(settings, start, end, settings.jump_range, self.scorer),
            daemon=True,
        )
        self._worker.start()

    # ------------------------------------------------------------------ #
    # Neutron route
    # ------------------------------------------------------------------ #

    def _on_neutron_calculate(self) -> None:
        if self._busy:
            return
        try:
            settings = self._collect_settings()
        except ValueError as exc:
            messagebox.showerror("Нейтронный маршрут", str(exc))
            return
        if settings.source != "api":
            messagebox.showerror(
                "Нейтронный маршрут",
                "Нейтронный маршрут строится только через Spansh API; "
                "локальная база для него не подходит.",
            )
            return

        start = self.neutron_tab.start_system()
        end = self.neutron_tab.end_system()
        if not start:
            messagebox.showwarning(
                "Нейтронный маршрут", "Укажите начальную систему"
            )
            return
        if not end:
            messagebox.showwarning("Нейтронный маршрут", "Укажите цель")
            return
        if start.casefold() == end.casefold():
            messagebox.showerror(
                "Нейтронный маршрут",
                "Начальная система и цель совпадают: маршрута нет.",
            )
            return
        try:
            range_ly = self.neutron_tab.jump_range()
        except ValueError as exc:
            messagebox.showerror("Нейтронный маршрут", str(exc))
            return
        if not 1.0 <= range_ly <= 200.0:
            messagebox.showerror(
                "Нейтронный маршрут",
                "Дистанция прыжка должна быть от 1 до 200 св. лет",
            )
            return

        settings.neutron_start_system = start
        settings.neutron_end_system = end
        settings.neutron_jump_range = range_ly
        settings.neutron_use_neutron = self.neutron_tab.use_neutron()
        settings.neutron_objective = "min_jumps"
        self.settings = settings
        try:
            self.settings_store.save(settings)
        except OSError as exc:
            messagebox.showerror(
                "Нейтронный маршрут", f"Не удалось сохранить: {exc}"
            )
            return

        self._cancel.clear()
        self._set_busy(True)
        self._run_started = time.monotonic()
        self._elapsed_shown = -1
        self.neutron_route = None
        self.neutron_tab.clear_route("Идёт расчёт...")
        self.neutron_tab.set_progress(None, "Соединение со Spansh…")

        self._worker = threading.Thread(
            target=self._neutron_worker,
            args=(
                settings,
                start,
                end,
                range_ly,
                self.neutron_tab.use_neutron(),
            ),
            daemon=True,
        )
        self._worker.start()

    def _neutron_worker(
        self,
        settings: Settings,
        start_name: str,
        end_name: str,
        range_ly: float,
        use_neutron: bool,
    ) -> None:
        """Resolve both endpoints, then plot through the neutron plotter."""
        galaxy: Galaxy | None = None
        try:
            galaxy = open_galaxy(
                database=None,
                cache_directory=self.paths.cache,
                base_url=settings.base_url,
            )
            if not isinstance(galaxy, ApiGalaxy):
                raise GalaxyError(
                    "Нейтронный маршрут строится только через Spansh API; "
                    "локальная база для него не подходит."
                )
            start = galaxy.find_system(start_name)
            if start is None:
                raise NeutronRouteError(
                    f"Система «{start_name}» не найдена"
                )
            end = galaxy.find_system(end_name)
            if end is None:
                raise NeutronRouteError(f"Система «{end_name}» не найдена")
            if start.id64 == end.id64:
                raise NeutronRouteError(
                    "Начальная система и цель совпадают: маршрута нет."
                )

            ship = profile_for_range(range_ly)
            options = RouteOptions(
                use_neutron=use_neutron,
                objective="min_jumps",
                range_ly=range_ly,
            )
            self._post(
                "neutron_progress",
                (None, "Spansh строит нейтронный маршрут…"),
            )
            payload = galaxy.generic_route(
                start.id64,
                end.id64,
                ship,
                options,
                cancel=self._cancel,
                timeout=600.0,
            )
            if payload is None:
                if self._cancel.is_set():
                    self._post("neutron_cancelled", None)
                    return
                raise GalaxyError("Spansh не вернул маршрут")
            route = route_from_payload(payload, end.id64)
            self._post("neutron_results", route)
        except (GalaxyError, NeutronRouteError, ValueError, OSError) as exc:
            self._post("neutron_error", str(exc))
        except Exception as exc:  # pragma: no cover - defensive
            self._post(
                "neutron_error",
                f"Неожиданная ошибка: {type(exc).__name__}: {exc}",
            )
        finally:
            if galaxy is not None:
                galaxy.close()
            self._post("neutron_finished", None)

    def _on_terraform_search(self) -> None:
        if self._busy:
            return
        try:
            settings = self._collect_settings()
        except ValueError as exc:
            messagebox.showerror("Терраформируемые", str(exc))
            return
        if settings.source != "api":
            messagebox.showerror(
                "Терраформируемые",
                "Поиск терраформируемых тел идёт только через Spansh API. "
                "Локальная база хранит лишь landable HMC и не содержит "
                "остальные тела с terraforming_state.",
            )
            return

        start = self.terraform_tab.start_system()
        if not start:
            messagebox.showwarning(
                "Терраформируемые", "Укажите начальную систему"
            )
            return
        try:
            radius = self.terraform_tab.radius_ly()
            limit = self.terraform_tab.limit()
            subtype = self.terraform_tab.subtype()
            landable = self.terraform_tab.landable()
            arrival = self.terraform_tab.max_arrival_ls()
        except ValueError as exc:
            messagebox.showerror("Терраформируемые", str(exc))
            return

        settings.terraform_start_system = start
        settings.terraform_radius_ly = radius
        settings.terraform_limit = limit
        settings.terraform_subtype = subtype
        settings.terraform_landable = landable
        settings.terraform_max_arrival_ls = arrival or 0.0
        self.settings = settings
        try:
            self.settings_store.save(settings)
        except OSError as exc:
            messagebox.showerror(
                "Терраформируемые", f"Не удалось сохранить: {exc}"
            )
            return
        self.settings_tab.apply_terraform(settings)

        self._cancel.clear()
        self._set_busy(True)
        self._run_started = time.monotonic()
        self._elapsed_shown = -1
        self.terraform_result = None
        self.terraform_tab.clear_result("Идёт поиск...")
        self.terraform_tab.set_progress(None, "Соединение со Spansh…")

        self._worker = threading.Thread(
            target=self._terraform_worker,
            args=(settings, start, radius, limit, subtype, landable, arrival),
            daemon=True,
        )
        self._worker.start()

    def _terraform_worker(
        self,
        settings: Settings,
        start_name: str,
        radius: float,
        limit: int,
        subtype: str,
        landable: str,
        arrival: float | None,
    ) -> None:
        """Resolve the reference system, then walk the terraform pages."""
        galaxy: Galaxy | None = None
        try:
            galaxy = open_galaxy(
                database=None,
                cache_directory=self.paths.cache,
                base_url=settings.base_url,
            )
            if not isinstance(galaxy, ApiGalaxy):
                raise GalaxyError(
                    "Поиск терраформируемых тел идёт только через Spansh API."
                )
            api = galaxy
            reference = api.find_system(start_name)
            if reference is None:
                raise GalaxyError(f"Система «{start_name}» не найдена")
            query = TerraformQuery(
                reference=reference,
                radius_ly=radius,
                limit=limit,
                subtype=subtype,
                landable=landable,
                max_arrival_ls=arrival,
            )
            self._post(
                "terraform_progress",
                (
                    None,
                    f"Ищу Terraformable вокруг {reference.name} "
                    f"в радиусе {radius:g} св. лет…",
                ),
            )

            def fetch(page: int, size: int) -> BodySearchPage:
                return api.terraform_page(
                    reference,
                    radius,
                    page=page,
                    size=size,
                    subtype=subtype or None,
                    landable=landable,
                )

            def on_page(scanned: int, total: int | None, accepted: int) -> None:
                fraction = (
                    min(1.0, scanned / total)
                    if total is not None and total > 0
                    else None
                )
                message = f"Просмотрено строк: {scanned}"
                if total is not None:
                    message += f" из {total}"
                message += f"; подходит тел: {accepted}"
                self._post("terraform_progress", (fraction, message))

            result = collect_terraform_hits(
                fetch,
                query,
                on_page=on_page,
                cancel=self._cancel.is_set,
            )
            self._post("terraform_results", result)
        except TerraformCancelled:
            self._post("terraform_cancelled", None)
        except (GalaxyError, ValueError, OSError) as exc:
            if self._cancel.is_set():
                self._post("terraform_cancelled", None)
            else:
                self._post("terraform_error", str(exc))
        except Exception as exc:  # pragma: no cover - defensive
            self._post(
                "terraform_error",
                f"Неожиданная ошибка: {type(exc).__name__}: {exc}",
            )
        finally:
            if galaxy is not None:
                galaxy.close()
            self._post("terraform_finished", None)

    # ------------------------------------------------------------------ #
    # Colonisation
    # ------------------------------------------------------------------ #

    def _on_colonization_new(self) -> None:
        if self._busy:
            return
        try:
            settings = self._collect_settings()
            start = self.colonization_tab.start_system()
            limit = self.colonization_tab.limit()
            hide = self.colonization_tab.hide_occupied()
        except ValueError as exc:
            messagebox.showerror("Колонизация", str(exc))
            return
        if settings.source != "api":
            messagebox.showerror(
                "Колонизация",
                "Поиск систем для колонизации идёт только через Spansh API. "
                "Локальная база хранит лишь landable HMC и не знает "
                "население, флаги колонизации и станции.",
            )
            return
        if not start:
            messagebox.showwarning("Колонизация", "Укажите начальную систему")
            return

        settings.colonization_start_system = start
        settings.colonization_limit = limit
        settings.colonization_hide_occupied = hide
        self.settings = settings
        try:
            self.settings_store.save(settings)
        except OSError as exc:
            messagebox.showerror("Колонизация", f"Не удалось сохранить: {exc}")
            return
        self.settings_tab.apply_colonization(settings)

        self.colonization_result = None
        self.colonization_branch = None
        self.colonization_stations = None
        self.colonization_station_note = ""
        self.colonization_tab.reset_branch()
        self._begin_colonization(settings, start, limit, hide, None)

    def _on_colonization_continue(self) -> None:
        if self._busy:
            return
        branch = self.colonization_tab.branch()
        selected = self.colonization_tab.selected_system()
        if branch is None:
            messagebox.showwarning(
                "Колонизация",
                "Сначала начните ветку: «Продолжить» требует готовую цепочку.",
            )
            return
        if selected is None:
            messagebox.showwarning(
                "Колонизация",
                "Выберите следующую систему в таблице результатов.",
            )
            return
        try:
            next_branch = branch.extend(selected)
        except ValueError as exc:
            messagebox.showerror("Колонизация", str(exc))
            return
        try:
            settings = self._collect_settings()
            limit = self.colonization_tab.limit()
            hide = self.colonization_tab.hide_occupied()
        except ValueError as exc:
            messagebox.showerror("Колонизация", str(exc))
            return
        if settings.source != "api":
            messagebox.showerror(
                "Колонизация",
                "Продолжение ветки идёт только через Spansh API.",
            )
            return

        settings.colonization_limit = limit
        settings.colonization_hide_occupied = hide
        self.settings = settings
        try:
            self.settings_store.save(settings)
        except OSError as exc:
            messagebox.showerror("Колонизация", f"Не удалось сохранить: {exc}")
            return
        self.settings_tab.apply_colonization(settings)

        self.colonization_result = None
        self.colonization_stations = None
        self.colonization_station_note = ""
        self._begin_colonization(
            settings, selected.name, limit, hide, next_branch
        )

    def _begin_colonization(
        self,
        settings: Settings,
        start_name: str,
        limit: int,
        hide: bool,
        branch: Branch | None,
    ) -> None:
        self._cancel.clear()
        self._set_busy(True)
        self._run_started = time.monotonic()
        self._elapsed_shown = -1
        self.colonization_tab.clear_result("Идёт поиск...")
        self.colonization_tab.set_progress(None, "Соединение со Spansh…")
        self._worker = threading.Thread(
            target=self._colonization_worker,
            args=(settings, start_name, limit, hide, branch),
            daemon=True,
        )
        self._worker.start()

    def _colonization_worker(
        self,
        settings: Settings,
        start_name: str,
        limit: int,
        hide: bool,
        branch: Branch | None,
    ) -> None:
        """Resolve the anchor, walk claimable systems, then read stations.

        The station call is deliberately separate: a system search that
        succeeds must still show its candidates when the station endpoint is
        unavailable.  The logistics card then says the station list was not
        read instead of pretending there is no site.
        """
        galaxy: Galaxy | None = None
        try:
            galaxy = open_galaxy(
                database=None,
                cache_directory=self.paths.cache,
                base_url=settings.base_url,
            )
            if not isinstance(galaxy, ApiGalaxy):
                raise GalaxyError(
                    "Поиск систем для колонизации идёт только через Spansh API."
                )
            api = galaxy
            if branch is None:
                anchor = api.find_system(start_name)
                if anchor is None:
                    raise GalaxyError(f"Система «{start_name}» не найдена")
                branch = Branch.start(anchor)
            else:
                anchor = branch.last
            query = ColonizationQuery(
                anchor=anchor,
                limit=limit,
                hide_occupied=hide,
            )
            self._post(
                "colonization_progress",
                (
                    None,
                    f"Ищу свободные системы вокруг {anchor.name} "
                    f"в радиусе 15 св. лет…",
                ),
            )

            def fetch(page: int, size: int) -> SystemSearchPage:
                return api.colonization_systems(
                    anchor, query.radius_ly, page=page, size=size
                )

            def on_page(scanned: int, total: int | None, accepted: int) -> None:
                fraction = (
                    min(1.0, scanned / total)
                    if total is not None and total > 0
                    else None
                )
                message = f"Просмотрено строк: {scanned}"
                if total is not None:
                    message += f" из {total}"
                message += f"; подходит систем: {accepted}"
                self._post("colonization_progress", (fraction, message))

            result = collect_colony_systems(
                fetch,
                query,
                on_page=on_page,
                cancel=self._cancel.is_set,
            )
            if self._cancel.is_set():
                raise ColonizationCancelled

            self._post(
                "colonization_progress",
                (None, "Читаю станции якоря…"),
            )
            stations: StationSearchPage | None = None
            station_note = ""
            try:
                stations = api.stations_in_system(anchor)
            except (GalaxyError, OSError) as exc:
                station_note = str(exc)
            self._post(
                "colonization_results",
                (result, branch, stations, station_note),
            )
        except ColonizationCancelled:
            self._post("colonization_cancelled", None)
        except (GalaxyError, ValueError, OSError) as exc:
            if self._cancel.is_set():
                self._post("colonization_cancelled", None)
            else:
                self._post("colonization_error", str(exc))
        except Exception as exc:  # pragma: no cover - defensive
            self._post(
                "colonization_error",
                f"Неожиданная ошибка: {type(exc).__name__}: {exc}",
            )
        finally:
            if galaxy is not None:
                galaxy.close()
            self._post("colonization_finished", None)

    def _build_plan(
        self,
        galaxy: Galaxy,
        settings: Settings,
        start: SystemRef,
        end: SystemRef,
        jump: float,
    ) -> tuple[RoutePlan, list[RouteWaypoint] | None]:
        """The route to fly: Spansh's neutron plot, or a plain march.

        The plotter is the difference between 75 jumps and 170: it routes through
        neutron stars and white dwarfs, where a charged FSD covers three to four
        times the ship's range, and it answers in one request.  It is still a
        remote service, so any failure falls back to the march, which asks the
        galaxy itself.
        """
        plotter = getattr(galaxy, "plot_route", None)
        if callable(plotter):
            self._post(
                "progress",
                (None, "Spansh строит маршрут по нейтронным звёздам…"),
            )
            try:
                waypoints = plotter(start.name, end.name, jump, cancel=self._cancel)
            except GalaxyError as exc:
                self._post(
                    "progress",
                    (None, f"Маршрутизатор недоступен ({exc}), строю обычный маршрут"),
                )
                waypoints = None
            if waypoints:
                return (
                    plan_from_waypoints(
                        galaxy,
                        waypoints,
                        corridor=settings.corridor,
                        progress=self._progress,
                        cancel=self._cancel,
                    ),
                    list(waypoints),
                )
            if self._cancel.is_set():
                raise PlanCancelled("Расчёт отменён")
        self._post(
            "progress",
            (None, f"{start.name} → {end.name}: строю маршрут по {jump:g} св. лет"),
        )
        return (
            plan_route(
                galaxy,
                start,
                end,
                jump,
                corridor=settings.corridor,
                progress=self._progress,
                cancel=self._cancel,
            ),
            None,
        )

    def _build_tour(
        self,
        galaxy: Galaxy,
        start: SystemRef,
        jump: float,
        scorer: Scorer,
        settings: Settings,
    ) -> tuple[RoutePlan, list[SystemCandidates], list[str]]:
        """The ten best systems around the start, in the cheapest order.

        The tour no longer needs a destination: the commander stays local, so
        the search itself decides where the route goes.  The planner ranks the
        systems by how many candidates they hold and orders the stops, and the
        screenshot-friendly table is just the first ten of that ranking.
        """
        self._post(
            "progress",
            (
                None,
                f"Ищу лучшие системы в двух прыжках от {start.name}…",
            ),
        )
        snapshot = self._journal_snapshot
        return plan_system_tour(
            galaxy,
            start,
            jump,
            scorer,
            min_probability=settings.min_probability,
            min_sol_distance=MIN_TARGET_DISTANCE_FROM_SOL,
            extended_atmospheres=settings.extended_atmospheres,
            footfalled=snapshot.footfalled_keys if snapshot is not None else (),
            analysed=snapshot.analysed_keys if snapshot is not None else (),
            training_mode=settings.training_mode,
            labelled_systems=labelled_system_ids(
                self.label_report or LabelReport()
            ),
            ask_more=self._ask_more_time,
            progress=self._progress,
            cancel=self._cancel,
        )

    def _ask_more_time(self, found: int, wanted: int) -> bool:
        """Ask for another minute when the walk ran out with a short list.

        The planner calls this from the worker thread, so the question travels
        the usual way: ``_ask`` posts it, the window shows it, the answer comes
        back through the event.  A ``yes`` lets the planner read another stretch
        of rings; a ``no`` ends the walk on what was found.
        """
        return self._ask(
            PendingQuestion(
                text=(
                    f"За {TOUR_TIME_BUDGET:.0f} с найдено систем: {found} из "
                    f"{wanted}.\n\n"
                    "Продолжить поиск ещё на минуту, чтобы собрать самый "
                    "прибыльный маршрут?  Отказ оставит найденные системы."
                ),
            )
        )

    def _ask(self, question: PendingQuestion) -> bool:
        """Show ``question`` on the window thread and wait for the answer.

        The wait is sliced so Cancel still works: a commander who changed their
        mind must not be stuck behind a dialog the worker is waiting for.
        """
        self._post("question", question)
        while not question.done.wait(0.1):
            if self._cancel.is_set():
                raise PlanCancelled("Расчёт отменён")
        return question.answer

    def _calculate_worker(
        self,
        settings: Settings,
        start_name: str,
        end_name: str,
        jump: float,
        scorer: Scorer,
    ) -> None:
        galaxy: Galaxy | None = None
        try:
            galaxy = open_galaxy(
                database=settings.database,
                cache_directory=self.paths.cache,
                base_url=settings.base_url,
            )
            self._post("progress", (None, f"Источник: {galaxy.describe()}"))
            start = galaxy.find_system(start_name)
            if start is None:
                raise PlannerError(f"Система «{start_name}» не найдена")
            notes: list[str] = []
            if start.name.casefold() != start_name.casefold():
                # A fuzzy match is fine, but the commander must know the route
                # was built from a different system than the one typed.
                notes.append(f"«{start_name}» найдена как «{start.name}»")

            # Inside the bubble a find is almost always a rediscovery, so the
            # first step there cannot be promised.  The tour is built only from
            # stops whose first step is certain, and the bubble is the one place
            # where it certainly is not: refuse with an explanation instead of
            # returning a route that will disappoint on arrival.
            warning = bubble_warning(start)
            if warning:
                raise PlannerError(warning)

            # The tour needs the bodies search; the SQLite source has no such
            # index, so it keeps the old route-to-a-target behaviour.
            if callable(getattr(galaxy, "search_bodies", None)):
                plan, results, tour_notes = self._build_tour(
                    galaxy, start, jump, scorer, settings
                )
                # The plan already carries its own remarks; the loop below adds
                # the source-side ones to the same list.
                notes.extend(tour_notes)
                self._post(
                    "progress",
                    (
                        None,
                        f"Облёт: {len(plan.systems)} систем, "
                        f"{plan.total_jumps} прыжков",
                    ),
                )
                if not results:
                    notes.append(
                        "Кандидатов не найдено. Увеличьте дистанцию прыжка или "
                        "снизьте минимальную вероятность."
                    )
            else:
                if not end_name:
                    raise PlannerError(
                        "Источник без поиска тел строит маршрут до цели: "
                        "укажите конечную систему."
                    )
                end = galaxy.find_system(end_name)
                if end is None:
                    raise PlannerError(f"Система «{end_name}» не найдена")
                if end.name.casefold() != end_name.casefold():
                    notes.append(f"«{end_name}» найдена как «{end.name}»")
                plan, waypoints = self._build_plan(
                    galaxy, settings, start, end, jump
                )
                neutron_note = ""
                if waypoints:
                    neutron = sum(1 for item in waypoints if item.neutron_star)
                    neutron_note = f", точек подкачки FSD: {neutron}"
                self._post(
                    "progress",
                    (
                        None,
                        f"Маршрут: {plan.total_jumps} прыжков, "
                        f"{len(plan.systems)} систем в коридоре{neutron_note}",
                    ),
                )
                results, notes_ = collect_candidates(
                    galaxy,
                    plan,
                    scorer,
                    min_probability=settings.min_probability,
                    max_systems=settings.max_systems,
                    extended_atmospheres=settings.extended_atmospheres,
                    progress=self._progress,
                    cancel=self._cancel,
                )
                notes.extend(notes_)
                if not results:
                    notes.append(
                        "Кандидатов не найдено. Попробуйте расширить коридор, "
                        "увеличить дистанцию прыжка, снизить минимальную "
                        "вероятность или выбрать другую цель."
                    )

            picks = top_planets(results, limit=10)
            notes.extend(getattr(galaxy, "warnings", []))
            note = " ".join(dict.fromkeys(notes))
            if note and results:
                note = "Готово, с замечаниями: " + note
            self._post("results", (plan, results, picks, note))
        except PlanCancelled:
            self._post("cancelled", None)
        except (PlannerError, GalaxyError, ValueError, OSError) as exc:
            self._post("error", str(exc))
        except Exception as exc:  # pragma: no cover - defensive
            self._post("error", f"Неожиданная ошибка: {type(exc).__name__}: {exc}")
        finally:
            if galaxy is not None:
                galaxy.close()
            self._post("finished", None)

    def _progress(self, done: int, total: int, message: str) -> None:
        fraction = (done / total) if total > 0 else None
        self._post("progress", (fraction, message))

    def _on_cancel(self) -> None:
        if self._busy:
            self._cancel.set()
            self.route_tab.set_status("Останавливаюсь...")
            self.settings_tab.set_status("Останавливаюсь...")
            self.neutron_tab.set_status("Останавливаюсь...")
            self.terraform_tab.set_status("Останавливаюсь...")
            self.colonization_tab.set_status("Останавливаюсь...")

    # ------------------------------------------------------------------ #
    # Learning
    # ------------------------------------------------------------------ #

    def _on_learn(self) -> None:
        if self._busy:
            messagebox.showinfo(
                "Обучение", "Дождитесь окончания текущей операции"
            )
            return
        if not self.results:
            messagebox.showinfo("Обучение", "Сначала постройте маршрут")
            return
        try:
            entries = self.route_tab.entries()
        except ValueError as exc:
            messagebox.showerror("Обучение", str(exc))
            return
        # Manual counts are statistics, not labels: L-3 trains on journal
        # evidence, so an empty table must not block a journal-only update.
        kind = "learned" if isinstance(self.scorer, LogisticScorer) else "prior"
        reported: list[SystemObservation] = []
        for system, count in entries:
            confirmed = self._journal_confirmations.get(
                system.system.id64, (0, ())
            )[1]
            reported.append(
                SystemObservation(
                    system_id64=system.system.id64,
                    system_name=system.system.name,
                    found=count,
                    bodies=[scored.body for scored in system.bodies],
                    probabilities=[scored.probability for scored in system.bodies],
                    scorer_kind=kind,
                    confirmed_bodies=list(confirmed),
                )
            )

        existing = self.observations.load()
        merged = merge_observations(existing, reported)
        try:
            self.observations.replace(merged)
        except OSError as exc:
            messagebox.showerror(
                "Обучение", f"Не удалось записать наблюдения: {exc}"
            )
            return
        try:
            self.stats_store.record_report(reported)
            self.stats_store.save()
        except OSError as exc:
            self.startup_warnings.append(f"Статистика не сохранена: {exc}")

        rows, dataset, _label_report = self._learning_dataset()
        outcome = evaluate_publication(
            rows,
            self.scorer,
            sample_weights=dataset.row_weights or None,
        )
        if outcome.ok and outcome.scorer is not None:
            # Build the candidate, but do not touch model.json: publication is
            # an explicit second action on the training page.
            self._pending_publication = outcome
            self._pending_dataset = dataset
            self._last_fit_reason = ""
            self._refresh_report()
            self._refresh_stats()
            messagebox.showinfo(
                "Кандидат готов",
                "\n".join(self._publication_lines(outcome, dataset))
                + "\n\nАктивная модель не изменена. Проверьте метрики и нажмите "
                "«Применить» на вкладке «Дообучение».",
            )
            return
        self._pending_publication = None
        self._pending_dataset = None
        self._last_fit_reason = outcome.reason
        details = list(dataset.composition_lines())
        if outcome.readiness is not None:
            details.extend(outcome.readiness.lines())
        messagebox.showwarning(
            "Модель не обучена",
            outcome.reason
            + "\n\n"
            + "\n".join(details)
            + "\n\nТекущая модель не изменена.",
        )
        self._refresh_report()
        self._refresh_stats()

    def _publication_lines(
        self, outcome: PublicationOutcome, dataset: DatasetReport
    ) -> list[str]:
        """The same short candidate summary for the dialog and the tab."""
        scorer = outcome.scorer
        lines = list(dataset.composition_lines())
        if outcome.readiness is not None:
            lines.extend(outcome.readiness.lines())
        if scorer is not None:
            metrics = scorer.metrics
            if metrics.auc is not None:
                lines.append(
                    f"AUC на обучении {metrics.auc:.3f}; "
                    f"строк {metrics.n_positives} positive / "
                    f"{metrics.n_negatives} negative."
                )
            if outcome.holdout is not None:
                holdout = outcome.holdout
                previous = outcome.previous
                lines.append(
                    "Time holdout: "
                    f"Brier {previous.brier if previous else 'n/a'} -> "
                    f"{holdout.brier}; "
                    f"AUC {previous.auc if previous else 'n/a'} -> "
                    f"{holdout.auc}; "
                    f"ECE {previous.ece if previous else 'n/a'} -> "
                    f"{holdout.ece}"
                )
        lines.append(f"Причина: {outcome.reason}")
        return lines

    def _on_apply_model(self) -> None:
        """Publish the waiting candidate after an explicit confirmation."""
        outcome = self._pending_publication
        dataset = self._pending_dataset
        if outcome is None or outcome.scorer is None or dataset is None:
            messagebox.showinfo(
                "Применить модель",
                "Сначала проверьте дообучение: кандидата на публикацию нет.",
            )
            return
        if self._busy:
            messagebox.showinfo(
                "Применить модель", "Дождитесь окончания текущей операции"
            )
            return
        if not messagebox.askyesno(
            "Применить модель",
            "\n".join(self._publication_lines(outcome, dataset))
            + "\n\nТекущая модель будет заменена. Продолжить?",
        ):
            return
        try:
            saved = self.model_store.publish(
                outcome.scorer,
                dataset_hash=outcome.dataset_hash,
                reason=outcome.reason,
            )
        except (OSError, ValueError) as exc:
            self._last_fit_reason = f"публикация не записана: {exc}"
            self._refresh_report()
            messagebox.showerror(
                "Применить модель", f"Модель не опубликована: {exc}"
            )
            return
        self.scorer = saved
        self._pending_publication = None
        self._pending_dataset = None
        self._last_fit_reason = ""
        if self.results:
            self._rescore()
        self.route_tab.clear_entries()
        self._refresh_report()
        self._refresh_stats()
        messagebox.showinfo(
            "Модель опубликована",
            f"Активная версия: v{saved.version}; "
            f"признаки v{saved.features_version}.\n\n"
            "Напоминание: вероятности — это гипотезы. Проверяйте тела "
            "в игре, а не доверяйте проценту вслепую.",
        )

    # ------------------------------------------------------------------ #
    # Arrival card and contradiction review
    # ------------------------------------------------------------------ #

    def _refresh_arrival(self) -> None:
        snapshot = self._journal_snapshot
        if snapshot is None:
            self.route_tab.clear_arrival()
            return
        summary = build_arrival_summary(
            snapshot,
            self._feedback_history,
            self.label_report or LabelReport(),
        )
        if summary is None:
            self.route_tab.clear_arrival()
            return
        key = f"{summary.system_id64}:{summary.visit_id or summary.system_name}"
        if key == self._arrival_dismissed:
            self.route_tab.clear_arrival()
            return
        self.route_tab.set_arrival(summary)

    def _on_arrival_dismiss(self, summary: ArrivalSummary) -> None:
        self._arrival_dismissed = (
            f"{summary.system_id64}:{summary.visit_id or summary.system_name}"
        )

    def _on_review_arrival(self, summary: ArrivalSummary) -> None:
        """The arrival card opens the review tab, never a modal over the route."""
        self.show_page("training")
        self.training_tab.focus_review()

    def _label_for_pick(self, pick: PlanetPick) -> BodyLabel | None:
        report = self.label_report
        if report is None:
            return None
        return report.for_body(
            pick.system.id64,
            pick.body.name,
            system_name=pick.system.name,
        )

    def _on_resolve_review(self, surprise: Surprise, resolution: str) -> None:
        if self.review_store is None:
            messagebox.showerror(
                "Противоречия",
                "Файл surprise-reviews.jsonl отключён: разбор не сохранится.",
            )
            return
        entry = ReviewEntry(
            kind=surprise.kind,
            system_id64=surprise.system_id64,
            system_name=surprise.system_name,
            body_name=surprise.body_name,
            label=surprise.label,
            predicted=surprise.predicted,
            resolution=resolution,
            note="",
        )
        try:
            self.review_store.record(entry)
            self.reviews = self.review_store.load()
        except (OSError, ReviewError) as exc:
            messagebox.showerror("Противоречия", f"Разбор не сохранён: {exc}")
            return
        if self._pending_publication is not None:
            self._pending_publication = None
            self._pending_dataset = None
            self._last_fit_reason = (
                "Состав датасета изменился после разбора противоречия; "
                "кандидат снят, проверьте дообучение заново."
            )
        self._refresh_report()
        self._refresh_arrival()

    def _learning_dataset(
        self,
    ) -> tuple[list[TrainingRow], DatasetReport, LabelReport]:
        """Rows from frozen plan features plus the seed positives.

        Recomputes the label report at the same time: the body card and the
        review tab need the same snapshot the dataset was built from.
        """
        seed_rows = seed_training_rows(self.seed)
        history = FeedbackHistory()
        if self.feedback_store is not None:
            try:
                history = self.feedback_store.load()
                if history.warnings:
                    self._feedback_error = "; ".join(history.warnings)
                else:
                    self._feedback_error = ""
            except (OSError, FeedbackError, ValueError) as exc:
                self._feedback_error = str(exc)
        self._feedback_history = history
        labels = label_history(history)
        self.label_report = labels
        try:
            dataset = build_feedback_dataset(
                history,
                reviews=self.reviews,
                weighting=self.settings.ips_weighting,
            ).with_seed(seed_rows)
        except (OSError, FeedbackError, ValueError) as exc:
            self._feedback_error = str(exc)
            dataset = DatasetReport().with_seed(seed_rows)
        return list(dataset.rows), dataset, labels

    def _remember_plan_snapshots(
        self, plan: RoutePlan, results: list[SystemCandidates]
    ) -> None:
        """Freeze the offered candidates before the journal can change them."""
        if self.feedback_store is None or not results:
            return
        try:
            snapshots = snapshot_plans(plan, results, self.scorer)
            if plan.verification is not None:
                snapshots.extend(
                    snapshot_plans(
                        plan,
                        [plan.verification.candidates],
                        self.scorer,
                        created_at=snapshots[0].created_at if snapshots else "",
                    )
                )
            if snapshots:
                self.feedback_store.merge(plans=snapshots)
            self._feedback_error = ""
        except (OSError, FeedbackError, ValueError) as exc:
            self._feedback_error = str(exc)

    def _on_rollback_model(self) -> None:
        if self._busy:
            messagebox.showinfo(
                "Откат модели", "Дождитесь окончания текущей операции"
            )
            return
        if not isinstance(self.scorer, LogisticScorer):
            messagebox.showinfo(
                "Откат модели", "Нет активной обученной модели для отката."
            )
            return
        if not messagebox.askyesno(
            "Откат модели",
            "Вернуть предыдущую опубликованную версию? "
            "Текущая версия останется в истории, откат будет записан в журнал.",
        ):
            return
        outcome = self.model_store.rollback(
            reason="кнопка отката в окне обучения"
        )
        if not outcome.ok or outcome.scorer is None:
            messagebox.showwarning("Откат модели", outcome.reason)
            return
        self.scorer = outcome.scorer
        self._pending_publication = None
        self._pending_dataset = None
        self._last_fit_reason = outcome.reason
        if self.results:
            self._rescore()
        self._refresh_report()
        self._refresh_stats()
        messagebox.showinfo(
            "Модель откачена",
            f"{outcome.reason}.\n"
            f"Активная версия: v{outcome.to_version}.",
        )

    def _rescore(self) -> None:
        """Apply the current scorer to the results already on screen."""
        for system in self.results:
            system.bodies = [
                BodyScore(
                    body=scored.body,
                    probability=self.scorer.probability(scored.body),
                    tier=scored.tier,
                )
                for scored in system.bodies
            ]
            system.bodies.sort(key=lambda item: -item.probability)
        self.results.sort(key=lambda item: -item.system_probability)
        self.picks = top_planets(self.results, limit=10)
        self.route_tab.rescore(self.results, self.picks)

    def _on_reset_model(self) -> None:
        if self._busy:
            messagebox.showinfo(
                "Сброс обучения", "Дождитесь завершения текущего расчёта"
            )
            return
        if not messagebox.askyesno(
            "Сброс обучения",
            "Удалить обученные веса и вернуться к эвристике?\n"
            "Журнал наблюдений останется — веса можно будет построить заново.",
        ):
            return
        self.model_store.clear()
        self.scorer = PriorScorer()
        self._pending_publication = None
        self._pending_dataset = None
        self._last_fit_reason = ""
        if self.results:
            self._rescore()
        self._refresh_report()

    def _probability_caption(self) -> str:
        """What the percentages in the tables mean, in this state."""
        if isinstance(self.scorer, LogisticScorer):
            metrics = self.scorer.metrics
            head = (
                "Обученная логистическая модель на "
                f"{metrics.n_positives} находках и {metrics.n_negatives} пустых "
                "планетах. "
            )
            calibration = self.scorer.calibration
            if calibration is None:
                return head + (
                    "Калибровка не применена: проценты задают порядок планет, "
                    "но не измеряют частоту находок."
                )
            return head + (
                f"Проценты калиброваны (v{calibration.version}) на "
                f"{calibration.rows} отложенных телах с ECE "
                f"{calibration.ece_after:.2f}. Это оценка, а не гарантия."
            )
        return (
            "Вероятность — приор проекта (правила плюс подтверждённые находки), "
            "а не калиброванная вероятность: он задаёт порядок планет, но не "
            "измеряет частоту находок."
        )

    def _self_labelled(self, observations: list[SystemObservation]) -> int:
        return sum(1 for item in observations if item.scorer_kind == "learned")

    def _on_training_mode(self, enabled: bool) -> None:
        """Persist the L-5 switch and keep the verification card in sync.

        Turning training mode on does not fabricate a stop for the plan that is
        already on screen: that plan was calculated under the old setting.  The
        card says so, and the next calculation fills it.
        """
        enabled = bool(enabled)
        self.settings.training_mode = enabled
        self.training_tab.set_training_mode(enabled)
        try:
            self.settings_store.save(self.settings)
        except OSError as exc:
            self.route_tab.set_status(
                f"Режим обучения не сохранён в настройках: {exc}"
            )
        else:
            self.route_tab.set_status(
                "Режим обучения включён; проверочная остановка появится "
                "в следующем расчёте."
                if enabled
                else "Режим обучения выключен; проверочные остановки не "
                "предлагаются."
            )
        self.route_tab.set_verification(
            self.plan.verification if self.plan is not None else None,
            training_mode=enabled,
        )

    def _on_ips_weighting(self, enabled: bool) -> None:
        """Persist the experimental IPS switch; the bias guard stays in charge.

        Turning it on never bypasses the dataset guard: below 20 labels, with
        one class, or with a concentrated effective sample the rows keep weight
        1.0 and the report says why.
        """
        enabled = bool(enabled)
        previous = self.settings.ips_weighting
        self.settings.ips_weighting = enabled
        try:
            self.settings_store.save(self.settings)
        except OSError as exc:
            self.settings.ips_weighting = previous
            self.training_tab.set_ips_weighting(previous)
            messagebox.showerror(
                "Обучение", f"Настройка IPS не сохранена: {exc}"
            )
            return
        self.training_tab.set_ips_weighting(enabled)
        self._refresh_report()

    def _refresh_report(self) -> None:
        rows, dataset, labels = self._learning_dataset()
        extra = list(dataset.composition_lines())
        extra.extend(
            [
                f"Файл меток: {self.paths.feedback}",
                f"Активная модель: {self.paths.model}",
                f"Версии модели: {self.paths.models}",
                f"Журнал откатов: {self.paths.model_rollbacks}",
            ]
        )
        if isinstance(self.scorer, LogisticScorer):
            extra.append(
                f"Активная версия: v{self.scorer.version}; "
                f"датасет {self.scorer.dataset_hash[:12] or 'n/a'}; "
                f"признаки v{self.scorer.features_version}."
            )
            if self.scorer.reason:
                extra.append(f"Причина публикации: {self.scorer.reason}")
            if self.scorer.holdout is not None:
                holdout = self.scorer.holdout
                extra.append(
                    "Holdout: "
                    f"Brier {holdout.brier}; AUC {holdout.auc}; "
                    f"ECE {holdout.ece}; строк {holdout.n_positives + holdout.n_negatives}, "
                    f"систем {holdout.groups}."
                )
        history = self.model_store.history()
        if history:
            extra.append(
                f"Опубликованных версий: {len(history)}; "
                f"последняя v{history[-1].version}."
            )
        if self._feedback_error:
            extra.append(f"Журнал меток: {self._feedback_error}")
        if self._last_fit_reason:
            extra.append(f"Последняя попытка: {self._last_fit_reason}")
        if self.observations.warnings:
            extra.append(
                "Замечания к наблюдениям: "
                + "; ".join(self.observations.warnings)
            )
        if self.startup_warnings:
            extra.append(
                "Замечания к файлам профиля: "
                + "; ".join(self.startup_warnings)
            )
        extra.extend(
            [
                "",
                "Правила разметки:",
                "  positive только после ScanOrganic Analyse по Stratum;",
                "  negative только после полного DSS, где список genus известен "
                "и в нём нет Stratum;",
                "  пропущенные тела остаются unknown/censored и не идут в обучение.",
            ]
        )
        self.training_tab.set_report(report(self.scorer, extra="\n".join(extra)))
        self.training_tab.set_ips_weighting(self.settings.ips_weighting)
        try:
            bias = build_propensity_report(self._feedback_history)
        except (OSError, ValueError) as exc:
            self.training_tab.set_bias(
                f"Отчёт о смещении не построен: {exc}",
                summary="Смещение выборки недоступно",
            )
            self.training_tab.set_ips_status(
                "IPS недоступен: отчёт о смещении не построен."
            )
        else:
            if not bias.weights_ready:
                ips_state = f"IPS не применяется: {bias.weighting_blocker}."
            elif self.settings.ips_weighting:
                ips_state = "IPS-веса включены в обучение; holdout не взвешен."
            else:
                ips_state = "Выборка готова, IPS-веса выключены."
            self.training_tab.set_bias(
                bias.text(),
                summary=(
                    f"Смещение выборки: размечено {bias.labelled} из "
                    f"{bias.offered} предложенных тел; {ips_state}"
                ),
            )
            self.training_tab.set_ips_status(ips_state)

        resolutions = {
            surprise.key: self.reviews.resolution_for(
                surprise.kind, surprise.system_id64, surprise.body_name
            )
            for surprise in labels.surprises
        }
        self.training_tab.set_review(labels.surprises, resolutions)

        pending = self._pending_publication
        pending_dataset = self._pending_dataset
        if pending is not None and pending_dataset is not None:
            self.training_tab.set_learning(
                summary="Кандидат готов. Проверьте метрики и нажмите «Применить».",
                detail=" · ".join(
                    self._publication_lines(pending, pending_dataset)
                ),
                ready=True,
            )
        elif self._last_fit_reason:
            self.training_tab.set_learning(
                summary="Кандидат не прошёл проверку; активная модель не изменена.",
                detail=self._last_fit_reason,
                ready=False,
            )
        else:
            self.training_tab.set_learning(
                summary="Кандидата на публикацию нет.",
                detail=(
                    "Нажмите «Проверить дообучение» на странице маршрута. "
                    "Кандидат появится здесь и будет ждать «Применить»."
                ),
                ready=False,
            )

    # ------------------------------------------------------------------ #
    # Export
    # ------------------------------------------------------------------ #

    def _export_rows(self) -> list[tuple[SystemCandidates, BodyScore, int]]:
        """Every scored body on the route, not just the top ten."""
        picks = self.picks or top_planets(self.results, limit=10)
        ranks = {
            (pick.system.id64, pick.body.id64): pick.rank for pick in picks
        }
        rows: list[tuple[SystemCandidates, BodyScore, int]] = []
        for system in self.results:
            for scored in system.bodies:
                rows.append(
                    (
                        system,
                        scored,
                        ranks.get((system.system.id64, scored.body.id64), 0),
                    )
                )
        rows.sort(key=lambda item: -item[1].probability)
        return rows

    def _on_export(self) -> None:
        if not self.results:
            messagebox.showinfo("Экспорт", "Сначала рассчитайте маршрут")
            return
        rows = self._export_rows()
        if not rows:
            messagebox.showinfo(
                "Экспорт",
                "В результатах нет ни одной планеты-кандидата: экспортировать нечего.",
            )
            return
        path = filedialog.asksaveasfilename(
            title="Сохранить таблицу",
            defaultextension=".csv",
            filetypes=[("CSV", "*.csv"), ("Все файлы", "*.*")],
            initialfile="stratum_route.csv",
        )
        if not path:
            return
        try:
            with Path(path).open("w", encoding="utf-8-sig", newline="") as handle:
                writer = csv.writer(handle, delimiter=";")
                writer.writerow(
                    [
                        "Система",
                        "От старта, св. лет",
                        "Прыжков",
                        "Планета",
                        "T, K",
                        "g",
                        "P, атм",
                        "Атмосфера",
                        "Вероятность",
                        "Класс",
                        "До прибытия, ls",
                        "Место в топ-10",
                    ]
                )
                for system, scored, rank in rows:
                    body = scored.body
                    writer.writerow(
                        [
                            system.system.name,
                            f"{system.distance_from_start:.0f}",
                            system.jumps,
                            body.name,
                            _number(body.temperature, 1),
                            _number(body.gravity, 3),
                            _number(body.pressure, 4),
                            body.atmosphere,
                            f"{scored.probability:.4f}",
                            scored.tier,
                            _number(body.distance_to_arrival, 0),
                            str(rank) if rank else "",
                        ]
                    )
        except OSError as exc:
            messagebox.showerror("Экспорт", str(exc))
            return
        self.route_tab.set_status(
            f"Сохранено планет: {len(rows)} (вся таблица, не только топ-10): {path}"
        )

    def _on_copy_planets(self) -> None:
        if not self.picks:
            messagebox.showinfo("Топ-10", "Сначала рассчитайте маршрут")
            return
        lines = [
            f"{pick.rank}. {pick.system.name} — {pick.body.name} — "
            f"{pick.probability:.0%}"
            for pick in self.picks
        ]
        self.root.clipboard_clear()
        self.root.clipboard_append("\n".join(lines))
        self.route_tab.set_status("Топ-10 скопирован в буфер обмена")

    # ------------------------------------------------------------------ #
    # Worker plumbing
    # ------------------------------------------------------------------ #

    def _post(self, kind: str, payload: Any) -> None:
        self._queue.put((kind, payload))

    def _drain_queue(self) -> None:
        while True:
            try:
                kind, payload = self._queue.get_nowait()
            except queue.Empty:
                break
            if kind == "progress":
                # Import reports a bare string (its own progress bar lives on
                # the settings tab); the route worker reports (fraction, text).
                if isinstance(payload, tuple):
                    fraction, message = payload
                    self.route_tab.set_progress(fraction, str(message))
                else:
                    self.route_tab.set_status(str(payload))
            elif kind == "services":
                self._apply_service_statuses(payload)
            elif kind == "neutron_progress":
                fraction, message = payload
                self.neutron_tab.set_progress(fraction, str(message))
            elif kind == "neutron_results":
                self._set_busy(False)
                self.neutron_route = payload
                self.neutron_tab.show_route(payload)
                self.show_page("neutron")
                self.settings_tab.set_status("Маршрут рассчитан")
            elif kind == "neutron_error":
                self._set_busy(False)
                self.neutron_route = None
                self.neutron_tab.clear_route("Ошибка — маршрут не построен")
                messagebox.showerror("Нейтронный маршрут", str(payload))
            elif kind == "neutron_cancelled":
                self._set_busy(False)
                self.neutron_route = None
                self.neutron_tab.clear_route("Расчёт отменён")
            elif kind == "neutron_finished":
                self._set_busy(False)
            elif kind == "terraform_progress":
                fraction, message = payload
                self.terraform_tab.set_progress(fraction, str(message))
            elif kind == "terraform_results":
                self._set_busy(False)
                self.terraform_result = payload
                self.terraform_tab.show_result(payload)
                self.show_page("terraform")
                self.settings_tab.set_status("Поиск терраформируемых тел завершён")
            elif kind == "terraform_error":
                self._set_busy(False)
                self.terraform_result = None
                self.terraform_tab.clear_result("Ошибка — поиск не выполнен")
                messagebox.showerror("Терраформируемые", str(payload))
            elif kind == "terraform_cancelled":
                self._set_busy(False)
                self.terraform_result = None
                self.terraform_tab.clear_result("Поиск отменён")
            elif kind == "terraform_finished":
                self._set_busy(False)
            elif kind == "colonization_progress":
                fraction, message = payload
                self.colonization_tab.set_progress(fraction, str(message))
            elif kind == "colonization_results":
                self._set_busy(False)
                result, branch, stations, station_note = payload
                self.colonization_result = result
                self.colonization_branch = branch
                self.colonization_stations = stations
                self.colonization_station_note = station_note
                self.colonization_tab.show_result(
                    result, branch, stations, station_note
                )
                self.show_page("colonization")
                self.settings_tab.set_status(
                    "Поиск систем для колонизации завершён"
                )
            elif kind == "colonization_error":
                self._set_busy(False)
                self.colonization_result = None
                self.colonization_stations = None
                self.colonization_station_note = ""
                self.colonization_tab.clear_result(
                    "Ошибка — поиск не выполнен"
                )
                messagebox.showerror("Колонизация", str(payload))
            elif kind == "colonization_cancelled":
                self._set_busy(False)
                self.colonization_result = None
                self.colonization_stations = None
                self.colonization_station_note = ""
                self.colonization_tab.clear_result("Поиск отменён")
            elif kind == "colonization_finished":
                self._set_busy(False)
            elif kind == "journal":
                result, reapply, force = payload
                self._apply_journal_result(
                    result, reapply=reapply, force=force
                )
            elif kind == "download_progress":
                self.settings_tab.set_download_progress(str(payload))
            elif kind == "question":
                # A worker asks; the dialog belongs to the window thread, and
                # the answer travels back through the event the worker waits on.
                # The only question left is "another minute of searching?", so
                # the conservative default is "no".
                question = payload
                question.answer = messagebox.askyesno(
                    question.title,
                    question.text,
                    icon=messagebox.QUESTION,
                    default=messagebox.NO,
                    parent=self.root,
                )
                question.done.set()
            elif kind == "results":
                plan, results, picks, note = payload
                self._show_results(plan, results, picks, note)
            elif kind == "cancelled":
                self._set_busy(False)
                self.route_tab.clear_results("Расчёт отменён — таблица очищена")
            elif kind == "import_cancelled":
                self._set_busy(False)
                self.settings_tab.set_status("Импорт отменён, база не изменена")
            elif kind == "download_cancelled":
                self._set_busy(False)
                self.settings_tab.set_status("Загрузка отменена, частичный файл удалён")
            elif kind == "download_error":
                self._set_busy(False)
                self.settings_tab.set_status(f"Офлайн-база не скачана: {payload}")
                messagebox.showerror("Офлайн-база", str(payload))
            elif kind == "import_done":
                path, summary = payload
                self._after_import(path, summary)
            elif kind == "error":
                self._set_busy(False)
                # A failed run must not leave the previous route on screen, as
                # if those numbers belonged to the new request.
                self.route_tab.clear_results("Ошибка — таблица очищена")
                messagebox.showerror("Ошибка", str(payload))
            elif kind == "finished":
                self._set_busy(False)
        self._tick_elapsed()
        self.root.after(120, self._drain_queue)

    def _tick_elapsed(self) -> None:
        """Keep the seconds moving while a stage has no estimate yet."""
        if not self._busy or self._run_started is None:
            return
        half = int((time.monotonic() - self._run_started) * 2)
        if half == self._elapsed_shown:
            return
        self._elapsed_shown = half
        if self.current_page == "neutron":
            self.neutron_tab.set_progress_elapsed(half / 2)
        elif self.current_page == "terraform":
            self.terraform_tab.set_progress_elapsed(half / 2)
        elif self.current_page == "colonization":
            self.colonization_tab.set_progress_elapsed(half / 2)
        else:
            self.route_tab.set_progress_elapsed(half / 2)

    def _show_results(
        self,
        plan: RoutePlan,
        results: list[SystemCandidates],
        picks: list[PlanetPick],
        note: str,
    ) -> None:
        self.plan = plan
        self.results = results
        self.picks = picks
        self._remember_plan_snapshots(plan, results)
        model_note = (
            "обученная модель"
            if isinstance(self.scorer, LogisticScorer)
            else "приор, без обучения"
        )
        base = (
            f"Облёт {len(plan.systems)} систем от {plan.start.name}: "
            f"{plan.total_jumps} прыжков, {plan.total_ly:.0f} св. лет. "
            f"Модель: {model_note}."
            if plan.tour
            else f"{plan.start.name} → {plan.end.name}: {plan.total_jumps} "
            f"прыжков, {plan.total_ly:.0f} св. лет. Модель: {model_note}."
        )
        status = note or base
        if note and plan.notes and not any(
            item in note for item in plan.notes
        ):
            status += " " + " ".join(plan.notes[:2])
        if plan.verification is not None:
            status += (
                f" Проверочная остановка: {plan.verification.system.name} — "
                "вне основного маршрута."
            )
        self._last_note = status
        self.route_tab.set_verification(
            plan.verification, training_mode=self.settings.training_mode
        )
        self.route_tab.show_results(plan, results, picks, note=status)
        if self._journal_snapshot is not None:
            # The new route has fresh body lists; attach them to journal finds
            # that were recorded while the table was still empty.
            self._apply_journal(self._journal_snapshot)
        if results:
            self.show_page("route")
            self.route_tab.systems_table.focus_first_entry()

    def _after_import(self, path: str, summary: str) -> None:
        self.settings_tab.database_var.set(path)
        self.settings_tab.source_var.set("database")
        self.settings_tab._sync_state()
        self._on_save_settings()
        self.settings_tab.set_status(f"База готова: {summary}")
        self.route_tab.set_status(f"База собрана: {summary}")
        messagebox.showinfo(
            "База готова",
            f"{summary}\n\nИсточник переключён на локальную базу:\n{path}",
        )

    def _set_busy(self, busy: bool, *, downloading: bool = False) -> None:
        self._busy = busy
        if not busy:
            self._run_started = None
        self.route_tab.set_busy(busy)
        self.neutron_tab.set_busy(busy)
        self.terraform_tab.set_busy(busy)
        self.colonization_tab.set_busy(busy)
        self.settings_tab.set_busy(busy, downloading=downloading)

    def _on_close(self) -> None:
        try:
            self.settings = self._collect_settings()
            try:
                self.settings.neutron_start_system = (
                    self.neutron_tab.start_system()
                )
                self.settings.neutron_end_system = self.neutron_tab.end_system()
                self.settings.neutron_jump_range = self.neutron_tab.jump_range()
                self.settings.neutron_use_neutron = (
                    self.neutron_tab.use_neutron()
                )
            except ValueError:
                # Keep the last valid defaults rather than refusing to close
                # because a field on another page holds half-typed text.
                pass
            try:
                self.settings.terraform_start_system = (
                    self.terraform_tab.start_system()
                )
                self.settings.terraform_radius_ly = (
                    self.terraform_tab.radius_ly()
                )
                self.settings.terraform_limit = self.terraform_tab.limit()
                self.settings.terraform_subtype = self.terraform_tab.subtype()
                self.settings.terraform_landable = self.terraform_tab.landable()
                self.settings.terraform_max_arrival_ls = (
                    self.terraform_tab.max_arrival_ls() or 0.0
                )
            except ValueError:
                pass
            try:
                self.settings.colonization_start_system = (
                    self.colonization_tab.start_system()
                )
                self.settings.colonization_limit = self.colonization_tab.limit()
                self.settings.colonization_hide_occupied = (
                    self.colonization_tab.hide_occupied()
                )
            except ValueError:
                pass
            self.settings_store.save(self.settings)
        except Exception:
            pass
        if self._journal_poll_id is not None:
            try:
                self.root.after_cancel(self._journal_poll_id)
            except tk.TclError:
                pass
            self._journal_poll_id = None
        self._cancel_service_monitor()
        self._cancel_stream_hold()
        self._cancel.set()
        self.root.destroy()


def _number(value: float | None, digits: int) -> str:
    return "" if value is None else f"{value:.{digits}f}"


__all__ = [
    "MIN_TARGET_DISTANCE_FROM_SOL",
    "PendingQuestion",
    "StratumApp",
    "bubble_warning",
]

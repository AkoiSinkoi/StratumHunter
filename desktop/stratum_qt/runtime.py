"""Shared live runtime for the PySide6 shell.

The Qt window owns presentation; this module owns the application wiring that
used to live in :mod:`stratum_desktop.app`: profile paths, persisted settings,
the journal poll, the stores and the background jobs.  It imports no Tk code,
so the same domain objects drive both shells while the port is in progress.

Everything that touches the window is a signal.  The journal poll parses the
journal, merges the statistics, replaces the observations and rebuilds the
training report on its worker thread, then hands the window thread an immutable
outcome.  The slots adopt that value and emit signals; they never read the
journal themselves.
"""

from __future__ import annotations

import math
import tempfile
import threading
import time
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import Any, Callable

from PySide6.QtCore import (
    QObject,
    QRunnable,
    QThreadPool,
    QTimer,
    Signal,
)

from stratum_desktop.active import labelled_system_ids
from stratum_desktop.arrival import ArrivalSummary, build_arrival_summary
from stratum_desktop.bias import build_propensity_report
from stratum_desktop.bubble import (
    MIN_TARGET_DISTANCE_FROM_SOL,
    bubble_warning,
)
from stratum_desktop.colonization import (
    Branch,
    ColonizationCancelled,
    ColonizationQuery,
    ColonizationResult,
    collect_colony_systems,
)
from stratum_desktop.connectivity import (
    FRONTIER_KEY,
    SPANSH_DOWNLOADS,
    FrontierMonitor,
    ServiceStatus,
    all_online,
    check_database,
    check_services,
    default_statuses,
)
from stratum_desktop.eddn import EddnClient
from stratum_desktop.feedback import (
    FeedbackError,
    FeedbackHistory,
    FeedbackStore,
)
from stratum_desktop.galaxy import (
    ApiGalaxy,
    BodySearchPage,
    DiskCache,
    Galaxy,
    GalaxyError,
    RouteWaypoint,
    Station,
    StationSearchPage,
    SystemRef,
    SystemSearchPage,
    open_galaxy,
)
from stratum_desktop.journal import (
    JournalReadResult,
    JournalReader,
    JournalSnapshot,
    default_journal_directory,
    probe_directory,
    read_journal_history,
)
from stratum_desktop.labeling import (
    BodyLabel,
    LabelReport,
    Surprise,
    apply_labels,
    label_history,
)
from stratum_desktop.learning import (
    ObservationStore,
    SeedEnvelopeSummary,
    SystemObservation,
    corpus_training_rows,
    load_genus_corpus,
    load_seed,
    merge_observations,
    seed_envelope_summary,
    seed_training_rows,
)
from stratum_desktop.mining import MiningReport, find_rings_near, find_surface_near
from stratum_desktop.model import (
    EnsembleScorer,
    LogisticScorer,
    PriorScorer,
    Scorer,
    report,
)
from stratum_desktop.modes import RouteOptions
from stratum_desktop.neutron import (
    NeutronRoute,
    NeutronRouteError,
    profile_for_range,
    route_from_payload,
)
from stratum_desktop.planner import (
    BodyScore,
    PlanCancelled,
    PlanetPick,
    PlannerError,
    RING_JUMPS,
    RoutePlan,
    SystemCandidates,
    collect_candidates,
    has_exact_biology,
    plan_from_waypoints,
    plan_route,
    plan_system_tour,
    score_scanned_bodies,
    top_planets,
)
from stratum_desktop.frontier_safety import SafetyClient
from stratum_desktop.fuel_plan import analyze as analyze_fuel
from stratum_desktop.narrator import narrator_for
from stratum_desktop.overlay_model import overlay_view
from stratum_desktop.publication import (
    DatasetReport,
    PublicationOutcome,
    build_feedback_dataset,
    evaluate_publication,
)
from stratum_desktop.reviews import ReviewEntry, ReviewError, ReviewState, ReviewStore
from stratum_desktop.rules import RulePack, RulePackError, load_rule_pack
from stratum_desktop.settings import Settings, SettingsStore, default_data_directory
from stratum_desktop.ships import ShipProfile, ShipStore
from stratum_desktop.snapshots import snapshot_plans
from stratum_desktop.state import AppPaths, ModelStore
from stratum_desktop.stats import (
    Confirmation,
    StatsSnapshot,
    StatsStore,
    observation_key,
)
from stratum_desktop.traffic import TrafficClient
from stratum_desktop.terraform import (
    TerraformCancelled,
    TerraformQuery,
    TerraformResult,
    collect_terraform_hits,
)

@dataclass
class ShipChoice:
    """A hull offered by the ship card, with the range the journal gave it."""

    key: str
    profile: ShipProfile
    jump_range: float
    fuel: float | None = None
    fuel_capacity: float | None = None
    source: str = ""
    #: The commander is out of the pilot's seat, so ``fuel`` is not the ship's.
    on_foot: bool = False
    vehicle: str = ""


@dataclass
class RouteOutcome:
    """Everything the route page needs after a successful calculation."""

    plan: RoutePlan
    results: list[SystemCandidates]
    picks: list[PlanetPick]
    note: str = ""


@dataclass
class NeutronOutcome:
    """The plotted neutron route for the neutron page.

    ``fuel`` is the separate judgement about whether the route is flyable: the
    plotter's answer and the fuel verdict are different questions, and the page
    shows both.
    """

    route: NeutronRoute
    fuel: object = None


@dataclass
class TerraformOutcome:
    """A completed terraform search."""

    result: TerraformResult


@dataclass
class MiningOutcome:
    """A completed mining search: rings, surface deposits, or both."""

    report: MiningReport
    mode: str = "rings"
    centre: str = ""



@dataclass
class ColonizationOutcome:
    """A completed colonisation search, with the branch and anchor stations."""

    result: ColonizationResult
    branch: Branch
    stations: tuple[Station, ...] = ()
    station_total: int | None = None
    station_note: str = ""


@dataclass
class JournalUpdate:
    """The window-thread view of one journal poll."""

    result: JournalReadResult
    confirmations: dict[int, tuple[int, tuple[str, ...]]]
    status: str
    ship: ShipChoice | None = None
    jump_range: float | None = None


@dataclass
class TrainingState:
    """The training/report snapshot shared by the training and stats pages."""

    report: str
    dataset: DatasetReport
    bias: str
    label_report: LabelReport
    bias_summary: str = ""
    ips_status: str = ""
    pending: PublicationOutcome | None = None
    pending_dataset: DatasetReport | None = None
    pending_lines: tuple[str, ...] = ()
    learning_summary: str = ""
    learning_detail: str = ""
    learning_ready: bool = False
    scorer_kind: str = "prior"
    #: The learned share of the prior when the active scorer is a blend, and a
    #: one-line summary of the three Brier scores.  Both are ``None``/empty for
    #: a plain model or the bare prior.
    prior_weight: float | None = None
    blend_note: str = ""
    training_mode: bool = False
    ips_weighting: bool = False
    surprises: tuple[Surprise, ...] = ()
    resolutions: tuple[str, ...] = ()


@dataclass(frozen=True)
class JournalOutcome:
    """The immutable result of one journal poll, computed off the window thread.

    The worker has already read the journal, merged the confirmations into the
    statistics, replaced the observations and ingested the feedback by the time
    this arrives.  The slot adopts these values and emits signals; it must not
    read or write the journal stores itself.  ``None`` on a field means "the
    worker did not touch that state, keep what the window already has".
    """

    result: JournalReadResult
    snapshot: JournalSnapshot | None
    status: str
    confirmations: dict[int, tuple[int, tuple[str, ...]]] = field(
        default_factory=dict
    )
    jump_range: float | None = None
    arrival: ArrivalSummary | None = None
    stats: StatsSnapshot | None = None
    training: TrainingState | None = None
    feedback_history: FeedbackHistory | None = None
    label_report: LabelReport | None = None
    feedback_error: str | None = None
    error: str = ""
    notifications: tuple[str, ...] = ()
    status_messages: tuple[str, ...] = ()


def _scorer_kind(scorer: object) -> str:
    """Which scorer is live, for the badge on the training page.

    ``ensemble`` is its own kind, not ``learned``: the card has to say that a
    hand-written guess still has a share, or the percentage reads as a purely
    measured number.
    """
    if isinstance(scorer, EnsembleScorer):
        return "ensemble"
    if isinstance(scorer, LogisticScorer):
        return "learned"
    return "prior"


def _prior_weight(scorer: object) -> float | None:
    """The prior's share of the blend, or ``None`` when there is no blend."""
    if isinstance(scorer, EnsembleScorer):
        return float(scorer.prior_weight)
    return None


def _blend_note(scorer: object) -> str:
    """One line comparing the blend with each of its parts.

    Empty for anything that is not a blend: a plain model has nothing to
    compare, and inventing a line would suggest it was measured as a mixture.
    """
    if not isinstance(scorer, EnsembleScorer):
        return ""
    report_values = scorer.blend_report or {}
    parts: list[str] = []
    for key, label in (
        ("brier_model", "модель"),
        ("brier_prior", "приор"),
        ("brier_ensemble", "смесь"),
    ):
        value = report_values.get(key)
        if isinstance(value, (int, float)):
            parts.append(f"{label} {value:.4f}")
    return "Brier: " + ", ".join(parts) if parts else ""


def _objective(settings: Settings) -> str:
    """The plotter objective the commander chose, defaulting to the fast one.

    An unrecognised value falls back rather than raising: a settings file from
    a newer build must not stop a route from being plotted.
    """
    value = str(getattr(settings, "neutron_objective", "") or "").strip()
    return value if value in ("min_jumps", "economical") else "min_jumps"


def _efficiency(settings: Settings) -> int | None:
    """The fuel-efficiency percentage, and only when it would be read.

    ``RouteOptions`` refuses an efficiency for ``min_jumps``, so passing one
    there would raise at the worst moment -- when the commander presses Plot.
    """
    if _objective(settings) != "economical":
        return None
    raw = getattr(settings, "neutron_efficiency", None)
    if isinstance(raw, bool) or not isinstance(raw, int):
        return 50
    return max(0, min(100, raw))


def _jump_range(snapshot: JournalSnapshot | None) -> float | None:
    """The usable maximum jump range a journal snapshot carries."""
    if snapshot is None or snapshot.max_jump_range is None:
        return None
    value = snapshot.max_jump_range
    return value if value > 0 else None


def _cancelled(event: object) -> bool:
    """Whether a cooperative cancel token has been set.

    Accepts ``threading.Event`` and anything with ``is_set``, so a caller can
    pass a stub in a test; a ``None`` token means "never cancelled".
    """
    if event is None:
        return False
    checker = getattr(event, "is_set", None)
    return bool(checker()) if callable(checker) else False


class _SafetyResolver:
    """Answers "is this body's first footfall proven free?" during planning.

    The planner calls this while a body is still a candidate, which is the
    whole point: the strict filter runs after it and would otherwise drop
    bodies the resolver had evidence for.  Earlier the check ran after the
    plan, on the survivors, so a fresh route -- where the journal knows nothing
    -- came back empty.

    EDSM is asked once per **system**, not per body, and the client caches by
    system so a ring that revisits ground costs nothing.  A host that answers
    with an outage leaves the body unproven rather than taken: silence is not
    evidence, and this callback is only ever asked to prove freedom.
    """

    def __init__(
        self,
        *,
        settings: Settings,
        cancel: object,
        cache_directory: Path | None = None,
        progress: object = None,
    ) -> None:
        self._settings = settings
        self._cancel = cancel
        self._cache_directory = cache_directory
        self._progress = progress
        self._names: dict[int, str] = {}
        self._asked: set[str] = set()
        self._proven: set[tuple[int, str]] = set()
        self._client: SafetyClient | None = None
        self.notes: list[str] = []
        self._unread = 0
        self._checked = 0
        self._failed = ""

    def _ensure(self) -> SafetyClient | None:
        if self._client is not None:
            return self._client
        try:
            cache = DiskCache(
                self._cache_directory
                or Path(tempfile.gettempdir()) / "stratum-cache",
                # ``discovery.date`` is the date a body was first reported and
                # never changes, so a long TTL is right here; a live catalogue
                # would need days, not months.
                ttl=90 * 24 * 3600,
            )
            self._client = SafetyClient(
                use_spansh=bool(
                    getattr(self._settings, "use_spansh_safety", True)
                ),
                cache=cache,
            ).__enter__()
        except Exception as exc:  # noqa: BLE001 - never block a route
            self._failed = type(exc).__name__
            return None
        return self._client

    def proven_free(
        self, system_id: int, system_name: str, body_name: str
    ) -> bool:
        """The callback the planner passes down.

        Returns ``True`` only for a body whose scan predates Odyssey and has
        nothing after it.  Everything else -- an outage, an unknown body, a
        late scan -- is ``False``, which the planner reads as "not proven".
        """
        if (system_id, body_name.casefold()) in self._proven:
            return True
        if _cancelled(self._cancel):
            return False
        name = str(system_name or "").strip() or self._names.get(int(system_id))
        if not name:
            return False
        client = self._ensure()
        if client is None:
            return False
        key = name.casefold()
        if key not in self._asked:
            self._asked.add(key)
            self._checked += 1
            if callable(self._progress):
                self._progress(f"Даты открытия: {name}")
        try:
            # One request per system: its answer covers every body of it, and
            # the client caches it, so the other candidates cost nothing.
            report = client.system(name)
        except Exception as exc:  # noqa: BLE001 - never block a route
            self._failed = type(exc).__name__
            return False
        if report.error:
            self._unread += 1
            return False
        for safe in report.safe_bodies:
            self._proven.add((int(system_id), safe.body_name.casefold()))
        return (int(system_id), body_name.casefold()) in self._proven

    def note_system(self, system_id: int, name: str) -> None:
        """Record a system's name so the resolver can ask EDSM about it."""
        if system_id and name:
            self._names[int(system_id)] = str(name)

    def close(self) -> None:
        if self._client is not None:
            self._client.close()
            self._client = None
        if self._failed:
            self.notes.append(
                f"Проверка дат открытия: {self._failed}"
            )
        elif self._checked and self._unread >= self._checked:
            self.notes.append(
                "Проверка дат открытия: сервис не ответил ни по одной системе — "
                "шаг остаётся неизвестным"
            )
        elif self._unread:
            self.notes.append(
                f"Проверка дат открытия: нет ответа по {self._unread} "
                f"из {self._checked} систем"
            )
        elif self._proven:
            self.notes.append(
                f"Даты открытия: проверено {self._checked} систем, "
                f"шаг вероятно свободен у {len(self._proven)} тел(а…)"
            )


class _TaskSignals(QObject):
    finished = Signal(object)
    failed = Signal(str)
    cancelled = Signal()


class _Task(QRunnable):
    """Run ``fn`` on the pool and deliver its value to the window thread.

    The runtime owns the runnable: ``autoDelete`` is off, so QThreadPool never
    deletes the C++ object behind a Python wrapper the window still references.
    :meth:`StratumRuntime._launch` keeps the wrapper in ``_tasks`` until one of
    the three result signals has been delivered on the window thread, then
    :meth:`StratumRuntime._release_task` drops it.  Without that hand-off a
    queued value could be delivered after its signal object was gone.
    """

    def __init__(
        self,
        fn: Callable[[], Any],
        *,
        cancelled_types: tuple[type[BaseException], ...] = (PlanCancelled,),
    ) -> None:
        super().__init__()
        self._fn = fn
        self._cancelled_types = cancelled_types
        self.signals = _TaskSignals()
        self.setAutoDelete(False)

    def run(self) -> None:  # noqa: D401 - QRunnable override
        try:
            value = self._fn()
        except self._cancelled_types:
            self.signals.cancelled.emit()
        except Exception as exc:  # noqa: BLE001 - reported to the window
            self.signals.failed.emit(str(exc) or type(exc).__name__)
        else:
            self.signals.finished.emit(value)


class StratumRuntime(QObject):
    """Live data and jobs shared by every Qt page."""

    #: Upper bound on the pool drain in :meth:`stop`; a stuck network call must
    #: not keep the window close waiting.
    SHUTDOWN_WAIT_MS = 2000
    #: How long a route worker waits for the "continue for another minute?"
    #: answer before it keeps the systems it already found.  A closed window or
    #: an absent user must not leave the worker spinning forever.
    QUESTION_TIMEOUT_SECONDS = 120.0

    journal_ready = Signal(object)          # JournalUpdate
    journal_status = Signal(str)
    stream_state = Signal(bool, bool)       # online, reading
    ship_state = Signal(object)             # ShipChoice
    confirmations_ready = Signal(object)    # dict[int, (count, names)]
    arrival_ready = Signal(object)          # ArrivalSummary | None
    route_ready = Signal(object)            # RouteOutcome
    route_failed = Signal(str)
    route_cancelled = Signal()
    route_progress = Signal(object, str)    # float | None, text
    neutron_ready = Signal(object)          # NeutronOutcome
    neutron_failed = Signal(str)
    neutron_cancelled = Signal()
    neutron_progress = Signal(object, str)  # float | None, text
    terraform_ready = Signal(object)        # TerraformOutcome
    terraform_failed = Signal(str)
    terraform_cancelled = Signal()
    terraform_progress = Signal(object, str)
    mining_ready = Signal(object)           # MiningOutcome
    mining_failed = Signal(str)
    mining_cancelled = Signal()
    mining_progress = Signal(object, str)
    colonization_ready = Signal(object)     # ColonizationOutcome
    colonization_failed = Signal(str)
    colonization_cancelled = Signal()
    colonization_progress = Signal(object, str)
    busy_changed = Signal(bool)
    notified = Signal(str)
    stats_ready = Signal(object)
    training_ready = Signal(object)         # TrainingState
    results_rescored = Signal(object)       # RouteOutcome after a refit
    question_requested = Signal(str)
    settings_changed = Signal(object)
    services_ready = Signal(object)         # tuple[ServiceStatus, ...]
    services_checking = Signal(bool)

    def __init__(
        self,
        parent: QObject | None = None,
        *,
        settings_store: SettingsStore | None = None,
        journal_reader: JournalReader | None = None,
        journal_interval_ms: int = 1750,
    ) -> None:
        super().__init__(parent)
        self.paths = AppPaths(default_data_directory()).ensure()
        self.settings_store = settings_store or SettingsStore(self.paths.directory)
        self.settings: Settings = self.settings_store.load()
        self.warnings: list[str] = list(self.settings_store.warnings)
        self.rule_pack: RulePack | None = None
        self.rule_pack_error = ""
        try:
            self.rule_pack = load_rule_pack()
        except RulePackError as exc:
            self.rule_pack_error = str(exc)
            self.warnings.append(f"Набор правил не загружен: {exc}")

        self.observations = ObservationStore(self.paths.observations)
        self.model_store = ModelStore(self.paths.model)
        self.scorer: Scorer = self.model_store.load()
        self.warnings.extend(self.model_store.warnings)
        self.stats_store = StatsStore(self.paths.stats)
        self.stats_store.load()
        self.warnings.extend(self.stats_store.warnings)
        self.ship_store = ShipStore(self.paths.ships)
        self.ship_store.load()
        self.warnings.extend(self.ship_store.warnings)
        self.seed = load_seed()
        self.seed_summary: SeedEnvelopeSummary = seed_envelope_summary(self.seed)
        #: Genus-level labels mined from Spansh DSS results (ADR-0003).  They
        #: give the fit a negative class before the first live tour.
        self.corpus = load_genus_corpus()

        self.feedback_store: FeedbackStore | None = None
        self.feedback_error = ""
        try:
            self.feedback_store = FeedbackStore(self.paths.feedback)
        except FeedbackError as exc:
            self.warnings.append(f"feedback.jsonl отключён: {exc}")
        self.review_store: ReviewStore | None = None
        self.reviews = ReviewState()
        try:
            self.review_store = ReviewStore(self.paths.reviews)
            self.reviews = self.review_store.load()
            self.warnings.extend(
                f"surprise-reviews.jsonl: {warning}"
                for warning in self.reviews.warnings
            )
        except ReviewError as exc:
            self.warnings.append(f"surprise-reviews.jsonl отключён: {exc}")

        self.feedback_history = FeedbackHistory()
        self.label_report = LabelReport()
        self._load_feedback()

        self.journal_reader = journal_reader or JournalReader()
        self.journal_snapshot: JournalSnapshot | None = None
        self.journal_error = ""
        self.arrival_summary: ArrivalSummary | None = None
        self._arrival_dismissed = ""
        #: Speaks the FSS advice (ADR-0004).  Built even when narration is off,
        #: so toggling the setting needs no restart; ``enabled`` gates it.
        self.narrator = narrator_for(self.settings)
        self._narration_warned = False
        self._journal_reading = False
        self._journal_force_pending = False
        self.manual_ship: str | None = None
        self.results: list[SystemCandidates] = []
        self.plan: RoutePlan | None = None
        self.picks: list[PlanetPick] = []
        self.neutron_route: NeutronRoute | None = None
        self.terraform_result: TerraformResult | None = None
        self.colonization_result: ColonizationResult | None = None
        self.colonization_branch: Branch | None = None
        self.colonization_stations: tuple[Station, ...] = ()
        self.colonization_station_total: int | None = None
        self.colonization_station_note = ""
        self.confirmations: dict[int, tuple[int, tuple[str, ...]]] = {}
        self._pending_publication: PublicationOutcome | None = None
        self._pending_dataset: DatasetReport | None = None
        self._last_fit_reason = ""

        self._busy = False
        self._cancel = threading.Event()
        self._question_event: threading.Event | None = None
        self._question_answer = False
        #: Name of the job that owns the busy flag, for additive per-job cancel.
        self._active_job: str | None = None
        #: Set by :meth:`stop`; workers check it before waiting on a new question.
        self._shutting_down = False
        self._pool = QThreadPool(self)
        self._pool.setMaxThreadCount(4)
        #: Owned runnables awaiting delivery.  ``autoDelete`` is off, so this
        #: set is what keeps a queued result's signal object alive; an entry is
        #: dropped by ``_release_task`` once the window thread has consumed the
        #: result, so the set only ever holds jobs in flight.
        self._tasks: set[_Task] = set()

        self.service_statuses: tuple[ServiceStatus, ...] = default_statuses(
            database_path=self._database_for_check()
        )
        self.service_checking = False
        self._frontier_monitor = FrontierMonitor()
        self._service_timer = QTimer(self)
        self._service_timer.setSingleShot(True)
        self._service_timer.timeout.connect(self._periodic_service_check)

        self._timer = QTimer(self)
        self._timer.setInterval(max(250, journal_interval_ms))
        self._timer.timeout.connect(self.refresh_journal)

    # ------------------------------------------------------------ lifecycle

    def start(self) -> None:
        self._shutting_down = False
        self.refresh_journal(force=True)
        self._timer.start()

    def stop(self) -> None:
        """Stop the timers and drain the pool without blocking forever.

        The window calls this from ``closeEvent``.  Workers get the cancel flag
        and a waiting question is answered, then queued runnables are dropped
        and the running ones get ``SHUTDOWN_WAIT_MS`` to return.  Whatever is
        still stuck after the bound is left to the application exit instead of
        freezing the window; it can no longer post a result into the UI.
        """
        self._shutting_down = True
        self._timer.stop()
        self._service_timer.stop()
        self.cancel()
        #: ``cancel`` only flags a busy job, but the journal poll and any task
        #: launched directly must also stop touching the profile.
        self._cancel.set()
        self._answer_question(False)
        #: The runnables are ours (``autoDelete`` is off), so ``clear`` only
        #: removes the queued ones from the pool; their wrappers are dropped
        #: here and the running ones get the bounded wait.
        self._pool.clear()
        self._pool.waitForDone(self.SHUTDOWN_WAIT_MS)
        self._tasks.clear()

    @property
    def busy(self) -> bool:
        return self._busy

    def _launch(self, task: _Task) -> None:
        if self._shutting_down:
            #: The window is going away; a fresh result has nowhere to go.
            return
        self._tasks.add(task)
        #: Exactly one of these fires per task, and it fires on the window
        #: thread from the pool's queued signal.  Keeping the wrapper in
        #: ``_tasks`` until then is the whole ownership contract.
        task.signals.finished.connect(
            lambda _value, item=task: self._release_task(item)
        )
        task.signals.failed.connect(
            lambda _message, item=task: self._release_task(item)
        )
        task.signals.cancelled.connect(
            lambda item=task: self._release_task(item)
        )
        self._pool.start(task)

    def _release_task(self, task: _Task) -> None:
        """Give up the runtime's reference after the result was delivered."""
        self._tasks.discard(task)

    def _set_busy(self, busy: bool) -> None:
        if not busy:
            self._active_job = None
        if self._busy == busy:
            return
        self._busy = busy
        self.busy_changed.emit(busy)

    def cancel(self, job: str | None = None) -> None:
        """Ask the running job to stop.

        ``job`` is additive: the pages call ``cancel()`` with no argument and
        stop whatever is running.  A named call (``cancel("route")``) is
        ignored while another job owns the pool, so a late click on one page
        cannot abort a search started from another one.
        """
        if job is not None and job != self._active_job:
            return
        if self._busy:
            self._cancel.set()
            self.notified.emit("Останавливаюсь...")

    # -------------------------------------------------------------- settings

    def reload_settings(self) -> Settings:
        self.settings = self.settings_store.load()
        self.settings_changed.emit(self.settings)
        return self.settings

    def save_settings(self, settings: Settings) -> bool:
        try:
            self.settings_store.save(settings)
        except OSError as exc:
            self.notified.emit(f"Настройки не сохранены: {exc}")
            return False
        self.settings = settings
        self.settings_changed.emit(settings)
        self.refresh_journal(force=True)
        self._refresh_database_status()
        self.services_ready.emit(self.service_statuses)
        if self._service_source() == "api":
            if not self.service_checking:
                self.refresh_services()
        else:
            self._service_timer.stop()
        return True

    # -------------------------------------------------------------- services

    def _service_source(self) -> str:
        return (
            self.settings.source
            if self.settings.source in {"api", "database"}
            else "api"
        )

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

    def service_online(self) -> bool:
        return all_online(
            self.service_statuses, source=self._service_source()
        )

    def service_source(self) -> str:
        """``api`` or ``database``: the mode the status window should show."""
        return self._service_source()

    def _refresh_database_status(self) -> None:
        """Replace only the local-base row, keeping the network results."""
        others = tuple(
            item
            for item in self.service_statuses
            if item.key != "local_database"
        )
        self.service_statuses = others + (
            check_database(self._database_for_check()),
        )

    def refresh_services(self) -> None:
        """Check every endpoint off the UI thread, like the Tk worker."""
        if self.service_checking:
            return
        self.service_checking = True
        self.services_checking.emit(True)
        api_url = self.settings.base_url or "https://spansh.co.uk/api"
        database_path = self._database_for_check()
        before = self.service_statuses

        def work() -> tuple[ServiceStatus, ...]:
            return check_services(
                api_url=api_url,
                downloads_url=SPANSH_DOWNLOADS,
                database_path=database_path,
                timeout=6.0,
            )

        task = _Task(work)
        task.signals.finished.connect(self._apply_service_statuses)
        task.signals.failed.connect(
            lambda message: self._apply_service_failure(before, message)
        )
        self._launch(task)

    def _apply_service_failure(
        self,
        before: tuple[ServiceStatus, ...],
        message: str,
    ) -> None:
        statuses = tuple(
            ServiceStatus(
                item.key,
                item.title,
                item.url,
                True,
                False,
                message,
                item.ok_text,
                item.bad_text,
            )
            for item in before
        )
        self._apply_service_statuses(statuses)

    def _apply_service_statuses(self, statuses: object) -> None:
        self.service_statuses = tuple(statuses)  # type: ignore[arg-type]
        self.service_checking = False
        self.services_ready.emit(self.service_statuses)
        self.services_checking.emit(False)
        self._observe_frontier(self.service_statuses)

    def _observe_frontier(
        self, statuses: tuple[ServiceStatus, ...]
    ) -> None:
        """Update the outage clock and schedule the next Frontier check."""
        if self._service_source() != "api":
            self._service_timer.stop()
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
            self.notified.emit(
                "Серверы Frontier недоступны дольше двух минут: возможно, "
                "плановое обслуживание."
            )

    def _schedule_service_check(self) -> None:
        self._service_timer.stop()
        if self._service_source() != "api":
            return
        delay = self._frontier_monitor.next_check_seconds(
            now=time.monotonic()
        )
        self._service_timer.start(max(1, int(delay * 1000)))

    def _periodic_service_check(self) -> None:
        if self._service_source() != "api":
            return
        self.refresh_services()

    # --------------------------------------------------------------- journal

    def journal_directory(self) -> Path | None:
        typed = self.settings.journal_directory.strip()
        if typed:
            directory = Path(typed).expanduser()
            if directory.is_dir():
                return directory
        default = default_journal_directory()
        return default if default is not None else None

    def refresh_journal(self, *, force: bool = False) -> None:
        if self._journal_reading:
            if force:
                self._journal_force_pending = True
            return
        self._journal_reading = True
        self.stream_state.emit(self.journal_snapshot is not None, True)
        directory = self.journal_directory()
        #: Capture the two pieces of window-thread state the parse needs; the
        #: worker does the reading, merging and persistence off the GUI thread.
        previous_snapshot = self.journal_snapshot
        results = self.results

        def work() -> JournalOutcome:
            return self._poll_journal(
                directory,
                force=force,
                previous_snapshot=previous_snapshot,
                results=results,
            )

        task = _Task(work)
        task.signals.finished.connect(self._apply_journal_outcome)
        task.signals.failed.connect(self._journal_task_failed)
        self._launch(task)

    def _journal_task_failed(self, message: str) -> None:
        self._journal_reading = False
        self.stream_state.emit(self.journal_snapshot is not None, False)
        self.journal_status.emit(f"Журнал не прочитан: {message}")

    def _poll_journal(
        self,
        directory: Path | None,
        *,
        force: bool,
        previous_snapshot: JournalSnapshot | None,
        results: list[SystemCandidates],
    ) -> JournalOutcome:
        """Read the journal and do every expensive step on the worker thread.

        The result is immutable: by the time the window receives it the stats,
        the observation file and the feedback file are already written and the
        training snapshot is built.  Error texts match the old GUI-thread path
        so the user sees the same messages.
        """
        notifications: list[str] = []
        status_messages: list[str] = []
        try:
            result = self.journal_reader.read(directory, force=force)
        except Exception as exc:  # noqa: BLE001 - a poll must never crash
            result = JournalReadResult(
                snapshot=self.journal_reader.snapshot,
                error=f"Журнал не прочитан: {type(exc).__name__}: {exc}",
            )
        snapshot = result.snapshot
        previous_range = _jump_range(previous_snapshot)
        changed = snapshot != previous_snapshot
        error = result.error
        status = ""
        confirmations: dict[int, tuple[int, tuple[str, ...]]] = {}
        jump_range: float | None = None
        stats_dirty = False
        training: TrainingState | None = None
        feedback_history: FeedbackHistory | None = None
        label_report: LabelReport | None = None
        feedback_error: str | None = None

        if snapshot is None:
            status = (
                result.error or "Журнал: не найден — отметки вводятся вручную"
            )
            error = status
        else:
            current_range = _jump_range(snapshot)
            if current_range is not None and (
                force
                or previous_range is None
                or abs(current_range - previous_range) > 1e-9
            ):
                jump_range = current_range
            if result.error:
                status = result.error
                error = result.error
            else:
                self._remember_journal_ship(snapshot.ship)
                if changed or result.changed or result.reloaded or force:
                    confirmations, stats_dirty = self._persist_journal(
                        snapshot, results, notifications, status_messages
                    )
                if result.changed or result.reloaded or force:
                    ingested = self._ingest_feedback_persist(snapshot)
                    if ingested is not None:
                        feedback_history, label_report, dataset, feedback_error = (
                            ingested
                        )
                        if dataset is not None:
                            training = self._build_training_state(
                                dataset, label_report, feedback_history
                            )
                status = self._journal_status(snapshot)

        stats: StatsSnapshot | None = None
        if stats_dirty:
            try:
                stats = self.stats_store.snapshot(self.observations.load())
            except (OSError, ValueError) as exc:
                notifications.append(f"Статистика не прочитана: {exc}")

        return JournalOutcome(
            result=result,
            snapshot=snapshot,
            status=status,
            confirmations=confirmations,
            jump_range=jump_range,
            arrival=self._arrival_for(
                snapshot, feedback_history, label_report
            ),
            stats=stats,
            training=training,
            feedback_history=feedback_history,
            label_report=label_report,
            feedback_error=feedback_error,
            error=error,
            notifications=tuple(notifications),
            status_messages=tuple(status_messages),
        )

    def _apply_journal_outcome(self, outcome: JournalOutcome) -> None:
        """Adopt one journal poll on the window thread.

        The parse, the store writes and the training snapshot already happened
        in :meth:`_poll_journal`; here the state is adopted and the signals go
        out.  A cancelled poll still lands the snapshot it read, as before.
        """
        self._journal_reading = False
        snapshot = outcome.snapshot
        self.journal_error = outcome.error
        self.journal_snapshot = snapshot
        if outcome.feedback_history is not None:
            self.feedback_history = outcome.feedback_history
        if outcome.label_report is not None:
            self.label_report = outcome.label_report
        if outcome.feedback_error is not None:
            self.feedback_error = outcome.feedback_error

        update = JournalUpdate(
            result=outcome.result,
            confirmations=outcome.confirmations,
            status=outcome.status,
            jump_range=outcome.jump_range,
        )
        if outcome.confirmations:
            self.confirmations = dict(outcome.confirmations)

        for message in outcome.notifications:
            self.notified.emit(message)
        for message in outcome.status_messages:
            self.journal_status.emit(message)
        if outcome.stats is not None:
            self.stats_ready.emit(outcome.stats)
        if outcome.training is not None:
            self.training_ready.emit(outcome.training)

        self.arrival_summary = outcome.arrival
        update.ship = self.current_ship()
        self.arrival_ready.emit(outcome.arrival)
        self._narrate_journal(snapshot)
        self.journal_ready.emit(update)
        self.journal_status.emit(update.status)
        self.stream_state.emit(
            snapshot is not None and not outcome.result.error, False
        )
        self.ship_state.emit(update.ship)
        self.confirmations_ready.emit(update.confirmations)

        if self._journal_force_pending:
            self._journal_force_pending = False
            self.refresh_journal(force=True)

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

    def _persist_journal(
        self,
        snapshot: JournalSnapshot,
        results: list[SystemCandidates],
        notifications: list[str],
        status_messages: list[str],
    ) -> tuple[dict[int, tuple[int, tuple[str, ...]]], bool]:
        """Merge one journal snapshot into statistics and observations.

        Runs on the journal worker: the confirmation counter, ``stats.json``
        and ``observations.jsonl`` are all written before the outcome reaches
        the window.  The returned flag says whether a fresh statistics snapshot
        should be published.
        """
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
            key: (len(markers), tuple(names.get(key, {}).values()))
            for key, markers in bodies.items()
        }
        if new_confirmations:
            try:
                self.stats_store.save()
            except OSError as exc:
                notifications.append(f"Статистика не сохранена: {exc}")
        observations_dirty = self._record_journal_observations(
            snapshot, results, status_messages
        )
        return route_confirmations, bool(new_confirmations) or observations_dirty

    def _record_journal_observations(
        self,
        snapshot: JournalSnapshot,
        results: list[SystemCandidates],
        status_messages: list[str],
    ) -> bool:
        """Merge confirmed finds into ``observations.jsonl``; ``True`` if changed."""
        groups: dict[str, dict[str, Any]] = {}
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
                {
                    "system_id64": scan.system_id64,
                    "system_name": scan.system_name,
                    "markers": set(),
                    "names": {},
                    "observed_at": "",
                },
            )
            marker = (
                scan.body_name.casefold()
                if scan.body_name
                else f"#{scan.body_id}"
            )
            group["markers"].add(marker)
            if scan.body_name:
                group["names"][scan.body_name.casefold()] = scan.body_name
            if scan.timestamp > group["observed_at"]:
                group["observed_at"] = scan.timestamp
        if not groups:
            return False
        try:
            observations = self.observations.load()
        except OSError as exc:
            status_messages.append(
                f"Журнал: находки не прочитаны из обучения ({exc})"
            )
            return False
        from stratum_desktop.learning import SystemObservation

        existing = {observation_key(item): item for item in observations}
        added: list[SystemObservation] = []
        for group in groups.values():
            matched = self._matching_result(
                group["system_id64"], group["system_name"], results
            )
            confirmed = tuple(group["names"].values())
            observation = SystemObservation(
                system_id64=(
                    group["system_id64"]
                    or (matched.system.id64 if matched else 0)
                ),
                system_name=(
                    group["system_name"]
                    or (matched.system.name if matched else "")
                ),
                found=len(group["markers"]),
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
                observed_at=group["observed_at"],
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
            return False
        try:
            self.observations.replace(
                merge_observations(observations, added)
            )
        except OSError as exc:
            status_messages.append(f"Наблюдения не сохранены: {exc}")
            return False
        return True

    def _matching_result(
        self,
        system_id64: int,
        system_name: str,
        results: list[SystemCandidates] | None = None,
    ) -> SystemCandidates | None:
        folded = system_name.strip().casefold()
        for system in self.results if results is None else results:
            if system_id64 and system.system.id64 == system_id64:
                return system
            if (
                not system_id64
                and folded
                and system.system.name.strip().casefold() == folded
            ):
                return system
        return None

    def _ingest_feedback_persist(
        self, snapshot: JournalSnapshot
    ) -> tuple[
        FeedbackHistory | None,
        LabelReport | None,
        DatasetReport | None,
        str,
    ] | None:
        """Ingest the journal's visits into ``feedback.jsonl`` on the worker.

        ``None`` means the ingest was not attempted.  A failed attempt returns
        the error text, which the window shows exactly as before; a successful
        one also reloads the training inputs so the caller can build the state.
        """
        if self.feedback_store is None or not snapshot.journal_file:
            return None
        try:
            history = self.feedback_store.ingest(snapshot.journal_file)
            labelled = apply_labels(history, label_history(history))
            self.feedback_store.save(labelled)
        except (OSError, FeedbackError) as exc:
            return None, None, None, str(exc)
        _rows, dataset, labels, loaded, feedback_error = self._learning_inputs()
        return loaded, labels, dataset, feedback_error

    # -------------------------------------------------------------- arrivals

    def label_for_pick(self, pick: PlanetPick) -> BodyLabel | None:
        """The stored journal label for a route planet, or ``None``."""
        report = self.label_report
        if report is None:
            return None
        return report.for_body(
            pick.system.id64,
            pick.body.name,
            system_name=pick.system.name,
        )

    def arrival_key(self, summary: ArrivalSummary) -> str:
        """The visit identity the arrival dismissal is remembered under."""
        return f"{summary.system_id64}:{summary.visit_id or summary.system_name}"

    def _arrival_for(
        self,
        snapshot: JournalSnapshot | None,
        history: FeedbackHistory | None,
        labels: LabelReport | None,
    ) -> ArrivalSummary | None:
        """The L-4 card value, built where the journal data already lives.

        The journal worker calls this with its freshly loaded feedback state;
        :meth:`refresh_arrival` calls it for the window-thread path.
        """
        if snapshot is None:
            return None
        summary = build_arrival_summary(
            snapshot,
            history if history is not None else self.feedback_history,
            labels if labels is not None else (self.label_report or LabelReport()),
        )
        if summary is None or self.arrival_key(summary) == self._arrival_dismissed:
            return None
        return summary

    def refresh_arrival(self) -> None:
        """Rebuild the L-4 arrival card from the latest journal poll."""
        self._publish_arrival(
            self._arrival_for(
                self.journal_snapshot, self.feedback_history, self.label_report
            )
        )

    def dismiss_arrival(self, summary: ArrivalSummary | None) -> None:
        """Hide the current arrival card until the next visit."""
        if summary is None:
            return
        self._arrival_dismissed = self.arrival_key(summary)
        self._publish_arrival(None)

    def _publish_arrival(self, summary: ArrivalSummary | None) -> None:
        self.arrival_summary = summary
        self._narrate(summary)
        self.arrival_ready.emit(summary)

    def _narrate(self, summary: ArrivalSummary | None) -> None:
        """Speak the advice for a fresh arrival, if narration is on.

        Runs only on the window thread and never blocks it: the player is asked
        for a background line, and a slow or missing audio device cannot hold
        up the card.  A failure is reported once per phrase inside the narrator
        so a broken bank does not flood the toast area.
        """
        if summary is None or not self.narrator.enabled:
            return
        for advice in summary.advice:
            if self._cancel.is_set():
                return
            self.narrator.announce(advice, blocking=False)
        self._report_missing_phrases()

    def _narrate_journal(self, snapshot: object) -> None:
        """Speak the DSS result and the sweep summary for a journal poll.

        Two separate lines with two separate guards: the DSS line fires once per
        body when its genera become known, and the sweep line once per system.
        The sweep count comes from the overlay model so the spoken number and
        the shown list can never disagree.
        """
        if not self.narrator.enabled or snapshot is None:
            return
        self.narrator.announce_dss(snapshot, blocking=False)
        view = overlay_view(
            snapshot,
            limit=int(getattr(self.settings, "overlay_max_rows", 8) or 8),
        )
        self.narrator.announce_sweep(
            snapshot, recommended=view.recommended, blocking=False
        )
        self._report_missing_phrases()

    def _report_missing_phrases(self) -> None:
        missing = self.narrator.missing
        if missing and not self._narration_warned:
            # Say it once: a silent narrator is indistinguishable from a broken
            # setting, and this is the only place that knows the file is gone.
            self._narration_warned = True
            self.notified.emit(
                "Озвучка: нет аудио для "
                + ", ".join(missing[:3])
                + ("…" if len(missing) > 3 else "")
            )

    # ----------------------------------------------------------------- ships

    def journal_jump_range(self) -> float | None:
        return _jump_range(self.journal_snapshot)

    def _remember_journal_ship(self, identifier: str) -> None:
        if not identifier:
            return
        result = self.ship_store.remember(identifier)
        if result is None:
            return
        _profile, _created = result

    def ship_choices(self) -> list[ShipChoice]:
        snapshot = self.journal_snapshot
        jump_range = self.journal_jump_range()
        if jump_range is None:
            jump_range = self.settings.jump_range
        fuel = snapshot.fuel if snapshot is not None else None
        capacity = snapshot.fuel_capacity if snapshot is not None else None
        # Only the hull the commander is actually in can be "on foot"; the other
        # entries in the dropdown are hypothetical hulls with no fuel reading.
        on_foot = bool(snapshot is not None and snapshot.on_foot)
        vehicle = snapshot.vehicle if snapshot is not None else ""
        choices: list[ShipChoice] = []
        seen: set[str] = set()
        for profile in self.ship_store.registry.ships:
            if profile.key in seen:
                continue
            seen.add(profile.key)
            choices.append(
                ShipChoice(
                    key=profile.key,
                    profile=profile,
                    jump_range=jump_range,
                    fuel=fuel,
                    fuel_capacity=capacity,
                    on_foot=on_foot,
                    vehicle=vehicle,
                )
            )
        return choices

    def current_ship(self) -> ShipChoice:
        snapshot = self.journal_snapshot
        pieces = self.ship_choices()
        wanted = self.manual_ship
        if wanted is None and snapshot is not None and snapshot.ship:
            # The store owns the roster: a hull discovered in the journal lives
            # in its registry, not in module state, so the dropdown has to ask
            # the store or the remembered ship would never appear again.
            wanted = self.ship_store.registry.key_for(snapshot.ship)
        if wanted:
            for choice in pieces:
                if choice.key == wanted:
                    choice.source = (
                        "Корабль выбран вручную"
                        if self.manual_ship
                        else "Из журнала Elite Dangerous"
                    )
                    return choice
        default = pieces[0] if pieces else ShipChoice(
            key="default",
            profile=self.ship_store.registry.profile_for(None),
            jump_range=self.settings.jump_range,
        )
        return default

    def pick_ship(self, key: str) -> None:
        self.manual_ship = key or None
        self.ship_state.emit(self.current_ship())

    # ---------------------------------------------------------------- stats

    def refresh_stats(self) -> None:
        try:
            observations = self.observations.load()
            snapshot = self.stats_store.snapshot(observations)
        except (OSError, ValueError) as exc:
            self.notified.emit(f"Статистика не прочитана: {exc}")
            return
        self.stats_ready.emit(snapshot)

    def save_stats(self) -> None:
        try:
            self.stats_store.save()
        except OSError as exc:
            self.notified.emit(f"Статистика не сохранена: {exc}")
            return
        self.refresh_stats()

    # ------------------------------------------------------------- learning

    def _load_feedback(self) -> None:
        if self.feedback_store is None:
            return
        try:
            history = self.feedback_store.load()
        except (OSError, FeedbackError, ValueError) as exc:
            self.feedback_error = str(exc)
            return
        self.feedback_history = history
        if history.warnings:
            self.feedback_error = "; ".join(history.warnings)
        self.label_report = label_history(history)

    def _learning_inputs(
        self,
    ) -> tuple[
        list[Any],
        DatasetReport,
        LabelReport,
        FeedbackHistory,
        str,
    ]:
        """Load the training rows and the feedback state they came from.

        Pure with respect to the runtime fields, so the journal worker can call
        it and hand the result back in :class:`JournalOutcome`; the window-thread
        wrapper :meth:`learning_dataset` adopts the state.
        """
        seed_rows = seed_training_rows(self.seed)
        corpus_rows = corpus_training_rows(self.corpus)
        history = FeedbackHistory()
        feedback_error = ""
        if self.feedback_store is not None:
            try:
                history = self.feedback_store.load()
                if history.warnings:
                    feedback_error = "; ".join(history.warnings)
            except (OSError, FeedbackError, ValueError) as exc:
                feedback_error = str(exc)
        labels = label_history(history)
        try:
            dataset = build_feedback_dataset(
                history,
                reviews=self.reviews,
                weighting=self.settings.ips_weighting,
            ).with_seed(seed_rows).with_corpus(corpus_rows)
        except (OSError, FeedbackError, ValueError) as exc:
            feedback_error = str(exc)
            dataset = DatasetReport().with_seed(seed_rows).with_corpus(corpus_rows)
        return list(dataset.rows), dataset, labels, history, feedback_error

    def learning_dataset(
        self,
    ) -> tuple[list[Any], DatasetReport, LabelReport]:
        """Rows from frozen plan features plus the seed positives.

        Reloads feedback.jsonl so a journal ingest or a prior report is visible
        immediately, and refreshes the label report the body card also uses.
        """
        rows, dataset, labels, history, feedback_error = self._learning_inputs()
        self.feedback_history = history
        self.label_report = labels
        self.feedback_error = feedback_error
        return rows, dataset, labels

    def _publication_lines(
        self, outcome: PublicationOutcome, dataset: DatasetReport
    ) -> list[str]:
        """The same short candidate summary for the dialog and the page."""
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

    def pending_lines(self) -> tuple[str, ...]:
        """The waiting candidate's summary, for an explicit confirmation."""
        outcome = self._pending_publication
        dataset = self._pending_dataset
        if outcome is None or dataset is None:
            return ()
        return tuple(self._publication_lines(outcome, dataset))

    def refresh_training(self) -> None:
        """Reload the training inputs on the window thread and publish the state."""
        self.training_ready.emit(self.training_state())

    def training_state(self) -> TrainingState:
        """Load the training inputs, adopt them and build the page snapshot."""
        _rows, dataset, labels, history, feedback_error = self._learning_inputs()
        self.feedback_history = history
        self.label_report = labels
        self.feedback_error = feedback_error
        return self._build_training_state(dataset, labels, history)

    def _build_training_state(
        self,
        dataset: DatasetReport,
        labels: LabelReport,
        feedback: FeedbackHistory,
    ) -> TrainingState:
        """Build the training/stats snapshot without touching runtime state.

        The journal worker calls this after ingesting feedback, with the state
        it just loaded; :meth:`training_state` calls it for the window path.
        """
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
                    f"ECE {holdout.ece}; "
                    f"строк {holdout.n_positives + holdout.n_negatives}, "
                    f"систем {holdout.groups}."
                )
        history = self.model_store.history()
        if history:
            extra.append(
                f"Опубликованных версий: {len(history)}; "
                f"последняя v{history[-1].version}."
            )
        if self.feedback_error:
            extra.append(f"Журнал меток: {self.feedback_error}")
        if self._last_fit_reason:
            extra.append(f"Последняя попытка: {self._last_fit_reason}")
        if self.observations.warnings:
            extra.append(
                "Замечания к наблюдениям: "
                + "; ".join(self.observations.warnings)
            )
        if self.warnings:
            extra.append(
                "Замечания к файлам профиля: " + "; ".join(self.warnings)
            )
        extra.extend(
            [
                "",
                "Правила разметки:",
                "  positive только после ScanOrganic Analyse по Stratum;",
                "  negative только после полного DSS, где список genus известен "
                "и в нём нет Stratum;",
                "  пропущенные тела остаются unknown/censored и не идут в "
                "обучение.",
            ]
        )

        try:
            bias = build_propensity_report(feedback)
        except (OSError, ValueError) as exc:
            bias_text = f"Отчёт о смещении не построен: {exc}"
            bias_summary = "Смещение выборки недоступно"
            ips_status = "IPS недоступен: отчёт о смещении не построен."
        else:
            if not bias.weights_ready:
                ips_status = f"IPS не применяется: {bias.weighting_blocker}."
            elif self.settings.ips_weighting:
                ips_status = (
                    "IPS-веса включены в обучение; holdout не взвешен."
                )
            else:
                ips_status = "Выборка готова, IPS-веса выключены."
            bias_text = bias.text()
            bias_summary = (
                f"Смещение выборки: размечено {bias.labelled} из "
                f"{bias.offered} предложенных тел; {ips_status}"
            )

        pending = self._pending_publication
        pending_dataset = self._pending_dataset
        pending_lines: tuple[str, ...] = ()
        if pending is not None and pending_dataset is not None:
            summary = (
                "Кандидат готов. Проверьте метрики и нажмите «Применить»."
            )
            pending_lines = tuple(
                self._publication_lines(pending, pending_dataset)
            )
            detail = " · ".join(pending_lines)
            ready = True
        elif self._last_fit_reason:
            summary = (
                "Кандидат не прошёл проверку; активная модель не изменена."
            )
            detail = self._last_fit_reason
            ready = False
        else:
            summary = "Кандидата на публикацию нет."
            detail = (
                "Нажмите «Проверить дообучение» на странице маршрута. "
                "Кандидат появится здесь и будет ждать «Применить»."
            )
            ready = False

        resolutions = tuple(
            self.reviews.resolution_for(
                surprise.kind, surprise.system_id64, surprise.body_name
            )
            for surprise in labels.surprises
        )
        state = TrainingState(
            report=report(self.scorer, extra="\n".join(extra)),
            dataset=dataset,
            bias=bias_text,
            label_report=labels,
            bias_summary=bias_summary,
            ips_status=ips_status,
            pending=pending,
            pending_dataset=pending_dataset,
            pending_lines=pending_lines,
            learning_summary=summary,
            learning_detail=detail,
            learning_ready=ready,
            scorer_kind=_scorer_kind(self.scorer),
            #: The blend's own numbers, so the card can show whether the prior
            #: earned its share instead of leaving it inside one long report.
            prior_weight=_prior_weight(self.scorer),
            blend_note=_blend_note(self.scorer),
            training_mode=self.settings.training_mode,
            ips_weighting=self.settings.ips_weighting,
            surprises=labels.surprises,
            resolutions=resolutions,
        )
        return state

    def learn(self, entries: list[tuple[SystemCandidates, int]]) -> bool:
        """Record the manual/journal counts and build a publication candidate.

        Manual counts are statistics, not labels: L-3 trains on journal
        evidence, so an empty table must not block a journal-only update.
        Nothing is published here; the candidate waits for ``apply_model``.
        """
        if self._busy:
            self.notified.emit("Дождитесь окончания текущей операции")
            return False
        if not self.results:
            self.notified.emit("Сначала постройте маршрут")
            return False
        kind = "learned" if isinstance(self.scorer, LogisticScorer) else "prior"
        reported: list[SystemObservation] = []
        for system, count in entries:
            confirmed = self.confirmations.get(
                system.system.id64, (0, ())
            )[1]
            reported.append(
                SystemObservation(
                    system_id64=system.system.id64,
                    system_name=system.system.name,
                    found=count,
                    bodies=[scored.body for scored in system.bodies],
                    probabilities=[
                        scored.probability for scored in system.bodies
                    ],
                    scorer_kind=kind,
                    confirmed_bodies=list(confirmed),
                )
            )

        try:
            existing = self.observations.load()
        except OSError as exc:
            self.notified.emit(f"Наблюдения не прочитаны: {exc}")
            return False
        merged = merge_observations(existing, reported)
        try:
            self.observations.replace(merged)
        except OSError as exc:
            self.notified.emit(f"Не удалось записать наблюдения: {exc}")
            return False
        try:
            self.stats_store.record_report(reported)
            self.stats_store.save()
        except OSError as exc:
            self.warnings.append(f"Статистика не сохранена: {exc}")

        rows, dataset, _labels = self.learning_dataset()
        outcome = evaluate_publication(
            rows,
            self.scorer,
            sample_weights=dataset.row_weights or None,
        )
        if outcome.ok and outcome.scorer is not None:
            self._pending_publication = outcome
            self._pending_dataset = dataset
            self._last_fit_reason = ""
            self.refresh_training()
            self.refresh_stats()
            self.notified.emit(
                "Кандидат готов. Активная модель не изменена — проверьте "
                "метрики и нажмите «Применить» на странице обучения."
            )
            return True

        self._pending_publication = None
        self._pending_dataset = None
        self._last_fit_reason = outcome.reason
        self.refresh_training()
        self.refresh_stats()
        self.notified.emit(
            "Модель не обучена: " + outcome.reason + " Текущая модель не изменена."
        )
        return False

    def apply_model(self) -> bool:
        """Publish the waiting candidate after an explicit confirmation."""
        outcome = self._pending_publication
        dataset = self._pending_dataset
        if outcome is None or outcome.scorer is None or dataset is None:
            self.notified.emit(
                "Сначала проверьте дообучение: кандидата на публикацию нет."
            )
            return False
        if self._busy:
            self.notified.emit("Дождитесь окончания текущей операции")
            return False
        try:
            saved = self.model_store.publish(
                outcome.scorer,
                dataset_hash=outcome.dataset_hash,
                reason=outcome.reason,
            )
        except (OSError, ValueError) as exc:
            self._last_fit_reason = f"публикация не записана: {exc}"
            self.refresh_training()
            self.notified.emit(f"Модель не опубликована: {exc}")
            return False
        self.scorer = saved
        self._pending_publication = None
        self._pending_dataset = None
        self._last_fit_reason = ""
        self.rescore_results()
        self.refresh_training()
        self.refresh_stats()
        self.notified.emit(f"Модель опубликована: v{saved.version}.")
        return True

    def rollback_model(self) -> bool:
        if self._busy:
            self.notified.emit("Дождитесь окончания текущей операции")
            return False
        if not isinstance(self.scorer, LogisticScorer):
            self.notified.emit("Нет активной обученной модели для отката.")
            return False
        outcome = self.model_store.rollback(
            reason="кнопка отката в окне обучения"
        )
        if not outcome.ok or outcome.scorer is None:
            self.notified.emit(outcome.reason)
            return False
        self.scorer = outcome.scorer
        self._pending_publication = None
        self._pending_dataset = None
        self._last_fit_reason = outcome.reason
        self.rescore_results()
        self.refresh_training()
        self.refresh_stats()
        self.notified.emit(f"Модель откачена: v{outcome.to_version}.")
        return True

    def reset_model(self) -> bool:
        if self._busy:
            self.notified.emit("Дождитесь завершения текущего расчёта")
            return False
        self.model_store.clear()
        self.scorer = PriorScorer()
        self._pending_publication = None
        self._pending_dataset = None
        self._last_fit_reason = ""
        self.rescore_results()
        self.refresh_training()
        self.notified.emit("Обучение сброшено: активна эвристика.")
        return True

    def set_training_mode(self, enabled: bool) -> None:
        enabled = bool(enabled)
        if self.settings.training_mode == enabled:
            return
        settings = replace(self.settings, training_mode=enabled)
        if not self.save_settings(settings):
            return
        self.notified.emit(
            "Режим обучения включён; проверочная остановка появится в "
            "следующем расчёте."
            if enabled
            else "Режим обучения выключен; проверочные остановки не "
            "предлагаются."
        )
        self.refresh_training()

    def set_ips_weighting(self, enabled: bool) -> None:
        enabled = bool(enabled)
        if self.settings.ips_weighting == enabled:
            return
        settings = replace(self.settings, ips_weighting=enabled)
        if not self.save_settings(settings):
            return
        self.refresh_training()

    def resolve_review(self, surprise: Surprise, resolution: str) -> bool:
        if self.review_store is None:
            self.notified.emit(
                "Файл surprise-reviews.jsonl отключён: разбор не сохранится."
            )
            return False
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
            self.notified.emit(f"Разбор не сохранён: {exc}")
            return False
        if self._pending_publication is not None:
            self._pending_publication = None
            self._pending_dataset = None
            self._last_fit_reason = (
                "Состав датасета изменился после разбора противоречия; "
                "кандидат снят, проверьте дообучение заново."
            )
        self.refresh_training()
        self.refresh_arrival()
        self.notified.emit("Разбор сохранён.")
        return True

    def enrich_traffic(self, *, limit: int = 20) -> int:
        """Ask EDSM how busy each route system has been.

        Runs on the window thread on purpose: EDSM allows about one request a
        second, so twenty systems cost twenty seconds and the result is
        optional.  Callers should treat a slow call as expected rather than
        hang the route on it.  Returns how many systems got a real answer.

        The counter answers the one question the catalogue cannot: is this
        system likely untouched, so the first-footfall bonus is still there.
        """
        if not self.results:
            return 0
        targets = self.results[:limit]
        answered = 0
        try:
            with TrafficClient() as reader:
                for system in targets:
                    traffic = reader.traffic(system.system.name)
                    system.traffic = traffic
                    system.traffic_note = traffic.summary()
                    if traffic.known:
                        answered += 1
        except Exception as exc:  # noqa: BLE001 - the route must survive this
            self.notified.emit(f"Визиты не получены: {exc}")
            return answered
        if self.plan is not None:
            self.results_rescored.emit(
                RouteOutcome(
                    plan=self.plan,
                    results=self.results,
                    picks=self.picks,
                )
            )
        if answered:
            self.notified.emit(
                f"Визиты: EDSM ответил по {answered} из {len(targets)} систем."
            )
        else:
            self.notified.emit("Визиты: EDSM не ответил — данные недоступны.")
        return answered

    def rescore_results(self) -> None:
        """Apply the current scorer to the results already on screen."""
        if not self.results:
            return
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
        if self.plan is not None:
            self.results_rescored.emit(
                RouteOutcome(
                    plan=self.plan,
                    results=self.results,
                    picks=self.picks,
                )
            )

    def _remember_plan_snapshots(
        self, plan: RoutePlan, results: list[SystemCandidates]
    ) -> None:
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
            self.feedback_error = ""
        except (OSError, FeedbackError, ValueError) as exc:
            self.feedback_error = str(exc)

    # ---------------------------------------------------------------- route

    # ----------------------------------------------------- neutron/terraform
    # The three search modes below share the route job machinery: one busy
    # flag, one cancel event and one thread pool.  Their domain calls are the
    # same ones the Tk workers use, so the two shells cannot drift apart.

    def _open_api(self, settings: Settings, message: str) -> ApiGalaxy:
        galaxy = open_galaxy(
            database=None,
            cache_directory=self.paths.cache,
            base_url=settings.base_url,
        )
        if not isinstance(galaxy, ApiGalaxy):
            galaxy.close()
            raise GalaxyError(message)
        return galaxy

    def _save_mode_settings(self, settings: Settings) -> bool:
        try:
            self.settings_store.save(settings)
        except OSError as exc:
            self.notified.emit(f"Настройки не сохранены: {exc}")
            return False
        self.settings = settings
        self.settings_changed.emit(settings)
        return True

    def _require_api(self, title: str, message: str) -> bool:
        if self.settings.source == "api":
            return True
        self.notified.emit(f"{title}: {message}")
        return False

    # -- neutron ---------------------------------------------------------- #

    def start_neutron(
        self,
        start_name: str,
        end_name: str,
        jump_range: float,
        use_neutron: bool = True,
    ) -> bool:
        if self._busy:
            return False
        if not self._require_api(
            "Нейтронный маршрут",
            "маршрут строится только через Spansh API; локальная база "
            "для него не подходит.",
        ):
            return False
        if not start_name:
            self.notified.emit("Укажите начальную систему")
            return False
        if not end_name:
            self.notified.emit("Укажите цель")
            return False
        if start_name.casefold() == end_name.casefold():
            self.notified.emit("Начальная и конечная системы совпадают")
            return False
        try:
            profile_for_range(jump_range)
        except ValueError as exc:
            self.notified.emit(str(exc))
            return False

        settings = replace(
            self.settings,
            neutron_start_system=start_name,
            neutron_end_system=end_name,
            neutron_jump_range=float(jump_range),
            neutron_use_neutron=bool(use_neutron),
        )
        if not self._save_mode_settings(settings):
            return False

        self._cancel.clear()
        self._set_busy(True)
        self._active_job = "neutron"
        self.neutron_route = None
        self.neutron_progress.emit(None, "Соединение со Spansh…")

        def work() -> NeutronOutcome:
            return self._plot_neutron(
                settings,
                start_name,
                end_name,
                jump_range,
                use_neutron,
                # The loaded mass decides the real jump; without it the plotter
                # routes an empty ship and the plan asks for jumps the ship
                # cannot make with a full hold.
                snapshot=self.journal_snapshot,
            )

        task = _Task(work)
        task.signals.finished.connect(self._neutron_finished)
        task.signals.failed.connect(self._neutron_failed)
        task.signals.cancelled.connect(self._neutron_cancelled)
        self._launch(task)
        return True

    def _plot_neutron(
        self,
        settings: Settings,
        start_name: str,
        end_name: str,
        jump_range: float,
        use_neutron: bool,
        *,
        snapshot: object = None,
    ) -> NeutronOutcome:
        galaxy: ApiGalaxy | None = None
        try:
            galaxy = self._open_api(
                settings,
                "Нейтронный маршрут строится только через Spansh API; "
                "локальная база для него не подходит.",
            )
            start = galaxy.find_system(start_name)
            if start is None:
                raise NeutronRouteError(f"Система «{start_name}» не найдена")
            end = galaxy.find_system(end_name)
            if end is None:
                raise NeutronRouteError(f"Система «{end_name}» не найдена")
            if start.id64 == end.id64:
                raise NeutronRouteError(
                    "Начальная система и цель совпадают: маршрута нет."
                )
            ship = profile_for_range(
                jump_range,
                cargo=int(getattr(snapshot, "cargo", 0) or 0),
                unladen_mass=getattr(snapshot, "unladen_mass", None),
                tank_size=getattr(snapshot, "fuel_capacity", None),
            )
            options = RouteOptions(
                use_neutron=use_neutron,
                # The former hard-coded "min_jumps" ignored the setting the
                # commander had already chosen, so the economical route was
                # unreachable from the interface.
                objective=_objective(settings),
                range_ly=float(jump_range),
                efficiency=_efficiency(settings),
                use_injections=bool(getattr(settings, "neutron_use_injections", False)),
            )
            self.neutron_progress.emit(
                None, "Spansh строит нейтронный маршрут…"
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
                    raise PlanCancelled("Расчёт отменён")
                raise GalaxyError("Spansh не вернул маршрут")
            route = route_from_payload(payload, end.id64)
            return NeutronOutcome(route, analyze_fuel(route))
        finally:
            if galaxy is not None:
                galaxy.close()

    def _neutron_finished(self, outcome: NeutronOutcome) -> None:
        self._set_busy(False)
        if self._cancel.is_set():
            #: The user cancelled while the worker was already returning: the
            #: page was told to stop, so a result that lands afterwards must not
            #: repaint it as a success.
            self.neutron_cancelled.emit()
            return
        self.neutron_route = outcome.route
        self.neutron_ready.emit(outcome)

    def _neutron_failed(self, message: str) -> None:
        self._set_busy(False)
        self.neutron_failed.emit(message)

    def _neutron_cancelled(self) -> None:
        self._set_busy(False)
        self.neutron_cancelled.emit()

    # -- terraform -------------------------------------------------------- #

    def start_terraform(
        self,
        start_name: str,
        radius_ly: float,
        limit: int,
        *,
        subtype: str = "",
        landable: str = "any",
        max_arrival_ls: float | None = None,
    ) -> bool:
        if self._busy:
            return False
        if not self._require_api(
            "Терраформируемые",
            "поиск тел идёт только через Spansh API.  Локальная база хранит "
            "лишь landable HMC и не содержит остальные тела с "
            "terraforming_state.",
        ):
            return False
        if not start_name:
            self.notified.emit("Укажите начальную систему")
            return False

        settings = replace(
            self.settings,
            terraform_start_system=start_name,
            terraform_radius_ly=float(radius_ly),
            terraform_limit=int(limit),
            terraform_subtype=subtype,
            terraform_landable=landable,
            terraform_max_arrival_ls=float(max_arrival_ls or 0.0),
        )
        if not self._save_mode_settings(settings):
            return False

        self._cancel.clear()
        self._set_busy(True)
        self._active_job = "terraform"
        self.terraform_result = None
        self.terraform_progress.emit(None, "Соединение со Spansh…")

        def work() -> TerraformOutcome:
            return TerraformOutcome(
                self._search_terraform(
                    settings,
                    start_name,
                    radius_ly,
                    limit,
                    subtype,
                    landable,
                    max_arrival_ls,
                )
            )

        task = _Task(work, cancelled_types=(TerraformCancelled,))
        task.signals.finished.connect(self._terraform_finished)
        task.signals.failed.connect(self._terraform_failed)
        task.signals.cancelled.connect(self._terraform_cancelled)
        self._launch(task)
        return True

    def _search_terraform(
        self,
        settings: Settings,
        start_name: str,
        radius_ly: float,
        limit: int,
        subtype: str,
        landable: str,
        max_arrival_ls: float | None,
    ) -> TerraformResult:
        galaxy: ApiGalaxy | None = None
        try:
            galaxy = self._open_api(
                settings,
                "Поиск терраформируемых тел идёт только через Spansh API.",
            )
            reference = galaxy.find_system(start_name)
            if reference is None:
                raise GalaxyError(f"Система «{start_name}» не найдена")
            query = TerraformQuery(
                reference=reference,
                radius_ly=radius_ly,
                limit=limit,
                subtype=subtype,
                landable=landable,
                max_arrival_ls=max_arrival_ls,
            )
            self.terraform_progress.emit(
                None,
                f"Ищу Terraformable вокруг {reference.name} "
                f"в радиусе {radius_ly:g} св. лет…",
            )

            def fetch(page: int, size: int) -> BodySearchPage:
                return galaxy.terraform_page(
                    reference,
                    radius_ly,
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
                self.terraform_progress.emit(fraction, message)

            return collect_terraform_hits(
                fetch,
                query,
                on_page=on_page,
                cancel=self._cancel.is_set,
            )
        finally:
            if galaxy is not None:
                galaxy.close()

    def _terraform_finished(self, outcome: TerraformOutcome) -> None:
        self._set_busy(False)
        if self._cancel.is_set():
            #: A cancelled search must not land its result after the toast.
            self.terraform_cancelled.emit()
            return
        self.terraform_result = outcome.result
        self.terraform_ready.emit(outcome)

    def _terraform_failed(self, message: str) -> None:
        self._set_busy(False)
        self.terraform_failed.emit(message)

    def _terraform_cancelled(self) -> None:
        self._set_busy(False)
        self.terraform_cancelled.emit()

    # -- mining ----------------------------------------------------------- #

    def start_mining(
        self,
        start_name: str,
        radius_ly: float,
        *,
        mode: str = "rings",
        ring_class: str = "",
        minerals: tuple[str, ...] = (),
        require_known: bool = True,
        limit_systems: int = 40,
    ) -> bool:
        """Search for mineable rings or surface deposits around a system.

        Two modes, because they answer different questions: ``rings`` reads the
        mineral list Spansh publishes per ring, ``surface`` counts planetary
        mining locations on bodies.  Neither invents a mineral the catalogue
        does not name.
        """
        if self._busy:
            return False
        if not self._require_api(
            "Добыча",
            "поиск колец и точек добычи идёт только через Spansh API. "
            "Локальная база хранит лишь landable HMC и не содержит колец.",
        ):
            return False
        if not start_name:
            self.notified.emit("Укажите начальную систему")
            return False
        if radius_ly <= 0:
            self.notified.emit("Радиус поиска должен быть больше нуля")
            return False

        self._cancel.clear()
        self._set_busy(True)
        self._active_job = "mining"
        self.mining_progress.emit(None, "Соединение со Spansh…")

        def work() -> MiningOutcome:
            return self._search_mining(
                start_name,
                radius_ly,
                mode=mode,
                ring_class=ring_class,
                minerals=minerals,
                require_known=require_known,
                limit_systems=limit_systems,
            )

        task = _Task(work, cancelled_types=(PlanCancelled,))
        task.signals.finished.connect(self._mining_finished)
        task.signals.failed.connect(self._mining_failed)
        task.signals.cancelled.connect(self._mining_cancelled)
        self._launch(task)
        return True

    def _search_mining(
        self,
        start_name: str,
        radius_ly: float,
        *,
        mode: str,
        ring_class: str,
        minerals: tuple[str, ...],
        require_known: bool,
        limit_systems: int,
    ) -> MiningOutcome:
        galaxy: ApiGalaxy | None = None
        try:
            galaxy = self._open_api(
                self.settings,
                "Поиск добычи идёт только через Spansh API.",
            )
            centre = galaxy.find_system(start_name)
            if centre is None:
                raise GalaxyError(f"Система «{start_name}» не найдена")

            self.mining_progress.emit(
                None,
                f"Ищу кольца вокруг {centre.name} в радиусе {radius_ly:g} св. лет…",
            )
            if mode == "surface":
                report = find_surface_near(
                    galaxy,
                    centre,
                    radius_ly,
                    limit_systems=limit_systems,
                    cancel=self._cancel,
                )
            else:
                report = find_rings_near(
                    galaxy,
                    centre,
                    radius_ly,
                    wanted_class=ring_class,
                    wanted_minerals=minerals,
                    require_known=require_known,
                    limit_systems=limit_systems,
                    # Ring search walks up to forty systems; without the token
                    # the Cancel button did nothing while it ran.
                    cancel=self._cancel,
                )
            return MiningOutcome(report=report, mode=mode, centre=centre.name)
        finally:
            if galaxy is not None:
                galaxy.close()

    def _mining_finished(self, outcome: MiningOutcome) -> None:
        self._set_busy(False)
        if self._cancel.is_set():
            self.mining_cancelled.emit()
            return
        self.mining_result = outcome.report
        self.mining_ready.emit(outcome)

    def _mining_failed(self, message: str) -> None:
        self._set_busy(False)
        self.mining_failed.emit(message)

    def _mining_cancelled(self) -> None:
        self._set_busy(False)
        self.mining_cancelled.emit()

    # -- colonisation ----------------------------------------------------- #

    def start_colonization(
        self,
        start_name: str,
        limit: int,
        hide_occupied: bool,
        *,
        branch: Branch | None = None,
        extend_to: SystemRef | None = None,
    ) -> bool:
        if self._busy:
            return False
        if not self._require_api(
            "Колонизация",
            "поиск систем идёт только через Spansh API.  Локальная база "
            "хранит лишь landable HMC и не знает население, флаги "
            "колонизации и станции.",
        ):
            return False
        if branch is None and not start_name:
            self.notified.emit("Укажите начальную систему")
            return False
        if branch is not None:
            if extend_to is None:
                self.notified.emit(
                    "Выберите следующую систему в таблице результатов."
                )
                return False
            try:
                branch = branch.extend(extend_to)
            except ValueError as exc:
                self.notified.emit(str(exc))
                return False
            start_name = branch.last.name
        else:
            start_name = start_name.strip()

        settings = replace(
            self.settings,
            colonization_start_system=start_name,
            colonization_limit=int(limit),
            colonization_hide_occupied=bool(hide_occupied),
        )
        if not self._save_mode_settings(settings):
            return False

        self._cancel.clear()
        self._set_busy(True)
        self._active_job = "colonization"
        self.colonization_result = None
        self.colonization_stations = ()
        self.colonization_station_note = ""
        self.colonization_progress.emit(None, "Соединение со Spansh…")

        def work() -> ColonizationOutcome:
            return self._search_colonization(
                settings, start_name, limit, hide_occupied, branch
            )

        task = _Task(work, cancelled_types=(ColonizationCancelled,))
        task.signals.finished.connect(self._colonization_finished)
        task.signals.failed.connect(self._colonization_failed)
        task.signals.cancelled.connect(self._colonization_cancelled)
        self._launch(task)
        return True

    def _search_colonization(
        self,
        settings: Settings,
        start_name: str,
        limit: int,
        hide_occupied: bool,
        branch: Branch | None,
    ) -> ColonizationOutcome:
        galaxy: ApiGalaxy | None = None
        try:
            galaxy = self._open_api(
                settings,
                "Поиск систем для колонизации идёт только через Spansh API.",
            )
            if branch is None:
                anchor = galaxy.find_system(start_name)
                if anchor is None:
                    raise GalaxyError(f"Система «{start_name}» не найдена")
                branch = Branch.start(anchor)
            else:
                anchor = branch.last
            query = ColonizationQuery(
                anchor=anchor,
                limit=limit,
                hide_occupied=hide_occupied,
            )
            self.colonization_progress.emit(
                None,
                f"Ищу свободные системы вокруг {anchor.name} "
                f"в радиусе 15 св. лет…",
            )

            def fetch(page: int, size: int) -> SystemSearchPage:
                return galaxy.colonization_systems(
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
                self.colonization_progress.emit(fraction, message)

            result = collect_colony_systems(
                fetch,
                query,
                on_page=on_page,
                cancel=self._cancel.is_set,
            )
            if self._cancel.is_set():
                raise ColonizationCancelled

            self.colonization_progress.emit(None, "Читаю станции якоря…")
            stations: tuple[Station, ...] = ()
            station_total: int | None = None
            station_note = ""
            try:
                page = galaxy.stations_in_system(anchor)
                stations = tuple(page.hits)
                station_total = page.total
            except (GalaxyError, OSError) as exc:
                station_note = str(exc)
            return ColonizationOutcome(
                result=result,
                branch=branch,
                stations=stations,
                station_total=station_total,
                station_note=station_note,
            )
        finally:
            if galaxy is not None:
                galaxy.close()

    def _colonization_finished(self, outcome: ColonizationOutcome) -> None:
        self._set_busy(False)
        if self._cancel.is_set():
            #: A cancelled search must not land its result after the toast.
            self.colonization_cancelled.emit()
            return
        self.colonization_result = outcome.result
        self.colonization_branch = outcome.branch
        self.colonization_stations = outcome.stations
        self.colonization_station_total = outcome.station_total
        self.colonization_station_note = outcome.station_note
        self.colonization_ready.emit(outcome)

    def _colonization_failed(self, message: str) -> None:
        self._set_busy(False)
        self.colonization_failed.emit(message)

    def _colonization_cancelled(self) -> None:
        self._set_busy(False)
        self.colonization_cancelled.emit()

    def start_route(self, start_name: str, jump: float) -> bool:
        if self._busy:
            return False
        settings = self.settings
        if settings.source == "database" and settings.database is None:
            self.notified.emit(
                "Выбран локальный источник, но файл базы не указан."
            )
            return False
        if (
            settings.source == "database"
            and settings.database is not None
            and not settings.database.is_file()
        ):
            self.notified.emit(
                f"Файл базы не найден: {settings.database_path}"
            )
            return False
        if not start_name:
            self.notified.emit("Укажите начальную систему")
            return False
        if jump <= 0:
            self.notified.emit("Дистанция прыжка должна быть больше нуля")
            return False

        self._cancel.clear()
        self._set_busy(True)
        self._active_job = "route"
        self.route_progress.emit(None, "Соединение с источником данных…")
        snapshot = self.journal_snapshot
        scorer = self.scorer
        labels = self.label_report
        directory = self.journal_directory()

        def work() -> RouteOutcome:
            return self._calculate_route(
                settings, start_name, jump, scorer, snapshot, labels, directory
            )

        task = _Task(work)
        task.signals.finished.connect(self._route_finished)
        task.signals.failed.connect(self._route_failed)
        task.signals.cancelled.connect(self._route_cancelled)
        self._launch(task)
        return True

    def _date_proven_free(
        self, plan: object, results: object
    ) -> tuple[set[tuple[int, str]], list[str]]:
        """Bodies whose only reported scan predates Odyssey, so no footfall.

        Odyssey (2021-05-19) is the update that let commanders walk on
        surfaces; before it a first footfall was impossible.  A body reported
        only before that date therefore has its x5 bonus intact unless
        something scanned it since -- which EDSM's per-body dates answer.

        Returns the ``(system id, body name)`` keys the tour understands, plus
        the notes to show.  EDSM is asked once per system, not per body, and a
        failure produces a note rather than an empty claim: an unreachable
        source must never look like "nobody was here".
        """
        systems: dict[str, tuple[int, list[str]]] = {}
        for group in results or ():
            system = getattr(group, "system", None)
            name = str(getattr(system, "name", "") or "")
            system_id = int(getattr(system, "id64", 0) or 0)
            if not name:
                continue
            bodies = [
                str(getattr(body, "name", "") or "")
                for body in getattr(group, "bodies", ()) or ()
                if getattr(body, "name", "")
            ]
            if bodies:
                systems[name] = (system_id, bodies)
        if not systems:
            return set(), []

        proven: set[tuple[int, str]] = set()
        notes: list[str] = []
        checked = 0
        unread = 0
        try:
            with SafetyClient(
                use_spansh=bool(getattr(self.settings, "use_spansh_safety", True))
            ) as client:
                for name, (system_id, bodies) in systems.items():
                    if self._cancel.is_set():
                        break
                    self.route_progress.emit(None, f"Даты открытия: {name}")
                    report = client.system(name, candidates=bodies)
                    checked += 1
                    if report.error:
                        unread += 1
                        continue
                    for body in report.safe_bodies:
                        if system_id:
                            proven.add((system_id, body.body_name.casefold()))
        except Exception as exc:  # noqa: BLE001 - never block a route
            notes.append(
                f"Проверка дат открытия пропущена: {type(exc).__name__}"
            )
            return set(), notes
        if checked and unread == checked:
            notes.append(
                "Проверка дат открытия: сервис не ответил ни по одной системе — "
                "шаг остаётся неизвестным"
            )
        elif unread:
            notes.append(
                f"Проверка дат открытия: нет ответа по {unread} из {checked} систем"
            )
        return proven, notes

    def _eddn_sampled(self, plan: object, results: object) -> set[str]:
        """Bodies in the plan where EDDN shows somebody already submitted biology.

        Returns an empty set when EDDN cannot be reached: an unreachable service
        must never silently turn into "nobody sampled here", and it must not
        block the route either.  The reason is reported through ``notified`` so
        the commander sees why the check did not happen.
        """
        names: list[str] = []
        seen: set[str] = set()
        for group in results or ():
            for body in getattr(group, "bodies", ()) or ():
                name = str(getattr(body, "name", "") or "")
                if name and name not in seen:
                    seen.add(name)
                    names.append(name)
        if not names:
            return set()

        sampled: set[str] = set()
        try:
            with EddnClient() as client:
                for name in names:
                    if self._cancel.is_set():
                        break
                    self.route_progress.emit(
                        None, f"EDDN: проверяю {name}"
                    )
                    history = client.body(name)
                    if history.sampled:
                        sampled.add(name)
        except Exception as exc:  # noqa: BLE001 - never block a route
            self.notified.emit(
                f"EDDN недоступен, проверка сделанных находок пропущена: "
                f"{type(exc).__name__}"
            )
            return set()
        return sampled

    def _calculate_route(
        self,
        settings: Settings,
        start_name: str,
        jump: float,
        scorer: Scorer,
        snapshot: JournalSnapshot | None,
        labels: LabelReport,
        directory: Path | None = None,
    ) -> RouteOutcome:
        galaxy: Galaxy | None = None
        try:
            galaxy = open_galaxy(
                database=settings.database,
                cache_directory=self.paths.cache,
                base_url=settings.base_url,
            )
            self.route_progress.emit(None, f"Источник: {galaxy.describe()}")
            start = galaxy.find_system(start_name)
            if start is None:
                raise PlannerError(f"Система «{start_name}» не найдена")
            notes: list[str] = []
            if start.name.casefold() != start_name.casefold():
                notes.append(f"«{start_name}» найдена как «{start.name}»")

            warning = bubble_warning(start)
            if warning:
                raise PlannerError(warning)

            # The live snapshot carries this session only.  Everything the
            # commander finished in earlier files is still finished, so the tour
            # is filtered against the whole journal history: measured on
            # 2026-11-28, the newest file alone knew 2 confirmed targets where
            # the history knew 42, and the tour re-offered bodies already
            # sampled or already footfalled.
            history = read_journal_history(directory)
            footfalled = set(
                snapshot.footfalled_keys if snapshot is not None else ()
            ) | set(history.footfalled)
            analysed = set(
                snapshot.analysed_keys if snapshot is not None else ()
            ) | set(history.analysed)
            #: Bodies the journal proves the first footfall is still free.
            #: ``WasFootfalled=False`` is the only field in the whole pipeline
            #: that states a negative, so it is the only evidence the tour
            #: accepts: an unknown bonus is not worth a landing.
            free_bodies: set[tuple[int, str]] = set()
            if snapshot is not None:
                for scanned in getattr(snapshot, "scanned_bodies", ()):
                    if getattr(scanned, "footfalled", None) is False:
                        name = str(getattr(scanned, "body_name", "") or "")
                        system_id = int(getattr(scanned, "system_id64", 0) or 0)
                        if name and system_id:
                            free_bodies.add((system_id, name.casefold()))
            if history.files:
                notes.append(
                    f"История журналов: {history.files} файл(ов), "
                    f"подтверждено {len(analysed)} тел, занято {len(footfalled)}"
                )

            if callable(getattr(galaxy, "search_bodies", None)):
                #: Dates are fetched while the plan is being built, not after it:
                #: the strict filter drops unproven bodies, so a check that ran
                #: afterwards could never see the bodies it exists to rescue.
                #: The resolver caches by system, so a ring that revisits a
                #: system costs nothing.
                safety = _SafetyResolver(
                    settings=settings,
                    cancel=self._cancel,
                    progress=lambda text: self.route_progress.emit(None, text),
                )

                def plan_once(sampled: tuple[str, ...] = ()):
                    return plan_system_tour(
                        galaxy,
                        start,
                        jump,
                        scorer,
                        min_probability=settings.min_probability,
                        min_sol_distance=MIN_TARGET_DISTANCE_FROM_SOL,
                        extended_atmospheres=settings.extended_atmospheres,
                        footfalled=tuple(footfalled),
                        free_bodies=tuple(free_bodies),
                        free_resolver=safety.proven_free,
                        analysed=tuple(analysed),
                        sampled_bodies=sampled,
                        training_mode=settings.training_mode,
                        require_free_footfall=settings.require_free_footfall,
                        require_biology=settings.require_biology,
                        labelled_systems=labelled_system_ids(labels),
                        ask_more=self._ask_more_time,
                        progress=self._emit_progress,
                        cancel=self._cancel,
                    )

                plan, results, tour_notes = plan_once()
                safety.close()
                notes.extend(safety.notes)

                # EDDN is asked after the plan, not during the search: the
                # search reads hundreds of bodies and only the offered ones
                # matter.  A body whose biology was already submitted by
                # somebody else has lost its first-footfall bonus, so the plan
                # is rebuilt once with those bodies excluded.  One extra pass,
                # only when something was actually found.
                sampled = self._eddn_sampled(plan, results)
                if sampled:
                    notes.append(
                        f"EDDN: биология уже сдана на {len(sampled)} тел(ах) — "
                        "план пересчитан без них"
                    )
                    plan, results, tour_notes = plan_once(tuple(sorted(sampled)))

                # The date check is *not* repeated here.  It used to run at this
                # point, on the bodies the strict filter had already kept -- which
                # is why a fresh route came back empty: the filter dropped every
                # unproven body before the check could rescue it.  It now runs
                # inside the plan, through ``free_resolver``.

                notes.extend(safety.notes)

                notes.extend(tour_notes)
                self.route_progress.emit(
                    None,
                    f"Облёт: {len(plan.systems)} систем, "
                    f"{plan.total_jumps} прыжков",
                )
                if not results:
                    notes.append(
                        "Кандидатов не найдено. Увеличьте дистанцию прыжка или "
                        "снизьте минимальную вероятность."
                    )
            else:
                end_name = settings.end_system.strip()
                if not end_name:
                    raise PlannerError(
                        "Источник без поиска тел строит маршрут до цели: "
                        "укажите конечную систему в настройках."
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
                    neutron = sum(
                        1 for item in waypoints if item.neutron_star
                    )
                    neutron_note = f", точек подкачки FSD: {neutron}"
                self.route_progress.emit(
                    None,
                    f"Маршрут: {plan.total_jumps} прыжков, "
                    f"{len(plan.systems)} систем в коридоре{neutron_note}",
                )
                results, extra = collect_candidates(
                    galaxy,
                    plan,
                    scorer,
                    min_probability=settings.min_probability,
                    max_systems=settings.max_systems,
                    extended_atmospheres=settings.extended_atmospheres,
                    progress=self._emit_progress,
                    cancel=self._cancel,
                )
                notes.extend(extra)
                if not results:
                    # The catalogue has nothing here, which is normal on the
                    # frontier: the commander is exploring systems no one has
                    # published yet.  The journal already carries every figure
                    # the gate needs for the bodies they scanned, so the tour
                    # falls back to those instead of returning an empty plan.
                    # The tour's own radius: the same ring the catalogue path
                    # walks, so a scan is measured against what the tour can
                    # actually reach.
                    tour_radius = max(1.0, RING_JUMPS * jump)
                    local = self._score_journal_scans(
                        scorer,
                        min_probability=settings.min_probability,
                        extended_atmospheres=settings.extended_atmospheres,
                        start=start,
                        radius_ly=tour_radius,
                        require_free_footfall=settings.require_free_footfall,
                        require_biology=settings.require_biology,
                    )
                    if local:
                        results, extra_local = local
                        notes.extend(extra_local)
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
            return RouteOutcome(
                plan=plan, results=results, picks=picks, note=note
            )
        finally:
            if galaxy is not None:
                galaxy.close()

    def _score_journal_scans(
        self,
        scorer: Scorer,
        *,
        min_probability: float,
        extended_atmospheres: bool,
        start: SystemRef | None = None,
        radius_ly: float = 0.0,
        require_free_footfall: bool = True,
        require_biology: bool = True,
    ) -> tuple[list[SystemCandidates], list[str]] | None:
        """Candidates from the commander's own scans, when the catalogue is empty.

        Every body the journal scanned is a body the game already described:
        atmosphere, gravity, temperature, pressure, subtype.  On the frontier
        nobody has published them to EDDN, so the catalogue answers with nothing
        and the tour would otherwise report an empty plan in a system full of
        candidates.  This builds the same ``SystemCandidates`` rows from those
        scans, so the results table, the top ten and the model all work
        unchanged.

        The same two rules the catalogue path enforces apply here, and they are
        the whole point of exploring: a body is offered only when the journal
        **proves** the first footfall is still free and the FSS found an allowed
        number of genera.  A fallback that skipped them would hand back exactly
        the bodies the strict path rejected.

        Distance matters too: a scan of a system 5000 ly away is not a candidate
        for a tour around the commander, so systems outside ``radius_ly`` are
        dropped rather than reported as if they were next door.
        """
        snapshot = self.journal_snapshot
        scanned = tuple(getattr(snapshot, "scanned_bodies", ()) or ())
        if not scanned:
            return None

        positions = getattr(self, "journal_system_positions", {}) or {}
        by_system: dict[int, list[object]] = {}
        for item in scanned:
            key = int(getattr(item, "system_id64", 0) or 0)
            if not key:
                continue
            # The two conditions, checked here because this path never reaches
            # the planner's own filter.  Both belong to the bonus hunt and are
            # switched off in survey mode: the commander flew beyond the surveyed
            # edge on purpose, so every footfall is unknown and nobody has run
            # the FSS here -- the strict rule would return nothing at all.
            if require_free_footfall:
                if getattr(item, "footfalled", None) is not False:
                    continue
                if not has_exact_biology(
                    getattr(item, "biological_signals", None)
                ):
                    continue
            if require_biology and getattr(item, "biological_signals", None) == 0:
                continue
            by_system.setdefault(key, []).append(item)

        results: list[SystemCandidates] = []
        for system_id, items in by_system.items():
            name = str(getattr(items[0], "system_name", "") or "")
            coords = positions.get(name)
            distance = 0.0
            if start is not None and coords is not None:
                distance = math.dist(start.position, coords)
                if radius_ly > 0 and distance > radius_ly:
                    continue
            system = SystemRef(
                id64=system_id,
                name=name,
                x=coords[0] if coords else 0.0,
                y=coords[1] if coords else 0.0,
                z=coords[2] if coords else 0.0,
            )
            scored = score_scanned_bodies(
                items,
                scorer,
                min_probability=min_probability,
                extended_atmospheres=extended_atmospheres,
            )
            if scored:
                results.append(
                    SystemCandidates(
                        system=system,
                        bodies=scored,
                        distance_from_start=distance,
                        jumps=0,
                    )
                )
        if not results:
            return None
        total = sum(len(item.bodies) for item in results)
        return results, [
            f"Каталог не знает тел в этих системах: кандидаты взяты из "
            f"журнала — {total} тел в {len(results)} системах"
        ]

    def _build_plan(
        self,
        galaxy: Galaxy,
        settings: Settings,
        start: SystemRef,
        end: SystemRef,
        jump: float,
    ) -> tuple[RoutePlan, list[RouteWaypoint] | None]:
        plotter = getattr(galaxy, "plot_route", None)
        if callable(plotter):
            self.route_progress.emit(
                None, "Spansh строит маршрут по нейтронным звёздам…"
            )
            try:
                waypoints = plotter(
                    start.name, end.name, jump, cancel=self._cancel
                )
            except GalaxyError as exc:
                self.route_progress.emit(
                    None,
                    f"Маршрутизатор недоступен ({exc}), строю обычный маршрут",
                )
                waypoints = None
            if waypoints:
                return (
                    plan_from_waypoints(
                        galaxy,
                        waypoints,
                        corridor=settings.corridor,
                        progress=self._emit_progress,
                        cancel=self._cancel,
                    ),
                    list(waypoints),
                )
            if self._cancel.is_set():
                raise PlanCancelled("Расчёт отменён")
        self.route_progress.emit(
            None,
            f"{start.name} → {end.name}: строю маршрут по {jump:g} св. лет",
        )
        return (
            plan_route(
                galaxy,
                start,
                end,
                jump,
                corridor=settings.corridor,
                progress=self._emit_progress,
                cancel=self._cancel,
            ),
            None,
        )

    def _emit_progress(self, done: int, total: int, message: str) -> None:
        fraction = (done / total) if total > 0 else None
        self.route_progress.emit(fraction, message)

    def _route_finished(self, outcome: RouteOutcome) -> None:
        self._set_busy(False)
        if self._cancel.is_set():
            #: Same race as the search pages: a cancelled plot must not land.
            self.route_cancelled.emit()
            return
        self.plan = outcome.plan
        self.picks = outcome.picks
        if outcome.results:
            self.results = outcome.results
            self._remember_plan_snapshots(outcome.plan, outcome.results)
            if self.journal_snapshot is not None:
                #: The confirmations now depend on the new result set.  A forced
                #: poll merges them on the journal worker instead of parsing the
                #: journal again on the window thread.
                self.refresh_journal(force=True)
        self.route_ready.emit(outcome)

    def _route_failed(self, message: str) -> None:
        self._set_busy(False)
        self.route_failed.emit(message)

    def _route_cancelled(self) -> None:
        self._set_busy(False)
        self.route_cancelled.emit()

    # ------------------------------------------------------------- question

    def _ask_more_time(self, found: int, wanted: int) -> bool:
        event = threading.Event()
        self._question_event = event
        self.question_requested.emit(
            f"За отведённое время найдено систем: {found} из {wanted}.\n\n"
            "Продолжить поиск ещё на минуту, чтобы собрать самый прибыльный "
            "маршрут?  Отказ оставит найденные системы."
        )
        deadline = time.monotonic() + self.QUESTION_TIMEOUT_SECONDS
        try:
            while not event.wait(0.1):
                if self._cancel.is_set() or self._shutting_down:
                    raise PlanCancelled("Расчёт отменён")
                if time.monotonic() >= deadline:
                    #: No window left to answer, or the user walked away: keep
                    #: the systems already found instead of spinning forever.
                    return False
            if self._cancel.is_set() or self._shutting_down:
                raise PlanCancelled("Расчёт отменён")
            return self._question_answer
        finally:
            self._question_event = None

    def _answer_question(self, answer: bool) -> None:
        self._question_answer = answer
        event = self._question_event
        if event is not None:
            event.set()

    def answer_question(self, answer: bool) -> None:
        self._answer_question(answer)


__all__ = [
    "ColonizationOutcome",
    "JournalUpdate",
    "NeutronOutcome",
    "RouteOutcome",
    "ShipChoice",
    "StratumRuntime",
    "TerraformOutcome",
    "TrainingState",
    "bubble_warning",
]

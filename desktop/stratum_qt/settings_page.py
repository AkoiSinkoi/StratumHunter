"""The Settings page: the real persisted settings, not a demo copy.

This page is backed by :class:`SettingsStore`, so saving here writes the
``settings.json`` the application reads on the next start.  The page collects
into a full :class:`Settings` value, validating the numbers before a single byte
is written, and it never silently clamps: the bounds are repeated as messages.

The theme is persisted and applied immediately.  The host window listens to
:attr:`SettingsPage.saved`, swaps the palette and rebuilds its chrome while
keeping the current page, form values and calculated results.
"""

from __future__ import annotations

import math
from dataclasses import replace
from pathlib import Path

from PySide6.QtCore import QThread, Qt, QUrl, Signal
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import (
    QButtonGroup,
    QComboBox,
    QFileDialog,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QRadioButton,
    QVBoxLayout,
    QWidget,
)

from stratum_desktop.colonization import MAX_LIMIT as COLONY_MAX_LIMIT
from stratum_desktop.journal import (
    default_journal_directory,
    journal_candidates,
    latest_journal_file,
    probe_directory,
)
from stratum_desktop.modes import MODE_SPECS
from stratum_desktop.settings import (
    DEFAULT_NARRATION_VOICE,
    Settings,
    SettingsStore,
)
from stratum_desktop.voice_bank import VOICES, available_voices
from .overlay_window import available as overlay_available
from stratum_desktop.terraform import (
    LANDABLE_CHOICES,
    MAX_LIMIT as TERRAFORM_MAX_LIMIT,
    MAX_RADIUS_LY,
    SUBTYPES,
)
from stratum_desktop import __version__
from stratum_desktop import updater
from stratum_desktop.updater import UpdateState
from stratum_desktop.version import build_stamp

from .forms import (
    action_row,
    body_text,
    checkbox,
    field,
    ghost_button,
    note,
    pair,
    primary_button,
)
from .page_shell import PageScroll
from .runtime import StratumRuntime
from .widgets import GlassCard, SelectField, ThinProgress


class _UpdateCheck(QThread):
    """Ask GitHub for the latest release without freezing the window.

    ``updater.check`` makes two HTTPS requests with a 30 s timeout.  On the
    window thread that freezes the whole application when the network is down
    or slow -- measured as the longest remaining stall in this card, and the
    download beside it already runs off-thread, so the asymmetry was a bug and
    not a decision.

    The thread uses a shorter timeout than the shared default and checks for an
    interruption between the two requests.  ``requestInterruption`` alone cannot
    stop a blocked ``urlopen``, so a close during a dead network waits at most
    one request rather than thirty seconds.
    """

    finished = Signal(object)  # UpdateState

    #: Short enough that closing the window never waits long, long enough for a
    #: normal GitHub answer over a slow link.
    TIMEOUT = 8.0

    def __init__(self, current_version: str, build: str, parent=None) -> None:
        super().__init__(parent)
        self._current_version = current_version
        self._build = build

    def run(self) -> None:  # noqa: D401 - QThread entry point
        if self.isInterruptionRequested():
            return
        state = updater.check(
            self._current_version, self._build, timeout=self.TIMEOUT
        )
        if self.isInterruptionRequested():
            return
        self.finished.emit(state)


class _UpdateWorker(QThread):
    """Download and verify a release without freezing the window.

    ``updater.download`` is a 52 MB HTTP read with two checks; doing it on the
    window thread would freeze the interface for the whole download and make the
    "cancel" reflex useless.
    """

    progressed = Signal(float)
    finished = Signal(object)  # Path | None

    def __init__(self, release, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._release = release

    def run(self) -> None:  # noqa: D401 - QThread entry point
        target = updater.download_target(self._release.asset_name or "StratumHunter.exe")
        path = updater.download(
            self._release,
            target,
            progress=lambda value: self.progressed.emit(value),
        )
        self.finished.emit(path)


_SOURCE_API = "api"
_SOURCE_DATABASE = "database"
_THEME_DARK = "dark"
_THEME_LIGHT = "light"
_ANY_SUBTYPE = "Любой"
_LANDABLE_BY_LABEL = {label: value for label, value in LANDABLE_CHOICES}


class _Invalid(ValueError):
    """A field the page refuses to save."""


def _selected_voice(buttons: dict[str, QRadioButton]) -> str:
    """The checked voice key, or the first enabled one.

    A build without the configured voice leaves every radio unchecked; picking
    the first available keeps the saved value a real voice instead of a name
    that points at nothing.
    """
    for key, button in buttons.items():
        if button.isChecked():
            return key
    for key, button in buttons.items():
        if button.isEnabled():
            return key
    return DEFAULT_NARRATION_VOICE


def _radio(text: str, checked: bool = False) -> QRadioButton:
    button = QRadioButton(text)
    button.setChecked(checked)
    button.setCursor(Qt.PointingHandCursor)
    return button


class SettingsPage(QWidget):
    """The persisted settings form (``settings.json``)."""

    notified = Signal(str)
    saved = Signal(object)
    services_requested = Signal()

    def __init__(
        self,
        parent: QWidget | None = None,
        *,
        store: SettingsStore | None = None,
        runtime: StratumRuntime | None = None,
    ) -> None:
        super().__init__(parent)
        self._runtime = runtime
        self.store = (
            runtime.settings_store
            if runtime is not None
            else (store or SettingsStore())
        )
        self._settings = Settings()

        shell = PageScroll(self)
        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.addWidget(shell)
        self.shell = shell

        shell.add_left(self._build_source())
        shell.add_left(self._build_search())
        shell.add_left(self._build_mode())
        shell.add_left(self._build_neutron())
        shell.add_left(self._build_colonization())
        shell.add_right(self._build_data())
        shell.add_right(self._build_interface())
        shell.add_right(self._build_narration())
        shell.add_right(self._build_overlay())
        shell.add_right(self._build_journal())
        shell.add_right(self._build_terraform())
        shell.add_right(self._build_updates())
        shell.seal()

        if runtime is not None:
            self._apply(runtime.settings)
        else:
            self._apply(self.store.load())

    # ----------------------------------------------------------------- build

    def _build_source(self) -> GlassCard:
        card = GlassCard()
        card.add_header("Источник")

        self.source_api = _radio("Spansh API", True)
        self.source_database = _radio("Локальная база")
        self._source_group = QButtonGroup(self)
        self._source_group.addButton(self.source_api)
        self._source_group.addButton(self.source_database)
        card.body.addWidget(self.source_api)
        card.body.addWidget(self.source_database)

        self.database_edit = QLineEdit("")
        self.database_edit.setPlaceholderText("Путь к SQLite-базе")
        database_button = ghost_button("Обзор…")
        database_button.clicked.connect(self._browse_database)
        database_row = QWidget()
        row = QHBoxLayout(database_row)
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(8)
        row.addWidget(self.database_edit, stretch=1)
        row.addWidget(database_button)
        self.database_row = field("Файл базы", database_row)

        self.base_url_edit = QLineEdit("")
        card.body.addWidget(self.database_row)
        card.body.addWidget(
            field("Базовый адрес Spansh", self.base_url_edit)
        )
        card.body.addWidget(
            note(
                "Режим «Локальная база» читает SQLite-файл и не ходит в сеть. "
                "Пустой путь допустим, но тогда источник не выбран: маршрут "
                "не построится."
            )
        )
        services_button = ghost_button("Статусы сервисов…")
        services_button.clicked.connect(self.services_requested.emit)
        card.body.addWidget(
            action_row(services_button, stretch_before=False)
        )
        card.body.addWidget(
            note("Индикатор Live/Offline — в шапке окна.")
        )

        self.source_api.toggled.connect(self._source_changed)
        return card

    def _build_search(self) -> GlassCard:
        card = GlassCard()
        card.add_header("Поиск")

        self.jump_edit = QLineEdit("")
        self.jump_edit.setAlignment(Qt.AlignRight)
        self.corridor_edit = QLineEdit("")
        self.corridor_edit.setAlignment(Qt.AlignRight)
        self.probability_edit = QLineEdit("")
        self.probability_edit.setAlignment(Qt.AlignRight)
        self.max_systems_edit = QLineEdit("")
        self.max_systems_edit.setAlignment(Qt.AlignRight)
        self.extended_check = checkbox("Расширенные атмосферы", False)
        #: Which question the tour answers.  Ticked (default): a body must have a
        #: proven free first footfall and an allowed genus count.  Cleared:
        #: survey mode, for flying beyond the surveyed edge, where nothing is
        #: known and the strict rule can only return an empty plan.
        self.footfall_check = checkbox("Только с доказанным первым шагом", True)

        card.body.addWidget(
            pair(
                field("Дистанция прыжка", self.jump_edit, suffix="св. лет"),
                field("Коридор", self.corridor_edit, suffix="св. лет"),
            )
        )
        card.body.addWidget(
            pair(
                field("Мин. вероятность", self.probability_edit),
                field("Максимум систем", self.max_systems_edit),
            )
        )
        card.body.addWidget(self.extended_check)
        card.body.addWidget(self.footfall_check)
        self.spansh_safety_check = checkbox(
            "Сверять даты со Spansh", True
        )
        self.spansh_safety_check.setToolTip(
            "Проверка «скан до Одиссеи» работает и без Spansh. "
            "Галочка добавляет второе мнение по updated_at."
        )
        card.body.addWidget(self.spansh_safety_check)
        self.require_biology_check = checkbox(
            "Отбрасывать тела без биологии", True
        )
        self.require_biology_check.setToolTip(
            "Тело, у которого FSS показал ноль биологических сигналов, "
            "в маршрут не попадёт. Тело с непрочитанным FSS считается "
            "неизвестным и остаётся."
        )
        card.body.addWidget(self.require_biology_check)
        card.body.addWidget(
            note(
                "Коридор 0 означает «как дистанция прыжка». Расширенные "
                "атмосферы выключены по умолчанию: три редкие ветви иначе "
                "забирают места в туре из десяти остановок."
            )
        )
        return card

    def _build_mode(self) -> GlassCard:
        card = GlassCard()
        card.add_header("Режим")
        self.mode_select = SelectField()
        for key, spec in MODE_SPECS.items():
            self.mode_select.addItem(spec.title, key)
        card.body.addWidget(field("Активный режим", self.mode_select))
        card.body.addWidget(
            note(
                "Режим выбирает стартовую страницу и набор полей. Значения "
                "режимов хранятся отдельно и не перезаписывают друг друга."
            )
        )
        return card

    def _build_neutron(self) -> GlassCard:
        card = GlassCard()
        card.add_header("Нейтрон")
        self.neutron_start_edit = QLineEdit("")
        self.neutron_end_edit = QLineEdit("")
        self.neutron_jump_edit = QLineEdit("")
        self.neutron_jump_edit.setAlignment(Qt.AlignRight)
        self.neutron_check = checkbox("Использовать нейтронные звёзды", True)
        card.body.addWidget(
            pair(
                field("Начальная система", self.neutron_start_edit),
                field("Конечная система", self.neutron_end_edit),
            )
        )
        card.body.addWidget(
            field("Дистанция прыжка", self.neutron_jump_edit, suffix="св. лет")
        )
        card.body.addWidget(self.neutron_check)
        #: The plotter's objective.  ``min_jumps`` is fastest in jumps;
        #: ``economical`` trades jumps for fuel and reaches more scoopable
        #: stars, which is the honest answer for a ship near its limit.
        self.neutron_objective = QComboBox()
        self.neutron_objective.addItem("Минимум прыжков", "min_jumps")
        self.neutron_objective.addItem("Экономия топлива", "economical")
        card.body.addWidget(field("Цель маршрута", self.neutron_objective))
        self.neutron_efficiency = QLineEdit("")
        self.neutron_efficiency.setMaximumWidth(90)
        card.body.addWidget(
            field(
                "Экономия (0–100)",
                self.neutron_efficiency,
                suffix="%",
            )
        )
        self.neutron_injections = checkbox(
            "Разрешить FSD-инъекции", False
        )
        card.body.addWidget(self.neutron_injections)
        card.body.addWidget(
            note(
                "Собственные поля нейтронного режима: 1–200 св. лет. "
                "Экономия учитывается только при цели «Экономия топлива»."
            )
        )
        return card

    def _build_colonization(self) -> GlassCard:
        card = GlassCard()
        card.add_header("Колонизация")
        self.colony_start_edit = QLineEdit("")
        self.colony_limit_edit = QLineEdit("")
        self.colony_limit_edit.setAlignment(Qt.AlignRight)
        self.colony_hide_check = checkbox(
            "Скрывать системы с постоянным портом", True
        )
        card.body.addWidget(
            field("Начальная система", self.colony_start_edit)
        )
        card.body.addWidget(
            field("Лимит результатов", self.colony_limit_edit)
        )
        card.body.addWidget(self.colony_hide_check)
        card.body.addWidget(
            note("Радиус 15 св. лет — правило игры, а не настройка.")
        )
        return card

    def _build_data(self) -> GlassCard:
        card = GlassCard()
        card.add_header("Данные")
        self.data_path_edit = QLineEdit("")
        self.data_path_edit.setReadOnly(True)
        self.data_path_edit.setCursorPosition(0)
        card.body.addWidget(field("Папка данных", self.data_path_edit))

        open_button = ghost_button("Открыть папку")
        open_button.clicked.connect(self._open_data_directory)
        self.reload_button = ghost_button("Перечитать")
        self.reload_button.clicked.connect(self._reload)
        self.save_button = primary_button("Сохранить настройки", width=170)
        self.save_button.clicked.connect(self._save)
        card.body.addWidget(
            action_row(self.save_button, open_button, self.reload_button)
        )

        self.save_status = QLabel("")
        self.save_status.setObjectName("Buffer")
        self.save_status.setWordWrap(True)
        card.body.addWidget(self.save_status)
        self.warning_label = QLabel("")
        self.warning_label.setObjectName("Muted")
        self.warning_label.setWordWrap(True)
        self.warning_label.setStyleSheet("color: #fbbf24;")
        self.warning_label.hide()
        card.body.addWidget(self.warning_label)
        return card

    def _build_interface(self) -> GlassCard:
        card = GlassCard()
        card.add_header("Интерфейс")
        self.theme_dark = _radio("Тёмная", True)
        self.theme_light = _radio("Светлая", False)
        self._theme_group = QButtonGroup(self)
        self._theme_group.addButton(self.theme_dark)
        self._theme_group.addButton(self.theme_light)
        card.body.addWidget(self.theme_dark)
        card.body.addWidget(self.theme_light)
        card.body.addWidget(
            note(
                "Тема сохраняется в settings.json и применяется сразу: "
                "окно перерисовывается без перезапуска."
            )
        )
        self.show_unfinished = checkbox(
            "Показывать незавершённые страницы", checked=False
        )
        card.body.addWidget(self.show_unfinished)
        card.body.addWidget(
            note(
                "«Добыча» и «Колонии» построены и покрыты тестами, но скрыты: "
                "у добычи проверены не все режимы, а у колоний в данных нет "
                "тоннажа. Включите, чтобы посмотреть; после перезапуска."
            )
        )
        return card

    def _build_narration(self) -> GlassCard:
        """Narration controls: off by default, voice choice, and pacing.

        The audio itself is pre-generated (ADR-0004), so these settings only
        choose what already exists on disk.  ``available_voices`` is consulted
        so a build without a voice folder does not offer a dead option.
        """
        card = GlassCard()
        card.add_header("Озвучка")
        self.narration_enabled = checkbox(
            "Озвучивать находки голосом", checked=False
        )
        card.body.addWidget(self.narration_enabled)

        self._voice_group = QButtonGroup(self)
        self.narration_voice: dict[str, QRadioButton] = {}
        present = available_voices()
        for key, title in VOICES.items():
            enabled = key in present
            button = _radio(title if enabled else f"{title} — нет в сборке", False)
            button.setEnabled(enabled)
            self._voice_group.addButton(button)
            self.narration_voice[key] = button
            card.body.addWidget(button)

        self.narration_signal_count = checkbox(
            "Сначала называть число сигналов", checked=True
        )
        card.body.addWidget(self.narration_signal_count)

        self.narration_interval = QLineEdit("3.0")
        self.narration_interval.setMaximumWidth(90)
        card.body.addWidget(
            field("Пауза между фразами, с", self.narration_interval)
        )
        card.body.addWidget(
            note(
                "Фразы записаны заранее: в игре ничего не синтезируется, "
                "сеть не нужна. Одно тело — одна фраза; сигналов без "
                "биологии не озвучиваются."
            )
        )
        return card

    def _build_overlay(self) -> GlassCard:
        """The click-through HUD over the game.

        Off by default and described plainly: it draws over the game, and a
        panel nobody asked for is worse than no panel.
        """
        card = GlassCard()
        card.add_header("Оверлей над игрой")
        self.overlay_enabled = checkbox(
            "Показывать панель с найденными телами", checked=False
        )
        card.body.addWidget(self.overlay_enabled)
        self.overlay_follow_game = checkbox(
            "Привязать к окну игры", checked=True
        )
        card.body.addWidget(self.overlay_follow_game)
        self.overlay_max_rows = QLineEdit("8")
        self.overlay_max_rows.setMaximumWidth(90)
        card.body.addWidget(
            field("Строк в панели (1–20)", self.overlay_max_rows)
        )
        card.body.addWidget(
            note(
                "Панель полупрозрачная и не перехватывает мышь: клики проходят "
                "в игру. Показываются только тела, прошедшие проверку "
                "сигнатур; панель скрывается, когда показывать нечего."
            )
        )
        if not overlay_available():
            disabled = note(
                "На этой системе оверлей недоступен: нужен Windows."
            )
            card.body.addWidget(disabled)
            self.overlay_enabled.setEnabled(False)
            self.overlay_follow_game.setEnabled(False)
            self.overlay_max_rows.setEnabled(False)
        return card

    def _build_journal(self) -> GlassCard:
        card = GlassCard()
        card.add_header("Журнал игры")
        self.journal_edit = QLineEdit("")
        self.journal_edit.setPlaceholderText(
            "Пусто — стандартная папка Saved Games"
        )
        browse_button = ghost_button("Обзор…")
        browse_button.clicked.connect(self._browse_journal)
        find_button = ghost_button("Найти автоматически")
        find_button.clicked.connect(self._find_journal)
        journal_row = QWidget()
        row = QHBoxLayout(journal_row)
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(8)
        row.addWidget(self.journal_edit, stretch=1)
        row.addWidget(browse_button)
        row.addWidget(find_button)
        check_button = ghost_button("Проверить")
        check_button.clicked.connect(self._check_journal)
        card.body.addWidget(field("Папка журнала", journal_row))
        card.body.addWidget(action_row(check_button, stretch_before=False))
        self.journal_status = QLabel("")
        self.journal_status.setObjectName("Muted")
        self.journal_status.setWordWrap(True)
        card.body.addWidget(self.journal_status)
        card.body.addWidget(
            note(
                "Пустое поле — стандартное расположение Frontier. OneDrive "
                "может увести папку из профиля, поэтому путь можно задать."
            )
        )
        return card

    def _build_terraform(self) -> GlassCard:
        card = GlassCard()
        card.add_header("Терраформ")
        self.terraform_start_edit = QLineEdit("")
        self.terraform_radius_edit = QLineEdit("")
        self.terraform_radius_edit.setAlignment(Qt.AlignRight)
        self.terraform_limit_edit = QLineEdit("")
        self.terraform_limit_edit.setAlignment(Qt.AlignRight)
        self.terraform_subtype_select = SelectField()
        self.terraform_subtype_select.addItem(_ANY_SUBTYPE, "")
        for subtype in SUBTYPES:
            self.terraform_subtype_select.addItem(subtype, subtype)
        self.terraform_landable_select = SelectField()
        for label, value in LANDABLE_CHOICES:
            self.terraform_landable_select.addItem(label, value)
        self.terraform_arrival_edit = QLineEdit("")
        self.terraform_arrival_edit.setAlignment(Qt.AlignRight)
        self.terraform_arrival_edit.setPlaceholderText("0 — без потолка")

        card.body.addWidget(
            field("Стартовая система", self.terraform_start_edit)
        )
        card.body.addWidget(
            pair(
                field("Радиус поиска", self.terraform_radius_edit, suffix="св. лет"),
                field("Лимит результатов", self.terraform_limit_edit),
            )
        )
        card.body.addWidget(
            field("Подтип тела", self.terraform_subtype_select)
        )
        card.body.addWidget(field("Посадка", self.terraform_landable_select))
        card.body.addWidget(
            field("Прибытие", self.terraform_arrival_edit, suffix="св. с")
        )
        card.body.addWidget(
            note(
                "Радиус 1–500 св. лет, лимит 1–500. Прибытие 0 означает "
                "«без потолка»."
            )
        )
        return card

    def _build_updates(self) -> GlassCard:
        """Version, build, and the two buttons that act on a release.

        The check runs on the window thread: it is one HTTP request and the card
        must stay usable while it answers.  The download is a 52 MB file, so it
        runs off-thread through ``_UpdateWorker``.
        """
        card = GlassCard()
        card.add_header("Обновления")

        self.version_label = body_text("")
        card.body.addWidget(self.version_label)

        self.update_button = ghost_button("Проверить обновления")
        self.download_button = ghost_button("Скачать и установить")
        self.download_button.setEnabled(False)
        card.body.addWidget(action_row(self.update_button, self.download_button))

        self.update_status = note("Проверка ещё не выполнялась.")
        card.body.addWidget(self.update_status)
        #: The previous attempt's helper log.  Hidden until there is something
        #: to say: the swap runs after the app exits, so its verdict only
        #: reaches a human on the next start.
        self.update_previous = note("")
        self.update_previous.setVisible(False)
        card.body.addWidget(self.update_previous)
        self.update_progress = ThinProgress()
        card.body.addWidget(self.update_progress)
        card.body.addWidget(
            note(
                "Новая версия скачивается с GitHub Releases и проверяется по "
                "размеру и SHA256. Приложение закроется, заменит свой файл и "
                "запустится заново."
            )
        )

        self._update_state = UpdateState()
        self._update_worker: _UpdateWorker | None = None
        self._update_check: _UpdateCheck | None = None
        self.update_button.clicked.connect(self._check_updates)
        self.download_button.clicked.connect(self._download_update)
        self._refresh_version_label()
        return card

    # --------------------------------------------------------------- updates

    def _refresh_version_label(self) -> None:
        build = build_stamp()
        self.version_label.setText(
            f"Версия: {__version__}" + (f" · сборка {build}" if build else "")
        )

    def show_previous_update(self, outcome: object) -> None:
        """Put the previous attempt's verdict on the updates card.

        Called by the window once at startup.  A toast disappears; the reason a
        commander's application refused to update should still be readable
        later, so it also lands here.
        """
        if outcome is None or not getattr(outcome, "ran", False):
            return
        message = outcome.message()
        if not message:
            return
        self.update_previous.setText(message)
        self.update_previous.setVisible(True)

    def _check_updates(self) -> None:
        """Start the GitHub request off-thread.

        The answer arrives through ``_update_checked``; this method only flips
        the button and says what is happening, so the window stays responsive
        even when the network takes the full 30 s to fail.
        """
        if self._update_check is not None and self._update_check.isRunning():
            return
        self.update_button.setEnabled(False)
        self.update_status.setText("Спрашиваю GitHub…")
        worker = _UpdateCheck(__version__, build_stamp(), self)
        worker.finished.connect(self._update_checked)
        worker.finished.connect(worker.deleteLater)
        self._update_check = worker
        worker.start()

    def _update_checked(self, state: object) -> None:
        """Render the answer once the worker has it."""
        self._update_check = None
        self._update_state = state
        self.update_button.setEnabled(True)
        self.download_button.setEnabled(
            state.available and state.latest.has_asset
        )
        lines = [state.message]
        if state.latest.published_at:
            lines.append(f"опубликовано: {state.latest.published_at}")
        if state.available and state.checked_at:
            lines.append(f"проверено: {state.checked_at}")
        self.update_status.setText(" · ".join(line for line in lines if line))
        if state.available:
            self.notified.emit(f"Доступна версия {state.latest.tag}")
        else:
            self.notified.emit(state.message)

    def _download_update(self) -> None:
        state = self._update_state
        if not state.available or not state.latest.has_asset:
            self.notified.emit("Сначала проверьте обновления")
            return
        target = updater.current_executable()
        if target is None:
            self.notified.emit(
                "Замена возможна только из собранного EXE, не из исходников"
            )
            return
        self.download_button.setEnabled(False)
        self.update_status.setText("Скачиваю новую версию…")
        self.update_progress.start("Загрузка")

        worker = _UpdateWorker(state.latest, self)
        worker.progressed.connect(self._update_progress)
        worker.finished.connect(self._update_downloaded)
        self._update_worker = worker
        worker.start()

    def _update_progress(self, fraction: float) -> None:
        self.update_progress.set_progress(
            max(0, min(100, int(fraction * 100))), "Загрузка"
        )

    def _update_downloaded(self, path) -> None:
        self.update_progress.stop()
        self._update_worker = None
        if not path:
            self.update_status.setText(
                "Загрузка не удалась или файл не прошёл проверку. "
                "Попробуйте ещё раз."
            )
            self.download_button.setEnabled(True)
            self.notified.emit("Обновление не загружено")
            return
        self.update_status.setText("Файл проверен. Закрываю приложение для замены…")
        helper = updater.schedule_replace(Path(path))
        if helper is None:
            self.update_status.setText(
                "Не удалось запустить замену файла. Новая версия лежит: "
                f"{path}"
            )
            self.notified.emit("Замена файла не запустилась")
            return
        self.graceful_quit()

    def graceful_quit(self) -> None:
        """Hook: the window closes the application so the swap can run."""
        self.notified.emit("Приложение закроется для установки обновления")

    def stop_workers(self) -> None:
        """Stop both update threads before the window goes away.

        A ``QThread`` still running when its parent is destroyed aborts the
        process on some Qt builds and leaves an orphan request on others.  The
        wait is bounded, because a stuck socket must not keep the application
        open: 5 s is longer than a local DNS lookup and shorter than a user's
        patience.
        """
        for worker in (self._update_check, self._update_worker):
            if worker is None or not worker.isRunning():
                continue
            worker.requestInterruption()
            worker.wait(5000)
        self._update_check = None
        self._update_worker = None

    # ------------------------------------------------------------------ state

    def _apply(self, settings: Settings) -> None:
        self._settings = settings
        self.source_api.setChecked(settings.source != _SOURCE_DATABASE)
        self.source_database.setChecked(settings.source == _SOURCE_DATABASE)
        self.database_edit.setText(settings.database_path)
        self.base_url_edit.setText(settings.base_url)
        self.jump_edit.setText(f"{settings.jump_range:g}")
        self.corridor_edit.setText(f"{settings.corridor_ly:g}")
        self.probability_edit.setText(f"{settings.min_probability:g}")
        self.max_systems_edit.setText(str(settings.max_systems))
        self.extended_check.setChecked(settings.extended_atmospheres)
        self.footfall_check.setChecked(settings.require_free_footfall)
        self.spansh_safety_check.setChecked(settings.use_spansh_safety)
        self.require_biology_check.setChecked(settings.require_biology)
        index = self.mode_select.findData(settings.mode)
        self.mode_select.setCurrentIndex(index if index >= 0 else 0)
        self.neutron_start_edit.setText(settings.neutron_start_system)
        self.neutron_end_edit.setText(settings.neutron_end_system)
        self.neutron_jump_edit.setText(f"{settings.neutron_jump_range:g}")
        self.neutron_check.setChecked(settings.neutron_use_neutron)
        objective_index = self.neutron_objective.findData(
            settings.neutron_objective
        )
        self.neutron_objective.setCurrentIndex(
            objective_index if objective_index >= 0 else 0
        )
        self.neutron_efficiency.setText(str(settings.neutron_efficiency))
        self.neutron_injections.setChecked(settings.neutron_use_injections)
        self.narration_enabled.setChecked(settings.narration_enabled)
        chosen = self.narration_voice.get(settings.narration_voice)
        if chosen is not None and chosen.isEnabled():
            chosen.setChecked(True)
        else:
            # The configured voice is not in this build: fall back visibly
            # rather than leaving every radio unchecked.
            for button in self.narration_voice.values():
                if button.isEnabled():
                    button.setChecked(True)
                    break
        self.narration_signal_count.setChecked(settings.narration_signal_count)
        self.show_unfinished.setChecked(settings.show_unfinished_pages)
        self.narration_interval.setText(f"{settings.narration_min_interval:g}")
        self.overlay_enabled.setChecked(settings.overlay_enabled)
        self.overlay_follow_game.setChecked(settings.overlay_follow_game)
        self.overlay_max_rows.setText(str(settings.overlay_max_rows))
        self.colony_start_edit.setText(settings.colonization_start_system)
        self.colony_limit_edit.setText(str(settings.colonization_limit))
        self.colony_hide_check.setChecked(settings.colonization_hide_occupied)
        self.terraform_start_edit.setText(settings.terraform_start_system)
        self.terraform_radius_edit.setText(f"{settings.terraform_radius_ly:g}")
        self.terraform_limit_edit.setText(str(settings.terraform_limit))
        subtype_index = self.terraform_subtype_select.findData(
            settings.terraform_subtype
        )
        self.terraform_subtype_select.setCurrentIndex(
            subtype_index if subtype_index >= 0 else 0
        )
        landable_index = self.terraform_landable_select.findData(
            settings.terraform_landable
        )
        self.terraform_landable_select.setCurrentIndex(
            landable_index if landable_index >= 0 else 0
        )
        self.terraform_arrival_edit.setText(
            f"{settings.terraform_max_arrival_ls:g}"
        )
        self.theme_dark.setChecked(settings.theme != _THEME_LIGHT)
        self.theme_light.setChecked(settings.theme == _THEME_LIGHT)
        self.data_path_edit.setText(str(self.store.directory))
        self.data_path_edit.setCursorPosition(0)
        self._source_changed()
        self._show_warnings()
        self.save_status.setText(f"Загружено: {self.store.path}")

    def theme_state(self) -> dict[str, object]:
        """The editable form, including unsaved text, for a theme rebuild."""
        return {
            "source_database": self.source_database.isChecked(),
            "database": self.database_edit.text(),
            "base_url": self.base_url_edit.text(),
            "jump": self.jump_edit.text(),
            "corridor": self.corridor_edit.text(),
            "probability": self.probability_edit.text(),
            "max_systems": self.max_systems_edit.text(),
            "extended": self.extended_check.isChecked(),
            "mode": self.mode_select.currentData(),
            "neutron_start": self.neutron_start_edit.text(),
            "neutron_end": self.neutron_end_edit.text(),
            "neutron_jump": self.neutron_jump_edit.text(),
            "neutron_use": self.neutron_check.isChecked(),
            "colony_start": self.colony_start_edit.text(),
            "colony_limit": self.colony_limit_edit.text(),
            "colony_hide": self.colony_hide_check.isChecked(),
            "terraform_start": self.terraform_start_edit.text(),
            "terraform_radius": self.terraform_radius_edit.text(),
            "terraform_limit": self.terraform_limit_edit.text(),
            "terraform_subtype": self.terraform_subtype_select.currentData(),
            "terraform_landable": self.terraform_landable_select.currentData(),
            "terraform_arrival": self.terraform_arrival_edit.text(),
            "journal": self.journal_edit.text(),
            "journal_status": self.journal_status.text(),
            "save_status": self.save_status.text(),
            "theme_light": self.theme_light.isChecked(),
        }

    def restore_theme_state(self, state: dict[str, object]) -> None:
        self.source_database.setChecked(bool(state["source_database"]))
        self.source_api.setChecked(not bool(state["source_database"]))
        self.database_edit.setText(str(state["database"]))
        self.base_url_edit.setText(str(state["base_url"]))
        self.jump_edit.setText(str(state["jump"]))
        self.corridor_edit.setText(str(state["corridor"]))
        self.probability_edit.setText(str(state["probability"]))
        self.max_systems_edit.setText(str(state["max_systems"]))
        self.extended_check.setChecked(bool(state["extended"]))
        mode_index = self.mode_select.findData(state["mode"])
        self.mode_select.setCurrentIndex(mode_index if mode_index >= 0 else 0)
        self.neutron_start_edit.setText(str(state["neutron_start"]))
        self.neutron_end_edit.setText(str(state["neutron_end"]))
        self.neutron_jump_edit.setText(str(state["neutron_jump"]))
        self.neutron_check.setChecked(bool(state["neutron_use"]))
        self.colony_start_edit.setText(str(state["colony_start"]))
        self.colony_limit_edit.setText(str(state["colony_limit"]))
        self.colony_hide_check.setChecked(bool(state["colony_hide"]))
        self.terraform_start_edit.setText(str(state["terraform_start"]))
        self.terraform_radius_edit.setText(str(state["terraform_radius"]))
        self.terraform_limit_edit.setText(str(state["terraform_limit"]))
        subtype_index = self.terraform_subtype_select.findData(
            state["terraform_subtype"]
        )
        self.terraform_subtype_select.setCurrentIndex(
            subtype_index if subtype_index >= 0 else 0
        )
        landable_index = self.terraform_landable_select.findData(
            state["terraform_landable"]
        )
        self.terraform_landable_select.setCurrentIndex(
            landable_index if landable_index >= 0 else 0
        )
        self.terraform_arrival_edit.setText(str(state["terraform_arrival"]))
        self.journal_edit.setText(str(state["journal"]))
        self.theme_light.setChecked(bool(state["theme_light"]))
        self.theme_dark.setChecked(not bool(state["theme_light"]))
        self.journal_status.setText(str(state["journal_status"]))
        self.save_status.setText(str(state["save_status"]))
        self._source_changed()

    def _show_warnings(self) -> None:
        warnings = list(self.store.warnings)
        if not warnings:
            self.warning_label.hide()
            return
        self.warning_label.setText("; ".join(warnings))
        self.warning_label.show()

    def _source_changed(self) -> None:
        enabled = self.source_database.isChecked()
        self.database_row.setEnabled(enabled)

    @property
    def settings(self) -> Settings:
        return self._settings

    # ------------------------------------------------------------------ browse

    def _browse_database(self) -> None:
        start = self.database_edit.text().strip() or str(self.store.directory)
        path, _ = QFileDialog.getOpenFileName(
            self,
            "Файл локальной базы",
            start,
            "SQLite (*.sqlite *.sqlite3 *.db);;Все файлы (*)",
        )
        if path:
            self.database_edit.setText(path)

    def _browse_journal(self) -> None:
        start = self.journal_edit.text().strip()
        if not start:
            standard = default_journal_directory()
            start = str(standard) if standard is not None else str(Path.home())
        path = QFileDialog.getExistingDirectory(
            self, "Папка журнала Elite Dangerous", start
        )
        if path:
            self.journal_edit.setText(path)

    def _find_journal(self) -> None:
        """Probe the usual places and keep the first folder with a journal."""
        for candidate in journal_candidates():
            probe = probe_directory(candidate)
            if probe.usable:
                self.journal_edit.setText(probe.directory)
                self._check_journal()
                return
        self.journal_status.setText(
            "Журналы не найдены в стандартных папках — укажите путь вручную"
        )

    def _open_data_directory(self) -> None:
        try:
            path = self.store.ensure_directory()
        except OSError as exc:
            self.notified.emit(f"Не удалось открыть папку данных: {exc}")
            return
        QDesktopServices.openUrl(QUrl.fromLocalFile(str(path)))

    def _check_journal(self) -> None:
        raw = self.journal_edit.text().strip()
        path = Path(raw) if raw else default_journal_directory()
        if path is None:
            self.journal_status.setText(
                "Стандартная папка журнала не определена на этой платформе."
            )
            return
        if not path.is_dir():
            self.journal_status.setText(f"Папка не найдена: {path}")
            return
        files = sorted(path.glob("Journal*.log"))
        latest = latest_journal_file(path)
        if latest is None:
            self.journal_status.setText(
                f"Папка найдена, файлов Journal*.log нет: {path}"
            )
            return
        self.journal_status.setText(
            f"Файлов Journal*.log: {len(files)} · последний: {latest.name}"
        )

    # ------------------------------------------------------------------ save

    def _reload(self) -> None:
        if self._runtime is not None:
            self._apply(self._runtime.reload_settings())
        else:
            self._apply(self.store.load())
        self.notified.emit("Настройки перечитаны с диска")

    def _collect(self) -> Settings | None:
        try:
            jump_range = self._float(
                self.jump_edit,
                "Дистанция прыжка должна быть числом не меньше 1",
                1.0,
            )
            corridor = self._float(
                self.corridor_edit,
                "Коридор должен быть числом не меньше нуля",
                0.0,
            )
            probability = self._float(
                self.probability_edit,
                "Минимальная вероятность должна быть числом от 0 до 1",
                0.0,
                1.0,
            )
            max_systems = self._integer(
                self.max_systems_edit,
                "Максимум систем должен быть целым числом больше нуля",
                1,
            )
            neutron_jump = self._float(
                self.neutron_jump_edit,
                "Дистанция нейтронного прыжка должна быть числом от 1 до 200",
                1.0,
                200.0,
            )
            # Only meaningful for the economical objective, but always parsed:
            # hiding a stale value and then saving it would silently change the
            # route the next time the objective is switched back.
            neutron_efficiency = self._integer(
                self.neutron_efficiency,
                "Экономия топлива должна быть целым числом от 0 до 100",
                0,
                100,
            )
            terraform_radius = self._float(
                self.terraform_radius_edit,
                "Радиус поиска должен быть числом от 1 до 500",
                1.0,
                MAX_RADIUS_LY,
            )
            terraform_limit = self._integer(
                self.terraform_limit_edit,
                (
                    "Лимит результатов должен быть целым числом "
                    f"от 1 до {TERRAFORM_MAX_LIMIT}"
                ),
                1,
                TERRAFORM_MAX_LIMIT,
            )
            terraform_arrival = (
                0.0
                if not self.terraform_arrival_edit.text().strip()
                else self._float(
                    self.terraform_arrival_edit,
                    "Дальность прибытия должна быть числом не меньше нуля",
                    0.0,
                )
            )
            colony_limit = self._integer(
                self.colony_limit_edit,
                (
                    "Лимит колонизации должен быть целым числом "
                    f"от 1 до {COLONY_MAX_LIMIT}"
                ),
                1,
                COLONY_MAX_LIMIT,
            )
        except _Invalid as exc:
            self.notified.emit(str(exc))
            return None

        try:
            narration_interval = self._float(
                self.narration_interval,
                "Пауза между фразами должна быть числом от 0.5 до 30 секунд",
                0.5,
                30.0,
            )
        except _Invalid as exc:
            self.notified.emit(str(exc))
            return None

        try:
            overlay_rows = self._integer(
                self.overlay_max_rows,
                "Число строк оверлея должно быть целым от 1 до 20",
                1,
                20,
            )
        except _Invalid as exc:
            self.notified.emit(str(exc))
            return None

        source = (
            _SOURCE_DATABASE
            if self.source_database.isChecked()
            else _SOURCE_API
        )
        theme = _THEME_LIGHT if self.theme_light.isChecked() else _THEME_DARK
        mode = self.mode_select.currentData()
        subtype = self.terraform_subtype_select.currentData()
        landable = self.terraform_landable_select.currentData()

        return replace(
            self._settings,
            source=source,
            database_path=self.database_edit.text().strip(),
            base_url=self.base_url_edit.text().strip(),
            journal_directory=self.journal_edit.text().strip(),
            jump_range=jump_range,
            corridor_ly=corridor,
            min_probability=probability,
            max_systems=max_systems,
            extended_atmospheres=self.extended_check.isChecked(),
            require_free_footfall=self.footfall_check.isChecked(),
            use_spansh_safety=self.spansh_safety_check.isChecked(),
            require_biology=self.require_biology_check.isChecked(),
            theme=theme,
            mode=str(mode or "stratum"),
            neutron_start_system=self.neutron_start_edit.text().strip(),
            neutron_end_system=self.neutron_end_edit.text().strip(),
            neutron_jump_range=neutron_jump,
            neutron_use_neutron=self.neutron_check.isChecked(),
            neutron_objective=str(
                self.neutron_objective.currentData() or "min_jumps"
            ),
            neutron_efficiency=neutron_efficiency,
            neutron_use_injections=self.neutron_injections.isChecked(),
            terraform_start_system=self.terraform_start_edit.text().strip(),
            terraform_radius_ly=terraform_radius,
            terraform_limit=terraform_limit,
            terraform_subtype=str(subtype or ""),
            terraform_landable=str(landable or "any"),
            terraform_max_arrival_ls=terraform_arrival,
            colonization_start_system=self.colony_start_edit.text().strip(),
            colonization_limit=colony_limit,
            colonization_hide_occupied=self.colony_hide_check.isChecked(),
            narration_enabled=self.narration_enabled.isChecked(),
            narration_voice=_selected_voice(self.narration_voice),
            narration_min_interval=narration_interval,
            narration_signal_count=self.narration_signal_count.isChecked(),
            overlay_enabled=self.overlay_enabled.isChecked(),
            overlay_follow_game=self.overlay_follow_game.isChecked(),
            overlay_max_rows=overlay_rows,
            show_unfinished_pages=self.show_unfinished.isChecked(),
        )

    def _save(self) -> None:
        settings = self._collect()
        if settings is None:
            return
        saved = (
            self._runtime.save_settings(settings)
            if self._runtime is not None
            else self._save_store(settings)
        )
        if not saved:
            return
        self._settings = settings
        self._show_warnings()
        self.save_status.setText(f"Сохранено: {self.store.path}")
        self.notified.emit("Настройки сохранены")
        self.saved.emit(settings)

    def _save_store(self, settings: Settings) -> bool:
        try:
            self.store.save(settings)
        except OSError as exc:
            self.notified.emit(f"Не удалось сохранить настройки: {exc}")
            return False
        return True

    # ----------------------------------------------------------------- helpers

    def _float(
        self,
        edit: QLineEdit,
        message: str,
        minimum: float,
        maximum: float | None = None,
    ) -> float:
        raw = edit.text().strip().replace(",", ".")
        try:
            value = float(raw)
        except ValueError as exc:
            raise _Invalid(message) from exc
        if (
            not math.isfinite(value)
            or value < minimum
            or (maximum is not None and value > maximum)
        ):
            raise _Invalid(message)
        return value

    def _integer(
        self,
        edit: QLineEdit,
        message: str,
        minimum: int,
        maximum: int | None = None,
    ) -> int:
        raw = edit.text().strip()
        try:
            value = int(raw)
        except ValueError as exc:
            raise _Invalid(message) from exc
        if value < minimum or (maximum is not None and value > maximum):
            raise _Invalid(message)
        return value


__all__ = ["SettingsPage"]

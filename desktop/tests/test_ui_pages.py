"""The pages behind the top menu: statistics, settings and the ship card."""

from __future__ import annotations

import json
import threading
import tkinter as tk
from collections.abc import Iterator
from dataclasses import replace
from pathlib import Path
from typing import Any

import pytest

from stratum_desktop import app as app_module
from stratum_desktop import tabs_stats
from stratum_desktop.app import (
    JOURNAL_ASYNC_BYTES,
    STREAM_BLINK_MS,
    STREAM_IDLE_BLINK_MS,
    StratumApp,
)
from stratum_desktop.connectivity import ServiceStatus, default_statuses
from stratum_desktop.feedback import FeedbackStore
from stratum_desktop.journal import (
    JournalReadResult,
    JournalScan,
    JournalSnapshot,
    OrganicScan,
)
from stratum_desktop.settings import Settings, SettingsStore
from stratum_desktop.ships import ship_profile
from stratum_desktop.stats import DayStat, StatsSnapshot
from stratum_desktop.tabs_settings import SettingsTab
from stratum_desktop.tabs_ship import ShipPanel
from stratum_desktop.tabs_stats import StatsTab
from stratum_desktop.theme import get_theme


class FakeTable:
    def __init__(
        self,
        master: Any,
        columns: Any,
        height: int = 200,
        theme: Any = None,
        on_activate: Any = None,
    ) -> None:
        self.rows: list[Any] = []
        self.on_activate = on_activate

    def grid(self, *args: Any, **kwargs: Any) -> None:
        return None

    def render(self, rows: Any) -> None:
        self.rows = list(rows)


class FakeJournalReader:
    """Deterministic stand-in for the incremental journal reader.

    Window tests care about the snapshot's effect, not about reading a real
    ``Saved Games`` folder.  Every new snapshot makes the next probe look
    reloadable, so a forced or ordinary refresh applies it exactly once.
    """

    def __init__(self, snapshot: JournalSnapshot | None = None) -> None:
        self._snapshot = snapshot
        self._dirty = True

    def set_snapshot(self, snapshot: JournalSnapshot | None) -> None:
        self._snapshot = snapshot
        self._dirty = True

    @property
    def snapshot(self) -> JournalSnapshot | None:
        return self._snapshot

    def probe(
        self, directory: Any = None, *, force: bool = False
    ) -> JournalScan:
        snapshot = self._snapshot
        if snapshot is None:
            return JournalScan(reload=force or self._dirty)
        return JournalScan(
            path=snapshot.journal_file,
            size=snapshot.journal_size,
            mtime=snapshot.journal_mtime,
            reload=force or self._dirty,
        )

    def read(
        self, directory: Any = None, *, force: bool = False
    ) -> JournalReadResult:
        self._dirty = False
        return JournalReadResult(
            snapshot=self._snapshot,
            changed=True,
            reloaded=True,
            bytes_read=(
                self._snapshot.journal_size if self._snapshot else 0
            ),
        )


@pytest.fixture()
def root() -> Iterator[tk.Tk]:
    try:
        window = tk.Tk()
    except tk.TclError as exc:
        pytest.skip(f"Tk недоступен: {exc}")
    window.withdraw()
    try:
        yield window
    finally:
        window.destroy()


# --------------------------------------------------------------------------- #
# Statistics page
# --------------------------------------------------------------------------- #


def snapshot(
    *,
    session_finds: int = 3,
    credits_per_stratum: int = 1_000,
    journal_finds: int = 0,
    journal_systems: int = 0,
) -> StatsSnapshot:
    return StatsSnapshot(
        session_finds=session_finds,
        session_systems=2,
        session_started_at="2026-11-17T10:00:00+00:00",
        days=(
            DayStat(day="2026-11-16", finds=1, systems=1, credits=1_000),
            DayStat(day="2026-11-17", finds=3, systems=2, credits=3_000),
        ),
        credits_per_stratum=credits_per_stratum,
        journal_finds=journal_finds,
        journal_systems=journal_systems,
    )


def make_stats(
    root: tk.Tk,
    monkeypatch: pytest.MonkeyPatch,
    calls: dict[str, Any],
) -> StatsTab:
    monkeypatch.setattr(tabs_stats, "ScrollTable", FakeTable)
    return StatsTab(
        root,
        on_refresh=lambda: calls.setdefault("refresh", 0),
        on_new_session=lambda: calls.update(
            session=calls.get("session", 0) + 1
        ),
        on_credits_changed=lambda value: calls.update(credits=value),
    )


def test_stats_page_shows_session_credits_and_days(
    root: tk.Tk, monkeypatch: pytest.MonkeyPatch
) -> None:
    calls: dict[str, Any] = {}
    tab = make_stats(root, monkeypatch, calls)

    tab.set_snapshot(snapshot())

    assert tab.session_finds_var.get() == "3"
    assert tab.session_detail_var.get().startswith("Систем с отчётом: 2")
    assert tab.credits_var.get() == "3 000 кр"
    assert "5" in tab.credits_first_var.get()
    assert tab.per_stratum_var.get() == "1000"
    assert len(tab.days_table.rows) == 2
    assert tab.days_table.rows[0].values["day"] == "17.11.2026"
    assert tab.days_table.rows[0].values["finds"] == "3"
    assert "4 стратумов" in tab.total_var.get()
    assert "4 000 кр" in tab.total_var.get()


def test_stats_page_shows_journal_confirmed_finds(
    root: tk.Tk, monkeypatch: pytest.MonkeyPatch
) -> None:
    calls: dict[str, Any] = {}
    tab = make_stats(root, monkeypatch, calls)

    tab.set_snapshot(snapshot(journal_finds=2, journal_systems=1))

    assert "подтверждено 2 стратумов" in tab.journal_var.get()
    assert "1 систем" in tab.journal_var.get()

    tab.set_snapshot(snapshot())

    assert "пока нет" in tab.journal_var.get()


def test_stats_page_saves_a_new_stratum_price(
    root: tk.Tk, monkeypatch: pytest.MonkeyPatch
) -> None:
    calls: dict[str, Any] = {}
    tab = make_stats(root, monkeypatch, calls)
    tab.set_snapshot(snapshot())
    tab.per_stratum_var.set("4 000")

    tab._save_credits()

    assert calls["credits"] == 4_000


def test_stats_page_refuses_a_bad_price_without_calling_out(
    root: tk.Tk, monkeypatch: pytest.MonkeyPatch
) -> None:
    calls: dict[str, Any] = {}
    tab = make_stats(root, monkeypatch, calls)
    tab.set_snapshot(snapshot())
    tab.per_stratum_var.set("дорого")

    errors: list[str] = []
    monkeypatch.setattr(
        tabs_stats.messagebox,
        "showerror",
        lambda _title, message, **kwargs: errors.append(message),
    )

    tab._save_credits()

    assert "credits" not in calls
    assert errors and "целым" in errors[0]


def test_a_new_session_asks_only_when_there_is_something_to_lose(
    root: tk.Tk, monkeypatch: pytest.MonkeyPatch
) -> None:
    calls: dict[str, Any] = {}
    tab = make_stats(root, monkeypatch, calls)
    tab.set_snapshot(snapshot(session_finds=0))
    asked: list[str] = []
    monkeypatch.setattr(
        tabs_stats.messagebox,
        "askyesno",
        lambda _title, message, **kwargs: asked.append(message) or True,
    )

    tab._confirm_new_session()
    assert calls["session"] == 1
    assert asked == []

    calls.clear()
    tab.set_snapshot(snapshot(session_finds=2))
    tab._confirm_new_session()
    assert asked and calls["session"] == 1


# --------------------------------------------------------------------------- #
# Settings download button
# --------------------------------------------------------------------------- #


def make_settings(root: tk.Tk, calls: dict[str, Any]) -> SettingsTab:
    return SettingsTab(
        root,
        on_browse_database=lambda: None,
        on_import_dump=lambda: None,
        on_open_data_directory=lambda: None,
        on_save=lambda: None,
        data_directory=str(Path.cwd()),
        on_download_database=lambda: calls.setdefault("download", 0),
        on_cancel_download=lambda: calls.setdefault("cancel", 0),
    )


def test_download_is_offered_only_before_a_database_is_chosen(
    root: tk.Tk,
) -> None:
    tab = make_settings(root, {})

    assert str(tab._download_button["state"]) == "normal"

    tab.database_var.set("C:/data/galaxy.db")

    assert str(tab._download_button["state"]) == "disabled"

    tab.database_var.set("")

    assert str(tab._download_button["state"]) == "normal"


def test_download_cancel_button_follows_busy_state(root: tk.Tk) -> None:
    tab = make_settings(root, {})

    assert str(tab._cancel_download_button["state"]) == "disabled"

    tab.set_busy(True, downloading=True)
    assert str(tab._cancel_download_button["state"]) == "normal"
    assert str(tab._download_button["state"]) == "disabled"

    tab.set_busy(False)
    assert str(tab._cancel_download_button["state"]) == "disabled"


def test_settings_carry_the_journal_folder_through_the_form(root: tk.Tk) -> None:
    tab = make_settings(root, {})
    folder = r"D:\Saved Games\Frontier Developments\Elite Dangerous"

    tab.journal_var.set(folder)
    assert tab.collect(Settings()).journal_directory == folder

    tab.apply(Settings(journal_directory="C:/Journals"))

    assert tab.journal_var.get() == "C:/Journals"


def test_settings_carry_the_extended_atmospheres_flag(root: tk.Tk) -> None:
    tab = make_settings(root, {})

    tab.extended_var.set(True)
    assert tab.collect(Settings()).extended_atmospheres is True

    tab.apply(Settings(extended_atmospheres=False))
    assert tab.extended_var.get() is False


def test_journal_buttons_call_their_handlers(root: tk.Tk) -> None:
    calls: list[str] = []
    tab = SettingsTab(
        root,
        on_browse_database=lambda: None,
        on_import_dump=lambda: None,
        on_open_data_directory=lambda: None,
        on_save=lambda: None,
        data_directory=str(Path.cwd()),
        on_browse_journal=lambda: calls.append("browse"),
        on_find_journal=lambda: calls.append("find"),
        on_check_journal=lambda: calls.append("check"),
    )

    tab._browse_journal()
    tab._find_journal()
    tab._check_journal()

    assert calls == ["browse", "find", "check"]


# --------------------------------------------------------------------------- #
# Ship card
# --------------------------------------------------------------------------- #


def test_ship_card_shows_the_profile_and_the_next_leg(root: tk.Tk) -> None:
    calls: list[str] = []
    panel = ShipPanel(
        root,
        theme=get_theme("dark"),
        on_reload=lambda: calls.append("reload"),
        on_pick=lambda key: calls.append(key),
    )
    from stratum_desktop.ships import ShipContext

    profile = ship_profile("CobraMkIII")
    panel.set_context(
        ShipContext(
            profile=profile,
            custom_name="Long Shot",
            system="Synuefe XX-X",
            jump_range=28.4,
            fuel=12.5,
            fuel_capacity=32.0,
            next_leg_ly=17.2,
            source="Из журнала Elite Dangerous",
        )
    )
    root.update()

    assert panel.ship_var.get() == "Cobra Mk III"
    assert panel.custom_var.get() == "Long Shot"
    assert panel.system_var.get() == "Synuefe XX-X"
    assert panel.jump_var.get() == "28.4 св. лет"
    assert panel.fuel_var.get() == "12.5 / 32.0 т"
    assert panel.next_var.get() == "17.2 св. лет"
    assert len(panel.canvas.find_all()) == 4 + len(profile.details)

    panel._reload()
    assert calls == ["reload"]

    panel.destroy()


# --------------------------------------------------------------------------- #
# App menu
# --------------------------------------------------------------------------- #


def fake_service_checker(
    *,
    api_url: str,
    downloads_url: str,
    timeout: float = 6.0,
    **_kwargs: object,
) -> tuple[ServiceStatus, ...]:
    """Never touch the network in a UI test."""
    return default_statuses(api_url=api_url, downloads_url=downloads_url)


def test_the_menu_hosts_every_page_and_route_stays_home(
    root: tk.Tk, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.setenv("STRATUM_DATA_DIR", str(tmp_path))
    app = StratumApp(
        root,
        service_checker=fake_service_checker,
        journal_reader=FakeJournalReader(),
    )

    assert set(app._pages) == {
        "route",
        "neutron",
        "terraform",
        "colonization",
        "stats",
        "settings",
        "training",
    }
    assert not hasattr(app, "notebook")
    assert app.current_page == "route"

    for name in (
        "stats",
        "settings",
        "training",
        "terraform",
        "colonization",
        "neutron",
        "route",
    ):
        app.show_page(name)
        assert app.current_page == name

    menu = app._sections_menu
    assert menu.heading == "Система"
    assert menu.labels == (
        "Маршрут",
        "Нейтронный маршрут",
        "Терраформируемые",
        "Колонизация",
        "Статистика",
        "Обучение",
        "Настройки",
        "Выход",
    )
    assert not hasattr(app, "_menu_button")
    assert app._brand_label.winfo_manager() != ""
    # The visible hamburger is gone, but the keyboard path to the same menu
    # has to stay usable.
    assert "<Key-F10>" in app.root.bind()

    # The ship card lives on the route page: one screen, no separate window.
    assert app.route_tab.ship_panel.ship_var.get() == "Неизвестный корабль"
    assert app.route_tab.ship_panel.winfo_manager() != ""


def test_choosing_a_mode_saves_it_and_opens_its_page(
    root: tk.Tk, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.setenv("STRATUM_DATA_DIR", str(tmp_path))
    app = StratumApp(
        root,
        service_checker=fake_service_checker,
        journal_reader=FakeJournalReader(),
    )

    app.settings_tab.mode_var.set("neutron")
    app.settings_tab._mode_selected()

    assert app.current_page == "neutron"
    assert app.settings_store.load().mode == "neutron"
    assert app.neutron_tab.winfo_manager() != ""

    app.settings_tab.mode_var.set("terraform")
    app.settings_tab._mode_selected()

    assert app.current_page == "terraform"
    assert app.settings_store.load().mode == "terraform"


def test_switching_to_a_placeholder_shows_it_in_the_page_host(
    root: tk.Tk, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.setenv("STRATUM_DATA_DIR", str(tmp_path))
    app = StratumApp(
        root,
        service_checker=fake_service_checker,
        journal_reader=FakeJournalReader(),
    )

    app.show_page("terraform")
    assert app.terraform_tab.winfo_manager() != ""
    assert app.route_tab.winfo_manager() == ""

    app.show_page("colonization")
    assert app.colonization_tab.winfo_manager() != ""
    assert app.terraform_tab.winfo_manager() == ""


def test_the_neutron_form_values_override_the_settings_defaults(
    root: tk.Tk, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.setenv("STRATUM_DATA_DIR", str(tmp_path))
    app = StratumApp(
        root,
        service_checker=fake_service_checker,
        journal_reader=FakeJournalReader(),
    )
    app.show_page("neutron")
    app.neutron_tab.start_var.set("Sol")
    app.neutron_tab.end_var.set("Colonia")
    app.neutron_tab.jump_var.set("62,5")
    app.neutron_tab.neutron_var.set(False)

    settings = app._collect_settings()

    assert settings.neutron_start_system == "Sol"
    assert settings.neutron_end_system == "Colonia"
    assert settings.neutron_jump_range == pytest.approx(62.5)
    assert settings.neutron_use_neutron is False

    app.show_page("route")
    app.neutron_tab.jump_var.set("не число")

    # A typo on the neutron screen must not stop a Stratum calculation.
    assert app._collect_settings().neutron_jump_range == pytest.approx(20.0)


def test_busy_disables_the_neutron_calculate_button(
    root: tk.Tk, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.setenv("STRATUM_DATA_DIR", str(tmp_path))
    app = StratumApp(
        root,
        service_checker=fake_service_checker,
        journal_reader=FakeJournalReader(),
    )

    app._set_busy(True)
    assert str(app.neutron_tab._calculate_button["state"]) == "disabled"

    app._set_busy(False)
    assert str(app.neutron_tab._calculate_button["state"]) == "normal"


def test_the_saved_mode_chooses_the_startup_page(
    root: tk.Tk, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.setenv("STRATUM_DATA_DIR", str(tmp_path))
    SettingsStore(tmp_path).save(Settings(mode="neutron"))

    app = StratumApp(
        root,
        service_checker=fake_service_checker,
        journal_reader=FakeJournalReader(),
    )

    assert app.current_page == "neutron"
    assert app.neutron_tab.winfo_manager() != ""


def test_a_neutron_error_does_not_touch_the_stratum_table(
    root: tk.Tk, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.setenv("STRATUM_DATA_DIR", str(tmp_path))
    app = StratumApp(
        root,
        service_checker=fake_service_checker,
        journal_reader=FakeJournalReader(),
    )
    cleared: list[str] = []
    shown: list[str] = []
    monkeypatch.setattr(
        app.route_tab,
        "clear_results",
        lambda text: cleared.append(text),
    )
    monkeypatch.setattr(
        app_module.messagebox,
        "showerror",
        lambda _title, message, **kwargs: shown.append(str(message)),
    )

    app._busy = True
    app._queue.put(("neutron_error", "Spansh недоступен"))
    app._drain_queue()

    assert cleared == []
    assert shown == ["Spansh недоступен"]
    assert "Ошибка" in app.neutron_tab.status_var.get()
    assert app._busy is False


def test_the_stream_pill_is_green_and_pulses_faster_while_reading(
    root: tk.Tk, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.setenv("STRATUM_DATA_DIR", str(tmp_path))
    app = StratumApp(
        root,
        service_checker=fake_service_checker,
        journal_reader=FakeJournalReader(),
    )

    assert app.stream_pill is not None
    assert app.stream_pill._text == "OnStream"
    assert app.stream_pill._online is False
    assert app.stream_pill._blink_ms == STREAM_IDLE_BLINK_MS

    app._set_stream_status(True, reading=True)

    assert app.stream_pill._online is True
    assert app.stream_pill._blink_ms == STREAM_BLINK_MS
    assert app._stream_idle_id is not None

    app._stream_idle()

    assert app.stream_pill._blink_ms == STREAM_IDLE_BLINK_MS

    # Reading is an activity even before the first snapshot: fast pulse, but
    # the colour still tells the truth (offline until data arrives).
    app._set_stream_status(False, reading=True)
    assert app.stream_pill._online is False
    assert app.stream_pill._blink_ms == STREAM_BLINK_MS
    app._stream_idle()

    app._set_stream_status(False)

    assert app.stream_pill._online is False


def test_the_stream_pill_is_restored_after_a_theme_rebuild(
    root: tk.Tk, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.setenv("STRATUM_DATA_DIR", str(tmp_path))
    loaded = JournalSnapshot(
        ship="PythonMkII",
        system="Brestla",
        system_id64=123456,
        journal_file="C:/fake/Journal.2026-11-17T100000.01.log",
        journal_size=100,
        journal_mtime=1.0,
    )
    app = StratumApp(
        root,
        service_checker=fake_service_checker,
        journal_reader=FakeJournalReader(loaded),
    )
    first = app.stream_pill
    assert first is not None
    assert first._online is True
    assert first._blink_ms == STREAM_BLINK_MS

    app._rebuild_ui()

    assert app.stream_pill is not first
    assert app.stream_pill is not None
    assert app.stream_pill._online is True
    assert app.stream_pill._blink_ms == STREAM_BLINK_MS

    # Closing the window cancels the same hold timer.
    assert app._stream_idle_id is not None
    app._cancel_stream_hold()
    assert app._stream_idle_id is None


def test_a_changed_journal_feeds_feedback_jsonl(
    root: tk.Tk, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    data_dir = tmp_path / "data"
    monkeypatch.setenv("STRATUM_DATA_DIR", str(data_dir))
    journal = tmp_path / "Journal.2026-11-18T120000.01.log"
    journal.write_text(
        "\n".join(
            [
                json.dumps(
                    {
                        "event": "Location",
                        "timestamp": "2026-11-18T12:03:00Z",
                        "SystemAddress": 123456,
                        "StarSystem": "Brestla",
                    }
                ),
                json.dumps(
                    {
                        "event": "Scan",
                        "timestamp": "2026-11-18T12:04:00Z",
                        "SystemAddress": 123456,
                        "BodyName": "Brestla A 4",
                        "BodyID": 4,
                    }
                ),
            ]
        )
        + "\n",
        encoding="utf-8",
    )
    before = journal.read_bytes()
    loaded = JournalSnapshot(
        system="Brestla",
        system_id64=123456,
        journal_file=str(journal),
        journal_size=journal.stat().st_size,
        journal_mtime=journal.stat().st_mtime,
    )

    StratumApp(
        root,
        service_checker=fake_service_checker,
        journal_reader=FakeJournalReader(loaded),
    )

    path = data_dir / "feedback.jsonl"
    assert path.exists()
    history = FeedbackStore(path).load()
    assert len(history.visits) == 1
    assert history.visits[0].bodies[0].scanned is True
    assert journal.read_bytes() == before


def test_a_large_journal_read_runs_off_the_window_thread(
    root: tk.Tk, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.setenv("STRATUM_DATA_DIR", str(tmp_path))
    loaded = JournalSnapshot(
        ship="PythonMkII",
        system="Brestla",
        system_id64=123456,
        journal_file="C:/fake/Journal.2026-11-17T100000.01.log",
        journal_size=100,
        journal_mtime=1.0,
    )

    class SlowReader:
        """First read is instant; an armed read is large and blocks."""

        def __init__(self) -> None:
            self.armed = False
            self.snapshot = loaded
            self.started = threading.Event()
            self.release = threading.Event()
            self.thread_name = ""

        def probe(self, directory: Any = None, *, force: bool = False) -> JournalScan:
            return JournalScan(
                path=loaded.journal_file,
                size=JOURNAL_ASYNC_BYTES + 1 if self.armed else 100,
                mtime=loaded.journal_mtime,
                reload=force or self.armed,
            )

        def read(
            self, directory: Any = None, *, force: bool = False
        ) -> JournalReadResult:
            if not self.armed:
                return JournalReadResult(
                    snapshot=loaded, changed=True, reloaded=force
                )
            self.thread_name = threading.current_thread().name
            self.started.set()
            assert self.release.wait(timeout=5)
            return JournalReadResult(
                snapshot=self.snapshot,
                changed=True,
                reloaded=True,
                bytes_read=self.snapshot.journal_size,
            )

    reader = SlowReader()
    app = StratumApp(
        root,
        service_checker=fake_service_checker,
        journal_reader=reader,  # type: ignore[arg-type]
    )
    monkeypatch.setattr(app, "_journal_directory", lambda: tmp_path)
    app._stream_idle()

    assert app.stream_pill is not None
    assert app.stream_pill._online is True
    assert app.stream_pill._blink_ms == STREAM_IDLE_BLINK_MS

    # A 1 MiB+ reload must leave the window thread immediately.
    reader.armed = True
    app._refresh_journal(force=True)

    assert reader.started.wait(timeout=5)
    assert reader.thread_name != threading.main_thread().name
    assert app._journal_reading is True
    # Existing data keeps the lamp green; an active read uses the fast pulse.
    assert app.stream_pill._online is True
    assert app.stream_pill._blink_ms == STREAM_BLINK_MS
    # The fast pulse must last for the whole parse, not expire after 1.2 s.
    assert app._stream_idle_id is None

    reader.release.set()
    kind, payload = app._queue.get(timeout=5)
    assert kind == "journal"
    result, reapply, force = payload
    app._apply_journal_result(result, reapply=reapply, force=force)

    assert app._journal_reading is False
    assert app._journal_snapshot is not None
    assert app.stream_pill._online is True
    assert app.stream_pill._blink_ms == STREAM_BLINK_MS
    assert app._stream_idle_id is not None
    app._stream_idle()
    assert app.stream_pill._blink_ms == STREAM_IDLE_BLINK_MS


def test_the_loaded_ship_fills_the_route_jump_range(
    root: tk.Tk, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.setenv("STRATUM_DATA_DIR", str(tmp_path))
    loaded = JournalSnapshot(
        ship="PythonMkII",
        system="Brestla",
        system_id64=123456,
        max_jump_range=17.925301,
        journal_file="C:/fake/Journal.2026-11-17T100000.01.log",
        journal_size=100,
        journal_mtime=1.0,
    )
    app = StratumApp(
        root,
        service_checker=fake_service_checker,
        journal_reader=FakeJournalReader(loaded),
    )

    assert app.route_tab.jump_range() == pytest.approx(17.925301)
    assert app._collect_settings().jump_range == pytest.approx(17.925301)
    assert app.route_tab.ship_panel.jump_var.get() == "17.9 св. лет"


def test_a_manual_jump_range_survives_a_poll_of_the_same_ship(
    root: tk.Tk, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.setenv("STRATUM_DATA_DIR", str(tmp_path))
    loaded = JournalSnapshot(
        ship="PythonMkII",
        system="Brestla",
        system_id64=123456,
        max_jump_range=17.925301,
        journal_file="C:/fake/Journal.2026-11-17T100000.01.log",
        journal_size=100,
        journal_mtime=1.0,
    )
    reader = FakeJournalReader(loaded)
    app = StratumApp(
        root,
        service_checker=fake_service_checker,
        journal_reader=reader,
    )
    app.route_tab.set_jump_range(25.0)

    updated = replace(
        loaded,
        updated_at="2026-11-17T10:05:00Z",
        journal_size=200,
    )
    reader.set_snapshot(updated)

    app._refresh_journal()

    assert app.route_tab.jump_range() == pytest.approx(25.0)

    # The explicit "from journal" action is allowed to replace the override.
    app._refresh_journal(force=True)

    assert app.route_tab.jump_range() == pytest.approx(17.925301)


def test_the_status_window_reports_the_local_database(
    root: tk.Tk, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.setenv("STRATUM_DATA_DIR", str(tmp_path))
    database = tmp_path / "spansh.db"
    database.write_bytes(b"SQLite format 3\x00" + b"\x00" * 64)

    app = StratumApp(
        root,
        service_checker=fake_service_checker,
        journal_reader=FakeJournalReader(),
    )

    assert app._database_for_check() == database
    app._refresh_database_status()
    row = app._service_statuses[-1]
    assert row.key == "local_database"
    assert row.ok
    assert row.state_text == "Найдена"


def checked_services(*, frontier_ok: bool) -> tuple[ServiceStatus, ...]:
    return tuple(
        ServiceStatus(
            item.key,
            item.title,
            item.url,
            True,
            item.key != "frontier_api" or frontier_ok,
            "HTTP 200" if item.key != "frontier_api" or frontier_ok else "HTTP 503",
            item.ok_text,
            item.bad_text,
        )
        for item in default_statuses()
    )


def test_a_sustained_frontier_outage_raises_one_notice(
    root: tk.Tk, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.setenv("STRATUM_DATA_DIR", str(tmp_path))
    app = StratumApp(
        root,
        service_checker=fake_service_checker,
        journal_reader=FakeJournalReader(),
    )
    notices: list[tuple[str, str]] = []
    monkeypatch.setattr(
        app_module.messagebox,
        "showwarning",
        lambda title, text, **_kwargs: notices.append((title, text)),
    )
    now = [100.0]
    monkeypatch.setattr(app_module.time, "monotonic", lambda: now[0])

    app._apply_service_statuses(checked_services(frontier_ok=False))
    assert notices == []

    now[0] = 160.0
    app._apply_service_statuses(checked_services(frontier_ok=False))
    assert notices == []

    now[0] = 220.0
    app._apply_service_statuses(checked_services(frontier_ok=False))
    assert len(notices) == 1
    assert notices[0][0] == "Серверы Frontier"
    assert "временно недоступны" in notices[0][1]

    # The notice is one-shot until the signal recovers.
    now[0] = 400.0
    app._apply_service_statuses(checked_services(frontier_ok=False))
    assert len(notices) == 1

    app._apply_service_statuses(checked_services(frontier_ok=True))
    assert not app._frontier_monitor.notified
    app._cancel_service_monitor()


def test_app_applies_journal_confirmations_without_double_counting(
    root: tk.Tk, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.setenv("STRATUM_DATA_DIR", str(tmp_path))
    scan = OrganicScan(
        system_name="Synuefe XX-X",
        system_id64=123456,
        body_name="Synuefe XX-X 4 a",
        body_id=12,
        genus="$Codex_Ent_Stratum_Genus_Name;",
        species="$Codex_Ent_Stratum_07_Name;",
        timestamp="2026-11-17T10:10:00Z",
    )
    snapshot = JournalSnapshot(
        ship="AspExplorer",
        system="Synuefe XX-X",
        system_id64=123456,
        organic=(scan,),
        journal_file="C:/fake/Journal.2026-11-17T100000.01.log",
        journal_size=100,
        journal_mtime=1.0,
    )
    app = StratumApp(
        root,
        service_checker=fake_service_checker,
        journal_reader=FakeJournalReader(snapshot),
    )

    assert app.stream_pill is not None
    assert app.stream_pill._online is True
    assert app.stream_pill._blink_ms == STREAM_BLINK_MS
    assert "Stratum Tectonicas: 1" in app.route_tab.journal_var.get()
    assert scan.key in app.stats_store.state.confirmed
    observations = app.observations.load()
    assert len(observations) == 1
    assert observations[0].scorer_kind == "journal"
    assert observations[0].found == 1
    assert observations[0].confirmed_bodies == ["Synuefe XX-X 4 a"]

    app._refresh_journal(force=True)

    assert len(app.stats_store.state.confirmed) == 1
    assert len(app.observations.load()) == 1

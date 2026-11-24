"""The service-status window: one line per endpoint and a check button."""

from __future__ import annotations

from collections.abc import Iterator
from typing import Any

import pytest
import tkinter as tk

from stratum_desktop.connectivity import ServiceStatus, default_statuses
from stratum_desktop.services_window import ServicesWindow
from stratum_desktop.theme import get_theme
from stratum_desktop.widgets import RoundedFrame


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


def checked(ok: bool) -> tuple[ServiceStatus, ...]:
    return tuple(
        ServiceStatus(
            item.key,
            item.title,
            item.url,
            True,
            ok,
            "HTTP 200" if ok else "HTTP 503",
            item.ok_text,
            item.bad_text,
        )
        for item in default_statuses()
    )


def make_window(
    root: tk.Tk,
    *,
    statuses: tuple[ServiceStatus, ...] | None = None,
    online: bool = False,
    source: str = "api",
    on_check: Any = None,
) -> ServicesWindow:
    calls: list[str] = []

    def check() -> None:
        calls.append("check")

    window = ServicesWindow(
        root,
        theme=get_theme("dark"),
        statuses=statuses or default_statuses(),
        online=online,
        source=source,
        on_check=check if on_check is None else on_check,
    )
    window.calls = calls  # type: ignore[attr-defined]
    return window


def test_rows_name_every_service_and_show_their_endpoint(root: tk.Tk) -> None:
    window = make_window(root)
    assert set(window._rows) == {
        "spansh_api",
        "spansh_downloads",
        "inara_api",
        "edsm_api",
        "frontier_api",
        "local_database",
    }
    state, detail = window._rows["spansh_api"]
    assert str(state.cget("text")) == "Не проверялся"
    assert "https://spansh.co.uk/api" in str(detail.cget("text"))
    state, detail = window._rows["inara_api"]
    assert str(state.cget("text")) == "Не проверялся"
    assert "https://inara.cz/api/v1" in str(detail.cget("text"))
    state, detail = window._rows["frontier_api"]
    assert str(state.cget("text")) == "Не проверялся"
    assert "https://api.orerve.net" in str(detail.cget("text"))
    window.destroy()


def test_the_database_row_has_no_endpoint_before_it_is_checked(
    root: tk.Tk,
) -> None:
    window = make_window(root)
    state, detail = window._rows["local_database"]
    assert str(state.cget("text")) == "Не проверялся"
    assert str(detail.cget("text")) == "Не проверялся"
    window.destroy()


def test_each_service_gets_its_own_framed_panel(root: tk.Tk) -> None:
    window = make_window(root)
    theme = get_theme("dark")

    assert set(window._panels) == {
        "spansh_api",
        "spansh_downloads",
        "inara_api",
        "edsm_api",
        "frontier_api",
        "local_database",
    }
    panels = list(window._panels.values())
    assert len({id(panel) for panel in panels}) == len(panels)
    for panel in panels:
        assert isinstance(panel, RoundedFrame)
        # The edge follows the menu rows and the input fields, not the grey
        # divider that used to separate the services inside one card.
        assert panel._outline == theme.field_border_fg
    window.destroy()


def test_api_mode_says_internet_is_needed(root: tk.Tk) -> None:
    window = make_window(root, source="api")
    assert "Spansh API" in window._mode_var.get()
    assert "интернет" in window._mode_var.get()


def test_database_mode_explains_the_offline_pill(root: tk.Tk) -> None:
    window = make_window(root, source="database")
    assert "локальная база SQLite" in window._mode_var.get()
    assert "Offline" in window._mode_var.get()


def test_check_button_asks_the_owner_to_run_a_check(root: tk.Tk) -> None:
    window = make_window(root)
    window._check()
    assert window.calls == ["check"]
    window.destroy()


def test_the_service_window_is_partly_see_through(root: tk.Tk) -> None:
    window = make_window(root)
    try:
        assert float(window.attributes("-alpha")) == pytest.approx(0.95)
    finally:
        window.destroy()


def test_set_state_colours_each_row_and_updates_the_pill(root: tk.Tk) -> None:
    window = make_window(root)
    window.set_state(
        checked(True),
        online=True,
        checking=False,
        source="api",
    )
    for key, (state, _detail) in window._rows.items():
        if key == "local_database":
            expected = "Найдена"
        elif key == "frontier_api":
            expected = "Доступны"
        else:
            expected = "Доступен"
        assert str(state.cget("text")) == expected
        assert str(state.cget("foreground")) == get_theme("dark").status_ok_fg

    window.set_state(
        checked(False),
        online=False,
        checking=False,
        source="api",
    )
    for key, (state, _detail) in window._rows.items():
        if key == "local_database":
            expected = "Не найдена"
        elif key == "frontier_api":
            expected = "Недоступны"
        else:
            expected = "Недоступен"
        assert str(state.cget("text")) == expected
        assert str(state.cget("foreground")) == get_theme("dark").status_off_fg
    window.destroy()

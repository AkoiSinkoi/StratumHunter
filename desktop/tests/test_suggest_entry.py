"""The completion popup: debounce, stale answers, arrows, Enter and Escape.

The widget is driven directly, without a galaxy, so these tests describe the
keyboard contract the commander relies on more than any data source.
"""

from __future__ import annotations

import time
import tkinter as tk
from collections.abc import Iterator
from types import SimpleNamespace

import pytest

from stratum_desktop.theme import get_theme
from stratum_desktop.widgets import SuggestEntry, apply_styles


@pytest.fixture()
def root() -> Iterator[tk.Tk]:
    try:
        window = tk.Tk()
    except tk.TclError as exc:  # no display, e.g. a bare CI runner
        pytest.skip(f"Tk недоступен: {exc}")
    window.withdraw()
    apply_styles(window, get_theme("dark"))
    try:
        yield window
    finally:
        window.destroy()


@pytest.fixture()
def widget(root: tk.Tk) -> tuple[SuggestEntry, tk.StringVar, list[str]]:
    variable = tk.StringVar()
    queries: list[str] = []
    entry = SuggestEntry(
        root,
        textvariable=variable,
        theme=get_theme("dark"),
        on_query=lambda text, _ticket: queries.append(text),
        delay=1,
    )
    entry.pack()
    return entry, variable, queries


def _wait(root: tk.Tk, seconds: float = 0.2) -> None:
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        root.update()
        time.sleep(0.005)


def _type(root: tk.Tk, entry: SuggestEntry, text: str) -> int:
    entry.delete(0, "end")
    entry.insert(0, text)
    # Windows Tk refuses event_generate for a bare keysym, so the handler is
    # called with the one field it reads.  Real typing delivers the same shape.
    entry._on_key_release(SimpleNamespace(keysym="a"))
    _wait(root)
    return entry._ticket


def test_typing_asks_for_the_current_prefix(root: tk.Tk, widget) -> None:
    entry, _variable, queries = widget
    _type(root, entry, "Al")

    assert queries == ["Al"]


def test_a_single_character_is_not_enough(root: tk.Tk, widget) -> None:
    entry, _variable, queries = widget
    _type(root, entry, "A")

    assert queries == []


def test_a_stale_answer_does_not_open_the_list(root: tk.Tk, widget) -> None:
    entry, _variable, _queries = widget
    ticket = _type(root, entry, "So")

    entry.deliver(ticket - 1, ["Solaris"])

    assert not entry.is_open


def test_the_answer_opens_a_list_of_names(root: tk.Tk, widget) -> None:
    entry, _variable, _queries = widget
    ticket = _type(root, entry, "So")

    entry.deliver(ticket, ["Sol", "Solaris", "Solati"])

    assert entry.is_open
    assert entry.names == ("Sol", "Solaris", "Solati")


def test_duplicate_and_empty_names_are_dropped(root: tk.Tk, widget) -> None:
    entry, _variable, _queries = widget
    ticket = _type(root, entry, "So")

    entry.deliver(ticket, ["Sol", "Sol", "", "Solaris"])

    assert entry.names == ("Sol", "Solaris")


def test_down_and_enter_fill_the_field(root: tk.Tk, widget) -> None:
    entry, variable, _queries = widget
    ticket = _type(root, entry, "Al")
    entry.deliver(ticket, ["Alpha", "Alphabet"])

    assert entry._on_down(None) == "break"
    assert entry._on_return(None) == "break"

    assert variable.get() == "Alphabet"
    assert not entry.is_open


def test_enter_without_moving_takes_the_first_name(root: tk.Tk, widget) -> None:
    entry, variable, _queries = widget
    ticket = _type(root, entry, "So")
    entry.deliver(ticket, ["Sol", "Solaris"])

    entry._on_return(None)

    assert variable.get() == "Sol"


def test_escape_closes_the_list_without_changing_the_field(
    root: tk.Tk, widget
) -> None:
    entry, variable, _queries = widget
    ticket = _type(root, entry, "So")
    entry.deliver(ticket, ["Sol", "Solaris"])

    assert entry._on_escape(None) == "break"

    assert not entry.is_open
    assert variable.get() == "So"


def test_a_click_on_a_row_fills_the_field(root: tk.Tk, widget) -> None:
    entry, variable, _queries = widget
    ticket = _type(root, entry, "So")
    entry.deliver(ticket, ["Sol", "Solaris"])

    listbox = entry._listbox
    assert listbox is not None
    entry._on_pick(SimpleNamespace(y=2))

    assert variable.get() == "Sol"
    assert not entry.is_open


# --------------------------------------------------------------------------- #
# The field must answer even when there is nothing to offer
# --------------------------------------------------------------------------- #


def test_a_slow_lookup_says_it_is_looking(root: tk.Tk, widget) -> None:
    entry, _variable, _queries = widget
    _type(root, entry, "So")
    _wait(root, 0.4)

    assert entry.is_open
    assert entry.names == ()
    assert entry._listbox is not None
    assert entry._listbox.get(0) == "Ищу…"


def test_an_answer_replaces_the_waiting_note(root: tk.Tk, widget) -> None:
    entry, _variable, _queries = widget
    ticket = _type(root, entry, "So")
    _wait(root, 0.4)

    entry.deliver(ticket, ["Sol"])

    assert entry.names == ("Sol",)
    assert entry._listbox is not None
    assert entry._listbox.get(0) == "Sol"


def test_an_empty_answer_says_nothing_was_found(root: tk.Tk, widget) -> None:
    entry, _variable, _queries = widget
    ticket = _type(root, entry, "Qq")

    entry.deliver(ticket, [])

    assert entry.is_open
    assert entry.names == ()
    assert entry._listbox is not None
    assert entry._listbox.get(0) == "Ничего не найдено"


def test_the_status_line_is_never_inserted_into_the_field(
    root: tk.Tk, widget
) -> None:
    entry, variable, _queries = widget
    ticket = _type(root, entry, "Qq")
    entry.deliver(ticket, [])

    assert entry._on_return(None) == "break"
    assert variable.get() == "Qq"
    assert not entry.is_open

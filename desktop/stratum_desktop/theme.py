"""Colour palettes: a light one and a warm charcoal dashboard palette.

The dark theme follows the live status board: warm charcoal surfaces, cream
body text and orange accents.  It is not "invert the light one": separate
surfaces are close enough to read as one board but far enough apart to separate
cards, rows and highlights, and the ratio is checkable by
:func:`contrast_ratio` (the tests assert WCAG AA for body text).

Every colour the application paints is named here.  Widgets never hardcode a
hex value, so switching the theme is a matter of rebuilding the window with a
different :class:`Theme`.
"""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True, slots=True)
class Theme:
    """Everything the widgets need to paint themselves."""

    name: str
    title: str
    window_bg: str
    panel_bg: str
    cell_bg: str
    row_bg: str
    row_alt_bg: str
    row_highlight_bg: str
    header_bg: str
    canvas_bg: str
    text_fg: str
    muted_fg: str
    accent_fg: str
    entry_bg: str
    entry_fg: str
    insert_fg: str
    selection_bg: str
    button_bg: str
    button_active_bg: str
    border_fg: str


LIGHT = Theme(
    name="light",
    title="Светлая",
    window_bg="#f2f2f2",
    panel_bg="#fafafa",
    cell_bg="#ffffff",
    row_bg="#ffffff",
    row_alt_bg="#f7f5f1",
    row_highlight_bg="#fdf0d5",
    header_bg="#f0ebe4",
    canvas_bg="#ffffff",
    text_fg="#1e1e1e",
    muted_fg="#555555",
    accent_fg="#a04a00",
    entry_bg="#ffffff",
    entry_fg="#1e1e1e",
    insert_fg="#1e1e1e",
    selection_bg="#bcdcff",
    button_bg="#e9e9e9",
    button_active_bg="#dcdcdc",
    border_fg="#c4c4c4",
)

#: Warm charcoal with orange accents, matching ``index.html``: a near-black
#: window, a slightly lighter panel for cards, a warmer header for tables and
#: an orange highlight for selected rows.  ``accent_fg`` is the bright orange
#: used for headings, numbers and progress; ``text_fg`` is cream body text;
#: ``muted_fg`` is the dimmed caption.  All three keep at least 4.5:1 against
#: every surface a label can land on.
DARK = Theme(
    name="dark",
    title="Тёмная",
    window_bg="#14110f",
    panel_bg="#1e1916",
    cell_bg="#1e1916",
    row_bg="#1e1916",
    row_alt_bg="#241d18",
    row_highlight_bg="#33240f",
    header_bg="#26201c",
    canvas_bg="#14110f",
    text_fg="#f3e7dc",
    muted_fg="#b9a493",
    accent_fg="#ffb066",
    entry_bg="#26201c",
    entry_fg="#ffd7a8",
    insert_fg="#ffb066",
    selection_bg="#4a3418",
    button_bg="#26201c",
    button_active_bg="#33261e",
    border_fg="#3a2e26",
)

THEMES: dict[str, Theme] = {theme.name: theme for theme in (LIGHT, DARK)}
#: The app opens in the dark orange-on-charcoal palette; the light one is a
#: setting for daylight screens.
DEFAULT_THEME = DARK.name


def get_theme(name: str | None) -> Theme:
    """Return the named theme, falling back to the default one."""
    if not name:
        return THEMES[DEFAULT_THEME]
    return THEMES.get(str(name).strip().casefold(), THEMES[DEFAULT_THEME])


def is_theme_name(name: object) -> bool:
    return isinstance(name, str) and name.strip().casefold() in THEMES


def _channel(value: str) -> float:
    raw = int(value, 16) / 255.0
    if raw <= 0.03928:
        return raw / 12.92
    return float(((raw + 0.055) / 1.055) ** 2.4)


def luminance(colour: str) -> float:
    """Relative luminance of ``#rrggbb``, per WCAG."""
    text = colour.strip().lstrip("#")
    if len(text) != 6:
        raise ValueError(f"Ожидался цвет #rrggbb, получено {colour!r}")
    red, green, blue = text[0:2], text[2:4], text[4:6]
    return (
        0.2126 * _channel(red)
        + 0.7152 * _channel(green)
        + 0.0722 * _channel(blue)
    )


def contrast_ratio(first: str, second: str) -> float:
    """Contrast ratio between two colours, between 1.0 and 21.0."""
    low, high = sorted((luminance(first), luminance(second)))
    return (high + 0.05) / (low + 0.05)


__all__ = [
    "DARK",
    "DEFAULT_THEME",
    "LIGHT",
    "THEMES",
    "Theme",
    "contrast_ratio",
    "get_theme",
    "is_theme_name",
    "luminance",
]

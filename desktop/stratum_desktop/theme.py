"""Colour palettes: a light one and a read-through dark one with orange text.

The dark theme is not "invert the light one": orange on near-black is only
readable if the orange is bright and the background is truly dark, so the
palette is chosen for contrast and the ratio is checkable by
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
    row_highlight_bg: str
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
    row_highlight_bg="#fdf0d5",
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

#: Orange on charcoal.  ``accent_fg`` is the brighter orange used for headings
#: and numbers, ``text_fg`` the body orange, ``muted_fg`` the dimmed one -- all
#: three keep a contrast ratio of at least 4.5:1 against ``cell_bg``.
DARK = Theme(
    name="dark",
    title="Тёмная",
    window_bg="#101010",
    panel_bg="#181818",
    cell_bg="#161616",
    row_bg="#1a1a1a",
    row_highlight_bg="#33240f",
    canvas_bg="#121212",
    text_fg="#ffa657",
    muted_fg="#c08a5e",
    accent_fg="#ffbe7a",
    entry_bg="#242424",
    entry_fg="#ffd7a8",
    insert_fg="#ffbe7a",
    selection_bg="#4a3418",
    button_bg="#232323",
    button_active_bg="#2e2e2e",
    border_fg="#3a3a3a",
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

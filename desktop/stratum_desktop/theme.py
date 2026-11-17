"""Colour palettes: a light one and a near-black dashboard palette.

The dark theme follows the reference board: a near-black window that opens into
a deep blue glow at the top-right and bottom-left corners, soft cool body text
and bright green headings and outlines.  It is not "invert the light one":
separate surfaces are close enough to read as one board but far enough apart to
separate cards, rows and highlights, and the ratio is checkable by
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
    #: The page backdrop is a V-shaped diagonal blend: ``gradient_center_bg``
    #: runs from the top-left to the bottom-right corner, and
    #: ``gradient_corner_bg`` glows in the other two corners.
    gradient_center_bg: str
    gradient_corner_bg: str
    panel_bg: str
    #: Cards carry their own, slightly lighter diagonal blend.
    panel_start_bg: str
    panel_end_bg: str
    cell_bg: str
    row_bg: str
    row_alt_bg: str
    row_highlight_bg: str
    header_bg: str
    canvas_bg: str
    text_fg: str
    muted_fg: str
    accent_fg: str
    progress_track_bg: str
    progress_start_fg: str
    progress_end_fg: str
    entry_bg: str
    entry_fg: str
    insert_fg: str
    selection_bg: str
    button_bg: str
    button_active_bg: str
    border_fg: str
    #: Input fields carry the accent, not the grey panel border: the outline is
    #: part of the orange visual language and must not read as a white OS edge.
    field_border_fg: str
    field_focus_fg: str
    status_ok_fg: str
    status_ok_dim_fg: str
    status_off_fg: str
    status_off_dim_fg: str


LIGHT = Theme(
    name="light",
    title="Светлая",
    window_bg="#f2f4f7",
    gradient_center_bg="#fafbfd",
    gradient_corner_bg="#dfe9f4",
    panel_bg="#fafafa",
    panel_start_bg="#fdfdfe",
    panel_end_bg="#f3f6f9",
    cell_bg="#ffffff",
    row_bg="#ffffff",
    row_alt_bg="#f7f5f1",
    row_highlight_bg="#fdf0d5",
    header_bg="#f0ebe4",
    canvas_bg="#ffffff",
    text_fg="#1e1e1e",
    muted_fg="#555555",
    accent_fg="#a04a00",
    progress_track_bg="#e8e2da",
    progress_start_fg="#a04a00",
    progress_end_fg="#d9812a",
    entry_bg="#ffffff",
    entry_fg="#1e1e1e",
    insert_fg="#1e1e1e",
    selection_bg="#bcdcff",
    button_bg="#e9e9e9",
    button_active_bg="#dcdcdc",
    border_fg="#c4c4c4",
    #: On a white panel a warm outline reads as a hard orange line, so the
    #: light theme switches to a calm blue edge; the dark theme keeps the
    #: green that belongs to the terminal palette.
    field_border_fg="#9db4d0",
    field_focus_fg="#4a7ab5",
    status_ok_fg="#1f7a3a",
    status_ok_dim_fg="#a9d8b4",
    status_off_fg="#b32d2d",
    status_off_dim_fg="#e6a8a8",
)

#: Near-black with a blue corner glow and bright green headings and outlines,
#: matching the reference screenshot.  ``accent_fg`` is the bright green used
#: for headings, numbers and table captions; ``text_fg`` is a soft cool body
#: text; ``muted_fg`` is the dimmed caption.  All three keep at least 4.5:1
#: against every surface a label can land on.  The backdrop is not one flat
#: ramp: it is near-black along the top-left -- bottom-right diagonal and deep
#: blue in the other two corners, so the page opens up like the reference
#: without turning into a pattern behind the cards.
DARK = Theme(
    name="dark",
    title="Тёмная",
    window_bg="#080d13",
    gradient_center_bg="#05070a",
    gradient_corner_bg="#123a63",
    panel_bg="#0e1720",
    panel_start_bg="#0c1319",
    panel_end_bg="#111b24",
    cell_bg="#0e1720",
    row_bg="#0e1720",
    row_alt_bg="#131d28",
    row_highlight_bg="#143523",
    header_bg="#16212e",
    canvas_bg="#080d13",
    text_fg="#dfe9f2",
    muted_fg="#93a9bd",
    accent_fg="#46ff85",
    progress_track_bg="#33261e",
    progress_start_fg="#ff8b3e",
    progress_end_fg="#ffb066",
    entry_bg="#111b24",
    entry_fg="#d9ffdf",
    insert_fg="#46ff85",
    selection_bg="#1f4a2e",
    button_bg="#111b24",
    button_active_bg="#182634",
    border_fg="#24313f",
    field_border_fg="#3fdc73",
    field_focus_fg="#8affb4",
    status_ok_fg="#58e07a",
    status_ok_dim_fg="#204a2c",
    status_off_fg="#ff6b6b",
    status_off_dim_fg="#5c2b2b",
)

THEMES: dict[str, Theme] = {theme.name: theme for theme in (LIGHT, DARK)}
#: The app opens in the dark green-on-black palette; the light one is a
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

"""Colour palettes: a flat light board and a deep navy dashboard.

The dark theme follows the reference dashboard: a near-black window that opens
into an indigo glow in the upper-left and a neutral gray glow in the lower-right,
soft cool body text and vivid blue headings and outlines.  It is not "invert the
light one": separate surfaces are close enough to read as one board but far
enough apart to separate cards, rows and highlights, and the ratio is checkable
by :func:`contrast_ratio` (the tests assert WCAG AA for body text).

The light theme keeps the same cards, rail and spacing but drops the shared
glow entirely: a calm flat surface sits behind the panels instead.

Every colour the application paints is named here.  Widgets never hardcode a
hex value, so switching the theme is a matter of rebuilding the window with a
different :class:`Theme`.
"""

from __future__ import annotations

from dataclasses import dataclass

#: The dashboard uses a geometric display face for headings and numbers and the
#: regular Windows UI face for prose.  Both are checked against the installed
#: fonts at paint time only through Tk's normal fallback, so the app still opens
#: on a machine without Bahnschrift.
FONT_FAMILY = "Segoe UI"
DISPLAY_FONT_FAMILY = "Bahnschrift"
MONO_FONT_FAMILY = "Consolas"


@dataclass(frozen=True, slots=True)
class Theme:
    """Everything the widgets need to paint themselves."""

    name: str
    title: str
    window_bg: str
    #: The page backdrop is a V-shaped diagonal blend: ``gradient_center_bg``
    #: runs from the top-left to the bottom-right corner, ``gradient_corner_bg``
    #: glows in the top-left corner and ``gradient_warm_bg`` in the bottom-right
    #: one.  On the light theme all three are the flat window colour.
    gradient_center_bg: str
    gradient_corner_bg: str
    gradient_warm_bg: str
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
    #: part of the blue visual language and must not read as a white OS edge.
    field_border_fg: str
    field_focus_fg: str
    status_ok_fg: str
    status_ok_dim_fg: str
    status_off_fg: str
    status_off_dim_fg: str


LIGHT = Theme(
    name="light",
    title="Светлая",
    window_bg="#f4f6fb",
    #: No shared glow on white: the same board, cards and rail sit on one calm
    #: flat surface.  Keeping the three stops equal is what makes the painted
    #: backdrop indistinguishable from the window colour.
    gradient_center_bg="#f4f6fb",
    gradient_corner_bg="#f4f6fb",
    gradient_warm_bg="#f4f6fb",
    panel_bg="#ffffff",
    panel_start_bg="#ffffff",
    panel_end_bg="#f7f9fc",
    cell_bg="#ffffff",
    row_bg="#ffffff",
    row_alt_bg="#f6f8fc",
    row_highlight_bg="#e8f0ff",
    header_bg="#eef2f9",
    canvas_bg="#ffffff",
    text_fg="#172033",
    muted_fg="#56657c",
    accent_fg="#245fc4",
    progress_track_bg="#e6ecf7",
    progress_start_fg="#2f6bd6",
    progress_end_fg="#7c3aed",
    entry_bg="#ffffff",
    entry_fg="#172033",
    insert_fg="#245fc4",
    selection_bg="#bcd7ff",
    button_bg="#eef2f9",
    button_active_bg="#e1e8f5",
    border_fg="#d3dbe8",
    #: On a white panel a saturated outline reads as a hard, painted line, so
    #: the light theme switches to a calm blue edge; the dark theme keeps the
    #: luminous blue of the reference dashboard.
    field_border_fg="#8aa8d8",
    field_focus_fg="#2f6bd6",
    status_ok_fg="#1f7a3a",
    status_ok_dim_fg="#a9d8b4",
    status_off_fg="#b32d2d",
    status_off_dim_fg="#e6a8a8",
)

#: Deep navy with an indigo upper-left glow and a neutral gray lower-right one,
#: matching the reference dashboard.  ``accent_fg`` is the vivid blue used for
#: headings, numbers and table captions; ``text_fg`` is a soft cool body text;
#: ``muted_fg`` is the dimmed caption.  All three keep at least 4.5:1 against
#: every surface a label can land on.  The backdrop keeps a near-black
#: diagonal core and opens into the two glows instead of turning into a pattern
#: behind the cards.
DARK = Theme(
    name="dark",
    title="Тёмная",
    window_bg="#05070d",
    gradient_center_bg="#03050a",
    gradient_corner_bg="#20265e",
    gradient_warm_bg="#2f2f35",
    panel_bg="#0b1220",
    panel_start_bg="#0e1830",
    panel_end_bg="#08101f",
    cell_bg="#0b1220",
    row_bg="#0b1220",
    row_alt_bg="#101b2e",
    row_highlight_bg="#14264a",
    header_bg="#111e36",
    canvas_bg="#05070d",
    text_fg="#eef4ff",
    muted_fg="#93a4c1",
    accent_fg="#6aa8ff",
    progress_track_bg="#17233d",
    progress_start_fg="#3b82f6",
    progress_end_fg="#8b5cf6",
    entry_bg="#0c1526",
    entry_fg="#eef4ff",
    insert_fg="#6aa8ff",
    selection_bg="#24418a",
    button_bg="#101b33",
    button_active_bg="#1a2b4d",
    border_fg="#22345a",
    field_border_fg="#4d8dff",
    field_focus_fg="#8ab8ff",
    status_ok_fg="#3ddc97",
    status_ok_dim_fg="#1e4a3a",
    status_off_fg="#ff6b6b",
    status_off_dim_fg="#5c2b2b",
)

THEMES: dict[str, Theme] = {theme.name: theme for theme in (LIGHT, DARK)}
#: The app opens in the dark dashboard palette; the light one is a setting for
#: daylight screens.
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
    "DISPLAY_FONT_FAMILY",
    "FONT_FAMILY",
    "LIGHT",
    "MONO_FONT_FAMILY",
    "THEMES",
    "Theme",
    "contrast_ratio",
    "get_theme",
    "is_theme_name",
    "luminance",
]

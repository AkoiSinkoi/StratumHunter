"""The palettes: readability is a property, not an opinion.

The dark theme exists so the orange text is comfortable to read for a long
session, and "comfortable" has a number: WCAG AA wants 4.5:1 for body text.
These tests fail if a future palette tweak makes a table unreadable.
"""

from __future__ import annotations

import pytest

from stratum_desktop.theme import (
    DARK,
    DEFAULT_THEME,
    LIGHT,
    THEMES,
    contrast_ratio,
    get_theme,
    is_theme_name,
    luminance,
)

#: Surfaces a piece of text can end up on.
DARK_SURFACES = (
    DARK.cell_bg,
    DARK.window_bg,
    DARK.panel_bg,
    DARK.row_bg,
    DARK.row_alt_bg,
    DARK.row_highlight_bg,
    DARK.header_bg,
    DARK.canvas_bg,
)


def test_black_on_white_is_the_wcag_maximum() -> None:
    assert contrast_ratio("#000000", "#ffffff") == pytest.approx(21.0, abs=0.01)


def test_contrast_is_symmetric() -> None:
    assert contrast_ratio(DARK.text_fg, DARK.cell_bg) == pytest.approx(
        contrast_ratio(DARK.cell_bg, DARK.text_fg)
    )


@pytest.mark.parametrize("surface", DARK_SURFACES)
def test_dark_body_text_is_aa_on_every_surface(surface: str) -> None:
    assert contrast_ratio(DARK.text_fg, surface) >= 4.5


@pytest.mark.parametrize("surface", DARK_SURFACES)
def test_dark_secondary_text_stays_readable(surface: str) -> None:
    assert contrast_ratio(DARK.muted_fg, surface) >= 4.5


@pytest.mark.parametrize("surface", DARK_SURFACES)
def test_dark_accent_text_is_readable(surface: str) -> None:
    assert contrast_ratio(DARK.accent_fg, surface) >= 4.5


def test_dark_entry_text_is_readable() -> None:
    assert contrast_ratio(DARK.entry_fg, DARK.entry_bg) >= 4.5
    assert contrast_ratio(DARK.insert_fg, DARK.entry_bg) >= 3.0


def test_light_theme_is_readable_too() -> None:
    for surface in (LIGHT.cell_bg, LIGHT.window_bg, LIGHT.panel_bg):
        assert contrast_ratio(LIGHT.text_fg, surface) >= 4.5
        assert contrast_ratio(LIGHT.muted_fg, surface) >= 4.5
    assert contrast_ratio(LIGHT.accent_fg, LIGHT.cell_bg) >= 4.5


def test_dark_background_is_actually_dark() -> None:
    assert luminance(DARK.window_bg) < 0.02
    assert luminance(DARK.cell_bg) < 0.02
    assert luminance(DARK.window_bg) < luminance(DARK.text_fg)


def test_dark_surfaces_are_warm_charcoal_not_neutral_grey() -> None:
    # The live board's background is warm: red > green > blue on every panel.
    # A neutral grey would still pass contrast, but it would not be the same
    # visual language as the dashboard.
    for surface in (
        DARK.window_bg,
        DARK.panel_bg,
        DARK.header_bg,
        DARK.row_alt_bg,
        DARK.row_highlight_bg,
    ):
        text = surface.lstrip("#")
        red, green, blue = (int(text[index : index + 2], 16) for index in (0, 2, 4))
        assert red > green > blue, surface


def test_table_stripes_and_cards_are_visible_but_quiet() -> None:
    assert contrast_ratio(DARK.row_alt_bg, DARK.row_bg) > 1.02
    assert contrast_ratio(DARK.panel_bg, DARK.window_bg) > 1.05
    assert contrast_ratio(DARK.header_bg, DARK.row_bg) > 1.05


def test_orange_text_is_actually_warm() -> None:
    # Red channel dominates in a readable orange; a grey "orange" would be a
    # palette bug even when the contrast ratio is fine.
    text = DARK.text_fg.lstrip("#")
    red, green, blue = (int(text[index : index + 2], 16) for index in (0, 2, 4))
    assert red > green > blue


def test_themes_are_registered_by_name() -> None:
    assert THEMES["dark"] is DARK
    assert THEMES["light"] is LIGHT
    assert DEFAULT_THEME in THEMES


def test_unknown_theme_falls_back_to_the_default() -> None:
    assert get_theme("neon") is THEMES[DEFAULT_THEME]
    assert get_theme(None) is THEMES[DEFAULT_THEME]
    assert get_theme("  ") is THEMES[DEFAULT_THEME]


def test_the_default_theme_is_dark() -> None:
    # The commander reads this in a dark cockpit; light is the opt-in.
    assert DEFAULT_THEME == "dark"
    assert get_theme(None) is DARK


def test_theme_lookup_ignores_case_and_spaces() -> None:
    assert get_theme(" DARK ") is DARK


def test_is_theme_name_accepts_only_known_strings() -> None:
    assert is_theme_name("dark")
    assert is_theme_name(" LIGHT ")
    assert not is_theme_name("neon")
    assert not is_theme_name(None)
    assert not is_theme_name(3)


def test_luminance_rejects_a_bad_colour() -> None:
    with pytest.raises(ValueError):
        luminance("orange")
    with pytest.raises(ValueError):
        luminance("#fff")

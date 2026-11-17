"""The palettes: readability is a property, not an opinion.

The dark theme exists so the screen is comfortable to read for a long session,
and "comfortable" has a number: WCAG AA wants 4.5:1 for body text.  These tests
fail if a future palette tweak makes a table unreadable, or turns the blue
corner glow of the reference board back into a flat grey ramp.
"""

from __future__ import annotations

import pytest

from stratum_desktop.theme import (
    DARK,
    DEFAULT_THEME,
    LIGHT,
    THEMES,
    Theme,
    contrast_ratio,
    get_theme,
    is_theme_name,
    luminance,
)

#: Surfaces a piece of text can end up on.
DARK_SURFACES = (
    DARK.cell_bg,
    DARK.window_bg,
    DARK.gradient_center_bg,
    DARK.gradient_corner_bg,
    DARK.panel_bg,
    DARK.panel_start_bg,
    DARK.panel_end_bg,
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
    # The glow is the brightest the backdrop ever gets, so it has to stay dark
    # enough for the green headings to read against it.
    assert luminance(DARK.gradient_corner_bg) < 0.10
    assert luminance(DARK.gradient_center_bg) < luminance(DARK.gradient_corner_bg)
    assert luminance(DARK.window_bg) < luminance(DARK.text_fg)


def test_background_gradients_are_visible_but_subtle() -> None:
    # The reference board runs black along one diagonal and opens into a blue
    # glow in the other two corners: visible, but not a pattern behind cards.
    for theme in (DARK, LIGHT):
        backdrop = contrast_ratio(
            theme.gradient_center_bg, theme.gradient_corner_bg
        )
        cards = contrast_ratio(theme.panel_start_bg, theme.panel_end_bg)
        if theme.name == "dark":
            assert 1.30 < backdrop < 2.20, theme.name
        else:
            # On white a strong glow reads as a stain, so the light palette
            # keeps the same shape with a much shallower ramp.
            assert 1.05 < backdrop < 1.60, theme.name
        assert 1.01 < cards < 1.25, theme.name


def test_dark_backdrop_glows_blue_in_the_corners() -> None:
    # Blue is the brightest channel both in the glow and along the dark
    # diagonal, which is what gives the board its cold sci-fi cast.
    for surface in (DARK.gradient_center_bg, DARK.gradient_corner_bg):
        text = surface.lstrip("#")
        red, green, blue = (int(text[index : index + 2], 16) for index in (0, 2, 4))
        assert blue > green > red, surface


def test_dark_surfaces_are_cool_tinted_not_neutral_grey() -> None:
    # The board is blue-black, not green-black: the green belongs to headings
    # and outlines, so surfaces only carry the faint blue cast of the backdrop.
    for surface in (
        DARK.window_bg,
        DARK.panel_bg,
        DARK.panel_start_bg,
        DARK.panel_end_bg,
        DARK.cell_bg,
        DARK.row_bg,
        DARK.row_alt_bg,
        DARK.header_bg,
        DARK.canvas_bg,
    ):
        text = surface.lstrip("#")
        red, green, blue = (int(text[index : index + 2], 16) for index in (0, 2, 4))
        assert blue >= green >= red, surface
        assert blue > red, surface


def test_table_stripes_and_cards_are_visible_but_quiet() -> None:
    assert contrast_ratio(DARK.row_alt_bg, DARK.row_bg) > 1.02
    assert contrast_ratio(DARK.panel_bg, DARK.window_bg) > 1.05
    assert contrast_ratio(DARK.header_bg, DARK.row_bg) > 1.05


def test_dark_headings_and_outlines_are_bright_green() -> None:
    # The user asked for green headings and outlines on the dark board; body
    # text stays a cool near-white so long paragraphs do not vibrate.
    for colour in (DARK.accent_fg, DARK.field_border_fg, DARK.field_focus_fg):
        text = colour.lstrip("#")
        red, green, blue = (int(text[index : index + 2], 16) for index in (0, 2, 4))
        assert green > red and green > blue, colour
    text = DARK.text_fg.lstrip("#")
    red, green, blue = (int(text[index : index + 2], 16) for index in (0, 2, 4))
    assert blue >= green >= red, DARK.text_fg


@pytest.mark.parametrize("theme", (DARK, LIGHT))
def test_fields_have_a_coloured_edge_not_a_grey_one(theme: Theme) -> None:
    # The white outline of the default ttk field is what the field must not
    # look like: each theme keeps its own hue instead of a grey edge.  The
    # terminal palette uses green; on white a warm line reads too hard, so
    # the light palette takes a calm blue instead.
    assert theme.field_border_fg != theme.border_fg
    text = theme.field_border_fg.lstrip("#")
    red, green, blue = (int(text[index : index + 2], 16) for index in (0, 2, 4))
    if theme.name == "light":
        assert blue > green > red, theme.field_border_fg
    else:
        assert green > red and green > blue, theme.field_border_fg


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

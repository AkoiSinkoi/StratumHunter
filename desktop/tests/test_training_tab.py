from __future__ import annotations

from collections.abc import Iterator

import pytest
import tkinter as tk

from stratum_desktop.labeling import (
    LABEL_POSITIVE,
    SURPRISE_UNEXPECTED_POSITIVE,
    Surprise,
)
from stratum_desktop.reviews import RESOLUTION_MODEL_ERROR, RESOLUTION_STALE_DATA
from stratum_desktop.tabs_training import TrainingTab
from stratum_desktop.widgets import GradientCanvas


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


def surprise() -> Surprise:
    return Surprise(
        kind=SURPRISE_UNEXPECTED_POSITIVE,
        system_id64=42,
        system_name="Test 42",
        body_name="A 1",
        label=LABEL_POSITIVE,
        predicted=0.1,
        rank=1,
        reason="прогноз 10%, цель найдена",
        evidence=("органическая проба: Stratum Tectonicas",),
        visit_ids=("visit-42",),
    )


def tab(root: tk.Tk, applied: list[int], resolved: list[tuple[str, str]]) -> TrainingTab:
    return TrainingTab(
        root,
        on_refresh=lambda: None,
        on_reset=lambda: None,
        on_rollback=lambda: None,
        on_open_observations=lambda: None,
        on_apply=lambda: applied.append(1),
        on_resolve=lambda item, code: resolved.append((item.body_name, code)),
    )


def test_apply_is_disabled_until_a_candidate_is_ready(root: tk.Tk) -> None:
    applied: list[int] = []
    resolved: list[tuple[str, str]] = []
    page = tab(root, applied, resolved)
    try:
        assert str(page.apply_button.cget("state")) == "disabled"

        page.set_learning(summary="Кандидат готов", ready=True)
        assert str(page.apply_button.cget("state")) == "normal"
        page.apply_button.invoke()
        assert applied == [1]

        page.set_learning(summary="Нет кандидата", ready=False)
        assert str(page.apply_button.cget("state")) == "disabled"
    finally:
        page.destroy()


def test_a_selected_contradiction_sends_its_resolution(root: tk.Tk) -> None:
    applied: list[int] = []
    resolved: list[tuple[str, str]] = []
    page = tab(root, applied, resolved)
    item = surprise()
    try:
        page.set_review(
            [item],
            {item.key: RESOLUTION_STALE_DATA},
        )

        rows = page.review_table._rows
        assert len(rows) == 1
        assert rows[0].values["body"] == "A 1"
        assert rows[0].values["resolution"] == "устаревшие данные"
        assert rows[0].highlight
        assert page.selected_surprise() is item

        page._resolve_selected(RESOLUTION_MODEL_ERROR)
        assert resolved == [("A 1", RESOLUTION_MODEL_ERROR)]
    finally:
        page.destroy()


def test_an_empty_review_disables_the_buttons(root: tk.Tk) -> None:
    applied: list[int] = []
    resolved: list[tuple[str, str]] = []
    page = tab(root, applied, resolved)
    try:
        page.set_review([])
        assert page.selected_surprise() is None
        assert all(
            str(button.cget("state")) == "disabled"
            for button in page._resolution_buttons
        )
        assert "Противоречий нет" in page.review_hint_var.get()
    finally:
        page.destroy()


def test_the_training_page_paints_the_shared_backdrop(root: tk.Tk) -> None:
    # The page used to paint the glow only behind its header, so the gradient
    # drifted away as soon as the page scrolled.  The whole page now owns the
    # same window-aligned backdrop as the other tabs.
    page = tab(root, [], [])
    try:
        backdrops = [
            child
            for child in page.winfo_children()
            if isinstance(child, GradientCanvas)
        ]
        assert backdrops, "TrainingTab must place a GradientCanvas on the page"
        info = backdrops[0].place_info()
        assert info["relwidth"] == "1"
        assert info["relheight"] == "1"
        assert backdrops[0]._window_aligned is True
    finally:
        page.destroy()


def test_the_training_switch_reports_its_new_state(root: tk.Tk) -> None:
    switched: list[bool] = []
    page = TrainingTab(
        root,
        on_refresh=lambda: None,
        on_reset=lambda: None,
        on_rollback=lambda: None,
        on_open_observations=lambda: None,
        on_training_mode=switched.append,
        training_mode=False,
    )
    try:
        assert page.training_mode is False
        page.training_check.invoke()
        assert page.training_mode is True
        assert switched == [True]
        page.set_training_mode(False)
        assert page.training_mode is False
    finally:
        page.destroy()


def test_the_ips_switch_reports_its_new_state(root: tk.Tk) -> None:
    switched: list[bool] = []
    page = TrainingTab(
        root,
        on_refresh=lambda: None,
        on_reset=lambda: None,
        on_rollback=lambda: None,
        on_open_observations=lambda: None,
        on_ips_weighting=switched.append,
        ips_weighting=False,
    )
    try:
        assert page.ips_weighting is False
        page.ips_check.invoke()
        assert page.ips_weighting is True
        assert switched == [True]
        page.set_ips_weighting(False)
        assert page.ips_weighting is False
        page.set_ips_status("IPS не применяется: нужно ≥20 меток")
        assert "≥20" in page.ips_hint_var.get()
    finally:
        page.destroy()


def test_the_bias_tab_shows_the_report_it_is_given(root: tk.Tk) -> None:
    page = tab(root, [], [])
    try:
        page.set_bias("предложено 3\nразмечено 2", summary="Смещение")
        assert page.bias_summary_var.get() == "Смещение"
        assert "размечено 2" in page.bias_text.get("1.0", "end")
    finally:
        page.destroy()
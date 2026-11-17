"""Statistics: what counts as a find, how days merge, and what credits mean.

The two sources are deliberately different -- ``observations.jsonl`` is
last-write-wins training history, ``stats.json`` is a session counter -- so the
tests pin both rules down instead of assuming one number for both.
"""

from __future__ import annotations

import json
from datetime import date
from pathlib import Path

import pytest

from stratum_desktop.learning import SystemObservation
from stratum_desktop.stats import (
    CREDITS_PER_STRATUM,
    FIRST_DISCOVERY_MULTIPLIER,
    RETENTION_DAYS,
    Confirmation,
    StatsSnapshot,
    StatsState,
    StatsStore,
    daily_totals,
    day_of,
    earned_credits,
    format_credits,
    observation_key,
)


def confirmation(
    key: str,
    system: int,
    at: str = "2026-11-17T10:00:00+00:00",
    name: str = "",
) -> Confirmation:
    return Confirmation(
        key=key,
        system_id64=system,
        system_name=name or f"System {system}",
        observed_at=at,
    )


def observation(
    system_id: int,
    found: int,
    observed_at: str,
    name: str = "",
) -> SystemObservation:
    return SystemObservation(
        system_id64=system_id,
        system_name=name or f"System {system_id}",
        found=found,
        observed_at=observed_at,
    )


# --------------------------------------------------------------------------- #
# Money
# --------------------------------------------------------------------------- #


def test_credits_multiply_and_never_go_negative() -> None:
    assert earned_credits(3) == 3 * CREDITS_PER_STRATUM
    assert earned_credits(0) == 0
    assert earned_credits(-4) == 0
    assert earned_credits(2, 1_000) == 2_000


def test_credits_are_formatted_with_thin_spaces() -> None:
    assert format_credits(CREDITS_PER_STRATUM) == "3 435 000 кр"
    assert format_credits(0) == "0 кр"
    assert format_credits(-10) == "0 кр"


def test_the_first_discovery_bonus_is_a_separate_total() -> None:
    snapshot = StatsSnapshot(
        session_finds=2,
        session_systems=1,
        session_started_at="2026-11-17T10:00:00+00:00",
        days=(),
        credits_per_stratum=1_000,
    )

    assert snapshot.session_credits == 2_000
    assert snapshot.session_credits_first == 2_000 * FIRST_DISCOVERY_MULTIPLIER


# --------------------------------------------------------------------------- #
# Days
# --------------------------------------------------------------------------- #


def test_day_of_reads_utc_and_treats_naive_time_as_utc() -> None:
    assert day_of("2026-11-17T23:30:00+00:00") == date(2026, 11, 17)
    assert day_of("2026-11-17T23:30:00") == date(2026, 11, 17)
    assert day_of("2026-11-18T00:30:00+03:00") == date(2026, 11, 17)
    assert day_of("not a date") is None


def test_repeated_system_moves_its_finds_to_the_new_day() -> None:
    old = observation(1, 2, "2026-11-15T10:00:00+00:00")
    new = observation(1, 3, "2026-11-16T10:00:00+00:00")

    days = daily_totals(
        [old, new],
        today=date(2026, 11, 17),
        credits_per_stratum=100,
    )

    assert [(day.day, day.finds, day.systems) for day in days] == [
        ("2026-11-16", 3, 1)
    ]
    assert days[0].credits == 300


def test_different_systems_on_the_same_day_add_up() -> None:
    days = daily_totals(
        [
            observation(1, 2, "2026-11-17T01:00:00+00:00"),
            observation(2, 1, "2026-11-17T02:00:00+00:00"),
        ],
        today=date(2026, 11, 17),
    )

    assert [(day.day, day.finds, day.systems) for day in days] == [
        ("2026-11-17", 3, 2)
    ]


def test_history_is_capped_at_thirty_days() -> None:
    days = daily_totals(
        [
            observation(1, 1, "2026-10-01T10:00:00+00:00"),
            observation(2, 2, "2026-11-17T10:00:00+00:00"),
        ],
        today=date(2026, 11, 17),
    )

    assert RETENTION_DAYS == 30
    assert [day.day for day in days] == ["2026-11-17"]


def test_finds_in_the_future_are_ignored() -> None:
    days = daily_totals(
        [observation(1, 4, "2026-11-18T10:00:00+00:00")],
        today=date(2026, 11, 17),
    )

    assert days == []


def test_zero_days_means_no_history() -> None:
    assert daily_totals([observation(1, 1, "2026-11-17T10:00:00+00:00")], days=0) == []


# --------------------------------------------------------------------------- #
# Session
# --------------------------------------------------------------------------- #


def test_the_last_report_for_a_system_wins_inside_the_session() -> None:
    state = StatsState()

    state.session_counts[1] = 2
    state.session_counts[2] = 1
    assert (state.session_finds, state.session_systems) == (3, 2)

    state.session_counts[1] = 0
    assert (state.session_finds, state.session_systems) == (1, 1)


def test_a_store_report_replaces_instead_of_adding(tmp_path: Path) -> None:
    store = StatsStore(tmp_path / "stats.json")
    store.load()

    store.record_report([observation(1, 2, "2026-11-17T10:00:00+00:00")])
    store.record_report([observation(1, 2, "2026-11-17T11:00:00+00:00")])

    assert store.state.session_finds == 2


def test_observation_key_falls_back_to_the_name() -> None:
    with_id = observation(42, 1, "2026-11-17T10:00:00+00:00")
    without_id = SystemObservation(
        system_id64=0,
        system_name="Alpha",
        found=1,
        observed_at="2026-11-17T10:00:00+00:00",
    )

    assert observation_key(with_id) == 42
    assert observation_key(without_id) == observation_key(without_id)
    assert observation_key(without_id) != 42


def test_a_new_session_clears_counts_but_keeps_the_price(tmp_path: Path) -> None:
    store = StatsStore(tmp_path / "stats.json")
    store.load()
    store.set_credits_per_stratum(1_000)
    store.record_report([observation(1, 3, "2026-11-17T10:00:00+00:00")])

    store.start_session()

    assert store.state.session_finds == 0
    assert store.state.credits_per_stratum == 1_000
    assert store.state.session_started_at


# --------------------------------------------------------------------------- #
# Journal confirmations
# --------------------------------------------------------------------------- #


def test_confirmations_are_deduplicated_by_key() -> None:
    state = StatsState(session_started_at="2026-11-17T00:00:00+00:00")

    store = StatsStore(Path("unused.json"))
    store.state = state

    assert store.confirm(confirmation("a", 1))
    assert not store.confirm(confirmation("a", 1))
    assert store.confirm(confirmation("b", 2))

    assert state.journal_finds == 2
    assert state.journal_systems == 2


def test_manual_and_confirmed_counts_do_not_double_count() -> None:
    state = StatsState(session_started_at="2026-11-17T00:00:00+00:00")
    state.session_counts = {1: 2, 2: 0}
    state.confirmed = {
        "a": confirmation("a", 1),
        "b": confirmation("b", 1),
        "c": confirmation("c", 2),
    }

    assert state.session_totals == {1: 2, 2: 1}
    assert state.session_finds == 3
    assert state.session_systems == 2
    assert state.journal_finds == 3
    assert state.journal_systems == 2


def test_a_new_session_ignores_old_confirmations_but_keeps_them() -> None:
    state = StatsState(session_started_at="2026-11-17T00:00:00+00:00")
    state.confirmed = {
        "old": confirmation("old", 1, "2026-11-17T09:00:00+00:00"),
        "new": confirmation("new", 2, "2026-11-17T11:00:00+00:00"),
    }

    state.session_started_at = "2026-11-17T10:00:00+00:00"

    assert state.session_finds == 1
    assert state.journal_finds == 1
    assert "old" in state.confirmed


def test_a_confirmation_without_a_system_is_refused() -> None:
    store = StatsStore(Path("unused.json"))
    store.load()

    assert not store.confirm(Confirmation(key="", system_id64=1))
    assert not store.confirm(Confirmation(key="x", system_id64=0, system_name=""))
    assert store.state.confirmed == {}


def test_confirmations_survive_a_reload(tmp_path: Path) -> None:
    path = tmp_path / "stats.json"
    store = StatsStore(path)
    store.load()
    store.state.session_started_at = "2026-11-17T00:00:00+00:00"
    assert store.confirm(confirmation("a", 7, name="Synuefe XX-X"))
    store.save()

    reloaded = StatsStore(path)
    reloaded.load()

    assert list(reloaded.state.confirmed) == ["a"]
    entry = reloaded.state.confirmed["a"]
    assert entry.system_id64 == 7
    assert entry.system_name == "Synuefe XX-X"
    assert reloaded.state.journal_finds == 1


def test_snapshot_reports_journal_numbers_separately(tmp_path: Path) -> None:
    store = StatsStore(tmp_path / "stats.json")
    store.load()
    store.state.session_started_at = "2026-11-17T00:00:00+00:00"
    store.confirm(confirmation("a", 1))
    store.confirm(confirmation("b", 1))

    snapshot = store.snapshot([], today=date(2026, 11, 17))

    assert snapshot.session_finds == 2
    assert snapshot.journal_finds == 2
    assert snapshot.journal_systems == 1


# --------------------------------------------------------------------------- #
# Persistence
# --------------------------------------------------------------------------- #


def test_a_store_round_trips_through_json(tmp_path: Path) -> None:
    path = tmp_path / "stats.json"
    store = StatsStore(path)
    store.load()
    store.set_credits_per_stratum(1_000)
    store.record_report([observation(7, 4, "2026-11-17T10:00:00+00:00")])
    store.save()

    reloaded = StatsStore(path)
    reloaded.load()

    assert reloaded.warnings == []
    assert reloaded.state.session_finds == 4
    assert reloaded.state.credits_per_stratum == 1_000


def test_an_unreadable_file_starts_a_fresh_session_with_a_warning(
    tmp_path: Path,
) -> None:
    path = tmp_path / "stats.json"
    path.write_text("{broken", encoding="utf-8")

    store = StatsStore(path)
    store.load()

    assert store.state.session_finds == 0
    assert store.warnings


def test_bad_counts_are_dropped_instead_of_crashing(tmp_path: Path) -> None:
    path = tmp_path / "stats.json"
    path.write_text(
        json.dumps(
            {
                "session": {
                    "started_at": "2026-11-17T10:00:00+00:00",
                    "counts": {"1": 2, "two": 3, "4": -1, "5": "6"},
                },
                "credits_per_stratum": 1_000,
            }
        ),
        encoding="utf-8",
    )

    store = StatsStore(path)
    store.load()

    assert store.state.session_counts == {1: 2, 5: 6}


def test_the_price_is_clamped_to_a_sane_range(tmp_path: Path) -> None:
    store = StatsStore(tmp_path / "stats.json")
    store.load()

    store.set_credits_per_stratum(-5)
    assert store.state.credits_per_stratum == 0

    store.set_credits_per_stratum(10**12)
    assert store.state.credits_per_stratum == 100_000_000


def test_snapshot_combines_session_and_daily_numbers(tmp_path: Path) -> None:
    store = StatsStore(tmp_path / "stats.json")
    store.load()
    store.record_report([observation(1, 2, "2026-11-17T10:00:00+00:00")])

    snapshot = store.snapshot(
        [
            observation(1, 2, "2026-11-17T10:00:00+00:00"),
            observation(2, 1, "2026-11-16T10:00:00+00:00"),
        ],
        today=date(2026, 11, 17),
    )

    assert snapshot.session_finds == 2
    assert snapshot.total_finds == 3
    assert snapshot.total_credits == 3 * CREDITS_PER_STRATUM
    assert snapshot.best_day is not None
    assert snapshot.best_day.day == "2026-11-17"


def test_absent_stats_file_is_not_a_warning(tmp_path: Path) -> None:
    store = StatsStore(tmp_path / "missing.json")
    assert store.load().session_finds == 0
    assert store.warnings == []


@pytest.mark.parametrize("value", ["", "1.5", "  "])
def test_a_non_integer_price_is_ignored_on_load(tmp_path: Path, value: str) -> None:
    path = tmp_path / "stats.json"
    path.write_text(
        json.dumps({"credits_per_stratum": value}), encoding="utf-8"
    )

    store = StatsStore(path)
    store.load()

    assert store.state.credits_per_stratum == CREDITS_PER_STRATUM

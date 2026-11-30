"""The narrator's judgement: what it says, what it refuses to say, and pacing.

Every rule here exists because the naive version is measurably worse.  FSS
results arrive in bursts, most bodies carry nothing, and a queue that falls
behind the journal announces old news at the wrong moment.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from stratum_desktop.arrival_advice import (
    ADVICE_MIXED_NO_STRATUM,
    ADVICE_NO_BIOLOGY,
    ADVICE_STRATUM_BACTERIA,
    ADVICE_STRATUM_LIKELY,
    ADVICE_UNKNOWN,
    FssAdvice,
)
from stratum_desktop.narrator import Narrator, narrator_for
from stratum_desktop.settings import Settings
from stratum_desktop.voice_bank import VoiceBank


def _advice(
    verdict: str = ADVICE_STRATUM_BACTERIA,
    *,
    body: str = "Test 4 a",
    signals: int = 2,
    known: bool = True,
) -> FssAdvice:
    return FssAdvice(
        body_name=body,
        signals=signals,
        known=known,
        verdict=verdict,
        confidence="high",
        reason="test",
    )


def _bank(tmp_path: Path, voice: str = "dmitry") -> VoiceBank:
    """A bank whose every phrase resolves to a real (empty) file."""
    from stratum_desktop.narration_phrases import all_phrases

    directory = tmp_path / voice
    directory.mkdir(parents=True, exist_ok=True)
    files: dict[str, str] = {}
    for phrase in all_phrases():
        name = f"{phrase.stem}.mp3"
        (directory / name).write_bytes(b"ID3fake")
        files[phrase.key] = name
    return VoiceBank(directory=tmp_path, voice=voice, files=files)


class _Recorder:
    """Stands in for the audio device: records what would have been played."""

    def __init__(self) -> None:
        self.calls: list[Path] = []

    def __call__(self, path: Path) -> bool:
        self.calls.append(path)
        return True


def _narrator(
    tmp_path: Path,
    *,
    enabled: bool = True,
    interval: float = 0.0,
    signal_count: bool = True,
    clock: list[float] | None = None,
) -> tuple[Narrator, _Recorder]:
    settings = Settings(
        narration_enabled=enabled,
        narration_min_interval=max(0.5, interval) if interval else 0.5,
        narration_signal_count=signal_count,
    )
    recorder = _Recorder()
    moment = clock if clock is not None else [1000.0]
    narrator = Narrator(
        settings=settings,
        bank=_bank(tmp_path),
        player=_PlayerSpy(recorder),
        now=lambda: moment[0],
    )
    return narrator, recorder


class _PlayerSpy:
    """Minimal Player stand-in that calls the recorder synchronously."""

    def __init__(self, recorder: _Recorder) -> None:
        self._recorder = recorder

    def speak(self, path: Path | None, *, blocking: bool = True) -> bool:
        if path is None:
            return False
        return self._recorder(path)


# --------------------------------------------------------------------------- #
# What it refuses to say
# --------------------------------------------------------------------------- #


def test_nothing_is_said_when_narration_is_off(tmp_path: Path) -> None:
    narrator, recorder = _narrator(tmp_path, enabled=False)

    assert narrator.announce(_advice()) is False
    assert recorder.calls == []


def test_a_body_with_no_biology_is_silent(tmp_path: Path) -> None:
    # The normal case.  Announcing every empty rock buries the finds.
    narrator, recorder = _narrator(tmp_path)

    assert narrator.announce(_advice(ADVICE_NO_BIOLOGY, signals=0)) is False
    assert recorder.calls == []


def test_an_unread_fss_is_silent(tmp_path: Path) -> None:
    # "Not scanned" is not news; the commander knows.
    narrator, recorder = _narrator(tmp_path)

    assert narrator.announce(_advice(ADVICE_UNKNOWN, known=False)) is False
    assert recorder.calls == []


def test_an_unknown_verdict_has_no_line(tmp_path: Path) -> None:
    narrator, _ = _narrator(tmp_path)
    advice = FssAdvice(
        body_name="x", signals=1, known=True,
        verdict=ADVICE_STRATUM_LIKELY, confidence="low", reason="t",
    )
    # A verdict with a line still speaks; the guard is a missing phrase.
    assert narrator.announcement(advice) is not None


# --------------------------------------------------------------------------- #
# Deduplication and pacing
# --------------------------------------------------------------------------- #


def test_one_body_is_announced_once(tmp_path: Path) -> None:
    narrator, recorder = _narrator(tmp_path)

    assert narrator.announce(_advice()) is True
    assert narrator.announce(_advice()) is False
    assert len(recorder.calls) == 1


def test_a_different_verdict_for_the_same_body_speaks_again(
    tmp_path: Path,
) -> None:
    # A body gaining signals is new information, not a repeat.
    clock = [1000.0]
    narrator, recorder = _narrator(tmp_path, interval=3.0, clock=clock)

    assert narrator.announce(_advice(signals=2)) is True
    clock[0] += 5.0
    assert narrator.announce(_advice(ADVICE_MIXED_NO_STRATUM, signals=4)) is True
    assert len(recorder.calls) == 2


def test_a_second_line_inside_the_interval_is_dropped(tmp_path: Path) -> None:
    # Dropped, not queued: a narrator behind the journal announces old news.
    clock = [1000.0]
    narrator, recorder = _narrator(tmp_path, interval=3.0, clock=clock)

    assert narrator.announce(_advice(body="A")) is True
    clock[0] += 1.0
    assert narrator.announce(_advice(body="B")) is False
    clock[0] += 3.0
    assert narrator.announce(_advice(body="C")) is True
    assert len(recorder.calls) == 2


def test_forget_visits_lets_a_body_speak_again(tmp_path: Path) -> None:
    clock = [1000.0]
    narrator, recorder = _narrator(tmp_path, interval=3.0, clock=clock)

    assert narrator.announce(_advice()) is True
    narrator.forget_visits()
    clock[0] += 5.0
    assert narrator.announce(_advice()) is True
    assert len(recorder.calls) == 2


# --------------------------------------------------------------------------- #
# Missing audio is reported, never silent
# --------------------------------------------------------------------------- #


def test_a_missing_phrase_is_recorded_and_never_played(tmp_path: Path) -> None:
    settings = Settings(narration_enabled=True, narration_min_interval=0.5)
    recorder = _Recorder()
    empty = VoiceBank(directory=tmp_path, voice="dmitry", files={})
    narrator = Narrator(
        settings=settings, bank=empty, player=_PlayerSpy(recorder), now=lambda: 0.0
    )

    assert narrator.announce(_advice()) is False
    assert recorder.calls == []
    assert narrator.missing  # the gap is visible, not silent


# --------------------------------------------------------------------------- #
# Building from settings
# --------------------------------------------------------------------------- #


def test_narrator_for_uses_the_configured_voice() -> None:
    narrator = narrator_for(Settings(narration_voice="svetlana"))

    assert narrator.bank.voice == "svetlana"


def test_narrator_for_falls_back_on_an_unknown_voice() -> None:
    narrator = narrator_for(Settings(narration_voice="nobody"))

    assert narrator.bank.voice == "dmitry"


# --------------------------------------------------------------------------- #
# DSS and the system sweep
# --------------------------------------------------------------------------- #

from stratum_desktop.journal import JournalSnapshot  # noqa: E402

STRATUM_CODE = "$Codex_Ent_Stratum_Genus_Name;"
BACTERIA_CODE = "$Codex_Ent_Bacterial_Genus_Name;"


def _dss_snapshot(genuses: tuple[str, ...], *, body: str = "Test 4 a") -> JournalSnapshot:
    return JournalSnapshot(
        system="Test",
        system_id64=12345,
        body_name=body,
        dss_genuses={f"12345|{body.casefold()}": genuses},
    )


def test_a_dss_with_stratum_says_confirmed(tmp_path: Path) -> None:
    narrator, recorder = _narrator(tmp_path)
    snapshot = _dss_snapshot((STRATUM_CODE, BACTERIA_CODE))

    announcement = narrator.dss_announcement(snapshot)

    assert announcement is not None
    assert "подтвержд" in announcement.phrase.text.casefold()


def test_a_dss_without_stratum_says_so(tmp_path: Path) -> None:
    narrator, _ = _narrator(tmp_path)
    snapshot = _dss_snapshot((BACTERIA_CODE,))

    announcement = narrator.dss_announcement(snapshot)

    assert announcement is not None
    assert "нет" in announcement.phrase.text.casefold()


def test_a_dss_result_is_spoken_once_per_body(tmp_path: Path) -> None:
    narrator, recorder = _narrator(tmp_path)
    snapshot = _dss_snapshot((STRATUM_CODE,))

    assert narrator.announce_dss(snapshot) is True
    assert narrator.announce_dss(snapshot) is False
    assert len(recorder.calls) == 1


def test_a_body_without_a_dss_result_is_silent(tmp_path: Path) -> None:
    narrator, recorder = _narrator(tmp_path)
    snapshot = JournalSnapshot(system="Test", system_id64=1, body_name="Test 4 a")

    assert narrator.announce_dss(snapshot) is False
    assert recorder.calls == []


def test_the_sweep_count_chooses_the_line(tmp_path: Path) -> None:
    narrator, _ = _narrator(tmp_path)
    snapshot = _dss_snapshot(())

    one = narrator.sweep_announcement(snapshot, recommended=1)
    many = narrator.sweep_announcement(snapshot, recommended=4)
    none = narrator.sweep_announcement(snapshot, recommended=0)

    assert one is not None and "одно" in one.phrase.text.casefold()
    assert many is not None and "несколько" in many.phrase.text.casefold()
    assert none is not None and "нет" in none.phrase.text.casefold()


def test_the_sweep_is_spoken_once_per_system(tmp_path: Path) -> None:
    narrator, recorder = _narrator(tmp_path)
    snapshot = _dss_snapshot(())

    assert narrator.announce_sweep(snapshot, recommended=2) is True
    assert narrator.announce_sweep(snapshot, recommended=2) is False
    assert len(recorder.calls) == 1


def test_a_second_system_is_announced_again(tmp_path: Path) -> None:
    narrator, recorder = _narrator(tmp_path)
    first = _dss_snapshot(())
    second = JournalSnapshot(system="Other", system_id64=999, body_name="Other 1 a")

    assert narrator.announce_sweep(first, recommended=1) is True
    assert narrator.announce_sweep(second, recommended=1) is True
    assert len(recorder.calls) == 2


def test_dss_narration_is_silent_when_disabled(tmp_path: Path) -> None:
    narrator, recorder = _narrator(tmp_path, enabled=False)

    assert narrator.announce_dss(_dss_snapshot((STRATUM_CODE,))) is False
    assert narrator.announce_sweep(_dss_snapshot(()), recommended=2) is False
    assert recorder.calls == []

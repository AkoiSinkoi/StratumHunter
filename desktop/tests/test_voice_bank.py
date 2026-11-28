"""The recorded voice bank: files, voice selection, and the silence rules."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from stratum_desktop.arrival_advice import ADVICE_STRATUM_BACTERIA, ADVICE_UNCERTAIN
from stratum_desktop.narration_phrases import (
    BATCH_PHRASES,
    CONFIRM_PHRASES,
    DSS_PHRASES,
    SIGNAL_PHRASES,
    VERDICT_PHRASES,
    all_phrases,
    phrase_for_verdict,
    signal_word,
)
from stratum_desktop.settings import (
    DEFAULT_NARRATION_VOICE,
    NARRATION_VOICES,
    Settings,
)
from stratum_desktop.voice_bank import (
    DEFAULT_VOICE,
    VOICES,
    available_voices,
    load_voice_bank,
    normalise_voice,
    voice_title,
)


# --------------------------------------------------------------------------- #
# Phrase registry
# --------------------------------------------------------------------------- #


def test_every_phrase_has_a_unique_key() -> None:
    keys = [phrase.key for phrase in all_phrases()]
    assert len(keys) == len(set(keys))


def test_phrase_keys_are_stable_file_stems() -> None:
    # The stem is the audio file name, so it must stay filesystem-safe.
    for phrase in all_phrases():
        assert phrase.stem == phrase.key
        assert phrase.key.replace("_", "").isalnum()
        assert phrase.key.islower()


def test_no_phrase_is_empty_and_each_ends_like_a_sentence() -> None:
    for phrase in all_phrases():
        assert phrase.text.strip()
        assert phrase.text.strip()[-1] in ".,!?…—"


def test_the_signal_count_covers_one_to_eight() -> None:
    assert sorted(SIGNAL_PHRASES) == [1, 2, 3, 4, 5, 6, 7, 8]


def test_signal_words_cover_the_same_range() -> None:
    for count in range(0, 9):
        assert signal_word(count).strip()
    # Beyond the table the count is spoken as a number, never as nothing.
    assert signal_word(12) == "12"


def test_the_silent_verdict_is_marked_not_spoken() -> None:
    # ADVICE_NO_BIOLOGY is in the bank so the rule is visible; the narrator is
    # the one that must skip it.
    assert phrase_for_verdict("no_biology") is not None


def test_an_unknown_verdict_has_no_line() -> None:
    assert phrase_for_verdict("not-a-verdict") is None


def test_the_spoken_line_for_a_verdict_matches_the_registry() -> None:
    assert phrase_for_verdict(ADVICE_STRATUM_BACTERIA) is VERDICT_PHRASES[ADVICE_STRATUM_BACTERIA]


def test_lines_stay_cautious() -> None:
    # The route rule was confirmed on three live DSS scans; the spoken text
    # must not upgrade "вероятно" into a claim.
    text = phrase_for_verdict(ADVICE_STRATUM_BACTERIA).text.casefold()
    assert "вероятно" in text
    assert "точка" not in text


def test_the_uncertain_line_avoids_the_failing_shape() -> None:
    # Two short sentences separated by "." make edge-tts answer with an empty
    # stream; the dash form is the one that actually generates audio.
    text = phrase_for_verdict(ADVICE_UNCERTAIN).text
    assert text.count(".") <= 1


def test_all_registries_are_reachable_through_all_phrases() -> None:
    every = {phrase.key for phrase in all_phrases()}
    for group in (VERDICT_PHRASES, SIGNAL_PHRASES, DSS_PHRASES, CONFIRM_PHRASES, BATCH_PHRASES):
        for phrase in group.values():
            assert phrase.key in every


# --------------------------------------------------------------------------- #
# Voice selection
# --------------------------------------------------------------------------- #


def test_both_voices_are_offered() -> None:
    assert set(VOICES) == {"dmitry", "svetlana"}
    assert set(NARRATION_VOICES) == set(VOICES)


def test_a_known_voice_survives_normalisation() -> None:
    assert normalise_voice("Svetlana") == "svetlana"
    assert normalise_voice("  dmitry ") == "dmitry"


@pytest.mark.parametrize("value", (None, "", "alexa", 42, "ru-RU-DmitryNeural"))
def test_an_unknown_voice_falls_back_instead_of_muting(value: object) -> None:
    assert normalise_voice(value) == DEFAULT_VOICE


def test_the_default_voice_matches_the_settings_default() -> None:
    assert DEFAULT_VOICE == DEFAULT_NARRATION_VOICE


def test_voice_titles_are_human_readable() -> None:
    assert "Дмитрий" in voice_title("dmitry")
    assert "Светлана" in voice_title("svetlana")
    assert voice_title("unknown") == "unknown"


# --------------------------------------------------------------------------- #
# Bank on disk
# --------------------------------------------------------------------------- #


def _write_bank(root: Path, voice: str, keys: list[str]) -> None:
    directory = root / voice
    directory.mkdir(parents=True, exist_ok=True)
    phrases: dict[str, dict[str, str]] = {}
    for key in keys:
        name = f"{key}.mp3"
        (directory / name).write_bytes(b"ID3fake")
        phrases[key] = {"file": name}
    manifest = {"version": 1, "voices": {voice: {"voice": voice, "phrases": phrases}}}
    (root / "manifest.json").write_text(
        json.dumps(manifest), encoding="utf-8"
    )


def test_a_complete_bank_reports_no_gaps(tmp_path: Path) -> None:
    keys = [phrase.key for phrase in all_phrases()]
    _write_bank(tmp_path, "dmitry", keys)

    bank = load_voice_bank("dmitry", root=tmp_path)

    assert bank.missing() == []
    assert bank.has(phrase_for_verdict(ADVICE_STRATUM_BACTERIA))


def test_an_empty_file_counts_as_missing(tmp_path: Path) -> None:
    # edge-tts answers some requests with an empty stream and still leaves a
    # file behind.  Measured on the shipped bank: six phrases were 0 bytes while
    # the summary claimed "22 из 22".
    keys = [phrase.key for phrase in all_phrases()]
    _write_bank(tmp_path, "dmitry", keys)
    silent = phrase_for_verdict(ADVICE_STRATUM_BACTERIA)
    (tmp_path / "dmitry" / f"{silent.stem}.mp3").write_bytes(b"")

    bank = load_voice_bank("dmitry", root=tmp_path)

    assert bank.has(silent) is False
    assert bank.path_for(silent) is None
    assert bank.missing() == [silent.key]
    assert bank.summary().endswith(f"{len(keys) - 1} из {len(all_phrases())} фраз")


def test_a_voice_with_only_empty_files_is_not_offered(tmp_path: Path) -> None:
    _write_bank(tmp_path, "dmitry", ["signals_1"])
    (tmp_path / "svetlana").mkdir()
    (tmp_path / "svetlana" / "signals_1.mp3").write_bytes(b"")

    assert available_voices(root=tmp_path) == ["dmitry"]


def test_the_shipped_bank_has_audio_for_every_phrase() -> None:
    # The build tool is supposed to guarantee this; the test is what makes the
    # guarantee visible when a generation run silently produces an empty file.
    phrases = all_phrases()
    for voice in available_voices():
        bank = load_voice_bank(voice)
        assert bank.missing() == [], (
            f"{voice}: нет звука для {bank.missing()}"
        )
        for phrase in phrases:
            path = bank.path_for(phrase)
            assert path is not None
            assert path.stat().st_size > 0


def test_a_missing_file_is_reported_not_silently_skipped(tmp_path: Path) -> None:
    keys = [phrase.key for phrase in all_phrases()][:-1]
    _write_bank(tmp_path, "dmitry", keys)

    bank = load_voice_bank("dmitry", root=tmp_path)

    assert len(bank.missing()) == 1
    assert bank.summary().endswith(f"{len(keys)} из {len(all_phrases())} фраз")


def test_a_manifest_without_the_voice_falls_back_to_file_names(tmp_path: Path) -> None:
    _write_bank(tmp_path, "dmitry", ["signals_2"])
    bank = load_voice_bank("svetlana", root=tmp_path)
    # No manifest entry for svetlana: names are assumed, and absence is visible.
    assert bank.path_for(phrase_for_verdict(ADVICE_STRATUM_BACTERIA)) is None


def test_a_broken_manifest_does_not_raise(tmp_path: Path) -> None:
    (tmp_path / "manifest.json").write_text("not json", encoding="utf-8")
    bank = load_voice_bank("dmitry", root=tmp_path)
    assert bank.voice == "dmitry"


def test_available_voices_lists_only_folders_with_audio(tmp_path: Path) -> None:
    _write_bank(tmp_path, "dmitry", ["signals_1"])
    (tmp_path / "svetlana").mkdir()

    assert available_voices(root=tmp_path) == ["dmitry"]


# --------------------------------------------------------------------------- #
# Settings
# --------------------------------------------------------------------------- #


def test_narration_is_off_by_default() -> None:
    settings = Settings()

    assert settings.narration_enabled is False
    assert settings.narration_voice == DEFAULT_NARRATION_VOICE
    assert settings.narration_min_interval > 0


def test_narration_fields_survive_a_round_trip() -> None:
    settings = Settings(
        narration_enabled=True,
        narration_voice="svetlana",
        narration_min_interval=5.0,
        narration_signal_count=False,
    )

    restored, problems = Settings.coerce(settings.to_dict())

    assert problems == []
    assert restored.narration_enabled is True
    assert restored.narration_voice == "svetlana"
    assert restored.narration_min_interval == 5.0
    assert restored.narration_signal_count is False


def test_an_unknown_voice_in_settings_is_reported_and_defaulted() -> None:
    settings = Settings().to_dict()
    settings["narration_voice"] = "alexa"

    restored, problems = Settings.coerce(settings)

    assert restored.narration_voice == DEFAULT_NARRATION_VOICE
    assert any("narration_voice" in item for item in problems)


def test_an_out_of_range_interval_is_reported() -> None:
    settings = Settings().to_dict()
    settings["narration_min_interval"] = 0.0

    restored, problems = Settings.coerce(settings)

    assert restored.narration_min_interval > 0
    assert any("narration_min_interval" in item for item in problems)

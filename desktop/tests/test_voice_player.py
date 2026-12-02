"""Playing a phrase, and failing to play one, without an audio device.

``winsound`` and the Windows media interface are not available in a test, which
is the point: every branch that matters here is a failure branch.  A narrator
that raises because the device is busy, or blocks because a file is missing,
would take the window down for something that should stay quiet.
"""

from __future__ import annotations

import threading
import time
from pathlib import Path

import pytest

from stratum_desktop.voice_player import Player, play_file


def _file(tmp_path: Path, name: str = "phrase.mp3", data: bytes = b"ID3fake") -> Path:
    path = tmp_path / name
    path.write_bytes(data)
    return path


# --------------------------------------------------------------------------- #
# play_file
# --------------------------------------------------------------------------- #


def test_a_missing_file_is_not_an_error(tmp_path: Path) -> None:
    # The bank may be incomplete in a build; that must be a quiet "no".
    assert play_file(tmp_path / "absent.mp3") is False


def test_an_unknown_extension_does_not_raise(tmp_path: Path) -> None:
    path = _file(tmp_path, "phrase.ogg")

    # No player claims it, so the answer is False rather than an exception.
    assert play_file(path) is False


@pytest.mark.skipif(__import__("sys").platform != "win32", reason="Windows only")
def test_a_real_mp3_is_accepted_or_refused_but_never_raises(tmp_path: Path) -> None:
    # The file is not real audio, so the device refuses it; what matters is that
    # the refusal is a False and not an exception on the window thread.
    path = _file(tmp_path)

    assert play_file(path) in (True, False)


# --------------------------------------------------------------------------- #
# Player: what it records
# --------------------------------------------------------------------------- #


def test_nothing_is_played_for_a_missing_phrase() -> None:
    played: list[Path] = []
    player = Player(play=lambda path: played.append(path) or True)

    assert player.speak(None) is False
    assert played == []


def test_a_phrase_is_played_and_recorded(tmp_path: Path) -> None:
    played: list[Path] = []
    player = Player(play=lambda path: played.append(path) or True)
    path = _file(tmp_path)

    assert player.speak(path) is True
    assert played == [path]
    assert player.played == [path]
    assert player.failures == []


def test_a_failed_playback_is_recorded_not_raised(tmp_path: Path) -> None:
    player = Player(play=lambda path: False)
    path = _file(tmp_path)

    assert player.speak(path) is False
    assert player.failures == [path]


def test_a_raising_player_is_a_failure_not_an_escape(tmp_path: Path) -> None:
    def broken(path: Path) -> bool:
        raise OSError("device busy")

    player = Player(play=broken)
    path = _file(tmp_path)

    # A Win32 call can raise anything; letting it out of the player would abort
    # the caller's loop over the advice in blocking mode, and print a traceback
    # from a daemon thread in the other.
    assert player.speak(path) is False
    assert player.failures == [path]
    # The lock must be released too, or every later phrase reads as "busy".
    assert player.busy is False


# --------------------------------------------------------------------------- #
# Player: pacing
# --------------------------------------------------------------------------- #


def test_a_non_blocking_phrase_is_started_in_the_background(tmp_path: Path) -> None:
    started = threading.Event()

    def play(path: Path) -> bool:
        started.set()
        return True

    player = Player(play=play)
    path = _file(tmp_path)

    assert player.speak(path, blocking=False) is True
    assert started.wait(timeout=5.0) is True


def test_a_second_phrase_is_dropped_while_one_is_playing(tmp_path: Path) -> None:
    # Dropped, not queued: the narrator must never fall behind the journal.
    release = threading.Event()
    entered = threading.Event()

    def slow(path: Path) -> bool:
        entered.set()
        release.wait(timeout=5.0)
        return True

    player = Player(play=slow)
    first = _file(tmp_path, "a.mp3")
    second = _file(tmp_path, "b.mp3")

    assert player.speak(first, blocking=False) is True
    assert entered.wait(timeout=5.0) is True
    assert player.speak(second, blocking=False) is False

    release.set()


def test_the_player_is_idle_again_after_a_phrase(tmp_path: Path) -> None:
    player = Player(play=lambda path: True)
    path = _file(tmp_path)

    player.speak(path)

    assert player.busy is False

"""Playing the recorded phrases, without a dependency.

The bank is pre-generated (ADR-0004), so playing a line is one call to the
Windows wave/MPEG player.  Two facts shaped this module.

**SAPI is not used.** The narrator speaks files, and ``winsound`` is standard
library; adding an audio dependency for fifteen fixed phrases would buy nothing.

**MP3 support is not universal.** ``winsound.PlaySound`` plays WAV, not MP3.
The bank ships MP3 because the generator produces it, so the player tries the
platform MPEG device first and falls back to a WAV beside the file when the
build carries one.  A phrase that cannot be played is reported once, never
retried in a loop -- a narrator that silently repeats a failing call is worse
than one that stays quiet.
"""

from __future__ import annotations

import threading
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable

#: Win32 alias used for MPEG audio.  ``winsound`` has no MP3 support, but the
#: media control interface does, and it is already on every supported Windows.
_MPEG_ALIAS = "stratum_voice"


def _play_mp3(path: Path) -> bool:
    """Play one MP3 through the Windows multimedia device.  False on failure."""
    try:
        import ctypes

        winmm = ctypes.windll.winmm  # type: ignore[attr-defined]
    except Exception:  # noqa: BLE001 - non-Windows or a locked-down host
        return False
    command = (
        f"open \"{path}\" type mpegvideo alias {_MPEG_ALIAS}"
    )
    try:
        if winmm.mciSendStringW(command, None, 0, None) != 0:
            return False
        try:
            if winmm.mciSendStringW(
                f"play {_MPEG_ALIAS} wait", None, 0, None
            ) != 0:
                return False
        finally:
            winmm.mciSendStringW(f"close {_MPEG_ALIAS}", None, 0, None)
    except Exception:  # noqa: BLE001 - reported through the return value
        return False
    return True


def _play_wav(path: Path) -> bool:
    """Play one WAV through ``winsound``.  False when the module is absent."""
    try:
        import winsound
    except ImportError:
        return False
    try:
        winsound.PlaySound(
            str(path), winsound.SND_FILENAME | winsound.SND_NODEFAULT
        )
    except (RuntimeError, OSError):
        return False
    return True


def play_file(path: Path) -> bool:
    """Play one audio file, choosing the player by extension."""
    if not path.is_file():
        return False
    if path.suffix.lower() == ".wav":
        return _play_wav(path)
    if _play_mp3(path):
        return True
    # A build may ship the WAV beside the MP3; try it before giving up.
    beside = path.with_suffix(".wav")
    return _play_wav(beside) if beside.is_file() else False


@dataclass
class Player:
    """Serialises playback so two phrases never talk over each other.

    ``play`` is injectable so a test asserts the sequence of files without
    opening an audio device.
    """

    play: Callable[[Path], bool] = play_file
    #: Set by a test to observe what would have been played.
    played: list[Path] = field(default_factory=list)
    failures: list[Path] = field(default_factory=list)

    _lock: threading.Lock = field(default_factory=threading.Lock, repr=False)
    _busy: threading.Event = field(default_factory=threading.Event, repr=False)

    @property
    def busy(self) -> bool:
        return self._busy.is_set()

    def speak(self, path: Path | None, *, blocking: bool = True) -> bool:
        """Play one file.  ``None`` means "no phrase": not an error."""
        if path is None:
            return False
        if blocking:
            return self._run(path)
        if self.busy:
            # Never queue: a narrator that falls behind the journal reads old
            # lines at the wrong moment, which is worse than skipping one.
            return False
        threading.Thread(target=self._run, args=(path,), daemon=True).start()
        return True

    def _run(self, path: Path) -> bool:
        with self._lock:
            self._busy.set()
            try:
                self.played.append(path)
                try:
                    ok = self.play(path)
                except Exception:  # noqa: BLE001 - a device must never escape
                    # A real player is a Win32 call, and a driver can raise
                    # anything.  Letting it out of a background thread prints a
                    # traceback and, in blocking mode, would abort the caller's
                    # loop over the advice.  A failed line is a quiet "no".
                    ok = False
                if not ok:
                    self.failures.append(path)
                return ok
            finally:
                self._busy.clear()


__all__ = ["Player", "play_file"]

"""The narrator's recorded phrases: what exists, and which voice to use.

The audio is generated ahead of time by ``tools/build_voice_bank.py``; this
module only reads it.  That split is the whole point of ADR-0004: the game
loop plays a file, it never waits for a synthesis service.

Two voices ship, so the player picks in settings:

====== ===================== =========================
key    voice                 gender
====== ===================== =========================
dmitry ``ru-RU-DmitryNeural`` male
svetlana ``ru-RU-SvetlanaNeural`` female
====== ===================== =========================

A missing file is never silent-by-accident: :meth:`VoiceBank.path_for` returns
``None`` and the caller reports it, because a narrator that quietly says
nothing looks like a broken rule rather than a broken file.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path

from .narration_phrases import Phrase, all_phrases
from .settings import resource_path

VOICE_DIR = "data/voice"
MANIFEST = "manifest.json"

#: Selectable voices, keyed by the folder name used on disk.
VOICES: dict[str, str] = {
    "dmitry": "Дмитрий (мужской)",
    "svetlana": "Светлана (женский)",
}
DEFAULT_VOICE = "dmitry"


def voice_title(key: str) -> str:
    """Human name for a voice folder, falling back to the key."""
    return VOICES.get(key, key)


def normalise_voice(value: object) -> str:
    """A known voice key, or the default.

    Settings can be hand-edited, and a typo must not mute the narrator
    silently: an unknown name falls back to the shipped default.
    """
    text = str(value or "").strip().casefold()
    return text if text in VOICES else DEFAULT_VOICE


@dataclass(frozen=True, slots=True)
class VoiceBank:
    """Where the audio lives and what the manifest says about it."""

    directory: Path
    voice: str
    files: dict[str, str]

    @property
    def voice_dir(self) -> Path:
        return self.directory / self.voice

    def path_for(self, phrase: Phrase) -> Path | None:
        """The file for one phrase, or ``None`` when it was not generated.

        A zero-byte file counts as missing.  ``edge-tts`` answers some requests
        with an empty stream, which leaves the file in place but silent; testing
        only ``is_file()`` reported a bank as complete while six phrases played
        nothing at all.  Size is the cheap signal that catches it.
        """
        name = self.files.get(phrase.key)
        if not name:
            return None
        candidate = self.voice_dir / name
        try:
            if candidate.stat().st_size <= 0:
                return None
        except OSError:
            return None
        return candidate

    def has(self, phrase: Phrase) -> bool:
        return self.path_for(phrase) is not None

    def missing(self) -> list[str]:
        return [phrase.key for phrase in all_phrases() if not self.has(phrase)]

    def summary(self) -> str:
        total = len(all_phrases())
        present = total - len(self.missing())
        return f"{voice_title(self.voice)}: {present} из {total} фраз"


def _read_manifest(directory: Path) -> dict[str, object]:
    path = directory / MANIFEST
    if not path.is_file():
        return {}
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return payload if isinstance(payload, dict) else {}


def _files_from_manifest(
    manifest: dict[str, object], voice: str
) -> dict[str, str]:
    voices = manifest.get("voices")
    if not isinstance(voices, dict):
        return {}
    entry = voices.get(voice)
    if not isinstance(entry, dict):
        return {}
    phrases = entry.get("phrases")
    if not isinstance(phrases, dict):
        return {}
    files: dict[str, str] = {}
    for key, value in phrases.items():
        if not isinstance(value, dict):
            continue
        name = value.get("file")
        if isinstance(name, str) and name:
            files[str(key)] = name
    return files


def _files_from_directory(directory: Path) -> dict[str, str]:
    """Fallback when the manifest is absent: assume ``<key>.mp3`` per phrase."""
    return {phrase.key: f"{phrase.stem}.mp3" for phrase in all_phrases()}


def load_voice_bank(
    voice: object = DEFAULT_VOICE, *, root: Path | None = None
) -> VoiceBank:
    """Open the bank for one voice.

    ``root`` defaults to the packaged ``data/voice`` directory, so the same call
    works from source and from inside the EXE.
    """
    directory = root or resource_path(VOICE_DIR)
    key = normalise_voice(voice)
    files = _files_from_manifest(_read_manifest(directory), key)
    if not files:
        files = _files_from_directory(directory)
    return VoiceBank(directory=directory, voice=key, files=files)


def available_voices(root: Path | None = None) -> list[str]:
    """Voice keys that actually have audio on disk.

    A folder whose every file is empty is not offered: choosing it would give
    the player a voice that never speaks.
    """
    directory = root or resource_path(VOICE_DIR)
    return [
        key
        for key in VOICES
        if (directory / key).is_dir()
        and any(
            path.stat().st_size > 0
            for path in (directory / key).glob("*.mp3")
            if path.is_file()
        )
    ]


__all__ = [
    "DEFAULT_VOICE",
    "MATCH_ANY",
    "MANIFEST",
    "VOICES",
    "VOICE_DIR",
    "VoiceBank",
    "available_voices",
    "load_voice_bank",
    "normalise_voice",
    "voice_title",
]

#: Placeholder kept for callers that filter by phrase key; matches any phrase.
MATCH_ANY = "*"

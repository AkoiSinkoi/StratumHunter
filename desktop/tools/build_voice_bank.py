"""Generate the narrator's audio bank ahead of time.

The narrator does not synthesise speech at runtime, and the reason is measured
rather than aesthetic: the phrases are fixed, one file is about 30 KB, and
network synthesis in flight would add 0.3-1 s of latency plus a dependency on
a service that can be down exactly when the player needs it.  Generating once,
at build time, removes both.

Two voices are produced, so the player can pick in settings:

* ``ru-RU-DmitryNeural`` -- male
* ``ru-RU-SvetlanaNeural`` -- female

``edge-tts`` is a build-time tool only; it never enters the shipped app.

Usage::

    python tools/build_voice_bank.py
    python tools/build_voice_bank.py --voice ru-RU-SvetlanaNeural
    python tools/build_voice_bank.py --check      # verify, do not write
"""

from __future__ import annotations

import argparse
import asyncio
import hashlib
import json
import sys
from datetime import UTC, datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from stratum_desktop.narration_phrases import all_phrases  # noqa: E402

#: Voices the bank is built for. ``key`` names the folder under data/voice.
VOICES: dict[str, str] = {
    "dmitry": "ru-RU-DmitryNeural",
    "svetlana": "ru-RU-SvetlanaNeural",
}

DEFAULT_TARGET = (
    Path(__file__).resolve().parent.parent / "stratum_desktop" / "data" / "voice"
)

#: Speech rate is left at the voice default: this edge-tts version answers a
#: ``rate`` argument with ``NoAudioReceived`` for every value, including the
#: documented ``"+10%"`` form.  Pitch is accepted and is the only knob used.
RATE = ""
#: Slightly raised pitch reads as more alert without sounding synthetic.
PITCH = "+0Hz"

#: How many times one phrase is retried inside a single run.
#:
#: ``NoAudioReceived`` is not a property of the text: the same sentence fails
#: ten times in a row and then succeeds on the eleventh, while a neighbouring
#: one passes first time.  Measured on the shipped bank, two phrases needed 4
#: and 9 rounds of the whole build to produce audio at all.  A build-time tool
#: can afford to grind; the app never calls this.
ATTEMPTS = 12


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(65536), b""):
            digest.update(chunk)
    return digest.hexdigest()


async def _speak(text: str, voice: str, target: Path) -> None:
    """Write one phrase as MP3, retrying the service's flaky failures.

    ``edge-tts`` derives the output format from the target path's suffix, so
    ``save()`` on a path without ``.mp3`` returns no audio at all.  The suffix
    is therefore required here, not cosmetic.

    ``NoAudioReceived`` shows up intermittently for perfectly valid input --
    the service answers with an empty stream on some requests.  Retrying is
    the documented workaround, and a build-time tool can afford the wait.
    """
    import edge_tts

    if target.suffix.lower() != ".mp3":
        raise ValueError(f"нужно расширение .mp3: {target}")
    options: dict[str, str] = {}
    if PITCH:
        options["pitch"] = PITCH
    last: Exception | None = None
    for attempt in range(ATTEMPTS):
        try:
            communicate = edge_tts.Communicate(text, voice, **options)
            await communicate.save(str(target))
            if target.is_file() and target.stat().st_size > 0:
                return
        except Exception as exc:  # noqa: BLE001 - retried below
            last = exc
        await asyncio.sleep(1.0 + attempt)
    if last is not None:
        raise last
    raise RuntimeError("сервис вернул пустой файл")


async def _speak_all(
    jobs: list[tuple[str, str, Path]], *, pause: float
) -> list[tuple[Path, str]]:
    """Generate every phrase on one event loop; return the failures.

    One loop for the whole run, not one per phrase: ``asyncio.run`` builds and
    tears down a loop each call, which is slow and makes the client reconnect
    for every line.  Measured, the difference is minutes versus seconds.
    """
    failures: list[tuple[Path, str]] = []
    for index, (text, voice, target) in enumerate(jobs, start=1):
        try:
            await _speak(text, voice, target)
        except Exception as exc:  # noqa: BLE001 - reported, run continues
            failures.append((target, f"{type(exc).__name__}: {exc}"))
        else:
            print(
                f"  [{index}/{len(jobs)}] {target.parent.name}/{target.name} "
                f"{target.stat().st_size} байт"
            )
        if pause and index < len(jobs):
            await asyncio.sleep(pause)
    return failures


def _has_audio(path: Path) -> bool:
    """A phrase counts as generated only when the file has bytes in it.

    ``edge-tts`` can answer with an empty stream and still leave the file
    behind: the run reports success, ``save()`` returns, and the phrase is
    silent forever.  Size is the cheapest reliable signal, and it makes the
    existing "skip what is already there" rule safe to keep.
    """
    try:
        return path.is_file() and path.stat().st_size > 0
    except OSError:
        return False


def build(
    *,
    voices: dict[str, str],
    target: Path,
    overwrite: bool,
    check: bool,
) -> int:
    phrases = all_phrases()
    print(f"фраз в наборе: {len(phrases)}")
    for phrase in phrases:
        print(f"  {phrase.key:28} {phrase.text}")

    total_bytes = 0
    generated = 0
    manifest_voices: dict[str, dict[str, object]] = {}

    # Collect the work first so the whole run shares one event loop.
    jobs: list[tuple[str, str, Path]] = []
    for folder, voice in voices.items():
        directory = target / folder
        if not check:
            directory.mkdir(parents=True, exist_ok=True)
        for phrase in phrases:
            path = directory / f"{phrase.stem}.mp3"
            # Retry empty files as well as absent ones: a previous run may have
            # left a 0-byte file that would otherwise be skipped as "done".
            if not check and (overwrite or not _has_audio(path)):
                jobs.append((phrase.text, voice, path))

    if jobs:
        print(f"\nгенерирую файлов: {len(jobs)}")
        failures = asyncio.run(_speak_all(jobs, pause=0.4))
        generated = len(jobs) - len(failures)
        if failures:
            for path, detail in failures:
                print(
                    f"  ОШИБКА {path.parent.name}/{path.name}: {detail}",
                    file=sys.stderr,
                )
            print(
                f"не удалось: {len(failures)}; "
                "запустите повторно — уже готовые файлы не пересоздаются",
                file=sys.stderr,
            )

    for folder in voices:
        directory = target / folder
        entries: dict[str, dict[str, object]] = {}
        for phrase in phrases:
            path = directory / f"{phrase.stem}.mp3"
            if _has_audio(path):
                size = path.stat().st_size
                total_bytes += size
                entries[phrase.key] = {
                    "file": f"{phrase.stem}.mp3",
                    "text": phrase.text,
                    "bytes": size,
                    "sha256": _sha256(path),
                }
            else:
                entries[phrase.key] = {"file": f"{phrase.stem}.mp3", "missing": True}
                if check:
                    state = "ПУСТОЙ" if path.is_file() else "НЕТ ФАЙЛА"
                    print(
                        f"  {state} {folder}/{phrase.stem}.mp3", file=sys.stderr
                    )
        manifest_voices[folder] = {"voice": voice, "phrases": entries}

    print(
        f"\nсгенерировано файлов: {generated}; "
        f"всего на диске: {total_bytes / 1024:.0f} КБ"
    )

    if check:
        missing = [
            f"{folder}/{key}"
            for folder, data in manifest_voices.items()
            for key, entry in data["phrases"].items()  # type: ignore[union-attr]
            if entry.get("missing")
        ]
        if missing:
            print(f"отсутствует файлов: {len(missing)}", file=sys.stderr)
            return 1
        print("набор полный")
        return 0

    manifest = {
        "version": 1,
        "generated_at": datetime.now(UTC).isoformat(timespec="seconds"),
        "engine": "edge-tts",
        "rate": RATE,
        "pitch": PITCH,
        "voices": manifest_voices,
    }
    target.mkdir(parents=True, exist_ok=True)
    (target / "manifest.json").write_text(
        json.dumps(manifest, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
        newline="\n",
    )
    print(f"паспорт: {target / 'manifest.json'}")
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--target", type=Path, default=DEFAULT_TARGET, help="куда писать набор"
    )
    parser.add_argument(
        "--voice",
        action="append",
        choices=sorted(VOICES),
        help="голос для сборки; повторяемый, по умолчанию оба",
    )
    parser.add_argument("--overwrite", action="store_true", help="перезаписать файлы")
    parser.add_argument(
        "--check", action="store_true", help="только проверить, ничего не писать"
    )
    args = parser.parse_args(argv)

    selected = {
        key: value for key, value in VOICES.items() if not args.voice or key in args.voice
    }
    if not selected:
        parser.error("не выбран ни один голос")
    return build(
        voices=selected,
        target=args.target,
        overwrite=args.overwrite,
        check=args.check,
    )


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))

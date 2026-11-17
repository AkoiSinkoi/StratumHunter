"""Download an offline Spansh dump without freezing the window.

The download is written to ``<target>.part`` and only renamed to ``target``
after it has been checked, so a dropped connection never leaves a half file
where the app expects a usable dump.  Cancellation is cooperative: the worker
checks the event between chunks and removes the partial file.
"""

from __future__ import annotations

import gzip
import threading
import urllib.error
import urllib.request
from pathlib import Path
from typing import Callable, Protocol

CHUNK = 1 << 20
DEFAULT_TIMEOUT = 30.0
USER_AGENT = "StratumHunter/0.1 (+offline database)"


class DownloadError(RuntimeError):
    """The dump could not be downloaded or failed verification."""


class DownloadCancelled(RuntimeError):
    """The user stopped the download."""


class Progress(Protocol):
    def __call__(self, read: int, total: int | None, message: str) -> None: ...


def describe_size(value: int) -> str:
    size = float(max(0, value))
    for unit in ("Б", "КБ", "МБ", "ГБ"):
        if size < 1024 or unit == "ГБ":
            return f"{size:.1f} {unit}" if unit != "Б" else f"{int(size)} Б"
        size /= 1024
    return f"{size:.1f} ГБ"


def download(
    url: str,
    target: Path | str,
    *,
    progress: Progress | None = None,
    cancel: threading.Event | None = None,
    timeout: float = DEFAULT_TIMEOUT,
) -> Path:
    """Stream ``url`` to ``target``; return the verified path."""
    address = (url or "").strip()
    if not address.casefold().startswith(("http://", "https://", "file://")):
        raise DownloadError(
            "Нужен адрес http://, https:// или file:// — другого транспорта нет"
        )
    destination = Path(target)
    destination.parent.mkdir(parents=True, exist_ok=True)
    partial = destination.with_name(destination.name + ".part")
    if partial.exists():
        partial.unlink()

    request = urllib.request.Request(address, headers={"User-Agent": USER_AGENT})
    read = 0
    total: int | None = None
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            header = response.headers.get("Content-Length")
            try:
                total = int(header) if header else None
            except (TypeError, ValueError):
                total = None
            with partial.open("wb") as handle:
                while True:
                    _check_cancel(cancel)
                    block = response.read(CHUNK)
                    if not block:
                        break
                    handle.write(block)
                    read += len(block)
                    if progress is not None:
                        progress(read, total, _message(read, total))
    except DownloadCancelled:
        _remove(partial)
        raise
    except (urllib.error.URLError, OSError) as exc:
        _remove(partial)
        raise DownloadError(f"Загрузка не удалась: {exc}") from exc

    if cancel is not None and cancel.is_set():
        _remove(partial)
        raise DownloadCancelled("Загрузка отменена")
    if read == 0:
        _remove(partial)
        raise DownloadError("Сервер вернул пустой файл")
    if total is not None and read < total:
        _remove(partial)
        raise DownloadError(
            f"Файл недокачан: {describe_size(read)} из {describe_size(total)}"
        )
    verify_download(partial, destination.name)
    partial.replace(destination)
    return destination


def verify_download(path: Path, name: str | None = None) -> None:
    """A cheap sanity check before the importer spends minutes on the file."""
    label = (name or path.name).casefold()
    try:
        size = path.stat().st_size
    except OSError as exc:
        raise DownloadError(f"Файл не найден: {path}") from exc
    if size == 0:
        raise DownloadError("Файл пустой")
    try:
        with path.open("rb") as handle:
            magic = handle.read(4)
    except OSError as exc:
        raise DownloadError(f"Файл не читается: {exc}") from exc
    if label.endswith((".gz", ".tgz")) and magic[:2] != b"\x1f\x8b":
        raise DownloadError("Файл не похож на gzip-дамп (нет сигнатуры 1f 8b)")
    if label.endswith((".json", ".jsonl")) and not magic.lstrip().startswith(
        (b"{", b"[")
    ):
        raise DownloadError("Файл не похож на JSON-дамп")


def gzip_is_complete(path: Path) -> bool:
    """Whether a gzip file reaches its end without corrupting."""
    try:
        with gzip.open(path, "rb") as handle:
            while handle.read(CHUNK):
                pass
        return True
    except (OSError, EOFError):
        return False


def _check_cancel(cancel: threading.Event | None) -> None:
    if cancel is not None and cancel.is_set():
        raise DownloadCancelled("Загрузка отменена")


def _remove(path: Path) -> None:
    try:
        if path.exists():
            path.unlink()
    except OSError:
        pass


def _message(read: int, total: int | None) -> str:
    if total:
        percent = min(100, int(read * 100 / total)) if total else 0
        return (
            f"Скачано {describe_size(read)} из {describe_size(total)} "
            f"({percent}%)"
        )
    return f"Скачано {describe_size(read)}"


__all__ = [
    "DEFAULT_TIMEOUT",
    "DownloadCancelled",
    "DownloadError",
    "describe_size",
    "download",
    "gzip_is_complete",
    "verify_download",
]

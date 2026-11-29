"""Check GitHub for a newer build and replace the running executable.

Why releases rather than a git pull: the commander who flies the second copy has
no Python, no virtualenv and no build tools.  He must be able to take a new
build as a file.

The repository is public, so no token is needed: ``releases/latest`` answers
anonymously.  The download is verified twice -- length from the release asset
and SHA256 from the ``digest`` field GitHub publishes -- because a truncated
52 MB executable that starts and dies is worse than a refused update.

The running executable cannot replace itself on Windows: it is locked while it
runs.  So the swap is done by a small helper that waits for this process to exit,
moves the new file over the old one and starts it again.  That helper is written
to a temporary file, not shipped as a second binary.
"""

from __future__ import annotations

import hashlib
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
from dataclasses import dataclass, field
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen

REPO = "AkoiSinkoi/StratumHunter"
API_ROOT = f"https://api.github.com/repos/{REPO}"
USER_AGENT = "StratumHunterDesktop/0.1"

#: GitHub refuses API calls without a User-Agent.
REQUEST_TIMEOUT = 30.0
DOWNLOAD_TIMEOUT = 300.0


def parse_version(text: str) -> tuple[int, ...]:
    """``v0.2.0`` -> ``(0, 2, 0)``; anything unparsable sorts as zero."""
    cleaned = str(text or "").strip().lstrip("vV")
    parts: list[int] = []
    for chunk in cleaned.replace("-", ".").split("."):
        digits = ""
        for char in chunk:
            if char.isdigit():
                digits += char
            else:
                break
        if digits:
            parts.append(int(digits))
        else:
            break
    return tuple(parts) if parts else (0,)


def is_newer(candidate: str, current: str) -> bool:
    """True when ``candidate`` is a later version than ``current``."""
    return parse_version(candidate) > parse_version(current)


@dataclass(frozen=True, slots=True)
class Release:
    """One published build, as the updater needs it."""

    tag: str = ""
    name: str = ""
    published_at: str = ""
    notes: str = ""
    asset_url: str = ""
    asset_size: int = 0
    asset_name: str = ""
    digest: str = ""
    error: str = ""

    @property
    def known(self) -> bool:
        return bool(self.tag) and not self.error

    @property
    def has_asset(self) -> bool:
        return bool(self.asset_url)


@dataclass
class UpdateState:
    """What the settings card shows, and what the buttons act on."""

    current_version: str = ""
    current_build: str = ""
    latest: Release = field(default_factory=Release)
    checked: bool = False
    checked_at: str = ""
    message: str = ""
    downloaded: Path | None = None

    @property
    def available(self) -> bool:
        return self.latest.known and is_newer(self.latest.tag, self.current_version)


def parse_release(payload: object) -> Release:
    """Read one ``/releases/latest`` answer, keeping only what matters."""
    if not isinstance(payload, dict):
        return Release(error="пустой ответ")
    tag = str(payload.get("tag_name") or "").strip()
    if not tag:
        return Release(error="в релизе нет tag_name")
    assets = payload.get("assets")
    chosen: dict | None = None
    if isinstance(assets, list):
        for asset in assets:
            if not isinstance(asset, dict):
                continue
            name = str(asset.get("name") or "")
            if name.casefold().endswith(".exe"):
                chosen = asset
                break
    if chosen is None:
        return Release(
            tag=tag,
            name=str(payload.get("name") or tag),
            published_at=str(payload.get("published_at") or ""),
            notes=str(payload.get("body") or ""),
            error="в релизе нет .exe",
        )
    return Release(
        tag=tag,
        name=str(payload.get("name") or tag),
        published_at=str(payload.get("published_at") or ""),
        notes=str(payload.get("body") or ""),
        asset_url=str(chosen.get("browser_download_url") or ""),
        asset_size=int(chosen.get("size") or 0),
        asset_name=str(chosen.get("name") or ""),
        digest=str(chosen.get("digest") or ""),
    )


def latest_release(*, timeout: float = REQUEST_TIMEOUT) -> Release:
    """Ask GitHub for the newest release; return an explained failure otherwise."""
    request = Request(
        f"{API_ROOT}/releases/latest",
        headers={"User-Agent": USER_AGENT, "Accept": "application/vnd.github+json"},
    )
    try:
        with urlopen(request, timeout=timeout) as response:
            payload = json.loads(response.read().decode("utf-8"))
    except HTTPError as exc:
        if exc.code == 404:
            return Release(error="релизов пока нет")
        return Release(error=f"GitHub ответил {exc.code}")
    except URLError as exc:
        return Release(error=f"GitHub недоступен ({exc.reason})")
    except (TimeoutError, OSError) as exc:
        return Release(error=f"сеть недоступна ({type(exc).__name__})")
    except ValueError:
        return Release(error="ответ не JSON")
    return parse_release(payload)


def download(
    release: Release,
    target: Path,
    *,
    timeout: float = DOWNLOAD_TIMEOUT,
    progress=None,
) -> Path | None:
    """Download the release asset, verifying length and SHA256.

    Returns the written path, or ``None`` when the file had to be discarded.
    The verification is deliberately strict: an interrupted 52 MB download that
    is not detected produces an application that fails at startup, which costs
    the commander far more than a refused update.
    """
    if not release.has_asset:
        return None
    request = Request(release.asset_url, headers={"User-Agent": USER_AGENT})
    target.parent.mkdir(parents=True, exist_ok=True)
    digest = hashlib.sha256()
    written = 0
    try:
        with urlopen(request, timeout=timeout) as response, target.open("wb") as handle:
            expected = release.asset_size or int(
                response.headers.get("Content-Length") or 0
            )
            while True:
                chunk = response.read(1 << 20)
                if not chunk:
                    break
                handle.write(chunk)
                digest.update(chunk)
                written += len(chunk)
                if progress is not None and expected:
                    progress(min(1.0, written / expected))
    except (HTTPError, URLError, TimeoutError, OSError):
        target.unlink(missing_ok=True)
        return None

    if release.asset_size and written != release.asset_size:
        target.unlink(missing_ok=True)
        return None
    if release.digest.startswith("sha256:"):
        if digest.hexdigest() != release.digest.split(":", 1)[1].strip().lower():
            target.unlink(missing_ok=True)
            return None
    return target


def current_executable() -> Path | None:
    """The file to replace: the frozen EXE, or the entry script under Python.

    ``sys.executable`` points at ``python.exe`` when running from source, so a
    self-update would overwrite the interpreter.  Only a frozen build may be
    replaced, and the caller is told so by ``None`` in that case.
    """
    if getattr(sys, "frozen", False):
        return Path(sys.executable)
    return None


#: Batch helper: wait for this process, swap the file, start the new one.
#: Written in ASCII on purpose -- the console code page is not ours to choose.
_SWAP_SCRIPT = """@echo off
setlocal
set TARGET=__TARGET__
set SOURCE=__SOURCE__
set PID=__PID__
:wait
tasklist /FI "PID eq %PID%" 2>nul | find "%PID%" >nul
if not errorlevel 1 (
    timeout /t 1 /nobreak >nul
    goto wait
)
move /y "%SOURCE%" "%TARGET%" >nul 2>&1
if errorlevel 1 (
    del "%SOURCE%" >nul 2>&1
    exit /b 1
)
start "" "%TARGET%"
exit /b 0
"""


def build_swap_script(target: Path, source: Path, pid: int) -> str:
    """The batch text that replaces ``target`` once ``pid`` is gone."""
    return (
        _SWAP_SCRIPT.replace("__TARGET__", str(target))
        .replace("__SOURCE__", str(source))
        .replace("__PID__", str(pid))
    )


def schedule_replace(
    new_file: Path, *, target: Path | None = None, pid: int | None = None
) -> Path | None:
    """Write the helper, start it detached and return its path.

    The helper must not inherit this process's console, or closing the app would
    kill it before the move happens; ``DETACHED_PROCESS`` plus a hidden window is
    what keeps it alive for the second it needs.
    """
    destination = target or current_executable()
    if destination is None or not new_file.is_file():
        return None
    script = Path(tempfile.gettempdir()) / f"stratum-update-{os.getpid()}.bat"
    script.write_text(
        build_swap_script(destination, new_file, pid or os.getpid()),
        encoding="ascii",
        errors="replace",
    )
    flags = 0
    if hasattr(subprocess, "DETACHED_PROCESS"):
        flags |= subprocess.DETACHED_PROCESS
    if hasattr(subprocess, "CREATE_NEW_PROCESS_GROUP"):
        flags |= subprocess.CREATE_NEW_PROCESS_GROUP
    try:
        subprocess.Popen(
            ["cmd.exe", "/c", str(script)],
            creationflags=flags,
            close_fds=True,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
    except OSError:
        script.unlink(missing_ok=True)
        return None
    return script


def download_target(name: str = "StratumHunter.exe") -> Path:
    """Where a downloaded build waits until the swap runs."""
    folder = Path(tempfile.gettempdir()) / "stratum-update"
    folder.mkdir(parents=True, exist_ok=True)
    return folder / name


def check(current_version: str, current_build: str = "") -> UpdateState:
    """One full check: ask GitHub, compare, explain."""
    state = UpdateState(current_version=current_version, current_build=current_build)
    release = latest_release()
    state.latest = release
    state.checked = True
    state.checked_at = time.strftime("%Y-%m-%d %H:%M:%S")
    if release.error:
        state.message = release.error
        return state
    if is_newer(release.tag, current_version):
        state.message = (
            f"доступна версия {release.tag}"
            + (f" (сейчас {current_version})" if current_version else "")
        )
    else:
        state.message = f"установлена последняя версия ({current_version})"
    return state


__all__ = [
    "API_ROOT",
    "REPO",
    "Release",
    "UpdateState",
    "build_swap_script",
    "check",
    "current_executable",
    "download",
    "download_target",
    "is_newer",
    "latest_release",
    "parse_release",
    "parse_version",
    "schedule_replace",
]

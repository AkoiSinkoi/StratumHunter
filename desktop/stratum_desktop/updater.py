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
        """True when GitHub named a release, whether or not it carries a file.

        Separate from :attr:`has_asset` on purpose: "there is no release" and
        "there is a release but no executable attached" are different problems
        with different fixes, and the settings card says which one it hit.
        """
        return bool(self.tag)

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
        """A newer release **with a file to install**.

        A release whose asset upload failed must not light up the download
        button: the button would then do nothing, which is exactly the sort of
        silent dead end this updater exists to avoid.
        """
        return (
            self.latest.known
            and self.latest.has_asset
            and is_newer(self.latest.tag, self.current_version)
        )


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


def parse_digest(value: object) -> str:
    """The expected SHA256 as bare lowercase hex, or ``""`` when unreadable.

    GitHub writes ``sha256:<hex>``, but the scheme's case is not guaranteed by
    anything we control.  The old check fired only on the exact lowercase
    prefix, so a ``SHA256:`` digest was accepted with **no verification at
    all**.  Anything that is not a well-formed SHA256 yields ``""``, and the
    caller treats that as a refusal rather than a pass.
    """
    text = str(value or "").strip()
    if not text:
        return ""
    if ":" in text:
        scheme, _, rest = text.partition(":")
        if scheme.strip().casefold() != "sha256":
            return ""
        text = rest
    text = text.strip().lower()
    if len(text) != 64 or any(char not in "0123456789abcdef" for char in text):
        return ""
    return text


def _discard(path: Path) -> None:
    """Remove a rejected download without raising into the caller.

    ``Path.unlink`` can fail on Windows -- a scanner holding the file, a path
    that became invalid.  Letting that escape kills the worker thread, and the
    settings card then waits forever for a signal that never arrives.
    """
    try:
        path.unlink(missing_ok=True)
    except OSError:
        pass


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

    A missing or malformed ``digest`` is a **refusal**, not a skip: an asset
    that cannot be verified is an asset that will not be run.
    """
    if not release.has_asset:
        return None
    expected_digest = parse_digest(release.digest)
    if not expected_digest:
        # No trustworthy hash means no way to tell a good build from a tampered
        # one; refuse instead of installing blind.
        return None
    if not str(release.asset_url).lower().startswith("https://"):
        # The digest travels through the same channel as the file, so plain
        # HTTP would let anyone replace both.  GitHub always serves https.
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
        _discard(target)
        return None

    if release.asset_size and written != release.asset_size:
        _discard(target)
        return None
    if written <= 0:
        _discard(target)
        return None
    if digest.hexdigest() != expected_digest:
        _discard(target)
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


def holder_pid() -> int:
    """The process that actually keeps the EXE locked.

    A PyInstaller onefile build runs as **two** processes: a bootloader that
    unpacks the archive and keeps the file open, and the child that runs the
    application.  ``os.getpid()`` inside the app is the child, so waiting for it
    leaves the bootloader alive for another 40-160 ms -- and ``Remove-Item`` in
    that window fails with "access denied".  Measured 2026-11-30 on the shipped
    EXE:

        pid=50272 parent=49808  -> bootloader, holds the file
        pid= 6800 parent=50272  -> child, os.getpid()

    The bootloader is therefore the parent of this process in a frozen build.
    Under Python (developer run) there is no bootloader and the caller's own pid
    is correct, so the two are kept apart explicitly.
    """
    if getattr(sys, "frozen", False):
        parent = os.getppid()
        if parent > 0:
            return parent
    return os.getpid()


#: PowerShell helper: wait for this process, swap the file, start the new one.
#:
#: The first version of this was a .bat that polled ``tasklist | find`` and slept
#: with ``timeout``.  It hung forever on a Russian Windows: ``timeout`` reads the
#: console and a detached process has none, so the loop never advanced and the
#: swap never happened -- measured 2026-11-29, two stuck ``cmd.exe`` processes
#: and an application that closed without being replaced.  PowerShell cmdlets are
#: locale-independent and ``Wait-Process`` has a timeout, so a stuck wait fails
#: loudly instead of hanging.
#:
#: ``__PID__`` is the process to wait for; ``__LOG__`` receives one line per step
#: so a failed swap leaves evidence instead of silence.
#:
#: The swap is a single ``[IO.File]::Replace``, not remove-then-move.  The old
#: version deleted the target first and moved the new file after it: when the
#: move failed (file locked by a scanner, different volume, no space) the user
#: was left with **no executable at all** and no backup -- measured 2026-11-29.
#: ``File.Replace`` writes a destination backup and swaps atomically, so a
#: failure leaves the previous binary in place and untouched.
#:
#: ``__BACKUP__`` receives the previous binary.  On any failure the backup is
#: restored over the target, so a failed update cannot brick the install; the
#: backup is removed only after the new file is confirmed present.
_SWAP_SCRIPT = """$ErrorActionPreference = 'Stop'
$target = '__TARGET__'
$source = '__SOURCE__'
$backup = '__BACKUP__'
$pidToWait = __PID__
$log = '__LOG__'
function Note([string]$text) {
    Add-Content -LiteralPath $log -Value ("{0} {1}" -f (Get-Date -Format 'HH:mm:ss'), $text)
}
function Restore {
    # Put the previous binary back; only meaningful when the backup exists.
    if ((Test-Path -LiteralPath $backup) -and -not (Test-Path -LiteralPath $target)) {
        Copy-Item -LiteralPath $backup -Destination $target -Force
        Note 'restored the previous binary from backup'
    }
    Remove-Item -LiteralPath $source -Force -ErrorAction SilentlyContinue
}
try {
    Note "waiting for pid $pidToWait"
    $waited = 0
    while ($true) {
        $alive = Get-Process -Id $pidToWait -ErrorAction SilentlyContinue
        if (-not $alive) { break }
        Start-Sleep -Milliseconds 400
        $waited += 400
        if ($waited -ge 60000) { throw "process $pidToWait still running after 60s" }
    }
    Note 'process exited, replacing file'

    if (-not (Test-Path -LiteralPath $source)) { throw "download is missing: $source" }
    if (-not (Test-Path -LiteralPath $target)) {
        # Nothing to replace (first install into this path): a plain move is
        # the whole job, and there is no previous binary to lose.
        Move-Item -LiteralPath $source -Destination $target
        Note 'installed (no previous file)'
    } else {
        # File.Replace keeps the old binary as $backup and swaps in one step.
        # It can still lose the race with a lingering handle, so it is retried:
        # the bootloader may outlive the child by a moment even after the wait.
        $replaced = $false
        for ($attempt = 1; $attempt -le 10; $attempt++) {
            try {
                [IO.File]::Replace($source, $target, $backup, $true)
                $replaced = $true
                break
            } catch {
                Note ("replace attempt $attempt failed: " + $_.Exception.Message)
                Start-Sleep -Milliseconds 300
            }
        }
        if (-not $replaced) { throw "could not replace $target after 10 attempts" }
        Note 'replaced, previous binary kept as backup'
    }

    if (-not (Test-Path -LiteralPath $target)) { throw "target missing after replace" }
    $size = (Get-Item -LiteralPath $target).Length
    if ($size -le 0) { throw "target is empty after replace" }
    Note "new file is $size bytes"

    Remove-Item -LiteralPath $backup -Force -ErrorAction SilentlyContinue
    Start-Process -FilePath $target
    Note 'restarted'
} catch {
    Note ("FAILED: " + $_.Exception.Message)
    Restore
    exit 1
}
"""


def backup_path(target: Path) -> Path:
    """Where the previous binary is kept while the swap runs."""
    return target.with_name(target.name + ".old")


def _ps_quote(value: str) -> str:
    """One-quoted PowerShell literal, escaped.

    Paths reach the script verbatim, and a Windows path may legally contain an
    apostrophe (``C:\\O'Brien\\...``).  Without doubling it, the script is a
    syntax error and the swap silently never runs.
    """
    return "'" + str(value).replace("'", "''") + "'"


def build_swap_script(target: Path, source: Path, pid: int, log: Path | None = None) -> str:
    """The PowerShell text that replaces ``target`` once ``pid`` is gone."""
    log_path = log or Path(tempfile.gettempdir()) / "stratum-update.log"
    return (
        _SWAP_SCRIPT.replace("__TARGET__", _ps_quote(target)[1:-1])
        .replace("__SOURCE__", _ps_quote(source)[1:-1])
        .replace("__BACKUP__", _ps_quote(backup_path(target))[1:-1])
        .replace("__LOG__", _ps_quote(log_path)[1:-1])
        .replace("__PID__", str(int(pid)))
    )


def schedule_replace(
    new_file: Path, *, target: Path | None = None, pid: int | None = None
) -> Path | None:
    """Write the helper, start it detached and return its path.

    The helper must survive this process exiting, which is the point: the running
    executable is locked on Windows and can only be replaced once it is gone.
    ``CREATE_NO_WINDOW`` keeps a console from flashing up; it still gets its own
    process, so closing the application does not take it down.

    ``powershell.exe`` is used rather than ``pwsh.exe`` because the former is
    present on every supported Windows, while PowerShell 7 is an extra install.
    """
    destination = target or current_executable()
    if destination is None or not new_file.is_file():
        return None
    folder = Path(tempfile.gettempdir())
    log = folder / "stratum-update.log"
    script = folder / f"stratum-update-{os.getpid()}.ps1"
    try:
        script.write_text(
            build_swap_script(destination, new_file, pid or holder_pid(), log),
            encoding="utf-8-sig",
            errors="replace",
        )
    except OSError:
        return None
    flags = 0
    for name in ("CREATE_NO_WINDOW", "CREATE_NEW_PROCESS_GROUP"):
        flags |= getattr(subprocess, name, 0)
    try:
        subprocess.Popen(
            [
                "powershell.exe",
                "-NoProfile",
                "-NonInteractive",
                "-ExecutionPolicy",
                "Bypass",
                "-WindowStyle",
                "Hidden",
                "-File",
                str(script),
            ],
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


def check(
    current_version: str,
    current_build: str = "",
    *,
    timeout: float = REQUEST_TIMEOUT,
) -> UpdateState:
    """One full check: ask GitHub, compare, explain.

    ``timeout`` is exposed because a window that closes while a check is in
    flight must not wait the full default: the caller passes something it can
    afford, and the shared default stays right for a command-line use.
    """
    state = UpdateState(current_version=current_version, current_build=current_build)
    release = latest_release(timeout=timeout)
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


def update_log_path() -> Path:
    """Where the swap helper writes its step-by-step log."""
    return Path(tempfile.gettempdir()) / "stratum-update.log"


@dataclass(frozen=True, slots=True)
class UpdateOutcome:
    """What the helper did the last time it ran.

    The helper survives the application exiting, so its result can only be read
    on the *next* start.  Without this the failure mode was silent: the window
    closed, the swap failed, and the commander saw an application that had
    simply vanished.  ``finished`` separates "the helper never ran" from "it ran
    and failed", which need different advice.
    """

    #: The log was written by this run.
    ran: bool = False
    #: The swap completed and the new build was started.
    replaced: bool = False
    #: The reason from the helper, when it failed.
    error: str = ""
    #: The previous binary was put back, so the install still works.
    restored: bool = False
    #: Raw lines, for the details view.
    lines: tuple[str, ...] = ()

    @property
    def failed(self) -> bool:
        return self.ran and not self.replaced

    def message(self) -> str:
        """One sentence a commander can act on."""
        if not self.ran:
            return ""
        if self.replaced:
            return "Обновление установлено при прошлом запуске."
        if self.restored:
            return (
                "Обновление не установилось, предыдущая версия восстановлена. "
                f"Причина: {self.error or 'неизвестна'}"
            )
        return (
            "Обновление не установилось, и файл не удалось восстановить. "
            f"Скачайте сборку вручную. Причина: {self.error or 'неизвестна'}"
        )


def read_update_log(path: Path | None = None) -> UpdateOutcome:
    """Read and interpret the helper's log from the previous run.

    The log is one ``HH:MM:SS step`` per line.  ``replaced``/``installed`` means
    success, ``FAILED:`` carries the reason, and ``restored`` means the rollback
    ran.  An absent or empty log means the helper never ran -- not that it
    failed, which is why ``ran`` is separate from ``replaced``.
    """
    source = path or update_log_path()
    try:
        text = source.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return UpdateOutcome()
    lines = tuple(line.rstrip() for line in text.splitlines() if line.strip())
    if not lines:
        return UpdateOutcome()

    replaced = False
    restored = False
    error = ""
    for line in lines:
        lowered = line.casefold()
        if "restored the previous binary" in lowered:
            restored = True
        if "fail" in lowered or "could not replace" in lowered:
            _, _, tail = line.partition("FAILED:")
            error = (tail or line).strip()
            continue
        if (
            "replaced, previous binary kept as backup" in lowered
            or "installed (no previous file)" in lowered
            or "restarted" in lowered
        ):
            replaced = True
    return UpdateOutcome(
        ran=True, replaced=replaced, error=error, restored=restored, lines=lines
    )


def clear_update_log(path: Path | None = None) -> None:
    """Remove the log once its outcome has been shown.

    Otherwise the same "update failed" banner reappears on every start, which
    trains the commander to ignore it.
    """
    try:
        (path or update_log_path()).unlink(missing_ok=True)
    except OSError:
        pass


__all__ = [
    "API_ROOT",
    "REPO",
    "Release",
    "UpdateOutcome",
    "UpdateState",
    "build_swap_script",
    "check",
    "clear_update_log",
    "current_executable",
    "download",
    "download_target",
    "is_newer",
    "latest_release",
    "parse_release",
    "parse_version",
    "read_update_log",
    "schedule_replace",
    "update_log_path",
]

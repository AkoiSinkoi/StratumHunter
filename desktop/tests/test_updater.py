"""Обновление: сравнение версий, разбор релиза, загрузка и скрипт подмены.

Механизм подмены был сломан в 0.2.0 и 0.2.1 и **ушёл в два релиза**, потому что
на него не было ни одного теста: .bat опрашивал `tasklist | find` и спал через
`timeout`, а `timeout` в отдельном процессе без консоли не возвращает значение,
поэтому цикл висел вечно.  Здесь закреплено то, что должно было быть с самого
начала, плюс проверка, что новый скрипт не содержит команд, зависящих от
консоли и локали.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from stratum_desktop import updater


# --------------------------------------------------------------------------- #
# Version comparison
# --------------------------------------------------------------------------- #


@pytest.mark.parametrize(
    ("text", "expected"),
    (
        ("v0.2.1", (0, 2, 1)),
        ("0.2.1", (0, 2, 1)),
        ("v1.10.3", (1, 10, 3)),
        ("v2.0.0-rc1", (2, 0, 0)),
        ("", (0,)),
        ("not-a-version", (0,)),
    ),
)
def test_version_parsing(text: str, expected: tuple[int, ...]) -> None:
    assert updater.parse_version(text) == expected


@pytest.mark.parametrize(
    ("candidate", "current", "newer"),
    (
        ("v0.2.1", "0.2.0", True),
        ("v0.2.0", "0.2.0", False),
        ("v0.1.9", "0.2.0", False),
        ("v0.2.10", "0.2.9", True),
        ("v1.0.0", "0.99.99", True),
    ),
)
def test_is_newer(candidate: str, current: str, newer: bool) -> None:
    assert updater.is_newer(candidate, current) is newer


# --------------------------------------------------------------------------- #
# Release parsing
# --------------------------------------------------------------------------- #


def _release_payload(*, with_exe: bool = True) -> dict:
    assets = [
        {
            "name": "notes.txt",
            "size": 10,
            "browser_download_url": "https://example.invalid/notes.txt",
        }
    ]
    if with_exe:
        assets.append(
            {
                "name": "StratumHunter.exe",
                "size": 54_000_000,
                "browser_download_url": "https://example.invalid/StratumHunter.exe",
                "digest": "sha256:abc123",
            }
        )
    return {
        "tag_name": "v0.2.2",
        "name": "Stratum Hunter 0.2.2",
        "published_at": "2026-11-29T17:00:00Z",
        "body": "notes",
        "assets": assets,
    }


def test_the_exe_asset_is_the_one_chosen() -> None:
    release = updater.parse_release(_release_payload())

    assert release.tag == "v0.2.2"
    assert release.asset_name == "StratumHunter.exe"
    assert release.asset_size == 54_000_000
    assert release.digest == "sha256:abc123"
    assert release.known is True
    assert release.has_asset is True


def test_a_release_without_an_exe_is_named_as_such() -> None:
    release = updater.parse_release(_release_payload(with_exe=False))

    # The release exists, so it is known; it simply carries nothing to install,
    # and the two facts are reported separately.
    assert release.known is True
    assert release.has_asset is False
    assert "exe" in release.error


def test_a_release_without_a_file_is_not_offered(monkeypatch) -> None:
    # A newer tag with no uploaded asset must not enable the download button:
    # the commander would press it and nothing would happen.
    monkeypatch.setattr(
        updater,
        "latest_release",
        lambda **_: updater.parse_release(_release_payload(with_exe=False)),
    )

    state = updater.check("0.2.0")

    assert state.latest.known is True
    assert state.available is False


def test_a_release_without_a_tag_is_refused() -> None:
    release = updater.parse_release({"assets": []})

    assert release.known is False
    assert release.error


def test_a_junk_payload_is_refused() -> None:
    assert updater.parse_release("nonsense").known is False


# --------------------------------------------------------------------------- #
# Update state
# --------------------------------------------------------------------------- #


def test_an_older_build_is_offered_the_newer_release(monkeypatch) -> None:
    monkeypatch.setattr(
        updater, "latest_release", lambda **_: updater.parse_release(_release_payload())
    )

    state = updater.check("0.2.0", "9b3376a")

    assert state.available is True
    assert "v0.2.2" in state.message
    assert state.checked is True


def test_the_same_version_is_not_an_update(monkeypatch) -> None:
    monkeypatch.setattr(
        updater, "latest_release", lambda **_: updater.parse_release(_release_payload())
    )

    state = updater.check("0.2.2")

    assert state.available is False
    assert "последняя" in state.message


def test_a_failed_check_says_why(monkeypatch) -> None:
    monkeypatch.setattr(
        updater,
        "latest_release",
        lambda **_: updater.Release(error="GitHub ответил 500"),
    )

    state = updater.check("0.2.1")

    assert state.available is False
    assert "500" in state.message


# --------------------------------------------------------------------------- #
# The swap script -- the part that broke in two releases
# --------------------------------------------------------------------------- #


def _script(**kwargs) -> str:
    return updater.build_swap_script(
        target=Path(r"C:\Apps\StratumHunter.exe"),
        source=Path(r"C:\Temp\new.exe"),
        pid=4242,
        log=Path(r"C:\Temp\swap.log"),
        **kwargs,
    )


def test_the_swap_script_uses_powershell_not_a_console_loop() -> None:
    # The old .bat polled `tasklist | find` and slept with `timeout`; the latter
    # never returns in a process without a console, which is why the swap hung.
    script = _script()

    assert "Wait-Process" in script or "Get-Process" in script
    assert "Move-Item" in script
    assert "Start-Process" in script
    assert "timeout /t" not in script
    assert "tasklist" not in script


def test_the_swap_script_replaces_atomically_and_keeps_a_backup() -> None:
    # The old script deleted the target and then moved the new file in.  When
    # the move failed the user had no executable at all and no backup, so the
    # swap is now one File.Replace with a kept previous binary.
    script = _script()

    assert "[IO.File]::Replace($source, $target, $backup, $true)" in script
    assert "$backup = '" in script
    # The destructive remove-then-move pair must be gone.
    assert "Remove-Item -LiteralPath $target -Force" not in script


def test_the_swap_script_restores_the_previous_binary_on_failure() -> None:
    script = _script()

    assert "function Restore" in script
    assert "restored the previous binary from backup" in script
    # Every failure path must run the restore before exiting.
    catch_block = script.split("catch {", 1)[-1]
    assert "Restore" in catch_block


def test_a_first_install_without_a_previous_file_still_works() -> None:
    # No target means there is nothing to lose: a plain move is correct there.
    script = _script()

    assert "installed (no previous file)" in script
    assert "Move-Item -LiteralPath $source -Destination $target" in script


def test_the_swap_script_retries_a_locked_target() -> None:
    # The bootloader can outlive the child by a moment, and a scanner can hold
    # the file: measured 2026-11-30, a held target needed four attempts.  One
    # bare Replace would fail outright.
    script = _script()

    assert "for ($attempt = 1; $attempt -le 10; $attempt++)" in script
    assert "could not replace" in script
    assert "Start-Sleep -Milliseconds 300" in script


def test_the_holder_is_the_parent_process_in_a_frozen_build(
    monkeypatch,
) -> None:
    # PyInstaller onefile runs a bootloader plus a child; the file is held by
    # the bootloader, which is this process's parent.  Waiting for os.getpid()
    # waited for the child and left the bootloader holding the file.
    import sys as _sys

    monkeypatch.setattr(_sys, "frozen", True, raising=False)
    monkeypatch.setattr(updater.os, "getppid", lambda: 777)
    monkeypatch.setattr(updater.os, "getpid", lambda: 888)

    assert updater.holder_pid() == 777


def test_the_holder_is_our_own_pid_under_python(monkeypatch) -> None:
    # No bootloader in a developer run, so the caller's pid is the right one.
    monkeypatch.setattr(updater.os, "getppid", lambda: 777)
    monkeypatch.setattr(updater.os, "getpid", lambda: 888)
    monkeypatch.delattr(updater.sys, "frozen", raising=False)

    assert updater.holder_pid() == 888


def test_the_swap_script_escapes_an_apostrophe_in_the_path() -> None:
    # A Windows path may contain an apostrophe; unescaped it breaks the string
    # literal and the script silently never runs.
    script = updater.build_swap_script(
        Path(r"C:\O'Brien\StratumHunter.exe"),
        Path(r"C:\Temp\new.exe"),
        1,
    )

    assert r"'C:\O''Brien\StratumHunter.exe'" in script


def test_the_swap_script_carries_the_paths_and_the_pid() -> None:
    script = _script()

    assert r"C:\Apps\StratumHunter.exe" in script
    assert r"C:\Temp\new.exe" in script
    assert "4242" in script


def test_the_swap_script_has_a_timeout_instead_of_waiting_forever() -> None:
    # A stuck wait must fail and say so, not hang the update silently.
    script = _script()

    assert "60000" in script or "60" in script
    assert "FAILED" in script


def test_the_swap_script_writes_a_log() -> None:
    script = _script()

    assert r"C:\Temp\swap.log" in script
    assert "Add-Content" in script


def test_the_swap_script_survives_a_non_ascii_path(tmp_path: Path) -> None:
    # Cyrillic in a path is normal on a Russian Windows; the helper is written
    # as UTF-8 with a BOM so PowerShell 5.1 reads it correctly.
    script = updater.build_swap_script(
        Path(r"C:\Папка\StratumHunter.exe"),
        Path(r"C:\Temp\новый.exe"),
        1,
        tmp_path / "swap.log",
    )

    assert "Папка" in script
    assert "новый" in script


# --------------------------------------------------------------------------- #
# Integrity: a digest we cannot verify must refuse, never skip
# --------------------------------------------------------------------------- #

_HEX = "a" * 64


@pytest.mark.parametrize(
    ("raw", "expected"),
    (
        (f"sha256:{_HEX}", _HEX),
        (f"SHA256:{_HEX}", _HEX),
        (f"Sha256:{_HEX}", _HEX),
        (_HEX, _HEX),
        (f"sha256:{'A' * 64}", _HEX),
    ),
)
def test_a_valid_digest_is_normalised(raw: str, expected: str) -> None:
    assert updater.parse_digest(raw) == expected


@pytest.mark.parametrize(
    "raw",
    (
        "",
        None,
        "sha256:",
        "md5:" + "a" * 32,
        "sha256:xyz",
        "sha256:" + "a" * 63,
        "sha256:" + "a" * 65,
        "sha256:" + "g" * 64,
    ),
)
def test_an_unreadable_digest_is_refused(raw: object) -> None:
    # The old check only fired on the exact lowercase `sha256:` prefix, so an
    # uppercase scheme passed with no verification at all.  Anything we cannot
    # read as a SHA256 now yields "", and the caller refuses.
    assert updater.parse_digest(raw) == ""


def _release(**overrides: object) -> updater.Release:
    values: dict[str, object] = {
        "tag": "v9.9.9",
        "asset_url": "https://example.test/StratumHunter.exe",
        "asset_size": 0,
        "asset_name": "StratumHunter.exe",
        "digest": f"sha256:{_HEX}",
    }
    values.update(overrides)
    return updater.Release(**values)  # type: ignore[arg-type]


@pytest.mark.parametrize(
    "digest",
    ("", "SHA256:", "md5:" + "a" * 32, "sha256:not-a-hash"),
)
def test_download_refuses_a_release_without_a_usable_digest(
    tmp_path: Path, digest: str
) -> None:
    # Fail closed: no trustworthy hash, no download.  The request must not even
    # be attempted, so no file appears.
    target = tmp_path / "downloaded.exe"

    result = updater.download(_release(digest=digest), target)

    assert result is None
    assert not target.exists()


def test_download_refuses_plain_http(tmp_path: Path) -> None:
    # The digest travels through the same channel as the file: over plain HTTP
    # anyone could replace both, so the scheme is enforced in code.
    target = tmp_path / "downloaded.exe"

    result = updater.download(
        _release(asset_url="http://example.test/StratumHunter.exe"), target
    )

    assert result is None
    assert not target.exists()


def test_discard_never_raises_when_the_file_is_gone(tmp_path: Path) -> None:
    # Rejection paths call this; an OSError escaping here killed the worker
    # thread and left the settings card waiting on a signal forever.
    updater._discard(tmp_path / "does-not-exist.exe")

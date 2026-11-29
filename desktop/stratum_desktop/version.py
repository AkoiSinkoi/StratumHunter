"""Which build is this, and where does it come from?

A version number alone cannot answer "is my copy older": ``0.1.0`` is written by
hand and two builds of it can differ by a week of fixes.  The commit hash is the
honest answer, so the build script stamps it into the frozen executable and the
settings card shows it.

Under Python the stamp is absent, and ``build_stamp`` says so rather than
inventing one: the value must never look like a real commit when it is not.
"""

from __future__ import annotations

import os

from . import __version__

#: Written by ``build_exe.ps1`` through ``--add-data`` as ``build.txt``; the
#: content is ``<full commit hash> <commit date>`` on one line.
STAMP_FILE = "build.txt"


def build_stamp() -> str:
    """``<short hash> <date>`` for a frozen build, or an empty string.

    Both the packaged file and the environment variable are checked: the first
    covers the shipped EXE, the second covers a local build run by the developer
    without repackaging.
    """
    stamped = os.environ.get("STRATUM_BUILD", "").strip()
    if stamped:
        return stamped
    try:
        from .settings import resource_path

        path = resource_path(STAMP_FILE)
    except Exception:  # noqa: BLE001 - a missing stamp must never crash a page
        return ""
    try:
        text = path.read_text(encoding="utf-8").strip()
    except OSError:
        return ""
    if not text:
        return ""
    parts = text.split()
    if not parts:
        return ""
    short = parts[0][:7]
    date = parts[1] if len(parts) > 1 else ""
    return f"{short} {date}".strip()


def describe() -> str:
    """One line for the settings card and the self-test report."""
    stamp = build_stamp()
    return f"{__version__}" + (f" · сборка {stamp}" if stamp else " · из исходников")


__all__ = ["STAMP_FILE", "build_stamp", "describe"]

"""Schema versions for the files the app owns.

Every persisted artefact -- ``settings.json``, ``model.json`` and each line of
``observations.jsonl`` -- carries ``schema_version``.  The rules are the same
for all three:

* files written before versioning existed have no field; they are read as
  version ``0`` and migrated in memory, and the next save writes the current
  number;
* a file written by a newer build is **refused**, not guessed at: the app
  keeps working with defaults (settings), the prior (model) or the remaining
  lines (observations) and says so;
* migrations are explicit steps keyed by the version they upgrade *from*.

Version ``0`` and version ``1`` have the same layout -- version 1 only adds the
marker.  Version 2 adds the mode and neutron fields, so ``_MIGRATIONS[1]``
copies the old Stratum jump range into ``neutron_jump_range``.  When a layout
changes, add a step to ``_MIGRATIONS`` instead of making the readers tolerant
of both shapes.
"""

from __future__ import annotations

import json
import os
from collections.abc import Callable
from pathlib import Path
from typing import Any

CURRENT_SCHEMA_VERSION = 2
LEGACY_SCHEMA_VERSION = 0


class UnsupportedSchema(ValueError):
    """A payload carries a version this build must not reinterpret."""

    def __init__(self, version: Any) -> None:
        self.version = version
        super().__init__(f"schema_version={version!r} не поддерживается")


def schema_version(payload: dict[str, Any]) -> int:
    """Return a validated version; a missing field means a legacy file."""
    raw = payload.get("schema_version", LEGACY_SCHEMA_VERSION)
    if isinstance(raw, bool):
        raise UnsupportedSchema(raw)
    if isinstance(raw, int):
        version = raw
    elif isinstance(raw, str) and raw.strip().isdigit():
        version = int(raw.strip())
    else:
        raise UnsupportedSchema(raw)
    if version < LEGACY_SCHEMA_VERSION or version > CURRENT_SCHEMA_VERSION:
        raise UnsupportedSchema(raw)
    return version


#: Upgrades keyed by the version they read.  Version 0 has the version-1
#: layout, so the same step also upgrades files written before versioning.
def _migrate_v1(payload: dict[str, Any]) -> dict[str, Any]:
    result = dict(payload)
    result.setdefault("mode", "stratum")
    result.setdefault("neutron_start_system", "")
    result.setdefault("neutron_end_system", "")
    result.setdefault("neutron_jump_range", payload.get("jump_range", 20.0))
    result.setdefault("neutron_use_neutron", True)
    result.setdefault("neutron_objective", "min_jumps")
    result.setdefault("neutron_use_injections", False)
    return result


_MIGRATIONS: dict[int, Callable[[dict[str, Any]], dict[str, Any]]] = {
    1: _migrate_v1,
}


def migrate(payload: dict[str, Any]) -> dict[str, Any]:
    """Validate ``payload`` and return a copy stamped with the current version."""
    version = schema_version(payload)
    result = dict(payload)
    while version < CURRENT_SCHEMA_VERSION:
        step = _MIGRATIONS.get(version)
        if step is not None:
            result = step(result)
        version += 1
    result["schema_version"] = CURRENT_SCHEMA_VERSION
    return result


def stamp(payload: dict[str, Any]) -> dict[str, Any]:
    """Put ``schema_version`` first so a hand-read file shows it immediately."""
    return {"schema_version": CURRENT_SCHEMA_VERSION, **payload}


def refusal(artifact: str, error: UnsupportedSchema) -> str:
    """One wording for every store, so the warning says which file and why."""
    return (
        f"{artifact}: формат schema_version={error.version!r} не поддерживается "
        f"сборкой (текущая {CURRENT_SCHEMA_VERSION}); файл не прочитан"
    )


def atomic_write_json(
    path: Path, payload: dict[str, Any], *, indent: int | None = 2
) -> None:
    """Replace ``path`` with ``payload`` so a crash keeps the old file whole.

    The JSON is written to ``path.with_suffix(".tmp")``, flushed to the disk and
    only then renamed over the target: ``os.replace`` is atomic on Windows and
    POSIX, so a reader sees either the previous file or the complete new one.
    Every store that rewrites a whole artefact goes through this function; an
    append-only file is written by its own ``record``/``append`` instead.
    """
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix(".tmp")
    with temporary.open("w", encoding="utf-8") as handle:
        json.dump(payload, handle, ensure_ascii=False, indent=indent)
        handle.flush()
        os.fsync(handle.fileno())
    temporary.replace(path)


__all__ = [
    "CURRENT_SCHEMA_VERSION",
    "LEGACY_SCHEMA_VERSION",
    "UnsupportedSchema",
    "atomic_write_json",
    "migrate",
    "refusal",
    "schema_version",
    "stamp",
]

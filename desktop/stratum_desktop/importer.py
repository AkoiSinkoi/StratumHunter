"""Build a local SQLite galaxy from a Spansh dump.

The public dumps are big (tens of gigabytes compressed), so this is a streaming
import: one system object at a time, batched inserts, indexes created at the
end.  Only landable high metal content worlds are stored -- they are the only
bodies the app can ever score, and dropping the rest cuts the file several
times over.

Supported inputs:

* ``galaxy.json.gz`` / ``.jsonl`` / ``.json`` -- one system per line, with a
  nested ``bodies`` array (the documented Spansh galaxy dump);
* the same without bodies (``systems.json.gz``) -- coordinates only; the app
  then has no planets to score and says so;
* arrays as well as line-delimited objects.

Both camelCase (``subType``) and snake_case (``subtype``) field names are
accepted, because the dump and the API disagree.
"""

from __future__ import annotations

import bz2
import gzip
import json
import sqlite3
import threading
from collections.abc import Callable, Iterable, Iterator
from dataclasses import dataclass
from pathlib import Path
from typing import Any, TextIO

from .filter import is_hmc_subtype

SCHEMA = """
CREATE TABLE IF NOT EXISTS systems (
    id64 INTEGER PRIMARY KEY,
    name TEXT NOT NULL,
    x REAL NOT NULL,
    y REAL NOT NULL,
    z REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS bodies (
    id64 INTEGER PRIMARY KEY,
    system_id64 INTEGER NOT NULL,
    name TEXT NOT NULL,
    subtype TEXT,
    atmosphere TEXT,
    gravity REAL,
    temperature REAL,
    pressure REAL,
    is_landable INTEGER NOT NULL DEFAULT 1,
    distance_to_arrival REAL,
    radius REAL,
    earth_masses REAL,
    volcanism TEXT,
    tidally_locked INTEGER,
    terraformable INTEGER,
    semi_major_axis REAL
);
"""

INDEXES = """
CREATE INDEX IF NOT EXISTS systems_xyz ON systems (x, y, z);
CREATE INDEX IF NOT EXISTS systems_name ON systems (name COLLATE NOCASE);
CREATE INDEX IF NOT EXISTS bodies_system ON bodies (system_id64);
"""

class DumpError(RuntimeError):
    """The dump could not be read."""


class ImportCancelled(RuntimeError):
    """The user stopped the import."""


@dataclass
class ImportStats:
    systems: int = 0
    bodies: int = 0
    bytes_read: int = 0
    #: Systems dropped because the dump had no usable coordinates.  Storing
    #: them at (0, 0, 0) would move them onto Sol, where every nearby query
    #: would find them and every route would plan through them.
    systems_without_coords: int = 0

    def summary(self) -> str:
        summary = (
            f"Систем: {self.systems:,}, планет-кандидатов: {self.bodies:,}"
            .replace(",", " ")
        )
        if self.systems_without_coords:
            summary += (
                f"; пропущено систем без координат: "
                f"{self.systems_without_coords:,}".replace(",", " ")
            )
        return summary


Progress = Callable[[int, str], None]


def import_dump(
    source: Path | str,
    target: Path | str,
    *,
    progress: Progress | None = None,
    batch_size: int = 5000,
    cancel: threading.Event | None = None,
) -> ImportStats:
    """Stream ``source`` into a fresh SQLite database at ``target``.

    The database is built as ``<target>.part`` and renamed on success, so an
    interrupted import never destroys the database the app is already using.
    """
    source_path = Path(source)
    target_path = Path(target)
    if not source_path.is_file():
        raise DumpError(f"Файл дампа не найден: {source_path}")
    if target_path.resolve() == source_path.resolve():
        raise DumpError("Файл базы не может совпадать с файлом дампа")
    target_path.parent.mkdir(parents=True, exist_ok=True)
    partial = target_path.with_name(target_path.name + ".part")
    if partial.exists():
        partial.unlink()

    stats = ImportStats()
    connection = sqlite3.connect(partial)
    try:
        connection.executescript(SCHEMA)
        connection.execute("PRAGMA journal_mode=OFF")
        connection.execute("PRAGMA synchronous=OFF")
        system_rows: list[tuple[Any, ...]] = []
        body_rows: list[tuple[Any, ...]] = []
        with _open_text(source_path) as handle:
            for record in _iter_records(handle):
                if cancel is not None and cancel.is_set():
                    raise ImportCancelled("Импорт отменён")
                stats.bytes_read = handle.tell() if _tellable(handle) else 0
                id64 = _as_int(record.get("id64"))
                name = _as_text(record.get("name"))
                if id64 is None or not name:
                    continue
                coords = record.get("coords")
                if not isinstance(coords, dict):
                    coords = {
                        "x": record.get("x"),
                        "y": record.get("y"),
                        "z": record.get("z"),
                    }
                x = _as_float(coords.get("x"))
                y = _as_float(coords.get("y"))
                z = _as_float(coords.get("z"))
                if x is None or y is None or z is None:
                    # A coordinate-less system cannot take part in a route, and
                    # writing it as (0, 0, 0) would put it in Sol.
                    stats.systems_without_coords += 1
                    continue
                system_rows.append((id64, name, x, y, z))
                stats.systems += 1
                for body in record.get("bodies") or []:
                    if not isinstance(body, dict):
                        continue
                    row = _body_row(body, id64)
                    if row is not None:
                        body_rows.append(row)
                        stats.bodies += 1
                if len(system_rows) >= batch_size:
                    _flush(connection, system_rows, body_rows, stats)
                    if progress:
                        progress(
                            stats.bytes_read,
                            f"{stats.summary()} | {name}",
                        )
            _flush(connection, system_rows, body_rows, stats)
        connection.executescript(INDEXES)
        connection.commit()
    except BaseException:
        connection.close()
        _remove_partial(partial)
        raise
    else:
        connection.close()
    if cancel is not None and cancel.is_set():
        _remove_partial(partial)
        raise ImportCancelled("Импорт отменён")
    partial.replace(target_path)
    if progress:
        progress(stats.bytes_read, stats.summary())
    return stats


def _remove_partial(path: Path) -> None:
    try:
        if path.exists():
            path.unlink()
    except OSError:
        pass


def _flush(
    connection: sqlite3.Connection,
    system_rows: list[tuple[Any, ...]],
    body_rows: list[tuple[Any, ...]],
    stats: ImportStats,
) -> None:
    if system_rows:
        connection.executemany(
            "INSERT OR IGNORE INTO systems (id64, name, x, y, z) VALUES (?,?,?,?,?)",
            system_rows,
        )
        system_rows.clear()
    if body_rows:
        connection.executemany(
            "INSERT OR IGNORE INTO bodies (id64, system_id64, name, subtype, "
            "atmosphere, gravity, temperature, pressure, is_landable, "
            "distance_to_arrival, radius, earth_masses, volcanism, "
            "tidally_locked, terraformable, semi_major_axis) "
            "VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            body_rows,
        )
        body_rows.clear()
    connection.commit()


def _body_row(body: dict[str, Any], system_id64: int) -> tuple[Any, ...] | None:
    body_id64 = _as_int(body.get("id64"))
    name = _as_text(body.get("name"))
    if body_id64 is None or not name:
        return None
    subtype = _as_text(body.get("subtype")) or _as_text(body.get("subType")) or ""
    if not is_hmc_subtype(subtype):
        return None
    landable = _as_bool(body.get("is_landable", body.get("isLandable", body.get("landable"))))
    if landable is False:
        return None
    return (
        body_id64,
        system_id64,
        name,
        subtype,
        _as_text(body.get("atmosphere", body.get("atmosphereType"))),
        _as_float(body.get("gravity", body.get("surfaceGravity"))),
        _as_float(
            body.get("temperature", body.get("surfaceTemperature"))
        ),
        _as_float(body.get("pressure", body.get("surfacePressure"))),
        1 if landable is not False else 0,
        _as_float(body.get("distance_to_arrival", body.get("distanceToArrival"))),
        _as_float(body.get("radius")),
        _as_float(body.get("earth_masses", body.get("earthMasses"))),
        _as_text(body.get("volcanism_type", body.get("volcanismType"))),
        _as_bool(
            body.get(
                "tidally_locked",
                body.get(
                    "is_rotational_period_tidally_locked",
                    body.get("rotationalPeriodTidallyLocked"),
                ),
            )
        ),
        _as_bool(
            body.get("terraformable", body.get("terraformingState") == "Terraformable")
        ),
        _as_float(body.get("semi_major_axis", body.get("semiMajorAxis"))),
    )


def _open_text(path: Path) -> TextIO:
    name = path.name.casefold()
    if name.endswith(".gz"):
        return gzip.open(path, "rt", encoding="utf-8-sig")
    if name.endswith(".bz2"):
        return bz2.open(path, "rt", encoding="utf-8-sig")
    return path.open("r", encoding="utf-8-sig")


def _iter_records(handle: TextIO) -> Iterator[dict[str, Any]]:
    """Yield system objects from line-delimited JSON or a JSON array."""
    first_chunk = handle.readline()
    stripped = first_chunk.strip()
    if not stripped:
        return
    if stripped.startswith("["):
        # A whole array: read it in one go.  Documented dumps are line-delimited,
        # so this branch only exists for small hand-made files.
        payload = json.loads(stripped + handle.read())
        if isinstance(payload, list):
            for item in payload:
                if isinstance(item, dict):
                    yield item
        return
    line = stripped
    while line:
        try:
            record = json.loads(line)
        except ValueError:
            line = handle.readline()
            continue
        if isinstance(record, dict):
            yield record
        line = handle.readline()


def _tellable(handle: TextIO) -> bool:
    try:
        handle.tell()
        return True
    except (OSError, ValueError):
        return False


def _as_int(value: Any) -> int | None:
    if value is None or isinstance(value, bool):
        return None
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


def _as_float(value: Any) -> float | None:
    if value is None or isinstance(value, bool):
        return None
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def _as_text(value: Any) -> str | None:
    if value is None:
        return None
    text = str(value).strip()
    return text or None


def _as_bool(value: Any) -> bool | None:
    if value is None:
        return None
    if isinstance(value, bool):
        return value
    text = str(value).strip().casefold()
    if text in {"true", "yes", "1"}:
        return True
    if text in {"false", "no", "0"}:
        return False
    return None


__all__ = ["DumpError", "ImportStats", "import_dump"]

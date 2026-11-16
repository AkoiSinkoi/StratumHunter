"""Spansh galaxy/systems dump loader.

The loader is deliberately streaming: Spansh galaxy dumps are tens of gigabytes
of JSON and must never be loaded with ``json.load``.  It supports both documented
download formats:

* ``galaxy.json.gz`` -- one system per line (or one JSON array), with a nested
  ``bodies`` array;
* ``systems.json.gz`` -- the same system objects without bodies.

Only bodies that pass the static Stratum Tectonicas filter are written to
``bodies``.  ``was_discovered`` / ``was_mapped`` / ``was_footfalled`` are *not*
part of the Spansh schema; they are accepted when present (for future sources or
fixtures) but remain NULL for Spansh data.  The game journal is the authoritative
source for those flags on the client.

Usage
-----
::

    psql "$DATABASE_URL" -f server/app/db/schema.sql
    python -m app.db.loaders.spansh \
        --dsn "$DATABASE_URL" \
        --galaxy data/galaxy.json.gz \
        --fresh \
        --batch-size 5000

For a systems-only import::

    python -m app.db.loaders.spansh \
        --dsn "$DATABASE_URL" \
        --systems data/systems.json.gz
"""

from __future__ import annotations

import argparse
import bz2
import gzip
import json
import logging
import os
import sys
import uuid
from collections.abc import Iterable, Iterator, Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Literal, TextIO

LOGGER = logging.getLogger("stratum.spansh_loader")

# Static Stratum Tectonicas candidate predicate.  Keep these values in sync
# with server/app/db/schema.sql and the /candidates route.
HMC_SUBTYPE = "High metal content world"
CANDIDATE_ATMOSPHERES = frozenset(
    {
        "Thin Ammonia",
        "Thin Carbon dioxide",
        "Thin Sulphur dioxide",
    }
)
MIN_GRAVITY = 0.05
MAX_GRAVITY = 0.61
MIN_TEMPERATURE = 165.0
MAX_TEMPERATURE = 240.0
MAX_PRESSURE = 0.10

# High-confidence sub-band.  Derived from 208 confirmed finds plus a 940-body
# HMC control group: 165 < T <= 200 K and 0.15 <= g <= 0.45 has precision
# 95.8% with recall 85.2%, while the full static predicate is 84.6% precise.
HIGH_CONFIDENCE_MAX_TEMPERATURE = 200.0
HIGH_CONFIDENCE_MIN_GRAVITY = 0.15
HIGH_CONFIDENCE_MAX_GRAVITY = 0.45

SYSTEM_COLUMNS: tuple[str, ...] = (
    "system_id64",
    "name",
    "x",
    "y",
    "z",
    "allegiance",
    "government",
    "primary_economy",
    "secondary_economy",
    "security",
    "population",
    "body_count",
    "main_star_subtype",
    "main_star_spectral_class",
    "updated_at",
)

BODY_COLUMNS: tuple[str, ...] = (
    "body_id64",
    "system_id64",
    "body_id",
    "name",
    "type",
    "sub_type",
    "is_landable",
    "gravity",
    "surface_temperature",
    "surface_pressure",
    "atmosphere_type",
    "distance_to_arrival",
    "main_star",
    "spectral_class",
    "luminosity",
    "solar_masses",
    "solar_radius",
    "earth_masses",
    "radius",
    "volcanism_type",
    "terraforming_state",
    "reserve_level",
    "was_discovered",
    "was_mapped",
    "was_footfalled",
    "footfall_source",
    "updated_at",
)

JSON_CHUNK_SIZE = 1 << 20  # 1 MiB


# ---------------------------------------------------------------------------
# Parsing helpers
# ---------------------------------------------------------------------------


def _as_int(value: Any) -> int | None:
    """Return an integer or ``None`` for null/invalid values."""
    if value is None or isinstance(value, bool):
        return None
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


def _as_float(value: Any) -> float | None:
    """Return a float or ``None`` for null/invalid values."""
    if value is None or isinstance(value, bool):
        return None
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def _as_bool(value: Any) -> bool | None:
    """Return a bool or ``None`` for null/invalid values."""
    if value is None:
        return None
    if isinstance(value, bool):
        return value
    if isinstance(value, (int, float)):
        return bool(value)
    if isinstance(value, str):
        normalized = value.strip().lower()
        if normalized in {"true", "1", "yes", "y"}:
            return True
        if normalized in {"false", "0", "no", "n"}:
            return False
    return None


def _as_text(value: Any) -> str | None:
    """Return a stripped non-empty string, or ``None``."""
    if value is None:
        return None
    text = str(value).strip()
    return text or None


def parse_timestamp(value: Any) -> datetime | None:
    """Parse an ISO timestamp emitted by Spansh or the game journal."""
    if not isinstance(value, str) or not value.strip():
        return None
    text = value.strip()
    if text.endswith("Z"):
        text = text[:-1] + "+00:00"
    try:
        parsed = datetime.fromisoformat(text)
    except ValueError:
        return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=UTC)
    return parsed.astimezone(UTC)


def _first_non_whitespace(stream: TextIO) -> str | None:
    """Read the first non-whitespace character without consuming the stream."""
    while True:
        char = stream.read(1)
        if char == "":
            return None
        if not char.isspace():
            return char


def _iter_json_lines(stream: TextIO) -> Iterator[Mapping[str, Any]]:
    """Parse the one-object-per-line dump variant.

    Spansh pretty-prints one system per line inside a top-level array, but some
    mirrors emit plain JSON Lines.  Trailing commas and the array brackets are
    tolerated.
    """
    for line_number, raw_line in enumerate(stream, start=1):
        line = raw_line.strip()
        if not line or line in {"[", "]"}:
            continue
        if line.startswith("["):
            line = line[1:].lstrip()
        if line.endswith("]"):
            line = line[:-1].rstrip()
        if line.endswith(","):
            line = line[:-1].rstrip()
        if not line:
            continue
        try:
            value = json.loads(line)
        except json.JSONDecodeError as exc:
            raise ValueError(
                f"Invalid JSON on line {line_number}: {exc.msg}"
            ) from exc
        if isinstance(value, Mapping):
            yield value


def _iter_json_array(stream: TextIO) -> Iterator[Mapping[str, Any]]:
    """Stream a top-level JSON array without materializing it in memory.

    ``json.JSONDecoder.raw_decode`` is applied to a growing buffer.  When the
    decoder reports that the current object is incomplete, another chunk is
    read and parsing is retried.  A single system object (including its bodies)
    is the largest value held in memory, which is acceptable for Spansh dumps.
    """
    decoder = json.JSONDecoder()
    buffer = ""
    position = 0
    started = False

    while True:
        if position >= len(buffer):
            chunk = stream.read(JSON_CHUNK_SIZE)
            if not chunk:
                return
            buffer = chunk
            position = 0
            continue

        char = buffer[position]
        if char in " \t\r\n,":
            position += 1
            continue

        if not started:
            if char == "[":
                started = True
                position += 1
                continue
            if char == "]":
                return

        if char == "]":
            return

        try:
            value, end = decoder.raw_decode(buffer, position)
        except json.JSONDecodeError as exc:
            chunk = stream.read(JSON_CHUNK_SIZE)
            if not chunk:
                raise ValueError(
                    f"Invalid JSON near buffer offset {position}: {exc.msg}"
                ) from exc
            # Drop the already-consumed prefix before growing the buffer.
            buffer = buffer[position:] + chunk
            position = 0
            continue

        if isinstance(value, Mapping):
            yield value
        position = end

        # Compact the buffer periodically.  Keep the unparsed suffix only.
        if position > JSON_CHUNK_SIZE:
            buffer = buffer[position:]
            position = 0


def open_text(path: Path) -> TextIO:
    """Open plain, gzip or bzip2 JSON as a UTF-8 text stream."""
    suffix = path.suffix.lower()
    if suffix == ".gz":
        return gzip.open(path, mode="rt", encoding="utf-8", errors="replace")
    if suffix == ".bz2":
        return bz2.open(path, mode="rt", encoding="utf-8", errors="replace")
    return path.open(mode="rt", encoding="utf-8", errors="replace")


def iter_records(path: Path) -> Iterator[Mapping[str, Any]]:
    """Yield mapping records from a JSON array or JSON Lines file."""
    with open_text(path) as stream:
        first = _first_non_whitespace(stream)
        if first is None:
            return
        stream.seek(0)
        if first == "[":
            yield from _iter_json_array(stream)
        elif first == "{":
            yield from _iter_json_lines(stream)
        else:
            raise ValueError(f"Unsupported JSON document in {path}: starts with {first!r}")


# ---------------------------------------------------------------------------
# Normalized records
# ---------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class SystemRecord:
    """A row destined for ``systems``."""

    system_id64: int
    name: str
    x: float
    y: float
    z: float
    allegiance: str | None
    government: str | None
    primary_economy: str | None
    secondary_economy: str | None
    security: str | None
    population: int | None
    body_count: int | None
    main_star_subtype: str | None
    main_star_spectral_class: str | None
    updated_at: datetime | None

    def as_row(self) -> tuple[Any, ...]:
        return (
            self.system_id64,
            self.name,
            self.x,
            self.y,
            self.z,
            self.allegiance,
            self.government,
            self.primary_economy,
            self.secondary_economy,
            self.security,
            self.population,
            self.body_count,
            self.main_star_subtype,
            self.main_star_spectral_class,
            self.updated_at,
        )


@dataclass(frozen=True, slots=True)
class BodyRecord:
    """A candidate body row destined for ``bodies``."""

    body_id64: int
    system_id64: int
    body_id: int
    name: str
    type: str | None
    sub_type: str | None
    is_landable: bool | None
    gravity: float | None
    surface_temperature: float | None
    surface_pressure: float | None
    atmosphere_type: str | None
    distance_to_arrival: float | None
    main_star: bool | None
    spectral_class: str | None
    luminosity: str | None
    solar_masses: float | None
    solar_radius: float | None
    earth_masses: float | None
    radius: float | None
    volcanism_type: str | None
    terraforming_state: str | None
    reserve_level: str | None
    was_discovered: bool | None
    was_mapped: bool | None
    was_footfalled: bool | None
    footfall_source: str | None
    updated_at: datetime | None

    def as_row(self) -> tuple[Any, ...]:
        return (
            self.body_id64,
            self.system_id64,
            self.body_id,
            self.name,
            self.type,
            self.sub_type,
            self.is_landable,
            self.gravity,
            self.surface_temperature,
            self.surface_pressure,
            self.atmosphere_type,
            self.distance_to_arrival,
            self.main_star,
            self.spectral_class,
            self.luminosity,
            self.solar_masses,
            self.solar_radius,
            self.earth_masses,
            self.radius,
            self.volcanism_type,
            self.terraforming_state,
            self.reserve_level,
            self.was_discovered,
            self.was_mapped,
            self.was_footfalled,
            self.footfall_source,
            self.updated_at,
        )


def parse_system(payload: Mapping[str, Any]) -> SystemRecord | None:
    """Normalize a Spansh system object.  Return ``None`` for unusable rows."""
    system_id64 = _as_int(payload.get("id64"))
    name = _as_text(payload.get("name"))
    if system_id64 is None or name is None:
        return None

    coords = payload.get("coords")
    if not isinstance(coords, Mapping):
        coords = {}

    bodies = payload.get("bodies")
    body_list = bodies if isinstance(bodies, list) else []
    main_star = next(
        (
            body
            for body in body_list
            if isinstance(body, Mapping) and body.get("mainStar") is True
        ),
        None,
    )
    if main_star is None:
        main_star = next(
            (
                body
                for body in body_list
                if isinstance(body, Mapping) and body.get("type") == "Star"
            ),
            None,
        )

    return SystemRecord(
        system_id64=system_id64,
        name=name,
        x=_as_float(coords.get("x")) or 0.0,
        y=_as_float(coords.get("y")) or 0.0,
        z=_as_float(coords.get("z")) or 0.0,
        allegiance=_as_text(payload.get("allegiance")),
        government=_as_text(payload.get("government")),
        primary_economy=_as_text(payload.get("primaryEconomy")),
        secondary_economy=_as_text(payload.get("secondaryEconomy")),
        security=_as_text(payload.get("security")),
        population=_as_int(payload.get("population")),
        body_count=_as_int(payload.get("bodyCount")),
        main_star_subtype=(
            _as_text(main_star.get("subType")) if main_star is not None else None
        ),
        main_star_spectral_class=(
            _as_text(main_star.get("spectralClass")) if main_star is not None else None
        ),
        updated_at=parse_timestamp(payload.get("date") or payload.get("updateTime")),
    )


def parse_body(payload: Mapping[str, Any], system_id64: int) -> BodyRecord | None:
    """Normalize a Spansh body object.  Return ``None`` for unusable rows."""
    body_id64 = _as_int(payload.get("id64"))
    body_id = _as_int(payload.get("bodyId"))
    name = _as_text(payload.get("name"))
    if body_id64 is None or body_id is None or name is None:
        return None

    was_footfalled = _as_bool(
        payload.get(
            "wasFootfalled",
            payload.get("was_footfalled", payload.get("WasFootfalled")),
        )
    )

    return BodyRecord(
        body_id64=body_id64,
        system_id64=system_id64,
        body_id=body_id,
        name=name,
        type=_as_text(payload.get("type")),
        sub_type=_as_text(payload.get("subType")),
        is_landable=_as_bool(payload.get("isLandable", payload.get("landable"))),
        gravity=_as_float(payload.get("gravity", payload.get("surfaceGravity"))),
        surface_temperature=_as_float(
            payload.get("surfaceTemperature", payload.get("temperature"))
        ),
        surface_pressure=_as_float(
            payload.get("surfacePressure", payload.get("pressure"))
        ),
        atmosphere_type=_as_text(
            payload.get("atmosphereType", payload.get("atmosphere"))
        ),
        distance_to_arrival=_as_float(payload.get("distanceToArrival")),
        main_star=_as_bool(payload.get("mainStar")),
        spectral_class=_as_text(payload.get("spectralClass")),
        luminosity=_as_text(payload.get("luminosity")),
        solar_masses=_as_float(payload.get("solarMasses")),
        solar_radius=_as_float(payload.get("solarRadius")),
        earth_masses=_as_float(payload.get("earthMasses")),
        radius=_as_float(payload.get("radius")),
        volcanism_type=_as_text(payload.get("volcanismType")),
        terraforming_state=_as_text(payload.get("terraformingState")),
        reserve_level=_as_text(payload.get("reserveLevel")),
        was_discovered=_as_bool(payload.get("wasDiscovered", payload.get("WasDiscovered"))),
        was_mapped=_as_bool(payload.get("wasMapped", payload.get("WasMapped"))),
        was_footfalled=was_footfalled,
        footfall_source="spansh" if was_footfalled is not None else None,
        updated_at=parse_timestamp(payload.get("updateTime")),
    )


def is_stratum_candidate(body: BodyRecord) -> bool:
    """Return whether a body matches the static Stratum Tectonicas filter.

    A body with a known ``was_footfalled == True`` is excluded.  Unknown
    (``None``) is kept: Spansh does not expose footfall data, so treating unknown
    as visited would discard the entire public galaxy.
    """
    if body.is_landable is not True:
        return False
    if body.type != "Planet":
        return False
    if body.sub_type != HMC_SUBTYPE:
        return False
    if body.atmosphere_type not in CANDIDATE_ATMOSPHERES:
        return False
    if body.gravity is None or not (MIN_GRAVITY <= body.gravity <= MAX_GRAVITY):
        return False
    if body.surface_temperature is None or body.surface_temperature <= MIN_TEMPERATURE:
        return False
    if body.surface_temperature > MAX_TEMPERATURE:
        return False
    if body.surface_pressure is None or body.surface_pressure >= MAX_PRESSURE:
        return False
    return body.was_footfalled is not True


CandidateTier = Literal["high", "standard"]


def tier_from_values(
    gravity: float | None,
    temperature: float | None,
) -> CandidateTier:
    """Classify an already-accepted candidate by the high-confidence band."""
    if gravity is None or temperature is None:
        return "standard"
    if (
        temperature <= HIGH_CONFIDENCE_MAX_TEMPERATURE
        and HIGH_CONFIDENCE_MIN_GRAVITY <= gravity <= HIGH_CONFIDENCE_MAX_GRAVITY
    ):
        return "high"
    return "standard"


def stratum_tier(body: BodyRecord) -> CandidateTier | None:
    """Return the confidence tier for a body, or ``None`` if it is not a candidate.

    ``high`` is the narrow band that was almost never wrong in the real sample;
    ``standard`` is the rest of the static predicate.  Callers that need the
    cheapest possible filter should keep using :func:`is_stratum_candidate`.
    """
    if not is_stratum_candidate(body):
        return None
    return tier_from_values(body.gravity, body.surface_temperature)


# ---------------------------------------------------------------------------
# Loading
# ---------------------------------------------------------------------------


@dataclass(slots=True)
class LoadStats:
    """Counters shared by the dry run and the database path."""

    records_read: int = 0
    systems_written: int = 0
    bodies_written: int = 0
    bodies_skipped: int = 0
    last_system_id64: int | None = None


class NullWriter:
    """Dry-run sink that only updates counters."""

    def truncate(self) -> None:
        return None

    def begin_run(self, source_path: str, mode: str) -> uuid.UUID:
        return uuid.uuid4()

    def write_batch(
        self,
        systems: Sequence[SystemRecord],
        bodies: Sequence[BodyRecord],
        stats: LoadStats,
    ) -> None:
        stats.systems_written += len(systems)
        stats.bodies_written += len(bodies)

    def finish_run(
        self,
        run_id: uuid.UUID,
        stats: LoadStats,
        *,
        status: str = "completed",
        error: str | None = None,
    ) -> None:
        return None

    def rollback(self) -> None:
        return None

    def close(self) -> None:
        return None


class DatabaseWriter:
    """Batch writer for PostgreSQL.

    ``fresh=True`` uses direct ``COPY`` into the final tables after the caller
    truncates them.  The default upsert path copies each batch into temporary
    staging tables and merges with ``ON CONFLICT`` so the loader can be re-run
    without duplicating rows.
    """

    def __init__(self, dsn: str, *, batch_size: int = 5000, fresh: bool = False) -> None:
        import psycopg  # type: ignore[import-not-found]

        self._psycopg = psycopg
        self._conn = psycopg.connect(dsn, autocommit=False)
        self._batch_size = batch_size
        self._fresh = fresh
        self._stage_ready = False

    def _cursor(self) -> Any:
        return self._conn.cursor()

    def truncate(self) -> None:
        with self._conn.cursor() as cursor:
            cursor.execute(
                "TRUNCATE TABLE bodies, systems, neutron_graph CASCADE"
            )
        self._conn.commit()

    def begin_run(self, source_path: str, mode: str) -> uuid.UUID:
        run_id = uuid.uuid4()
        with self._conn.cursor() as cursor:
            cursor.execute(
                """
                INSERT INTO ingest_runs (run_id, source_path, mode, status)
                VALUES (%s, %s, %s, 'running')
                """,
                (run_id, source_path, mode),
            )
        self._conn.commit()
        return run_id

    def _ensure_stage_tables(self) -> None:
        if self._stage_ready:
            return
        with self._conn.cursor() as cursor:
            cursor.execute(
                "CREATE TEMP TABLE IF NOT EXISTS stage_systems "
                "(LIKE systems INCLUDING DEFAULTS)"
            )
            cursor.execute(
                "CREATE TEMP TABLE IF NOT EXISTS stage_bodies "
                "(LIKE bodies INCLUDING DEFAULTS)"
            )
        self._conn.commit()
        self._stage_ready = True

    @staticmethod
    def _copy_sql(table: str, columns: Sequence[str]) -> str:
        return f"COPY {table} ({', '.join(columns)}) FROM STDIN"

    def _copy_rows(self, table: str, columns: Sequence[str], rows: Iterable[Sequence[Any]]) -> None:
        with (
            self._conn.cursor() as cursor,
            cursor.copy(self._copy_sql(table, columns)) as copy,
        ):
            for row in rows:
                copy.write_row(row)

    def _upsert_systems(self) -> None:
        assignments = ", ".join(
            f"{column} = EXCLUDED.{column}"
            for column in SYSTEM_COLUMNS
            if column != "system_id64"
        )
        with self._conn.cursor() as cursor:
            cursor.execute(
                f"""
                INSERT INTO systems ({', '.join(SYSTEM_COLUMNS)})
                SELECT {', '.join(SYSTEM_COLUMNS)} FROM stage_systems
                ON CONFLICT (system_id64) DO UPDATE SET
                    {assignments},
                    ingested_at = now()
                """
            )

    def _upsert_bodies(self) -> None:
        assignments = ", ".join(
            f"{column} = EXCLUDED.{column}"
            for column in BODY_COLUMNS
            if column != "body_id64"
        )
        with self._conn.cursor() as cursor:
            cursor.execute(
                f"""
                INSERT INTO bodies ({', '.join(BODY_COLUMNS)})
                SELECT {', '.join(BODY_COLUMNS)} FROM stage_bodies
                ON CONFLICT (body_id64) DO UPDATE SET
                    {assignments},
                    ingested_at = now()
                """
            )

    def write_batch(
        self,
        systems: Sequence[SystemRecord],
        bodies: Sequence[BodyRecord],
        stats: LoadStats,
    ) -> None:
        if not systems and not bodies:
            return

        if self._fresh:
            # Initial import: direct COPY is much faster than staging+upsert.
            # The caller has already truncated the destination tables.
            self._copy_rows("systems", SYSTEM_COLUMNS, (row.as_row() for row in systems))
            self._copy_rows("bodies", BODY_COLUMNS, (row.as_row() for row in bodies))
            self._conn.commit()
        else:
            self._ensure_stage_tables()
            with self._conn.cursor() as cursor:
                cursor.execute("TRUNCATE TABLE stage_systems, stage_bodies")
            self._copy_rows(
                "stage_systems", SYSTEM_COLUMNS, (row.as_row() for row in systems)
            )
            self._copy_rows(
                "stage_bodies", BODY_COLUMNS, (row.as_row() for row in bodies)
            )
            self._upsert_systems()
            self._upsert_bodies()
            self._conn.commit()

        stats.systems_written += len(systems)
        stats.bodies_written += len(bodies)

    def finish_run(
        self,
        run_id: uuid.UUID,
        stats: LoadStats,
        *,
        status: str = "completed",
        error: str | None = None,
    ) -> None:
        with self._conn.cursor() as cursor:
            cursor.execute(
                """
                UPDATE ingest_runs
                SET status = %s,
                    finished_at = now(),
                    records_read = %s,
                    systems_written = %s,
                    bodies_written = %s,
                    bodies_skipped = %s,
                    last_system_id64 = %s,
                    error = %s
                WHERE run_id = %s
                """,
                (
                    status,
                    stats.records_read,
                    stats.systems_written,
                    stats.bodies_written,
                    stats.bodies_skipped,
                    stats.last_system_id64,
                    error,
                    run_id,
                ),
            )
        self._conn.commit()

    def rollback(self) -> None:
        self._conn.rollback()

    def close(self) -> None:
        self._conn.close()


def _iter_payloads(
    records: Iterable[Mapping[str, Any]], mode: str
) -> Iterator[tuple[Mapping[str, Any], Sequence[Mapping[str, Any]]]]:
    """Yield ``(system, bodies)`` for galaxy/system records."""
    for record in records:
        if "system" in record and isinstance(record["system"], Mapping):
            record = record["system"]
        bodies = record.get("bodies")
        body_list: Sequence[Mapping[str, Any]]
        if isinstance(bodies, list):
            body_list = [body for body in bodies if isinstance(body, Mapping)]
        else:
            body_list = []
        if mode == "systems":
            body_list = []
        yield record, body_list


def _load_file(
    path: Path,
    mode: str,
    writer: NullWriter | DatabaseWriter,
    *,
    batch_size: int,
    limit: int | None,
    progress_every: int,
) -> LoadStats:
    stats = LoadStats()
    run_id = writer.begin_run(str(path), mode)
    systems_batch: list[SystemRecord] = []
    bodies_batch: list[BodyRecord] = []
    failed = False

    try:
        for system_payload, body_payloads in _iter_payloads(iter_records(path), mode):
            if limit is not None and stats.records_read >= limit:
                break
            system = parse_system(system_payload)
            if system is None:
                stats.records_read += 1
                LOGGER.warning("Skipping system without id64/name: %r", system_payload.get("name"))
                continue

            stats.records_read += 1
            stats.last_system_id64 = system.system_id64
            systems_batch.append(system)

            for body_payload in body_payloads:
                body = parse_body(body_payload, system.system_id64)
                if body is None:
                    stats.bodies_skipped += 1
                    continue
                if not is_stratum_candidate(body):
                    stats.bodies_skipped += 1
                    continue
                bodies_batch.append(body)

            if len(systems_batch) >= batch_size or len(bodies_batch) >= batch_size:
                writer.write_batch(systems_batch, bodies_batch, stats)
                systems_batch.clear()
                bodies_batch.clear()

            if progress_every > 0 and stats.records_read % progress_every == 0:
                LOGGER.info(
                    "Read %d systems; candidates=%d; skipped bodies=%d; last_system_id64=%s",
                    stats.records_read,
                    stats.bodies_written + len(bodies_batch),
                    stats.bodies_skipped,
                    stats.last_system_id64,
                )

        if systems_batch or bodies_batch:
            writer.write_batch(systems_batch, bodies_batch, stats)

    except Exception as exc:  # noqa: BLE001 - recorded and re-raised for the CLI
        failed = True
        writer.rollback()
        writer.finish_run(run_id, stats, status="failed", error=str(exc)[:4000])
        raise
    finally:
        if not failed:
            writer.finish_run(run_id, stats)

    return stats


def load(
    inputs: Sequence[tuple[Path, str]],
    *,
    dsn: str | None,
    fresh: bool = False,
    batch_size: int = 5000,
    limit: int | None = None,
    dry_run: bool = False,
    progress_every: int = 100_000,
) -> LoadStats:
    """Load one or more Spansh files into PostgreSQL.

    ``inputs`` is a sequence of ``(path, mode)`` where mode is ``galaxy`` or
    ``systems``.  ``fresh`` truncates the public tables once and is therefore
    only allowed for a single input file.
    """
    if fresh and len(inputs) > 1:
        raise ValueError("--fresh can only be used with one input file")
    if not dry_run and not dsn:
        raise ValueError("A PostgreSQL DSN is required unless --dry-run is used")

    writer: NullWriter | DatabaseWriter
    if dry_run:
        writer = NullWriter()
    else:
        writer = DatabaseWriter(dsn or "", batch_size=batch_size, fresh=fresh)

    total = LoadStats()
    try:
        if fresh:
            writer.truncate()
        for path, mode in inputs:
            LOGGER.info("Loading %s in %s mode", path, mode)
            stats = _load_file(
                path,
                mode,
                writer,
                batch_size=batch_size,
                limit=limit,
                progress_every=progress_every,
            )
            total.records_read += stats.records_read
            total.systems_written += stats.systems_written
            total.bodies_written += stats.bodies_written
            total.bodies_skipped += stats.bodies_skipped
            total.last_system_id64 = stats.last_system_id64
            LOGGER.info(
                "Finished %s: systems=%d, candidates=%d, skipped=%d",
                path,
                stats.systems_written,
                stats.bodies_written,
                stats.bodies_skipped,
            )
    finally:
        writer.close()
    return total


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Load Spansh galaxy/systems dumps into Stratum Hunter PostgreSQL."
    )
    parser.add_argument(
        "--dsn",
        default=os.environ.get("DATABASE_URL"),
        help="PostgreSQL DSN (default: DATABASE_URL).",
    )
    parser.add_argument(
        "--galaxy",
        type=Path,
        action="append",
        default=[],
        help="Spansh galaxy dump (systems with nested bodies). May be repeated.",
    )
    parser.add_argument(
        "--systems",
        type=Path,
        action="append",
        default=[],
        help="Spansh systems dump (brief systems, no bodies). May be repeated.",
    )
    parser.add_argument(
        "--fresh",
        action="store_true",
        help="Truncate public tables before loading. Only valid with one input.",
    )
    parser.add_argument(
        "--batch-size",
        type=int,
        default=5000,
        help="Rows per staging/COPY batch (default: 5000).",
    )
    parser.add_argument(
        "--limit",
        type=int,
        default=None,
        help="Stop after N system records per file (useful for smoke tests).",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Parse and count without connecting to PostgreSQL.",
    )
    parser.add_argument(
        "--progress-every",
        type=int,
        default=100_000,
        help="Log progress every N systems (0 disables).",
    )
    parser.add_argument(
        "--log-level",
        default="INFO",
        choices=("DEBUG", "INFO", "WARNING", "ERROR"),
    )
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    parser = _build_parser()
    args = parser.parse_args(argv)
    logging.basicConfig(
        level=getattr(logging, args.log_level),
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
    )

    inputs: list[tuple[Path, str]] = [
        *((path, "galaxy") for path in args.galaxy),
        *((path, "systems") for path in args.systems),
    ]
    if not inputs:
        parser.error("At least one of --galaxy or --systems is required")
    for path, _mode in inputs:
        if not path.is_file():
            parser.error(f"Input file does not exist: {path}")
    if args.batch_size <= 0:
        parser.error("--batch-size must be positive")
    if args.limit is not None and args.limit < 0:
        parser.error("--limit must be non-negative")

    try:
        stats = load(
            inputs,
            dsn=args.dsn,
            fresh=args.fresh,
            batch_size=args.batch_size,
            limit=args.limit,
            dry_run=args.dry_run,
            progress_every=args.progress_every,
        )
    except Exception as exc:  # noqa: BLE001 - CLI boundary
        LOGGER.error("Load failed: %s", exc)
        return 1

    LOGGER.info(
        "Load complete: systems=%d, candidates=%d, skipped=%d, records=%d",
        stats.systems_written,
        stats.bodies_written,
        stats.bodies_skipped,
        stats.records_read,
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())

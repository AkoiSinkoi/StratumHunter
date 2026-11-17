"""Read the current ship, location and organic confirmations from the journal.

Read-only by design: the app neither writes to the journal directory nor touches
game memory.  Only the newest ``Journal.*.log`` is read; its events are applied
in order, so the snapshot reflects the state at the end of the last session.
Every field is optional -- a journal without a ``Loadout`` still gives the ship
type and the current system.

Two event families matter beyond ship and location:

* ``ScanOrganic`` with ``ScanType == "Analyse"`` is the only proof that a
  commander actually finished a genetic sample.  ``Log`` and ``Sample`` are
  partial work, so they are ignored.
* ``SAAScanComplete`` confirms a detailed surface scan and carries
  ``BodyName``/``BodyID``.  ``ScanOrganic`` only has the numeric ``Body`` id,
  so this event is how a find gets a human-readable body name.

The species code comes from the game, not from the localized text:
``$Codex_Ent_Stratum_07_Name;`` is Stratum Tectonicas.  The full Stratum family
is listed below from EDDI's ``OrganicSpecies.cs``; notably ``02`` is Stratum
Paleas, not Tectonicas.
"""

from __future__ import annotations

import json
import os
import sys
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Any, TextIO

JOURNAL_PREFIX = "Journal."
JOURNAL_SUFFIX = ".log"

STRATUM_GENUS = "$Codex_Ent_Stratum_Genus_Name;"
STRATUM_TECTONICAS_SPECIES = "$Codex_Ent_Stratum_07_Name;"

# EDDI, OrganicSpecies.cs.  The code is stable across game languages.
STRATUM_SPECIES_NAMES: dict[str, str] = {
    "$Codex_Ent_Stratum_01_Name;": "Stratum Excutitus",
    "$Codex_Ent_Stratum_02_Name;": "Stratum Paleas",
    "$Codex_Ent_Stratum_03_Name;": "Stratum Laminamus",
    "$Codex_Ent_Stratum_04_Name;": "Stratum Araneamus",
    "$Codex_Ent_Stratum_05_Name;": "Stratum Limaxus",
    "$Codex_Ent_Stratum_06_Name;": "Stratum Cucumisis",
    "$Codex_Ent_Stratum_07_Name;": "Stratum Tectonicas",
    "$Codex_Ent_Stratum_08_Name;": "Stratum Frigus",
}

TARGET_SPECIES_NAME = "Stratum Tectonicas"

SYSTEM_EVENTS = {"Location", "FSDJump", "CarrierJump", "Docked", "Undocked"}
JUMP_EVENTS = {"FSDJump", "CarrierJump"}


@dataclass(frozen=True)
class OrganicScan:
    """One completed ``ScanOrganic`` sample, with its body resolved if possible."""

    system_name: str = ""
    system_id64: int = 0
    body_name: str = ""
    body_id: int = 0
    genus: str = ""
    genus_name: str = ""
    species: str = ""
    species_name: str = ""
    variant: str = ""
    timestamp: str = ""

    @property
    def key(self) -> str:
        """Identity for de-duplication: system, body and species."""
        system = str(self.system_id64) if self.system_id64 else _fold(self.system_name)
        body = str(self.body_id) if self.body_id else _fold(self.body_name)
        species = _fold(self.species or self.genus or self.genus_name)
        return f"{system}|{body}|{species}"

    @property
    def is_stratum(self) -> bool:
        return is_stratum_genus(self.genus, self.genus_name)

    @property
    def is_target(self) -> bool:
        return self.is_stratum and is_target_species(self.species, self.species_name)

    @property
    def display_name(self) -> str:
        return (
            self.species_name
            or STRATUM_SPECIES_NAMES.get(self.species, "")
            or _humanize_code(self.species)
            or self.genus_name
            or _humanize_code(self.genus)
        )


@dataclass(frozen=True)
class DssScan:
    """A completed detailed surface scan; used to name the scanned body."""

    system_name: str = ""
    system_id64: int = 0
    body_name: str = ""
    body_id: int = 0
    probes_used: int = 0
    efficiency_target: int = 0
    timestamp: str = ""

    @property
    def key(self) -> str:
        system = str(self.system_id64) if self.system_id64 else _fold(self.system_name)
        body = str(self.body_id) if self.body_id else _fold(self.body_name)
        return f"{system}|{body}"


@dataclass(frozen=True)
class FootfalledBody:
    """A body the journal says already carries a first footfall.

    ``WasFootfalled`` is first-step evidence available at scan time: the flag is
    a journal field, and none of the catalogues the app reads (Spansh, EDSM,
    Inara) publishes it -- the Spansh search endpoint ignores a ``first_footfall``
    filter and its rows carry no such field.  It is written before the commander
    lands, so the commander's own landing does not set it retroactively; a
    completed target sample is tracked separately in ``organic_targets``.  A
    body missing from both is *unknown*, not untouched, and the tour must keep
    it rather than pretend it is clear.
    """

    system_id64: int
    name: str

    @property
    def key(self) -> tuple[int, str]:
        return (self.system_id64, self.name.casefold())


@dataclass(frozen=True)
class JournalSnapshot:
    ship: str = ""
    ship_name: str = ""
    system: str = ""
    fuel: float | None = None
    fuel_capacity: float | None = None
    max_jump_range: float | None = None
    updated_at: str = ""
    system_id64: int = 0
    body_name: str = ""
    body_id: int = 0
    organic: tuple[OrganicScan, ...] = ()
    dss_bodies: tuple[DssScan, ...] = ()
    footfalled: tuple[FootfalledBody, ...] = ()
    journal_file: str = ""
    journal_size: int = 0
    journal_mtime: float = 0.0

    @property
    def organic_stratum(self) -> tuple[OrganicScan, ...]:
        return tuple(scan for scan in self.organic if scan.is_stratum)

    @property
    def organic_targets(self) -> tuple[OrganicScan, ...]:
        """Completed Stratum Tectonicas samples, deduplicated by body."""
        return tuple(scan for scan in self.organic if scan.is_target)

    @property
    def target_bodies(self) -> tuple[str, ...]:
        names = {scan.body_name for scan in self.organic_targets if scan.body_name}
        return tuple(sorted(names))

    @property
    def footfalled_keys(self) -> set[tuple[int, str]]:
        """``(system_id64, body name)`` pairs the tour must not route to."""
        return {body.key for body in self.footfalled}

    @property
    def analysed_keys(self) -> set[tuple[int, str]]:
        """``(system_id64, body name)`` pairs already confirmed as targets.

        ``WasFootfalled`` is written when a body is first scanned, before the
        commander lands, so a body the commander has just sampled does not
        appear in :attr:`footfalled_keys`.  The ``ScanOrganic`` confirmation is
        the reliable signal that the body is finished and must not be offered
        again.
        """
        return {
            (scan.system_id64, scan.body_name.casefold())
            for scan in self.organic_targets
            if scan.system_id64 and scan.body_name
        }


def default_journal_directory() -> Path | None:
    """Standard journal location, or ``None`` on platforms without one."""
    if sys.platform != "win32":
        return None
    base = os.environ.get("USERPROFILE") or str(Path.home())
    return (
        Path(base)
        / "Saved Games"
        / "Frontier Developments"
        / "Elite Dangerous"
    )


def latest_journal_file(directory: Path | str | None) -> Path | None:
    if directory is None:
        return None
    root = Path(directory)
    if not root.is_dir():
        return None
    newest: Path | None = None
    newest_stamp = -1.0
    try:
        candidates = list(root.iterdir())
    except OSError:
        return None
    for candidate in candidates:
        name = candidate.name
        if not (name.startswith(JOURNAL_PREFIX) and name.endswith(JOURNAL_SUFFIX)):
            continue
        try:
            stamp = candidate.stat().st_mtime
        except OSError:
            continue
        if stamp > newest_stamp:
            newest = candidate
            newest_stamp = stamp
    return newest


@dataclass(frozen=True, slots=True)
class JournalProbe:
    """What a directory offers, without parsing a single event.

    "Папка не найдена" and "нет Journal.*.log" are different problems with
    different fixes, so the probe reports both instead of one boolean.
    """

    directory: str = ""
    journal: str = ""
    updated: float = 0.0
    error: str = ""

    @property
    def usable(self) -> bool:
        return not self.error and bool(self.journal)


def journal_candidates() -> list[Path]:
    """Folders worth probing, likeliest first, without duplicates.

    ``Saved Games`` is a shell folder: OneDrive moves it out of the profile on
    its own, and a Steam Proton prefix keeps it inside the game's compatdata.
    A single hard-coded path misses exactly the machines that need the setting,
    so the usual relocations are listed here too.
    """
    home = Path(os.environ.get("USERPROFILE") or str(Path.home()))
    roots = [home / "Saved Games"]
    for name in ("OneDrive", "OneDriveConsumer", "OneDriveCommercial"):
        value = os.environ.get(name)
        if value and value.strip():
            roots.append(Path(value.strip()) / "Saved Games")
    for steam in (".steam/steam", ".local/share/Steam"):
        roots.append(
            home
            / steam
            / "steamapps"
            / "compatdata"
            / "359320"
            / "pfx"
            / "drive_c"
            / "users"
            / "steamuser"
            / "Saved Games"
        )

    candidates: list[Path] = []
    seen: set[str] = set()
    for root in roots:
        folder = root / "Frontier Developments" / "Elite Dangerous"
        key = str(folder).casefold()
        if key in seen:
            continue
        seen.add(key)
        candidates.append(folder)
    return candidates


def probe_directory(directory: Path | str | None) -> JournalProbe:
    """Check ``directory`` for journals without reading or parsing one."""
    typed = "" if directory is None else str(directory).strip()
    if not typed:
        return JournalProbe(error="путь не указан")
    root = Path(typed)
    if not root.is_dir():
        return JournalProbe(directory=typed, error="папка не найдена")
    journal = latest_journal_file(root)
    if journal is None:
        return JournalProbe(directory=typed, error="нет файлов Journal.*.log")
    try:
        stamp = journal.stat().st_mtime
    except OSError as exc:
        return JournalProbe(directory=typed, error=f"журнал не читается: {exc}")
    return JournalProbe(
        directory=typed, journal=str(journal), updated=float(stamp)
    )



def parse_journal(handle: TextIO) -> JournalSnapshot:
    """Apply journal events in order and return the final snapshot."""
    ship = ""
    ship_name = ""
    system = ""
    system_id = 0
    fuel: float | None = None
    capacity: float | None = None
    jump_range: float | None = None
    updated_at = ""
    body_name = ""
    body_id = 0

    system_names: dict[int, str] = {}
    body_names: dict[tuple[str, str], str] = {}
    organic: dict[str, OrganicScan] = {}
    dss: dict[str, DssScan] = {}
    footfalled: dict[tuple[int, str], FootfalledBody] = {}

    for raw_line in handle:
        line = raw_line.strip()
        if not line:
            continue
        try:
            record = json.loads(line)
        except ValueError:
            # A half-written last line happens while the game is running.
            continue
        if not isinstance(record, dict):
            continue
        event = record.get("event")
        if not isinstance(event, str):
            continue

        timestamp = _as_text(record.get("timestamp"))
        if timestamp:
            updated_at = timestamp

        record_system_id = _as_int(record.get("SystemAddress")) or system_id
        record_system_name = _as_text(record.get("StarSystem")) or system
        if record_system_id and record_system_name:
            system_names[record_system_id] = record_system_name

        event_body_name = _as_text(record.get("BodyName"))
        event_body_id = _as_int(record.get("BodyID"))
        if event == "ScanOrganic":
            # ScanOrganic carries the numeric id in Body and has no BodyName.
            event_body_id = _as_int(record.get("Body")) or event_body_id
        if event_body_name and event_body_id:
            body_names[
                _body_map_key(
                    record_system_id,
                    record_system_name,
                    event_body_id,
                )
            ] = event_body_name

        if event == "LoadGame":
            ship = _as_text(record.get("Ship")) or ship
            # Starting on foot reports the suit as "Ship" and its 1.0 energy
            # cell as fuel.  Carrying that into the ship card would turn a
            # real 16-ton tank into "1.0 / 16.0", so it is not ship fuel.
            if "suit" not in ship.casefold():
                fuel = _latest_float(
                    fuel, record.get("FuelLevel"), record.get("Fuel")
                )
                capacity = _latest_float(
                    capacity, _fuel_capacity(record.get("FuelCapacity"))
                )
        elif event == "Loadout":
            ship = _as_text(record.get("Ship")) or ship
            ship_name = _as_text(record.get("ShipName")) or ship_name
            jump_range = _latest_float(jump_range, record.get("MaxJumpRange"))
            fuel = _latest_float(fuel, record.get("FuelLevel"), record.get("Fuel"))
            capacity = _latest_float(
                capacity,
                _fuel_capacity(record.get("FuelCapacity")),
                record.get("MaxFuel"),
            )
        elif event in SYSTEM_EVENTS:
            system = _as_text(record.get("StarSystem")) or system
            system_id = _as_int(record.get("SystemAddress")) or system_id
            fuel = _latest_float(fuel, record.get("FuelLevel"), record.get("Fuel"))
        elif event == "ScanOrganic":
            organic_scan = _organic_scan(
                record,
                system_name=record_system_name,
                system_id64=record_system_id,
                body_names=body_names,
                current_body_name=body_name,
                current_body_id=body_id,
                timestamp=timestamp,
            )
            if organic_scan is not None:
                previous = organic.get(organic_scan.key)
                if previous is not None:
                    organic_scan = replace(
                        organic_scan,
                        body_name=organic_scan.body_name or previous.body_name,
                        timestamp=organic_scan.timestamp or previous.timestamp,
                    )
                organic[organic_scan.key] = organic_scan
        elif event == "Scan":
            footfall = _footfalled_body(record)
            if footfall is not None:
                footfalled[footfall.key] = footfall
        elif event == "SAAScanComplete":
            dss_scan = DssScan(
                system_name=record_system_name,
                system_id64=record_system_id,
                body_name=event_body_name,
                body_id=event_body_id,
                probes_used=_as_int(record.get("ProbesUsed")),
                efficiency_target=_as_int(record.get("EfficiencyTarget")),
                timestamp=timestamp,
            )
            dss[dss_scan.key] = dss_scan

        if event in JUMP_EVENTS:
            body_name = ""
            body_id = 0
        elif event == "Location" and not event_body_name:
            body_name = ""
            body_id = 0
        elif event_body_name:
            body_name = event_body_name
            body_id = event_body_id

    snapshot = JournalSnapshot(
        ship=ship,
        ship_name=ship_name,
        system=system,
        fuel=fuel,
        fuel_capacity=capacity,
        max_jump_range=jump_range,
        updated_at=updated_at,
        system_id64=system_id,
        body_name=body_name,
        body_id=body_id,
        organic=_resolve_organics(organic, body_names, system_names),
        dss_bodies=tuple(dss.values()),
        footfalled=tuple(footfalled[key] for key in sorted(footfalled)),
    )
    return snapshot


def read_snapshot(directory: Path | str | None = None) -> JournalSnapshot | None:
    """Snapshot from the newest journal file, or ``None`` when there is none."""
    root = Path(directory) if directory is not None else default_journal_directory()
    journal = latest_journal_file(root)
    if journal is None:
        return None
    try:
        stat = journal.stat()
        with journal.open("r", encoding="utf-8-sig", errors="replace") as handle:
            snapshot = parse_journal(handle)
    except OSError:
        return None
    return replace(
        snapshot,
        journal_file=str(journal),
        journal_size=int(stat.st_size),
        journal_mtime=float(stat.st_mtime),
    )


def is_stratum_genus(genus: str, genus_name: str = "") -> bool:
    """Recognize Stratum by its code; localized text only when code is absent."""
    code = _fold(genus)
    if code:
        return code.startswith("$codex_ent_stratum_")
    name = _fold(genus_name)
    return (
        name == "stratum"
        or name == "стратум"
        or name.startswith("stratum ")
        or name.startswith("стратум ")
    )


def is_target_species(species: str, species_name: str = "") -> bool:
    """True only for Stratum Tectonicas; ``Stratum_02`` is a different species."""
    code = _fold(species)
    if code:
        return code == _fold(STRATUM_TECTONICAS_SPECIES)
    name = _fold(species_name)
    return "tectonicas" in name or "тектоникас" in name


def _footfalled_body(record: dict[str, Any]) -> FootfalledBody | None:
    """The body of a ``Scan`` event that someone already set foot on.

    ``WasFootfalled`` is set by the game once any commander has landed there;
    a body the journal has not scanned yet simply does not appear, which is
    "unknown", not "untouched".
    """
    if record.get("WasFootfalled") is not True:
        return None
    name = _as_text(record.get("BodyName"))
    system_id = _as_int(record.get("SystemAddress"))
    if not name or not system_id:
        return None
    return FootfalledBody(system_id64=system_id, name=name)


def _organic_scan(
    record: dict[str, Any],
    *,
    system_name: str,
    system_id64: int,
    body_names: dict[tuple[str, str], str],
    current_body_name: str,
    current_body_id: int,
    timestamp: str,
) -> OrganicScan | None:
    if _fold(_as_text(record.get("ScanType"))) != "analyse":
        return None
    body_id = _as_int(record.get("Body"))
    body_name = body_names.get(
        _body_map_key(system_id64, system_name, body_id),
        "",
    )
    if not body_name and body_id and body_id == current_body_id:
        body_name = current_body_name
    scan = OrganicScan(
        system_name=system_name,
        system_id64=system_id64,
        body_name=body_name,
        body_id=body_id,
        genus=_as_text(record.get("Genus")),
        genus_name=_as_text(record.get("Genus_Localised")),
        species=_as_text(record.get("Species")),
        species_name=_as_text(record.get("Species_Localised")),
        variant=_as_text(record.get("Variant")),
        timestamp=timestamp,
    )
    return scan if (scan.genus or scan.species) else None


def _resolve_organics(
    organic: dict[str, OrganicScan],
    body_names: dict[tuple[str, str], str],
    system_names: dict[int, str],
) -> tuple[OrganicScan, ...]:
    """Fill names that arrived in an event after the sample was taken."""
    resolved: list[OrganicScan] = []
    for scan in organic.values():
        name = scan.body_name
        if not name and scan.body_id:
            name = body_names.get(
                _body_map_key(scan.system_id64, scan.system_name, scan.body_id),
                "",
            )
        system = scan.system_name or system_names.get(scan.system_id64, "")
        if name != scan.body_name or system != scan.system_name:
            scan = replace(scan, body_name=name, system_name=system)
        resolved.append(scan)
    return tuple(resolved)


def _body_map_key(
    system_id64: int,
    system_name: str,
    body_id: int,
) -> tuple[str, str]:
    system = str(system_id64) if system_id64 else _fold(system_name)
    return (system, str(body_id))


def _humanize_code(code: str) -> str:
    text = code.strip()
    if text.startswith("$") and text.endswith(";"):
        text = text[1:-1]
    text = text.removeprefix("Codex_Ent_").removesuffix("_Name")
    return text.replace("_", " ").strip()


def _fold(value: str) -> str:
    return value.strip().casefold()


def _latest_float(current: float | None, *values: Any) -> float | None:
    """The newest valid value; a field missing from an event keeps the old one."""
    for value in values:
        number = _as_float(value)
        if number is not None:
            return number
    return current


def _fuel_capacity(value: Any) -> float | None:
    """Main-tank size from either journal shape.

    ``LoadGame`` writes a plain number, while ``Loadout`` writes
    ``{"Main": ..., "Reserve": ...}``.  The main tank is the number the fuel
    gauge and the startup event use; the reserve is a separate small supply.
    """
    if isinstance(value, dict):
        return _as_float(value.get("Main"))
    return _as_float(value)


def _as_float(value: Any) -> float | None:
    if value is None or isinstance(value, bool):
        return None
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def _as_int(value: Any) -> int:
    if value is None or isinstance(value, bool):
        return 0
    try:
        return int(value)
    except (TypeError, ValueError):
        return 0


def _as_text(value: Any) -> str:
    if value is None:
        return ""
    return str(value).strip()


__all__ = [
    "JOURNAL_PREFIX",
    "JOURNAL_SUFFIX",
    "STRATUM_GENUS",
    "STRATUM_SPECIES_NAMES",
    "STRATUM_TECTONICAS_SPECIES",
    "TARGET_SPECIES_NAME",
    "DssScan",
    "FootfalledBody",
    "JournalProbe",
    "JournalSnapshot",
    "OrganicScan",
    "default_journal_directory",
    "is_stratum_genus",
    "is_target_species",
    "journal_candidates",
    "latest_journal_file",
    "parse_journal",
    "probe_directory",
    "read_snapshot",
]

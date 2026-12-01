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
from dataclasses import dataclass, field, replace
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


#: A prospected asteroid, as the prospector limpet reported it.
#:
#: This is the **only** place the game names an asteroid's contents: the pulse
#: wave analyser writes nothing at all, and ``MotherlodeMaterial`` appears in the
#: same event as the composition, so "is it a core" is knowable only after the
#: limpet is spent.  The record is kept because two useful things follow from it:
#: the per-ring history ("this ring averaged 18 limpets per core") and the
#: clustering rule below.
@dataclass(frozen=True)
class ProspectedAsteroid:
    """One ``ProspectedAsteroid`` event."""

    timestamp: str = ""
    system_name: str = ""
    system_id64: int = 0
    body_name: str = ""
    #: Materials the limpet reported, ``name`` folded to lower case.
    materials: tuple[tuple[str, float], ...] = ()
    #: ``low`` / ``medium`` / ``high``, or ``""`` when the game did not say.
    content: str = ""
    #: What is left in the asteroid, 0..100.  100 means untouched.
    remaining: float | None = None
    #: The core material; empty for an ordinary asteroid.
    motherlode: str = ""

    @property
    def is_core(self) -> bool:
        """True when the limpet found a motherlode."""
        return bool(self.motherlode)

    @property
    def depleted(self) -> bool:
        """True when the asteroid was already mined out."""
        return self.remaining is not None and self.remaining <= 0.0

    def material_percent(self, name: str) -> float:
        wanted = name.casefold()
        for mineral, proportion in self.materials:
            if mineral.casefold() == wanted:
                return proportion
        return 0.0

    @property
    def key(self) -> str:
        """Identity for de-duplication: system, body, contents and remaining.

        The game gives an asteroid no id, so the composition is the identity --
        the same rule the community tools use.  ``Remaining`` is part of it
        because re-prospecting a half-mined rock must not look like a duplicate.
        """
        system = str(self.system_id64) if self.system_id64 else _fold(self.system_name)
        body = _fold(self.body_name)
        contents = ",".join(
            f"{name}:{round(proportion, 4)}" for name, proportion in self.materials
        )
        return f"{system}|{body}|{contents}|{self.remaining}"


@dataclass(frozen=True)
class ScannedBody:
    """A body the commander scanned in this session, with what the scan said.

    The scan is the only source of a body's physical figures when the catalogue
    has none: on the frontier EDDN holds nothing, so a route built from Spansh
    finds no candidates at all while the journal already carries everything the
    gate needs -- gravity, temperature, pressure, atmosphere, subtype.  Reading
    it is what lets the tour work where the commander actually is, instead of
    only in systems someone else already surveyed.
    """

    system_name: str = ""
    system_id64: int = 0
    body_name: str = ""
    body_id: int = 0
    #: ``PlanetClass`` as the journal writes it ("High metal content body").
    subtype: str = ""
    atmosphere: str = ""
    gravity: float | None = None
    temperature: float | None = None
    #: Pascal.  The journal reports surface pressure in Pa; the gate wants atm.
    pressure: float | None = None
    is_landable: bool = False
    radius: float | None = None
    earth_masses: float | None = None
    volcanism: str = ""
    tidally_locked: bool | None = None
    terraformable: bool | None = None
    distance_to_arrival: float | None = None
    #: Rings as ``(name, ring class)``; empty for a body without rings.
    rings: tuple[tuple[str, str], ...] = ()
    timestamp: str = ""
    #: True when the scan reported someone already set foot here.
    footfalled: bool | None = None
    #: Biological signal count from ``FSSBodySignals`` for this body, when the
    #: commander ran the FSS.  ``None`` means "not reported", which the tour
    #: treats as insufficient: a landing costs more than a one-genus sample.
    biological_signals: int | None = None

    @property
    def key(self) -> str:
        system = str(self.system_id64) if self.system_id64 else _fold(self.system_name)
        body = str(self.body_id) if self.body_id else _fold(self.body_name)
        return f"{system}|{body}"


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
    #: Current ship mass in tonnes, as ``Loadout`` reports it.  This is the
    #: figure a jump is actually computed from: the same FSD covers less
    #: distance with a full hold, so a route plotted from the unladen maximum
    #: can ask for jumps the ship cannot make.
    mass: float | None = None
    #: Mass without cargo, so the two together explain ``mass``.
    unladen_mass: float | None = None
    #: Tonnes currently in the hold, and how many fit.
    cargo: int = 0
    cargo_capacity: int = 0
    updated_at: str = ""
    system_id64: int = 0
    body_name: str = ""
    body_id: int = 0
    #: The commander is out of the pilot's seat: on foot, or in an SRV.  The
    #: fuel figure then belongs to the suit or the buggy, not to the ship, so
    #: the ship card says "На ногах" instead of a number that would be a lie.
    on_foot: bool = False
    vehicle: str = ""
    organic: tuple[OrganicScan, ...] = ()
    dss_bodies: tuple[DssScan, ...] = ()
    #: Genera per body from ``SAASignalsFound``, keyed ``<system id>|<body>``.
    #: Empty tuple means "the scan ran and found no biology", which is an answer,
    #: not an absence -- the distinction the DSS confirmation depends on.
    dss_genuses: dict[str, tuple[str, ...]] = field(default_factory=dict)
    footfalled: tuple[FootfalledBody, ...] = ()
    #: Limpet readings from this journal, oldest first.
    prospects: tuple[ProspectedAsteroid, ...] = ()
    #: Planets this journal scanned, with the figures the gate needs.  On the
    #: frontier the catalogue holds nothing, so this is the only body source.
    scanned_bodies: tuple[ScannedBody, ...] = ()
    #: Biological signals per body from ``FSSBodySignals``, keyed
    #: ``<system id>|<body name folded>``.  The tour needs at least two genera
    #: to consider a landing worthwhile.
    biological_counts: dict[str, int] = field(default_factory=dict)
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
    newest_name = ""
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
        # Files written in the same clock tick share an mtime; the name carries
        # the session timestamp, so it settles the tie instead of leaving the
        # choice to directory order.
        if stamp > newest_stamp or (stamp == newest_stamp and name > newest_name):
            newest = candidate
            newest_stamp = stamp
            newest_name = name
    return newest


def journal_files(directory: Path | str | None) -> list[Path]:
    """Every ``Journal.*.log`` in the folder, oldest first.

    The live readings -- ship, fuel, current system -- must come from the newest
    file only, or the snapshot would describe a session that ended hours ago.
    The *history*, though, is the opposite case: a body sampled last session is
    still finished, and re-offering it wastes hours.  This is the list for that.
    """
    if directory is None:
        return []
    root = Path(directory)
    if not root.is_dir():
        return []
    found: list[tuple[str, Path]] = []
    try:
        candidates = list(root.iterdir())
    except OSError:
        return []
    for candidate in candidates:
        name = candidate.name
        if not (name.startswith(JOURNAL_PREFIX) and name.endswith(JOURNAL_SUFFIX)):
            continue
        if not candidate.is_file():
            continue
        found.append((name, candidate))
    # Name order, not mtime: the journal name carries the session timestamp, and
    # a copied or restored file keeps a misleading mtime while its name does not.
    found.sort()
    return [path for _name, path in found]


@dataclass(frozen=True, slots=True)
class JournalHistory:
    """What earlier sessions already finished, across every journal file.

    ``VisitObservation`` keys are ``(system_id64, body name)``, the same shape
    the planner filters with.  A body appears in :attr:`analysed` when the
    commander completed an ``Analyse`` on it and in :attr:`footfalled` when a
    ``Scan`` reported ``WasFootfalled``.  Both mean "do not offer this again".
    """

    files: int = 0
    analysed: frozenset[tuple[int, str]] = frozenset()
    footfalled: frozenset[tuple[int, str]] = frozenset()
    error: str = ""

    def __bool__(self) -> bool:
        return bool(self.files)


def read_journal_history(
    directory: Path | str | None = None, *, limit: int = 200
) -> JournalHistory:
    """Scan every journal in the folder for finished targets and taken bodies.

    ``limit`` caps how many files are parsed, newest first: a commander with
    two thousand files should not wait for all of them when the last fifty
    already contain the current tour.  The newest files are the relevant ones.
    """
    paths = journal_files(_journal_root(directory))
    if not paths:
        return JournalHistory()
    if limit > 0 and len(paths) > limit:
        paths = paths[-limit:]
    state = _JournalState()
    files = 0
    for path in paths:
        try:
            with path.open("rb") as handle:
                data = handle.read()
        except OSError:
            continue
        files += 1
        for raw in data.split(b"\n"):
            if raw.strip():
                state.apply_line(raw.decode("utf-8-sig", errors="replace"))
    snapshot = state.snapshot()
    return JournalHistory(
        files=files,
        analysed=frozenset(snapshot.analysed_keys),
        footfalled=frozenset(snapshot.footfalled_keys),
    )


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

@dataclass
class _JournalState:
    """Mutable accumulator for journal events.

    Shared by the one-shot parser and the incremental reader so both apply an
    event exactly the same way.  Every collection is keyed by a stable identity
    (system/body/species), which is what keeps a re-read from duplicating a
    find.
    """

    ship: str = ""
    ship_name: str = ""
    system: str = ""
    system_id: int = 0
    fuel: float | None = None
    capacity: float | None = None
    jump_range: float | None = None
    #: Ship mass in tonnes and the two figures that explain it; see
    #: :attr:`JournalSnapshot.mass` for why a route needs the loaded one.
    mass: float | None = None
    unladen_mass: float | None = None
    cargo: int = 0
    cargo_capacity: int = 0
    updated_at: str = ""
    body_name: str = ""
    body_id: int = 0
    #: True while the commander is out of the pilot's seat.
    on_foot: bool = False
    #: ``""``, ``"srv"`` or ``"foot"`` -- what they are out in.
    vehicle: str = ""
    system_names: dict[int, str] = field(default_factory=dict)
    body_names: dict[tuple[str, str], str] = field(default_factory=dict)
    organic: dict[str, OrganicScan] = field(default_factory=dict)
    dss: dict[str, DssScan] = field(default_factory=dict)
    #: Genera per body from ``SAASignalsFound``, keyed like ``dss``.  The
    #: detailed surface scan is the only place the journal names genera, so
    #: this is what turns "DSS finished" into "Stratum is here" or "it is not".
    #: An empty tuple is a real answer: the scan happened and found no biology.
    dss_genuses: dict[str, tuple[str, ...]] = field(default_factory=dict)
    #: Planet scans by body key.  The journal is the only source of a body's
    #: figures on the frontier, where the catalogue holds nothing.
    scanned_bodies: dict[str, ScannedBody] = field(default_factory=dict)
    #: Biological signal counts from ``FSSBodySignals``, keyed by
    #: ``<system id>|<body name>``.  The catalogue publishes the same number in
    #: ``signals``; the journal has it as soon as the commander runs the FSS, so
    #: a body can be judged before Spansh is asked.  ``None`` is never stored:
    #: absence means "not reported".
    biological_counts: dict[str, int] = field(default_factory=dict)
    #: Limpet readings, in the order the game wrote them.  A list, not a dict:
    #: the order is the evidence for the clustering rule, and two different
    #: asteroids with identical contents must both count.
    prospects: list[ProspectedAsteroid] = field(default_factory=list)
    footfalled: dict[tuple[int, str], FootfalledBody] = field(
        default_factory=dict
    )

    def apply_line(self, line: str) -> None:
        """Apply one JSON line, ignoring the half-written tail of a journal."""
        line = line.strip()
        if not line:
            return
        try:
            record = json.loads(line)
        except ValueError:
            # A half-written last line happens while the game is running.
            return
        if isinstance(record, dict):
            self.apply(record)

    def apply(self, record: dict[str, Any]) -> None:
        event = record.get("event")
        if not isinstance(event, str):
            return

        timestamp = _as_text(record.get("timestamp"))
        if timestamp:
            self.updated_at = timestamp

        record_system_id = _as_int(record.get("SystemAddress")) or self.system_id
        record_system_name = _as_text(record.get("StarSystem")) or self.system
        if record_system_id and record_system_name:
            self.system_names[record_system_id] = record_system_name

        event_body_name = _as_text(record.get("BodyName"))
        event_body_id = _as_int(record.get("BodyID"))
        if event == "ScanOrganic":
            # ScanOrganic carries the numeric id in Body and has no BodyName.
            event_body_id = _as_int(record.get("Body")) or event_body_id
        if event_body_name and event_body_id:
            self.body_names[
                _body_map_key(
                    record_system_id,
                    record_system_name,
                    event_body_id,
                )
            ] = event_body_name

        if event == "LoadGame":
            reported_ship = _as_text(record.get("Ship"))
            if reported_ship and _is_commander_ship(reported_ship):
                self.ship = reported_ship
            # An SRV or a suit reports its own tank or energy in ``FuelLevel``.
            # The test must look at the ship **in this event**, not at the one
            # already stored: a commander who saved the game on foot afterwards
            # loads with ``Ship="ExplorationSuit_Class1"`` and ``FuelLevel=1.0``,
            # while ``self.ship`` still names the ship from the previous session.
            # Reading the stored ship is how a full 128-ton tank became
            # "1.0 / 128.0" -- reproduced 2026-11-29.
            reported_is_ship = bool(reported_ship) and _is_commander_ship(
                reported_ship
            )
            if reported_is_ship:
                self.on_foot = False
                self.vehicle = ""
                self.fuel = _latest_float(
                    self.fuel, record.get("FuelLevel"), record.get("Fuel")
                )
                self.capacity = _latest_float(
                    self.capacity, _fuel_capacity(record.get("FuelCapacity"))
                )
            elif reported_ship:
                # Loaded outside the pilot's seat: the fuel in this event belongs
                # to the suit or the buggy, so the snapshot says "out of the
                # ship" instead of carrying a number that means something else.
                self.on_foot = True
                self.vehicle = (
                    "srv" if "buggy" in reported_ship.casefold() else "foot"
                )
        elif event == "Loadout":
            self.ship = _as_text(record.get("Ship")) or self.ship
            self.ship_name = _as_text(record.get("ShipName")) or self.ship_name
            # A Loadout is only written for a ship, so the commander is back in
            # the seat even if the last LoadGame happened on foot.
            if _is_commander_ship(self.ship):
                self.on_foot = False
                self.vehicle = ""
            self.jump_range = _latest_float(
                self.jump_range, record.get("MaxJumpRange")
            )
            # ``MaxJumpRange`` is the unladen figure.  A full hold makes the
            # ship heavier and every jump shorter, so the masses are read too:
            # passing the unladen number to the plotter is what produced routes
            # with jumps the ship could not actually make.
            self.mass = _latest_float(self.mass, record.get("Mass"))
            self.unladen_mass = _latest_float(
                self.unladen_mass, record.get("UnladenMass")
            )
            cargo = _as_int(record.get("Cargo"))
            if cargo is not None:
                self.cargo = max(0, cargo)
            capacity = _as_int(record.get("CargoCapacity"))
            if capacity is not None:
                self.cargo_capacity = max(0, capacity)
            self.fuel = _latest_float(
                self.fuel, record.get("FuelLevel"), record.get("Fuel")
            )
            self.capacity = _latest_float(
                self.capacity,
                _fuel_capacity(record.get("FuelCapacity")),
                record.get("MaxFuel"),
            )
        elif event in SYSTEM_EVENTS:
            self.system = _as_text(record.get("StarSystem")) or self.system
            self.system_id = (
                _as_int(record.get("SystemAddress")) or self.system_id
            )
            # A jump or a location event is written from the pilot's seat even
            # when the last LoadGame was on foot: boarding is not always logged
            # before the next jump.
            if _as_bool(record.get("OnFoot")) is not True:
                self.on_foot = False
                self.vehicle = ""
            self.fuel = _latest_float(
                self.fuel, record.get("FuelLevel"), record.get("Fuel")
            )
        elif event in ("Embark", "Disembark", "Docked", "Undocked"):
            on_foot = _as_bool(record.get("OnFoot"))
            if event == "Disembark" or on_foot is True:
                self.on_foot = True
                self.vehicle = "foot"
            elif event == "Embark" or on_foot is False:
                self.on_foot = False
                self.vehicle = ""
        elif event == "SRV":
            pass
        elif event == "LaunchSRV":
            self.on_foot = True
            self.vehicle = "srv"
        elif event == "DockSRV":
            self.on_foot = False
            self.vehicle = ""
        elif event == "RefuelAll":
            # A station fills the main tank to capacity; the event itself only
            # carries how much was added, so the gauge needs the capacity.
            if self.capacity is not None:
                self.fuel = self.capacity
        elif event == "FuelScoop":
            self.fuel = _latest_float(self.fuel, record.get("Total"))
        elif event == "ScanOrganic":
            organic_scan = _organic_scan(
                record,
                system_name=record_system_name,
                system_id64=record_system_id,
                body_names=self.body_names,
                current_body_name=self.body_name,
                current_body_id=self.body_id,
                timestamp=timestamp,
            )
            if organic_scan is not None:
                previous = self.organic.get(organic_scan.key)
                if previous is not None:
                    organic_scan = replace(
                        organic_scan,
                        body_name=organic_scan.body_name or previous.body_name,
                        timestamp=organic_scan.timestamp or previous.timestamp,
                    )
                self.organic[organic_scan.key] = organic_scan
        elif event == "Scan":
            footfall = _footfalled_body(record)
            if footfall is not None:
                self.footfalled[footfall.key] = footfall
            scanned = _scanned_body(
                record,
                system_name=record_system_name,
                system_id64=record_system_id,
                timestamp=timestamp,
            )
            if scanned is not None:
                self.scanned_bodies[scanned.key] = scanned
        elif event == "FSSBodySignals":
            count = _biological_signal_count(record)
            if count is not None:
                body = _as_text(record.get("BodyName"))
                system_id = _as_int(record.get("SystemAddress"))
                if body:
                    key = (
                        f"{system_id}|{_fold(body)}"
                        if system_id
                        else _fold(body)
                    )
                    self.biological_counts[key] = count
        elif event == "ProspectedAsteroid":
            prospect = _prospected_asteroid(
                record,
                system_name=record_system_name,
                system_id64=record_system_id,
                timestamp=timestamp,
                # The event itself carries no ``Body``: verified on 422 live
                # journals, its only fields are Content, Materials, Remaining and
                # Localised.  The ring it belongs to is whatever cluster the
                # commander is inside, which the surrounding events already set.
                body_name=self.body_name,
            )
            if prospect is not None:
                self.prospects.append(prospect)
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
            self.dss[dss_scan.key] = dss_scan
        elif event == "SAASignalsFound":
            # Written after a detailed surface scan, and the only journal event
            # that names the genera on a body.  ``SAAScanComplete`` says a scan
            # finished but not what it found, so before this the app could not
            # tell "DSS done, Stratum present" from "DSS done, nothing there".
            #
            # Measured on live journals 2026-11-30: Genuses is a list of
            # ``{"Name": "$Codex_Ent_Stratum_Genus_Name;"}`` records, and a body
            # with no biology writes the event with an empty list or not at all.
            genuses = _genus_names(record.get("Genuses"))
            key = (
                f"{record_system_id}|{_fold(event_body_name)}"
                if record_system_id
                else _fold(event_body_name)
            )
            if key:
                self.dss_genuses[key] = genuses
                if event_body_name:
                    self.body_names[event_body_name.casefold()] = event_body_name

        if event in JUMP_EVENTS:
            self.body_name = ""
            self.body_id = 0
        elif event == "Location" and not event_body_name:
            self.body_name = ""
            self.body_id = 0
        elif event_body_name:
            self.body_name = event_body_name
            self.body_id = event_body_id

    def snapshot(self) -> JournalSnapshot:
        return JournalSnapshot(
            ship=self.ship,
            ship_name=self.ship_name,
            system=self.system,
            fuel=self.fuel,
            fuel_capacity=self.capacity,
            max_jump_range=self.jump_range,
            mass=self.mass,
            unladen_mass=self.unladen_mass,
            cargo=self.cargo,
            cargo_capacity=self.cargo_capacity,
            updated_at=self.updated_at,
            system_id64=self.system_id,
            body_name=self.body_name,
            body_id=self.body_id,
            on_foot=self.on_foot,
            vehicle=self.vehicle,
            organic=_resolve_organics(
                self.organic, self.body_names, self.system_names
            ),
            dss_bodies=tuple(self.dss.values()),
            dss_genuses=dict(self.dss_genuses),
            footfalled=tuple(
                self.footfalled[key] for key in sorted(self.footfalled)
            ),
            prospects=tuple(self.prospects),
            # The neighbourhood rule needs exactly two genera, and the FSS count
            # arrives in a separate event from the DSS scan.  Merging them here
            # is what lets a body read from the journal carry both facts: the
            # footfall flag from its scan and the genus count from its FSS.
            scanned_bodies=tuple(
                replace(
                    body,
                    biological_signals=self.biological_counts.get(
                        f"{body.system_id64}|{_fold(body.body_name)}"
                        if body.system_id64
                        else _fold(body.body_name)
                    ),
                )
                for body in self.scanned_bodies.values()
            ),
            biological_counts=dict(self.biological_counts),
        )


def parse_journal(handle: TextIO) -> JournalSnapshot:
    """Apply journal events in order and return the final snapshot."""
    state = _JournalState()
    for raw_line in handle:
        state.apply_line(raw_line)
    return state.snapshot()


@dataclass(frozen=True)
class JournalScan:
    """What a directory offers the incremental reader right now.

    The app uses this to decide whether a read is a no-op and whether the work
    is large enough to move off the window thread.  ``reload`` means the
    reader's accumulated state cannot be extended: the journal was rotated,
    truncated, replaced under the same name, or an explicit reload was asked
    for.
    """

    path: str = ""
    size: int = 0
    mtime: float = 0.0
    reload: bool = False
    pending_bytes: int = 0
    error: str = ""

    @property
    def usable(self) -> bool:
        return bool(self.path) and not self.error


@dataclass(frozen=True)
class JournalReadResult:
    """The outcome of one incremental read."""

    snapshot: JournalSnapshot | None = None
    changed: bool = False
    reloaded: bool = False
    bytes_read: int = 0
    error: str = ""


class JournalReader:
    """Incremental, read-only reader for the newest journal file.

    The reader remembers the byte offset of the last complete line and the
    partial trailing bytes, so a poll parses only what the game appended since
    the previous call.  The offset advances by exactly the bytes fetched, and a
    line without its newline is held in ``_tail`` until the rest arrives.

    A different file, a shorter file or a changed inode means the old
    accumulator cannot be trusted: the state is reset and the whole file is
    parsed again.  The accumulator is keyed by system/body/species, so a
    re-read produces the same snapshot instead of duplicate finds.
    """

    def __init__(self) -> None:
        self._path = ""
        self._identity: tuple[int, int] | None = None
        self._offset = 0
        self._tail = b""
        self._state = _JournalState()
        self._snapshot: JournalSnapshot | None = None
        self._error = ""

    @property
    def snapshot(self) -> JournalSnapshot | None:
        return self._snapshot

    @property
    def offset(self) -> int:
        """Byte position after the last complete line already applied."""
        return self._offset

    @property
    def error(self) -> str:
        return self._error

    def reset(self) -> None:
        """Forget the file and everything parsed from it."""
        self._path = ""
        self._identity = None
        self._offset = 0
        self._tail = b""
        self._state = _JournalState()
        self._snapshot = None
        self._error = ""

    def probe(
        self, directory: Path | str | None = None, *, force: bool = False
    ) -> JournalScan:
        """Stat the newest journal and say what the next read would do."""
        journal = latest_journal_file(_journal_root(directory))
        if journal is None:
            return JournalScan(reload=bool(self._path or self._snapshot))
        try:
            stat = journal.stat()
        except OSError as exc:
            return JournalScan(
                path=str(journal), error=f"журнал не читается: {exc}"
            )
        path = str(journal)
        identity = _file_identity(stat)
        size = int(stat.st_size)
        reload_required = (
            force
            or path != self._path
            or identity != self._identity
            or size < self._offset
        )
        return JournalScan(
            path=path,
            size=size,
            mtime=float(stat.st_mtime),
            reload=reload_required,
            pending_bytes=(
                0 if reload_required else max(0, size - self._offset)
            ),
        )

    def read(
        self, directory: Path | str | None = None, *, force: bool = False
    ) -> JournalReadResult:
        """Apply bytes appended since the previous call.

        ``force`` always re-reads the whole file.  A missing journal clears the
        reader; an unreadable one leaves the previous snapshot in place and
        reports the error, because a transient file lock must not erase the
        commander's progress.
        """
        scan = self.probe(directory, force=force)
        if scan.error:
            self._error = f"Журнал не прочитан: {scan.error}"
            return JournalReadResult(
                snapshot=self._snapshot, error=self._error
            )
        if not scan.path:
            changed = self._snapshot is not None
            self.reset()
            return JournalReadResult(
                snapshot=None, changed=changed, reloaded=changed
            )

        journal = Path(scan.path)
        try:
            handle = journal.open("rb")
        except OSError as exc:
            self._error = f"Журнал не прочитан: {exc}"
            return JournalReadResult(
                snapshot=self._snapshot, error=self._error
            )
        try:
            with handle:
                before = os.fstat(handle.fileno())
                identity = _file_identity(before)
                size_before = int(before.st_size)
                # Decide from the handle we actually opened, not from the
                # earlier stat: the game may have rotated the file in between.
                reloaded = (
                    force
                    or scan.path != self._path
                    or identity != self._identity
                    or size_before < self._offset
                )
                handle.seek(0 if reloaded else self._offset)
                data = handle.read()
                after = os.fstat(handle.fileno())
        except OSError as exc:
            self._error = f"Журнал не прочитан: {exc}"
            return JournalReadResult(
                snapshot=self._snapshot, error=self._error
            )

        if reloaded:
            self._state = _JournalState()
            self._tail = b""
            self._offset = 0
        self._path = scan.path
        self._identity = identity
        self._error = ""
        if data:
            self._consume(data)

        snapshot = replace(
            self._state.snapshot(),
            journal_file=scan.path,
            journal_size=int(after.st_size),
            journal_mtime=float(after.st_mtime),
        )
        self._snapshot = snapshot
        return JournalReadResult(
            snapshot=snapshot,
            changed=reloaded or bool(data),
            reloaded=reloaded,
            bytes_read=len(data),
        )

    def _consume(self, data: bytes) -> None:
        """Apply every complete line in ``data``; keep the unfinished tail."""
        chunk = self._tail + data
        lines = chunk.split(b"\n")
        # The last element has no newline yet: a line the game is still
        # writing.  Holding it is what lets the next poll parse it exactly
        # once instead of dropping it or parsing half of it.
        self._tail = lines.pop()
        for raw in lines:
            self._state.apply_line(
                raw.decode("utf-8-sig", errors="replace")
            )
        self._offset += len(data)


def read_snapshot(directory: Path | str | None = None) -> JournalSnapshot | None:
    """Snapshot from the newest journal file, or ``None`` when there is none."""
    return JournalReader().read(directory, force=True).snapshot


def _journal_root(directory: Path | str | None) -> Path | None:
    return Path(directory) if directory is not None else default_journal_directory()


def _file_identity(stat: os.stat_result) -> tuple[int, int]:
    """Device and inode, so a replaced journal is not mistaken for growth."""
    return (int(getattr(stat, "st_dev", 0)), int(getattr(stat, "st_ino", 0)))


def _genus_names(value: Any) -> tuple[str, ...]:
    """Genus names from ``SAASignalsFound``, de-duplicated, order kept.

    The game writes ``[{"Name": "$Codex_Ent_Stratum_Genus_Name;"}, ...]`` and
    sometimes ``[{"Name": "...", "Name_Localised": "Stratum"}]``.  The localised
    text is preferred for display, but the code is what ``is_stratum_genus``
    matches, so both are kept in the tuple and the caller picks.

    An unexpected shape becomes an empty tuple: "the scan found no genera" is
    the honest reading of a list the game did not give.
    """
    if not isinstance(value, (list, tuple)):
        return ()
    names: list[str] = []
    for item in value:
        if isinstance(item, dict):
            # The code is the identity; ``Name_Localised`` is only the screen
            # text and is absent on a Russian client that has not seen the
            # genus yet.  ``is_stratum_genus`` matches the code, so the code is
            # what goes in the tuple.
            raw = item.get("Name") or item.get("Name_Localised") or ""
        else:
            raw = item
        text = str(raw or "").strip()
        if not text:
            continue
        if text not in names:
            names.append(text)
    return tuple(names)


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


def _prospected_asteroid(
    record: dict[str, Any],
    *,
    system_name: str,
    system_id64: int,
    timestamp: str,
    body_name: str = "",
) -> ProspectedAsteroid | None:
    """One ``ProspectedAsteroid`` event, or ``None`` when it carries no reading.

    The event names no body: its fields are ``Content``, ``Materials``,
    ``Remaining`` and their localised twins, checked against 422 journals.  The
    cluster the asteroid belongs to therefore has to come from the state the
    surrounding ``SupercruiseExit`` / ``SAASignalsFound`` set, which is why
    ``body_name`` is a parameter rather than a lookup.
    """
    raw_materials = record.get("Materials")
    materials: list[tuple[str, float]] = []
    if isinstance(raw_materials, list):
        for item in raw_materials:
            if not isinstance(item, dict):
                continue
            name = _as_text(item.get("Name"))
            if not name:
                continue
            proportion = _as_float(item.get("Proportion"))
            materials.append((name.casefold(), proportion or 0.0))
    if not materials:
        return None
    content = _fold(_as_text(record.get("Content")))
    for prefix in ("$asteroidmaterialcontent_", "$asteroidmaterialcontent"):
        if content.startswith(prefix):
            content = content[len(prefix):]
    content = content.strip("$;").strip()
    return ProspectedAsteroid(
        timestamp=timestamp,
        system_name=system_name,
        system_id64=system_id64,
        body_name=body_name,
        materials=tuple(materials),
        content=content,
        remaining=_as_float(record.get("Remaining")),
        motherlode=_as_text(record.get("MotherlodeMaterial")),
    )


#: Standard atmosphere in pascals, for converting journal pressure to atmospheres.
#:
#: The journal reports ``SurfacePressure`` in Pa (``33121628.0`` for 327 atm),
#: while every threshold in the gate, the scorer and the seed is in atm.  The
#: two must not be mixed: a thin-sulphur-dioxide window is about 0.004 atm, which
#: is 400 Pa, so reading the Pa figure directly would reject everything.
PASCAL_PER_ATMOSPHERE = 101325.0

#: Standard gravity in m/s², for converting journal gravity to g.
#:
#: ``SurfaceGravity`` is metres per second squared: a 0.37 g world reports
#: ``3.63``.  The gate, the scorer and the seed all speak in g, so the raw figure
#: has to be divided.  Read straight, every body looked 9.8 times too heavy and
#: fell outside every window -- measured 2026-11-29, 186 high-metal worlds
#: rejected for that reason alone.
MPS2_PER_G = 9.80665


def _biological_signal_count(record: dict[str, Any]) -> int | None:
    """Biological signals of an ``FSSBodySignals`` event, or ``None``.

    The event lists every signal type on a body; only the biological one counts
    here, and its ``Count`` is the number of genera the FSS found.  A body with
    one biological signal has a single genus, which is the case the tour now
    refuses: one sample does not pay for a landing.
    """
    signals = record.get("Signals")
    if not isinstance(signals, list):
        return None
    total: int | None = None
    for signal in signals:
        if not isinstance(signal, dict):
            continue
        if "Biological" not in str(signal.get("Type") or ""):
            continue
        count = _as_int(signal.get("Count"))
        if count is None:
            continue
        total = (total or 0) + count
    return total


def _scanned_body(
    record: dict[str, Any],
    *,
    system_name: str,
    system_id64: int,
    timestamp: str,
) -> ScannedBody | None:
    """One planet ``Scan``, or ``None`` for a star, belt or half-reported body.

    A planet scan is the only place the journal carries a body's figures, and on
    the frontier it is the only place they exist at all.  Stars are skipped: the
    gate screens planets, and a star has neither gravity nor a surface window.
    """
    if record.get("StarType"):
        return None
    subtype = _as_text(record.get("PlanetClass"))
    if not subtype:
        return None
    body_id = _as_int(record.get("BodyID"))
    body_name = _as_text(record.get("BodyName"))
    if not body_name:
        return None
    pressure_pa = _as_float(record.get("SurfacePressure"))
    gravity_mps2 = _as_float(record.get("SurfaceGravity"))
    rings: list[tuple[str, str]] = []
    raw_rings = record.get("Rings")
    if isinstance(raw_rings, list):
        for ring in raw_rings:
            if not isinstance(ring, dict):
                continue
            name = _as_text(ring.get("Name"))
            if not name:
                continue
            rings.append((name, _as_text(ring.get("RingClass"))))
    return ScannedBody(
        system_name=system_name,
        system_id64=system_id64,
        body_name=body_name,
        body_id=body_id,
        subtype=subtype,
        atmosphere=_as_text(record.get("Atmosphere")),
        gravity=(
            gravity_mps2 / MPS2_PER_G if gravity_mps2 is not None else None
        ),
        temperature=_as_float(record.get("SurfaceTemperature")),
        pressure=(
            pressure_pa / PASCAL_PER_ATMOSPHERE if pressure_pa is not None else None
        ),
        is_landable=record.get("Landable") is True,
        radius=_as_float(record.get("Radius")),
        earth_masses=_as_float(record.get("MassEM")),
        volcanism=_as_text(record.get("Volcanism")),
        tidally_locked=(
            record.get("TidalLock") if isinstance(record.get("TidalLock"), bool) else None
        ),
        terraformable=(
            bool(_as_text(record.get("TerraformState")))
            if record.get("TerraformState") is not None
            else None
        ),
        distance_to_arrival=_as_float(record.get("DistanceFromArrivalLS")),
        rings=tuple(rings),
        timestamp=timestamp,
        footfalled=(
            record.get("WasFootfalled")
            if isinstance(record.get("WasFootfalled"), bool)
            else None
        ),
    )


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


def _is_commander_ship(ship: str) -> bool:
    """False for an SRV or a suit, which report their own tank or energy."""
    code = ship.casefold()
    return bool(code) and "suit" not in code and "buggy" not in code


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


def _as_bool(value: Any) -> bool | None:
    """True, False or None for "the journal did not say"."""
    if value is None or isinstance(value, bool):
        return value
    text = str(value).strip().casefold()
    if text in {"true", "yes", "1"}:
        return True
    if text in {"false", "no", "0"}:
        return False
    return None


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
    "JournalReadResult",
    "JournalReader",
    "JournalScan",
    "JournalSnapshot",
    "OrganicScan",
    "ProspectedAsteroid",
    "ScannedBody",
    "default_journal_directory",
    "is_stratum_genus",
    "is_target_species",
    "journal_candidates",
    "latest_journal_file",
    "parse_journal",
    "probe_directory",
    "read_snapshot",
]

"""Reading the Elite Dangerous journal: newest file, final state, no writes."""

from __future__ import annotations

import json
import os
from pathlib import Path

import pytest

from stratum_desktop.journal import (
    JOURNAL_PREFIX,
    JOURNAL_SUFFIX,
    STRATUM_TECTONICAS_SPECIES,
    JournalReader,
    is_stratum_genus,
    is_target_species,
    journal_candidates,
    latest_journal_file,
    parse_journal,
    probe_directory,
    read_snapshot,
)


def write_journal(directory: Path, name: str, events: list[dict]) -> Path:
    path = directory / f"{JOURNAL_PREFIX}{name}{JOURNAL_SUFFIX}"
    path.write_text(
        "\n".join(json.dumps(event) for event in events) + "\n",
        encoding="utf-8",
    )
    return path


def test_events_are_applied_in_order_and_the_last_value_wins(
    tmp_path: Path,
) -> None:
    path = write_journal(
        tmp_path,
        "2026-11-17T100000.01",
        [
            {
                "event": "LoadGame",
                "Ship": "CobraMkIII",
                "Fuel": 8.0,
                "FuelCapacity": 32.0,
                "timestamp": "2026-11-17T10:00:00Z",
            },
            {
                "event": "Loadout",
                "Ship": "CobraMkIII",
                "ShipName": "Long Shot",
                "MaxJumpRange": 28.4,
                "FuelLevel": 20.0,
                "FuelCapacity": 32.0,
                "timestamp": "2026-11-17T10:00:01Z",
            },
            {
                "event": "FSDJump",
                "StarSystem": "Synuefe XX-X",
                "FuelLevel": 12.5,
                "timestamp": "2026-11-17T10:05:00Z",
            },
        ],
    )

    snapshot = read_snapshot(tmp_path)

    assert snapshot is not None
    assert snapshot.ship == "CobraMkIII"
    assert snapshot.ship_name == "Long Shot"
    assert snapshot.system == "Synuefe XX-X"
    assert snapshot.max_jump_range == 28.4
    assert snapshot.fuel == 12.5
    assert snapshot.fuel_capacity == 32.0
    assert snapshot.updated_at == "2026-11-17T10:05:00Z"
    assert path.read_text(encoding="utf-8")  # still there, untouched


def test_loadgame_and_loadout_fuel_shapes_are_both_understood(
    tmp_path: Path,
) -> None:
    write_journal(
        tmp_path,
        "2026-11-17T100000.01",
        [
            {
                "event": "LoadGame",
                "Ship": "PythonMkII",
                "FuelLevel": 16.0,
                "FuelCapacity": 16.0,
            },
            {
                "event": "Loadout",
                "Ship": "python_nx",
                "MaxJumpRange": 17.949036,
                "FuelCapacity": {"Main": 16.0, "Reserve": 0.83},
            },
        ],
    )

    snapshot = read_snapshot(tmp_path)

    assert snapshot is not None
    assert snapshot.ship == "python_nx"
    assert snapshot.max_jump_range == pytest.approx(17.949036)
    assert snapshot.fuel == pytest.approx(16.0)
    assert snapshot.fuel_capacity == pytest.approx(16.0)


def test_suit_energy_is_not_mistaken_for_ship_fuel(tmp_path: Path) -> None:
    write_journal(
        tmp_path,
        "2026-11-17T100000.01",
        [
            {
                "event": "LoadGame",
                "Ship": "ExplorationSuit_Class1",
                "FuelLevel": 1.0,
                "FuelCapacity": 1.0,
            },
            {
                "event": "Loadout",
                "Ship": "python_nx",
                "MaxJumpRange": 17.949036,
                "FuelCapacity": {"Main": 16.0, "Reserve": 0.83},
            },
        ],
    )

    snapshot = read_snapshot(tmp_path)

    assert snapshot is not None
    assert snapshot.ship == "python_nx"
    assert snapshot.max_jump_range == pytest.approx(17.949036)
    assert snapshot.fuel is None
    assert snapshot.fuel_capacity == pytest.approx(16.0)


def test_srv_fuel_is_not_mistaken_for_ship_fuel(tmp_path: Path) -> None:
    write_journal(
        tmp_path,
        "2026-11-17T100000.01",
        [
            {
                "event": "LoadGame",
                "Ship": "TestBuggy",
                "FuelLevel": 0.0,
                "FuelCapacity": 0.0,
            },
            {
                "event": "Loadout",
                "Ship": "explorer_nx",
                "MaxJumpRange": 88.043434,
                "FuelCapacity": {"Main": 128.0, "Reserve": 1.14},
            },
        ],
    )

    snapshot = read_snapshot(tmp_path)

    assert snapshot is not None
    assert snapshot.ship == "explorer_nx"
    assert snapshot.fuel is None
    assert snapshot.fuel_capacity == pytest.approx(128.0)


def test_fuel_scoop_and_refuel_all_update_the_main_tank(
    tmp_path: Path,
) -> None:
    path = write_journal(
        tmp_path,
        "2026-11-17T100000.01",
        [
            {
                "event": "LoadGame",
                "Ship": "PythonMkII",
                "FuelLevel": 10.0,
                "FuelCapacity": 16.0,
            },
            {"event": "FuelScoop", "Total": 12.5, "Scooped": 2.5},
        ],
    )
    reader = JournalReader()

    scooped = reader.read(tmp_path)

    assert scooped.snapshot is not None
    assert scooped.snapshot.fuel == pytest.approx(12.5)

    with path.open("ab") as handle:
        handle.write(
            json.dumps({"event": "RefuelAll", "Amount": 3.5}).encode("utf-8")
            + b"\n"
        )
    refuelled = reader.read(tmp_path)

    assert refuelled.snapshot is not None
    assert refuelled.snapshot.fuel == pytest.approx(16.0)


def test_a_half_written_last_line_is_ignored(tmp_path: Path) -> None:
    path = tmp_path / f"{JOURNAL_PREFIX}2026-11-17T100000.01{JOURNAL_SUFFIX}"
    path.write_text(
        '{"event": "Location", "StarSystem": "Sol", '
        '"timestamp": "2026-11-17T10:00:00Z"}\n'
        '{"event": "FSDJump", "StarSys',
        encoding="utf-8",
    )

    snapshot = read_snapshot(tmp_path)

    assert snapshot is not None
    assert snapshot.system == "Sol"


def test_non_events_and_wrong_types_do_not_crash(tmp_path: Path) -> None:
    path = write_journal(
        tmp_path,
        "2026-11-17T100000.01",
        [
            {"event": "Music", "MusicTrack": "Exploration"},
            {"event": 7, "StarSystem": "Nowhere"},
            {"event": "Location", "StarSystem": 42, "FuelLevel": "full"},
            {"event": "Docked", "StarSystem": "Jameson Memorial"},
        ],
    )

    snapshot = read_snapshot(tmp_path)

    assert snapshot is not None
    assert snapshot.system == "Jameson Memorial"
    assert snapshot.fuel is None


def test_only_the_newest_journal_is_read(tmp_path: Path) -> None:
    old = write_journal(
        tmp_path,
        "2026-11-16T100000.01",
        [{"event": "Location", "StarSystem": "Old System"}],
    )
    new = write_journal(
        tmp_path,
        "2026-11-17T100000.01",
        [{"event": "Location", "StarSystem": "New System"}],
    )
    os.utime(old, (1_000_000, 1_000_000))
    os.utime(new, (2_000_000, 2_000_000))

    assert latest_journal_file(tmp_path) == new
    snapshot = read_snapshot(tmp_path)
    assert snapshot is not None and snapshot.system == "New System"


def test_other_files_in_the_directory_are_ignored(tmp_path: Path) -> None:
    write_journal(tmp_path, "2026-11-17T100000.01", [])
    (tmp_path / "Status.json").write_text("{}", encoding="utf-8")
    (tmp_path / "Journal.txt").write_text("{}", encoding="utf-8")

    latest = latest_journal_file(tmp_path)

    assert latest is not None
    assert latest.name.startswith(JOURNAL_PREFIX)
    assert latest.name.endswith(JOURNAL_SUFFIX)


def test_a_missing_directory_or_empty_directory_returns_none(
    tmp_path: Path,
) -> None:
    assert latest_journal_file(None) is None
    assert latest_journal_file(tmp_path / "absent") is None
    assert latest_journal_file(tmp_path) is None
    assert read_snapshot(tmp_path) is None


def test_a_journal_without_a_loadout_still_gives_location_and_ship() -> None:
    from io import StringIO

    snapshot = parse_journal(
        StringIO(
            '{"event": "LoadGame", "Ship": "AspExplorer", "Fuel": 5.0}\n'
            '{"event": "Location", "StarSystem": "Hyades Sector"}\n'
        )
    )

    assert snapshot.ship == "AspExplorer"
    assert snapshot.system == "Hyades Sector"
    assert snapshot.fuel == 5.0
    assert snapshot.max_jump_range is None
    assert snapshot.ship_name == ""


def test_only_completed_samples_become_finds_and_duplicates_collapse(
    tmp_path: Path,
) -> None:
    write_journal(
        tmp_path,
        "2026-11-17T100000.01",
        [
            {
                "event": "FSDJump",
                "StarSystem": "Synuefe XX-X",
                "SystemAddress": 123456,
            },
            {
                "event": "SAAScanComplete",
                "StarSystem": "Synuefe XX-X",
                "SystemAddress": 123456,
                "BodyName": "Synuefe XX-X 4 a",
                "BodyID": 12,
                "ProbesUsed": 6,
                "EfficiencyTarget": 4,
            },
            # Partial work is not a find.
            {
                "event": "ScanOrganic",
                "ScanType": "Log",
                "Body": 12,
                "SystemAddress": 123456,
                "Genus": "$Codex_Ent_Stratum_Genus_Name;",
                "Species": STRATUM_TECTONICAS_SPECIES,
            },
            {
                "event": "ScanOrganic",
                "ScanType": "Sample",
                "Body": 12,
                "SystemAddress": 123456,
                "Genus": "$Codex_Ent_Stratum_Genus_Name;",
                "Species": STRATUM_TECTONICAS_SPECIES,
            },
            {
                "event": "ScanOrganic",
                "ScanType": "Analyse",
                "Body": 12,
                "SystemAddress": 123456,
                "Genus": "$Codex_Ent_Stratum_Genus_Name;",
                "Species": STRATUM_TECTONICAS_SPECIES,
                "timestamp": "2026-11-17T10:10:00Z",
            },
            # Repeating the same completed sample must not count twice.
            {
                "event": "ScanOrganic",
                "ScanType": "Analyse",
                "Body": 12,
                "SystemAddress": 123456,
                "Genus": "$Codex_Ent_Stratum_Genus_Name;",
                "Species": STRATUM_TECTONICAS_SPECIES,
            },
        ],
    )

    snapshot = read_snapshot(tmp_path)

    assert snapshot is not None
    assert snapshot.system == "Synuefe XX-X"
    assert len(snapshot.organic) == 1
    assert len(snapshot.organic_targets) == 1
    assert snapshot.analysed_keys == {(123456, "synuefe xx-x 4 a")}
    find = snapshot.organic_targets[0]
    assert find.body_name == "Synuefe XX-X 4 a"
    assert find.display_name == "Stratum Tectonicas"
    assert find.timestamp == "2026-11-17T10:10:00Z"
    assert snapshot.dss_bodies[0].body_name == "Synuefe XX-X 4 a"


def test_stratum_02_is_paleas_not_tectonicas() -> None:
    assert is_target_species(STRATUM_TECTONICAS_SPECIES)
    assert is_target_species("", "Stratum Tectonicas")
    assert not is_target_species("$Codex_Ent_Stratum_02_Name;", "Stratum Paleas")
    assert is_stratum_genus("$Codex_Ent_Stratum_Genus_Name;")
    assert not is_stratum_genus("$Codex_Ent_Bacterium_Genus_Name;")
    # The code is authoritative: a misleading localized string must not turn
    # another genus or species into a target.
    assert not is_stratum_genus(
        "$Codex_Ent_Bacterium_Genus_Name;", "Stratum"
    )
    assert not is_target_species(
        "$Codex_Ent_Stratum_02_Name;", "Stratum Tectonicas"
    )


def test_a_localized_name_alone_still_recognizes_the_target() -> None:
    from io import StringIO

    snapshot = parse_journal(
        StringIO(
            '{"event": "ScanOrganic", "ScanType": "Analyse", "Body": 5, '
            '"Genus": "$Codex_Ent_Stratum_Genus_Name;", '
            '"Species": "$Codex_Ent_Stratum_07_Name;", '
            '"Species_Localised": "Стратум Тектоникас"}\n'
        )
    )

    assert len(snapshot.organic_targets) == 1
    assert snapshot.organic_targets[0].display_name == "Стратум Тектоникас"


def test_snapshot_reports_which_journal_file_was_read(tmp_path: Path) -> None:
    path = write_journal(
        tmp_path,
        "2026-11-17T100000.01",
        [{"event": "Location", "StarSystem": "Sol"}],
    )

    snapshot = read_snapshot(tmp_path)

    assert snapshot is not None
    assert snapshot.journal_file == str(path)
    assert snapshot.journal_size == path.stat().st_size
    assert snapshot.journal_mtime == path.stat().st_mtime
    assert snapshot.system_id64 == 0


def test_a_scan_with_was_footfalled_marks_the_body_taken() -> None:
    # ``WasFootfalled`` is the only first-step evidence in existence: no
    # catalogue publishes it, so the journal is the tour's whole supply of
    # "somebody already landed here" facts.
    from io import StringIO

    snapshot = parse_journal(
        StringIO(
            "\n".join(
                [
                    '{"event": "Scan", "SystemAddress": 10477373803, '
                    '"BodyID": 5, "BodyName": "Brestla 5", "WasFootfalled": true}',
                    '{"event": "Scan", "SystemAddress": 10477373803, '
                    '"BodyID": 6, "BodyName": "Brestla 6", "WasFootfalled": false}',
                    '{"event": "Scan", "SystemAddress": 10477373803, '
                    '"BodyID": 7, "BodyName": "Brestla 7"}',
                ]
            )
        )
    )

    # Only the body the game flagged is taken; a scan without the flag and a
    # scan with ``false`` are unknown, not visited.
    assert snapshot.footfalled_keys == {(10477373803, "brestla 5")}


# --------------------------------------------------------------------------- #
# Incremental reading
# --------------------------------------------------------------------------- #


def append_raw(path: Path, text: str) -> int:
    """Append exact UTF-8 bytes (no Windows newline translation)."""
    encoded = text.encode("utf-8")
    with path.open("ab") as handle:
        handle.write(encoded)
    return len(encoded)


def organic_analyse(
    body: int = 12, system_id: int = 123456
) -> dict[str, object]:
    return {
        "event": "ScanOrganic",
        "ScanType": "Analyse",
        "Body": body,
        "SystemAddress": system_id,
        "Genus": "$Codex_Ent_Stratum_Genus_Name;",
        "Species": STRATUM_TECTONICAS_SPECIES,
        "timestamp": "2026-11-17T10:10:00Z",
    }


def test_the_reader_parses_only_the_appended_bytes(tmp_path: Path) -> None:
    path = write_journal(
        tmp_path,
        "2026-11-17T100000.01",
        [{"event": "Location", "StarSystem": "Sol", "SystemAddress": 1}],
    )
    reader = JournalReader()

    first = reader.read(tmp_path)

    assert first.snapshot is not None
    assert first.snapshot.system == "Sol"
    assert first.reloaded is True
    assert first.bytes_read == path.stat().st_size
    assert reader.offset == path.stat().st_size

    appended = json.dumps(
        {
            "event": "FSDJump",
            "StarSystem": "Alioth",
            "SystemAddress": 42,
        }
    ) + "\n"
    written = append_raw(path, appended)

    second = reader.read(tmp_path)

    assert second.snapshot is not None
    assert second.snapshot.system == "Alioth"
    assert second.snapshot.system_id64 == 42
    # Only the delta crossed the boundary: the old Location was not re-parsed.
    assert second.bytes_read == written
    assert second.changed is True
    assert second.reloaded is False
    assert reader.offset == path.stat().st_size


def test_probe_reports_pending_bytes_before_parsing(tmp_path: Path) -> None:
    path = write_journal(
        tmp_path,
        "2026-11-17T100000.01",
        [{"event": "Location", "StarSystem": "Sol"}],
    )
    reader = JournalReader()

    before = reader.probe(tmp_path)
    assert before.reload is True
    assert before.pending_bytes == 0

    reader.read(tmp_path)
    idle = reader.probe(tmp_path)
    assert idle.reload is False
    assert idle.pending_bytes == 0

    written = append_raw(
        path, json.dumps({"event": "FSDJump", "StarSystem": "Alioth"}) + "\n"
    )
    pending = reader.probe(tmp_path)
    assert pending.reload is False
    assert pending.pending_bytes == written


def test_a_partial_last_line_is_held_until_its_newline_arrives(
    tmp_path: Path,
) -> None:
    path = tmp_path / f"{JOURNAL_PREFIX}2026-11-17T100000.01{JOURNAL_SUFFIX}"
    first_line = (
        json.dumps(
            {"event": "Location", "StarSystem": "Sol", "SystemAddress": 1}
        )
        + "\n"
    )
    second_line = json.dumps(
        {"event": "FSDJump", "StarSystem": "Alioth", "SystemAddress": 42}
    )
    split = 20
    path.write_text(first_line + second_line[:split], encoding="utf-8")
    reader = JournalReader()

    first = reader.read(tmp_path)

    assert first.snapshot is not None
    assert first.snapshot.system == "Sol"
    # The unfinished line is counted in the offset but not applied.
    assert reader.offset == path.stat().st_size

    written = append_raw(path, second_line[split:] + "\n")
    second = reader.read(tmp_path)

    assert second.snapshot is not None
    assert second.snapshot.system == "Alioth"
    assert second.snapshot.system_id64 == 42
    assert second.bytes_read == written


def test_a_partial_organic_line_is_parsed_exactly_once(tmp_path: Path) -> None:
    event = json.dumps(organic_analyse())
    path = tmp_path / f"{JOURNAL_PREFIX}2026-11-17T100000.01{JOURNAL_SUFFIX}"
    path.write_text(event[:30], encoding="utf-8")
    reader = JournalReader()

    assert reader.read(tmp_path).snapshot is not None
    assert reader.snapshot is not None
    assert reader.snapshot.organic_targets == ()

    append_raw(path, event[30:] + "\n")
    result = reader.read(tmp_path)

    assert result.snapshot is not None
    assert len(result.snapshot.organic_targets) == 1

    # A second poll with nothing new must not add the same find again.
    again = reader.read(tmp_path)
    assert again.changed is False
    assert again.snapshot is not None
    assert len(again.snapshot.organic_targets) == 1


def test_rotation_reloads_the_new_file_without_duplicating(
    tmp_path: Path,
) -> None:
    old = write_journal(
        tmp_path,
        "2026-11-16T100000.01",
        [organic_analyse()],
    )
    new = write_journal(
        tmp_path,
        "2026-11-17T100000.01",
        [{"event": "Location", "StarSystem": "Alioth"}],
    )
    os.utime(old, (2_000_000, 2_000_000))
    os.utime(new, (1_000_000, 1_000_000))
    reader = JournalReader()

    first = reader.read(tmp_path)
    assert first.snapshot is not None
    assert len(first.snapshot.organic_targets) == 1

    # The game starts a fresh journal: it becomes the newest file.
    os.utime(new, (3_000_000, 3_000_000))
    second = reader.read(tmp_path)

    assert second.reloaded is True
    assert second.snapshot is not None
    assert second.snapshot.journal_file == str(new)
    assert second.snapshot.system == "Alioth"
    # The new journal is a different history: old finds must not leak into it.
    assert second.snapshot.organic_targets == ()
    assert second.bytes_read == new.stat().st_size


def test_a_truncated_journal_is_read_from_the_start(tmp_path: Path) -> None:
    path = write_journal(
        tmp_path,
        "2026-11-17T100000.01",
        [
            {"event": "Location", "StarSystem": "Sol"},
            {"event": "FSDJump", "StarSystem": "Alioth"},
        ],
    )
    reader = JournalReader()
    first = reader.read(tmp_path)
    assert first.snapshot is not None
    assert first.snapshot.system == "Alioth"

    shorter = json.dumps(
        {"event": "Location", "StarSystem": "Brestla"}
    ) + "\n"
    path.write_text(shorter, encoding="utf-8")

    second = reader.read(tmp_path)

    assert second.reloaded is True
    assert second.snapshot is not None
    assert second.snapshot.system == "Brestla"
    assert reader.offset == path.stat().st_size


def test_a_replacement_under_the_same_name_is_detected_by_identity(
    tmp_path: Path,
) -> None:
    path = write_journal(
        tmp_path,
        "2026-11-17T100000.01",
        [{"event": "Location", "StarSystem": "Sol"}],
    )
    replacement = tmp_path / f"{path.name}.new"
    replacement.write_text(
        "\n".join(
            json.dumps(event)
            for event in (
                {"event": "Location", "StarSystem": "Alioth"},
                {"event": "FSDJump", "StarSystem": "Alioth"},
            )
        )
        + "\n",
        encoding="utf-8",
    )
    # The replacement must be at least as long as the old file, so only the
    # inode change (not truncation) can trigger a reload.
    assert replacement.stat().st_size >= path.stat().st_size
    if replacement.stat().st_ino in (0, path.stat().st_ino):
        pytest.skip("filesystem does not expose distinct inodes")
    reader = JournalReader()
    first = reader.read(tmp_path)
    assert first.snapshot is not None
    assert first.snapshot.system == "Sol"

    os.replace(replacement, path)

    second = reader.read(tmp_path)
    assert second.reloaded is True
    assert second.snapshot is not None
    assert second.snapshot.system == "Alioth"


def test_a_forced_re_read_keeps_one_copy_of_each_find(
    tmp_path: Path,
) -> None:
    write_journal(
        tmp_path,
        "2026-11-17T100000.01",
        [
            {
                "event": "SAAScanComplete",
                "SystemAddress": 123456,
                "BodyName": "Synuefe XX-X 4 a",
                "BodyID": 12,
            },
            organic_analyse(),
        ],
    )
    reader = JournalReader()

    first = reader.read(tmp_path)
    assert first.snapshot is not None
    assert len(first.snapshot.organic) == 1

    forced = reader.read(tmp_path, force=True)

    assert forced.reloaded is True
    assert forced.snapshot is not None
    assert len(forced.snapshot.organic) == 1
    assert forced.snapshot.analysed_keys == {(123456, "synuefe xx-x 4 a")}


def test_a_missing_journal_clears_the_reader(tmp_path: Path) -> None:
    path = write_journal(
        tmp_path,
        "2026-11-17T100000.01",
        [{"event": "Location", "StarSystem": "Sol"}],
    )
    reader = JournalReader()
    assert reader.read(tmp_path).snapshot is not None

    path.unlink()
    result = reader.read(tmp_path)

    assert result.snapshot is None
    assert result.changed is True
    assert reader.snapshot is None


# --------------------------------------------------------------------------- #
# Folder probe for the settings card
# --------------------------------------------------------------------------- #


def test_probe_names_the_journal_it_would_read(tmp_path: Path) -> None:
    path = write_journal(
        tmp_path,
        "2026-11-17T100000.01",
        [{"event": "Location", "StarSystem": "Sol"}],
    )

    probe = probe_directory(tmp_path)

    assert probe.usable
    assert probe.error == ""
    assert probe.journal == str(path)
    assert probe.updated == path.stat().st_mtime


def test_probe_tells_an_empty_folder_from_a_missing_one(
    tmp_path: Path,
) -> None:
    assert probe_directory(tmp_path).error == "нет файлов Journal.*.log"
    assert probe_directory(tmp_path / "nope").error == "папка не найдена"
    assert probe_directory("").error == "путь не указан"
    assert probe_directory(None).error == "путь не указан"


def test_probe_ignores_other_files_in_the_folder(tmp_path: Path) -> None:
    (tmp_path / "Status.json").write_text("{}", encoding="utf-8")
    (tmp_path / "Journal.notes.txt").write_text("", encoding="utf-8")

    assert probe_directory(tmp_path).error == "нет файлов Journal.*.log"


def test_candidates_follow_the_profile_and_onedrive(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    home = tmp_path / "home"
    cloud = tmp_path / "cloud"
    monkeypatch.setenv("USERPROFILE", str(home))
    monkeypatch.setenv("OneDrive", str(cloud))
    monkeypatch.delenv("OneDriveConsumer", raising=False)
    monkeypatch.delenv("OneDriveCommercial", raising=False)

    candidates = journal_candidates()

    leaf = Path("Saved Games") / "Frontier Developments" / "Elite Dangerous"
    assert candidates[0] == home / leaf
    assert candidates[1] == cloud / leaf
    # Steam Proton keeps the same folder inside the game's prefix; it is a
    # fallback, not a duplicate of the profile paths.
    assert len(candidates) == len({str(item).casefold() for item in candidates})
    assert any("compatdata" in str(item) for item in candidates)

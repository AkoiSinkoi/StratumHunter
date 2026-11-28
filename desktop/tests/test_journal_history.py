"""The tour must remember finished targets from every journal, not just the last.

The live readings -- ship, fuel, current system -- have to come from the newest
file, or the snapshot describes a session that ended hours ago.  Finished work
is the opposite case: a body sampled yesterday is still finished.  On
2026-11-28 the newest file alone knew 2 confirmed targets while the 39 files
together knew 42, and the tour re-offered bodies that were already sampled.
"""

from __future__ import annotations

import json
from pathlib import Path

from stratum_desktop.journal import (
    JournalHistory,
    journal_files,
    latest_journal_file,
    read_journal_history,
    read_snapshot,
)

SYSTEM_ID = 9442351065993
SYSTEM_NAME = "Drojeae NV-C b46-4"


def _write(path: Path, events: list[dict]) -> None:
    with path.open("w", encoding="utf-8") as handle:
        for event in events:
            handle.write(json.dumps(event, ensure_ascii=False) + "\n")


def _scan(body_id: int, name: str, *, footfalled: bool) -> dict:
    return {
        "timestamp": "2026-11-28T16:00:00Z",
        "event": "Scan",
        "StarSystem": SYSTEM_NAME,
        "SystemAddress": SYSTEM_ID,
        "BodyID": body_id,
        "BodyName": f"{SYSTEM_NAME} {name}",
        "PlanetClass": "High metal content body",
        "WasFootfalled": footfalled,
        "Atmosphere": "thin ammonia atmosphere",
        "SurfaceTemperature": 173.9,
        "SurfaceGravity": 2.94,
        "SurfacePressure": 416.0,
    }


def _analyse(body_id: int, name: str) -> list[dict]:
    scan = _scan(body_id, name, footfalled=False)
    dss = {
        "timestamp": "2026-11-28T16:01:00Z",
        "event": "SAAScanComplete",
        "StarSystem": SYSTEM_NAME,
        "SystemAddress": SYSTEM_ID,
        "BodyID": body_id,
        "BodyName": f"{SYSTEM_NAME} {name}",
    }
    organic = {
        "timestamp": "2026-11-28T16:02:00Z",
        "event": "ScanOrganic",
        "ScanType": "Analyse",
        "StarSystem": SYSTEM_NAME,
        "SystemAddress": SYSTEM_ID,
        "Body": body_id,
        "Genus": "$Codex_Ent_Stratum_Genus_Name;",
        "Species": "$Codex_Ent_Stratum_07_Name;",
    }
    return [scan, dss, organic]


def test_journal_files_are_listed_oldest_first(tmp_path: Path) -> None:
    for stamp in ("T100000", "T030000", "T200000"):
        _write(tmp_path / f"Journal.2026-11-28{stamp}.01.log", [])

    names = [path.name for path in journal_files(tmp_path)]

    assert names == [
        "Journal.2026-11-28T030000.01.log",
        "Journal.2026-11-28T100000.01.log",
        "Journal.2026-11-28T200000.01.log",
    ]


def test_a_missing_folder_yields_no_files(tmp_path: Path) -> None:
    assert journal_files(tmp_path / "nope") == []
    assert read_journal_history(tmp_path / "nope") == JournalHistory()


def test_history_collects_analysed_bodies_from_every_file(tmp_path: Path) -> None:
    _write(
        tmp_path / "Journal.2026-11-28T100000.01.log",
        _analyse(5, "A 3"),
    )
    _write(
        tmp_path / "Journal.2026-11-28T110000.01.log",
        _analyse(9, "A 4"),
    )

    history = read_journal_history(tmp_path)

    assert history.files == 2
    assert (SYSTEM_ID, "drojeae nv-c b46-4 a 3") in history.analysed
    assert (SYSTEM_ID, "drojeae nv-c b46-4 a 4") in history.analysed


def test_history_keeps_footfall_from_an_older_file(tmp_path: Path) -> None:
    _write(
        tmp_path / "Journal.2026-11-28T100000.01.log",
        [_scan(3, "B 1", footfalled=True), _scan(4, "B 2", footfalled=False)],
    )
    _write(tmp_path / "Journal.2026-11-28T110000.01.log", [])

    history = read_journal_history(tmp_path)

    assert (SYSTEM_ID, "drojeae nv-c b46-4 b 1") in history.footfalled
    assert (SYSTEM_ID, "drojeae nv-c b46-4 b 2") not in history.footfalled


def test_the_newest_file_alone_knows_much_less(tmp_path: Path) -> None:
    # The exact shape of the live problem: work done in an earlier file was
    # invisible to a reader that only opens the latest one.
    _write(
        tmp_path / "Journal.2026-11-28T100000.01.log",
        _analyse(5, "A 3") + _analyse(6, "A 4"),
    )
    _write(
        tmp_path / "Journal.2026-11-28T110000.01.log",
        _analyse(7, "A 5"),
    )

    live = read_snapshot(tmp_path)
    history = read_journal_history(tmp_path)

    assert live is not None
    assert len(live.analysed_keys) == 1
    assert len(history.analysed) == 3


def test_latest_file_is_still_the_newest_one(tmp_path: Path) -> None:
    _write(tmp_path / "Journal.2026-11-28T100000.01.log", [])
    _write(tmp_path / "Journal.2026-11-28T110000.01.log", [])

    newest = latest_journal_file(tmp_path)

    assert newest is not None
    assert newest.name == "Journal.2026-11-28T110000.01.log"


def test_the_limit_keeps_the_newest_files(tmp_path: Path) -> None:
    for index, stamp in enumerate(("T100000", "T110000", "T120000"), start=1):
        _write(
            tmp_path / f"Journal.2026-11-28{stamp}.01.log",
            _analyse(index, f"A {index}"),
        )

    limited = read_journal_history(tmp_path, limit=2)

    assert limited.files == 2
    # The oldest file is dropped, so its body is not among the keys.
    assert (SYSTEM_ID, "drojeae nv-c b46-4 a 1") not in limited.analysed
    assert (SYSTEM_ID, "drojeae nv-c b46-4 a 2") in limited.analysed
    assert (SYSTEM_ID, "drojeae nv-c b46-4 a 3") in limited.analysed


def test_a_damaged_line_does_not_stop_the_history(tmp_path: Path) -> None:
    path = tmp_path / "Journal.2026-11-28T100000.01.log"
    with path.open("w", encoding="utf-8") as handle:
        handle.write("{not json at all\n")
        for event in _analyse(5, "A 3"):
            handle.write(json.dumps(event) + "\n")

    history = read_journal_history(tmp_path)

    assert (SYSTEM_ID, "drojeae nv-c b46-4 a 3") in history.analysed

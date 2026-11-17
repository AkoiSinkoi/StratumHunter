from __future__ import annotations

import gzip
import json
import sqlite3
import threading
from pathlib import Path

import pytest

from stratum_desktop.galaxy import GalaxyError, SqliteGalaxy
from stratum_desktop.importer import DumpError, ImportCancelled, import_dump


def _system(
    id64: int,
    name: str,
    x: float,
    *,
    bodies: list[dict[str, object]] | None = None,
) -> dict[str, object]:
    return {
        "id64": id64,
        "name": name,
        "coords": {"x": x, "y": 0.0, "z": 0.0},
        "bodies": bodies or [],
    }


def _custom_world(body_id: int, name: str, **overrides: object) -> dict[str, object]:
    payload: dict[str, object] = {
        "id64": body_id,
        "name": name,
        "subtype": "High metal content world",
        "atmosphere": "Thin Carbon dioxide",
        "gravity": 0.21,
        "temperature": 181.5,
        "pressure": 0.031,
        "is_landable": True,
        "distance_to_arrival": 812.0,
        "radius": 2043.0,
        "earth_masses": 0.021,
        "volcanism_type": "No volcanism",
        "tidally_locked": True,
        "terraformable": False,
        "semi_major_axis": 0.19,
    }
    payload.update(overrides)
    return payload


def write_dump(path: Path, systems: list[dict[str, object]]) -> Path:
    with path.open("w", encoding="utf-8") as handle:
        for record in systems:
            handle.write(json.dumps(record, ensure_ascii=False) + "\n")
    return path


@pytest.fixture()
def database(tmp_path: Path) -> Path:
    source = write_dump(
        tmp_path / "galaxy.jsonl",
        [
            _system(
                1,
                "Alpha",
                0.0,
                bodies=[
                    _custom_world(11, "Alpha A 1"),
                    _custom_world(12, "Alpha A 2", subtype="Gas giant"),
                    _custom_world(13, "Alpha A 3", is_landable=False),
                    _custom_world(14, "Alpha A 4", temperature=None),
                ],
            ),
            _system(2, "Beta", 10.0, bodies=[_custom_world(21, "Beta A 1")]),
            _system(3, "Gamma", 100.0, bodies=[_custom_world(31, "Gamma A 1")]),
        ],
    )
    target = tmp_path / "galaxy.db"
    import_dump(source, target, batch_size=2)
    return target


def test_import_reports_what_it_stored(database: Path, tmp_path: Path) -> None:
    stats = import_dump(tmp_path / "galaxy.jsonl", tmp_path / "again.db")
    assert stats.systems == 3
    # Gas giant and the explicitly non-landable world are dropped; a world with
    # unknown numbers is kept, because only the predicate knows what to do with
    # missing values.
    assert stats.bodies == 4
    assert "4" in stats.summary()


def test_import_keeps_only_landable_custom_worlds(database: Path) -> None:
    galaxy = SqliteGalaxy(database)
    try:
        bodies = galaxy.bodies(1)
    finally:
        galaxy.close()
    assert [body.name for body in bodies] == ["Alpha A 1", "Alpha A 4"]
    assert bodies[0].gravity == pytest.approx(0.21)
    assert bodies[0].temperature == pytest.approx(181.5)
    assert bodies[0].tidally_locked is True
    assert bodies[1].temperature is None


def test_import_replaces_an_existing_database(database: Path, tmp_path: Path) -> None:
    before = database.stat().st_mtime_ns
    import_dump(tmp_path / "galaxy.jsonl", database)
    assert database.stat().st_mtime_ns != before


def test_a_cancelled_import_leaves_the_old_database_intact(
    database: Path, tmp_path: Path
) -> None:
    cancel = threading.Event()

    def stop_after_the_first_batch(_read: int, _message: str) -> None:
        cancel.set()

    with pytest.raises(ImportCancelled):
        import_dump(
            tmp_path / "galaxy.jsonl",
            database,
            batch_size=1,
            progress=stop_after_the_first_batch,
            cancel=cancel,
        )

    assert not database.with_name(database.name + ".part").exists()
    galaxy = SqliteGalaxy(database)
    try:
        assert galaxy.find_system("Alpha") is not None
        assert galaxy.find_system("Beta") is not None
    finally:
        galaxy.close()


def test_a_cancelled_import_does_not_create_a_new_database(
    tmp_path: Path,
) -> None:
    source = write_dump(
        tmp_path / "cancel.jsonl",
        [_system(1, "Alpha", 0.0), _system(2, "Beta", 1.0)],
    )
    target = tmp_path / "new.db"
    cancel = threading.Event()

    with pytest.raises(ImportCancelled):
        import_dump(
            source,
            target,
            batch_size=1,
            progress=lambda _read, _message: cancel.set(),
            cancel=cancel,
        )

    assert not target.exists()
    assert not target.with_name(target.name + ".part").exists()


def test_import_reads_gzip(tmp_path: Path) -> None:
    payload = json.dumps(
        _system(7, "Zipped", 5.0, bodies=[_custom_world(71, "Zipped A 1")])
    )
    source = tmp_path / "galaxy.json.gz"
    with gzip.open(source, "wt", encoding="utf-8") as handle:
        handle.write(payload + "\n")
    target = tmp_path / "zip.db"
    stats = import_dump(source, target)
    assert stats.systems == 1
    assert stats.bodies == 1


def test_import_reads_a_json_array(tmp_path: Path) -> None:
    source = tmp_path / "array.json"
    source.write_text(
        json.dumps([_system(9, "Array", 1.0)]), encoding="utf-8"
    )
    stats = import_dump(source, tmp_path / "array.db")
    assert stats.systems == 1


def test_import_rejects_missing_source(tmp_path: Path) -> None:
    with pytest.raises(DumpError, match="не найден"):
        import_dump(tmp_path / "nope.json", tmp_path / "out.db")


def test_import_rejects_same_source_and_target(tmp_path: Path) -> None:
    source = write_dump(tmp_path / "same.jsonl", [])
    with pytest.raises(DumpError, match="совпадать"):
        import_dump(source, source)


def test_find_system_is_case_insensitive(database: Path) -> None:
    galaxy = SqliteGalaxy(database)
    try:
        found = galaxy.find_system("alpha")
    finally:
        galaxy.close()
    assert found is not None
    assert found.name == "Alpha"
    assert found.position == (0.0, 0.0, 0.0)
    assert found.distance_from_sol == pytest.approx(0.0)


def test_find_system_accepts_a_prefix(database: Path) -> None:
    galaxy = SqliteGalaxy(database)
    try:
        assert galaxy.find_system("Bet").name == "Beta"  # type: ignore[union-attr]
        assert galaxy.find_system("") is None
        assert galaxy.find_system("Nowhere") is None
    finally:
        galaxy.close()


def test_systems_within_respects_the_radius(database: Path) -> None:
    galaxy = SqliteGalaxy(database)
    try:
        near = galaxy.systems_within((0.0, 0.0, 0.0), 12.0)
        far = galaxy.systems_within((0.0, 0.0, 0.0), 200.0)
    finally:
        galaxy.close()
    assert [item.name for item in near] == ["Alpha", "Beta"]
    assert [item.name for item in far] == ["Alpha", "Beta", "Gamma"]


def test_describe_names_the_file(database: Path) -> None:
    galaxy = SqliteGalaxy(database)
    try:
        assert database.name in galaxy.describe()
    finally:
        galaxy.close()


def test_missing_file_is_reported(tmp_path: Path) -> None:
    with pytest.raises(GalaxyError, match="не найден"):
        SqliteGalaxy(tmp_path / "missing.db")


def test_database_without_tables_is_rejected(tmp_path: Path) -> None:
    empty = tmp_path / "empty.db"
    connection = sqlite3.connect(empty)
    connection.execute("CREATE TABLE unrelated (id INTEGER)")
    connection.commit()
    connection.close()

    with pytest.raises(GalaxyError, match="systems"):
        SqliteGalaxy(empty)

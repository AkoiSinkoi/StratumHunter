"""``SAASignalsFound`` names the genera a detailed surface scan found.

Before this the journal reader knew a DSS had finished but not what it found,
so the app could not tell "scan done, Stratum here" from "scan done, nothing".
This is the only journal event carrying the genus list, and the DSS confirmation
line depends on reading it.
"""

from __future__ import annotations

import json
from pathlib import Path

from stratum_desktop.journal import JournalReader, _genus_names, is_stratum_genus

STRATUM_CODE = "$Codex_Ent_Stratum_Genus_Name;"
BACTERIA_CODE = "$Codex_Ent_Bacterial_Genus_Name;"


# --------------------------------------------------------------------------- #
# The parser
# --------------------------------------------------------------------------- #


def test_the_genus_code_is_kept_not_the_screen_text() -> None:
    # ``is_stratum_genus`` matches the code; a localised name on a Russian
    # client would otherwise read as "no Stratum" while Stratum is right there.
    records = [{"Name": STRATUM_CODE, "Name_Localised": "Stratum"}]

    assert _genus_names(records) == (STRATUM_CODE,)


def test_a_plain_list_of_strings_is_accepted() -> None:
    assert _genus_names([STRATUM_CODE, BACTERIA_CODE]) == (
        STRATUM_CODE,
        BACTERIA_CODE,
    )


def test_duplicates_are_dropped() -> None:
    assert _genus_names([STRATUM_CODE, STRATUM_CODE]) == (STRATUM_CODE,)


def test_an_empty_list_is_an_empty_tuple() -> None:
    # A scan that found nothing is a real answer, not a missing field.
    assert _genus_names([]) == ()


def test_a_broken_shape_is_empty_not_an_error() -> None:
    for value in (None, "oops", 5, [None], [{}]):
        assert _genus_names(value) == ()


def test_the_code_is_recognised_as_stratum() -> None:
    assert is_stratum_genus(STRATUM_CODE) is True
    assert is_stratum_genus(BACTERIA_CODE) is False


# --------------------------------------------------------------------------- #
# Through a real journal read
# --------------------------------------------------------------------------- #


def _write_journal(folder: Path, records: list[dict]) -> None:
    path = folder / "Journal.2026-11-30T120000.01.log"
    path.write_text(
        "\n".join(json.dumps(record, ensure_ascii=False) for record in records)
        + "\n",
        encoding="utf-8",
    )


def test_a_dss_with_biology_reaches_the_snapshot(tmp_path: Path) -> None:
    _write_journal(
        tmp_path,
        [
            {
                "timestamp": "2026-11-30T12:00:00Z",
                "event": "Location",
                "StarSystem": "Test System",
                "SystemAddress": 12345,
            },
            {
                "timestamp": "2026-11-30T12:01:00Z",
                "event": "SAAScanComplete",
                "BodyName": "Test System 4 a",
                "BodyID": 4,
                "SystemAddress": 12345,
            },
            {
                "timestamp": "2026-11-30T12:01:05Z",
                "event": "SAASignalsFound",
                "BodyName": "Test System 4 a",
                "BodyID": 4,
                "SystemAddress": 12345,
                "Genuses": [
                    {"Name": STRATUM_CODE, "Name_Localised": "Stratum"},
                    {"Name": BACTERIA_CODE, "Name_Localised": "Bacterium"},
                ],
            },
        ],
    )

    snapshot = JournalReader().read(tmp_path).snapshot

    assert snapshot is not None
    genuses = snapshot.dss_genuses["12345|test system 4 a"]
    assert STRATUM_CODE in genuses
    assert any(is_stratum_genus(genus) for genus in genuses)


def test_a_dss_without_biology_records_an_empty_answer(tmp_path: Path) -> None:
    _write_journal(
        tmp_path,
        [
            {
                "timestamp": "2026-11-30T12:00:00Z",
                "event": "Location",
                "StarStar": "Test System",
                "StarSystem": "Test System",
                "SystemAddress": 12345,
            },
            {
                "timestamp": "2026-11-30T12:02:05Z",
                "event": "SAASignalsFound",
                "BodyName": "Test System 7 b",
                "BodyID": 7,
                "SystemAddress": 12345,
                "Genuses": [],
            },
        ],
    )

    snapshot = JournalReader().read(tmp_path).snapshot

    assert snapshot is not None
    # Present and empty: the scan happened and found nothing, which is not the
    # same as "we never scanned it".
    assert snapshot.dss_genuses["12345|test system 7 b"] == ()

from __future__ import annotations

import json
from pathlib import Path

import pytest

from stratum_desktop import feedback
from stratum_desktop.feedback import (
    FEEDBACK_SCHEMA_VERSION,
    BodyObservation,
    FeedbackError,
    FeedbackHistory,
    FeedbackStore,
    OrganicEvidence,
    PlanCandidate,
    PlanSnapshot,
    VisitObservation,
    parse_feedback,
    read_feedback,
)
from stratum_desktop.journal import STRATUM_GENUS, STRATUM_TECTONICAS_SPECIES
from stratum_desktop.model import FEATURE_NAMES, FEATURES_VERSION

SYSTEM = 123456
OTHER = 654321
ARRIVED = "2026-11-18T12:03:00Z"
DEPARTED = "2026-11-18T12:41:00Z"


def _line(**fields: object) -> str:
    return json.dumps(fields, ensure_ascii=False)


def _arrival(
    event: str = "Location",
    *,
    system_id: int = SYSTEM,
    system: str = "Pueloe FF-H b10-31",
    timestamp: str = ARRIVED,
) -> str:
    return _line(
        event=event,
        timestamp=timestamp,
        SystemAddress=system_id,
        StarSystem=system,
    )


def _body_event(
    event: str,
    *,
    body_name: str = "A 4",
    body_id: int = 4,
    timestamp: str = "2026-11-18T12:10:00Z",
    **fields: object,
) -> str:
    return _line(
        event=event,
        timestamp=timestamp,
        SystemAddress=SYSTEM,
        BodyName=body_name,
        BodyID=body_id,
        **fields,
    )


def _plan(
    *,
    system_id: int = SYSTEM,
    system_name: str = "Pueloe FF-H b10-31",
    created_at: str = "2026-11-18T12:00:00Z",
    candidates: tuple[PlanCandidate, ...] | None = None,
) -> PlanSnapshot:
    if candidates is None:
        candidates = (
            PlanCandidate("A 4", 0.82, 1, ("hmc", "atmosphere_co2")),
            PlanCandidate("A 5", 0.21, 2, ("hmc",)),
        )
    return PlanSnapshot(
        system_id64=system_id,
        system_name=system_name,
        created_at=created_at,
        model_version="learned-2026-11-18.1",
        candidates=candidates,
    )


def test_arrival_is_closed_by_the_next_jump() -> None:
    visits = parse_feedback(
        [
            _arrival(),
            _body_event("Scan"),
            _line(
                event="FSDJump",
                timestamp=DEPARTED,
                SystemAddress=OTHER,
                StarSystem="Next",
            ),
        ]
    )

    assert len(visits) == 2
    assert visits[0].system_id64 == SYSTEM
    assert visits[0].arrived_at == ARRIVED
    assert visits[0].departed_at == DEPARTED
    assert visits[0].bodies[0].scanned is True
    assert visits[1].system_name == "Next"


def test_load_game_and_shutdown_close_the_open_visit() -> None:
    visits = parse_feedback([_arrival(), _line(event="Shutdown", timestamp=DEPARTED)])

    assert len(visits) == 1
    assert visits[0].departed_at == DEPARTED


def test_same_system_location_then_jump_is_one_visit() -> None:
    visits = parse_feedback(
        [
            _arrival("Location"),
            _arrival("FSDJump", timestamp="2026-11-18T12:04:00Z"),
        ]
    )

    assert len(visits) == 1


def test_scan_and_fss_mark_coverage() -> None:
    visits = parse_feedback(
        [
            _arrival(),
            _body_event("Scan"),
            _body_event(
                "FSSBodySignals",
                Signals=[
                    {"Type": "$SAA_SignalType_Biological;", "Count": 2},
                    {"Type": "$SAA_SignalType_Geological;", "Count": 4},
                ],
            ),
        ]
    )

    body = visits[0].bodies[0]
    assert body.scanned is True
    assert body.fss is True
    assert body.fss_biological == 2
    assert visits[0].coverage["fss"] == 1


def test_dss_and_genuses_are_recorded() -> None:
    visits = parse_feedback(
        [
            _arrival(),
            _body_event("SAAScanComplete"),
            _body_event(
                "SAASignalsFound",
                Genuses=[
                    {
                        "Genus": STRATUM_GENUS,
                        "Genus_Localised": "Stratum",
                    }
                ],
            ),
        ]
    )

    body = visits[0].bodies[0]
    assert body.dss_complete is True
    assert body.genuses_known is True
    assert body.genuses == ("Stratum",)


def test_empty_genuses_is_unknown_not_zero() -> None:
    visits = parse_feedback(
        [_arrival(), _body_event("SAASignalsFound", Genuses=[])]
    )

    body = visits[0].bodies[0]
    assert body.genuses_known is False
    assert body.genuses == ()
    assert body.label == ""


def test_missing_genuses_is_unknown() -> None:
    visits = parse_feedback([_arrival(), _body_event("SAASignalsFound")])

    assert visits[0].bodies[0].genuses_known is False


def test_non_stratum_genus_is_known_evidence() -> None:
    visits = parse_feedback(
        [
            _arrival(),
            _body_event(
                "SAASignalsFound",
                Genuses=[{"Genus": "$Codex_Ent_Bacterial_Genus_Name;"}],
            ),
        ]
    )

    body = visits[0].bodies[0]
    assert body.genuses_known is True
    assert body.genuses == ("$Codex_Ent_Bacterial_Genus_Name;",)


def test_analyse_organic_is_recorded_and_resolves_body_name() -> None:
    visits = parse_feedback(
        [
            _arrival(),
            _body_event("Scan"),
            _line(
                event="ScanOrganic",
                timestamp="2026-11-18T12:20:00Z",
                SystemAddress=SYSTEM,
                Body=4,
                Genus=STRATUM_GENUS,
                Species=STRATUM_TECTONICAS_SPECIES,
                ScanType="Analyse",
            ),
        ]
    )

    body = visits[0].bodies[0]
    assert body.body_name == "A 4"
    assert body.sampled is True
    assert body.analysed is True
    assert len(body.organic) == 1
    assert body.organic[0].is_target is True


def test_sample_is_not_an_analyse() -> None:
    visits = parse_feedback(
        [
            _arrival(),
            _body_event("Scan"),
            _line(
                event="ScanOrganic",
                timestamp="2026-11-18T12:20:00Z",
                SystemAddress=SYSTEM,
                Body=4,
                Genus=STRATUM_GENUS,
                Species=STRATUM_TECTONICAS_SPECIES,
                ScanType="Sample",
            ),
        ]
    )

    body = visits[0].bodies[0]
    assert body.sampled is True
    assert body.analysed is False
    assert body.organic[0].analyse is False


def test_plan_snapshot_links_prediction_and_rank() -> None:
    plan = _plan()
    visits = parse_feedback(
        [_arrival(), _body_event("Scan", body_name="a 4")],
        plan_snapshots=(plan,),
    )

    visit = visits[0]
    body = visit.bodies[0]
    assert visit.plan_id == plan.plan_id
    assert body.predicted == 0.82
    assert body.rank == 1
    assert visit.candidates == 2


def test_only_a_plan_that_existed_before_arrival_is_linked() -> None:
    older = _plan(created_at="2026-11-18T11:00:00Z")
    latest = _plan(created_at="2026-11-18T12:00:00Z")
    future = _plan(created_at="2026-11-18T13:00:00Z")

    visits = parse_feedback(
        [_arrival(), _body_event("Scan")],
        plan_snapshots=(future, latest, older),
    )

    assert visits[0].plan_id == latest.plan_id
    assert visits[0].bodies[0].predicted == 0.82


def test_a_plan_created_after_the_visit_is_not_used() -> None:
    future = _plan(created_at="2026-11-18T13:00:00Z")

    visits = parse_feedback(
        [_arrival(), _body_event("Scan")],
        plan_snapshots=(future,),
    )

    assert visits[0].plan_id == ""
    assert visits[0].bodies[0].predicted is None


def test_plan_only_bodies_do_not_become_rows() -> None:
    visits = parse_feedback(
        [_arrival(), _body_event("Scan")],
        plan_snapshots=(_plan(),),
    )

    assert len(visits[0].bodies) == 1
    assert visits[0].coverage["candidates"] == 2


def test_plan_id_is_content_addressed() -> None:
    first = _plan()
    same = _plan()
    changed = _plan(
        candidates=(
            PlanCandidate("A 4", 0.90, 1, ("hmc", "atmosphere_co2")),
            PlanCandidate("A 5", 0.21, 2, ("hmc",)),
        )
    )

    assert first.plan_id == same.plan_id
    assert first.plan_id != changed.plan_id


def test_touchdown_marks_landed_coverage() -> None:
    visits = parse_feedback(
        [
            _arrival(),
            _body_event("Touchdown"),
            _body_event("Disembark", body_name="A 5", body_id=5),
        ]
    )

    assert visits[0].coverage["landed"] == 2


def test_visit_offset_points_at_the_arrival_line() -> None:
    first = _arrival()
    second = _line(
        event="FSDJump",
        timestamp=DEPARTED,
        SystemAddress=OTHER,
        StarSystem="Next",
    )
    visits = parse_feedback([first, second])

    assert visits[0].journal_offset == 0
    assert visits[1].journal_offset == len(first.encode("utf-8")) + 1


def test_visit_round_trips_through_json() -> None:
    visits = parse_feedback(
        [
            _arrival(),
            _body_event("Scan"),
            _body_event(
                "SAASignalsFound",
                Genuses=[{"Genus": STRATUM_GENUS, "Genus_Localised": "Stratum"}],
            ),
            _line(
                event="ScanOrganic",
                timestamp="2026-11-18T12:20:00Z",
                SystemAddress=SYSTEM,
                Body=4,
                Genus=STRATUM_GENUS,
                Species=STRATUM_TECTONICAS_SPECIES,
                ScanType="Analyse",
            ),
        ]
    )
    original = visits[0]
    restored = VisitObservation.from_dict(original.to_dict())

    assert restored.visit_id == original.visit_id
    assert restored.coverage == original.coverage
    assert restored.bodies[0].organic[0].is_target is True


def test_store_ingest_is_idempotent(tmp_path: Path) -> None:
    journal = tmp_path / "journal.log"
    journal.write_text(
        "\n".join([_arrival(), _body_event("Scan")]) + "\n",
        encoding="utf-8",
    )
    store = FeedbackStore(tmp_path / "feedback.jsonl")

    store.ingest(journal)
    first = store.path.read_bytes()
    store.ingest(journal)
    second = store.path.read_bytes()

    history = store.load()
    assert len(history.visits) == 1
    assert first == second


def test_store_merges_late_evidence_for_an_open_visit(tmp_path: Path) -> None:
    journal = tmp_path / "journal.log"
    journal.write_text("\n".join([_arrival(), _body_event("Scan")]) + "\n", encoding="utf-8")
    store = FeedbackStore(tmp_path / "feedback.jsonl")
    store.ingest(journal)

    with journal.open("a", encoding="utf-8") as handle:
        handle.write(
            _body_event(
                "SAASignalsFound",
                Genuses=[{"Genus": "$Codex_Ent_Bacterial_Genus_Name;"}],
            )
            + "\n"
        )
        handle.write(_line(event="Shutdown", timestamp=DEPARTED) + "\n")
    history = store.ingest(journal)

    assert len(history.visits) == 1
    visit = history.visits[0]
    assert visit.departed_at == DEPARTED
    assert visit.bodies[0].genuses_known is True


def test_duplicate_visit_lines_are_merged_on_load(tmp_path: Path) -> None:
    first = VisitObservation(
        system_id64=SYSTEM,
        system_name="Sys",
        arrived_at=ARRIVED,
        bodies=(BodyObservation(body_name="A 4", body_id=4, scanned=True),),
        visit_id="sha1:same",
    )
    second = VisitObservation(
        system_id64=SYSTEM,
        system_name="Sys",
        arrived_at=ARRIVED,
        bodies=(BodyObservation(body_name="A 4", body_id=4, dss_complete=True),),
        visit_id="sha1:same",
    )
    history = FeedbackHistory(visits=[first, second])
    store = FeedbackStore(tmp_path / "feedback.jsonl")
    store.save(history)

    loaded = store.load()
    assert len(loaded.visits) == 1
    assert loaded.visits[0].bodies[0].scanned is True
    assert loaded.visits[0].bodies[0].dss_complete is True


def test_newer_schema_line_is_preserved(tmp_path: Path) -> None:
    path = tmp_path / "feedback.jsonl"
    newer = '{"schema_version": 99, "record": "visit", "visit_id": "sha1:new"}'
    path.write_text(newer + "\n", encoding="utf-8")
    store = FeedbackStore(path)

    history = store.load()
    assert history.preserved == [newer]
    assert any("новее" in warning for warning in history.warnings)

    store.merge(visits=[VisitObservation(system_id64=SYSTEM, system_name="Sys")])
    assert newer in path.read_text(encoding="utf-8")


def test_store_refuses_to_write_inside_saved_games(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    protected = tmp_path / "Saved Games" / "Frontier Developments" / "Elite Dangerous"
    monkeypatch.setattr(feedback, "default_journal_directory", lambda: protected)

    with pytest.raises(FeedbackError):
        FeedbackStore(protected / "feedback.jsonl")


def test_ingest_does_not_touch_the_journal(tmp_path: Path) -> None:
    journal_dir = tmp_path / "journals"
    journal_dir.mkdir()
    journal = journal_dir / "Journal.2026-11-18T120000.01.log"
    journal.write_text("\n".join([_arrival(), _body_event("Scan")]) + "\n", encoding="utf-8")
    before = journal.read_bytes()
    before_names = sorted(path.name for path in journal_dir.iterdir())

    FeedbackStore(tmp_path / "data" / "feedback.jsonl").ingest(journal)

    assert journal.read_bytes() == before
    assert sorted(path.name for path in journal_dir.iterdir()) == before_names


def test_read_feedback_reads_a_file(tmp_path: Path) -> None:
    journal = tmp_path / "Journal.2026-11-18T120000.01.log"
    journal.write_text("\n".join([_arrival(), _body_event("Scan")]) + "\n", encoding="utf-8")

    visits = read_feedback(journal)

    assert visits[0].journal_file == journal.name
    assert visits[0].bodies[0].scanned is True


def test_plan_carries_the_frozen_feature_vector_and_its_version() -> None:
    features = tuple(0.25 for _ in FEATURE_NAMES)
    plan = PlanSnapshot(
        system_id64=SYSTEM,
        system_name="Sys",
        created_at=ARRIVED,
        features_version=FEATURES_VERSION,
        candidates=(PlanCandidate("A 4", 0.8, features=features),),
    )

    payload = plan.to_dict()
    restored = PlanSnapshot.from_dict(payload)

    assert payload["schema_version"] == FEEDBACK_SCHEMA_VERSION
    assert restored.features_version == FEATURES_VERSION
    assert restored.candidates[0].features == features


def test_a_partial_feature_vector_is_rejected() -> None:
    with pytest.raises(ValueError, match="feature vector length"):
        PlanCandidate("A 4", 0.8, features=(0.1, 0.2))


def test_body_label_version_survives_a_round_trip() -> None:
    body = BodyObservation(
        body_name="A 4", label="positive", label_version=1
    )

    restored = BodyObservation.from_dict(body.to_dict())

    assert restored.label == "positive"
    assert restored.label_version == 1


def _scan_body(**fields: object) -> dict[str, object]:
    """A ``Scan`` record with the features a real journal writes."""
    return {
        "PlanetClass": "High metal content world",
        "Atmosphere": "thinCarbonDioxide",
        "SurfaceGravity": 5.884,
        "SurfaceTemperature": 182.0,
        "SurfacePressure": 2026.5,
        "Volcanism": "minor metallic magma volcanism",
        "DistanceFromArrivalLS": 812.5,
        "Landable": True,
        "Radius": 6_300_000.0,
        "MassEM": 0.42,
        "Terraformable": True,
        "TidalLock": True,
        **fields,
    }


def test_scan_captures_planet_features_in_model_units() -> None:
    visits = parse_feedback([_arrival(), _body_event("Scan", **_scan_body())])

    body = visits[0].bodies[0]
    assert body.planet_class == "High metal content world"
    # Journal camelCase must become the canonical branch name, or the scorer
    # silently classifies the body as ``atm_other``.
    assert body.atmosphere == "Thin Carbon dioxide"
    assert body.gravity == pytest.approx(5.884 / 9.80665)
    assert body.temperature == 182.0
    assert body.pressure == pytest.approx(2026.5 / 101325.0)
    assert body.volcanism == "minor metallic magma volcanism"
    assert body.distance_to_arrival == 812.5
    assert body.landable is True
    assert body.radius == pytest.approx(6_300.0)
    assert body.earth_masses == 0.42
    assert body.terraformable is True
    assert body.tidally_locked is True


def test_scan_features_survive_a_json_round_trip() -> None:
    visits = parse_feedback([_arrival(), _body_event("Scan", **_scan_body())])
    original = visits[0]

    restored = VisitObservation.from_dict(original.to_dict())

    assert restored.bodies[0].to_dict() == original.bodies[0].to_dict()


@pytest.mark.parametrize(
    ("signals", "expected"),
    [
        ([], 0),
        ([{"Type": "$SAA_SignalType_Biological;", "Count": 1}], 1),
        ([{"Type": "$SAA_SignalType_Biological;", "Count": 2}], 2),
    ],
)
def test_fss_body_signal_count_is_zero_one_or_two(
    signals: list[dict[str, object]], expected: int
) -> None:
    visits = parse_feedback(
        [_arrival(), _body_event("FSSBodySignals", Signals=signals)]
    )

    body = visits[0].bodies[0]
    assert body.fss is True
    assert body.fss_signals_known is True
    assert body.fss_biological == expected


def test_fss_without_a_signal_list_is_unknown_not_zero() -> None:
    visits = parse_feedback([_arrival(), _body_event("FSSBodySignals")])

    body = visits[0].bodies[0]
    assert body.fss is True
    assert body.fss_signals_known is False
    assert body.fss_biological == 0


def test_a_later_missing_signal_list_does_not_erase_the_count() -> None:
    visits = parse_feedback(
        [
            _arrival(),
            _body_event(
                "FSSBodySignals",
                Signals=[{"Type": "$SAA_SignalType_Biological;", "Count": 2}],
            ),
            _body_event("FSSBodySignals"),
        ]
    )

    body = visits[0].bodies[0]
    assert body.fss_signals_known is True
    assert body.fss_biological == 2


def test_store_replay_keeps_features_and_signal_count(tmp_path: Path) -> None:
    journal = tmp_path / "journal.log"
    journal.write_text(
        "\n".join(
            [
                _arrival(),
                _body_event("Scan", **_scan_body()),
                _body_event(
                    "FSSBodySignals",
                    Signals=[
                        {"Type": "$SAA_SignalType_Biological;", "Count": 2}
                    ],
                ),
            ]
        )
        + "\n",
        encoding="utf-8",
    )
    store = FeedbackStore(tmp_path / "feedback.jsonl")

    store.ingest(journal)
    first = store.path.read_bytes()
    store.ingest(journal)
    second = store.path.read_bytes()
    history = store.load()

    assert first == second
    assert len(history.visits) == 1
    body = history.visits[0].bodies[0]
    assert body.fss_biological == 2
    assert body.fss_signals_known is True
    assert body.atmosphere == "Thin Carbon dioxide"
    assert body.gravity == pytest.approx(5.884 / 9.80665)


"""Tests for the pre-training loop: parsing, fitting, proposals, journals."""

import json
from pathlib import Path

import pytest

from app.pretraining import journal, propose, rules
from app.pretraining.models import CandidateRule, Observation
from app.pretraining.report import ReportError, parse_report, parse_report_file
from app.pretraining.store import ObservationStore


def make_observation(
    *,
    name: str = "Test 1",
    gravity: float = 0.3,
    temperature: float = 180.0,
    pressure: float = 0.02,
    atmosphere: str = "Thin Ammonia",
    present: bool = True,
    source: str = "gaze",
) -> Observation:
    return Observation(
        system_name="Test",
        body_name=name,
        atmosphere=atmosphere,
        gravity=gravity,
        temperature=temperature,
        pressure=pressure,
        present=present,
        source=source,  # type: ignore[arg-type]
    )


# -- report parsing ---------------------------------------------------------


def test_parse_report_reads_units_and_blocks() -> None:
    text = """
    # first system
    SYSTEM: Test 1
    Test 1 4 | Thin Ammonia | 0.173G | 185.2 K | 0.04103 atm | yes | Stratum
    Test 1 5 | Thin Carbon dioxide | g=0.201 | T=189,5 | 0.0555 | no | -

    SYSTEM: Test 2
    Test 2 1 | Thin Sulphur dioxide | 0.2 | 170 | 0.001 | true | Stratum, Bacterium
    """
    observations = parse_report(text)
    assert len(observations) == 3
    first = observations[0]
    assert first.body_name == "Test 1 4"
    assert first.gravity == pytest.approx(0.173)
    assert first.temperature == pytest.approx(185.2)
    assert first.present is True
    assert first.genus == ["Stratum"]
    assert observations[1].present is False
    assert observations[1].temperature == pytest.approx(189.5)
    assert observations[2].genus == ["Stratum", "Bacterium"]
    assert observations[2].system_name == "Test 2"


def test_parse_report_rejects_bad_input() -> None:
    with pytest.raises(ReportError):
        parse_report("Test 1 4 | Thin Ammonia | 0.1 | 180 | 0.02 | yes")
    with pytest.raises(ReportError):
        parse_report("Test 1 4 | Thin Ammonia | 0.1 | 180 | 0.02 | maybe | -")
    with pytest.raises(ReportError):
        parse_report("Test 1 4 | Thin Ammonia | x | 180 | 0.02 | yes | -")
    with pytest.raises(ReportError):
        parse_report("Test 1 4 | Thin Ammonia | 0.1 | 180 | 0.02 | yes | -")


def test_parse_report_file_tolerates_a_windows_bom(tmp_path: Path) -> None:
    path = tmp_path / "report.txt"
    path.write_text(
        "\ufeffSYSTEM: Test 1\nTest 1 4 | Thin Ammonia | 0.1 | 180 | 0.02 | yes | -\n",
        encoding="utf-8",
    )
    observations = parse_report_file(path)
    assert len(observations) == 1
    assert observations[0].system_name == "Test 1"


# -- store ------------------------------------------------------------------


def test_store_is_last_write_wins(tmp_path: Path) -> None:
    store = ObservationStore(tmp_path / "obs.jsonl")
    store.append([make_observation(name="Body A", present=True)])
    store.append([make_observation(name="Body A", present=False)])
    loaded = store.load()
    assert len(loaded) == 1
    assert loaded[0].present is False
    assert store.stats() == {
        "total": 1,
        "present": 0,
        "absent": 1,
        "systems": 1,
    }


def test_store_ignores_comments_and_blank_lines(tmp_path: Path) -> None:
    path = tmp_path / "obs.jsonl"
    path.write_text(
        "# header\n\n" + make_observation(name="Body A").to_jsonl() + "\n",
        encoding="utf-8",
    )
    assert len(ObservationStore(path).load()) == 1


# -- fitting ----------------------------------------------------------------


def test_baseline_metrics_count_boundaries() -> None:
    observations = [
        make_observation(name="ok", temperature=180.0),
        make_observation(name="cold", temperature=165.0, present=True),
        make_observation(name="hot", temperature=250.0, present=False),
        make_observation(name="dense", pressure=0.2, present=False),
    ]
    metrics = rules.evaluate(observations, CandidateRule())
    assert (metrics.tp, metrics.fp, metrics.fn, metrics.tn) == (1, 0, 1, 2)
    assert metrics.precision == 1.0
    assert metrics.recall == 0.5


def test_wilson_interval_brackets_precision() -> None:
    low, high = rules.wilson_interval(8, 10)
    assert low < 0.8 < high
    assert rules.wilson_interval(0, 0) == (0.0, 1.0)


def test_sweep_prefers_the_narrow_band_when_recall_allows() -> None:
    observations = [
        make_observation(name=f"hit{index}", temperature=180.0) for index in range(8)
    ] + [
        make_observation(name="hot-hit", temperature=230.0),
        make_observation(name="hot-miss1", temperature=230.0, present=False),
        make_observation(name="hot-miss2", temperature=225.0, present=False),
        make_observation(name="hot-miss3", temperature=235.0, present=False),
    ]
    report = rules.fit(observations, min_sample=5, min_recall=0.85)
    assert report.best is not None
    rule, metrics = report.best
    assert rule.max_temperature <= 200.0
    assert metrics.recall >= 0.85
    assert "95% CI" in metrics.format()


def test_temperature_bands_are_contiguous() -> None:
    observations = [
        make_observation(name="a", temperature=171.0),
        make_observation(name="b", temperature=260.0),
    ]
    bands = rules.temperature_bands(observations, step=10, start=160, stop=250)
    assert bands[0][:2] == (160.0, 170.0)
    assert bands[0][2:] == (0, 0)
    assert bands[1][:2] == (170.0, 180.0)
    assert bands[1][2:] == (1, 1)
    assert bands[-1][0] == 250.0
    assert bands[-1][1] == float("inf")
    assert bands[-1][3] == 1


# -- proposals --------------------------------------------------------------


def _row(
    *,
    name: str,
    system: str,
    system_id: int = 1,
    x: float = 3000.0,
    y: float = 0.0,
    z: float = 0.0,
    gravity: float = 0.3,
    temperature: float = 180.0,
    pressure: float = 0.02,
    atmosphere: str = "Thin Ammonia",
    arrival: float = 500.0,
    signals: int | None = None,
) -> dict[str, object]:
    return {
        "id64": abs(hash(name)) % 10**12,
        "body_id": 1,
        "name": name,
        "system_id64": system_id,
        "system_name": system,
        "system_x": x,
        "system_y": y,
        "system_z": z,
        "atmosphere": atmosphere,
        "gravity": gravity,
        "surface_temperature": temperature,
        "surface_pressure": pressure,
        "distance_to_arrival": arrival,
        "signal_count": signals,
        "signals_updated_at": None,
        "terraforming_state": None,
    }


def test_build_filters_uses_verified_spansh_shapes() -> None:
    filters = propose.build_filters(CandidateRule(), distance_ly=(3000, 3400))
    assert filters["atmosphere"]["value"] == [
        "Thin Ammonia",
        "Thin Carbon dioxide",
        "Thin Sulphur dioxide",
    ]
    assert filters["gravity"] == {
        "value": ["0.05", "0.61"],
        "comparison": "between",
    }
    assert filters["is_landable"] == {"value": "true"}
    assert filters["distance"] == {"min": "3000", "max": "3400"}


def test_collect_systems_groups_and_rechecks_rows() -> None:
    payloads = [
        _row(name="A 1", system="Alpha", system_id=1),
        _row(name="A 2", system="Alpha", system_id=1),
        # Fails the rule locally even though Spansh returned it.
        _row(name="A 3", system="Alpha", system_id=1, temperature=260.0),
        _row(name="B 1", system="Beta", system_id=2, gravity=0.9),
    ]
    systems = propose.collect_systems(payloads, CandidateRule())
    assert {system.name: len(system.bodies) for system in systems} == {"Alpha": 2}


def test_select_batch_prefers_the_dense_neighbourhood() -> None:
    systems = [
        propose.collect_systems(
            [_row(name=f"S{index} 1", system=f"S{index}", system_id=index, x=3000.0)]
            + [
                _row(
                    name=f"S{index} 2",
                    system=f"S{index}",
                    system_id=index,
                    x=3000.0,
                )
            ],
            CandidateRule(),
        )[0]
        for index in range(3)
    ]
    far = propose.collect_systems(
        [_row(name="Far 1", system="Far", system_id=99, x=6000.0)],
        CandidateRule(),
    )[0]
    batch = propose.select_batch([*systems, far], count=3, radius_ly=150)
    assert [system.name for system in batch] == ["S0", "S1", "S2"]


def test_select_batch_drops_long_supercruise_systems() -> None:
    systems = propose.collect_systems(
        [
            _row(name="Near 1", system="Near", system_id=1, arrival=300.0),
            _row(name="Near 2", system="Near", system_id=1, arrival=900.0),
            _row(name="Far 1", system="Far", system_id=2, arrival=40000.0),
            _row(name="Far 2", system="Far", system_id=2, arrival=41000.0),
            _row(name="Far 3", system="Far", system_id=2, arrival=42000.0),
        ],
        CandidateRule(),
    )
    batch = propose.select_batch(systems, count=5, max_arrival=5000.0)
    assert [system.name for system in batch] == ["Near"]


def test_render_markdown_lists_bodies_and_report_format() -> None:
    systems = propose.collect_systems(
        [
            _row(name="Alpha 1", system="Alpha", signals=4),
            _row(name="Alpha 2", system="Alpha"),
        ],
        CandidateRule(),
    )
    markdown = propose.render_markdown(
        systems, rule=CandidateRule(), distance_ly=(3000, 3400)
    )
    assert "| 1 | Alpha | 3000 | 2 |" in markdown
    assert "4 signals" in markdown
    assert "unknown" in markdown
    assert "Report format" in markdown


def test_search_paginates_and_stops_on_empty_page() -> None:
    import httpx

    calls: list[dict[str, object]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        payload = json.loads(request.content)
        calls.append(payload)
        page = payload["page"]
        results = [] if page >= 2 else [_row(name=f"X{page}", system="X")]
        return httpx.Response(200, json={"results": results, "count": 2})

    transport = httpx.MockTransport(handler)
    client = httpx.Client(
        base_url="https://spansh.example/api", transport=transport
    )
    search = propose.SpanshBodiesSearch(client=client)
    rows = search.search({"subtype": {"value": "High metal content world"}}, pages=5)
    assert len(rows) == 2
    assert [call["page"] for call in calls] == [0, 1, 2]
    assert calls[0]["reference_coords"] == {"x": 0, "y": 0, "z": 0}
    assert calls[0]["sort"] == [{"distance": {"direction": "asc"}}]


# -- journals ---------------------------------------------------------------


def test_journal_observation_uses_genus_and_gravity_units(
    tmp_path: Path,
) -> None:
    path = tmp_path / "Journal.2026-01-01.log"
    events = [
        {
            "event": "Scan",
            "timestamp": "2026-01-01T10:00:00Z",
            "SystemAddress": 42,
            "StarSystem": "Test System",
            "BodyID": 7,
            "BodyName": "Test System 7",
            "PlanetClass": "High metal content world",
            "Landable": True,
            "Atmosphere": "Thin Ammonia",
            "SurfaceGravity": 3.0 * 9.80665 / 10.0,  # m/s^2 -> 0.3 g
            "SurfaceTemperature": 180.0,
            "SurfacePressure": 0.02,
            "DistanceFromArrivalLS": 640.0,
        },
        {
            "event": "SAASignalsFound",
            "SystemAddress": 42,
            "BodyID": 7,
            "Genuses": [{"Genus": "$Codex_Ent_Stratum_Genus_Name;"}],
        },
    ]
    path.write_text(
        "\n".join(json.dumps(event) for event in events), encoding="utf-8"
    )
    observations = journal.iter_journal_observations([path])
    assert len(observations) == 1
    observation = observations[0]
    assert observation.gravity == pytest.approx(0.3, abs=1e-6)
    assert observation.present is True
    assert observation.source == "journal"
    assert observation.distance_to_arrival == 640.0


def test_journal_skips_bodies_without_a_dss_scan(tmp_path: Path) -> None:
    path = tmp_path / "Journal.2026-01-01.log"
    path.write_text(
        json.dumps(
            {
                "event": "Scan",
                "SystemAddress": 43,
                "StarSystem": "Test System",
                "BodyID": 1,
                "BodyName": "Test System 1",
                "PlanetClass": "High metal content world",
                "Landable": True,
                "Atmosphere": "Thin Carbon dioxide",
                "SurfaceGravity": 2.0,
                "SurfaceTemperature": 180.0,
                "SurfacePressure": 0.02,
            }
        ),
        encoding="utf-8",
    )
    assert journal.iter_journal_observations([path]) == []


def test_journal_records_empty_dss_as_absent(tmp_path: Path) -> None:
    path = tmp_path / "Journal.2026-01-01.log"
    events = [
        {
            "event": "Scan",
            "SystemAddress": 44,
            "StarSystem": "Test System",
            "BodyID": 2,
            "BodyName": "Test System 2",
            "PlanetClass": "High metal content world",
            "Landable": True,
            "Atmosphere": "Thin Sulphur dioxide",
            "SurfaceGravity": 2.0,
            "SurfaceTemperature": 180.0,
            "SurfacePressure": 0.02,
        },
        {
            "event": "SAASignalsFound",
            "SystemAddress": 44,
            "BodyID": 2,
            "Signals": [{"Type": "Biological", "Count": 0}],
            "Genuses": [],
        },
    ]
    path.write_text(
        "\n".join(json.dumps(event) for event in events), encoding="utf-8"
    )
    observations = journal.iter_journal_observations([path])
    assert len(observations) == 1
    assert observations[0].present is False

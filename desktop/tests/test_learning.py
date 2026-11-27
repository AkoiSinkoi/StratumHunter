from __future__ import annotations

import json
from pathlib import Path

from stratum_desktop.galaxy import Body
from stratum_desktop.learning import (
    GenusLabel,
    ObservationStore,
    SystemObservation,
    build_training_rows,
    corpus_training_rows,
    load_genus_corpus,
    load_seed,
    observation_training_rows,
    seed_training_rows,
)
from stratum_desktop.schema import CURRENT_SCHEMA_VERSION, stamp


def body(body_id: int, system_id: int, **overrides: object) -> Body:
    values: dict[str, object] = {
        "id64": body_id,
        "system_id64": system_id,
        "name": f"Body {body_id}",
        "atmosphere": "Thin Carbon dioxide",
        "gravity": 0.2,
        "temperature": 181.0,
        "pressure": 0.03,
    }
    values.update(overrides)
    return Body(**values)  # type: ignore[arg-type]


def observation(system_id: int, found: int, bodies: list[Body], probabilities: list[float] | None = None) -> SystemObservation:
    return SystemObservation(
        system_id64=system_id,
        system_name=f"S{system_id}",
        found=found,
        bodies=bodies,
        probabilities=probabilities or [],
    )


# --------------------------------------------------------------------------- #
# Counts -> labels
# --------------------------------------------------------------------------- #


def test_zero_find_marks_every_listed_body_negative() -> None:
    bodies = [body(1, 10), body(2, 10)]
    rows, used = observation_training_rows([observation(10, 0, bodies)])

    assert used == 1
    assert len(rows) == 2
    assert {row.label for row in rows} == {0}
    assert {row.group for row in rows} == {10}


def test_find_count_turns_the_top_ranked_bodies_positive() -> None:
    from stratum_desktop.model import extract_features

    bodies = [body(1, 10), body(2, 10), body(3, 10)]
    rows, used = observation_training_rows(
        [observation(10, 1, bodies, [0.2, 0.9, 0.4])]
    )

    assert used == 1
    assert len(rows) == 1
    assert rows[0].label == 1
    assert rows[0].features == extract_features(bodies[1])


def test_the_number_of_positives_matches_the_reported_count() -> None:
    bodies = [body(1, 10), body(2, 10), body(3, 10)]
    rows, _ = observation_training_rows(
        [observation(10, 2, bodies, [0.2, 0.9, 0.4])]
    )

    assert len(rows) == 2
    assert all(row.label == 1 for row in rows)


def test_a_count_larger_than_the_list_saturates() -> None:
    bodies = [body(1, 10), body(2, 10)]
    rows, _ = observation_training_rows([observation(10, 7, bodies, [0.2, 0.9])])

    assert len(rows) == 2
    assert all(row.label == 1 for row in rows)


def test_without_stored_probabilities_the_prior_ranks_bodies() -> None:
    good = body(1, 10, temperature=182.0, gravity=0.25, pressure=0.03)
    bad = body(2, 10, temperature=239.0, gravity=0.6, pressure=0.095)
    rows, _ = observation_training_rows([observation(10, 1, [bad, good])])

    assert len(rows) == 1
    from stratum_desktop.model import extract_features

    assert rows[0].features == extract_features(good)


def test_system_without_bodies_is_ignored() -> None:
    rows, used = observation_training_rows([observation(10, 3, [])])

    assert rows == []
    assert used == 0


def test_group_falls_back_to_the_name_when_id_is_missing() -> None:
    rows, _ = observation_training_rows([observation(0, 0, [body(1, 0)])])

    assert len(rows) == 1
    assert rows[0].group > 0


def test_confirmed_names_label_exact_bodies_not_the_ranking() -> None:
    from stratum_desktop.model import extract_features

    wanted = body(2, 10, name="S10 4 a")
    other = body(1, 10, name="S10 5 b")
    report = observation(10, 2, [other, wanted], [0.9, 0.1])
    report.confirmed_bodies = ["S10 4 a"]

    rows, used = observation_training_rows([report])

    assert used == 1
    assert len(rows) == 1
    assert rows[0].label == 1
    assert rows[0].features == extract_features(wanted)


def test_a_short_confirmed_name_matches_the_full_body_name() -> None:
    long_name = body(1, 10, name="Synuefe XX-X 4 a")
    report = observation(10, 1, [long_name])
    report.confirmed_bodies = ["4 a"]

    rows, used = observation_training_rows([report])

    assert used == 1
    assert len(rows) == 1
    assert rows[0].label == 1


def test_an_unmatched_confirmation_is_not_guessed() -> None:
    report = observation(10, 1, [body(1, 10, name="S10 4 a")])
    report.confirmed_bodies = ["Somewhere Else 7 c"]

    rows, used = observation_training_rows([report])

    assert rows == []
    assert used == 0


def test_a_journal_find_without_a_body_name_is_not_labelled() -> None:
    report = observation(10, 1, [body(1, 10, name="S10 4 a")])
    report.scorer_kind = "journal"

    rows, used = observation_training_rows([report])

    assert rows == []
    assert used == 0


def test_confirmed_bodies_survive_a_file_roundtrip(tmp_path: Path) -> None:
    store = ObservationStore(tmp_path / "observations.jsonl")
    report = observation(10, 1, [body(1, 10, name="S10 4 a")])
    report.confirmed_bodies = ["S10 4 a"]
    store.append(report)

    loaded = store.load()

    assert loaded[0].confirmed_bodies == ["S10 4 a"]


# --------------------------------------------------------------------------- #
# Seed rows
# --------------------------------------------------------------------------- #


def test_seed_rows_are_all_positive_and_grouped_by_system() -> None:
    rows = seed_training_rows([body(1, 10), body(2, 10), body(3, 20)])

    assert [row.label for row in rows] == [1, 1, 1]
    assert [row.group for row in rows] == [10, 10, 20]


def test_build_training_rows_combines_seed_and_observations() -> None:
    rows, used = build_training_rows(
        [body(1, 10)], [observation(20, 0, [body(2, 20)])]
    )

    assert used == 1
    assert len(rows) == 2
    assert sorted(row.label for row in rows) == [0, 1]


def test_bundled_seed_file_is_readable() -> None:
    seed = load_seed()
    assert len(seed) >= 200
    assert all(item.atmosphere for item in seed[:10])


def test_missing_seed_file_is_not_an_error(tmp_path: Path) -> None:
    assert load_seed(tmp_path / "absent.jsonl") == []


def test_seed_file_skips_a_broken_line(tmp_path: Path) -> None:
    path = tmp_path / "seed.jsonl"
    path.write_text(
        json.dumps(body(1, 10).to_dict(), ensure_ascii=False)
        + "\n{not json}\n",
        encoding="utf-8",
    )
    loaded = load_seed(path)
    assert len(loaded) == 1
    assert loaded[0].id64 == 1


# --------------------------------------------------------------------------- #
# Observation store
# --------------------------------------------------------------------------- #


def test_store_roundtrip(tmp_path: Path) -> None:
    store = ObservationStore(tmp_path / "observations.jsonl")
    store.append(observation(10, 1, [body(1, 10)], [0.7]))

    loaded = store.load()

    assert len(loaded) == 1
    assert loaded[0].system_name == "S10"
    assert loaded[0].found == 1
    assert loaded[0].bodies[0].id64 == 1
    assert loaded[0].probabilities == [0.7]


def test_store_appends_without_losing_previous_rows(tmp_path: Path) -> None:
    store = ObservationStore(tmp_path / "observations.jsonl")
    store.append(observation(10, 0, [body(1, 10)]))
    store.append(observation(20, 1, [body(2, 20)]))

    assert [item.system_id64 for item in store.load()] == [10, 20]


def test_store_skips_broken_lines(tmp_path: Path) -> None:
    path = tmp_path / "observations.jsonl"
    path.write_text(
        json.dumps(observation(10, 0, [body(1, 10)]).to_dict()) + "\nразбитая строка\n",
        encoding="utf-8",
    )
    assert len(ObservationStore(path).load()) == 1


def test_store_replace_and_clear(tmp_path: Path) -> None:
    path = tmp_path / "observations.jsonl"
    store = ObservationStore(path)
    store.append(observation(10, 0, [body(1, 10)]))
    store.replace([observation(30, 2, [body(3, 30)])])

    assert [item.system_id64 for item in store.load()] == [30]

    store.clear()
    assert store.load() == []


def test_missing_store_file_is_empty(tmp_path: Path) -> None:
    assert ObservationStore(tmp_path / "absent.jsonl").load() == []


def test_appended_line_carries_the_schema_version(tmp_path: Path) -> None:
    store = ObservationStore(tmp_path / "observations.jsonl")
    store.append(observation(10, 1, [body(1, 10)]))

    payload = json.loads(store.path.read_text(encoding="utf-8").strip())

    assert payload["schema_version"] == CURRENT_SCHEMA_VERSION


def test_a_legacy_line_without_a_version_is_read(tmp_path: Path) -> None:
    path = tmp_path / "observations.jsonl"
    path.write_text(
        json.dumps(observation(10, 1, [body(1, 10)]).to_dict()) + "\n",
        encoding="utf-8",
    )

    store = ObservationStore(path)
    loaded = store.load()

    assert [item.system_id64 for item in loaded] == [10]
    assert store.warnings == []


def test_a_newer_line_is_skipped_but_preserved(tmp_path: Path) -> None:
    path = tmp_path / "observations.jsonl"
    good = stamp(observation(10, 1, [body(1, 10)]).to_dict())
    newer = {"schema_version": CURRENT_SCHEMA_VERSION + 1, "system_id64": 99}
    path.write_text(
        json.dumps(good) + "\n" + json.dumps(newer) + "\n",
        encoding="utf-8",
    )

    store = ObservationStore(path)
    loaded = store.load()

    assert [item.system_id64 for item in loaded] == [10]
    assert any("schema_version" in item for item in store.warnings)

    store.replace(loaded)
    text = store.path.read_text(encoding="utf-8")
    assert text.count("\n") == 2
    assert '"system_id64": 99' in text


# --------------------------------------------------------------------------- #
# One report per system
# --------------------------------------------------------------------------- #


def test_a_repeated_report_replaces_the_older_one() -> None:
    from stratum_desktop.learning import merge_observations

    first = observation(10, 2, [body(1, 10), body(2, 10)])
    second = observation(10, 0, [body(1, 10), body(2, 10)])

    merged = merge_observations([first], [second])

    assert len(merged) == 1
    assert merged[0].found == 0


def test_merge_keeps_untouched_systems_in_their_original_order() -> None:
    from stratum_desktop.learning import merge_observations

    merged = merge_observations(
        [observation(10, 0, []), observation(20, 1, [])],
        [observation(30, 1, []), observation(20, 3, [])],
    )

    assert [item.system_id64 for item in merged] == [10, 20, 30]
    assert merged[1].found == 3


def test_merge_falls_back_to_the_name_without_an_id() -> None:
    from stratum_desktop.learning import merge_observations

    merged = merge_observations(
        [observation(0, 1, [])],
        [observation(0, 0, [])],
    )

    assert len(merged) == 1
    assert merged[0].found == 0


def test_merge_unions_confirmations_and_raises_the_count() -> None:
    from stratum_desktop.learning import merge_observations

    first = observation(10, 1, [body(1, 10), body(2, 10)])
    first.confirmed_bodies = ["Body 1"]
    second = observation(10, 0, [body(1, 10), body(2, 10)])
    second.confirmed_bodies = ["Body 2"]

    merged = merge_observations([first], [second])

    assert merged[0].confirmed_bodies == ["Body 1", "Body 2"]
    assert merged[0].found == 2


def test_a_journal_report_keeps_the_body_list_it_did_not_have() -> None:
    from stratum_desktop.learning import merge_observations

    reported = observation(10, 1, [body(1, 10)], [0.7])
    journal = observation(10, 1, [])
    journal.confirmed_bodies = ["Body 1"]

    merged = merge_observations([reported], [journal])

    assert merged[0].bodies == reported.bodies
    assert merged[0].probabilities == [0.7]
    assert merged[0].confirmed_bodies == ["Body 1"]


def test_scorer_kind_survives_a_roundtrip(tmp_path: Path) -> None:
    store = ObservationStore(tmp_path / "observations.jsonl")
    reported = observation(10, 1, [body(1, 10)], [0.7])
    reported.scorer_kind = "learned"
    store.append(reported)

    loaded = store.load()

    assert loaded[0].scorer_kind == "learned"


def test_store_tolerates_odd_probability_values(tmp_path: Path) -> None:
    path = tmp_path / "observations.jsonl"
    payload = observation(10, 1, [body(1, 10)]).to_dict()
    payload["probabilities"] = {"not": "a list"}
    path.write_text(json.dumps(payload) + "\n", encoding="utf-8")

    loaded = ObservationStore(path).load()

    assert len(loaded) == 1
    assert loaded[0].probabilities == []


def test_store_never_keeps_a_negative_count(tmp_path: Path) -> None:
    path = tmp_path / "observations.jsonl"
    payload = observation(10, 1, [body(1, 10)]).to_dict()
    payload["found"] = -4
    path.write_text(json.dumps(payload) + "\n", encoding="utf-8")

    assert ObservationStore(path).load()[0].found == 0


# --------------------------------------------------------------------------- #
# The mined genus corpus (ADR-0003)
# --------------------------------------------------------------------------- #


def corpus_row(body_id: int, system_id: int, label: int, **overrides: object) -> dict:
    payload: dict[str, object] = {
        "id64": body_id,
        "system_id64": system_id,
        "name": f"Corpus {body_id}",
        "subtype": "High metal content world",
        "atmosphere": "Thin Carbon dioxide",
        "gravity": 0.2,
        "temperature": 181.0,
        "pressure": 0.03,
        "is_landable": True,
        "label": label,
        "observed_at": "2026-05-01T00:00:00Z",
        "system_region": "Inner Orion Spur",
    }
    payload.update(overrides)
    return payload


def test_corpus_loader_reads_labels_and_time(tmp_path: Path) -> None:
    path = tmp_path / "corpus.jsonl"
    path.write_text(
        "\n".join(
            json.dumps(row)
            for row in (
                corpus_row(1, 10, 1),
                corpus_row(2, 10, 0),
            )
        )
        + "\n",
        encoding="utf-8",
    )

    labels = load_genus_corpus(path)

    assert [item.label for item in labels] == [1, 0]
    assert labels[0].observed_at == "2026-05-01T00:00:00Z"
    assert labels[0].region == "Inner Orion Spur"


def test_corpus_loader_skips_rows_without_identity(tmp_path: Path) -> None:
    path = tmp_path / "corpus.jsonl"
    path.write_text(
        json.dumps(corpus_row(0, 10, 1))
        + "\n"
        + json.dumps(corpus_row(5, 0, 1))
        + "\n"
        + json.dumps(corpus_row(6, 10, 1))
        + "\n",
        encoding="utf-8",
    )

    assert len(load_genus_corpus(path)) == 1


def test_corpus_loader_ignores_a_damaged_line(tmp_path: Path) -> None:
    path = tmp_path / "corpus.jsonl"
    path.write_text(
        "not json\n" + json.dumps(corpus_row(1, 10, 1)) + "\n",
        encoding="utf-8",
    )

    assert len(load_genus_corpus(path)) == 1


def test_corpus_rows_keep_the_label_and_the_group() -> None:
    labels = [
        GenusLabel(body=body(1, 10), label=1, observed_at="2026-05-01T00:00:00Z"),
        GenusLabel(body=body(2, 10), label=0, observed_at="2026-05-02T00:00:00Z"),
    ]

    rows = corpus_training_rows(labels)

    assert [row.label for row in rows] == [1, 0]
    assert {row.group for row in rows} == {10}
    assert rows[0].observed_at == "2026-05-01T00:00:00Z"


def test_corpus_rows_drop_bodies_outside_the_gate_by_default() -> None:
    # The scorer is never asked about a body the gate rejected, so training on
    # one would teach a distribution it cannot be scored against.  Measured on
    # the Sol corpus those rows are all negatives just under 165 K.
    labels = [
        GenusLabel(body=body(1, 10), label=1),
        GenusLabel(
            body=body(2, 10, temperature=120.0),
            label=0,
        ),
    ]

    gated = corpus_training_rows(labels)
    everything = corpus_training_rows(labels, inside_gate_only=False)

    assert len(gated) == 1
    assert gated[0].label == 1
    assert len(everything) == 2


def test_build_training_rows_includes_the_corpus() -> None:
    labels = [GenusLabel(body=body(3, 30), label=1)]

    rows, used = build_training_rows([body(1, 10)], [], labels)

    assert used == 0
    assert len(rows) == 2
    assert rows[0].label == 1
    assert rows[1].label == 1

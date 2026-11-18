from __future__ import annotations

import json
from collections.abc import Iterable

import pytest

from stratum_desktop.feedback import (
    BodyObservation,
    FeedbackHistory,
    OrganicEvidence,
    PlanCandidate,
    PlanSnapshot,
    VisitObservation,
    parse_feedback,
)
from stratum_desktop.journal import (
    STRATUM_GENUS,
    STRATUM_TECTONICAS_SPECIES,
)
from stratum_desktop.labeling import (
    COVERAGE_DSS,
    COVERAGE_ORGANIC,
    COVERAGE_PLAN,
    LABEL_CENSORED,
    LABEL_EXCLUDED,
    LABEL_NEGATIVE,
    LABEL_POSITIVE,
    LABEL_UNKNOWN,
    LABEL_VERSION,
    SOURCE_JOURNAL,
    SOURCE_PLAN,
    SURPRISE_RULE_ERROR,
    SURPRISE_UNEXPECTED_NEGATIVE,
    SURPRISE_UNEXPECTED_POSITIVE,
    BodyLabel,
    LabelReport,
    apply_labels,
    label_history,
)

SYSTEM = 123456
SYSTEM_NAME = "Pueloe FF-H b10-31"
ARRIVED = "2026-11-18T12:03:00Z"
LATER = "2026-11-19T08:00:00Z"


def _plan(
    *candidates: PlanCandidate,
    system_id: int = SYSTEM,
    system_name: str = SYSTEM_NAME,
    created_at: str = "2026-11-18T12:00:00Z",
) -> PlanSnapshot:
    if not candidates:
        candidates = (
            PlanCandidate("A 4", 0.82, 1),
            PlanCandidate("A 5", 0.21, 2),
        )
    return PlanSnapshot(
        system_id64=system_id,
        system_name=system_name,
        created_at=created_at,
        candidates=tuple(candidates),
    )


def _visit(
    *bodies: BodyObservation,
    plan: PlanSnapshot | None = None,
    system_id: int = SYSTEM,
    system_name: str = SYSTEM_NAME,
    arrived_at: str = ARRIVED,
) -> VisitObservation:
    return VisitObservation(
        system_id64=system_id,
        system_name=system_name,
        arrived_at=arrived_at,
        plan_id=plan.plan_id if plan is not None else "",
        candidates=len(plan.candidates) if plan is not None else 0,
        bodies=tuple(bodies),
    )


def _body(body_name: str = "A 4", **fields: object) -> BodyObservation:
    return BodyObservation(body_name=body_name, **fields)


def _target(scan_type: str = "Analyse") -> OrganicEvidence:
    return OrganicEvidence(
        genus=STRATUM_GENUS,
        species=STRATUM_TECTONICAS_SPECIES,
        scan_type=scan_type,
    )


def _other_stratum(scan_type: str = "Analyse") -> OrganicEvidence:
    return OrganicEvidence(
        genus=STRATUM_GENUS,
        species="$Codex_Ent_Stratum_02_Name;",
        scan_type=scan_type,
    )


def _history(
    *visits: VisitObservation, plans: Iterable[PlanSnapshot] = ()
) -> FeedbackHistory:
    return FeedbackHistory(plans=list(plans), visits=list(visits))


def _find(report: LabelReport, body_name: str, system_id: int = SYSTEM) -> BodyLabel:
    for label in report.labels:
        if label.system_id64 == system_id and label.body_name.casefold() == body_name.casefold():
            return label
    raise AssertionError(f"нет метки для {body_name!r}: {report.labels!r}")


def test_analyse_of_target_is_positive() -> None:
    plan = _plan()
    visit = _visit(_body(organic=(_target(),)), plan=plan)

    report = label_history(_history(visit, plans=[plan]))

    label = _find(report, "A 4")
    assert label.label == LABEL_POSITIVE
    assert label.source == SOURCE_JOURNAL
    assert label.coverage == COVERAGE_ORGANIC
    assert label.predicted == 0.82
    assert label.surprise_kinds == ()
    assert "Analyse" in label.evidence[0]


def test_a_stored_visit_does_not_borrow_a_later_plan() -> None:
    future = _plan(created_at="2026-11-18T13:00:00Z")
    visit = _visit(_body(organic=(_target(),)))

    report = label_history(_history(visit, plans=[future]))

    label = _find(report, "A 4")
    assert label.label == LABEL_POSITIVE
    assert label.predicted is None
    assert label.gate == ""


@pytest.mark.parametrize("scan_type", ["Sample", "Log"])
def test_target_sample_or_log_is_not_positive(scan_type: str) -> None:
    visit = _visit(_body(organic=(_target(scan_type),)))

    report = label_history(_history(visit))

    label = _find(report, "A 4")
    assert label.label == LABEL_UNKNOWN
    assert "не проанализирована" in label.reason


@pytest.mark.parametrize("genus", [STRATUM_GENUS, "Stratum"])
def test_dss_with_stratum_but_no_target_is_unknown(genus: str) -> None:
    visit = _visit(
        _body(
            dss_complete=True,
            genuses=(genus,),
            genuses_known=True,
        )
    )

    report = label_history(_history(visit))

    label = _find(report, "A 4")
    assert label.label == LABEL_UNKNOWN
    assert "род Stratum есть" in label.reason


def test_dss_without_stratum_is_negative_and_a_high_prediction_is_a_surprise() -> None:
    plan = _plan()
    visit = _visit(
        _body(
            dss_complete=True,
            genuses=("Bacterium",),
            genuses_known=True,
        ),
        plan=plan,
    )

    report = label_history(_history(visit, plans=[plan]))

    label = _find(report, "A 4")
    assert label.label == LABEL_NEGATIVE
    assert label.coverage == COVERAGE_DSS
    assert label.surprise_kinds == (SURPRISE_UNEXPECTED_NEGATIVE,)
    assert report.counts[LABEL_NEGATIVE] == 1
    assert len(report.surprises) == 1
    surprise = report.surprises[0]
    assert surprise.kind == SURPRISE_UNEXPECTED_NEGATIVE
    assert surprise.predicted == 0.82
    assert "82%" in surprise.reason


@pytest.mark.parametrize(
    ("genuses", "known", "reason"),
    [
        ((), False, "роды не получены"),
        ((), True, "список родов пуст"),
    ],
)
def test_dss_without_an_explicit_genus_list_is_unknown(
    genuses: tuple[str, ...], known: bool, reason: str
) -> None:
    visit = _visit(
        _body(dss_complete=True, genuses=genuses, genuses_known=known)
    )

    report = label_history(_history(visit))

    label = _find(report, "A 4")
    assert label.label == LABEL_UNKNOWN
    assert reason in label.reason


@pytest.mark.parametrize(
    "fields",
    [
        {"scanned": True},
        {"fss": True},
        {"scanned": True, "fss": True},
    ],
)
def test_fss_or_scan_only_is_unknown(fields: dict[str, bool]) -> None:
    visit = _visit(_body(**fields))

    report = label_history(_history(visit))

    label = _find(report, "A 4")
    assert label.label == LABEL_UNKNOWN
    assert "FSS/Scan" in label.reason


def test_explicit_fss_zero_biological_is_negative() -> None:
    visit = _visit(
        _body(fss=True, fss_biological=0, fss_signals_known=True)
    )

    report = label_history(_history(visit))

    label = _find(report, "A 4")
    assert label.label == LABEL_NEGATIVE
    assert "биологических сигналов нет" in label.reason
    assert label.label_version == LABEL_VERSION


def test_fss_zero_without_an_explicit_signal_list_stays_unknown() -> None:
    visit = _visit(_body(fss=True, fss_biological=0))

    report = label_history(_history(visit))

    assert _find(report, "A 4").label == LABEL_UNKNOWN


@pytest.mark.parametrize("count", [1, 2])
def test_fss_positive_signals_without_analysis_stay_unknown(count: int) -> None:
    visit = _visit(
        _body(fss=True, fss_biological=count, fss_signals_known=True)
    )

    report = label_history(_history(visit))

    assert _find(report, "A 4").label == LABEL_UNKNOWN


def test_fss_zero_with_organic_evidence_is_not_negative() -> None:
    visit = _visit(
        _body(
            fss=True,
            fss_signals_known=True,
            organic=(_other_stratum("Sample"),),
        )
    )

    report = label_history(_history(visit))

    assert _find(report, "A 4").label == LABEL_UNKNOWN


def test_fss_zero_with_stratum_in_dss_is_not_negative() -> None:
    visit = _visit(
        _body(
            fss=True,
            fss_signals_known=True,
            dss_complete=True,
            genuses=(STRATUM_GENUS,),
            genuses_known=True,
        )
    )

    report = label_history(_history(visit))

    label = _find(report, "A 4")
    assert label.label == LABEL_UNKNOWN
    assert "род Stratum есть" in label.reason


def test_untouched_plan_candidate_is_censored() -> None:
    plan = _plan()
    visit = _visit(_body(scanned=True), plan=plan)

    report = label_history(_history(visit, plans=[plan]))

    assert _find(report, "A 4").label == LABEL_UNKNOWN
    censored = _find(report, "A 5")
    assert censored.label == LABEL_CENSORED
    assert censored.source == SOURCE_PLAN
    assert censored.coverage == COVERAGE_PLAN
    assert censored.predicted == 0.21
    assert "не сканировалось" in censored.reason
    assert report.counts[LABEL_CENSORED] == 1
    assert report.planned_visits == 1


def test_unnamed_body_is_excluded() -> None:
    visit = _visit(_body("", body_id=42, scanned=True))

    report = label_history(_history(visit))

    assert len(report.labels) == 1
    label = report.labels[0]
    assert label.label == LABEL_EXCLUDED
    assert label.body_id == 42
    assert "имя тела" in label.reason


def test_positive_beats_negative_across_visits() -> None:
    plan = _plan()
    negative = _body(
        dss_complete=True,
        genuses=("Bacterium",),
        genuses_known=True,
    )
    positive = _body(organic=(_target(),))
    first = _visit(negative, plan=plan, arrived_at=ARRIVED)
    second = _visit(positive, plan=plan, arrived_at=LATER)

    report = label_history(_history(first, second, plans=[plan]))

    assert len(report.labels) == 2
    label = _find(report, "A 4")
    assert label.label == LABEL_POSITIVE
    assert len(label.visit_ids) == 2
    assert SURPRISE_UNEXPECTED_NEGATIVE in label.surprise_kinds
    assert label.contradiction is True


def test_negative_beats_unknown_and_keeps_the_latest_prediction() -> None:
    plan = _plan()
    first = _visit(_body(scanned=True), plan=plan, arrived_at=ARRIVED)
    second = _visit(
        _body(
            dss_complete=True,
            genuses=("Bacterium",),
            genuses_known=True,
        ),
        plan=plan,
        arrived_at=LATER,
    )

    report = label_history(_history(first, second, plans=[plan]))

    label = _find(report, "A 4")
    assert label.label == LABEL_NEGATIVE
    assert label.coverage == COVERAGE_DSS
    assert len(label.visit_ids) == 2


def test_labels_are_deduplicated_by_system_and_body_name() -> None:
    plan = _plan()
    first = _visit(_body("A 4", organic=(_target(),)), plan=plan)
    second = _visit(
        _body(
            "a 4",
            dss_complete=True,
            genuses=("Bacterium",),
            genuses_known=True,
        ),
        plan=plan,
        arrived_at=LATER,
    )

    report = label_history(_history(first, second, plans=[plan]))

    matching = [
        label for label in report.labels if label.body_name.casefold() == "a 4"
    ]
    assert len(matching) == 1
    assert matching[0].label == LABEL_POSITIVE


def test_low_prediction_positive_is_unexpected() -> None:
    plan = _plan(PlanCandidate("A 4", 0.10, 1))
    visit = _visit(_body(organic=(_target(),)), plan=plan)

    report = label_history(_history(visit, plans=[plan]))

    label = _find(report, "A 4")
    assert label.label == LABEL_POSITIVE
    assert label.surprise_kinds == (SURPRISE_UNEXPECTED_POSITIVE,)
    assert report.surprises[0].kind == SURPRISE_UNEXPECTED_POSITIVE


def test_gate_rejection_is_a_rule_error_not_a_model_surprise() -> None:
    plan = _plan(PlanCandidate("A 4", 0.90, 1, gate="reject"))
    visit = _visit(_body(organic=(_target(),)), plan=plan)

    report = label_history(_history(visit, plans=[plan]))

    label = _find(report, "A 4")
    assert label.label == LABEL_POSITIVE
    assert label.surprise_kinds == (SURPRISE_RULE_ERROR,)
    assert report.surprises[0].kind == SURPRISE_RULE_ERROR
    assert "gate" in report.surprises[0].reason


def test_surprises_are_deduplicated_across_visits() -> None:
    plan = _plan()
    body = _body(
        dss_complete=True,
        genuses=("Bacterium",),
        genuses_known=True,
    )
    first = _visit(body, plan=plan, arrived_at=ARRIVED)
    second = _visit(body, plan=plan, arrived_at=LATER)

    report = label_history(_history(first, second, plans=[plan]))

    assert len(report.surprises) == 1
    assert len(report.surprises[0].visit_ids) == 2


def test_apply_labels_writes_the_final_label_to_every_visit() -> None:
    plan = _plan()
    first = _visit(
        _body(
            dss_complete=True,
            genuses=("Bacterium",),
            genuses_known=True,
        ),
        plan=plan,
        arrived_at=ARRIVED,
    )
    second = _visit(_body(organic=(_target(),)), plan=plan, arrived_at=LATER)
    history = _history(first, second, plans=[plan])

    report = label_history(history)
    labeled = apply_labels(history, report)

    assert [body.label for visit in labeled.visits for body in visit.bodies] == [
        LABEL_POSITIVE,
        LABEL_POSITIVE,
    ]
    assert all(
        body.contradiction for visit in labeled.visits for body in visit.bodies
    )
    assert first.bodies[0].label == ""
    assert second.bodies[0].label == ""


def test_label_history_reads_a_synthetic_journal_end_to_end() -> None:
    plan = _plan()

    def line(**fields: object) -> str:
        return json.dumps(fields, ensure_ascii=False)

    lines = [
        line(
            event="Location",
            timestamp=ARRIVED,
            SystemAddress=SYSTEM,
            StarSystem=SYSTEM_NAME,
        ),
        line(
            event="Scan",
            timestamp="2026-11-18T12:10:00Z",
            SystemAddress=SYSTEM,
            BodyName="A 4",
            BodyID=4,
        ),
        line(
            event="SAAScanComplete",
            timestamp="2026-11-18T12:12:00Z",
            SystemAddress=SYSTEM,
            BodyName="A 4",
            BodyID=4,
        ),
        line(
            event="SAASignalsFound",
            timestamp="2026-11-18T12:13:00Z",
            SystemAddress=SYSTEM,
            BodyName="A 4",
            BodyID=4,
            Genuses=[
                {"Genus": "$Codex_Ent_Bacterial_Genus_Name;"},
            ],
        ),
        line(
            event="Scan",
            timestamp="2026-11-18T12:20:00Z",
            SystemAddress=SYSTEM,
            BodyName="A 5",
            BodyID=5,
        ),
        line(
            event="ScanOrganic",
            timestamp="2026-11-18T12:25:00Z",
            SystemAddress=SYSTEM,
            Body=5,
            Genus=STRATUM_GENUS,
            Species=STRATUM_TECTONICAS_SPECIES,
            ScanType="Analyse",
        ),
        line(event="Shutdown", timestamp="2026-11-18T12:41:00Z"),
    ]

    visits = parse_feedback(lines, plan_snapshots=[plan])
    report = label_history(_history(*visits, plans=[plan]))

    assert len(visits) == 1
    assert _find(report, "A 4").label == LABEL_NEGATIVE
    assert _find(report, "A 5").label == LABEL_POSITIVE
    assert report.counts[LABEL_NEGATIVE] == 1
    assert report.counts[LABEL_POSITIVE] == 1
    assert report.coverage["planned_visits"] == 1
    assert report.coverage["dss"] == 1


def test_label_version_is_stamped_and_copied_to_the_visit() -> None:
    plan = _plan()
    history = _history(
        _visit(_body(organic=(_target(),)), plan=plan), plans=[plan]
    )
    report = label_history(history)

    assert report.version == LABEL_VERSION
    assert report.to_dict()["label_version"] == LABEL_VERSION
    label = _find(report, "A 4")
    assert label.label_version == LABEL_VERSION

    labelled = apply_labels(history, report)

    assert labelled.visits[0].bodies[0].label == LABEL_POSITIVE
    assert labelled.visits[0].bodies[0].label_version == LABEL_VERSION

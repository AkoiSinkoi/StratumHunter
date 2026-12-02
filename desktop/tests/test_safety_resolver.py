"""The resolver's rules, which until now lived only in a docstring.

This object is what breaks the planner/date circle: it is asked about a body
while the body is still a candidate, before the strict filter decides.  Every
rule here matters, and a wrong one is invisible in the UI -- a package that
always answers ``False`` looks exactly like a quiet frontier.
"""

from __future__ import annotations

import threading
from pathlib import Path

import pytest
from PySide6.QtWidgets import QApplication

from stratum_desktop.frontier_safety import SAFE, TAKEN, BodySafety, SystemSafety
from stratum_desktop.settings import Settings


@pytest.fixture(scope="session")
def qt_app():
    app = QApplication.instance() or QApplication([])
    yield app


class _Client:
    """A stand-in for ``SafetyClient`` that answers from a table."""

    def __init__(self, answers: dict[str, SystemSafety] | None = None) -> None:
        self.answers = answers or {}
        self.calls: list[str] = []
        self.closed = False
        self.raised: Exception | None = None

    def system(self, name: str, candidates: object = ()) -> SystemSafety:
        self.calls.append(name)
        if self.raised is not None:
            raise self.raised
        return self.answers.get(
            name, SystemSafety(system_name=name, error="нет данных")
        )

    def close(self) -> None:
        self.closed = True


def _safe(name: str, *bodies: str) -> SystemSafety:
    return SystemSafety(
        system_name=name,
        bodies=tuple(
            BodySafety(body_name=body, status=SAFE) for body in bodies
        ),
        bodies_known=len(bodies),
    )


def _resolver(*, client: _Client | None = None, cancel=None, progress=None):
    from stratum_qt.runtime import _SafetyResolver

    resolver = _SafetyResolver(
        settings=Settings(),
        cancel=cancel,
        cache_directory=Path("/tmp/unused"),
        progress=progress,
    )
    # The stub replaces the real client; ``_ensure`` is what would build one.
    resolver._client = client or _Client()
    return resolver


# --------------------------------------------------------------------------- #
# What it may say
# --------------------------------------------------------------------------- #


def test_a_pre_odyssey_scan_is_proven_free(qt_app) -> None:
    resolver = _resolver(client=_Client({"Sys": _safe("Sys", "Body 1 a")}))

    assert resolver.proven_free(1, "Sys", "Body 1 a") is True


def test_a_body_absent_from_the_answer_is_not_proven(qt_app) -> None:
    resolver = _resolver(client=_Client({"Sys": _safe("Sys", "Other 1 a")}))

    assert resolver.proven_free(1, "Sys", "Body 1 a") is False


def test_an_unanswered_system_is_not_proven(qt_app) -> None:
    # Silence is not evidence: an outage must never read as "proven free".
    resolver = _resolver(client=_Client({}))

    assert resolver.proven_free(1, "Sys", "Body 1 a") is False


def test_a_taken_body_is_not_proven(qt_app) -> None:
    taken = SystemSafety(
        system_name="Sys",
        bodies=(BodySafety(body_name="Body 1 a", status=TAKEN),),
        bodies_known=1,
    )
    resolver = _resolver(client=_Client({"Sys": taken}))

    assert resolver.proven_free(1, "Sys", "Body 1 a") is False


# --------------------------------------------------------------------------- #
# How much it asks
# --------------------------------------------------------------------------- #


def test_one_request_per_system(qt_app) -> None:
    # EDSM answers about every body of a system at once, and the client caches
    # it; asking twice would be two seconds of throttle for one answer.
    client = _Client({"Sys": _safe("Sys", "Body 1 a", "Body 1 b")})
    resolver = _resolver(client=client)

    assert resolver.proven_free(1, "Sys", "Body 1 a") is True
    assert resolver.proven_free(1, "Sys", "Body 1 b") is True

    assert client.calls == ["Sys"]


def test_a_proven_body_is_answered_without_asking_again(qt_app) -> None:
    client = _Client({"Sys": _safe("Sys", "Body 1 a")})
    resolver = _resolver(client=client)

    resolver.proven_free(1, "Sys", "Body 1 a")

    assert resolver.proven_free(1, "Sys", "Body 1 a") is True
    assert client.calls == ["Sys"]


def test_the_progress_line_names_the_system(qt_app) -> None:
    seen: list[str] = []
    resolver = _resolver(
        client=_Client({"Sys": _safe("Sys", "Body 1 a")}),
        progress=seen.append,
    )

    resolver.proven_free(1, "Sys", "Body 1 a")

    assert seen and "Sys" in seen[0]


def test_a_body_without_a_system_name_is_not_asked_about(qt_app) -> None:
    client = _Client()
    resolver = _resolver(client=client)

    assert resolver.proven_free(1, "", "Body 1 a") is False
    assert client.calls == []


# --------------------------------------------------------------------------- #
# Failures
# --------------------------------------------------------------------------- #


def test_a_host_exception_does_not_escape(qt_app) -> None:
    client = _Client()
    client.raised = OSError("edsm down")
    resolver = _resolver(client=client)

    assert resolver.proven_free(1, "Sys", "Body 1 a") is False


def test_a_cancelled_route_stops_asking(qt_app) -> None:
    client = _Client({"Sys": _safe("Sys", "Body 1 a")})
    cancel = threading.Event()
    cancel.set()
    resolver = _resolver(client=client, cancel=cancel)

    assert resolver.proven_free(1, "Sys", "Body 1 a") is False
    assert client.calls == []


# --------------------------------------------------------------------------- #
# The notes a commander sees
# --------------------------------------------------------------------------- #


def test_a_successful_pass_reports_how_many_were_proven(qt_app) -> None:
    resolver = _resolver(client=_Client({"Sys": _safe("Sys", "Body 1 a")}))
    resolver.proven_free(1, "Sys", "Body 1 a")

    resolver.close()

    assert any("Body" not in note and "1" in note for note in resolver.notes)
    assert any("проверено" in note for note in resolver.notes)


def test_a_total_failure_says_the_step_stays_unknown(qt_app) -> None:
    resolver = _resolver(client=_Client({}))
    resolver.proven_free(1, "Sys", "Body 1 a")

    resolver.close()

    assert any("не ответил" in note for note in resolver.notes)


def test_a_partial_failure_counts_the_systems(qt_app) -> None:
    client = _Client({"Good": _safe("Good", "Body 1 a")})
    resolver = _resolver(client=client)
    resolver.proven_free(1, "Good", "Body 1 a")
    resolver.proven_free(2, "Bad", "Body 2 a")

    resolver.close()

    assert any("1 из 2" in note for note in resolver.notes)


def test_closing_closes_the_client(qt_app) -> None:
    client = _Client()
    resolver = _resolver(client=client)

    resolver.close()

    assert client.closed is True

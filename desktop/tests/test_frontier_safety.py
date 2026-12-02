"""Whether a first footfall is still free, argued from dates.

``WasFootfalled=False`` is a snapshot, not a proof: EDDN never publishes the
field, so the catalogue keeps a years-old "free" answer while somebody lands
tomorrow.  Tour-4 planned 11 bodies and landed on 4, and at least one miss was a
first footfall already taken.

The rule this module implements rests on one hard fact: Odyssey (2021-05-19) is
the update that let commanders walk on surfaces.  A body whose only reported scan
predates that had no footfall then, so if nothing reported it since, the bonus is
still there.
"""

from __future__ import annotations

import pytest

from stratum_desktop.frontier_safety import (
    ODYSSEY_RELEASE,
    SAFE,
    TAKEN,
    UNKNOWN,
    BodySafety,
    SafetyClient,
    decide,
    is_after_odyssey,
    is_before_odyssey,
    parse_date,
)

STRATUM = "$Codex_Ent_Stratum_Genus_Name;"


# --------------------------------------------------------------------------- #
# Dates
# --------------------------------------------------------------------------- #


@pytest.mark.parametrize(
    ("raw", "expected"),
    (
        ("2026-09-28 00:10:52", "2026-09-28"),
        ("2015-02-11", "2015-02-11"),
        ("2026-06-04T22:07:11Z", "2026-06-04"),
        ("", ""),
        (None, ""),
        ("oops", ""),
        ("2026-9-28", ""),
        ("2026-09", ""),
    ),
)
def test_dates_are_normalised_or_rejected(raw: object, expected: str) -> None:
    assert parse_date(raw) == expected


def test_the_release_date_is_the_boundary() -> None:
    assert is_before_odyssey("2021-05-18") is True
    assert is_before_odyssey(ODYSSEY_RELEASE) is False
    assert is_after_odyssey("2021-05-18") is False
    assert is_after_odyssey(ODYSSEY_RELEASE) is True


def test_an_empty_date_is_proof_of_nothing() -> None:
    assert is_before_odyssey("") is False
    assert is_after_odyssey("") is False


# --------------------------------------------------------------------------- #
# The verdict
# --------------------------------------------------------------------------- #


def test_a_pre_odyssey_scan_alone_means_safe() -> None:
    verdict = decide(edsm_date="2015-02-11 10:00:00")

    assert verdict.status == SAFE
    assert verdict.discovered == "2015-02-11"


def test_a_post_odyssey_scan_means_taken() -> None:
    verdict = decide(edsm_date="2026-06-04 22:07:11")

    assert verdict.status == TAKEN


def test_a_pre_odyssey_scan_updated_later_means_taken() -> None:
    # The body was known early, but somebody reported it after surfaces were
    # reachable: the bonus may be gone.
    verdict = decide(edsm_date="2015-02-11", edsm_update="2023-01-01")

    assert verdict.status == TAKEN
    assert verdict.last_seen == "2023-01-01"


def test_spansh_alone_can_take_a_body_out() -> None:
    # Spansh is the optional cross-check; when it has a late date, that date is
    # evidence regardless of what EDSM says.
    verdict = decide(spansh_update="2024-05-01T00:00:00Z")

    assert verdict.status == TAKEN


def test_a_body_with_no_dates_is_unknown() -> None:
    verdict = decide()

    assert verdict.status == UNKNOWN
    assert verdict.error


def test_the_release_day_itself_is_not_proof_of_freedom() -> None:
    # A scan on the release date is not "before Odyssey", so it cannot say the
    # footfall was impossible then.
    verdict = decide(edsm_date=ODYSSEY_RELEASE)

    assert verdict.status == TAKEN


def test_safe_requires_every_reported_date_to_be_early() -> None:
    # EDSM early, Spansh early: safe.  EDSM early, Spansh late: taken.
    assert decide(edsm_date="2015-01-01", spansh_update="2016-01-01").status == SAFE
    assert decide(edsm_date="2015-01-01", spansh_update="2025-01-01").status == TAKEN


# --------------------------------------------------------------------------- #
# The shape of the answer
# --------------------------------------------------------------------------- #


def test_a_safe_verdict_says_what_it_rests_on() -> None:
    verdict = decide(edsm_date="2015-02-11")

    assert "до Одиссеи" in verdict.summary()
    assert verdict.safe is True


def test_an_unknown_verdict_is_not_wearing_a_positive_label() -> None:
    verdict = BodySafety(body_name="X", status=UNKNOWN)

    assert verdict.safe is False
    assert verdict.known is False
    assert "неизвестен" in verdict.summary()


# --------------------------------------------------------------------------- #
# The client, without a network
# --------------------------------------------------------------------------- #

EDSM_PAYLOAD = {
    "bodies": [
        {
            "name": "Old 1 a",
            "discovery": {"commander": "X", "date": "2015-02-11 10:00:00"},
        },
        {
            "name": "New 1 b",
            "discovery": {"commander": "Y", "date": "2026-06-04 22:07:11"},
        },
        {
            "name": "Updated 1 c",
            "discovery": {"commander": "Z", "date": "2015-01-01 00:00:00"},
            "updateTime": "2024-03-03 00:00:00",
        },
        {"name": "Bare 1 d"},
    ]
}


class _Response:
    def __init__(self, status: int, payload: object) -> None:
        self.status_code = status
        self._payload = payload

    def json(self) -> object:
        if isinstance(self._payload, Exception):
            raise self._payload
        return self._payload


class _Transport:
    """Stands in for the httpx client, not for its transport.

    ``SafetyClient`` builds a real ``httpx.Client`` around a transport, and a
    fake transport has to satisfy that object's whole protocol.  Replacing the
    client itself keeps the test about the module's own logic instead of httpx
    internals, which is what these tests are for.
    """

    def __init__(self, edsm: object = None, spansh: object = None) -> None:
        self.edsm = edsm if edsm is not None else EDSM_PAYLOAD
        self.spansh = spansh
        self.calls: list[str] = []

    def get(self, url: str, params: dict | None = None) -> _Response:
        self.calls.append("edsm")
        return _Response(200, self.edsm)

    def post(self, url: str, json: dict | None = None) -> _Response:
        self.calls.append("spansh")
        if self.spansh is None:
            raise OSError("spansh unreachable")
        return _Response(200, self.spansh)

    def close(self) -> None:
        pass


def _client(transport: _Transport, *, use_spansh: bool = True) -> SafetyClient:
    client = SafetyClient(use_spansh=use_spansh, interval=0.0)
    # The fake answers in place of the real HTTP client.
    client._client = transport  # type: ignore[assignment]
    return client


def test_the_client_marks_old_bodies_safe_and_new_ones_taken() -> None:
    transport = _Transport()
    with _client(transport) as client:
        report = client.system("Test", candidates=["Old 1 a", "New 1 b", "Updated 1 c"])

    statuses = {body.body_name: body.status for body in report.bodies}
    assert statuses == {
        "Old 1 a": SAFE,
        "New 1 b": TAKEN,
        "Updated 1 c": TAKEN,
    }


def test_spansh_being_down_does_not_break_the_answer() -> None:
    # The host is frequently unreachable; a tour must not stop for it.
    transport = _Transport(spansh=None)
    with _client(transport) as client:
        report = client.system("Test", candidates=["Old 1 a"])

    assert report.bodies[0].status == SAFE
    assert report.spansh_checked is False
    assert report.error == ""


def test_spansh_is_reported_as_checked_only_when_it_answered() -> None:
    payload = {"results": [{"name": "Old 1 a", "updated_at": "2016-01-01T00:00:00Z"}]}
    transport = _Transport(spansh=payload)
    with _client(transport) as client:
        report = client.system("Test", candidates=["Old 1 a"])

    assert report.spansh_checked is True


def test_a_late_spansh_date_overrides_an_early_edsm_one() -> None:
    payload = {"results": [{"name": "Old 1 a", "updated_at": "2025-01-01T00:00:00Z"}]}
    transport = _Transport(spansh=payload)
    with _client(transport) as client:
        report = client.system("Test", candidates=["Old 1 a"])

    assert report.bodies[0].status == TAKEN


def test_an_edsm_outage_is_unknown_not_safe() -> None:
    class Down(_Transport):
        def get(self, url: str, params: dict | None = None) -> _Response:
            self.calls.append("edsm")
            return _Response(429, {})

    transport = Down()
    with _client(transport, use_spansh=False) as client:
        report = client.system("Test", candidates=["Old 1 a"])

    # Neither host answered, so there is no per-body claim to make: the report
    # says why instead of inventing an "unknown" row for each candidate.
    assert report.bodies == ()
    assert report.error


def test_a_body_missing_from_the_source_is_unknown() -> None:
    transport = _Transport()
    with _client(transport, use_spansh=False) as client:
        report = client.system("Test", candidates=["Not In EDSM 9 z"])

    assert report.bodies[0].status == UNKNOWN


def test_an_unreadable_payload_is_treated_as_no_answer() -> None:
    transport = _Transport(edsm=ValueError("bad json"))
    with _client(transport, use_spansh=False) as client:
        report = client.system("Test", candidates=["Old 1 a"])

    assert report.bodies == ()
    assert report.error


def test_a_call_is_cached_so_a_rescore_does_not_hit_the_host() -> None:
    transport = _Transport()
    with _client(transport, use_spansh=False) as client:
        client.system("Test", candidates=["Old 1 a"])
        calls_after_first = len(transport.calls)
        client.system("Test", candidates=["Old 1 a"])

    assert len(transport.calls) == calls_after_first


def test_an_empty_system_name_is_refused_without_a_request() -> None:
    transport = _Transport()
    with _client(transport, use_spansh=False) as client:
        report = client.system("")

    assert report.error
    assert transport.calls == []


def test_safe_bodies_can_be_listed_directly() -> None:
    transport = _Transport()
    with _client(transport, use_spansh=False) as client:
        report = client.system(
            "Test", candidates=["Old 1 a", "New 1 b"]
        )

    assert [body.body_name for body in report.safe_bodies] == ["Old 1 a"]
    assert report.any_safe is True


# --------------------------------------------------------------------------- #
# The disk cache
# --------------------------------------------------------------------------- #


def test_a_second_client_reads_dates_from_disk(tmp_path) -> None:
    from stratum_desktop.galaxy import DiskCache

    cache = DiskCache(tmp_path, ttl=90 * 24 * 3600)
    first = _Transport()
    with _client(first, use_spansh=False) as client:
        client.cache = cache
        client.system("Test", candidates=["Old 1 a"])
    calls_before = len(first.calls)

    # A fresh client, as if the application restarted.
    second = _Transport()
    with _client(second, use_spansh=False) as client:
        client.cache = cache
        report = client.system("Test", candidates=["Old 1 a"])

    assert report.bodies[0].status == SAFE
    assert len(second.calls) == 0, "the disk cache should have answered"
    assert calls_before == 1


def test_the_cache_keeps_the_source_not_the_report(tmp_path) -> None:
    # A later call may name different candidates for the same system; keying the
    # finished report by system would answer about the wrong bodies.
    from stratum_desktop.galaxy import DiskCache

    cache = DiskCache(tmp_path, ttl=90 * 24 * 3600)
    with _client(_Transport(), use_spansh=False) as client:
        client.cache = cache
        client.system("Test", candidates=["Old 1 a"])

    second = _Transport()
    with _client(second, use_spansh=False) as client:
        client.cache = cache
        report = client.system("Test", candidates=["New 1 b"])

    assert [body.body_name for body in report.bodies] == ["New 1 b"]
    assert report.bodies[0].status == TAKEN
    assert len(second.calls) == 0


def test_an_outage_is_not_cached(tmp_path) -> None:
    # Otherwise one failed request would poison the system for the whole TTL.
    from stratum_desktop.galaxy import DiskCache

    cache = DiskCache(tmp_path, ttl=90 * 24 * 3600)
    with _client(_Transport(edsm=ValueError("down")), use_spansh=False) as client:
        client.cache = cache
        client.system("Test", candidates=["Old 1 a"])

    second = _Transport()
    with _client(second, use_spansh=False) as client:
        client.cache = cache
        report = client.system("Test", candidates=["Old 1 a"])

    assert report.bodies[0].status == SAFE
    assert len(second.calls) == 1, "the host must be asked again after an outage"


def test_a_corrupt_cache_entry_is_treated_as_a_miss(tmp_path) -> None:
    from stratum_desktop.galaxy import DiskCache

    cache = DiskCache(tmp_path, ttl=90 * 24 * 3600)
    cache.put("safety", "test", {"edsm": "not a dict"})

    second = _Transport()
    with _client(second, use_spansh=False) as client:
        client.cache = cache
        report = client.system("Test", candidates=["Old 1 a"])

    assert report.bodies[0].status == SAFE
    assert len(second.calls) == 1

"""The EDSM visit counter: the only pre-jump first-footfall signal."""

from __future__ import annotations

import httpx
import pytest

from stratum_desktop.traffic import (
    MIN_INTERVAL_SECONDS,
    Traffic,
    TrafficClient,
    parse_traffic,
)


def transport(payload: object, status: int = 200) -> httpx.MockTransport:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(status, json=payload)

    return httpx.MockTransport(handler)


def client(payload: object, status: int = 200, *, sleeps: list[float] | None = None) -> TrafficClient:
    recorded = sleeps if sleeps is not None else []
    return TrafficClient(
        transport=transport(payload, status),
        sleep=recorded.append,
        interval=0.0,
    )


# --------------------------------------------------------------------------- #
# Parsing
# --------------------------------------------------------------------------- #


def test_a_quiet_system_is_recognised() -> None:
    traffic = parse_traffic(
        {"traffic": {"total": 0, "week": 0, "day": 0}, "discovery": {}}
    )

    assert traffic.total == 0
    assert traffic.quiet is True
    assert "не тронута" in traffic.summary()


def test_a_busy_system_is_not_quiet() -> None:
    traffic = parse_traffic(
        {
            "traffic": {"total": 28175, "week": 171, "day": 36},
            "discovery": {"commander": "Corbin Moran", "date": "2014-11-22"},
        }
    )

    assert traffic.total == 28175
    assert traffic.quiet is False
    assert traffic.discoverer == "Corbin Moran"
    assert "28175" in traffic.summary()


@pytest.mark.parametrize("total", (0, 1, 2, 3))
def test_a_handful_of_visits_still_counts_as_quiet(total: int) -> None:
    assert parse_traffic({"traffic": {"total": total}}).quiet is True


@pytest.mark.parametrize("total", (4, 100))
def test_more_than_a_handful_is_not_quiet(total: int) -> None:
    assert parse_traffic({"traffic": {"total": total}}).quiet is False


def test_a_missing_counter_is_unknown_not_zero() -> None:
    # The distinction matters: an unreachable EDSM must never read as "quiet".
    traffic = parse_traffic({})

    assert traffic.known is False
    assert traffic.quiet is False
    assert "нет" in traffic.summary() or "ответ" in traffic.summary()


def test_a_non_numeric_counter_is_unknown() -> None:
    assert parse_traffic({"traffic": {"total": "many"}}).known is False


def test_negative_counts_are_rejected() -> None:
    assert parse_traffic({"traffic": {"total": -5}}).known is False


def test_a_payload_that_is_not_a_dict_is_unknown() -> None:
    assert parse_traffic([]).known is False


# --------------------------------------------------------------------------- #
# Client behaviour
# --------------------------------------------------------------------------- #


def test_the_client_reads_one_system() -> None:
    with client({"traffic": {"total": 1}}) as reader:
        traffic = reader.traffic("Pru Aescs PM-W e1-55")

    assert traffic.total == 1
    assert traffic.quiet is True


def test_a_throttled_request_is_not_a_quiet_system() -> None:
    with client({}, status=429) as reader:
        traffic = reader.traffic("Sol")

    assert traffic.known is False
    assert "частоту" in traffic.error


def test_a_server_error_is_reported_not_hidden() -> None:
    with client({}, status=503) as reader:
        traffic = reader.traffic("Sol")

    assert traffic.known is False
    assert "503" in traffic.error


def test_a_blank_name_costs_no_request() -> None:
    with client({"traffic": {"total": 0}}) as reader:
        traffic = reader.traffic("   ")

    assert traffic.known is False
    assert "пустое" in traffic.error


def test_many_reads_every_system() -> None:
    with client({"traffic": {"total": 2}}) as reader:
        result = reader.many(["A", "B"])

    assert set(result) == {"A", "B"}
    assert all(item.total == 2 for item in result.values())


def test_the_client_waits_between_calls() -> None:
    sleeps: list[float] = []
    reader = TrafficClient(
        transport=transport({"traffic": {"total": 0}}),
        sleep=sleeps.append,
        interval=MIN_INTERVAL_SECONDS,
    )
    with reader:
        reader.traffic("A")
        reader.traffic("B")

    # The first call has nothing to wait for; the second has to yield.
    assert len(sleeps) == 1
    assert 0 < sleeps[0] <= MIN_INTERVAL_SECONDS


def test_an_interval_of_zero_does_not_fake_a_wait() -> None:
    sleeps: list[float] = []
    with client({"traffic": {"total": 0}}, sleeps=sleeps) as reader:
        reader.traffic("A")
        reader.traffic("B")

    assert sleeps == []


def test_an_unknown_result_is_not_quiet_by_default() -> None:
    assert Traffic().quiet is False

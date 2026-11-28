"""EDDN tells us when biology was already submitted on a body.

The first-footfall bonus is per body, and the commander's journal only knows
their own landings.  EDDN's ``CodexEntry`` records a submitted sample with the
body it came from, which is a positive statement: somebody else was first.
Its absence proves nothing, so the wording stays "биология уже сдана".
"""

from __future__ import annotations

import json

import httpx

from stratum_desktop.eddn import (
    BodyHistory,
    EddnClient,
    body_entries_to_history,
    codex_genus,
    parse_bodies,
    parse_codex_event,
)


def _match(line: int, *, event: str = "CodexEntry", odyssey: bool = True) -> dict:
    return {
        "FileName": "Journal.CodexEntry-2025-09-20.jsonl.bz2",
        "LineNo": line,
        "EventType": event,
        "IsOdyssey": odyssey,
        "Timestamp": "2025-09-20T06:13:17Z",
        "Extract": f"https://edgalaxydata.space/eddn-lookup-v2/events/x/{line}",
    }


def _payload(name: str, matches: list[dict]) -> list[dict]:
    return [{"Name": name, "BodyId": 13, "MatchCount": len(matches), "Matches": matches}]


# --------------------------------------------------------------------------- #
# Genus parsing
# --------------------------------------------------------------------------- #


def test_a_codex_genus_loses_its_wrapper_and_number() -> None:
    assert codex_genus("$Codex_Ent_Osseus_01_A_Name;") == "Osseus"
    assert codex_genus("$Codex_Ent_Stratum_07_Name;") == "Stratum"
    assert codex_genus("$Codex_Ent_Bacterial_01_A_Name;") == "Bacterial"


def test_stratum_tectonicas_and_paleas_share_the_genus() -> None:
    # 07 is Tectonicas, 02 is Paleas; the route cares about the genus only.
    assert codex_genus("$Codex_Ent_Stratum_07_Name;") == codex_genus(
        "$Codex_Ent_Stratum_02_Name;"
    )


def test_an_empty_genus_stays_empty() -> None:
    assert codex_genus(None) == ""
    assert codex_genus("") == ""


# --------------------------------------------------------------------------- #
# Response parsing
# --------------------------------------------------------------------------- #


def test_matches_are_flattened_and_deduplicated() -> None:
    name = "Drojeae DC-J d10-9 8 a"
    payload = _payload(name, [_match(1), _match(2), _match(1)])

    records = parse_bodies(payload, name)

    assert len(records) == 2


def test_a_body_whose_name_does_not_match_is_ignored() -> None:
    payload = _payload("Some other body", [_match(1)])

    assert parse_bodies(payload, "Drojeae DC-J d10-9 8 a") == []


def test_a_biology_codex_event_yields_its_genus() -> None:
    payload = {
        "message": {
            "event": "CodexEntry",
            "Category": "$Codex_Category_Biology;",
            "SubCategory": "$Codex_SubCategory_Organic_Structures;",
            "Name": "$Codex_Ent_Osseus_01_A_Name;",
            "BodyName": "Drojeae DC-J d10-9 8 a",
            "timestamp": "2025-09-20T06:13:17Z",
        }
    }

    genus, is_biology, timestamp = parse_codex_event(payload)

    assert (genus, is_biology) == ("Osseus", True)
    assert timestamp == "2025-09-20T06:13:17Z"


def test_a_non_biology_codex_event_is_not_a_sample() -> None:
    payload = {
        "message": {
            "event": "CodexEntry",
            "Category": "$Codex_Category_Stellar_Bodies;",
            "Name": "$Codex_Ent_Gas_Giant_01_Name;",
            "timestamp": "2025-09-20T06:13:17Z",
        }
    }

    genus, is_biology, _timestamp = parse_codex_event(payload)

    assert is_biology is False
    assert genus == ""


def test_a_non_codex_event_is_ignored() -> None:
    payload = {"message": {"event": "Scan", "Category": "$Codex_Category_Biology;"}}

    assert parse_codex_event(payload)[1] is False


# --------------------------------------------------------------------------- #
# History
# --------------------------------------------------------------------------- #


def test_history_reports_the_genuses_it_saw() -> None:
    name = "Drojeae DC-J d10-9 8 a"
    records = [_match(1), _match(2)]
    events = {
        records[0]["Extract"]: ("Osseus", True, "2025-09-20T06:13:17Z"),
        records[1]["Extract"]: ("Bacterial", True, "2025-09-20T06:02:26Z"),
    }

    history = body_entries_to_history(name, records, events)

    assert history.sampled is True
    assert set(history.genuses) == {"Osseus", "Bacterial"}
    assert history.last_seen == "2025-09-20T06:13:17Z"


def test_history_without_biology_is_answered_but_empty() -> None:
    name = "Drojeae SP-O b39-2 C 5"
    records = [_match(1, event="Scan")]
    events = {records[0]["Extract"]: ("", False, "2023-05-29T00:49:00Z")}

    history = body_entries_to_history(name, records, events)

    assert history.answered is True
    assert history.sampled is False
    assert "сдач в EDDN нет" in history.summary()


def test_an_unanswered_body_says_so_instead_of_claiming_it_is_clean() -> None:
    history = BodyHistory(body_name="x")

    assert history.answered is False
    assert history.sampled is False
    assert "нет данных" in history.summary()


def test_stratum_is_named_when_it_is_present() -> None:
    history = BodyHistory(genuses=("Bacterial", "Stratum"), answered=True)

    assert history.has_stratum is True
    assert "Stratum" in history.summary()


# --------------------------------------------------------------------------- #
# Client
# --------------------------------------------------------------------------- #


def test_the_client_asks_once_and_caches() -> None:
    name = "Drojeae DC-J d10-9 8 a"
    calls: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(str(request.url))
        if "events/" in str(request.url):
            return httpx.Response(
                200,
                json={
                    "message": {
                        "event": "CodexEntry",
                        "Category": "$Codex_Category_Biology;",
                        "Name": "$Codex_Ent_Osseus_01_A_Name;",
                        "timestamp": "2025-09-20T06:13:17Z",
                    }
                },
            )
        return httpx.Response(200, json=_payload(name, [_match(1)]))

    client = EddnClient(transport=httpx.MockTransport(handler))
    try:
        first = client.body(name)
        second = client.body(name)
    finally:
        client.close()

    assert first.sampled is True
    assert first.genuses == ("Osseus",)
    assert second is first
    # One lookup plus one extract; the cached call adds nothing.
    assert len(calls) == 2


def test_an_http_error_becomes_an_unanswered_body() -> None:
    client = EddnClient(
        transport=httpx.MockTransport(lambda _r: httpx.Response(503))
    )
    try:
        history = client.body("Drojeae SP-O b39-2 C 5")
    finally:
        client.close()

    assert history.answered is False
    assert "503" in history.error


def test_an_empty_answer_is_answered_not_failed() -> None:
    # The body is in no capture: that is an answer, and the route may use it.
    client = EddnClient(
        transport=httpx.MockTransport(lambda _r: httpx.Response(200, json=[]))
    )
    try:
        history = client.body("Drojeae SP-O b39-2 C 5")
    finally:
        client.close()

    assert history.answered is True
    assert history.sampled is False


def test_a_network_failure_is_named_not_hidden() -> None:
    def boom(_request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("no route")

    client = EddnClient(transport=httpx.MockTransport(boom))
    try:
        history = client.body("x y z")
    finally:
        client.close()

    assert history.answered is False
    assert "EDDN" in history.error

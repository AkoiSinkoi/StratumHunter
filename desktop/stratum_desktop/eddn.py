"""Whether someone already found biology on a body, from EDDN.

Why this exists.  The first footfall bonus multiplies a find by five, and the
journal only knows about the commander's own landings: ``WasFootfalled`` is
written by the game for the player's own scan, and EDDN does not publish that
field at all (checked against the ``journal/1`` schema and eight raw events on
2026-11-28 -- ``WasFootfalled`` appears in none of them).  So the app could not
warn about a body somebody else already landed on, and a whole tour stop could
be spent on a body whose bonus was gone.

EDDN does publish ``CodexEntry``: the record the game writes when a commander
*submits* an organic sample, with the body it was found on:

    {
      "message": {
        "event": "CodexEntry",
        "Category": "$Codex_Category_Biology;",
        "SubCategory": "$Codex_SubCategory_Organic_Structures;",
        "BodyName": "Drojeae DC-J d10-9 8 a",
        "Name": "$Codex_Ent_Osseus_01_A_Name;",
        "SystemAddress": 319362648795,
        "VoucherAmount": 50000,
        ...
      }
    }

That is a positive statement: biology was sampled and sold here, so the first
footfall is somebody else's.  Its absence proves nothing -- a commander may have
landed without sampling -- so the label is deliberately "биология уже сдана",
never "первый шаг свободен".

Reachability, measured 2026-11-28: ``/bodies/{systemAddress}`` returns the
system itself, not its bodies, so bodies are looked up one at a time by name.
One body costs about 0.13 s.  A tour of ten systems with four candidates each is
roughly forty calls, which is why the route asks only about bodies it is about
to offer and the client keeps an in-memory cache per run.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field

import httpx

LOOKUP_URL = "https://edgalaxydata.space/eddn-lookup-v2/bodies"
USER_AGENT = "StratumHunterDesktop/0.1"

#: Game record for "this genus was submitted here".
BIOLOGY_CATEGORY = "$Codex_Category_Biology;"

#: Codex genus name -> the word the rest of the app uses.
#: ``$Codex_Ent_Stratum_07_Name;`` is Stratum Tectonicas, ``Stratum_02`` is
#: Stratum Paleas, so the numeric suffix is dropped rather than mapped.
_GENUS_PREFIX = "Codex_Ent_"
_TARGET_GENUS = "Stratum"


def codex_genus(name: object) -> str:
    """``$Codex_Ent_Osseus_01_A_Name;`` -> ``Osseus``."""
    text = str(name or "").strip()
    if text.startswith("$") and text.endswith(";"):
        text = text[1:-1]
    text = text.removeprefix(_GENUS_PREFIX).removesuffix("_Name")
    head = text.split("_", 1)[0]
    return head.strip()


@dataclass(frozen=True, slots=True)
class BodyHistory:
    """What EDDN knows about one body, and whether it answered at all.

    ``answered`` is separate from ``genuses`` on purpose: an unreachable service
    is not the same as "nobody sampled here", and the two must never be
    conflated when the route decides where to go.
    """

    body_name: str = ""
    genuses: tuple[str, ...] = ()
    entries: int = 0
    last_seen: str = ""
    odyssey: bool = False
    answered: bool = False
    error: str = ""

    @property
    def sampled(self) -> bool:
        """True when EDDN proved somebody submitted biology on this body."""
        return bool(self.genuses)

    @property
    def has_stratum(self) -> bool:
        return any(genus.casefold() == _TARGET_GENUS.casefold() for genus in self.genuses)

    def summary(self) -> str:
        if not self.answered:
            return f"биология: нет данных ({self.error})" if self.error else "биология: нет данных"
        if not self.genuses:
            return "биология: сдач в EDDN нет"
        listed = ", ".join(self.genuses)
        return f"биология сдана: {listed}" + (" — Stratum" if self.has_stratum else "")


def parse_bodies(
    payload: object, body_name: str
) -> list[dict]:
    """Every match record for ``body_name``, flattened and de-duplicated."""
    if not isinstance(payload, list):
        return []
    wanted = _fold(body_name)
    records: list[dict] = []
    seen: set[tuple[str, int]] = set()
    for item in payload:
        if not isinstance(item, dict):
            continue
        if _fold(item.get("Name")) != wanted:
            continue
        matches = item.get("Matches")
        if not isinstance(matches, list):
            continue
        for match in matches:
            if not isinstance(match, dict):
                continue
            key = (str(match.get("FileName") or ""), int(match.get("LineNo") or 0))
            if key in seen:
                continue
            seen.add(key)
            records.append(match)
    return records


def parse_codex_event(payload: object) -> tuple[str, bool, str]:
    """Return ``(genus, is_biology, timestamp)`` for one ``Extract`` answer."""
    if not isinstance(payload, dict):
        return "", False, ""
    message = payload.get("message")
    if not isinstance(message, dict):
        return "", False, ""
    if str(message.get("event") or "") != "CodexEntry":
        return "", False, ""
    category = str(message.get("Category") or "").strip()
    if category != BIOLOGY_CATEGORY:
        return "", False, str(message.get("timestamp") or "")
    genus = codex_genus(message.get("Name"))
    timestamp = str(message.get("timestamp") or "")
    return genus, bool(genus), timestamp


def body_entries_to_history(
    body_name: str, records: list[dict], events: dict[str, tuple[str, bool, str]]
) -> BodyHistory:
    """Fold the matches and their extracted events into one answer."""
    genuses: list[str] = []
    last_seen = ""
    odyssey = False
    for record in records:
        extract = str(record.get("Extract") or "")
        genus, is_biology, timestamp = events.get(extract, ("", False, ""))
        if record.get("IsOdyssey") is True:
            odyssey = True
        if timestamp > last_seen:
            last_seen = timestamp
        if is_biology and genus and genus not in genuses:
            genuses.append(genus)
    return BodyHistory(
        body_name=body_name,
        genuses=tuple(genuses),
        entries=len(records),
        last_seen=last_seen,
        odyssey=odyssey,
        answered=True,
    )


def _fold(value: object) -> str:
    return " ".join(str(value or "").split()).casefold()


class EddnClient:
    """Sequential reader for EDDN's body index.

    Sequential and cached: the lookup host is a single community service, and a
    tour asks about the same body twice as often as it asks about different
    ones (rescoring, replanning).  ``interval`` is small because the host did not
    throttle in 40 measured calls, but it is configurable so a test never waits.
    """

    def __init__(
        self,
        *,
        timeout: float = 20.0,
        interval: float = 0.0,
        transport: httpx.BaseTransport | None = None,
    ) -> None:
        self._timeout = timeout
        self._interval = interval
        self._last_call = 0.0
        self._cache: dict[str, BodyHistory] = {}
        self._client = httpx.Client(
            timeout=timeout,
            headers={"User-Agent": USER_AGENT},
            transport=transport,
        )

    def close(self) -> None:
        self._client.close()

    def __enter__(self) -> EddnClient:
        return self

    def __exit__(self, *_exc: object) -> None:
        self.close()

    def body(self, body_name: str) -> BodyHistory:
        """Biology history for one body, or an unknown result naming why."""
        name = " ".join(str(body_name or "").split())
        if not name:
            return BodyHistory(error="пустое имя тела")
        cached = self._cache.get(name)
        if cached is not None:
            return cached
        history = self._fetch(name)
        self._cache[name] = history
        return history

    def many(self, body_names: list[str]) -> dict[str, BodyHistory]:
        """Sequential lookup; every name gets an answer, even a failed one."""
        return {name: self.body(name) for name in body_names}

    def _fetch(self, name: str) -> BodyHistory:
        self._wait()
        try:
            response = self._client.get(
                LOOKUP_URL,
                params={"bodyName": name, "limitMatches": "100"},
            )
        except httpx.HTTPError as exc:
            return BodyHistory(body_name=name, error=f"EDDN недоступен ({type(exc).__name__})")
        if response.status_code != 200:
            return BodyHistory(body_name=name, error=f"EDDN ответил {response.status_code}")
        try:
            payload = response.json()
        except ValueError:
            return BodyHistory(body_name=name, error="ответ не JSON")

        records = parse_bodies(payload, name)
        if not records:
            # Asked and answered: the body is in no capture.
            return BodyHistory(body_name=name, answered=True)

        events: dict[str, tuple[str, bool, str]] = {}
        for record in records:
            if str(record.get("EventType") or "") != "CodexEntry":
                continue
            extract = str(record.get("Extract") or "")
            if not extract or extract in events:
                continue
            self._wait()
            try:
                raw = self._client.get(extract)
            except httpx.HTTPError:
                continue
            if raw.status_code != 200:
                continue
            try:
                events[extract] = parse_codex_event(raw.json())
            except ValueError:
                continue
        return body_entries_to_history(name, records, events)

    def _wait(self) -> None:
        if self._interval <= 0 or not self._last_call:
            self._last_call = _now()
            return
        elapsed = _now() - self._last_call
        remaining = self._interval - elapsed
        if remaining > 0:
            _sleep(remaining)
        self._last_call = _now()


def _now() -> float:
    import time

    return time.monotonic()


def _sleep(seconds: float) -> None:
    import time

    time.sleep(seconds)


__all__ = [
    "BIOLOGY_CATEGORY",
    "BodyHistory",
    "EddnClient",
    "body_entries_to_history",
    "codex_genus",
    "parse_bodies",
    "parse_codex_event",
]

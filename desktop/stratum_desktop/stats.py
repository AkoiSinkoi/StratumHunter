"""Session and daily statistics for collected Stratum Tectonicas.

Two different numbers live here, and they answer different questions:

* **daily** -- derived from ``observations.jsonl``, the same last-write-wins
  journal the learning loop uses.  Re-reporting a system moves its finds to
  the new date instead of adding them twice, so the daily series cannot drift
  from the source of truth.
* **session** -- kept in ``stats.json``.  A session is a run of the app; every
  report from "Донастроить" replaces that system's count inside the session,
  so pressing the button twice with the same numbers does not double the total.
  Journal confirmations are stored separately and counted once per system; the
  session takes ``max(manual, confirmed)`` so a confirmed find that was also
  typed by hand is not counted twice.

History is capped at :data:`RETENTION_DAYS` (30) days.  The observation file
itself is *not* pruned: it is training history, not a dashboard.
"""

from __future__ import annotations

import json
import zlib
from dataclasses import dataclass, field
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from typing import Any, Iterable

from .learning import SystemObservation, merge_observations
from .schema import UnsupportedSchema, migrate, refusal, stamp

#: Base exobiology payout for one Stratum Tectonicas, in credits.
CREDITS_PER_STRATUM = 3_435_000
#: In game the first logged sample pays five times the base value.  Shown as a
#: separate line instead of being folded into the main number.
FIRST_DISCOVERY_MULTIPLIER = 5
RETENTION_DAYS = 30
MAX_CREDITS_PER_STRATUM = 100_000_000


def earned_credits(
    finds: int, per_stratum: int = CREDITS_PER_STRATUM
) -> int:
    """Credits for ``finds`` samples at ``per_stratum`` each."""
    return max(0, int(finds)) * max(0, int(per_stratum))


def format_credits(value: int) -> str:
    """``3435000`` -> ``"3 435 000 кр"`` without a locale dependency."""
    return f"{max(0, int(value)):,}".replace(",", " ") + " кр"


@dataclass(frozen=True)
class DayStat:
    day: str
    finds: int
    systems: int
    credits: int


@dataclass(frozen=True)
class Confirmation:
    """A completed Stratum Tectonicas sample confirmed by the journal.

    ``key`` is built from system, body and species, so replaying the same
    journal, or polling it again, cannot add the same find twice.
    """

    key: str
    system_id64: int = 0
    system_name: str = ""
    observed_at: str = ""

    @property
    def system_key(self) -> int:
        return confirmation_system_key(self.system_id64, self.system_name)


@dataclass(frozen=True)
class StatsSnapshot:
    session_finds: int
    session_systems: int
    session_started_at: str
    days: tuple[DayStat, ...]
    credits_per_stratum: int
    first_discovery_multiplier: int = FIRST_DISCOVERY_MULTIPLIER
    journal_finds: int = 0
    journal_systems: int = 0

    @property
    def session_credits(self) -> int:
        return earned_credits(self.session_finds, self.credits_per_stratum)

    @property
    def session_credits_first(self) -> int:
        return self.session_credits * self.first_discovery_multiplier

    @property
    def total_finds(self) -> int:
        return sum(day.finds for day in self.days)

    @property
    def total_systems(self) -> int:
        return sum(day.systems for day in self.days)

    @property
    def total_credits(self) -> int:
        return sum(day.credits for day in self.days)

    @property
    def best_day(self) -> DayStat | None:
        return max(self.days, key=lambda day: day.finds, default=None)


@dataclass
class StatsState:
    session_started_at: str = ""
    session_counts: dict[int, int] = field(default_factory=dict)
    credits_per_stratum: int = CREDITS_PER_STRATUM
    confirmed: dict[str, Confirmation] = field(default_factory=dict)

    def confirmed_in_session(self) -> dict[int, int]:
        """Confirmed finds per system, oldest session boundary respected."""
        started = _timestamp(self.session_started_at)
        counts: dict[int, int] = {}
        for confirmation in self.confirmed.values():
            if started is not None:
                observed = _timestamp(confirmation.observed_at)
                if observed is not None and observed < started:
                    continue
            key = confirmation.system_key
            counts[key] = counts.get(key, 0) + 1
        return counts

    @property
    def session_totals(self) -> dict[int, int]:
        """Manual and confirmed counts merged per system without double count."""
        totals = dict(self.session_counts)
        for key, count in self.confirmed_in_session().items():
            totals[key] = max(totals.get(key, 0), count)
        return totals

    @property
    def session_finds(self) -> int:
        return sum(self.session_totals.values())

    @property
    def session_systems(self) -> int:
        return sum(1 for count in self.session_totals.values() if count > 0)

    @property
    def journal_finds(self) -> int:
        return sum(self.confirmed_in_session().values())

    @property
    def journal_systems(self) -> int:
        return sum(1 for count in self.confirmed_in_session().values() if count > 0)


def confirmation_system_key(system_id64: int, system_name: str) -> int:
    """Stable per-system key; matches :func:`observation_key`."""
    if system_id64:
        return int(system_id64)
    name = (system_name or "?").casefold()
    return zlib.crc32(name.encode("utf-8")) + 1


def observation_key(observation: SystemObservation) -> int:
    return confirmation_system_key(
        observation.system_id64, observation.system_name
    )


def day_of(timestamp: str) -> date | None:
    """UTC date of an ISO timestamp, or ``None`` when it is unusable."""
    try:
        value = datetime.fromisoformat(timestamp)
    except (TypeError, ValueError):
        return None
    if value.tzinfo is None:
        value = value.replace(tzinfo=UTC)
    return value.astimezone(UTC).date()


def daily_totals(
    observations: Iterable[SystemObservation],
    *,
    days: int = RETENTION_DAYS,
    today: date | None = None,
    credits_per_stratum: int = CREDITS_PER_STRATUM,
) -> list[DayStat]:
    """Daily find counts for the last ``days`` days, oldest first."""
    if days < 1:
        return []
    current = today or datetime.now(UTC).date()
    first = current - timedelta(days=days - 1)
    buckets: dict[str, list[int]] = {}
    for observation in merge_observations([], list(observations)):
        day = day_of(observation.observed_at)
        if day is None or day < first or day > current:
            continue
        bucket = buckets.setdefault(day.isoformat(), [0, 0])
        bucket[0] += max(0, observation.found)
        bucket[1] += 1
    return [
        DayStat(
            day=key,
            finds=values[0],
            systems=values[1],
            credits=earned_credits(values[0], credits_per_stratum),
        )
        for key, values in sorted(buckets.items())
    ]


class StatsStore:
    """``stats.json``: the session counters and the configured payout."""

    def __init__(self, path: Path) -> None:
        self.path = path
        self.warnings: list[str] = []
        self.state = StatsState()

    def load(self) -> StatsState:
        self.warnings = []
        self.state = StatsState()
        if not self.path.is_file():
            # The app opened: that is the start of a session.  Journal finds
            # that arrive before the first save still belong to it.
            self.state.session_started_at = datetime.now(UTC).isoformat(
                timespec="seconds"
            )
            return self.state
        try:
            with self.path.open("r", encoding="utf-8-sig") as handle:
                payload = json.load(handle)
        except (OSError, ValueError) as exc:
            self.warnings.append(
                f"файл статистики не прочитан ({exc.__class__.__name__}), "
                "сессия начата заново"
            )
            return self.state
        if not isinstance(payload, dict):
            self.warnings.append(
                "файл статистики содержит не объект, сессия начата заново"
            )
            return self.state
        try:
            payload = migrate(payload)
        except UnsupportedSchema as exc:
            self.warnings.append(refusal("файл статистики", exc))
            return self.state

        session = payload.get("session")
        if not isinstance(session, dict):
            session = {}
        started = session.get("started_at")
        started_at = started if isinstance(started, str) else ""
        if not started_at:
            started_at = datetime.now(UTC).isoformat(timespec="seconds")
        counts: dict[int, int] = {}
        raw_counts = session.get("counts")
        if isinstance(raw_counts, dict):
            for raw_key, raw_value in raw_counts.items():
                key = _as_int(raw_key)
                value = _as_int(raw_value)
                if key is None or value is None or value < 0:
                    continue
                counts[key] = value
        confirmed: dict[str, Confirmation] = {}
        raw_confirmed = payload.get("confirmed")
        if isinstance(raw_confirmed, dict):
            for raw_key, raw_value in raw_confirmed.items():
                if not isinstance(raw_value, dict):
                    continue
                confirmation_key = str(raw_key).strip()
                system_key = _as_int(raw_value.get("system"))
                if not confirmation_key or system_key is None or system_key < 0:
                    continue
                confirmed[confirmation_key] = Confirmation(
                    key=confirmation_key,
                    system_id64=system_key,
                    system_name=_string(raw_value.get("system_name")),
                    observed_at=_string(raw_value.get("at")),
                )
        per_stratum = _as_int(payload.get("credits_per_stratum"))
        if per_stratum is None:
            per_stratum = CREDITS_PER_STRATUM
        self.state = StatsState(
            session_started_at=started_at,
            session_counts=counts,
            credits_per_stratum=_clamp_credits(per_stratum),
            confirmed=confirmed,
        )
        return self.state

    def save(self) -> None:
        if not self.state.session_started_at:
            self.state.session_started_at = datetime.now(UTC).isoformat(
                timespec="seconds"
            )
        payload = {
            "session": {
                "started_at": self.state.session_started_at,
                "counts": {
                    str(key): value
                    for key, value in self.state.session_counts.items()
                },
            },
            "credits_per_stratum": self.state.credits_per_stratum,
            "confirmed": {
                confirmation.key: {
                    "system": confirmation.system_id64,
                    "system_name": confirmation.system_name,
                    "at": confirmation.observed_at,
                }
                for confirmation in sorted(
                    self.state.confirmed.values(),
                    key=lambda item: (item.observed_at, item.key),
                )
            },
        }
        self.path.parent.mkdir(parents=True, exist_ok=True)
        temporary = self.path.with_suffix(".tmp")
        with temporary.open("w", encoding="utf-8") as handle:
            json.dump(stamp(payload), handle, ensure_ascii=False, indent=2)
        temporary.replace(self.path)

    def record_report(self, observations: Iterable[SystemObservation]) -> None:
        """Remember the counts just reported in this session.

        The last report for a system wins, so "Донастроить" pressed twice with
        the same numbers does not inflate the session total.
        """
        for observation in observations:
            self.state.session_counts[observation_key(observation)] = max(
                0, observation.found
            )

    def confirm(self, confirmation: Confirmation) -> bool:
        """Remember one journal-confirmed find; ``False`` if already known."""
        if not confirmation.key:
            return False
        if not confirmation.system_id64 and not confirmation.system_name:
            return False
        if confirmation.key in self.state.confirmed:
            return False
        self.state.confirmed[confirmation.key] = confirmation
        return True

    def confirm_many(self, confirmations: Iterable[Confirmation]) -> int:
        return sum(1 for confirmation in confirmations if self.confirm(confirmation))

    def start_session(self) -> None:
        self.state.session_started_at = datetime.now(UTC).isoformat(
            timespec="seconds"
        )
        self.state.session_counts = {}

    def set_credits_per_stratum(self, value: int) -> None:
        self.state.credits_per_stratum = _clamp_credits(value)

    def snapshot(
        self,
        observations: Iterable[SystemObservation],
        *,
        today: date | None = None,
        days: int = RETENTION_DAYS,
    ) -> StatsSnapshot:
        return StatsSnapshot(
            session_finds=self.state.session_finds,
            session_systems=self.state.session_systems,
            session_started_at=self.state.session_started_at,
            days=tuple(
                daily_totals(
                    observations,
                    days=days,
                    today=today,
                    credits_per_stratum=self.state.credits_per_stratum,
                )
            ),
            credits_per_stratum=self.state.credits_per_stratum,
            journal_finds=self.state.journal_finds,
            journal_systems=self.state.journal_systems,
        )


def _timestamp(value: str) -> datetime | None:
    if not value:
        return None
    try:
        parsed = datetime.fromisoformat(value)
    except (TypeError, ValueError):
        return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=UTC)
    return parsed.astimezone(UTC)


def _string(value: Any) -> str:
    return value if isinstance(value, str) else ""


def _clamp_credits(value: int) -> int:
    return min(MAX_CREDITS_PER_STRATUM, max(0, int(value)))


def _as_int(value: Any) -> int | None:
    if value is None or isinstance(value, bool):
        return None
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


__all__ = [
    "CREDITS_PER_STRATUM",
    "Confirmation",
    "DayStat",
    "FIRST_DISCOVERY_MULTIPLIER",
    "MAX_CREDITS_PER_STRATUM",
    "RETENTION_DAYS",
    "StatsSnapshot",
    "StatsState",
    "StatsStore",
    "confirmation_system_key",
    "daily_totals",
    "day_of",
    "earned_credits",
    "format_credits",
    "observation_key",
]

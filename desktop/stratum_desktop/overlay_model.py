"""What the overlay shows: the bodies of the current system worth a visit.

Two decisions shaped this module.

**It reads only what the commander's own scan produced.**  The catalogue is
empty exactly where the overlay matters -- past the surveyed edge -- so a list
built from Spansh would be empty on the frontier.  ``scanned_bodies`` and
``biological_counts`` come from the journal, which always has the truth about
what the commander just looked at.

**A body is listed only when it already passed the advice rule.**  Reusing
``advice_for_body`` rather than a second predicate means the overlay and the
narrator can never disagree: the line spoken and the row shown come from the
same judgement.  A body whose FSS list was never read is not listed, because
"maybe" on a HUD reads as "go here" and costs a landing.
"""

from __future__ import annotations

from dataclasses import dataclass, field

from .arrival_advice import (
    ADVICE_BACTERIA_LIKELY,
    ADVICE_CONTRADICTION,
    ADVICE_MIXED_NO_STRATUM,
    ADVICE_STRATUM_BACTERIA,
    ADVICE_STRATUM_LIKELY,
    FssAdvice,
    advice_for_body,
)
from .journal import JournalSnapshot
from .labeling import _fold


@dataclass(frozen=True, slots=True)
class OverlayRow:
    """One body in the overlay: what to call it and why it is there."""

    body_name: str
    signals: int
    verdict: str
    #: Short label drawn on the HUD.  Deliberately terse: the overlay covers
    #: the game, and a paragraph would hide what the commander is flying at.
    label: str
    #: True for the body the commander is at right now.
    current: bool = False


#: Verdicts that earn a row.  "No biology" and "not read" never do: a HUD that
#: lists every rock is the same as no HUD.
_SHOWN = frozenset(
    (
        ADVICE_STRATUM_BACTERIA,
        ADVICE_STRATUM_LIKELY,
        ADVICE_BACTERIA_LIKELY,
        ADVICE_MIXED_NO_STRATUM,
        ADVICE_CONTRADICTION,
    )
)

_VERDICT_SHORT = {
    ADVICE_STRATUM_BACTERIA: "Stratum + Bacteria",
    ADVICE_STRATUM_LIKELY: "Stratum вероятен",
    ADVICE_BACTERIA_LIKELY: "Бактерия",
    ADVICE_MIXED_NO_STRATUM: "без Stratum",
    ADVICE_CONTRADICTION: "проверить",
}


@dataclass(frozen=True, slots=True)
class OverlayView:
    """One frame of the overlay panel."""

    system_name: str = ""
    rows: tuple[OverlayRow, ...] = ()
    #: Why the list is empty, when it is.  Shown so a blank panel is explained.
    note: str = ""

    @property
    def empty(self) -> bool:
        return not self.rows

    @property
    def recommended(self) -> int:
        return len(self.rows)


def overlay_rows(
    snapshot: JournalSnapshot | None,
    *,
    limit: int = 8,
) -> tuple[OverlayRow, ...]:
    """The bodies of the current system that passed the advice rule.

    Sorted by signal count, then by name, so the strongest candidate is the
    first row and the order is stable between refreshes.
    """
    if snapshot is None:
        return ()
    system_id = int(snapshot.system_id64 or 0)
    current = _fold(snapshot.body_name)
    rows: list[OverlayRow] = []
    seen: set[str] = set()

    for body in snapshot.scanned_bodies:
        if system_id and body.system_id64 and body.system_id64 != system_id:
            continue
        key = _fold(body.body_name)
        if not key or key in seen:
            continue
        signals = body.biological_signals
        if signals is None:
            # ``None`` is "not reported", not zero: the FSS never ran here, so
            # the body gets no row and no claim.
            continue
        seen.add(key)
        advice = advice_for_body(_as_observation(body))
        if advice.verdict not in _SHOWN:
            continue
        rows.append(
            OverlayRow(
                body_name=body.body_name,
                signals=int(signals),
                verdict=advice.verdict,
                label=_VERDICT_SHORT.get(advice.verdict, advice.verdict),
                current=bool(current) and key == current,
            )
        )

    rows.sort(key=lambda row: (-row.signals, row.body_name.casefold()))
    return tuple(rows[: max(1, limit)])


def overlay_view(
    snapshot: JournalSnapshot | None,
    *,
    limit: int = 8,
) -> OverlayView:
    """The whole panel state: rows plus the reason when there are none."""
    if snapshot is None:
        return OverlayView(note="журнал не прочитан")
    rows = overlay_rows(snapshot, limit=limit)
    name = snapshot.system or ""
    if rows:
        return OverlayView(system_name=name, rows=rows)
    if not snapshot.scanned_bodies:
        return OverlayView(
            system_name=name, note="тел не отсканировано: запустите FSS"
        )
    return OverlayView(
        system_name=name, note="подходящих тел нет"
    )


def _as_observation(body: object):
    """Adapt a journal ``ScannedBody`` to the advice input.

    The two types carry the same figures under different names, so the bridge
    is explicit rather than a duck-typed call: a rename on either side should
    break here, not silently produce a wrong verdict.
    """
    from .feedback import BodyObservation

    pressure = getattr(body, "pressure", None)
    # The journal writes Pascals; the gate works in atmospheres.
    pressure_atm = (pressure / 101325.0) if pressure else 0.0
    return BodyObservation(
        body_name=str(getattr(body, "body_name", "") or ""),
        body_id=int(getattr(body, "body_id", 0) or 0),
        atmosphere=str(getattr(body, "atmosphere", "") or ""),
        gravity=getattr(body, "gravity", None),
        temperature=getattr(body, "temperature", None),
        pressure=pressure_atm,
        planet_class=str(getattr(body, "subtype", "") or ""),
        fss=True,
        fss_biological=int(getattr(body, "biological_signals", 0) or 0),
        fss_signals_known=getattr(body, "biological_signals", None) is not None,
    )


__all__ = ["OverlayRow", "OverlayView", "overlay_rows", "overlay_view"]

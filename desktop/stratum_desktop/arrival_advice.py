"""Post-FSS advice for the arrival card.

The FSS body-signal count arrives after the ship is already in the system, so
it cannot be a feature of the pre-arrival route model.  This module keeps that
signal in its own layer: a small, deterministic hint for the commander, not a
training label and not a route score.

Only an explicit ``FSSBodySignals`` list counts.  An empty/unknown list is not
"zero signals": it stays ``unknown``.  A live DSS genus is a sighting, not an
analysis; advice never turns it into a positive training label.
"""

from __future__ import annotations

from dataclasses import dataclass

from .feedback import BodyObservation, VisitObservation
from .filter import (
    is_candidate,
    is_candidate_atmosphere,
    normalise_atmosphere,
)

ADVICE_UNKNOWN = "unknown"
ADVICE_NO_BIOLOGY = "no_biology"
ADVICE_NON_CANDIDATE = "non_candidate"
ADVICE_STRATUM_BACTERIA = "stratum_bacteria"
ADVICE_MIXED_NO_STRATUM = "mixed_no_stratum"
ADVICE_STRATUM_LIKELY = "stratum_likely"
ADVICE_BACTERIA_LIKELY = "bacteria_likely"
ADVICE_UNCERTAIN = "uncertain"
ADVICE_CONTRADICTION = "contradiction"

ADVICE_VERDICTS = (
    ADVICE_UNKNOWN,
    ADVICE_NO_BIOLOGY,
    ADVICE_NON_CANDIDATE,
    ADVICE_STRATUM_BACTERIA,
    ADVICE_MIXED_NO_STRATUM,
    ADVICE_STRATUM_LIKELY,
    ADVICE_BACTERIA_LIKELY,
    ADVICE_UNCERTAIN,
    ADVICE_CONTRADICTION,
)

CONFIDENCE_UNKNOWN = "unknown"
CONFIDENCE_LOW = "low"
CONFIDENCE_MEDIUM = "medium"
CONFIDENCE_HIGH = "high"
CONFIDENCES = (
    CONFIDENCE_UNKNOWN,
    CONFIDENCE_LOW,
    CONFIDENCE_MEDIUM,
    CONFIDENCE_HIGH,
)


@dataclass(frozen=True, slots=True)
class FssAdvice:
    """One body's post-FSS hint, already reduced to display-ready text."""

    body_name: str
    signals: int
    known: bool
    verdict: str
    confidence: str
    reason: str
    route_candidate: bool = False
    atmosphere: str = ""

    def __post_init__(self) -> None:
        if self.verdict not in ADVICE_VERDICTS:
            raise ValueError(f"unknown advice verdict: {self.verdict!r}")
        if self.confidence not in CONFIDENCES:
            raise ValueError(f"unknown advice confidence: {self.confidence!r}")
        if self.signals < 0:
            raise ValueError("signals must not be negative")
        object.__setattr__(self, "body_name", self.body_name.strip())
        object.__setattr__(self, "reason", self.reason.strip())
        object.__setattr__(
            self, "atmosphere", normalise_atmosphere(self.atmosphere)
        )

    @property
    def text(self) -> str:
        """A short Russian line for the arrival card."""
        name = self.body_name or "тело"
        if self.verdict == ADVICE_UNKNOWN:
            return f"{name}: FSS не прочитан — сигналы неизвестны"
        if self.verdict == ADVICE_NO_BIOLOGY:
            if not self.atmosphere:
                return f"{name}: атмосферы нет — Stratum исключён"
            return f"{name}: сигналов 0 — био нет"
        if self.verdict == ADVICE_CONTRADICTION:
            return f"{name}: сигналы есть, но атмосферы нет — проверить Scan"
        if self.verdict == ADVICE_NON_CANDIDATE:
            return (
                f"{name}: сигналов {self.signals} — био есть, "
                "но атмосфера вне ветки Stratum"
            )
        if self.verdict == ADVICE_STRATUM_BACTERIA:
            text = (
                f"{name}: сигналов {self.signals} — "
                "вероятно Stratum + Bacteria"
            )
        elif self.verdict == ADVICE_MIXED_NO_STRATUM:
            text = (
                f"{name}: сигналов {self.signals} — смешанный набор, "
                "Stratum маловероятен"
            )
        elif self.verdict == ADVICE_STRATUM_LIKELY:
            text = f"{name}: сигналов {self.signals} — вероятно Stratum"
        elif self.verdict == ADVICE_BACTERIA_LIKELY:
            text = f"{name}: сигналов {self.signals} — вероятно Bacteria"
        else:
            text = (
                f"{name}: сигналов {self.signals} — "
                "Stratum или Bacteria, нужен DSS"
            )
        if not self.route_candidate and self.atmosphere:
            text += " (вне окна gate)"
        return text


def _cold_stratum(atmosphere: str, temperature: float | None) -> bool:
    return (
        atmosphere
        in {"Thin Carbon dioxide", "Thin Carbon dioxide rich"}
        and temperature is not None
        and 181.0 <= temperature <= 195.0
    )


def _warm_bacteria(atmosphere: str, temperature: float | None) -> bool:
    return (
        atmosphere
        in {
            "Thin Carbon dioxide",
            "Thin Carbon dioxide rich",
            "Thin Sulphur dioxide",
        }
        and temperature is not None
        and 200.0 <= temperature <= 244.0
    )


def _make(
    body: BodyObservation,
    *,
    signals: int,
    known: bool,
    atmosphere: str,
    verdict: str,
    confidence: str,
    reason: str,
    route_candidate: bool,
) -> FssAdvice:
    return FssAdvice(
        body_name=body.body_name,
        signals=signals,
        known=known,
        verdict=verdict,
        confidence=confidence,
        reason=reason,
        route_candidate=route_candidate,
        atmosphere=atmosphere,
    )


def advice_for_body(body: BodyObservation) -> FssAdvice:
    """Return one deterministic hint; this never writes a training label."""
    signals = max(0, int(body.fss_biological or 0))
    known = bool(body.fss_signals_known) or signals > 0
    atmosphere = normalise_atmosphere(body.atmosphere)
    branch_known = is_candidate_atmosphere(atmosphere, include_extended=True)
    # ``branch_known`` accepts the extended branches so they are not called
    # "outside the branch"; ``route_candidate`` follows the actual gate, where
    # those branches stay disabled until the commander turns them on.
    route_candidate = branch_known and is_candidate(
        atmosphere=atmosphere,
        gravity=body.gravity,
        temperature=body.temperature,
        pressure=body.pressure,
        subtype=body.planet_class or None,
        include_extended=False,
    )

    if not atmosphere:
        if known and signals > 0:
            return _make(
                body,
                signals=signals,
                known=known,
                atmosphere="",
                verdict=ADVICE_CONTRADICTION,
                confidence=CONFIDENCE_HIGH,
                reason="FSS показывает био, но Scan не дал атмосферу",
                route_candidate=False,
            )
        return _make(
            body,
            signals=signals,
            known=known,
            atmosphere="",
            verdict=ADVICE_NO_BIOLOGY,
            confidence=CONFIDENCE_HIGH,
            reason="атмосферы нет",
            route_candidate=False,
        )

    if not known:
        return _make(
            body,
            signals=signals,
            known=False,
            atmosphere=atmosphere,
            verdict=ADVICE_UNKNOWN,
            confidence=CONFIDENCE_UNKNOWN,
            reason="FSS не прочитан",
            route_candidate=route_candidate,
        )

    if signals == 0:
        return _make(
            body,
            signals=0,
            known=True,
            atmosphere=atmosphere,
            verdict=ADVICE_NO_BIOLOGY,
            confidence=CONFIDENCE_HIGH,
            reason="FSS: биологических сигналов 0",
            route_candidate=route_candidate,
        )

    if not branch_known:
        return _make(
            body,
            signals=signals,
            known=True,
            atmosphere=atmosphere,
            verdict=ADVICE_NON_CANDIDATE,
            confidence=CONFIDENCE_HIGH,
            reason="атмосфера вне ветки Stratum",
            route_candidate=False,
        )

    if signals == 2:
        # 30 журнальных тел: все 17 разобранных high-g тел дали Stratum, два
        # low-g CO2-тела не разобраны, и одно из них холоднее 165 K, где
        # Stratum исключён.  Температурный guard держит правило честным.
        if body.temperature is not None and 165.0 <= body.temperature <= 255.0:
            return _make(
                body,
                signals=signals,
                known=True,
                atmosphere=atmosphere,
                verdict=ADVICE_STRATUM_BACTERIA,
                confidence=CONFIDENCE_HIGH,
                reason="2 сигнала: вероятно Stratum + Bacteria",
                route_candidate=route_candidate,
            )
        return _make(
            body,
            signals=signals,
            known=True,
            atmosphere=atmosphere,
            verdict=ADVICE_UNCERTAIN,
            confidence=CONFIDENCE_LOW,
            reason="2 сигнала, но T вне 165–255 K: Stratum исключён",
            route_candidate=route_candidate,
        )
    if signals >= 6:
        # 8 журнальных тел, 4 разобраны, все 4 — Stratum; 7 из 8 — thin NH3
        # при 167–173 K, 0.18–0.26 g.
        return _make(
            body,
            signals=signals,
            known=True,
            atmosphere=atmosphere,
            verdict=ADVICE_STRATUM_LIKELY,
            confidence=CONFIDENCE_MEDIUM,
            reason=f"{signals} сигналов: богатый набор, Stratum вероятен",
            route_candidate=route_candidate,
        )
    if signals == 4:
        return _make(
            body,
            signals=signals,
            known=True,
            atmosphere=atmosphere,
            verdict=ADVICE_MIXED_NO_STRATUM,
            confidence=CONFIDENCE_MEDIUM,
            reason="4 сигнала: смешанный набор без Stratum",
            route_candidate=route_candidate,
        )
    if signals == 5:
        return _make(
            body,
            signals=signals,
            known=True,
            atmosphere=atmosphere,
            verdict=ADVICE_STRATUM_LIKELY,
            confidence=CONFIDENCE_LOW,
            reason=f"{signals} сигналов: мало подтверждений",
            route_candidate=route_candidate,
        )
    if signals == 3:
        return _make(
            body,
            signals=signals,
            known=True,
            atmosphere=atmosphere,
            verdict=ADVICE_UNCERTAIN,
            confidence=CONFIDENCE_LOW,
            reason="3 сигнала: гипотеза 50/50",
            route_candidate=route_candidate,
        )
    if signals == 1:
        if _cold_stratum(atmosphere, body.temperature):
            return _make(
                body,
                signals=1,
                known=True,
                atmosphere=atmosphere,
                verdict=ADVICE_STRATUM_LIKELY,
                confidence=CONFIDENCE_MEDIUM,
                reason="1 сигнал, холодная тонкая CO2",
                route_candidate=route_candidate,
            )
        if _warm_bacteria(atmosphere, body.temperature):
            return _make(
                body,
                signals=1,
                known=True,
                atmosphere=atmosphere,
                verdict=ADVICE_BACTERIA_LIKELY,
                confidence=CONFIDENCE_MEDIUM,
                reason="1 сигнал, тёплая тонкая CO2/SO2",
                route_candidate=route_candidate,
            )
        return _make(
            body,
            signals=1,
            known=True,
            atmosphere=atmosphere,
            verdict=ADVICE_UNCERTAIN,
            confidence=CONFIDENCE_LOW,
            reason="1 сигнал: температура не разделяет",
            route_candidate=route_candidate,
        )
    return _make(
        body,
        signals=signals,
        known=True,
        atmosphere=atmosphere,
        verdict=ADVICE_UNCERTAIN,
        confidence=CONFIDENCE_LOW,
        reason=f"{signals} сигналов: правила нет",
        route_candidate=route_candidate,
    )


def advice_for_visit(visit: VisitObservation | None) -> tuple[FssAdvice, ...]:
    """Advice for every body whose FSS signal list was actually read."""
    if visit is None:
        return ()
    items = [
        advice_for_body(body)
        for body in visit.bodies
        if body.fss_signals_known or body.fss_biological > 0
    ]
    return tuple(
        sorted(items, key=lambda item: (-item.signals, item.body_name.casefold()))
    )


__all__ = [
    "ADVICE_BACTERIA_LIKELY",
    "ADVICE_CONTRADICTION",
    "ADVICE_MIXED_NO_STRATUM",
    "ADVICE_NO_BIOLOGY",
    "ADVICE_NON_CANDIDATE",
    "ADVICE_STRATUM_BACTERIA",
    "ADVICE_STRATUM_LIKELY",
    "ADVICE_UNCERTAIN",
    "ADVICE_UNKNOWN",
    "ADVICE_VERDICTS",
    "CONFIDENCE_HIGH",
    "CONFIDENCE_LOW",
    "CONFIDENCE_MEDIUM",
    "CONFIDENCE_UNKNOWN",
    "CONFIDENCES",
    "FssAdvice",
    "advice_for_body",
    "advice_for_visit",
]



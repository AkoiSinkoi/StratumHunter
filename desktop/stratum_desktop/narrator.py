"""Deciding what the narrator says, and when it stays quiet.

The bank holds recorded lines (ADR-0004) and ``voice_player`` plays them; this
module is the judgement in between.  Three rules shape it, each measured rather
than guessed.

**One body, one line.**  FSS results arrive in bursts: scanning a system emits
dozens of ``FSSBodySignals`` records within seconds.  Speaking each one buries
the finds in noise, so a body already announced is never announced again for
the same verdict.

**Silence is the default for nothing-to-report.**  ``ADVICE_NO_BIOLOGY`` is
never spoken.  Most bodies carry no biology; announcing every empty rock would
make the narrator useless exactly where it should help.

**Never stronger than the evidence.**  ``arrival_advice`` says "вероятно" and
the spoken line says "вероятно".  The route rule behind it was confirmed on
three live DSS scans, and a narrator that upgrades that to "есть" would send a
commander to land on a guess.

The pacing rule exists because of a measured failure: phrases queued faster
than they play arrive late and out of context, so a second line inside
``min_interval`` is dropped rather than queued.
"""

from __future__ import annotations

import time
from dataclasses import dataclass, field
from pathlib import Path

from .arrival_advice import ADVICE_NO_BIOLOGY, FssAdvice
from .journal import JournalSnapshot, is_stratum_genus
from .narration_phrases import (
    DSS_CONFIRM_PHRASES,
    SIGNAL_PHRASES,
    SYSTEM_PHRASES,
    Phrase,
    phrase_for_verdict,
    signal_word,
)
from .settings import Settings
from .voice_bank import VoiceBank, load_voice_bank
from .voice_player import Player

#: The same fold the journal uses to key bodies, so a name from the journal and
#: a name from the advice layer land on the same key.
from .labeling import _fold


@dataclass(frozen=True, slots=True)
class Announcement:
    """One thing worth saying: the phrase, and the file that speaks it."""

    phrase: Phrase
    path: Path


@dataclass
class Narrator:
    """Turns advice into speech, with the rules that keep it useful.

    ``now`` is injectable so a test pins the pacing without sleeping.
    """

    settings: Settings
    bank: VoiceBank
    player: Player = field(default_factory=Player)
    now: object = field(default=time.monotonic)

    #: Bodbody keys already announced, so one body is spoken once.
    _spoken: set[tuple[str, str, str]] = field(default_factory=set, repr=False)
    #: Bodies whose DSS result has been announced.
    _dss_spoken: set[str] = field(default_factory=set, repr=False)
    #: Systems whose sweep summary has been announced.
    _swept: set[object] = field(default_factory=set, repr=False)
    _last_spoken: float = field(default=0.0, repr=False)
    #: Phrases that had no audio: reported once, never retried.
    _missing: set[str] = field(default_factory=set, repr=False)

    @property
    def enabled(self) -> bool:
        return bool(self.settings.narration_enabled)

    def announcement(self, advice: FssAdvice) -> Announcement | None:
        """What to say about one body, or ``None`` when nothing is worth it."""
        if not advice.known:
            # "FSS not read" is not news: the commander knows they have not
            # scanned it, and saying so on every body is pure noise.
            return None
        if advice.verdict == ADVICE_NO_BIOLOGY:
            # The normal case; silence here is what keeps the finds audible.
            return None
        phrase = phrase_for_verdict(advice.verdict)
        if phrase is None:
            return None
        key = (advice.body_name.casefold(), advice.verdict, str(advice.signals))
        if key in self._spoken:
            return None
        path = self.bank.path_for(phrase)
        if path is None:
            self._missing.add(phrase.key)
            return None
        return Announcement(phrase=phrase, path=path)

    def signal_phrase(self, signals: int) -> Announcement | None:
        """The count line, spoken before the verdict when enabled."""
        if not self.settings.narration_signal_count:
            return None
        phrase = SIGNAL_PHRASES.get(signals)
        if phrase is None:
            return None
        path = self.bank.path_for(phrase)
        if path is None:
            return None
        return Announcement(phrase=phrase, path=path)

    def announce(self, advice: FssAdvice, *, blocking: bool = True) -> bool:
        """Speak one body's line, honouring enabled, pacing and deduplication.

        Returns whether anything was played.  A caller that ignores the return
        value still behaves correctly: a skipped line is a decision, not an
        error.
        """
        if not self.enabled:
            return False
        announcement = self.announcement(advice)
        if announcement is None:
            return False
        moment = float(self.now())  # type: ignore[operator]
        interval = max(0.0, float(self.settings.narration_min_interval))
        if self._last_spoken and moment - self._last_spoken < interval:
            # Too soon: drop it rather than queue it, so the narration never
            # falls behind the journal it describes.
            return False
        played = self.player.speak(announcement.path, blocking=blocking)
        if played:
            self._spoken.add(
                (advice.body_name.casefold(), advice.verdict, str(advice.signals))
            )
            self._last_spoken = moment
        return played

    @property
    def missing(self) -> tuple[str, ...]:
        """Phrases the bank does not carry, so a gap is never silent."""
        return tuple(sorted(self._missing))

    # -- DSS and the system sweep ---------------------------------------- #

    def dss_announcement(
        self, snapshot: JournalSnapshot | None
    ) -> Announcement | None:
        """The line for a body whose detailed surface scan named its genera.

        Only the body the commander is at is announced: a sweep of the whole
        system would speak once per body, which is the burst this module exists
        to avoid.  A body scanned before the commander arrived is not news.
        """
        if not self.enabled or snapshot is None:
            return None
        body = str(snapshot.body_name or "")
        if not body:
            return None
        system_id = int(snapshot.system_id64 or 0)
        key = (
            f"{system_id}|{_fold(body)}" if system_id else _fold(body)
        )
        if key not in snapshot.dss_genuses:
            return None
        if key in self._dss_spoken:
            return None
        genuses = snapshot.dss_genuses.get(key, ())
        phrase = DSS_CONFIRM_PHRASES[
            "dss_confirmed"
            if any(is_stratum_genus(genus) for genus in genuses)
            else "dss_confirmed_other"
        ]
        path = self.bank.path_for(phrase)
        if path is None:
            self._missing.add(phrase.key)
            return None
        return Announcement(phrase=phrase, path=path)

    def announce_dss(
        self, snapshot: JournalSnapshot | None, *, blocking: bool = True
    ) -> bool:
        """Speak the DSS result once per body."""
        announcement = self.dss_announcement(snapshot)
        if announcement is None:
            return False
        played = self.player.speak(announcement.path, blocking=blocking)
        if played:
            body = str(snapshot.body_name or "")  # type: ignore[union-attr]
            system_id = int(snapshot.system_id64 or 0)  # type: ignore[union-attr]
            self._dss_spoken.add(
                f"{system_id}|{_fold(body)}" if system_id else _fold(body)
            )
            self._last_spoken = float(self.now())  # type: ignore[operator]
        return played

    def sweep_announcement(
        self, snapshot: JournalSnapshot | None, *, recommended: int
    ) -> Announcement | None:
        """The one line for a finished system sweep.

        ``recommended`` is how many bodies passed the advice rule.  The count is
        spoken, not the bodies: an FSS sweep produces its candidates in one
        burst, and reading them out is slower than flying there.
        """
        if not self.enabled:
            return None
        if recommended <= 0:
            key = "system_found_none"
        elif recommended == 1:
            key = "system_found_one"
        else:
            key = "system_found_several"
        phrase = SYSTEM_PHRASES.get(key)
        if phrase is None:
            return None
        path = self.bank.path_for(phrase)
        if path is None:
            self._missing.add(phrase.key)
            return None
        return Announcement(phrase=phrase, path=path)

    def announce_sweep(
        self,
        snapshot: JournalSnapshot | None,
        *,
        recommended: int,
        blocking: bool = True,
    ) -> bool:
        """Speak the sweep summary once per system."""
        if snapshot is None:
            return False
        system = int(snapshot.system_id64 or 0) or _fold(snapshot.system or "")
        if not system or system in self._swept:
            return False
        announcement = self.sweep_announcement(
            snapshot, recommended=recommended
        )
        if announcement is None:
            return False
        played = self.player.speak(announcement.path, blocking=blocking)
        if played:
            self._swept.add(system)
            self._last_spoken = float(self.now())  # type: ignore[operator]
        return played

    def forget_visits(self) -> None:
        """Let every body be announced again, e.g. after a new session."""
        self._spoken.clear()


def narrator_for(settings: Settings) -> Narrator:
    """Build a narrator for the configured voice."""
    return Narrator(settings=settings, bank=load_voice_bank(settings.narration_voice))


__all__ = ["Announcement", "Narrator", "narrator_for", "signal_word"]

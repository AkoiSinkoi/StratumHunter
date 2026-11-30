"""What the narrator says, in words meant to be heard rather than read.

The verdicts live in :mod:`stratum_desktop.arrival_advice` and carry a
``reason`` written for the screen: short, dense, with punctuation that reads
well but sounds clipped.  Speech needs its own text -- same meaning, spoken
form -- so this module is the one place where the two are allowed to differ.

Two rules govern every line here.

**Never stronger than the evidence.**  ``arrival_advice`` says "вероятно", and
the spoken line says "вероятно" too.  A route rule confirmed on three live
DSS scans does not get to become "есть" because it sounds better out loud.

**Never longer than the moment.**  The player is mid-flight.  A line has to
land in about two seconds, so every phrase is one short clause plus, at most,
one qualifier.
"""

from __future__ import annotations

from dataclasses import dataclass

from .arrival_advice import (
    ADVICE_BACTERIA_LIKELY,
    ADVICE_CONTRADICTION,
    ADVICE_MIXED_NO_STRATUM,
    ADVICE_NON_CANDIDATE,
    ADVICE_NO_BIOLOGY,
    ADVICE_STRATUM_BACTERIA,
    ADVICE_STRATUM_LIKELY,
    ADVICE_UNCERTAIN,
    ADVICE_UNKNOWN,
)

#: Signal counts the narrator can pronounce as a word.  Above eight the count
#: is spoken as a number instead; the corpus never showed more than eight.
SIGNAL_WORDS = {
    0: "ноль",
    1: "один",
    2: "два",
    3: "три",
    4: "четыре",
    5: "пять",
    6: "шесть",
    7: "семь",
    8: "восемь",
}


def signal_word(count: int) -> str:
    """A spoken form of a signal count."""
    return SIGNAL_WORDS.get(count, str(count))


@dataclass(frozen=True, slots=True)
class Phrase:
    """One pre-generated line: a key, the text, and the file stem.

    ``stem`` is the audio file name without extension.  It is stable and
    language-neutral so the build tool and the player agree without a table.
    """

    key: str
    text: str

    @property
    def stem(self) -> str:
        return self.key


def _line(key: str, text: str) -> Phrase:
    return Phrase(key=key, text=text)


#: Fixed lines, one per verdict that is worth speaking.
#:
#: ``ADVICE_NO_BIOLOGY`` is deliberately present but *never spoken* by the
#: narrator: a body with no biology is the normal case, and announcing it would
#: bury the finds in noise.  It stays in the bank so the rule is visible here
#: rather than hidden in the narrator.
VERDICT_PHRASES: dict[str, Phrase] = {
    ADVICE_STRATUM_BACTERIA: _line(
        "verdict_stratum_bacteria",
        "Два сигнала. Вероятно, Стратум и Бактерия.",
    ),
    ADVICE_STRATUM_LIKELY: _line(
        "verdict_stratum_likely",
        "Богатый набор. Стратум вероятен.",
    ),
    ADVICE_MIXED_NO_STRATUM: _line(
        "verdict_mixed",
        "Четыре сигнала. Смешанный набор, Стратума нет.",
    ),
    ADVICE_BACTERIA_LIKELY: _line(
        "verdict_bacteria",
        "Вероятно, только Бактерия.",
    ),
    ADVICE_UNCERTAIN: _line(
        "verdict_uncertain",
        # Two short sentences separated by a full stop make the service answer
        # with an empty stream; an em dash speaks the same thing and works.
        "Неопределённо — нужен анализ.",
    ),
    ADVICE_NON_CANDIDATE: _line(
        "verdict_non_candidate",
        "Атмосфера не подходит для Стратума.",
    ),
    ADVICE_CONTRADICTION: _line(
        "verdict_contradiction",
        "Сигналы есть, но атмосферы нет. Проверьте.",
    ),
    ADVICE_UNKNOWN: _line(
        "verdict_unknown",
        "Сигналы не прочитаны.",
    ),
    ADVICE_NO_BIOLOGY: _line(
        "verdict_no_biology",
        "Биологических сигналов нет.",
    ),
}

#: Lines that carry the signal count.  ``signals`` selects one.
SIGNAL_PHRASES: dict[int, Phrase] = {
    1: _line("signals_1", "Один биологический сигнал."),
    2: _line("signals_2", "Два биологических сигнала."),
    3: _line("signals_3", "Три биологических сигнала."),
    4: _line("signals_4", "Четыре биологических сигнала."),
    5: _line("signals_5", "Пять биологических сигналов."),
    6: _line("signals_6", "Шесть биологических сигналов."),
    7: _line("signals_7", "Семь биологических сигналов."),
    8: _line("signals_8", "Восемь биологических сигналов."),
}

#: Spoken when a DSS reveals the genus list.
DSS_PHRASES: dict[str, Phrase] = {
    "dss_stratum": _line("dss_stratum", "В списке родов есть Стратум."),
    "dss_no_stratum": _line("dss_no_stratum", "Стратума в списке нет."),
}

#: Spoken on a completed organic analysis: this is the only certain find.
CONFIRM_PHRASES: dict[str, Phrase] = {
    "confirm_target": _line(
        "confirm_target", "Подтверждён Стратум Тектоникас."
    ),
    "confirm_other": _line("confirm_other", "Проанализирован другой вид."),
}

#: Spoken when several bodies arrive at once, instead of one line per body.
BATCH_PHRASES: dict[str, Phrase] = {
    "batch_many": _line("batch_many", "Несколько тел с биологией."),
}

#: Spoken once per system, not once per body.
#:
#: A single FSS sweep emits every ``FSSBodySignals`` record within a second or
#: two.  Announcing each body separately is what made the narrator unusable in
#: a busy system, so the sweep gets one summary line and the details go to the
#: overlay instead of the speaker.
SYSTEM_PHRASES: dict[str, Phrase] = {
    "system_scan_done": _line(
        "system_scan_done", "Сканирование системы завершено."
    ),
    "system_found_one": _line(
        "system_found_one", "Обнаружено одно тело с рекомендуемыми сигнатурами."
    ),
    "system_found_several": _line(
        "system_found_several",
        "Обнаружено несколько тел с рекомендуемыми сигнатурами!",
    ),
    "system_found_none": _line(
        "system_found_none", "Тел с рекомендуемыми сигнатурами нет."
    ),
}

#: Spoken when a DSS confirms the target genus on the body being scanned.
#:
#: This is the strongest statement the app can make before a sample is taken:
#: the genus list comes from the detailed surface scan, not from a guess.  The
#: wording still says "подтверждён" about the *scan*, never about a find the
#: commander has not made yet.
DSS_CONFIRM_PHRASES: dict[str, Phrase] = {
    "dss_confirmed": _line(
        "dss_confirmed", "Сканирование DSS завершено. Стратум подтверждён!"
    ),
    "dss_confirmed_other": _line(
        "dss_confirmed_other", "Сканирование DSS завершено. Стратума нет."
    ),
}


def all_phrases() -> list[Phrase]:
    """Every line the build tool has to generate, without duplicates."""
    seen: dict[str, Phrase] = {}
    for group in (
        VERDICT_PHRASES,
        SIGNAL_PHRASES,
        DSS_PHRASES,
        CONFIRM_PHRASES,
        BATCH_PHRASES,
        SYSTEM_PHRASES,
        DSS_CONFIRM_PHRASES,
    ):
        for phrase in group.values():
            seen.setdefault(phrase.key, phrase)
    return [seen[key] for key in sorted(seen)]


def phrase_for_verdict(verdict: str) -> Phrase | None:
    """The spoken line for a verdict, or ``None`` when it must stay silent."""
    return VERDICT_PHRASES.get(verdict)


__all__ = [
    "DSS_PHRASES",
    "DSS_CONFIRM_PHRASES",
    "CONFIRM_PHRASES",
    "BATCH_PHRASES",
    "SYSTEM_PHRASES",
    "Phrase",
    "SIGNAL_PHRASES",
    "SIGNAL_WORDS",
    "VERDICT_PHRASES",
    "all_phrases",
    "phrase_for_verdict",
    "signal_word",
]

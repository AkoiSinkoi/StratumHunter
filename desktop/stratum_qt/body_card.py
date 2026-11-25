"""The Qt body card: the branches a planet satisfies and why.

The window mirrors :class:`stratum_desktop.body_card.BodyCardWindow`.  It reads
one body against the rule pack and shows the factors behind the model's
percentage; it never edits the route.  The card is non-modal so the tables stay
usable while it is open.
"""

from __future__ import annotations

from collections.abc import Sequence
from typing import Callable

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QComboBox,
    QDialog,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from stratum_desktop.explain import BranchVerdict, Explanation, Factor, explain_body
from stratum_desktop.labeling import (
    LABEL_CENSORED,
    LABEL_NEGATIVE,
    LABEL_POSITIVE,
    BodyLabel,
)
from stratum_desktop.planner import PlanetPick
from stratum_desktop.rules import RulePack, VariantRule

from .models import Column, DataTable
from .theme import DISPLAY, PALETTE
from .widgets import GlassCard

FACTOR_COLUMNS: list[Column] = [
    Column("Ветка", 150),
    Column("Условие", 120),
    Column("Тело", 120),
    Column("Окно", 250),
    Column("Итог", 150),
]

_TIER_TITLES = {"high": "высокий", "standard": "обычный"}
_LABEL_TITLES = {
    LABEL_POSITIVE: "положительная",
    LABEL_NEGATIVE: "отрицательная",
    LABEL_CENSORED: "не проверено",
}
_SOURCE_TITLES = {"journal": "журнал", "manual": "вручную", "plan": "план"}


class BodyCardDialog(QDialog):
    """A non-modal card for the planets on the route."""

    def __init__(
        self,
        parent: QWidget | None = None,
        *,
        pack: RulePack,
        picks: Sequence[PlanetPick],
        selected: PlanetPick | None = None,
        include_optional: bool = False,
        label_for: Callable[[PlanetPick], BodyLabel | None] | None = None,
    ) -> None:
        super().__init__(parent)
        if not picks:
            raise ValueError("карточка тела требует хотя бы одну планету")
        self._pack = pack
        self._picks = tuple(picks)
        self._include_optional = bool(include_optional)
        self._label_for = label_for
        self._index = self._index_of(selected) if selected is not None else 0
        self.explanation: Explanation | None = None
        self.factor_rows: list[list[str]] = []
        self._warn_rows: set[int] = set()

        self.setWindowTitle("Stratum Hunter — карточка тела")
        self.setModal(False)
        self.resize(980, 700)
        self.setMinimumSize(760, 560)
        self.setStyleSheet(f"QDialog {{ background: {PALETTE.window_bg}; }}")
        self._build()
        self._refresh()

    # -- public ---------------------------------------------------------- #

    def select(self, index: int) -> None:
        if not 0 <= index < len(self._picks):
            return
        self._index = index
        self.pick_box.blockSignals(True)
        self.pick_box.setCurrentIndex(index)
        self.pick_box.blockSignals(False)
        self._refresh()

    def select_pick(self, pick: PlanetPick) -> None:
        self.select(self._index_of(pick))

    def set_include_optional(self, enabled: bool) -> None:
        """Include or hide the optional branches without reopening the card."""
        self._include_optional = bool(enabled)
        self._refresh()

    # -- layout ---------------------------------------------------------- #

    def _build(self) -> None:
        outer = QVBoxLayout(self)
        outer.setContentsMargins(18, 16, 18, 16)
        outer.setSpacing(10)

        heading = QHBoxLayout()
        title = QLabel("КАРТОЧКА ТЕЛА")
        title.setStyleSheet(
            f"color: {PALETTE.accent_fg}; font-family: '{DISPLAY}'; "
            "font-size: 13pt; font-weight: 700;"
        )
        heading.addWidget(title)
        heading.addStretch(1)
        self.provenance = QLabel("")
        self.provenance.setObjectName("Muted")
        self.provenance.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
        self.provenance.setWordWrap(True)
        heading.addWidget(self.provenance, stretch=1)
        outer.addLayout(heading)

        self.name_label = QLabel("")
        self.name_label.setStyleSheet(
            f"color: {PALETTE.text_fg}; font-family: '{DISPLAY}'; "
            "font-size: 18pt; font-weight: 700;"
        )
        outer.addWidget(self.name_label)

        self.subtitle = QLabel("")
        self.subtitle.setObjectName("Muted")
        self.subtitle.setWordWrap(True)
        outer.addWidget(self.subtitle)

        picker = QHBoxLayout()
        picker.setSpacing(8)
        picker_label = QLabel("Планета:")
        picker_label.setObjectName("Muted")
        picker.addWidget(picker_label)
        self.pick_box = QComboBox()
        self.pick_box.setMinimumWidth(440)
        self.pick_box.addItems([_pick_label(pick) for pick in self._picks])
        self.pick_box.setCurrentIndex(self._index)
        self.pick_box.currentIndexChanged.connect(self.select)
        picker.addWidget(self.pick_box, stretch=2)
        hint = QLabel(
            "Двойной щелчок по планете в таблице тоже открывает карточку."
        )
        hint.setObjectName("Muted")
        hint.setWordWrap(True)
        picker.addWidget(hint, stretch=1)
        outer.addLayout(picker)

        self.card = GlassCard()
        self.card.add_header("Ветки и факторы")
        note = QLabel(
            "Проверены атмосфера, тип тела, T, g, P и вулканизм. "
            "Процент считает модель; ветки — правила SrvSurvey."
        )
        note.setObjectName("Muted")
        note.setWordWrap(True)
        self.card.body.addWidget(note)

        self.status_label = QLabel("")
        self.status_label.setWordWrap(True)
        self.card.body.addWidget(self.status_label)

        self.evidence_label = QLabel("")
        self.evidence_label.setObjectName("Muted")
        self.evidence_label.setWordWrap(True)
        self.card.body.addWidget(self.evidence_label)

        self.factors = DataTable()
        self.factors.setMinimumHeight(230)
        self.factors.setMaximumHeight(360)
        self.factors.set_spec(FACTOR_COLUMNS, [])
        self.card.body.addWidget(self.factors, stretch=1)

        self.matched_label = QLabel("")
        self.matched_label.setWordWrap(True)
        self.matched_label.setStyleSheet(
            f"color: {PALETTE.text_fg}; font-family: '{DISPLAY}'; "
            "font-size: 9pt; font-weight: 700;"
        )
        self.card.body.addWidget(self.matched_label)

        self.rejected_label = QLabel("")
        self.rejected_label.setWordWrap(True)
        self.rejected_label.setStyleSheet(
            f"color: {PALETTE.status_off_fg}; font-size: 9pt;"
        )
        self.card.body.addWidget(self.rejected_label)

        self.unverified_label = QLabel("")
        self.unverified_label.setObjectName("Muted")
        self.unverified_label.setWordWrap(True)
        self.card.body.addWidget(self.unverified_label)

        outer.addWidget(self.card, stretch=1)

        footer = QHBoxLayout()
        self.footer_provenance = QLabel("")
        self.footer_provenance.setObjectName("Muted")
        self.footer_provenance.setWordWrap(True)
        footer.addWidget(self.footer_provenance, stretch=1)
        close = QPushButton("Закрыть")
        close.clicked.connect(self.close)
        footer.addWidget(close)
        outer.addLayout(footer)

    # -- data ------------------------------------------------------------ #

    def _refresh(self) -> None:
        pick = self._picks[self._index]
        explanation = explain_body(
            pick.body, self._pack, include_optional=self._include_optional
        )
        self.explanation = explanation

        self.name_label.setText(pick.body.name or "Без имени")
        self.subtitle.setText(
            f"{pick.system.name} · #{pick.rank} в топ-10 · "
            f"вероятность {pick.probability:.0%} · "
            f"класс {_TIER_TITLES.get(pick.tier, '—')} · "
            f"атмосфера {explanation.atmosphere or '—'}"
        )
        provenance = (
            f"{explanation.pack_title} · версия {explanation.pack_version} · "
            f"{explanation.source_name}, проверено {explanation.reviewed}."
        )
        self.provenance.setText(provenance)
        self.footer_provenance.setText(provenance)
        self._refresh_label(pick)

        self.factor_rows, self._warn_rows = _rows(explanation)
        self.factors.set_spec(
            FACTOR_COLUMNS,
            self.factor_rows,
            warn_rows=self._warn_rows,
        )
        self.factors.stretch_section(3)

        self.matched_label.setText(_matched_text(explanation))
        rejected = _rejected_text(explanation)
        self.rejected_label.setText(rejected)
        self.rejected_label.setVisible(bool(rejected))
        unverified = " ".join(explanation.unverified)
        self.unverified_label.setText(unverified)
        self.unverified_label.setVisible(bool(unverified))

    def _refresh_label(self, pick: PlanetPick) -> None:
        """Show what the journal already knows about this body, if anything."""
        label = self._label_for(pick) if self._label_for is not None else None
        if label is None:
            self.status_label.setText(
                "Метка журнала: нет наблюдений — тело ещё не проверялось."
            )
            self.status_label.setStyleSheet(
                f"color: {PALETTE.muted_fg}; font-family: '{DISPLAY}'; "
                "font-size: 9pt; font-weight: 700;"
            )
            self.evidence_label.clear()
            self.evidence_label.setVisible(False)
            return

        title = _LABEL_TITLES.get(label.label, "пока неизвестна")
        source = _SOURCE_TITLES.get(label.source, label.source or "—")
        text = f"Метка журнала: {title} ({source})"
        if label.reason:
            text += f" · {label.reason}"
        if label.label_version:
            text += f" · v{label.label_version}"
        self.status_label.setText(text)

        if label.label == LABEL_POSITIVE:
            colour = PALETTE.accent_fg
        elif label.label == LABEL_NEGATIVE:
            colour = PALETTE.status_off_fg
        else:
            colour = PALETTE.muted_fg
        self.status_label.setStyleSheet(
            f"color: {colour}; font-family: '{DISPLAY}'; "
            "font-size: 9pt; font-weight: 700;"
        )

        evidence = "; ".join(item for item in label.evidence if item)
        self.evidence_label.setText(
            f"Доказательства: {evidence}" if evidence else ""
        )
        self.evidence_label.setVisible(bool(evidence))

    def _index_of(self, pick: PlanetPick) -> int:
        for index, item in enumerate(self._picks):
            if item.rank == pick.rank and item.body.id64 == pick.body.id64:
                return index
        return 0


def _rows(explanation: Explanation) -> tuple[list[list[str]], set[int]]:
    shown: tuple[BranchVerdict, ...] = explanation.matched + explanation.possible
    if not shown and explanation.rejected:
        # When nothing fits, the closest branch is the useful one: it shows how
        # far the body is, not just that the route said no.
        shown = (min(explanation.rejected, key=lambda item: len(item.misses)),)

    rows: list[list[str]] = []
    warn: set[int] = set()
    for verdict in shown:
        for position, factor in enumerate(verdict.factors):
            if factor.failed:
                warn.add(len(rows))
            rows.append(
                [
                    _branch_title(verdict.rule) if position == 0 else "",
                    factor.title,
                    factor.actual,
                    factor.window,
                    _verdict_text(factor),
                ]
            )
    return rows, warn


def _branch_title(rule: VariantRule) -> str:
    """The short half of ``Stratum Tectonicas — Ammonia`` for a narrow column."""
    if "—" in rule.variant:
        return rule.variant.rsplit("—", 1)[-1].strip()
    return rule.variant


def _pick_label(pick: PlanetPick) -> str:
    return f"#{pick.rank} · {pick.body.name} — {pick.system.name}"


def _verdict_text(factor: Factor) -> str:
    if factor.ok:
        return "да"
    if factor.failed:
        return f"нет — {factor.comment}" if factor.comment else "нет"
    return (
        f"не проверено — {factor.comment}"
        if factor.comment
        else "не проверено"
    )


def _hits(rule: VariantRule) -> str:
    if rule.hits is None:
        return ""
    return f" ({rule.hits:,} находок)".replace(",", " ")


def _matched_text(explanation: Explanation) -> str:
    if explanation.matched:
        return "Подходит: " + "; ".join(
            f"{verdict.rule.variant}{_hits(verdict.rule)}"
            for verdict in explanation.matched
        )
    if explanation.possible:
        return "Мало данных: " + "; ".join(
            f"{verdict.rule.variant} — не хватает "
            + ", ".join(factor.title.lower() for factor in verdict.missing)
            for verdict in explanation.possible
        )
    return "Совпавших веток нет."


def _rejected_text(explanation: Explanation) -> str:
    reasons: list[str] = []
    for verdict in explanation.rejected:
        misses = "; ".join(
            f"{factor.title.lower()} {factor.comment}"
            if factor.comment
            else f"{factor.title.lower()}: {factor.actual}"
            for factor in verdict.misses
        )
        reasons.append(f"{_branch_title(verdict.rule)}: {misses}")
    if not reasons:
        return ""
    return "Не прошли: " + " · ".join(reasons)


__all__ = ["BodyCardDialog", "FACTOR_COLUMNS"]

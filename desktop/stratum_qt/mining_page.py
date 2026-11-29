"""The Mining page: where to dig, in two honest modes.

**Кольца.** Spansh names the minerals it knows for each ring, so this mode can
say "in Soontill 5 A Ring there is Monazite" before the commander flies there.
Measured on 381 journals (368 MB): all 1 184 Monazite finds came from
``MetalRich`` rings, Platinum from ``Metalic``, Musgravite from ``Rocky``.

**Поверхность.** The catalogue only counts planetary mining locations per body;
it never says which mineral sits in them.  This mode therefore shows the count
and says plainly that the composition is unknown until the commander lands.  It
does not pretend to predict what cannot be known.
"""

from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QHBoxLayout, QLineEdit, QVBoxLayout, QWidget

from stratum_desktop.mining import (
    MINERAL_TITLES,
    RING_CLASSES,
    TARGET_MINERALS,
    RingHit,
    SurfaceHit,
    cluster_hint,
    mineral_title,
    ring_yield,
)

from .chrome import SegmentedControl
from .forms import action_row, body_text, field, note, pair, primary_button
from .job_page import JobPage
from .models import Column, DataTable
from .page_shell import PageScroll
from .runtime import MiningOutcome, StratumRuntime
from .widgets import GlassCard, NO_DATA, StatTile

#: The three minerals this page exists for, plus "any".
_MINERAL_LABELS: list[str] = ["Все минералы", *(
    mineral_title(name) for name in TARGET_MINERALS
)]
_LABEL_TO_MINERAL: dict[str, str] = {
    mineral_title(name): name for name in TARGET_MINERALS
}
#: Display order of the ring classes plus "any".
_CLASS_LABELS: list[str] = ["Любой класс", *RING_CLASSES]

RING_COLUMNS: list[Column] = [
    Column("Система", 190),
    Column("Тело", 150),
    Column("Кольцо", 175),
    Column("Класс", 92, Qt.AlignCenter),
    Column("Минералы", 260),
    Column("Прибытие, св. с", 100, Qt.AlignCenter),
    Column("От старта, св. лет", 120, Qt.AlignCenter),
]

SURFACE_COLUMNS: list[Column] = [
    Column("Система", 190),
    Column("Тело", 170),
    Column("Подтип", 165),
    Column("Точек добычи", 100, Qt.AlignCenter),
    Column("Прибытие, св. с", 100, Qt.AlignCenter),
    Column("От старта, св. лет", 120, Qt.AlignCenter),
]

#: Limpet cost per core, by ring.  The last column is what the commander is
#: actually paying: readings spent for every core found.
CORE_COLUMNS: list[Column] = [
    Column("Кольцо", 300),
    Column("Замеров", 100, Qt.AlignCenter),
    Column("Ядер", 90, Qt.AlignCenter),
    Column("Дронов на ядро", 130, Qt.AlignCenter),
]


def _number(value: float | None, digits: int = 0) -> str:
    return "—" if value is None else f"{value:.{digits}f}"


def _ring_row(hit: RingHit) -> list[str]:
    return [
        hit.system_name,
        hit.body_name,
        hit.ring_name,
        hit.ring_class or "—",
        hit.mineral_text(),
        _number(hit.distance_to_arrival),
        _number(hit.distance_from_start),
    ]


def _surface_row(hit: SurfaceHit) -> list[str]:
    return [
        hit.system_name,
        hit.body_name,
        hit.body_subtype or "—",
        str(hit.locations),
        _number(hit.distance_to_arrival),
        _number(hit.distance_from_start),
    ]


def _core_row(row: tuple[str, int, int, int]) -> list[str]:
    """One ring: readings spent and cores found, then the cost per core."""
    name, readings, cores, cost = row
    return [
        name,
        str(readings),
        str(cores),
        str(cost) if cost else "—",
    ]


class MiningPage(JobPage):
    """Поиск колец с известным составом и тел с точками добычи."""

    def __init__(
        self,
        runtime: StratumRuntime,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(runtime, parent, initial_status="Поиск не выполнялся")
        self._report = None
        self._rings: list[RingHit] = []
        self._surface: list[SurfaceHit] = []
        self._mode = "rings"

        shell = PageScroll(self)
        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.addWidget(shell)
        self.shell = shell

        shell.add_left(self._build_form())
        shell.add_right(self._build_totals())
        shell.add_right(self._build_detail())
        shell.add_full(self._build_cores())
        shell.add_full(self._build_results())
        shell.seal()

        settings = runtime.settings
        self.start_edit.setText(settings.terraform_start_system)
        self.radius_edit.setText("40")

        self._bind_job(
            ready=runtime.mining_ready,
            failed=runtime.mining_failed,
            cancelled=runtime.mining_cancelled,
            progress=runtime.mining_progress,
            busy=runtime.busy_changed,
        )
        self._apply_mode()
        self.refresh_cores()

    # ----------------------------------------------------------------- build

    def _build_form(self) -> GlassCard:
        card = GlassCard()
        card.add_header("Где добывать")

        self.mode_control = SegmentedControl(["Кольца", "Поверхность"])
        self.mode_control.changed.connect(self._mode_changed)

        self.start_edit = QLineEdit()
        self.start_edit.setPlaceholderText("Стартовая система")
        self.radius_edit = QLineEdit()
        self.radius_edit.setAlignment(Qt.AlignRight)
        self.class_select = _combo(_CLASS_LABELS)
        self.mineral_select = _combo(_MINERAL_LABELS)
        self.known_only = _checkbox("Только кольца с известным составом", True)

        card.body.addWidget(field("Режим", self.mode_control))
        card.body.addWidget(field("Стартовая система", self.start_edit))
        card.body.addWidget(
            pair(
                field("Радиус поиска", self.radius_edit, suffix="св. лет"),
                field("Класс кольца", self.class_select),
            )
        )
        card.body.addWidget(field("Минерал", self.mineral_select))
        card.body.addWidget(self.known_only)

        self.explainer = note("")
        card.body.addWidget(self.explainer)

        self.search_button = primary_button("Искать")
        card.body.addWidget(action_row(self.search_button, self.cancel_button))
        card.body.addWidget(self.progress)
        card.body.addWidget(self.status)

        self.search_button.clicked.connect(self._search)
        self.start_edit.returnPressed.connect(self._search)
        self.radius_edit.returnPressed.connect(self._search)
        return card

    def _build_totals(self) -> GlassCard:
        card = GlassCard()
        card.add_header("Итог")
        self.found_tile = StatTile("Найдено", NO_DATA)
        self.systems_tile = StatTile("Проверено систем", NO_DATA)
        self.with_rings_tile = StatTile("С кольцами", NO_DATA)
        card.body.addWidget(self.found_tile)
        card.body.addWidget(self.systems_tile)
        card.body.addWidget(self.with_rings_tile)
        self.totals_note = body_text("Поиск не выполнялся")
        card.body.addWidget(self.totals_note)
        return card

    def _build_detail(self) -> GlassCard:
        card = GlassCard()
        card.add_header("Подробности")
        self.detail = body_text(
            "Выберите строку в таблице, чтобы увидеть подробности."
        )
        card.body.addWidget(self.detail)
        return card

    def _build_results(self) -> GlassCard:
        card = GlassCard()
        card.add_header("Результаты")
        self.table = DataTable()
        self.table.setMinimumHeight(340)
        self.table.set_spec(RING_COLUMNS, [])
        card.body.addWidget(self.table)
        self.empty = note("Ничего не найдено. Измените радиус или фильтры.")
        card.body.addWidget(self.empty)
        self.table.clicked.connect(self._select_row)
        return card

    def _build_cores(self) -> GlassCard:
        """Cores: what the commander's own limpets already proved.

        The game reveals a core only after the limpet lands, so this card does
        not predict anything.  It reports two measurements: the rate at which
        cores follow cores in the journals on record, and the limpet cost per
        core for each ring.  The wording says "по вашим журналам" throughout,
        because the number is this commander's, not a rule of the game.
        """
        card = GlassCard()
        card.add_header("Ядра: по вашим журналам")
        self.core_tile = StatTile("Замеров дроном", NO_DATA)
        self.cores_tile = StatTile("Найдено ядер", NO_DATA)
        self.cost_tile = StatTile("Дронов на ядро", NO_DATA)
        row = QHBoxLayout()
        row.setSpacing(18)
        for tile in (self.core_tile, self.cores_tile, self.cost_tile):
            row.addWidget(tile)
        card.body.addLayout(row)
        self.core_hint = body_text("Замеров дроном ещё нет.")
        card.body.addWidget(self.core_hint)
        self.core_table = DataTable()
        self.core_table.setMinimumHeight(150)
        self.core_table.set_spec(CORE_COLUMNS, [])
        card.body.addWidget(self.core_table)
        self.core_empty = note(
            "Пока нет замеров дроном: ядро и состав игра пишет только после "
            "запуска геологоразведчика."
        )
        card.body.addWidget(self.core_empty)
        return card

    def refresh_cores(self) -> None:
        """Rebuild the core card from the journal snapshot the runtime holds."""
        snapshot = getattr(self._runtime, "journal_snapshot", None)
        prospects = tuple(getattr(snapshot, "prospects", ()) or ())
        hint = cluster_hint(prospects)
        rows = ring_yield(prospects)

        self.core_tile.set_value(str(hint.readings) if hint.readings else NO_DATA)
        self.cores_tile.set_value(str(hint.cores) if hint.readings else NO_DATA)
        cost = ""
        if hint.cores:
            cost = f"{hint.readings / hint.cores:.1f}"
        self.cost_tile.set_value(cost or NO_DATA)
        self.core_hint.setText(hint.text())
        self.core_table.set_spec(CORE_COLUMNS, [_core_row(row) for row in rows])
        self.core_empty.setVisible(not rows)

    # ----------------------------------------------------------------- mode

    def _mode_changed(self, index: int) -> None:
        self._mode = "surface" if index == 1 else "rings"
        self._apply_mode()

    def _apply_mode(self) -> None:
        rings = self._mode == "rings"
        self.class_select.setEnabled(rings)
        self.mineral_select.setEnabled(rings)
        self.known_only.setEnabled(rings)
        if rings:
            self.explainer.setText(
                "Spansh называет минералы, которые знает для каждого кольца. "
                "Из 1 184 находок Монацита в живых журналах все пришлись на "
                "кольца MetalRich. Пустой состав означает «никто не публиковал», "
                "а не «кольцо пустое»."
            )
            self.table.set_spec(RING_COLUMNS, [])
        else:
            self.explainer.setText(
                "Каталог считает точки поверхностной добычи, но не знает, какой "
                "минерал в них. Состав становится известен только после посадки "
                "и сбора — ни Spansh, ни EDDN его не публикуют."
            )
            self.table.set_spec(SURFACE_COLUMNS, [])

    # -------------------------------------------------------------- actions

    def _search(self) -> None:
        start = self.start_edit.text().strip()
        if not start:
            self.notified.emit("Укажите стартовую систему")
            return
        try:
            radius = float(self.radius_edit.text().replace(",", "."))
        except ValueError:
            self.notified.emit("Радиус поиска должен быть числом больше нуля")
            return
        if radius <= 0:
            self.notified.emit("Радиус поиска должен быть числом больше нуля")
            return

        ring_class = ""
        if self._mode == "rings":
            label = self.class_select.currentText()
            ring_class = "" if label == _CLASS_LABELS[0] else label
        minerals: tuple[str, ...] = ()
        if self._mode == "rings":
            chosen = self.mineral_select.currentText()
            mineral = _LABEL_TO_MINERAL.get(chosen)
            if mineral:
                minerals = (mineral,)

        self._begin_job()
        if not self._runtime.start_mining(
            start,
            radius,
            mode=self._mode,
            ring_class=ring_class,
            minerals=minerals,
            require_known=self.known_only.isChecked(),
        ):
            self._job_declined()

    def job_primary(self):
        return self.search_button

    def job_controls(self) -> tuple[QWidget, ...]:
        return (
            self.start_edit,
            self.radius_edit,
            self.class_select,
            self.mineral_select,
            self.known_only,
            self.mode_control,
        )

    # ---------------------------------------------------------------- state

    @property
    def report(self):
        return self._report

    def _on_ready(self, outcome: MiningOutcome) -> None:
        """Runtime finished: adopt the outcome and say what came back."""
        self.apply(outcome)
        total = len(self._rings) + len(self._surface)
        if total == 0:
            self.notified.emit("Ничего не найдено")
        else:
            self.notified.emit(f"Найдено: {total}")

    def apply(self, outcome: MiningOutcome) -> None:
        """Adopt a finished search."""
        self._report = outcome.report
        report = outcome.report
        if outcome.mode == "surface":
            self._surface = list(report.surface)
            self._rings = []
            self.table.set_spec(
                SURFACE_COLUMNS, [_surface_row(hit) for hit in self._surface]
            )
            self.found_tile.set_value(str(len(self._surface)))
            self.with_rings_tile.set_caption("С точками")
        else:
            self._rings = list(report.rings)
            self._surface = []
            self.table.set_spec(
                RING_COLUMNS, [_ring_row(hit) for hit in self._rings]
            )
            self.found_tile.set_value(str(len(self._rings)))
            self.with_rings_tile.set_caption("С кольцами")
        self.systems_tile.set_value(str(report.systems_checked))
        self.with_rings_tile.set_value(str(report.systems_with_rings))

        lines = [f"Центр: {outcome.centre}", *report.notes]
        self.totals_note.setText(" · ".join(lines) if lines else "")
        self.status.setText(
            f"Найдено: {len(self._rings) + len(self._surface)}"
        )
        self.empty.setVisible(not self._rings and not self._surface)

    def _select_row(self, index) -> None:
        row = index.row()
        if self._mode == "surface":
            if not 0 <= row < len(self._surface):
                return
            hit = self._surface[row]
            self.detail.setText(
                f"{hit.body_name} — {hit.system_name}\n"
                f"Подтип: {hit.body_subtype or '—'}\n"
                f"Точек добычи: {hit.locations}\n"
                f"Прибытие: {_number(hit.distance_to_arrival)} св. с\n"
                f"От старта: {_number(hit.distance_from_start)} св. лет\n\n"
                "Каталог не знает, какие минералы в этих точках: это видно "
                "только после посадки и сбора."
            )
            return
        if not 0 <= row < len(self._rings):
            return
        hit = self._rings[row]
        self.detail.setText(
            f"{hit.ring_name} — {hit.system_name}\n"
            f"Тело: {hit.body_name} ({hit.body_subtype or '—'})\n"
            f"Класс кольца: {hit.ring_class or '—'}\n"
            f"Минералы: {hit.mineral_text()}\n"
            f"Прибытие: {_number(hit.distance_to_arrival)} св. с\n"
            f"От старта: {_number(hit.distance_from_start)} св. лет"
        )

    def theme_state(self) -> dict[str, object]:
        return {
            "rows": len(self._rings) + len(self._surface),
            "mode": self._mode,
            "status": self.status.text(),
        }


def _combo(items) -> "QComboBox":
    from PySide6.QtWidgets import QComboBox

    box = QComboBox()
    box.addItems(list(items))
    return box


def _checkbox(text: str, checked: bool = False):
    from PySide6.QtWidgets import QCheckBox

    box = QCheckBox(text)
    box.setChecked(checked)
    return box


def _title(name: str) -> str:
    return MINERAL_TITLES.get(name, name)


__all__ = ["MiningPage"]

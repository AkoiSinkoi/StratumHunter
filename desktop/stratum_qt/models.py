"""Qt table models for the systems and top-planets views."""

from __future__ import annotations

from dataclasses import dataclass

from PySide6.QtCore import QAbstractTableModel, QModelIndex, Qt
from PySide6.QtGui import QColor, QFont
from PySide6.QtWidgets import QAbstractItemView, QHeaderView, QTableView

from stratum_desktop.planner import PlanetPick, RoutePlan, SystemCandidates

from .data import RouteSnapshot
from .theme import DISPLAY, PALETTE


@dataclass(frozen=True)
class Column:
    title: str
    width: int
    align: Qt.AlignmentFlag = Qt.AlignLeft | Qt.AlignVCenter


class TableModel(QAbstractTableModel):
    def __init__(
        self,
        columns: list[Column],
        rows: list[list[str]] | None = None,
        *,
        editable_columns: set[int] | None = None,
        accent_columns: set[int] | None = None,
        warn_rows: set[int] | None = None,
        parent=None,
    ) -> None:
        super().__init__(parent)
        self.columns = columns
        self.rows = rows or []
        self.editable_columns = editable_columns or set()
        self.accent_columns = accent_columns or set()
        self.warn_rows = warn_rows or set()

    def rowCount(self, parent: QModelIndex = QModelIndex()) -> int:  # noqa: N802
        return 0 if parent.isValid() else len(self.rows)

    def columnCount(self, parent: QModelIndex = QModelIndex()) -> int:  # noqa: N802
        return 0 if parent.isValid() else len(self.columns)

    def data(self, index: QModelIndex, role: int = Qt.DisplayRole):  # noqa: ANN201
        if not index.isValid():
            return None
        if role == Qt.DisplayRole:
            return self.rows[index.row()][index.column()]
        if role == Qt.TextAlignmentRole:
            return int(self.columns[index.column()].align)
        if role == Qt.ForegroundRole and index.column() in self.accent_columns:
            return QColor(PALETTE.accent_fg)
        if role == Qt.ForegroundRole and index.row() in self.warn_rows:
            return QColor(PALETTE.status_off_fg)
        if role == Qt.FontRole and index.column() in self.accent_columns:
            font = QFont(DISPLAY, 9)
            font.setBold(True)
            return font
        return None

    def headerData(self, section: int, orientation: Qt.Orientation, role: int = Qt.DisplayRole):  # noqa: N802, ANN201
        if orientation != Qt.Horizontal or role != Qt.DisplayRole:
            return None
        return self.columns[section].title

    def flags(self, index: QModelIndex) -> Qt.ItemFlags:
        flags = super().flags(index)
        if index.column() in self.editable_columns:
            flags |= Qt.ItemIsEditable
        return flags

    def setData(self, index: QModelIndex, value, role: int = Qt.EditRole) -> bool:  # noqa: N802
        if not index.isValid() or role != Qt.EditRole:
            return False
        if index.column() not in self.editable_columns:
            return False
        text = str(value).strip()
        self.rows[index.row()][index.column()] = text
        self.dataChanged.emit(index, index, [Qt.DisplayRole, Qt.EditRole])
        return True

    def set_rows(
        self,
        rows: list[list[str]],
        *,
        accent_columns: set[int] | None = None,
        warn_rows: set[int] | None = None,
    ) -> None:
        """Replace the rows in place so a refresh keeps the same model.

        Refresh paths call this instead of a second :meth:`DataTable.set_spec`:
        the view keeps its model, column widths and delegates, and the
        editable column is not torn down on every recalculation.
        """
        if accent_columns is not None:
            self.accent_columns = set(accent_columns)
        if warn_rows is not None:
            self.warn_rows = set(warn_rows)
        self.beginResetModel()
        self.rows = rows
        self.endResetModel()


class DataTable(QTableView):
    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self.setShowGrid(False)
        self.setAlternatingRowColors(True)
        self.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.setSelectionMode(QAbstractItemView.SingleSelection)
        self.setEditTriggers(QAbstractItemView.DoubleClicked | QAbstractItemView.EditKeyPressed)
        self.setWordWrap(False)
        self.setSortingEnabled(False)
        self.setHorizontalScrollMode(QAbstractItemView.ScrollPerPixel)
        self.setVerticalScrollMode(QAbstractItemView.ScrollPerPixel)
        self.verticalHeader().setVisible(False)
        self.verticalHeader().setDefaultSectionSize(29)
        self.horizontalHeader().setFixedHeight(33)
        self.horizontalHeader().setStretchLastSection(False)
        self.horizontalHeader().setSectionResizeMode(QHeaderView.Interactive)
        self.horizontalHeader().setHighlightSections(False)
        self.setFocusPolicy(Qt.StrongFocus)
        self.viewport().setAutoFillBackground(False)
        self.viewport().setStyleSheet("background: transparent;")

    def stretch_all(self) -> None:
        """Share the width between every column (small tables)."""
        self.horizontalHeader().setSectionResizeMode(QHeaderView.Stretch)

    def stretch_section(self, section: int) -> None:
        """Let one column absorb the width left by the fixed ones."""
        self.horizontalHeader().setSectionResizeMode(
            section, QHeaderView.Stretch
        )

    def set_spec(self, columns: list[Column], rows: list[list[str]], **kwargs) -> TableModel:
        """Build the model once, at construction time."""
        old = self.model()
        model = TableModel(columns, rows, parent=self, **kwargs)
        self.setModel(model)
        for index, column in enumerate(columns):
            self.setColumnWidth(index, column.width)
        if old is not None:
            old.deleteLater()
        return model

    def set_rows(
        self,
        rows: list[list[str]],
        *,
        accent_columns: set[int] | None = None,
        warn_rows: set[int] | None = None,
    ) -> TableModel:
        """Refresh the rows of the model built by :meth:`set_spec`."""
        model = self.model()
        if not isinstance(model, TableModel):
            raise RuntimeError(
                "DataTable.set_rows() needs the model created by set_spec()"
            )
        model.set_rows(rows, accent_columns=accent_columns, warn_rows=warn_rows)
        return model


# --------------------------------------------------------------------------- #
# Row builders
# --------------------------------------------------------------------------- #

SYSTEM_COLUMNS: list[Column] = [
    Column("№", 40, Qt.AlignCenter),
    Column("Система", 190),
    Column("От старта, св. лет", 120, Qt.AlignCenter),
    Column("Прыжков", 78, Qt.AlignCenter),
    Column("Планет", 65, Qt.AlignCenter),
    Column("Лучшая планета", 170),
    Column("T, K", 70, Qt.AlignCenter),
    Column("g", 60, Qt.AlignCenter),
    Column("P, атм", 82, Qt.AlignCenter),
    Column("Атмосфера", 150),
    Column("До прибытия, ls", 110, Qt.AlignCenter),
    # «Оценка», не «вероятность»: число условно — это шанс при условии, что
    # тело попало в окно ветки, а не измеренная частота находок по галактике.
    Column("Оценка", 98, Qt.AlignCenter),
    Column("Топ-10", 66, Qt.AlignCenter),
    Column("Найдено", 70, Qt.AlignCenter),
    # Посещения по данным EDSM: 0 — почти наверняка не тронута, значит
    # бонус за first footfall ещё свободен.
    Column("Визиты", 84, Qt.AlignCenter),
]

#: The Tk export contract: one row per scored body, not one row per system.
CSV_COLUMNS: list[Column] = [
    Column("Система", 190),
    Column("От старта, св. лет", 120, Qt.AlignCenter),
    Column("Прыжков", 78, Qt.AlignCenter),
    Column("Планета", 200),
    Column("T, K", 70, Qt.AlignCenter),
    Column("g", 60, Qt.AlignCenter),
    Column("P, атм", 82, Qt.AlignCenter),
    Column("Атмосфера", 150),
    Column("Оценка", 98, Qt.AlignCenter),
    Column("Класс", 82, Qt.AlignCenter),
    Column("До прибытия, ls", 110, Qt.AlignCenter),
    Column("Место в топ-10", 100, Qt.AlignCenter),
]

PLANET_COLUMNS: list[Column] = [
    Column("№", 40, Qt.AlignCenter),
    Column("Система", 190),
    Column("Планета", 200),
    Column("Оценка", 98, Qt.AlignCenter),
    Column("Класс", 82, Qt.AlignCenter),
    Column("T, K", 70, Qt.AlignCenter),
    Column("g", 60, Qt.AlignCenter),
    Column("P, атм", 82, Qt.AlignCenter),
    Column("Атмосфера", 150),
    Column("До прибытия, ls", 110, Qt.AlignCenter),
    Column("Прыжков", 78, Qt.AlignCenter),
]

SORT_OPTIONS = {
    "Порядок облёта": "tour",
    "Сначала много планет": "bodies",
    "Сначала близко к старту": "distance",
    "Сначала вероятные системы": "probability",
}


def ordered_results(
    snapshot: RouteSnapshot, mode: str = "tour", limit: int = 10
) -> list[SystemCandidates]:
    order = {hop.system.id64: index for index, hop in enumerate(snapshot.plan.hops)}
    items = list(snapshot.results)
    if mode == "bodies":
        items.sort(key=lambda item: (-len(item.bodies), -item.system_probability))
    elif mode == "distance":
        items.sort(key=lambda item: (item.distance_from_start, -item.system_probability))
    elif mode == "probability":
        items.sort(key=lambda item: (-item.system_probability, -item.expected_finds))
    else:
        items.sort(key=lambda item: order.get(item.system.id64, 999))
    return items[:limit]


def _number(value: float | None, digits: int = 1) -> str:
    if value is None:
        return "-"
    return f"{value:.{digits}f}"


def _csv_number(value: float | None, digits: int) -> str:
    """Tk CSV leaves missing numbers empty instead of writing a dash."""
    return "" if value is None else f"{value:.{digits}f}"


def body_rows_for_export(snapshot: RouteSnapshot) -> list[list[str]]:
    """Every scored body on the route, in the Tk CSV order.

    The Tk shell exports the whole table, sorted by probability, and only
    fills ``Место в топ-10`` for the ten picks.  Keeping that contract here
    means the two shells produce identical files from identical snapshots.
    """
    ranks = {
        (pick.system.id64, pick.body.id64): pick.rank
        for pick in snapshot.picks
    }
    items = [
        (system, scored)
        for system in snapshot.results
        for scored in system.bodies
    ]
    items.sort(key=lambda item: -item[1].probability)
    rows: list[list[str]] = []
    for system, scored in items:
        body = scored.body
        rank = ranks.get((system.system.id64, body.id64), 0)
        rows.append(
            [
                system.system.name,
                f"{system.distance_from_start:.0f}",
                str(system.jumps),
                body.name,
                _csv_number(body.temperature, 1),
                _csv_number(body.gravity, 3),
                _csv_number(body.pressure, 4),
                body.atmosphere or "",
                f"{scored.probability:.4f}",
                scored.tier,
                _csv_number(body.distance_to_arrival, 0),
                str(rank) if rank else "",
            ]
        )
    return rows


def system_rows(
    snapshot: RouteSnapshot, mode: str = "tour"
) -> tuple[list[list[str]], set[int]]:
    listed = ordered_results(snapshot, mode)
    top_systems: dict[int, int] = {}
    for pick in snapshot.picks:
        top_systems.setdefault(pick.system.id64, pick.rank)
    rows: list[list[str]] = []
    for index, item in enumerate(listed, start=1):
        best = item.best
        rank = top_systems.get(item.system.id64)
        rows.append(
            [
                str(index),
                item.system.name,
                f"{item.distance_from_start:.0f}",
                str(item.jumps),
                str(len(item.bodies)),
                best.body.name if best else "-",
                _number(best.body.temperature if best else None),
                _number(best.body.gravity if best else None, 3),
                _number(best.body.pressure if best else None, 4),
                best.body.atmosphere if best else "-",
                _number(best.body.distance_to_arrival if best else None, 0),
                f"{item.system_probability:.0%}" if item.bodies else "-",
                f"#{rank}" if rank else "",
                "",
                _visits_cell(item.traffic),
            ]
        )
    accent = {11, 12}
    return rows, accent


def _visits_cell(traffic: object) -> str:
    """EDSM visit count for the systems table.

    A dash means "not asked yet", not "zero visits": the lookup is optional and
    slow (one request a second), so an absent answer must stay visibly absent.
    """
    total = getattr(traffic, "total", None)
    if total is None:
        return "—"
    if getattr(traffic, "quiet", False):
        return f"{total}"
    return str(total)


def planet_rows(
    snapshot: RouteSnapshot,
) -> tuple[list[list[str]], set[int]]:
    rows: list[list[str]] = []
    for pick in snapshot.picks:
        body = pick.body
        rows.append(
            [
                str(pick.rank),
                pick.system.name,
                body.name,
                f"{pick.probability:.0%}",
                "высокий" if pick.tier == "high" else "обычный",
                _number(body.temperature),
                _number(body.gravity, 3),
                _number(body.pressure, 4),
                body.atmosphere or "-",
                _number(body.distance_to_arrival, 0),
                str(pick.jumps),
            ]
        )
    return rows, {3}


def planet_name(pick: PlanetPick) -> str:
    return pick.body.name


def plan_title(plan: RoutePlan) -> str:
    return f"{plan.start.name} → {plan.end.name}"


__all__ = [
    "CSV_COLUMNS",
    "Column",
    "DataTable",
    "PLANET_COLUMNS",
    "SORT_OPTIONS",
    "SYSTEM_COLUMNS",
    "TableModel",
    "body_rows_for_export",
    "ordered_results",
    "planet_rows",
    "system_rows",
]

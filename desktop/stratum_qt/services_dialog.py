"""The Qt service-availability window.

It mirrors :class:`stratum_desktop.services_window.ServicesWindow`: one card per
external service, the endpoint and the outcome, a Live/Offline pill and a
button that asks the runtime to run the checks off the UI thread.  The window is
non-modal, so the dashboard stays usable while a check runs.
"""

from __future__ import annotations

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (
    QDialog,
    QFrame,
    QHBoxLayout,
    QLabel,
    QVBoxLayout,
    QWidget,
)

from stratum_desktop.connectivity import ServiceStatus

from .chrome import StatusPill
from .forms import ghost_button, note, primary_button
from .theme import DISPLAY, PALETTE, rgba


class _ServiceRow(QFrame):
    """One menu-like panel: name, endpoint, dot and state."""

    def __init__(
        self, status: ServiceStatus, parent: QWidget | None = None
    ) -> None:
        super().__init__(parent)
        self.setObjectName("ServiceRow")
        self.setStyleSheet(
            f"""
            QFrame#ServiceRow {{
                background: {PALETTE.button_bg};
                border: 1px solid {PALETTE.border_fg};
                border-radius: 8px;
            }}
            """
        )
        row = QHBoxLayout(self)
        row.setContentsMargins(10, 7, 10, 7)
        row.setSpacing(10)

        self.title = QLabel(status.title)
        self.title.setStyleSheet(
            f"color: {PALETTE.text_fg}; font-family: '{DISPLAY}'; "
            "font-size: 9.5pt; font-weight: 700; background: transparent;"
        )
        self.title.setMinimumWidth(140)
        row.addWidget(self.title)

        self.detail = QLabel("")
        self.detail.setObjectName("Muted")
        row.addWidget(self.detail, stretch=1)

        self.dot = QLabel("●")
        self.dot.setFixedWidth(14)
        self.dot.setAlignment(Qt.AlignCenter)
        self.dot.setStyleSheet(
            f"color: {PALETTE.muted_fg}; font-size: 12pt;"
            " background: transparent;"
        )
        row.addWidget(self.dot)

        self.state = QLabel("")
        self.state.setMinimumWidth(96)
        self.state.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
        self.state.setStyleSheet(
            f"color: {PALETTE.muted_fg}; font-size: 9pt; font-weight: 700;"
            " background: transparent;"
        )
        row.addWidget(self.state)

        self.set_status(status)

    def set_status(self, status: ServiceStatus) -> None:
        detail = _detail_text(status)
        self.detail.setText(detail)
        self.detail.setToolTip(detail)
        self.state.setText(status.state_text)

        if not status.checked:
            colour = PALETTE.muted_fg
        elif status.ok:
            colour = PALETTE.status_ok_fg
        else:
            colour = PALETTE.status_off_fg

        self.state.setStyleSheet(
            f"color: {colour}; font-size: 9pt; font-weight: 700;"
            " background: transparent;"
        )
        self.dot.setStyleSheet(
            f"color: {colour}; font-size: 12pt; background: transparent;"
        )
        border = (
            rgba(colour, 110) if status.checked else PALETTE.border_fg
        )
        self.setStyleSheet(
            f"""
            QFrame#ServiceRow {{
                background: {PALETTE.button_bg};
                border: 1px solid {border};
                border-radius: 8px;
            }}
            """
        )


class ServicesDialog(QDialog):
    """Non-modal availability window for the external services."""

    check_requested = Signal()

    def __init__(
        self,
        parent: QWidget | None = None,
        *,
        statuses: tuple[ServiceStatus, ...],
        online: bool,
        checking: bool,
        source: str,
    ) -> None:
        super().__init__(parent)
        self.setWindowTitle("Stratum Hunter — доступность сервисов")
        self.setModal(False)
        self.resize(760, 500)
        self.setMinimumSize(620, 440)
        self.setStyleSheet(f"QDialog {{ background: {PALETTE.window_bg}; }}")
        self._rows: dict[str, _ServiceRow] = {}
        self._build()
        self.set_state(
            statuses, online=online, checking=checking, source=source
        )

    # -- layout ---------------------------------------------------------- #

    def _build(self) -> None:
        outer = QVBoxLayout(self)
        outer.setContentsMargins(18, 16, 18, 16)
        outer.setSpacing(10)

        heading = QHBoxLayout()
        title = QLabel("ДОСТУПНОСТЬ СЕРВИСОВ")
        title.setStyleSheet(
            f"color: {PALETTE.accent_fg}; font-family: '{DISPLAY}'; "
            "font-size: 13pt; font-weight: 700;"
        )
        heading.addWidget(title)
        heading.addStretch(1)
        self.pill = StatusPill("Offline", colour=PALETTE.muted_fg)
        heading.addWidget(self.pill)
        outer.addLayout(heading)

        self.mode = note("")
        outer.addWidget(self.mode)

        caption = QLabel("СЕРВИСЫ")
        caption.setStyleSheet(
            f"color: {PALETTE.accent_fg}; font-family: '{DISPLAY}'; "
            "font-size: 10pt; font-weight: 700; letter-spacing: 1.2px;"
        )
        outer.addWidget(caption)

        self.rows_host = QWidget()
        self.rows_layout = QVBoxLayout(self.rows_host)
        self.rows_layout.setContentsMargins(0, 0, 0, 0)
        self.rows_layout.setSpacing(6)
        outer.addWidget(self.rows_host, stretch=1)

        footer = QHBoxLayout()
        self.check_button = primary_button("Проверить доступ", width=170)
        self.check_button.clicked.connect(self.check_requested)
        footer.addWidget(self.check_button)
        self.hint_label = note(
            "Ключи не нужны: проверяется ответ сервиса и файл базы."
        )
        footer.addWidget(self.hint_label, stretch=1)
        close = ghost_button("Закрыть")
        close.clicked.connect(self.close)
        footer.addWidget(close)
        outer.addLayout(footer)

    # -- data ------------------------------------------------------------ #

    def set_state(
        self,
        statuses: tuple[ServiceStatus, ...],
        *,
        online: bool,
        checking: bool,
        source: str,
    ) -> None:
        if online:
            self.pill.set_state("Live", PALETTE.status_ok_fg)
        else:
            self.pill.set_state("Offline", PALETTE.muted_fg)

        if source == "api":
            self.mode.setText("Режим: Spansh API — нужен интернет.")
        else:
            self.mode.setText(
                "Режим: локальная база SQLite — интернет не используется, "
                "поэтому индикатор Offline."
            )

        for status in statuses:
            row = self._rows.get(status.key)
            if row is None:
                row = _ServiceRow(status, self.rows_host)
                self._rows[status.key] = row
                self.rows_layout.addWidget(row)
            else:
                row.set_status(status)

        self.check_button.setEnabled(not checking)
        self.check_button.setText(
            "Проверяю..." if checking else "Проверить доступ"
        )
        if checking:
            self.hint_label.setText("Проверяю сервисы...")
        else:
            self.hint_label.setText(
                "Ключи не нужны: проверяется ответ сервиса и файл базы."
            )


def _detail_text(status: ServiceStatus) -> str:
    """Endpoint and detail in one line; the base row has no endpoint."""
    if not status.url or status.url == "—":
        return status.detail
    return f"{status.url} · {status.detail}"


__all__ = ["ServicesDialog"]

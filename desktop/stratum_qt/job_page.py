"""Shared scaffolding for the live job pages.

Neutron, Terraform and Colonisation each run one runtime job at a time.  The
runtime reports it through the same four signals -- ``*_progress``,
``*_failed``, ``*_cancelled`` for the job and ``busy_changed`` for every job --
so the four slots used to be copied into each page.  This base keeps the
mechanism in one place; a page declares only what differs: the inputs to
disable while the job runs, the button that queues it and the wording of its
status line.
"""

from __future__ import annotations

from PySide6.QtCore import Signal
from PySide6.QtWidgets import QLabel, QPushButton, QWidget

from .forms import ghost_button
from .runtime import StratumRuntime
from .widgets import ThinProgress


def progress_percent(fraction: float | None) -> int:
    """Clamp a 0..1 progress fraction to the integer percent the bar wants."""
    if fraction is None:
        return 0
    return int(max(0.0, min(1.0, fraction)) * 100)


class JobPage(QWidget):
    """One cancellable runtime job with a progress line and a status label."""

    notified = Signal(str)

    #: Status line while the runtime queues and runs the job.
    STATUS_RUNNING = "Идёт поиск..."
    #: Progress caption shown when the job is sent to the runtime.
    PROGRESS_STARTING = "Соединение со Spansh…"
    #: Status line after the runtime cancelled the job.
    STATUS_CANCELLED = "Поиск отменён"

    def __init__(
        self,
        runtime: StratumRuntime,
        parent: QWidget | None = None,
        *,
        initial_status: str = "",
    ) -> None:
        super().__init__(parent)
        self._runtime = runtime
        self.progress = ThinProgress()
        self.status = QLabel(initial_status)
        self.status.setObjectName("Buffer")
        self.status.setWordWrap(True)
        self.cancel_button = ghost_button("Отмена")
        self.cancel_button.setEnabled(False)
        self.cancel_button.clicked.connect(self._cancel)

    # ------------------------------------------------- page-specific pieces

    def job_controls(self) -> tuple[QWidget, ...]:
        """Input widgets disabled while the job runs."""
        return ()

    def job_primary(self) -> QPushButton | None:
        """The button that queues the job; disabled while it runs."""
        return None

    def job_running(self) -> None:
        """Hook: derived availability while the job runs."""

    def job_idle(self) -> None:
        """Hook: derived availability once the job is over."""

    # ------------------------------------------------------------ wiring

    def _bind_job(
        self,
        *,
        ready,
        failed,
        cancelled,
        progress,
        busy,
    ) -> None:
        """Route one runtime job's signals and the shared busy flag."""
        ready.connect(self._on_ready)
        failed.connect(self._on_failed)
        cancelled.connect(self._on_cancelled)
        progress.connect(self._on_progress)
        busy.connect(self._set_busy)

    def _begin_job(self) -> None:
        """Show that the job is being queued, before the runtime confirms it."""
        self.status.setText(self.STATUS_RUNNING)
        self.progress.start(self.PROGRESS_STARTING)

    def _job_declined(self) -> None:
        """The runtime refused to queue the job, so no busy flag will arrive."""
        self.progress.stop()

    # ------------------------------------------------------------ shared slots

    def _cancel(self) -> None:
        self._runtime.cancel()

    def _set_busy(self, busy: bool) -> None:
        for widget in self.job_controls():
            widget.setEnabled(not busy)
        primary = self.job_primary()
        if primary is not None:
            primary.setEnabled(not busy)
        self.cancel_button.setEnabled(busy)
        if busy:
            self.job_running()
        else:
            self.progress.stop()
            self.job_idle()

    def _on_progress(self, fraction, text: str) -> None:
        self.progress.start(text)
        self.progress.set_progress(progress_percent(fraction), text)
        self.status.setText(text)

    def _on_failed(self, message: str) -> None:
        self.status.setText(f"Ошибка: {message}")
        self.progress.stop()
        self.notified.emit(message)

    def _on_cancelled(self) -> None:
        self.status.setText(self.STATUS_CANCELLED)
        self.progress.stop()
        self.notified.emit(self.STATUS_CANCELLED)


__all__ = ["JobPage", "progress_percent"]

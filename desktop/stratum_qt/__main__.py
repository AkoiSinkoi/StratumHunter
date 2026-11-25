"""Run the Qt app: ``python -m stratum_qt`` or the packaged EXE."""

from __future__ import annotations

import argparse
import sys
from types import TracebackType

from PySide6.QtCore import Qt
from PySide6.QtGui import QFont
from PySide6.QtWidgets import QApplication, QMessageBox

from stratum_desktop.settings import SettingsStore

from . import __version__, theme


def _log_exception(
    exc_type: type[BaseException],
    exc: BaseException,
    tb: TracebackType | None,
) -> None:
    """Append a full traceback to ``error.log``; never raise from here."""
    try:
        import traceback
        from datetime import datetime

        from stratum_desktop.settings import default_data_directory

        path = default_data_directory() / "error.log"
        path.parent.mkdir(parents=True, exist_ok=True)
        if path.exists() and path.stat().st_size > 1_000_000:
            path.replace(path.with_suffix(".log.1"))
        stamp = datetime.now().isoformat(timespec="seconds")
        with path.open("a", encoding="utf-8") as handle:
            handle.write(f"\n{stamp}\n")
            traceback.print_exception(exc_type, exc, tb, file=handle)
            handle.flush()
    except Exception:  # noqa: BLE001 - logging must not mask the dialog
        pass


def _show_error(
    exc_type: type[BaseException],
    exc: BaseException,
    tb: TracebackType | None,
) -> None:
    # A raising callback only used to name the exception: the traceback was
    # lost, so a report such as "int() with base 10: '3.0'" could not be
    # traced to a line.  Keep the full stack next to the settings.
    _log_exception(exc_type, exc, tb)
    try:
        QMessageBox.critical(None, "Ошибка", f"{exc_type.__name__}: {exc}")
    except Exception:  # noqa: BLE001 - a missing window must not recurse
        pass


def _make_application(argv: list[str]) -> QApplication:
    QApplication.setHighDpiScaleFactorRoundingPolicy(
        Qt.HighDpiScaleFactorRoundingPolicy.PassThrough
    )
    app = QApplication.instance() or QApplication(argv)
    app.setApplicationName("Stratum Hunter")
    app.setOrganizationName("StratumHunter")

    # The palette is fixed when the pages import it, so read the saved theme
    # before the window module is imported.
    theme.use_theme(SettingsStore().load().theme)
    app.setStyle("Fusion")
    app.setFont(QFont(theme.BODY, 9))
    app.setStyleSheet(theme.stylesheet())
    return app


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="StratumHunter",
        description="Поиск Stratum Tectonicas по маршруту между двумя системами.",
    )
    parser.add_argument(
        "--selftest",
        action="store_true",
        help="проверить сборку без показа окна и записать отчёт",
    )
    parser.add_argument(
        "--selftest-report",
        default=None,
        help="куда записать отчёт self-test (по умолчанию во временную папку)",
    )
    parser.add_argument("--version", action="version", version=__version__)
    args = parser.parse_args(argv)

    if args.selftest:
        from .selftest import run_selftest

        return run_selftest(args.selftest_report)

    arguments = argv if argv is not None else sys.argv
    try:
        app = _make_application(arguments)
    except Exception as exc:  # noqa: BLE001 - no window means no message box
        print(f"Не удалось открыть окно: {exc}", file=sys.stderr)
        return 2

    sys.excepthook = _show_error

    from .window import MainWindow  # noqa: PLC0415 - after use_theme()

    window = MainWindow()
    window.show()
    return app.exec()


if __name__ == "__main__":
    raise SystemExit(main())

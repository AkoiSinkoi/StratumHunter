"""Run the PySide6 app: ``python -m stratum_qt`` from ``desktop/``."""

from __future__ import annotations

import sys

from PySide6.QtCore import Qt
from PySide6.QtGui import QFont
from PySide6.QtWidgets import QApplication

from stratum_desktop.settings import SettingsStore

from . import theme


def main(argv: list[str] | None = None) -> int:
    QApplication.setHighDpiScaleFactorRoundingPolicy(
        Qt.HighDpiScaleFactorRoundingPolicy.PassThrough
    )
    app = QApplication(argv if argv is not None else sys.argv)
    app.setApplicationName("Stratum Hunter")
    app.setOrganizationName("StratumHunter")

    # The palette is fixed when the pages import it, so read the saved theme
    # before the window module is imported.
    theme.use_theme(SettingsStore().load().theme)

    from .window import MainWindow  # noqa: PLC0415 - after use_theme()

    app.setStyle("Fusion")
    app.setFont(QFont(theme.BODY, 9))
    app.setStyleSheet(theme.stylesheet())
    window = MainWindow()
    window.show()
    return app.exec()


if __name__ == "__main__":
    raise SystemExit(main())

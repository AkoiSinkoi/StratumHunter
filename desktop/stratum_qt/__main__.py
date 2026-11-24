"""Run the PySide6 template: ``python -m stratum_qt`` from ``desktop/``."""

from __future__ import annotations

import sys

from PySide6.QtCore import Qt
from PySide6.QtGui import QFont
from PySide6.QtWidgets import QApplication

from .theme import BODY, stylesheet
from .window import MainWindow


def main(argv: list[str] | None = None) -> int:
    QApplication.setHighDpiScaleFactorRoundingPolicy(
        Qt.HighDpiScaleFactorRoundingPolicy.PassThrough
    )
    app = QApplication(argv if argv is not None else sys.argv)
    app.setApplicationName("Stratum Hunter")
    app.setOrganizationName("StratumHunter")
    app.setStyle("Fusion")
    app.setFont(QFont(BODY, 9))
    app.setStyleSheet(stylesheet())
    window = MainWindow()
    window.show()
    return app.exec()


if __name__ == "__main__":
    raise SystemExit(main())

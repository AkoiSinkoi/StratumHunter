"""PyInstaller entry point.

``stratum_desktop/__main__.py`` uses package-relative imports, so it cannot be
handed to PyInstaller as a plain script.  This launcher imports the package and
calls its ``main``.
"""

from __future__ import annotations

from stratum_desktop.__main__ import main

if __name__ == "__main__":
    raise SystemExit(main())

"""Launcher for the Qt template that works from the repository root."""

from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from stratum_qt.__main__ import main  # noqa: E402

if __name__ == "__main__":
    raise SystemExit(main())

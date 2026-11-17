"""Entry point: ``python -m stratum_desktop`` or the packaged EXE."""

from __future__ import annotations

import argparse
import sys
import tkinter as tk
from tkinter import messagebox
from types import TracebackType

from . import __version__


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

    from .app import StratumApp

    try:
        root = tk.Tk()
    except tk.TclError as exc:
        print(f"Не удалось открыть окно: {exc}", file=sys.stderr)
        return 2

    def show_error(
        exc_type: type[BaseException],
        exc: BaseException,
        tb: TracebackType | None,
    ) -> None:
        # A raising callback only used to name the exception: the traceback was
        # lost, so a report such as "int() with base 10: '3.0'" could not be
        # traced to a line.  Keep the full stack next to the settings.
        _log_exception(exc_type, exc, tb)
        try:
            messagebox.showerror("Ошибка", f"{exc_type.__name__}: {exc}")
        except tk.TclError:
            pass

    root.report_callback_exception = show_error
    StratumApp(root)
    root.mainloop()
    return 0


def _log_exception(
    exc_type: type[BaseException],
    exc: BaseException,
    tb: TracebackType | None,
) -> None:
    """Append a full traceback to ``error.log``; never raise from here."""
    try:
        import traceback
        from datetime import datetime

        from .settings import default_data_directory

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


if __name__ == "__main__":
    raise SystemExit(main())

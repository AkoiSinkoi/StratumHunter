"""Entry point: ``python -m stratum_desktop`` or the packaged EXE."""

from __future__ import annotations

import argparse
import sys
import tkinter as tk
from tkinter import messagebox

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

    def show_error(exc_type: type[BaseException], exc: BaseException, _tb: object) -> None:
        try:
            messagebox.showerror("Ошибка", f"{exc_type.__name__}: {exc}")
        except tk.TclError:
            pass

    root.report_callback_exception = show_error
    StratumApp(root)
    root.mainloop()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

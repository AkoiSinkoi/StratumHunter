"""Window, worker threads and the learning loop glue."""

from __future__ import annotations

import csv
import os
import queue
import threading
import tkinter as tk
from pathlib import Path
from tkinter import filedialog, messagebox, ttk
from typing import Any

from . import __version__
from .galaxy import Galaxy, GalaxyError, open_galaxy
from .importer import DumpError, import_dump
from .learning import (
    ObservationStore,
    SystemObservation,
    build_training_rows,
    load_seed,
)
from .model import PriorScorer, Scorer, report
from .planner import (
    BodyScore,
    PlanCancelled,
    PlannerError,
    PlanetPick,
    RoutePlan,
    SystemCandidates,
    collect_candidates,
    plan_route,
    top_planets,
)
from .settings import Settings, SettingsStore, default_data_directory
from .state import AppPaths, ModelStore, refit
from .tabs_route import RouteTab
from .tabs_settings import SettingsTab
from .tabs_training import TrainingTab
from .widgets import apply_styles


class StratumApp:
    def __init__(self, root: tk.Tk) -> None:
        self.root = root
        self.paths = AppPaths(default_data_directory()).ensure()
        self.settings_store = SettingsStore(self.paths.directory)
        self.settings = self.settings_store.load()
        self.observations = ObservationStore(self.paths.observations)
        self.model_store = ModelStore(self.paths.model)
        self.scorer: Scorer = self.model_store.load()
        self.seed = load_seed()

        self.plan: RoutePlan | None = None
        self.results: list[SystemCandidates] = []
        self.picks: list[PlanetPick] = []

        self._queue: queue.Queue[tuple[str, Any]] = queue.Queue()
        self._worker: threading.Thread | None = None
        self._cancel = threading.Event()
        self._busy = False

        self._build()
        self._restore_form()
        self._refresh_report()
        self.root.after(120, self._drain_queue)

    # ------------------------------------------------------------------ #
    # Layout
    # ------------------------------------------------------------------ #

    def _build(self) -> None:
        apply_styles(self.root)
        self.root.title(f"Stratum Hunter {__version__} — поиск Stratum Tectonicas")
        self.root.geometry("1280x860")
        self.root.minsize(980, 640)
        self.root.protocol("WM_DELETE_WINDOW", self._on_close)

        self.notebook = ttk.Notebook(self.root)
        self.notebook.pack(fill="both", expand=True, padx=8, pady=8)

        self.route_tab = RouteTab(
            self.notebook,
            on_calculate=self._on_calculate,
            on_cancel=self._on_cancel,
            on_learn=self._on_learn,
            on_export=self._on_export,
            on_copy_planets=self._on_copy_planets,
        )
        self.settings_tab = SettingsTab(
            self.notebook,
            on_browse_database=self._on_browse_database,
            on_import_dump=self._on_import_dump,
            on_open_data_directory=self._on_open_data_directory,
            on_save=self._on_save_settings,
            data_directory=str(self.paths.directory),
        )
        self.training_tab = TrainingTab(
            self.notebook,
            on_refresh=self._refresh_report,
            on_reset=self._on_reset_model,
            on_open_observations=self._on_open_observations,
        )
        self.notebook.add(self.route_tab, text="Маршрут")
        self.notebook.add(self.settings_tab, text="Настройки")
        self.notebook.add(self.training_tab, text="Обучение")

    def _restore_form(self) -> None:
        self.settings_tab.apply(self.settings)
        self.route_tab.start_var.set(self.settings.start_system)
        self.route_tab.end_var.set(self.settings.end_system)
        self.route_tab.set_jump_range(self.settings.jump_range)

    # ------------------------------------------------------------------ #
    # Settings
    # ------------------------------------------------------------------ #

    def _collect_settings(self) -> Settings:
        settings = self.settings_tab.collect(self.settings)
        try:
            settings.jump_range = self.route_tab.jump_range()
        except ValueError:
            raise ValueError("Дистанция прыжка должна быть числом")
        settings.start_system = self.route_tab.start_system()
        settings.end_system = self.route_tab.end_system()
        return settings

    def _on_save_settings(self) -> None:
        try:
            self.settings = self._collect_settings()
        except ValueError as exc:
            messagebox.showerror("Настройки", str(exc))
            return
        self.settings_store.save(self.settings)
        self.route_tab.set_status("Настройки сохранены")

    def _on_browse_database(self) -> None:
        path = filedialog.askopenfilename(
            title="Файл базы SQLite",
            filetypes=[("SQLite", "*.db *.sqlite *.sqlite3"), ("Все файлы", "*.*")],
        )
        if path:
            self.settings_tab.database_var.set(path)
            self.settings_tab.source_var.set("database")
            self.settings_tab._sync_state()

    def _on_open_data_directory(self) -> None:
        try:
            os.startfile(self.paths.directory)
        except OSError as exc:
            messagebox.showerror("Папка данных", str(exc))

    def _on_open_observations(self) -> None:
        path = self.paths.observations
        try:
            if path.is_file():
                os.startfile(path)
            else:
                os.startfile(self.paths.directory)
        except OSError as exc:
            messagebox.showerror("Журнал наблюдений", str(exc))

    # ------------------------------------------------------------------ #
    # Import
    # ------------------------------------------------------------------ #

    def _on_import_dump(self) -> None:
        if self._busy:
            messagebox.showinfo("Импорт", "Дождитесь завершения текущего расчёта")
            return
        source = filedialog.askopenfilename(
            title="Дамп Spansh",
            filetypes=[
                ("Дамп Spansh", "*.json.gz *.jsonl.gz *.jsonl *.json"),
                ("Все файлы", "*.*"),
            ],
        )
        if not source:
            return
        target = filedialog.asksaveasfilename(
            title="Куда сохранить базу SQLite",
            defaultextension=".db",
            filetypes=[("SQLite", "*.db"), ("Все файлы", "*.*")],
            initialfile="spansh.db",
        )
        if not target:
            return
        self._start_import(Path(source), Path(target))

    def _start_import(self, source: Path, target: Path) -> None:
        self._set_busy(True)
        self.route_tab.set_status(f"Импорт {source.name}...")

        def worker() -> None:
            try:
                stats = import_dump(
                    source,
                    target,
                    progress=lambda _read, message: self._post("progress", message),
                )
                self._post("import_done", (str(target), stats.summary()))
            except (DumpError, OSError) as exc:
                self._post("error", f"Импорт не удался: {exc}")
            except Exception as exc:  # pragma: no cover - defensive
                self._post("error", f"Импорт не удался: {type(exc).__name__}: {exc}")
            finally:
                self._post("finished", None)

        self._worker = threading.Thread(target=worker, daemon=True)
        self._worker.start()

    # ------------------------------------------------------------------ #
    # Calculation
    # ------------------------------------------------------------------ #

    def _on_calculate(self) -> None:
        if self._busy:
            return
        try:
            settings = self._collect_settings()
        except ValueError as exc:
            messagebox.showerror("Расчёт", str(exc))
            return
        start = self.route_tab.start_system()
        end = self.route_tab.end_system()
        if not start or not end:
            messagebox.showwarning(
                "Расчёт", "Укажите начальную и конечную систему"
            )
            return
        self.settings = settings
        self.settings_store.save(settings)

        self._cancel.clear()
        self._set_busy(True)
        self.route_tab.set_status("Соединение с источником данных...")
        self.plan = None
        self.results = []
        self.picks = []

        self._worker = threading.Thread(
            target=self._calculate_worker,
            args=(settings, start, end, settings.jump_range, self.scorer),
            daemon=True,
        )
        self._worker.start()

    def _calculate_worker(
        self, settings: Settings, start_name: str, end_name: str, jump: float, scorer: Scorer
    ) -> None:
        galaxy: Galaxy | None = None
        try:
            galaxy = open_galaxy(
                database=settings.database,
                cache_directory=self.paths.cache,
                base_url=settings.base_url,
            )
            self._post("progress", f"Источник: {galaxy.describe()}")
            start = galaxy.find_system(start_name)
            if start is None:
                raise PlannerError(f"Система «{start_name}» не найдена")
            end = galaxy.find_system(end_name)
            if end is None:
                raise PlannerError(f"Система «{end_name}» не найдена")
            self._post(
                "progress",
                f"{start.name} → {end.name}: строю маршрут по {jump:g} св. лет",
            )
            plan = plan_route(
                galaxy,
                start,
                end,
                jump,
                corridor=settings.corridor,
                progress=self._progress,
                cancel=self._cancel,
            )
            self._post(
                "progress",
                f"Маршрут: {plan.jumps} прыжков, {len(plan.systems)} систем в коридоре",
            )
            results, notes = collect_candidates(
                galaxy,
                plan,
                scorer,
                min_probability=0.0,
                max_systems=settings.max_systems,
                progress=self._progress,
                cancel=self._cancel,
            )
            picks = top_planets(results, limit=10)
            note = ""
            if not results:
                note = (
                    "Кандидатов не найдено. Попробуйте расширить коридор, "
                    "увеличить дистанцию прыжка или другую цель."
                )
            elif notes:
                note = f"Готово, но {len(notes)} систем не прочитаны: {notes[0]}"
            self._post("results", (plan, results, picks, note))
        except PlanCancelled:
            self._post("progress", "Расчёт отменён")
        except (PlannerError, GalaxyError, ValueError) as exc:
            self._post("error", str(exc))
        except Exception as exc:  # pragma: no cover - defensive
            self._post("error", f"Неожиданная ошибка: {type(exc).__name__}: {exc}")
        finally:
            if galaxy is not None:
                galaxy.close()
            self._post("finished", None)

    def _progress(self, done: int, total: int, message: str) -> None:
        suffix = f" ({done}/{total})" if total else ""
        self._post("progress", f"{message}{suffix}")

    def _on_cancel(self) -> None:
        if self._busy:
            self._cancel.set()
            self.route_tab.set_status("Останавливаюсь...")

    # ------------------------------------------------------------------ #
    # Learning
    # ------------------------------------------------------------------ #

    def _on_learn(self) -> None:
        if self._busy:
            return
        try:
            entries = self.route_tab.entries()
        except ValueError as exc:
            messagebox.showerror("Донастроить", str(exc))
            return
        if not entries:
            messagebox.showinfo(
                "Донастроить",
                "Впишите количество найденных стратумов хотя бы в одну систему.\n"
                "0 — если осмотрели систему и ничего не нашли: нули тоже нужны, "
                "без них модель не знает, что бывает «пусто».",
            )
            return

        added = 0
        for system, count in entries:
            count = min(count, len(system.bodies))
            observation = SystemObservation(
                system_id64=system.system.id64,
                system_name=system.system.name,
                found=count,
                bodies=[scored.body for scored in system.bodies],
                probabilities=[scored.probability for scored in system.bodies],
            )
            self.observations.append(observation)
            added += 1

        rows, used = build_training_rows(self.seed, self.observations.load())
        result = refit(self.model_store, rows)
        if result.ok and result.scorer is not None:
            self.scorer = result.scorer
            self._rescore()
            self.route_tab.clear_entries()
            metrics = result.scorer.metrics
            lines = [f"Добавлено систем: {added} (всего в журнале: {used})."]
            if metrics.auc is not None:
                lines.append(f"AUC вне выборки: {metrics.auc:.3f}")
            if metrics.baseline_auc is not None:
                lines.append(f"AUC эвристики: {metrics.baseline_auc:.3f}")
            lines.append(
                f"Метки: {metrics.n_positives} находок, "
                f"{metrics.n_negatives} пустых планет."
            )
            lines.append("")
            lines.append("Проценты в таблицах пересчитаны по новым весам.")
            messagebox.showinfo("Модель дообучена", "\n".join(lines))
        else:
            messagebox.showwarning(
                "Пока рано обучать",
                result.reason
                + f"\n\nСохранено систем: {added}. Отметки не потеряны — "
                "модель включится, когда данных хватит.",
            )
        self._refresh_report()

    def _rescore(self) -> None:
        """Apply the current scorer to the results already on screen."""
        for system in self.results:
            system.bodies = [
                BodyScore(
                    body=scored.body,
                    probability=self.scorer.probability(scored.body),
                    tier=scored.tier,
                )
                for scored in system.bodies
            ]
            system.bodies.sort(key=lambda item: -item.probability)
        self.results.sort(key=lambda item: -item.system_probability)
        self.picks = top_planets(self.results, limit=10)
        self.route_tab.rescore(self.results, self.picks)

    def _on_reset_model(self) -> None:
        if not messagebox.askyesno(
            "Сброс обучения",
            "Удалить обученные веса и вернуться к эвристике?\n"
            "Журнал наблюдений останется — веса можно будет построить заново.",
        ):
            return
        self.model_store.clear()
        self.scorer = PriorScorer()
        if self.results:
            self._rescore()
        self._refresh_report()

    def _refresh_report(self) -> None:
        observations = self.observations.load()
        rows, used = build_training_rows(self.seed, observations)
        positives = sum(row.label for row in rows)
        negatives = len(rows) - positives
        extra = [
            f"Находок в базе: {positives} (включая {len(self.seed)} подтверждённых "
            "находок проекта)",
            f"Пустых планет: {negatives}",
            f"Систем в журнале: {len(observations)}, учтено при обучении: {used}",
            f"Файл наблюдений: {self.paths.observations}",
            f"Файл модели: {self.paths.model}",
            "",
            "Правила разметки:",
            "  • нашли N стратумов — положительными считаются N планет с "
            "наибольшей вероятностью в этой системе;",
            "  • вписали 0 — все показанные планеты системы считаются пустыми;",
            "  • пустое поле — систему не трогали и в обучение она не идёт.",
        ]
        self.training_tab.set_report(report(self.scorer, extra="\n".join(extra)))

    # ------------------------------------------------------------------ #
    # Export
    # ------------------------------------------------------------------ #

    def _on_export(self) -> None:
        if not self.results:
            messagebox.showinfo("Экспорт", "Сначала рассчитайте маршрут")
            return
        path = filedialog.asksaveasfilename(
            title="Сохранить таблицу",
            defaultextension=".csv",
            filetypes=[("CSV", "*.csv"), ("Все файлы", "*.*")],
            initialfile="stratum_route.csv",
        )
        if not path:
            return
        try:
            with Path(path).open("w", encoding="utf-8-sig", newline="") as handle:
                writer = csv.writer(handle, delimiter=";")
                writer.writerow(
                    [
                        "Система",
                        "От старта, св. лет",
                        "Прыжков",
                        "Планета",
                        "T, K",
                        "g",
                        "P, атм",
                        "Атмосфера",
                        "Вероятность",
                        "Класс",
                        "До прибытия, ls",
                    ]
                )
                for pick in self.picks or top_planets(self.results, limit=10):
                    writer.writerow(
                        [
                            pick.system.name,
                            f"{pick.distance_from_start:.0f}",
                            pick.jumps,
                            pick.body.name,
                            _number(pick.body.temperature, 1),
                            _number(pick.body.gravity, 3),
                            _number(pick.body.pressure, 4),
                            pick.body.atmosphere,
                            f"{pick.probability:.3f}",
                            pick.tier,
                            _number(pick.body.distance_to_arrival, 0),
                        ]
                    )
        except OSError as exc:
            messagebox.showerror("Экспорт", str(exc))
            return
        self.route_tab.set_status(f"Сохранено: {path}")

    def _on_copy_planets(self) -> None:
        if not self.picks:
            messagebox.showinfo("Топ-10", "Сначала рассчитайте маршрут")
            return
        lines = [
            f"{pick.rank}. {pick.system.name} — {pick.body.name} — "
            f"{pick.probability:.0%}"
            for pick in self.picks
        ]
        self.root.clipboard_clear()
        self.root.clipboard_append("\n".join(lines))
        self.route_tab.set_status("Топ-10 скопирован в буфер обмена")

    # ------------------------------------------------------------------ #
    # Worker plumbing
    # ------------------------------------------------------------------ #

    def _post(self, kind: str, payload: Any) -> None:
        self._queue.put((kind, payload))

    def _drain_queue(self) -> None:
        while True:
            try:
                kind, payload = self._queue.get_nowait()
            except queue.Empty:
                break
            if kind == "progress":
                self.route_tab.set_status(str(payload))
            elif kind == "results":
                plan, results, picks, note = payload
                self._show_results(plan, results, picks, note)
            elif kind == "import_done":
                path, summary = payload
                self._after_import(path, summary)
            elif kind == "error":
                self._set_busy(False)
                self.route_tab.set_status("Ошибка")
                messagebox.showerror("Ошибка", str(payload))
            elif kind == "finished":
                self._set_busy(False)
        self.root.after(120, self._drain_queue)

    def _show_results(
        self,
        plan: RoutePlan,
        results: list[SystemCandidates],
        picks: list[PlanetPick],
        note: str,
    ) -> None:
        self.plan = plan
        self.results = results
        self.picks = picks
        model_note = (
            "обученная модель"
            if not isinstance(self.scorer, PriorScorer)
            else "приор, без обучения"
        )
        base = (
            f"{plan.start.name} → {plan.end.name}: {plan.jumps} прыжков, "
            f"{plan.total_ly:.0f} св. лет. Модель: {model_note}."
        )
        if plan.notes:
            base += f" {plan.notes[0]}"
        self.route_tab.show_results(plan, results, picks, note=note or base)
        if results:
            self.notebook.select(self.route_tab)
            self.route_tab.systems_table.focus_first_entry()

    def _after_import(self, path: str, summary: str) -> None:
        self.settings_tab.database_var.set(path)
        self.settings_tab.source_var.set("database")
        self.settings_tab._sync_state()
        self._on_save_settings()
        self.route_tab.set_status(f"База собрана: {summary}")
        messagebox.showinfo(
            "База готова",
            f"{summary}\n\nИсточник переключён на локальную базу:\n{path}",
        )

    def _set_busy(self, busy: bool) -> None:
        self._busy = busy
        self.route_tab.set_busy(busy)

    def _on_close(self) -> None:
        try:
            self.settings = self._collect_settings()
            self.settings_store.save(self.settings)
        except Exception:
            pass
        self._cancel.set()
        self.root.destroy()


def _number(value: float | None, digits: int) -> str:
    return "" if value is None else f"{value:.{digits}f}"


__all__ = ["StratumApp"]


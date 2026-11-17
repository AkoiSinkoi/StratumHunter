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
from .galaxy import Galaxy, GalaxyError, SystemRef, open_galaxy
from .importer import DumpError, import_dump
from .learning import (
    ObservationStore,
    SystemObservation,
    build_training_rows,
    load_seed,
    merge_observations,
)
from .model import LogisticScorer, PriorScorer, Scorer, report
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
from .theme import get_theme
from .widgets import apply_styles

#: The project hunts Stratum Tectonicas outside the bubble.  3000 ly from Sol
#: is the agreed lower bound for a *target* system; a route may of course start
#: inside the bubble.
MIN_TARGET_DISTANCE_FROM_SOL = 3000.0


def ensure_target_beyond_bubble(end: SystemRef) -> None:
    """Refuse a target inside the bubble.

    The project only hunts Stratum Tectonicas far out, so a route to a nearby
    system is a mistake worth stopping: a short route through the bubble would
    look like a valid answer while testing a region the model was never trained
    on.  Sol is used as the centre of the bubble.
    """
    if end.distance_from_sol <= MIN_TARGET_DISTANCE_FROM_SOL:
        raise PlannerError(
            f"Цель «{end.name}» в {end.distance_from_sol:.0f} св. лет от Солнца. "
            f"Проект ищет стратумы дальше {MIN_TARGET_DISTANCE_FROM_SOL:.0f} "
            "св. лет от пузыря — выберите цель дальше от Солнца."
        )


class StratumApp:
    def __init__(self, root: tk.Tk) -> None:
        self.root = root
        self.paths = AppPaths(default_data_directory()).ensure()
        self.settings_store = SettingsStore(self.paths.directory)
        self.settings = self.settings_store.load()
        #: Problems found in the profile files before the window existed.
        self.startup_warnings = list(self.settings_store.warnings)
        self.theme = get_theme(self.settings.theme)
        self.observations = ObservationStore(self.paths.observations)
        self.model_store = ModelStore(self.paths.model)
        self.scorer: Scorer = self.model_store.load()
        self.startup_warnings.extend(self.model_store.warnings)
        self.seed = load_seed()

        self.plan: RoutePlan | None = None
        self.results: list[SystemCandidates] = []
        self.picks: list[PlanetPick] = []
        self._last_note = ""
        self._last_fit_reason = ""

        self._queue: queue.Queue[tuple[str, Any]] = queue.Queue()
        self._worker: threading.Thread | None = None
        self._cancel = threading.Event()
        self._busy = False

        self._build()
        self._restore_form()
        self._refresh_report()
        if self.startup_warnings:
            self.route_tab.set_status(
                "Настройки прочитаны с замечаниями: "
                + "; ".join(self.startup_warnings[:2])
            )
        self.root.after(120, self._drain_queue)

    # ------------------------------------------------------------------ #
    # Layout
    # ------------------------------------------------------------------ #

    def _build(self) -> None:
        apply_styles(self.root, self.theme)
        self.root.title(f"Stratum Hunter {__version__} — поиск Stratum Tectonicas")
        self.root.geometry("1280x880")
        self.root.minsize(980, 640)
        self.root.protocol("WM_DELETE_WINDOW", self._on_close)

        # The live status board is the visual reference: a quiet charcoal
        # header, a large orange title, a muted subtitle and a thin accent rule
        # separating the brand from the working area.
        header = tk.Frame(self.root, background=self.theme.window_bg)
        header.pack(fill="x", padx=18, pady=(14, 0))
        tk.Label(
            header,
            text=f"STRATUM HUNTER  {__version__}",
            background=self.theme.window_bg,
            foreground=self.theme.accent_fg,
            font=("Segoe UI", 19, "bold"),
            anchor="w",
        ).pack(fill="x")
        tk.Label(
            header,
            text="поиск Stratum Tectonicas · модульный монолит · гипотезы с процентами",
            background=self.theme.window_bg,
            foreground=self.theme.muted_fg,
            font=("Segoe UI", 10),
            anchor="w",
        ).pack(fill="x", pady=(2, 0))
        tk.Frame(
            header, height=2, background=self.theme.accent_fg
        ).pack(fill="x", pady=(10, 0))

        self.notebook = ttk.Notebook(self.root)
        self.notebook.pack(fill="both", expand=True, padx=12, pady=(10, 12))

        self.route_tab = RouteTab(
            self.notebook,
            on_calculate=self._on_calculate,
            on_cancel=self._on_cancel,
            on_learn=self._on_learn,
            on_export=self._on_export,
            on_copy_planets=self._on_copy_planets,
            theme=self.theme,
        )
        self.settings_tab = SettingsTab(
            self.notebook,
            on_browse_database=self._on_browse_database,
            on_import_dump=self._on_import_dump,
            on_open_data_directory=self._on_open_data_directory,
            on_save=self._on_save_settings,
            on_theme_changed=self._on_theme_changed,
            data_directory=str(self.paths.directory),
        )
        self.training_tab = TrainingTab(
            self.notebook,
            on_refresh=self._refresh_report,
            on_reset=self._on_reset_model,
            on_open_observations=self._on_open_observations,
            theme=self.theme,
        )
        self.notebook.add(self.route_tab, text="Маршрут")
        self.notebook.add(self.settings_tab, text="Настройки")
        self.notebook.add(self.training_tab, text="Обучение")

    def _restore_form(self) -> None:
        self.settings_tab.apply(self.settings)
        self.route_tab.start_var.set(self.settings.start_system)
        self.route_tab.end_var.set(self.settings.end_system)
        self.route_tab.set_jump_range(self.settings.jump_range)

    def _rebuild_ui(self) -> None:
        """Recreate the window contents after a theme switch."""
        typed = self.route_tab.found_texts()
        for child in self.root.winfo_children():
            child.destroy()
        self._build()
        self._restore_form()
        if typed:
            self.route_tab.restore_found_texts(typed)
        if self.plan is not None and self.results:
            self.route_tab.show_results(
                self.plan, self.results, self.picks, note=self._last_note
            )
            self.route_tab.set_probability_caption(self._probability_caption())
            self.notebook.select(self.route_tab)
        self._refresh_report()
        self.route_tab.set_status(f"Тема интерфейса: {self.theme.title}")

    # ------------------------------------------------------------------ #
    # Settings
    # ------------------------------------------------------------------ #

    def _collect_settings(self) -> Settings:
        # collect() mutates the object it is given; work on a copy so a bad trip
        # through the form cannot corrupt what is already saved.
        settings = Settings.from_dict(self.settings.to_dict())
        settings = self.settings_tab.collect(settings)
        try:
            settings.jump_range = self.route_tab.jump_range()
        except ValueError:
            raise ValueError("Дистанция прыжка должна быть числом") from None
        settings.start_system = self.route_tab.start_system()
        settings.end_system = self.route_tab.end_system()
        return settings

    def _on_save_settings(self) -> None:
        try:
            self.settings = self._collect_settings()
        except ValueError as exc:
            messagebox.showerror("Настройки", str(exc))
            return
        try:
            self.settings_store.save(self.settings)
        except OSError as exc:
            messagebox.showerror("Настройки", f"Не удалось сохранить: {exc}")
            return
        self.settings_tab.set_status("Сохранено")
        self.route_tab.set_status("Настройки сохранены")
        self._refresh_report()

    def _on_theme_changed(self, name: str) -> None:
        theme = get_theme(name)
        if theme.name == self.theme.name:
            return
        try:
            settings = self._collect_settings()
        except ValueError:
            settings = Settings.from_dict(self.settings.to_dict())
        settings.theme = theme.name
        self.settings = settings
        self.theme = theme
        self._rebuild_ui()
        try:
            self.settings_store.save(settings)
        except OSError as exc:
            messagebox.showerror("Тема", f"Не удалось сохранить настройки: {exc}")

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
        # Silently switching to the API when the chosen database has no path
        # hides a configuration mistake and then blames the network.
        if settings.source == "database" and settings.database is None:
            messagebox.showerror(
                "Источник данных",
                "Выбран локальный источник, но файл базы не указан.\n"
                "Выберите файл на вкладке «Настройки» или переключитесь на "
                "Spansh API.",
            )
            return
        if settings.source == "database" and not (
            settings.database and settings.database.is_file()
        ):
            messagebox.showerror(
                "Источник данных",
                f"Файл базы не найден:\n{settings.database_path}\n\n"
                "Соберите базу из дампа или укажите другой файл.",
            )
            return
        start = self.route_tab.start_system()
        end = self.route_tab.end_system()
        if not start or not end:
            messagebox.showwarning(
                "Расчёт", "Укажите начальную и конечную систему"
            )
            return
        self.settings = settings
        try:
            self.settings_store.save(settings)
        except OSError as exc:
            messagebox.showerror("Настройки", f"Не удалось сохранить: {exc}")
            return

        self._cancel.clear()
        self._set_busy(True)
        self.route_tab.set_status("Соединение с источником данных...")
        self.plan = None
        self.results = []
        self.picks = []
        self._last_note = ""
        self.route_tab.clear_results("Идёт расчёт...")

        self._worker = threading.Thread(
            target=self._calculate_worker,
            args=(settings, start, end, settings.jump_range, self.scorer),
            daemon=True,
        )
        self._worker.start()

    def _calculate_worker(
        self,
        settings: Settings,
        start_name: str,
        end_name: str,
        jump: float,
        scorer: Scorer,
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
            substitutions = []
            if start.name.casefold() != start_name.casefold():
                substitutions.append(
                    f"«{start_name}» найдена как «{start.name}»"
                )
            if end.name.casefold() != end_name.casefold():
                substitutions.append(f"«{end_name}» найдена как «{end.name}»")
            # A fuzzy match is fine, but the commander must know the route was
            # built to a different system than the one typed.
            ensure_target_beyond_bubble(end)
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
                f"Маршрут: {plan.total_jumps} прыжков, {len(plan.systems)} систем в коридоре",
            )
            results, notes = collect_candidates(
                galaxy,
                plan,
                scorer,
                min_probability=settings.min_probability,
                max_systems=settings.max_systems,
                progress=self._progress,
                cancel=self._cancel,
            )
            picks = top_planets(results, limit=10)
            if not results:
                notes.append(
                    "Кандидатов не найдено. Попробуйте расширить коридор, "
                    "увеличить дистанцию прыжка, снизить минимальную вероятность "
                    "или выбрать другую цель."
                )
            notes.extend(substitutions)
            notes.extend(getattr(galaxy, "warnings", []))
            note = " ".join(dict.fromkeys(notes))
            if note and results:
                note = "Готово, с замечаниями: " + note
            self._post("results", (plan, results, picks, note))
        except PlanCancelled:
            self._post("cancelled", None)
        except (PlannerError, GalaxyError, ValueError, OSError) as exc:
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
            messagebox.showinfo(
                "Донастроить", "Дождитесь завершения текущего расчёта"
            )
            return
        if not self.results:
            messagebox.showinfo("Донастроить", "Сначала рассчитайте маршрут")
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

        kind = "learned" if isinstance(self.scorer, LogisticScorer) else "prior"
        reported: list[SystemObservation] = []
        for system, count in entries:
            reported.append(
                SystemObservation(
                    system_id64=system.system.id64,
                    system_name=system.system.name,
                    found=count,
                    bodies=[scored.body for scored in system.bodies],
                    probabilities=[scored.probability for scored in system.bodies],
                    scorer_kind=kind,
                )
            )

        existing = self.observations.load()
        merged = merge_observations(existing, reported)
        try:
            self.observations.replace(merged)
        except OSError as exc:
            messagebox.showerror("Донастроить", f"Не удалось записать журнал: {exc}")
            return

        rows, used = build_training_rows(self.seed, merged)
        result = refit(self.model_store, rows)
        if result.ok and result.scorer is not None:
            self.scorer = result.scorer
            self._last_fit_reason = ""
            self._rescore()
            self.route_tab.clear_entries()
            metrics = result.scorer.metrics
            lines = [
                f"Записано систем: {len(reported)} "
                f"(в журнале {len(merged)}, учтено при обучении: {used})."
            ]
            if metrics.auc is not None:
                lines.append(f"AUC вне выборки: {metrics.auc:.3f}")
            if metrics.baseline_auc is not None:
                lines.append(f"AUC эвристики: {metrics.baseline_auc:.3f}")
            lines.append(
                f"Метки: {metrics.n_positives} находок, "
                f"{metrics.n_negatives} пустых планет."
            )
            if kind == "learned":
                lines.append("")
                lines.append(
                    "Внимание: положительные метки выбраны по ранжированию самой "
                    "модели, поэтому они её подтверждают, а не проверяют. "
                    "Честная проверка — системы, где находки отмечены до обучения."
                )
            lines.append("")
            lines.append("Проценты в таблицах пересчитаны по новым весам.")
            messagebox.showinfo("Модель дообучена", "\n".join(lines))
        else:
            self._last_fit_reason = result.reason
            messagebox.showwarning(
                "Пока рано обучать",
                result.reason
                + f"\n\nЗаписано систем: {len(reported)}. Отметки не потеряны — "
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
        self.route_tab.set_probability_caption(self._probability_caption())

    def _on_reset_model(self) -> None:
        if self._busy:
            messagebox.showinfo(
                "Сброс обучения", "Дождитесь завершения текущего расчёта"
            )
            return
        if not messagebox.askyesno(
            "Сброс обучения",
            "Удалить обученные веса и вернуться к эвристике?\n"
            "Журнал наблюдений останется — веса можно будет построить заново.",
        ):
            return
        self.model_store.clear()
        self.scorer = PriorScorer()
        self._last_fit_reason = ""
        if self.results:
            self._rescore()
        self._refresh_report()

    def _probability_caption(self) -> str:
        """What the percentages in the tables mean, in this state."""
        if isinstance(self.scorer, LogisticScorer):
            metrics = self.scorer.metrics
            head = (
                "Обученная логистическая модель на "
                f"{metrics.n_positives} находках и {metrics.n_negatives} пустых "
                "планетах. "
            )
            calibration = self.scorer.calibration
            if calibration is None:
                return head + (
                    "Калибровка не применена: проценты задают порядок планет, "
                    "но не измеряют частоту находок."
                )
            return head + (
                f"Проценты калиброваны (v{calibration.version}) на "
                f"{calibration.rows} отложенных телах с ECE "
                f"{calibration.ece_after:.2f}. Это оценка, а не гарантия."
            )
        return (
            "Вероятность — приор проекта (правила плюс подтверждённые находки), "
            "а не калиброванная вероятность: он задаёт порядок планет, но не "
            "измеряет частоту находок."
        )

    def _self_labelled(self, observations: list[SystemObservation]) -> int:
        return sum(1 for item in observations if item.scorer_kind == "learned")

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
        ]
        self_labelled = self._self_labelled(observations)
        if self_labelled:
            extra.append(
                f"Из них размечено самой моделью: {self_labelled} — такие метки "
                "подтверждают текущее ранжирование, а не проверяют его."
            )
        if self._last_fit_reason:
            extra.append(f"Последняя попытка обучения: {self._last_fit_reason}")
        if self.observations.warnings:
            extra.append(
                "Замечания к журналу наблюдений: "
                + "; ".join(self.observations.warnings)
            )
        if self.startup_warnings:
            extra.append(
                "Замечания к файлам профиля: "
                + "; ".join(self.startup_warnings)
            )
        extra.extend(
            [
                "",
                "Правила разметки:",
                "  • нашли N стратумов — положительными считаются N планет с "
                "наибольшей вероятностью в этой системе;",
                "  • вписали 0 — все показанные планеты системы считаются пустыми;",
                "  • пустое поле — систему не трогали и в обучение она не идёт.",
            ]
        )
        self.training_tab.set_report(report(self.scorer, extra="\n".join(extra)))
        self.route_tab.set_probability_caption(self._probability_caption())

    # ------------------------------------------------------------------ #
    # Export
    # ------------------------------------------------------------------ #

    def _export_rows(self) -> list[tuple[SystemCandidates, BodyScore, int]]:
        """Every scored body on the route, not just the top ten."""
        picks = self.picks or top_planets(self.results, limit=10)
        ranks = {
            (pick.system.id64, pick.body.id64): pick.rank for pick in picks
        }
        rows: list[tuple[SystemCandidates, BodyScore, int]] = []
        for system in self.results:
            for scored in system.bodies:
                rows.append(
                    (
                        system,
                        scored,
                        ranks.get((system.system.id64, scored.body.id64), 0),
                    )
                )
        rows.sort(key=lambda item: -item[1].probability)
        return rows

    def _on_export(self) -> None:
        if not self.results:
            messagebox.showinfo("Экспорт", "Сначала рассчитайте маршрут")
            return
        rows = self._export_rows()
        if not rows:
            messagebox.showinfo(
                "Экспорт",
                "В результатах нет ни одной планеты-кандидата: экспортировать нечего.",
            )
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
                        "Место в топ-10",
                    ]
                )
                for system, scored, rank in rows:
                    body = scored.body
                    writer.writerow(
                        [
                            system.system.name,
                            f"{system.distance_from_start:.0f}",
                            system.jumps,
                            body.name,
                            _number(body.temperature, 1),
                            _number(body.gravity, 3),
                            _number(body.pressure, 4),
                            body.atmosphere,
                            f"{scored.probability:.4f}",
                            scored.tier,
                            _number(body.distance_to_arrival, 0),
                            str(rank) if rank else "",
                        ]
                    )
        except OSError as exc:
            messagebox.showerror("Экспорт", str(exc))
            return
        self.route_tab.set_status(
            f"Сохранено планет: {len(rows)} (вся таблица, не только топ-10): {path}"
        )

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
            elif kind == "cancelled":
                self._set_busy(False)
                self.route_tab.clear_results("Расчёт отменён — таблица очищена")
            elif kind == "import_done":
                path, summary = payload
                self._after_import(path, summary)
            elif kind == "error":
                self._set_busy(False)
                # A failed run must not leave the previous route on screen, as
                # if those numbers belonged to the new request.
                self.route_tab.clear_results("Ошибка — таблица очищена")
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
            if isinstance(self.scorer, LogisticScorer)
            else "приор, без обучения"
        )
        base = (
            f"{plan.start.name} → {plan.end.name}: {plan.total_jumps} прыжков, "
            f"{plan.total_ly:.0f} св. лет. Модель: {model_note}."
        )
        status = note or base
        if note and plan.notes and not any(
            item in note for item in plan.notes
        ):
            status += " " + " ".join(plan.notes[:2])
        self._last_note = status
        self.route_tab.show_results(plan, results, picks, note=status)
        self.route_tab.set_probability_caption(self._probability_caption())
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


__all__ = [
    "MIN_TARGET_DISTANCE_FROM_SOL",
    "StratumApp",
    "ensure_target_beyond_bubble",
]

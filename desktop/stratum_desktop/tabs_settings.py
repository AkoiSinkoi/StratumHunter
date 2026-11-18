"""The "Настройки" tab: where the data comes from, how wide to search, theme."""

from __future__ import annotations

import tkinter as tk
from tkinter import ttk
from typing import Callable

from .modes import MODE_SPECS
from .settings import Settings
from .terraform import LANDABLE_CHOICES, SUBTYPES
from .theme import THEMES, Theme, get_theme
from .widgets import Card, add_backdrop

SOURCE_API = "api"
SOURCE_DATABASE = "database"
_ANY_SUBTYPE = "Любой"
_LANDABLE_LABELS = tuple(label for label, _ in LANDABLE_CHOICES)
_LANDABLE_BY_LABEL = {label: value for label, value in LANDABLE_CHOICES}
_LANDABLE_LABEL = {value: label for label, value in LANDABLE_CHOICES}


class SettingsTab(ttk.Frame):
    def __init__(
        self,
        master: tk.Misc,
        *,
        on_browse_database: Callable[[], None],
        on_import_dump: Callable[[], None],
        on_open_data_directory: Callable[[], None],
        on_save: Callable[[], None],
        on_theme_changed: Callable[[str], None] | None = None,
        on_download_database: Callable[[], None] | None = None,
        on_cancel_download: Callable[[], None] | None = None,
        on_open_services: Callable[[], None] | None = None,
        on_source_changed: Callable[[str], None] | None = None,
        on_browse_journal: Callable[[], None] | None = None,
        on_find_journal: Callable[[], None] | None = None,
        on_check_journal: Callable[[], None] | None = None,
        on_mode_changed: Callable[[str], None] | None = None,
        data_directory: str,
        theme: Theme | None = None,
    ) -> None:
        super().__init__(master, padding=10)
        self.theme = theme or get_theme(Settings().theme)
        self._on_save = on_save
        self._on_browse_database = on_browse_database
        self._on_import_dump = on_import_dump
        self._on_open_data_directory = on_open_data_directory
        self._on_theme_changed = on_theme_changed
        self._on_download_database = on_download_database
        self._on_cancel_download = on_cancel_download
        self._on_open_services = on_open_services
        self._on_source_changed = on_source_changed
        self._on_browse_journal = on_browse_journal
        self._on_find_journal = on_find_journal
        self._on_check_journal = on_check_journal
        self._on_mode_changed = on_mode_changed
        self._data_directory = data_directory
        self._busy = False
        self._downloading = False
        self.source_var = tk.StringVar(value=SOURCE_API)
        self.database_var = tk.StringVar()
        self.corridor_var = tk.StringVar(value="0")
        self.max_systems_var = tk.StringVar(value="200")
        self.base_url_var = tk.StringVar(value="https://spansh.co.uk/api")
        self.min_probability_var = tk.StringVar(value="0")
        self.extended_var = tk.BooleanVar(value=False)
        self.theme_var = tk.StringVar(value=Settings().theme)
        self.journal_var = tk.StringVar()
        self.journal_status_var = tk.StringVar(value="")
        self.mode_var = tk.StringVar(value="stratum")
        self.neutron_jump_var = tk.StringVar(value="20")
        self.neutron_use_var = tk.BooleanVar(value=True)
        self.terraform_start_var = tk.StringVar()
        self.terraform_radius_var = tk.StringVar(value="50")
        self.terraform_limit_var = tk.StringVar(value="50")
        self.terraform_subtype_var = tk.StringVar(value=_ANY_SUBTYPE)
        self.terraform_landable_var = tk.StringVar(
            value=_LANDABLE_LABEL["any"]
        )
        self.terraform_arrival_var = tk.StringVar()
        self.colonization_start_var = tk.StringVar()
        self.colonization_limit_var = tk.StringVar(value="50")
        self.colonization_hide_var = tk.BooleanVar(value=True)
        self.status_var = tk.StringVar(value="")
        self.database_var.trace_add("write", lambda *_args: self._sync_state())

        self._build()
        self._sync_state()
        add_backdrop(self, self.theme)

    # ------------------------------------------------------------------ #
    # Construction
    # ------------------------------------------------------------------ #

    def _build(self) -> None:
        """Lay the settings out as cards, the same grammar as the route page."""
        self.columnconfigure(0, weight=1, uniform="settings-column")
        self.columnconfigure(1, weight=1, uniform="settings-column")

        source_card = Card(
            self,
            title="Источник данных",
            note=(
                "Spansh API отвечает сразу, локальная база работает без сети. "
                "Дамп Spansh собирается в SQLite и переживает пропажу интернета."
            ),
            theme=self.theme,
        )
        source_card.grid(row=0, column=0, sticky="nsew", padx=(0, 6))
        source = source_card.body
        source.columnconfigure(1, weight=1)

        row = 0
        ttk.Radiobutton(
            source,
            text="Spansh API (по умолчанию, интернет нужен)",
            variable=self.source_var,
            value=SOURCE_API,
            command=self._source_selected,
            style="Card.TRadiobutton",
        ).grid(row=row, column=0, columnspan=3, sticky="w")
        row += 1
        ttk.Radiobutton(
            source,
            text="Локальная база SQLite (скачанный дамп Spansh)",
            variable=self.source_var,
            value=SOURCE_DATABASE,
            command=self._source_selected,
            style="Card.TRadiobutton",
        ).grid(row=row, column=0, columnspan=3, sticky="w", pady=(4, 0))
        row += 1
        # The path field starts at the left edge of the card, the way the
        # radios above it do, and its caption goes on the line below: a label
        # in the first column used to squeeze the field into the middle.
        self._database_entry = ttk.Entry(
            source,
            textvariable=self.database_var,
            style="Card.TEntry",
            width=52,
        )
        self._database_entry.grid(row=row, column=0, sticky="w", pady=(8, 0))
        self._database_button = ttk.Button(
            source, text="Обзор...", command=self._on_browse_database
        )
        self._database_button.grid(
            row=row, column=1, sticky="w", padx=(8, 0), pady=(8, 0)
        )
        row += 1
        ttk.Label(source, text="Файл базы", style="CardHint.TLabel").grid(
            row=row, column=0, sticky="w", pady=(4, 0)
        )
        row += 1
        ttk.Button(
            source,
            text="Собрать базу из дампа Spansh...",
            command=self._on_import_dump,
        ).grid(row=row, column=0, columnspan=3, sticky="w", pady=(8, 0))
        row += 1
        ttk.Label(
            source,
            text=(
                "Дамп: galaxy.json.gz / systems.json.gz из Spansh. "
                "Импорт потоковый, файл базы создаётся заново."
            ),
            style="CardHint.TLabel",
            wraplength=420,
            justify="left",
        ).grid(row=row, column=0, columnspan=3, sticky="w", pady=(2, 0))
        row += 1
        offline = ttk.Frame(source, style="Card.TFrame")
        offline.grid(row=row, column=0, columnspan=3, sticky="w", pady=(8, 0))
        self._download_button = ttk.Button(
            offline,
            text="Скачать базу для офлайна...",
            command=self._download_clicked,
        )
        self._download_button.grid(row=0, column=0)
        self._cancel_download_button = ttk.Button(
            offline,
            text="Отменить загрузку",
            command=self._cancel_download,
            state="disabled",
        )
        self._cancel_download_button.grid(row=0, column=1, padx=(8, 0))
        row += 1
        ttk.Label(
            source,
            text=(
                "Необязательно: скачать дамп по указанному адресу и сразу "
                "собрать локальную базу. Нужно, если интернет пропадает в "
                "полёте; загрузку можно отменить, частичный файл удаляется."
            ),
            style="CardHint.TLabel",
            wraplength=420,
            justify="left",
        ).grid(row=row, column=0, columnspan=3, sticky="w", pady=(2, 0))

        search_card = Card(
            self,
            title="Поиск",
            note=(
                "Коридор, потолок систем и порог вероятности. "
                "Значения применяются после сохранения."
            ),
            theme=self.theme,
        )
        search_card.grid(row=0, column=1, sticky="nsew", padx=(6, 0))
        search = search_card.body
        search.columnconfigure(1, weight=1)

        row = 0
        ttk.Label(search, text="Ширина коридора, св. лет", style="Card.TLabel").grid(
            row=row, column=0, sticky="w"
        )
        ttk.Entry(
            search,
            textvariable=self.corridor_var,
            width=10,
            style="Card.TEntry",
        ).grid(row=row, column=1, sticky="w", padx=(8, 0))
        ttk.Label(
            search,
            text="0 — взять равной дистанции прыжка",
            style="CardHint.TLabel",
        ).grid(row=row, column=2, sticky="w", padx=(10, 0))
        row += 1
        ttk.Label(search, text="Максимум систем в расчёте", style="Card.TLabel").grid(
            row=row, column=0, sticky="w", pady=(6, 0)
        )
        ttk.Entry(
            search,
            textvariable=self.max_systems_var,
            width=10,
            style="Card.TEntry",
        ).grid(row=row, column=1, sticky="w", padx=(8, 0), pady=(6, 0))
        ttk.Label(
            search,
            text="Больше систем — дольше расчёт; на API особенно",
            style="CardHint.TLabel",
        ).grid(row=row, column=2, sticky="w", padx=(10, 0), pady=(6, 0))
        row += 1
        ttk.Label(search, text="Минимальная вероятность", style="Card.TLabel").grid(
            row=row, column=0, sticky="w", pady=(6, 0)
        )
        ttk.Entry(
            search,
            textvariable=self.min_probability_var,
            width=10,
            style="Card.TEntry",
        ).grid(row=row, column=1, sticky="w", padx=(8, 0), pady=(6, 0))
        ttk.Label(
            search,
            text="0 — все планеты, 0.5 — только половина и выше",
            style="CardHint.TLabel",
            wraplength=230,
            justify="left",
        ).grid(row=row, column=2, sticky="w", padx=(10, 0), pady=(6, 0))
        row += 1
        ttk.Checkbutton(
            search,
            text="Расширенные атмосферы: CO2-rich, O2, Water",
            variable=self.extended_var,
            style="Card.TCheckbutton",
        ).grid(row=row, column=0, columnspan=3, sticky="w", pady=(10, 0))
        row += 1
        ttk.Label(
            search,
            text=(
                "По умолчанию только три ветки (NH3, CO2, SO2). "
                "Расширенные редки и добавляются в поиск лишь по этой галочке."
            ),
            style="CardHint.TLabel",
            wraplength=420,
            justify="left",
        ).grid(row=row, column=0, columnspan=3, sticky="w", pady=(2, 0))
        row += 1
        ttk.Label(search, text="Адрес API", style="Card.TLabel").grid(
            row=row, column=0, sticky="w", pady=(6, 0)
        )
        ttk.Entry(
            search,
            textvariable=self.base_url_var,
            style="Card.TEntry",
        ).grid(
            row=row, column=1, columnspan=2, sticky="ew", padx=(8, 0), pady=(6, 0)
        )
        row += 1
        checks = ttk.Frame(search, style="Card.TFrame")
        checks.grid(row=row, column=0, columnspan=3, sticky="w", pady=(12, 0))
        ttk.Button(
            checks,
            text="Статусы сервисов...",
            command=self._open_services,
        ).grid(row=0, column=0)
        ttk.Label(
            checks,
            text="Индикатор Live/Offline — в шапке окна.",
            style="CardHint.TLabel",
        ).grid(row=0, column=1, padx=(10, 0))

        interface_card = Card(
            self,
            title="Интерфейс",
            note="Тема применяется сразу, окно перерисовывается целиком.",
            theme=self.theme,
        )
        interface_card.grid(
            row=1, column=0, sticky="nsew", padx=(0, 6), pady=(10, 0)
        )
        interface = interface_card.body
        theme_row = ttk.Frame(interface, style="Card.TFrame")
        theme_row.grid(row=0, column=0, sticky="w")
        for index, theme in enumerate(THEMES.values()):
            ttk.Radiobutton(
                theme_row,
                text=theme.title,
                variable=self.theme_var,
                value=theme.name,
                command=self._theme_selected,
                style="Card.TRadiobutton",
            ).grid(row=0, column=index, sticky="w", padx=(0, 18))
        ttk.Label(
            interface,
            text=(
                "Тёмная тема — почти чёрное полотно с синим свечением в углах, "
                "ярко-зелёные заголовки и обводки."
            ),
            style="CardHint.TLabel",
            wraplength=420,
            justify="left",
        ).grid(row=1, column=0, sticky="w", pady=(8, 0))

        data_card = Card(
            self,
            title="Данные приложения",
            note="База, статистика и настройки лежат в одной папке.",
            theme=self.theme,
        )
        data_card.grid(
            row=1, column=1, sticky="nsew", padx=(6, 0), pady=(10, 0)
        )
        data = data_card.body
        data.columnconfigure(0, weight=1)
        ttk.Label(
            data,
            text=self._data_directory,
            style="CardHint.TLabel",
            wraplength=420,
            justify="left",
        ).grid(row=0, column=0, sticky="w")
        ttk.Button(
            data, text="Открыть папку", command=self._on_open_data_directory
        ).grid(row=1, column=0, sticky="w", pady=(8, 0))

        # The save action sits on the card surface, the same way the result
        # tabs sit on the results card: no full-width strip of its own, and
        # no plate floating over the board.
        data_actions = ttk.Frame(data, style="Card.TFrame")
        data_actions.grid(row=2, column=0, sticky="w", pady=(12, 0))
        ttk.Button(
            data_actions,
            text="Сохранить настройки",
            style="Accent.TButton",
            command=self._on_save,
        ).pack(side="left")
        ttk.Label(
            data_actions,
            textvariable=self.status_var,
            style="CardHint.TLabel",
            wraplength=240,
            justify="left",
        ).pack(side="left", padx=(10, 0))

        journal_card = Card(
            self,
            title="Журнал игры",
            note=(
                "Папка Elite Dangerous с файлами Journal.*.log. Пусто — "
                "искать в стандартном месте (Saved Games)."
            ),
            theme=self.theme,
        )
        journal_card.grid(
            row=2, column=0, columnspan=2, sticky="nsew", pady=(10, 0)
        )
        journal = journal_card.body
        journal.columnconfigure(0, weight=1)

        self._journal_entry = ttk.Entry(
            journal, textvariable=self.journal_var, style="Card.TEntry"
        )
        self._journal_entry.grid(row=0, column=0, sticky="ew")
        ttk.Button(
            journal, text="Обзор...", command=self._browse_journal
        ).grid(row=0, column=1, sticky="w", padx=(8, 0))
        ttk.Button(
            journal, text="Найти автоматически", command=self._find_journal
        ).grid(row=0, column=2, sticky="w", padx=(8, 0))
        ttk.Label(journal, text="Папка журналов", style="CardHint.TLabel").grid(
            row=1, column=0, sticky="w", pady=(4, 0)
        )

        journal_actions = ttk.Frame(journal, style="Card.TFrame")
        journal_actions.grid(
            row=2, column=0, columnspan=3, sticky="w", pady=(8, 0)
        )
        ttk.Button(
            journal_actions, text="Проверить", command=self._check_journal
        ).pack(side="left")
        ttk.Label(
            journal_actions,
            textvariable=self.journal_status_var,
            style="CardHint.TLabel",
            wraplength=820,
            justify="left",
        ).pack(side="left", padx=(10, 0))

        ttk.Label(
            journal,
            text=(
                "Приложение не пишет в папку игры и не трогает процесс: "
                "DSS сканируется вручную, сюда попадают уже готовые "
                "результаты."
            ),
            style="CardHint.TLabel",
            wraplength=980,
            justify="left",
        ).grid(row=3, column=0, columnspan=3, sticky="w", pady=(6, 0))

        mode_card = Card(
            self,
            title="Режим",
            note="Выбранный режим сразу сохраняется и открывает свою страницу.",
            theme=self.theme,
        )
        mode_card.grid(
            row=3, column=0, sticky="nsew", padx=(0, 6), pady=(10, 0)
        )
        mode = mode_card.body
        mode.columnconfigure(0, weight=1)
        for index, spec in enumerate(MODE_SPECS.values()):
            label = spec.title
            if spec.key == "colonization":
                label += " — свободные системы в 15 св. годах"
            elif spec.key == "terraform":
                label += " — поиск тел по terraforming_state"
            ttk.Radiobutton(
                mode,
                text=label,
                variable=self.mode_var,
                value=spec.key,
                command=self._mode_selected,
                style="Card.TRadiobutton",
            ).grid(row=index, column=0, sticky="w", pady=(0, 4))

        neutron_card = Card(
            self,
            title="Нейтронный маршрут",
            note=(
                "Значения по умолчанию для следующего запуска. Дальность и "
                "нейтроны можно менять и на экране режима."
            ),
            theme=self.theme,
        )
        neutron_card.grid(
            row=3, column=1, sticky="nsew", padx=(6, 0), pady=(10, 0)
        )
        neutron = neutron_card.body
        neutron.columnconfigure(1, weight=1)
        ttk.Checkbutton(
            neutron,
            text="Использовать нейтронные звёзды",
            variable=self.neutron_use_var,
            style="Card.TCheckbutton",
        ).grid(row=0, column=0, columnspan=2, sticky="w")
        ttk.Label(
            neutron, text="Дистанция прыжка, св. лет", style="Card.TLabel"
        ).grid(row=1, column=0, sticky="w", pady=(8, 0))
        ttk.Entry(
            neutron,
            textvariable=self.neutron_jump_var,
            width=10,
            style="Card.TEntry",
        ).grid(row=1, column=1, sticky="w", padx=(8, 0), pady=(8, 0))
        ttk.Label(
            neutron,
            text="Цель: минимум прыжков",
            style="CardHint.TLabel",
        ).grid(row=2, column=0, columnspan=2, sticky="w", pady=(8, 0))
        ttk.Label(
            neutron,
            text=(
                "Нейтронный маршрут строится только через Spansh API; "
                "цель обязательна."
            ),
            style="CardHint.TLabel",
            wraplength=420,
            justify="left",
        ).grid(row=3, column=0, columnspan=2, sticky="w", pady=(2, 0))

        terraform_card = Card(
            self,
            title="Терраформирование",
            note=(
                "Значения по умолчанию для следующего поиска. Радиус — вокруг "
                "стартовой системы; дальность прибытия — необязательный "
                "локальный фильтр."
            ),
            theme=self.theme,
        )
        terraform_card.grid(
            row=4, column=0, columnspan=2, sticky="nsew", pady=(10, 0)
        )
        terraform = terraform_card.body
        terraform.columnconfigure(1, weight=1)

        ttk.Label(
            terraform, text="Стартовая система", style="Card.TLabel"
        ).grid(row=0, column=0, sticky="w")
        ttk.Entry(
            terraform,
            textvariable=self.terraform_start_var,
            width=32,
            style="Card.TEntry",
        ).grid(row=0, column=1, sticky="w", padx=(8, 0))
        ttk.Label(
            terraform, text="Радиус, св. лет", style="Card.TLabel"
        ).grid(row=1, column=0, sticky="w", pady=(6, 0))
        ttk.Entry(
            terraform,
            textvariable=self.terraform_radius_var,
            width=10,
            style="Card.TEntry",
        ).grid(row=1, column=1, sticky="w", padx=(8, 0), pady=(6, 0))
        ttk.Label(
            terraform, text="Лимит результатов", style="Card.TLabel"
        ).grid(row=2, column=0, sticky="w", pady=(6, 0))
        ttk.Entry(
            terraform,
            textvariable=self.terraform_limit_var,
            width=10,
            style="Card.TEntry",
        ).grid(row=2, column=1, sticky="w", padx=(8, 0), pady=(6, 0))
        ttk.Label(
            terraform, text="Подтип", style="Card.TLabel"
        ).grid(row=3, column=0, sticky="w", pady=(6, 0))
        ttk.Combobox(
            terraform,
            textvariable=self.terraform_subtype_var,
            values=(_ANY_SUBTYPE, *SUBTYPES),
            state="readonly",
            width=30,
            style="Card.TCombobox",
        ).grid(row=3, column=1, sticky="w", padx=(8, 0), pady=(6, 0))
        ttk.Label(
            terraform, text="Посадка", style="Card.TLabel"
        ).grid(row=4, column=0, sticky="w", pady=(6, 0))
        ttk.Combobox(
            terraform,
            textvariable=self.terraform_landable_var,
            values=_LANDABLE_LABELS,
            state="readonly",
            width=22,
            style="Card.TCombobox",
        ).grid(row=4, column=1, sticky="w", padx=(8, 0), pady=(6, 0))
        ttk.Label(
            terraform,
            text="Дальность прибытия, св. секунд",
            style="Card.TLabel",
        ).grid(row=5, column=0, sticky="w", pady=(6, 0))
        ttk.Entry(
            terraform,
            textvariable=self.terraform_arrival_var,
            width=12,
            style="Card.TEntry",
        ).grid(row=5, column=1, sticky="w", padx=(8, 0), pady=(6, 0))
        ttk.Label(
            terraform,
            text=(
                "По умолчанию показываются только тела со статусом "
                "Terraformable; посадка и подтип не ограничены. Локальная "
                "база для этого режима не подходит."
            ),
            style="CardHint.TLabel",
            wraplength=980,
            justify="left",
        ).grid(row=6, column=0, columnspan=2, sticky="w", pady=(6, 0))

        colonization_card = Card(
            self,
            title="Колонизация",
            note=(
                "Значения по умолчанию для следующего поиска. Радиус — "
                "правило игры: 15 св. лет между станциями ветки."
            ),
            theme=self.theme,
        )
        colonization_card.grid(
            row=5, column=0, columnspan=2, sticky="nsew", pady=(10, 0)
        )
        colonization = colonization_card.body
        colonization.columnconfigure(1, weight=1)

        ttk.Label(
            colonization, text="Начальная система", style="Card.TLabel"
        ).grid(row=0, column=0, sticky="w")
        ttk.Entry(
            colonization,
            textvariable=self.colonization_start_var,
            width=32,
            style="Card.TEntry",
        ).grid(row=0, column=1, sticky="w", padx=(8, 0))
        ttk.Label(
            colonization, text="Лимит результатов", style="Card.TLabel"
        ).grid(row=1, column=0, sticky="w", pady=(6, 0))
        ttk.Entry(
            colonization,
            textvariable=self.colonization_limit_var,
            width=10,
            style="Card.TEntry",
        ).grid(row=1, column=1, sticky="w", padx=(8, 0), pady=(6, 0))
        ttk.Checkbutton(
            colonization,
            text="Скрывать системы с постоянным портом",
            variable=self.colonization_hide_var,
            style="Card.TCheckbutton",
        ).grid(row=2, column=0, columnspan=2, sticky="w", pady=(8, 0))
        ttk.Label(
            colonization,
            text=(
                "Кандидат: население 0, нет флага колонизации, нет требования "
                "пропуска, есть тела. Системы с постоянным портом — не новая "
                "претензия, поэтому по умолчанию скрыты. Локальная база для "
                "этого режима не подходит."
            ),
            style="CardHint.TLabel",
            wraplength=980,
            justify="left",
        ).grid(row=3, column=0, columnspan=2, sticky="w", pady=(6, 0))

    # ------------------------------------------------------------------ #

    def apply(self, settings: Settings) -> None:
        self.source_var.set(
            settings.source
            if settings.source in {SOURCE_API, SOURCE_DATABASE}
            else SOURCE_API
        )
        self.database_var.set(settings.database_path)
        self.journal_var.set(settings.journal_directory)
        self.corridor_var.set(f"{settings.corridor_ly:g}")
        self.max_systems_var.set(str(settings.max_systems))
        self.base_url_var.set(settings.base_url)
        self.min_probability_var.set(f"{settings.min_probability:g}")
        self.extended_var.set(settings.extended_atmospheres)
        self.theme_var.set(settings.theme)
        self.mode_var.set(settings.mode)
        self.neutron_jump_var.set(f"{settings.neutron_jump_range:g}")
        self.neutron_use_var.set(settings.neutron_use_neutron)
        self.apply_terraform(settings)
        self.apply_colonization(settings)
        self._sync_state()

    def apply_terraform(self, settings: Settings) -> None:
        self.terraform_start_var.set(settings.terraform_start_system)
        self.terraform_radius_var.set(f"{settings.terraform_radius_ly:g}")
        self.terraform_limit_var.set(str(settings.terraform_limit))
        self.terraform_subtype_var.set(
            settings.terraform_subtype or _ANY_SUBTYPE
        )
        self.terraform_landable_var.set(
            _LANDABLE_LABEL.get(
                settings.terraform_landable, _LANDABLE_LABEL["any"]
            )
        )
        arrival = settings.terraform_max_arrival_ls
        self.terraform_arrival_var.set(f"{arrival:g}" if arrival > 0 else "")

    def apply_colonization(self, settings: Settings) -> None:
        self.colonization_start_var.set(settings.colonization_start_system)
        self.colonization_limit_var.set(str(settings.colonization_limit))
        self.colonization_hide_var.set(settings.colonization_hide_occupied)

    def collect(self, settings: Settings) -> Settings:
        settings.source = (
            SOURCE_DATABASE if self.source_var.get() == SOURCE_DATABASE else SOURCE_API
        )
        settings.database_path = self.database_var.get().strip()
        settings.journal_directory = self.journal_var.get().strip()
        settings.corridor_ly = _as_float(self.corridor_var.get(), 0.0)
        settings.max_systems = max(1, int(_as_float(self.max_systems_var.get(), 200)))
        settings.base_url = (
            self.base_url_var.get().strip() or "https://spansh.co.uk/api"
        )
        probability = _as_float(self.min_probability_var.get(), 0.0)
        settings.min_probability = min(1.0, max(0.0, probability))
        settings.extended_atmospheres = bool(self.extended_var.get())
        theme = self.theme_var.get().strip().casefold()
        settings.theme = theme if theme in THEMES else settings.theme
        mode = self.mode_var.get()
        if mode in MODE_SPECS:
            settings.mode = mode
        settings.neutron_jump_range = min(
            200.0, max(1.0, _as_float(self.neutron_jump_var.get(), 20.0))
        )
        settings.neutron_use_neutron = bool(self.neutron_use_var.get())
        settings.terraform_start_system = (
            self.terraform_start_var.get().strip()
        )
        settings.terraform_radius_ly = min(
            500.0, max(1.0, _as_float(self.terraform_radius_var.get(), 50.0))
        )
        settings.terraform_limit = min(
            500, max(1, int(_as_float(self.terraform_limit_var.get(), 50.0)))
        )
        subtype = self.terraform_subtype_var.get().strip()
        settings.terraform_subtype = "" if subtype == _ANY_SUBTYPE else subtype
        settings.terraform_landable = _LANDABLE_BY_LABEL.get(
            self.terraform_landable_var.get(), "any"
        )
        settings.terraform_max_arrival_ls = max(
            0.0, _as_float(self.terraform_arrival_var.get(), 0.0)
        )
        settings.colonization_start_system = (
            self.colonization_start_var.get().strip()
        )
        settings.colonization_limit = min(
            200,
            max(
                1,
                int(_as_float(self.colonization_limit_var.get(), 50.0)),
            ),
        )
        settings.colonization_hide_occupied = bool(
            self.colonization_hide_var.get()
        )
        return settings

    def set_status(self, text: str) -> None:
        self.status_var.set(text)

    def set_journal_status(self, text: str) -> None:
        self.journal_status_var.set(text)

    def set_busy(self, busy: bool, *, downloading: bool = False) -> None:
        self._busy = busy
        self._downloading = downloading
        self._cancel_download_button.configure(
            state="normal" if busy and downloading else "disabled"
        )
        self._sync_state()

    def set_download_progress(self, text: str) -> None:
        self.status_var.set(text)

    def _download_clicked(self) -> None:
        if self._on_download_database is not None and not self._busy:
            self._on_download_database()

    def _cancel_download(self) -> None:
        if self._on_cancel_download is not None and self._busy:
            self._on_cancel_download()

    def _sync_state(self) -> None:
        enabled = "normal" if self.source_var.get() == SOURCE_DATABASE else "disabled"
        self._database_entry.configure(state=enabled)
        self._database_button.configure(state=enabled)
        # The download action exists for one situation: no local database has
        # been selected yet.  Once there is one, the settings point at it and
        # the extra button would only invite a surprise replacement.
        have_database = bool(self.database_var.get().strip())
        download_enabled = not self._busy and not have_database
        self._download_button.configure(
            state="normal" if download_enabled else "disabled"
        )

    def _source_selected(self) -> None:
        self._sync_state()
        if self._on_source_changed is not None:
            self._on_source_changed(self.source_var.get())

    def _open_services(self) -> None:
        if self._on_open_services is not None:
            self._on_open_services()

    def _browse_journal(self) -> None:
        if self._on_browse_journal is not None:
            self._on_browse_journal()

    def _find_journal(self) -> None:
        if self._on_find_journal is not None:
            self._on_find_journal()

    def _check_journal(self) -> None:
        if self._on_check_journal is not None:
            self._on_check_journal()

    def _theme_selected(self) -> None:
        if self._on_theme_changed is not None:
            self._on_theme_changed(self.theme_var.get())

    def _mode_selected(self) -> None:
        if self._on_mode_changed is not None:
            self._on_mode_changed(self.mode_var.get())


def _as_float(text: str, fallback: float) -> float:
    try:
        return float(text.replace(",", ".").strip())
    except ValueError:
        return fallback


__all__ = ["SOURCE_API", "SOURCE_DATABASE", "SettingsTab"]

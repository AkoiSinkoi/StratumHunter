"""Persisted settings and the on-disk layout of the app.

Everything the app writes lives under one directory so a user can back it up or
delete it without hunting through the profile:

* ``settings.json`` -- what the settings tab shows;
* ``observations.jsonl`` -- one line per system whose find count was entered;
* ``model.json`` -- the fitted weights;
* ``cache/`` -- Spansh responses, so a repeated route is instant.

``STRATUM_DATA_DIR`` overrides the location, which is what the tests use.

A malformed ``settings.json`` must never stop the app from starting, so every
field is coerced on load and anything unusable is reported as a warning
(:attr:`SettingsStore.warnings`) rather than silently replaced.
"""

from __future__ import annotations

import json
import os
import sys
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any

from .modes import mode_spec
from .schema import UnsupportedSchema, migrate, refusal, stamp
from .theme import THEMES, get_theme

APP_DIR_NAME = "StratumHunter"

#: Narration voices the bundled bank is generated for (ADR-0004).  Kept here so
#: settings validation does not import the audio module.
NARRATION_VOICES: dict[str, str] = {
    "dmitry": "Дмитрий (мужской)",
    "svetlana": "Светлана (женский)",
}
DEFAULT_NARRATION_VOICE = "dmitry"


def default_data_directory() -> Path:
    override = os.environ.get("STRATUM_DATA_DIR")
    if override:
        return Path(override)
    if sys.platform == "win32":
        base = os.environ.get("APPDATA")
        if base:
            return Path(base) / APP_DIR_NAME
    return Path.home() / f".{APP_DIR_NAME.casefold()}"


def resource_path(*parts: str) -> Path:
    """Locate bundled read-only data, both from source and from a PyInstaller EXE."""
    base = getattr(sys, "_MEIPASS", None)
    if base:
        return Path(base).joinpath("stratum_desktop", *parts)
    return Path(__file__).resolve().parent.joinpath(*parts)


@dataclass
class Settings:
    source: str = "api"  # "api" | "database"
    database_path: str = ""
    # Empty means "use the standard Saved Games location"; the game writes
    # journals there, and OneDrive can redirect that folder out of the profile.
    journal_directory: str = ""
    jump_range: float = 20.0
    corridor_ly: float = 0.0  # 0 means "same as the jump range"
    min_probability: float = 0.0
    max_systems: int = 200
    #: Off by default: the three extended branches are rare and would otherwise
    #: dominate the ten-stop tour with low-value bodies.
    extended_atmospheres: bool = False
    #: L-5: offer one clearly marked verification stop outside the route.  Off
    #: by default; the training tab owns the switch.
    training_mode: bool = False
    #: Which question the tour answers.
    #:
    #: ``True`` -- bonus hunt: a body is offered only when the journal proves its
    #: x5 first-footfall bonus is still there and the FSS found an allowed number
    #: of genera (2, 5, 6 or 7).
    #:
    #: ``False`` -- parameter survey: rank bodies by their own figures.  This is
    #: the mode for the frontier, where the commander flies deliberately beyond
    #: the last surveyed systems; there nobody has landed, so every footfall is
    #: unknown by definition and the strict rule would return nothing at all.
    require_free_footfall: bool = True
    #: Cross-check the date argument against Spansh's ``updated_at``.  On by
    #: default, but the answer never depends on it: the host times out on some
    #: lines, and a route must not stop for an optional second opinion.
    use_spansh_safety: bool = True
    #: Drop bodies the FSS proved have no biology at all.
    #:
    #: On by default.  The model ranks on physics alone, and physics does not say
    #: whether anything grows there: the top pick in `Byua Aim KT-F d12-119` was
    #: 172 K thin sulphur dioxide at p=0.846 with zero biological signals.  A body
    #: whose count is unknown is kept -- silence is not zero.
    require_biology: bool = True
    #: P2: allow rank-bucket IPS weights in the fit.  Off by default; the bias
    #: report still refuses them below 20 labels or an unstable effective
    #: sample, so switching this on cannot reweight a thin dataset.
    ips_weighting: bool = False
    base_url: str = "https://spansh.co.uk/api"
    start_system: str = ""
    end_system: str = ""
    theme: str = "dark"
    mode: str = "stratum"
    # Neutron keeps its own values: switching modes must not rewrite the
    # Stratum fields above, and a mandatory neutron destination must survive.
    neutron_start_system: str = ""
    neutron_end_system: str = ""
    neutron_jump_range: float = 20.0
    neutron_use_neutron: bool = True
    neutron_objective: str = "min_jumps"
    #: How hard ``economical`` leans towards fuel over jump count: 100 asks for
    #: the least fuel, 0 for the closest to the jump-count optimum.  Ignored
    #: when the objective is ``min_jumps``, which has no such trade.
    neutron_efficiency: int = 50
    neutron_use_injections: bool = False
    # Terraform owns its inputs too: it is a radius search with no destination,
    # and the mode's defaults must not overwrite the route fields.
    terraform_start_system: str = ""
    terraform_radius_ly: float = 50.0
    terraform_limit: int = 50
    terraform_subtype: str = ""
    terraform_landable: str = "any"
    #: Celestial body search has no range filter on this field, so the screen
    #: applies it locally.  Zero means "no ceiling".
    terraform_max_arrival_ls: float = 0.0
    # Colonisation owns its inputs too.  The radius is a game rule fixed at
    # 15 ly, so it is not a setting; the anchor, result limit and the "hide
    # systems with a permanent port" switch are.
    colonization_start_system: str = ""
    colonization_limit: int = 50
    colonization_hide_occupied: bool = True
    # Narration (ADR-0004): the spoken bank is generated at build time, so the
    # only settings are which voice, whether it speaks, and how rarely.  Off by
    # default: a narrator that talks over the game uninvited is worse than none.
    narration_enabled: bool = False
    narration_voice: str = "dmitry"
    #: Minimum seconds between two spoken lines, so a batch of FSS results does
    #: not turn into a queue of overlapping phrases.
    narration_min_interval: float = 3.0
    #: Speak the signal count before the verdict ("два сигнала…").
    narration_signal_count: bool = True
    #: The click-through HUD over the game.  Off by default: a panel that
    #: covers the game uninvited is worse than no panel, and it only has
    #: something to show once the FSS has produced a candidate.
    overlay_enabled: bool = False
    #: Draw the HUD against the game window's rect instead of the screen.
    #: Meaningful only when the game runs windowed or borderless.
    overlay_follow_game: bool = True
    #: Rows shown; past a dozen the panel covers more sky than it explains.
    overlay_max_rows: int = 8
    #: Offer the pages this build keeps hidden, for a commander who wants to
    #: look at work in progress.  Off by default: the pages are hidden because
    #: they are unfinished, and showing them silently would be worse than not
    #: building them -- but a setting is honest, and hiding a page with no way
    #: to reach it makes the reason invisible.
    show_unfinished_pages: bool = False

    @property
    def corridor(self) -> float:
        return self.corridor_ly if self.corridor_ly > 0 else self.jump_range

    @property
    def database(self) -> Path | None:
        if self.source != "database" or not self.database_path.strip():
            return None
        return Path(self.database_path.strip())

    def to_dict(self) -> dict[str, object]:
        return asdict(self)

    @classmethod
    def from_dict(cls, payload: dict[str, Any]) -> Settings:
        """Build settings from untrusted JSON, falling back field by field."""
        return cls.coerce(payload)[0]

    @classmethod
    def coerce(cls, payload: dict[str, Any]) -> tuple[Settings, list[str]]:
        """Coerce ``payload`` field by field; return settings and problems.

        A single wrong type used to propagate into the widgets (``jump_range``
        holding ``"20"`` turned every arithmetic comparison into a TypeError),
        so each field is converted here and a bad one falls back to its default
        with a message the caller can show.
        """
        defaults = cls()
        problems: list[str] = []

        def number(
            key: str, minimum: float, maximum: float | None = None
        ) -> float:
            raw = payload.get(key, getattr(defaults, key))
            value = _as_float(raw)
            if value is None or value < minimum or (
                maximum is not None and value > maximum
            ):
                problems.append(
                    f"«{key}»: значение {raw!r} недопустимо, взято "
                    f"{getattr(defaults, key)!r}"
                )
                return float(getattr(defaults, key))
            return value

        def text(key: str) -> str:
            raw = payload.get(key, getattr(defaults, key))
            if not isinstance(raw, str):
                problems.append(f"«{key}»: ожидался текст, взято {raw!r}")
                return str(getattr(defaults, key))
            return raw

        def voice_name(raw: object) -> str:
            """A known narration voice, or the default with a named warning."""
            name = str(raw or "").strip().casefold()
            if name in NARRATION_VOICES:
                return name
            if name:
                problems.append(
                    f"«narration_voice»: неизвестный голос {raw!r}, "
                    f"взят {DEFAULT_NARRATION_VOICE}"
                )
            return DEFAULT_NARRATION_VOICE

        def boolean(key: str) -> bool:
            raw = payload.get(key, getattr(defaults, key))
            if not isinstance(raw, bool):
                problems.append(
                    f"«{key}»: ожидалось true или false, взято {raw!r}"
                )
                return bool(getattr(defaults, key))
            return raw

        def one_of(key: str, *allowed: str) -> str:
            raw = payload.get(key, getattr(defaults, key))
            if raw not in allowed:
                problems.append(
                    f"«{key}»: значение {raw!r} недопустимо, взято "
                    f"{getattr(defaults, key)!r}"
                )
                return str(getattr(defaults, key))
            return str(raw)

        source = payload.get("source", defaults.source)
        if source not in {"api", "database"}:
            problems.append(f"«source»: неизвестный источник {source!r}, взято «api»")
            source = "api"

        theme = payload.get("theme", defaults.theme)
        if not isinstance(theme, str) or theme.strip().casefold() not in THEMES:
            problems.append(
                f"«theme»: неизвестная тема {theme!r}, взята тёмная"
            )
            theme = get_theme(None).name
        else:
            theme = theme.strip().casefold()

        mode = mode_spec(payload.get("mode", defaults.mode))
        if mode.problem:
            problems.append(mode.problem)

        max_systems = payload.get("max_systems", defaults.max_systems)
        max_systems_value = _as_int(max_systems)
        if max_systems_value is None or max_systems_value < 1:
            problems.append(
                f"«max_systems»: значение {max_systems!r} недопустимо, взято "
                f"{defaults.max_systems}"
            )
            max_systems_value = defaults.max_systems

        terraform_limit = payload.get("terraform_limit", defaults.terraform_limit)
        terraform_limit_value = _as_int(terraform_limit)
        if terraform_limit_value is None or not 1 <= terraform_limit_value <= 500:
            problems.append(
                f"«terraform_limit»: значение {terraform_limit!r} недопустимо, "
                f"взято {defaults.terraform_limit}"
            )
            terraform_limit_value = defaults.terraform_limit

        terraform_landable = payload.get(
            "terraform_landable", defaults.terraform_landable
        )
        if terraform_landable not in {"any", "landable", "not_landable"}:
            problems.append(
                f"«terraform_landable»: значение {terraform_landable!r} "
                f"недопустимо, взято {defaults.terraform_landable!r}"
            )
            terraform_landable = defaults.terraform_landable

        # Keep this ceiling in step with ``colonization.MAX_LIMIT``.  Importing
        # the mode module here would drag galaxy/httpx into settings for one
        # integer, so the number is repeated with a test pinning the pair.
        colonization_limit = payload.get(
            "colonization_limit", defaults.colonization_limit
        )
        colonization_limit_value = _as_int(colonization_limit)
        if (
            colonization_limit_value is None
            or not 1 <= colonization_limit_value <= 200
        ):
            problems.append(
                f"«colonization_limit»: значение {colonization_limit!r} "
                f"недопустимо, взято {defaults.colonization_limit}"
            )
            colonization_limit_value = defaults.colonization_limit

        settings = cls(
            source=str(source),
            database_path=text("database_path"),
            journal_directory=text("journal_directory"),
            jump_range=number("jump_range", minimum=1.0),
            corridor_ly=number("corridor_ly", minimum=0.0),
            min_probability=number("min_probability", minimum=0.0, maximum=1.0),
            max_systems=max_systems_value,
            extended_atmospheres=boolean("extended_atmospheres"),
            training_mode=boolean("training_mode"),
            require_free_footfall=boolean("require_free_footfall"),
            require_biology=boolean("require_biology"),
            ips_weighting=boolean("ips_weighting"),
            base_url=text("base_url").strip() or defaults.base_url,
            start_system=text("start_system"),
            end_system=text("end_system"),
            theme=str(theme),
            mode=str(mode.key),
            neutron_start_system=text("neutron_start_system"),
            neutron_end_system=text("neutron_end_system"),
            neutron_jump_range=number(
                "neutron_jump_range", minimum=1.0, maximum=200.0
            ),
            neutron_use_neutron=boolean("neutron_use_neutron"),
            neutron_objective=one_of(
                "neutron_objective", "min_jumps", "economical"
            ),
            neutron_efficiency=max(
                0,
                min(
                    100,
                    _as_int(payload.get("neutron_efficiency"))
                    or defaults.neutron_efficiency,
                ),
            ),
            neutron_use_injections=boolean("neutron_use_injections"),
            terraform_start_system=text("terraform_start_system"),
            terraform_radius_ly=number(
                "terraform_radius_ly", minimum=1.0, maximum=500.0
            ),
            terraform_limit=terraform_limit_value,
            terraform_subtype=" ".join(text("terraform_subtype").split()),
            terraform_landable=str(terraform_landable),
            terraform_max_arrival_ls=number(
                "terraform_max_arrival_ls", minimum=0.0
            ),
            colonization_start_system=text("colonization_start_system"),
            colonization_limit=colonization_limit_value,
            colonization_hide_occupied=boolean("colonization_hide_occupied"),
            narration_enabled=boolean("narration_enabled"),
            narration_voice=voice_name(payload.get("narration_voice", defaults.narration_voice)),
            narration_min_interval=number(
                "narration_min_interval", minimum=0.5, maximum=30.0
            ),
            narration_signal_count=boolean("narration_signal_count"),
            overlay_enabled=boolean("overlay_enabled"),
            overlay_follow_game=boolean("overlay_follow_game"),
            overlay_max_rows=max(
                1,
                min(
                    20,
                    _as_int(payload.get("overlay_max_rows"))
                    or defaults.overlay_max_rows,
                ),
            ),
            show_unfinished_pages=boolean("show_unfinished_pages"),
            use_spansh_safety=boolean("use_spansh_safety"),
        )
        return settings, problems


class SettingsStore:
    def __init__(self, directory: Path | None = None) -> None:
        self.directory = directory or default_data_directory()
        self.path = self.directory / "settings.json"
        #: Problems found while loading the file, for the caller to display.
        self.warnings: list[str] = []

    def ensure_directory(self) -> Path:
        self.directory.mkdir(parents=True, exist_ok=True)
        return self.directory

    def load(self) -> Settings:
        self.warnings = []
        try:
            with self.path.open("r", encoding="utf-8-sig") as handle:
                payload = json.load(handle)
        except FileNotFoundError:
            return Settings()
        except (OSError, ValueError) as exc:
            self.warnings.append(
                f"файл настроек не прочитан ({exc.__class__.__name__}), "
                "взяты значения по умолчанию"
            )
            return Settings()
        if not isinstance(payload, dict):
            self.warnings.append(
                "файл настроек содержит не объект, взяты значения по умолчанию"
            )
            return Settings()
        try:
            payload = migrate(payload)
        except UnsupportedSchema as exc:
            self.warnings.append(refusal("файл настроек", exc))
            return Settings()
        settings, problems = Settings.coerce(payload)
        self.warnings.extend(problems)
        return settings

    def save(self, settings: Settings) -> None:
        self.ensure_directory()
        temporary = self.path.with_suffix(".tmp")
        with temporary.open("w", encoding="utf-8") as handle:
            json.dump(
                stamp(settings.to_dict()), handle, ensure_ascii=False, indent=2
            )
        temporary.replace(self.path)


def _as_float(value: Any) -> float | None:
    if value is None or isinstance(value, bool):
        return None
    try:
        result = float(value)
    except (TypeError, ValueError):
        return None
    if result != result or result in (float("inf"), float("-inf")):
        return None
    return result


def _as_int(value: Any) -> int | None:
    if value is None or isinstance(value, bool):
        return None
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


__all__ = [
    "Settings",
    "SettingsStore",
    "default_data_directory",
    "resource_path",
]

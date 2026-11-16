"""Persisted settings and the on-disk layout of the app.

Everything the app writes lives under one directory so a user can back it up or
delete it without hunting through the profile:

* ``settings.json`` -- what the settings tab shows;
* ``observations.jsonl`` -- one line per system whose find count was entered;
* ``model.json`` -- the fitted weights;
* ``cache/`` -- Spansh responses, so a repeated route is instant.

``STRATUM_DATA_DIR`` overrides the location, which is what the tests use.
"""

from __future__ import annotations

import json
import os
import sys
from dataclasses import asdict, dataclass
from pathlib import Path

APP_DIR_NAME = "StratumHunter"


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
    jump_range: float = 20.0
    corridor_ly: float = 0.0  # 0 means "same as the jump range"
    min_probability: float = 0.0
    max_systems: int = 200
    base_url: str = "https://spansh.co.uk/api"
    start_system: str = ""
    end_system: str = ""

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
    def from_dict(cls, payload: dict[str, object]) -> Settings:
        settings = cls()
        for key in cls.__dataclass_fields__:
            if key in payload:
                setattr(settings, key, payload[key])
        return settings


class SettingsStore:
    def __init__(self, directory: Path | None = None) -> None:
        self.directory = directory or default_data_directory()
        self.path = self.directory / "settings.json"

    def ensure_directory(self) -> Path:
        self.directory.mkdir(parents=True, exist_ok=True)
        return self.directory

    def load(self) -> Settings:
        try:
            with self.path.open("r", encoding="utf-8") as handle:
                payload = json.load(handle)
        except (OSError, ValueError):
            return Settings()
        if not isinstance(payload, dict):
            return Settings()
        try:
            settings = Settings.from_dict(payload)
        except (TypeError, ValueError):
            return Settings()
        if settings.source not in {"api", "database"}:
            settings.source = "api"
        return settings

    def save(self, settings: Settings) -> None:
        self.ensure_directory()
        temporary = self.path.with_suffix(".tmp")
        with temporary.open("w", encoding="utf-8") as handle:
            json.dump(settings.to_dict(), handle, ensure_ascii=False, indent=2)
        temporary.replace(self.path)


__all__ = [
    "Settings",
    "SettingsStore",
    "default_data_directory",
    "resource_path",
]

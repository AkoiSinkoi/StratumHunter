from __future__ import annotations

import json
from pathlib import Path

from stratum_desktop.settings import (
    Settings,
    SettingsStore,
    default_data_directory,
    resource_path,
)


def test_data_directory_follows_the_environment(monkeypatch, tmp_path: Path) -> None:
    monkeypatch.setenv("STRATUM_DATA_DIR", str(tmp_path / "custom"))
    assert default_data_directory() == tmp_path / "custom"


def test_settings_are_api_first_by_default() -> None:
    settings = Settings()
    assert settings.source == "api"
    assert settings.database is None
    assert settings.jump_range == 20.0


def test_corridor_defaults_to_the_jump_range() -> None:
    settings = Settings(jump_range=31.5)
    assert settings.corridor == 31.5
    settings.corridor_ly = 60.0
    assert settings.corridor == 60.0


def test_database_path_is_only_used_in_database_mode(tmp_path: Path) -> None:
    database = tmp_path / "galaxy.db"
    settings = Settings(source="database", database_path=str(database))
    assert settings.database == database

    settings.database_path = "   "
    assert settings.database is None

    settings.database_path = str(database)
    settings.source = "api"
    assert settings.database is None


def test_store_returns_defaults_without_a_file(tmp_path: Path) -> None:
    store = SettingsStore(tmp_path)
    assert store.load() == Settings()


def test_store_roundtrip(tmp_path: Path) -> None:
    store = SettingsStore(tmp_path)
    settings = Settings(
        source="database",
        database_path=str(tmp_path / "galaxy.db"),
        jump_range=42.5,
        corridor_ly=60.0,
        max_systems=500,
        start_system="Sol",
        end_system="Colonia",
    )

    store.save(settings)

    assert store.load() == settings
    assert (tmp_path / "settings.json").is_file()


def test_store_ignores_unknown_keys(tmp_path: Path) -> None:
    store = SettingsStore(tmp_path)
    store.save(Settings(jump_range=25.0))
    payload = json.loads(store.path.read_text(encoding="utf-8"))
    payload["legacy_field"] = "ignore me"
    store.path.write_text(json.dumps(payload), encoding="utf-8")

    assert store.load().jump_range == 25.0


def test_store_survives_broken_json(tmp_path: Path) -> None:
    store = SettingsStore(tmp_path)
    store.path.write_text("{ это не json", encoding="utf-8")
    assert store.load() == Settings()


def test_store_coerces_an_unknown_source_to_api(tmp_path: Path) -> None:
    store = SettingsStore(tmp_path)
    store.path.write_text(json.dumps({"source": "carrier-pigeon"}), encoding="utf-8")
    assert store.load().source == "api"


def test_store_creates_the_directory_on_save(tmp_path: Path) -> None:
    directory = tmp_path / "nested" / "app"
    store = SettingsStore(directory)
    store.save(Settings())

    assert directory.is_dir()


def test_seed_data_is_bundled() -> None:
    seed = resource_path("data", "seed_positives.jsonl")
    assert seed.is_file()
    assert seed.stat().st_size > 0

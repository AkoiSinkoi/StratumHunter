from __future__ import annotations

import json
from pathlib import Path

import pytest

from stratum_desktop.schema import CURRENT_SCHEMA_VERSION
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
    assert settings.theme == "dark"
    assert settings.mode == "stratum"
    assert settings.neutron_jump_range == 20.0
    assert settings.neutron_use_neutron is True
    assert settings.neutron_objective == "min_jumps"
    assert settings.neutron_use_injections is False
    assert settings.extended_atmospheres is False
    assert settings.ips_weighting is False
    assert settings.terraform_start_system == ""
    assert settings.terraform_radius_ly == 50.0
    assert settings.terraform_limit == 50
    assert settings.terraform_subtype == ""
    assert settings.terraform_landable == "any"
    assert settings.terraform_max_arrival_ls == 0.0
    assert settings.colonization_start_system == ""
    assert settings.colonization_limit == 50
    assert settings.colonization_hide_occupied is True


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


def test_coerce_reports_every_bad_field_and_keeps_the_good_ones() -> None:
    settings, problems = Settings.coerce(
        {
            "jump_range": "не число",
            "min_probability": 2.5,
            "max_systems": 0,
            "theme": "neon",
            "start_system": "Sol",
            "end_system": 42,
        }
    )

    assert settings.jump_range == 20.0
    assert settings.min_probability == 0.0
    assert settings.max_systems == 200
    assert settings.theme == "dark"
    assert settings.start_system == "Sol"
    assert settings.end_system == ""
    assert len(problems) == 5


def test_coerce_accepts_a_complete_valid_payload() -> None:
    settings, problems = Settings.coerce(
        {
            "source": "database",
            "database_path": "D:/galaxy.db",
            "jump_range": 55,
            "corridor_ly": 80,
            "min_probability": 0.12,
            "max_systems": 300,
            "base_url": "https://spansh.co.uk/api",
            "start_system": "Sol",
            "end_system": "Sagittarius A*",
            "theme": "DARK",
        }
    )

    assert problems == []
    assert settings.jump_range == 55.0
    assert settings.corridor_ly == 80.0
    assert settings.min_probability == pytest.approx(0.12)
    assert settings.theme == "dark"


def test_store_reports_a_broken_value_as_a_warning(tmp_path: Path) -> None:
    store = SettingsStore(tmp_path)
    store.path.write_text(json.dumps({"jump_range": -5}), encoding="utf-8")

    settings = store.load()

    assert settings.jump_range == 20.0
    assert any("jump_range" in item for item in store.warnings)


def test_store_reads_a_file_with_a_byte_order_mark(tmp_path: Path) -> None:
    # Notepad saves UTF-8 with a BOM; json.load refuses it without utf-8-sig.
    store = SettingsStore(tmp_path)
    store.path.write_bytes(
        b"\xef\xbb\xbf" + json.dumps({"jump_range": 33}).encode("utf-8")
    )

    assert store.load().jump_range == 33.0



def test_store_creates_the_directory_on_save(tmp_path: Path) -> None:
    directory = tmp_path / "nested" / "app"
    store = SettingsStore(directory)
    store.save(Settings())

    assert directory.is_dir()


def test_store_writes_the_schema_version(tmp_path: Path) -> None:
    store = SettingsStore(tmp_path)
    store.save(Settings(jump_range=25.0))

    payload = json.loads(store.path.read_text(encoding="utf-8"))

    assert payload["schema_version"] == CURRENT_SCHEMA_VERSION


def test_store_reads_a_legacy_file_and_restamps_it(tmp_path: Path) -> None:
    store = SettingsStore(tmp_path)
    store.path.write_text(json.dumps({"jump_range": 31}), encoding="utf-8")

    assert store.load().jump_range == 31.0
    assert store.warnings == []

    store.save(store.load())
    payload = json.loads(store.path.read_text(encoding="utf-8"))
    assert payload["schema_version"] == CURRENT_SCHEMA_VERSION


def test_store_migrates_a_v1_jump_range_into_the_neutron_range(
    tmp_path: Path,
) -> None:
    store = SettingsStore(tmp_path)
    store.path.write_text(
        json.dumps({"schema_version": 1, "jump_range": 78}), encoding="utf-8"
    )

    settings = store.load()

    assert settings.jump_range == 78.0
    assert settings.neutron_jump_range == 78.0
    assert settings.mode == "stratum"
    assert store.warnings == []


def test_store_roundtrips_the_selected_mode(tmp_path: Path) -> None:
    store = SettingsStore(tmp_path)
    store.save(
        Settings(
            mode="neutron",
            neutron_start_system="Sol",
            neutron_end_system="Colonia",
            neutron_jump_range=49.6,
            neutron_use_neutron=False,
        )
    )

    settings = store.load()

    assert settings.mode == "neutron"
    assert settings.neutron_start_system == "Sol"
    assert settings.neutron_end_system == "Colonia"
    assert settings.neutron_jump_range == pytest.approx(49.6)
    assert settings.neutron_use_neutron is False


def test_store_roundtrips_the_extended_atmospheres_flag(tmp_path: Path) -> None:
    store = SettingsStore(tmp_path)
    store.save(Settings(extended_atmospheres=True))

    assert store.load().extended_atmospheres is True


def test_store_roundtrips_the_ips_weighting_flag(tmp_path: Path) -> None:
    store = SettingsStore(tmp_path)
    store.save(Settings(ips_weighting=True))

    assert store.load().ips_weighting is True


def test_the_ips_weighting_flag_must_be_a_bool() -> None:
    settings, problems = Settings.coerce({"ips_weighting": "yes"})

    assert settings.ips_weighting is False
    assert any("ips_weighting" in problem for problem in problems)


def test_the_extended_atmospheres_flag_must_be_a_bool() -> None:
    settings, problems = Settings.coerce({"extended_atmospheres": "yes"})

    assert settings.extended_atmospheres is False
    assert any("extended_atmospheres" in problem for problem in problems)


def test_an_unknown_mode_warns_and_falls_back_to_stratum() -> None:
    settings, problems = Settings.coerce({"mode": "fastest"})

    assert settings.mode == "stratum"
    assert any("mode" in problem for problem in problems)


def test_a_bad_neutron_range_warns_and_falls_back_to_twenty() -> None:
    settings, problems = Settings.coerce({"neutron_jump_range": "много"})

    assert settings.neutron_jump_range == 20.0
    assert any("neutron_jump_range" in problem for problem in problems)


def test_a_string_boolean_is_not_silently_coerced() -> None:
    settings, problems = Settings.coerce({"neutron_use_neutron": "false"})

    assert settings.neutron_use_neutron is True  # the default, not bool("false")
    assert any("neutron_use_neutron" in problem for problem in problems)


def test_an_unsupported_neutron_objective_warns() -> None:
    settings, problems = Settings.coerce({"neutron_objective": "fastest"})

    assert settings.neutron_objective == "min_jumps"
    assert any("neutron_objective" in problem for problem in problems)


def test_a_bad_terraform_radius_warns_and_falls_back() -> None:
    settings, problems = Settings.coerce({"terraform_radius_ly": "много"})

    assert settings.terraform_radius_ly == 50.0
    assert any("terraform_radius_ly" in problem for problem in problems)


def test_a_bad_terraform_limit_warns_and_falls_back() -> None:
    settings, problems = Settings.coerce({"terraform_limit": 0})

    assert settings.terraform_limit == 50
    assert any("terraform_limit" in problem for problem in problems)


def test_a_bad_terraform_landable_warns_and_falls_back() -> None:
    settings, problems = Settings.coerce({"terraform_landable": "maybe"})

    assert settings.terraform_landable == "any"
    assert any("terraform_landable" in problem for problem in problems)


def test_a_bad_terraform_arrival_warns_and_falls_back() -> None:
    settings, problems = Settings.coerce({"terraform_max_arrival_ls": "много"})

    assert settings.terraform_max_arrival_ls == 0.0
    assert any("terraform_max_arrival_ls" in problem for problem in problems)


def test_a_bad_colonization_limit_warns_and_falls_back() -> None:
    settings, problems = Settings.coerce({"colonization_limit": 0})

    assert settings.colonization_limit == 50
    assert any("colonization_limit" in problem for problem in problems)


def test_a_string_boolean_colonization_switch_is_not_silently_coerced() -> None:
    settings, problems = Settings.coerce({"colonization_hide_occupied": "false"})

    assert settings.colonization_hide_occupied is True
    assert any("colonization_hide_occupied" in problem for problem in problems)


def test_colonization_limit_ceiling_matches_the_mode() -> None:
    # Settings repeats the ceiling to stay free of galaxy/httpx imports; this
    # pair must not drift apart.
    from stratum_desktop.colonization import MAX_LIMIT

    accepted, problems = Settings.coerce({"colonization_limit": MAX_LIMIT})
    assert accepted.colonization_limit == MAX_LIMIT
    assert not any("colonization_limit" in problem for problem in problems)

    refused, problems = Settings.coerce(
        {"colonization_limit": MAX_LIMIT + 1}
    )
    assert refused.colonization_limit == 50
    assert any("colonization_limit" in problem for problem in problems)


def test_store_roundtrips_the_colonization_defaults(tmp_path: Path) -> None:
    store = SettingsStore(tmp_path)
    store.save(
        Settings(
            colonization_start_system="Sol",
            colonization_limit=25,
            colonization_hide_occupied=False,
        )
    )

    loaded = store.load()

    assert loaded.colonization_start_system == "Sol"
    assert loaded.colonization_limit == 25
    assert loaded.colonization_hide_occupied is False


def test_store_refuses_a_newer_schema(tmp_path: Path) -> None:
    store = SettingsStore(tmp_path)
    store.path.write_text(
        json.dumps(
            {
                "schema_version": CURRENT_SCHEMA_VERSION + 1,
                "jump_range": 31,
            }
        ),
        encoding="utf-8",
    )

    assert store.load() == Settings()
    assert any("schema_version" in item for item in store.warnings)


def test_seed_data_is_bundled() -> None:
    seed = resource_path("data", "seed_positives.jsonl")
    assert seed.is_file()
    assert seed.stat().st_size > 0


def test_journal_directory_survives_a_roundtrip(tmp_path: Path) -> None:
    store = SettingsStore(tmp_path)
    settings = Settings(
        journal_directory=r"D:\Saved Games\Frontier Developments\Elite Dangerous"
    )

    store.save(settings)

    assert store.load().journal_directory == settings.journal_directory


def test_journal_directory_must_be_text() -> None:
    settings, problems = Settings.coerce({"journal_directory": 42})

    assert settings.journal_directory == ""
    assert any("journal_directory" in problem for problem in problems)

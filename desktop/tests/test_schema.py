from __future__ import annotations

import pytest

from stratum_desktop.schema import (
    CURRENT_SCHEMA_VERSION,
    LEGACY_SCHEMA_VERSION,
    UnsupportedSchema,
    migrate,
    refusal,
    schema_version,
    stamp,
)


def test_a_missing_version_is_a_legacy_file() -> None:
    assert schema_version({}) == LEGACY_SCHEMA_VERSION


def test_the_current_version_is_accepted() -> None:
    assert (
        schema_version({"schema_version": CURRENT_SCHEMA_VERSION})
        == CURRENT_SCHEMA_VERSION
    )


def test_a_newer_version_is_refused() -> None:
    with pytest.raises(UnsupportedSchema) as caught:
        schema_version({"schema_version": CURRENT_SCHEMA_VERSION + 1})
    assert caught.value.version == CURRENT_SCHEMA_VERSION + 1


@pytest.mark.parametrize("raw", [True, False, "new", None, -1, 1.5])
def test_a_malformed_version_is_refused(raw: object) -> None:
    with pytest.raises(UnsupportedSchema):
        schema_version({"schema_version": raw})


def test_migrate_stamps_a_legacy_payload_without_mutating_it() -> None:
    original = {"jump_range": 31}
    migrated = migrate(original)

    assert migrated["schema_version"] == CURRENT_SCHEMA_VERSION
    assert migrated["jump_range"] == 31
    assert migrated["mode"] == "stratum"
    assert migrated["neutron_jump_range"] == 31
    assert migrated["neutron_use_neutron"] is True
    assert migrated["neutron_objective"] == "min_jumps"
    assert migrated["neutron_use_injections"] is False
    assert migrated["neutron_start_system"] == ""
    assert migrated["neutron_end_system"] == ""
    assert "schema_version" not in original


def test_migrate_a_version_one_file_to_version_two() -> None:
    migrated = migrate({"schema_version": 1, "jump_range": 78})

    assert migrated["schema_version"] == 2
    assert migrated["neutron_jump_range"] == 78


def test_migration_does_not_overwrite_fields_already_present() -> None:
    migrated = migrate(
        {
            "schema_version": 1,
            "jump_range": 78,
            "mode": "neutron",
            "neutron_jump_range": 55,
            "neutron_end_system": "Sol",
        }
    )

    assert migrated["mode"] == "neutron"
    assert migrated["neutron_jump_range"] == 55
    assert migrated["neutron_end_system"] == "Sol"


def test_stamp_puts_the_version_first() -> None:
    payload = stamp({"jump_range": 31})
    assert next(iter(payload)) == "schema_version"


def test_refusal_names_the_file_and_the_version() -> None:
    message = refusal("файл модели", UnsupportedSchema(9))
    assert "файл модели" in message
    assert "9" in message
    assert str(CURRENT_SCHEMA_VERSION) in message

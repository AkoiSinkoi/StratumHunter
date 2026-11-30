"""The swap helper's log reaches a human.

The helper runs after the application exits, so its verdict can only be read on
the next start.  Before this the failure mode was silent: the window closed, the
swap failed, and the following start looked completely normal -- the commander's
only clue was that the version never changed.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from stratum_desktop.updater import (
    UpdateOutcome,
    clear_update_log,
    read_update_log,
    update_log_path,
)

_OK = """13:20:01 waiting for pid 4242
13:20:02 process exited, replacing file
13:20:03 replaced, previous binary kept as backup
13:20:03 new file is 54527190 bytes
13:20:04 restarted
"""

_FAILED_ROLLED_BACK = """13:20:01 waiting for pid 4242
13:20:02 FAILED: could not replace C:\\Apps\\StratumHunter.exe after 10 attempts
13:20:02 restored the previous binary from backup
"""

_FAILED_NO_ROLLBACK = """13:20:01 waiting for pid 4242
13:20:02 FAILED: download is missing: C:\\Temp\\new.exe
"""

_FIRST_INSTALL = """13:20:01 waiting for pid 4242
13:20:02 installed (no previous file)
13:20:03 restarted
"""


def _log(tmp_path: Path, content: str) -> Path:
    path = tmp_path / "stratum-update.log"
    path.write_text(content, encoding="utf-8")
    return path


# --------------------------------------------------------------------------- #
# Reading the outcome
# --------------------------------------------------------------------------- #


def test_a_successful_swap_is_recognised(tmp_path: Path) -> None:
    outcome = read_update_log(_log(tmp_path, _OK))

    assert outcome.ran is True
    assert outcome.replaced is True
    assert outcome.failed is False
    assert "установлено" in outcome.message()


def test_a_first_install_counts_as_success(tmp_path: Path) -> None:
    # No previous binary to replace; the helper moves the file in and restarts.
    outcome = read_update_log(_log(tmp_path, _FIRST_INSTALL))

    assert outcome.replaced is True


def test_a_failure_with_a_rollback_is_reported_as_survivable(
    tmp_path: Path,
) -> None:
    outcome = read_update_log(_log(tmp_path, _FAILED_ROLLED_BACK))

    assert outcome.failed is True
    assert outcome.restored is True
    assert "восстановлена" in outcome.message()
    assert "could not replace" in outcome.error


def test_a_failure_without_a_rollback_tells_the_commander_to_reinstall(
    tmp_path: Path,
) -> None:
    outcome = read_update_log(_log(tmp_path, _FAILED_NO_ROLLBACK))

    assert outcome.failed is True
    assert outcome.restored is False
    assert "вручную" in outcome.message()


def test_the_reason_is_carried_through(tmp_path: Path) -> None:
    outcome = read_update_log(_log(tmp_path, _FAILED_NO_ROLLBACK))

    assert "download is missing" in outcome.error


# --------------------------------------------------------------------------- #
# Absence is not failure
# --------------------------------------------------------------------------- #


def test_a_missing_log_means_the_helper_never_ran(tmp_path: Path) -> None:
    # Not the same as failing: a commander who never updated must not be told
    # that an update broke.
    outcome = read_update_log(tmp_path / "absent.log")

    assert outcome.ran is False
    assert outcome.failed is False
    assert outcome.message() == ""


def test_an_empty_log_also_means_never_ran(tmp_path: Path) -> None:
    outcome = read_update_log(_log(tmp_path, "\n\n   \n"))

    assert outcome.ran is False


def test_an_unreadable_path_is_not_an_error(tmp_path: Path) -> None:
    folder_as_file = tmp_path / "directory"
    folder_as_file.mkdir()

    outcome = read_update_log(folder_as_file)

    assert outcome.ran is False


# --------------------------------------------------------------------------- #
# The log is cleared once shown
# --------------------------------------------------------------------------- #


def test_clearing_removes_the_log(tmp_path: Path) -> None:
    path = _log(tmp_path, _OK)

    clear_update_log(path)

    assert not path.exists()


def test_clearing_a_missing_log_is_harmless(tmp_path: Path) -> None:
    # Called on every start; an absent file must not raise.
    clear_update_log(tmp_path / "absent.log")


def test_the_default_path_is_in_the_temp_folder() -> None:
    assert update_log_path().name == "stratum-update.log"


# --------------------------------------------------------------------------- #
# Messages
# --------------------------------------------------------------------------- #


@pytest.mark.parametrize(
    ("outcome", "expected"),
    (
        (UpdateOutcome(), ""),
        (UpdateOutcome(ran=True, replaced=True), "установлено"),
        (
            UpdateOutcome(ran=True, restored=True, error="boom"),
            "восстановлена",
        ),
        (UpdateOutcome(ran=True, error="boom"), "вручную"),
    ),
)
def test_every_outcome_has_a_message_a_commander_can_act_on(
    outcome: UpdateOutcome, expected: str
) -> None:
    message = outcome.message()

    assert (expected in message) if expected else (message == "")

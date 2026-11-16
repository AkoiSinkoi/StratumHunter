"""Parse the compact report lines a commander types in the galaxy map.

The accepted shape is intentionally forgiving because it is typed by hand on a
second screen::

    Flyae Drye CW-W b47-0 CD 5 | Thin Ammonia | 0.173 | 185.2 | 0.04103 | yes | Stratum
    Flyae Drye CW-W b47-0 CD 4 | Thin Carbon dioxide | 0.201G | 189.5K | 0.0555atm | no | -

Fields: body name, atmosphere, gravity, temperature, pressure, presence,
genus list.  Units and the ``g=``/``T=`` prefixes are optional.  ``-`` or an
empty field means "none".
"""

from __future__ import annotations

import re
from pathlib import Path

from app.pretraining.models import Observation

FIELD_COUNT = 7
_TRUE = {"yes", "y", "true", "1", "+", "да", "есть"}
_FALSE = {"no", "n", "false", "0", "-", "нет"}
_NUMBER = re.compile(r"-?\d+(?:[.,]\d+)?")


class ReportError(ValueError):
    """Raised when a report line cannot be understood."""


def _number(field: str, *, name: str) -> float:
    match = _NUMBER.search(field)
    if match is None:
        raise ReportError(f"{name}: no number in {field!r}")
    return float(match.group(0).replace(",", "."))


def _flag(field: str) -> bool:
    value = field.strip().casefold()
    if value in _TRUE:
        return True
    if value in _FALSE:
        return False
    raise ReportError(f"presence must be yes or no, got {field!r}")


def _genus(field: str) -> list[str]:
    value = field.strip()
    if value in {"", "-"}:
        return []
    return [item.strip() for item in re.split(r"[,;/]", value) if item.strip()]


def parse_line(
    line: str,
    *,
    system_name: str,
    source: str = "gaze",
) -> Observation:
    """Turn one report line into an observation."""
    parts = [part.strip() for part in line.split("|")]
    if len(parts) != FIELD_COUNT:
        raise ReportError(
            f"expected {FIELD_COUNT} '|'-separated fields, got {len(parts)}: {line!r}"
        )
    body_name, atmosphere, gravity, temperature, pressure, presence, genus = parts
    if not body_name:
        raise ReportError("body name is empty")
    return Observation.model_validate(
        {
            "system_name": system_name,
            "body_name": body_name,
            "atmosphere": atmosphere,
            "gravity": _number(gravity, name="gravity"),
            "temperature": _number(temperature, name="temperature"),
            "pressure": _number(pressure, name="pressure"),
            "present": _flag(presence),
            "genus": _genus(genus),
            "source": source,
        }
    )


def parse_report(
    text: str,
    *,
    source: str = "gaze",
) -> list[Observation]:
    """Parse a pasted report.

    ``SYSTEM: <name>`` switches the current system; blank lines and ``#``
    comments are ignored.  Several ``SYSTEM:`` blocks can be pasted at once.
    """
    observations: list[Observation] = []
    system_name: str | None = None
    for raw in text.splitlines():
        # Windows editors and PowerShell happily add a BOM; it is not part of
        # the first line's text and must not hide the SYSTEM header.
        line = raw.strip().lstrip("\ufeff").strip()
        if not line or line.startswith("#"):
            continue
        if line.casefold().startswith("system:"):
            system_name = line.split(":", 1)[1].strip()
            if not system_name:
                raise ReportError("SYSTEM: needs a name")
            continue
        if system_name is None:
            raise ReportError(
                f"body listed before any 'SYSTEM:' line: {line!r}"
            )
        observations.append(parse_line(line, system_name=system_name, source=source))
    return observations


def parse_report_file(path: Path | str, *, source: str = "gaze") -> list[Observation]:
    # utf-8-sig tolerates the BOM that Windows editors like to prepend.
    return parse_report(
        Path(path).read_text(encoding="utf-8-sig"),
        source=source,
    )

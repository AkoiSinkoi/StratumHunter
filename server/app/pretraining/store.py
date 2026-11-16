"""Append-only JSON Lines store for observations.

The store is a plain file so the flight log can be copied between machines,
diffed and committed.  Loading is last-write-wins per body name: re-checking a
body replaces the earlier record instead of double counting it.
"""

from __future__ import annotations

import json
from collections import OrderedDict
from collections.abc import Iterable, Iterator
from pathlib import Path

from app.pretraining.models import Observation

DEFAULT_PATH = Path("data") / "observations.jsonl"


class ObservationStore:
    """Read/write access to the observation log."""

    def __init__(self, path: Path | str = DEFAULT_PATH) -> None:
        self.path = Path(path)

    def __iter__(self) -> Iterator[Observation]:
        return iter(self.load())

    def load(self) -> list[Observation]:
        """Return the deduplicated observations, newest record per body."""
        if not self.path.exists():
            return []
        merged: OrderedDict[str, Observation] = OrderedDict()
        with self.path.open("r", encoding="utf-8") as handle:
            for line_number, line in enumerate(handle, start=1):
                line = line.strip()
                if not line or line.startswith("#"):
                    continue
                try:
                    observation = Observation.model_validate_json(line)
                except ValueError as exc:
                    raise ValueError(
                        f"{self.path}:{line_number}: invalid observation: {exc}"
                    ) from exc
                merged[observation.key] = observation
        return list(merged.values())

    def append(self, observations: Iterable[Observation]) -> int:
        """Append records and return how many were written."""
        items = list(observations)
        if not items:
            return 0
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self.path.open("a", encoding="utf-8") as handle:
            for observation in items:
                handle.write(observation.to_jsonl())
                handle.write("\n")
        return len(items)

    def stats(self) -> dict[str, int]:
        observations = self.load()
        return {
            "total": len(observations),
            "present": sum(1 for item in observations if item.present),
            "absent": sum(1 for item in observations if not item.present),
            "systems": len({item.system_name for item in observations}),
        }


def load_jsonl_dump(path: Path | str) -> list[Observation]:
    """Read a Spansh-shaped JSONL dump of already seen bodies.

    Useful for bootstrapping the store from the analysis dataset that produced
    the current windows: each line only needs the fields the loader understands.
    """
    path = Path(path)
    if not path.exists():
        return []
    observations: list[Observation] = []
    with path.open("r", encoding="utf-8") as handle:
        for line in handle:
            line = line.strip()
            if not line:
                continue
            payload = json.loads(line)
            observations.append(Observation.model_validate(payload))
    return observations

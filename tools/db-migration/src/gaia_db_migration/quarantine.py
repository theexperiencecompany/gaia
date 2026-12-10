"""The documents a run could not move, and the founder's accept file that lets a run pass anyway.

A quarantine entry names its collection, its id and a reason built from field paths and rule
names, never stored values. The run fails while any entry is missing from the accept file, so
every document left behind is a reviewed decision, not a silent loss.
"""

from collections import Counter
from dataclasses import dataclass, field
import json
from pathlib import Path

import yaml


@dataclass(frozen=True)
class Entry:
    collection: str
    id: str
    reason: str


@dataclass
class Quarantine:
    entries: list[Entry] = field(default_factory=list)

    def add(self, collection: str, document_id: str, reason: str) -> None:
        self.entries.append(Entry(collection, document_id, reason))

    def count(self, collection: str) -> int:
        return sum(1 for entry in self.entries if entry.collection == collection)

    def by_reason(self) -> Counter[tuple[str, str]]:
        return Counter((entry.collection, _reason_class(entry.reason)) for entry in self.entries)

    def unaccepted(self, accepted: dict[str, set[str]]) -> list[Entry]:
        return [e for e in self.entries if e.id not in accepted.get(e.collection, set())]

    @classmethod
    def read(cls, path: Path) -> "Quarantine":
        """Read the entries a report holds."""
        return cls([Entry(**entry) for entry in json.loads(path.read_text())["entries"]])

    def write(self, path: Path) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(
            json.dumps(
                {
                    "summary": [
                        {"collection": c, "reason": r, "documents": n}
                        for (c, r), n in sorted(self.by_reason().items())
                    ],
                    "entries": [e.__dict__ for e in self.entries],
                },
                indent=2,
            )
        )


def write_accept_draft(quarantine: Quarantine, path: Path) -> None:
    """Write every quarantined id with its reason as an accept file for the founder to review."""
    accepted: dict[str, dict[str, str]] = {}
    for entry in quarantine.entries:
        accepted.setdefault(entry.collection, {})[entry.id] = entry.reason
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(yaml.dump({"accepted": accepted}, Dumper=yaml.CSafeDumper, sort_keys=True))


def _reason_class(reason: str) -> str:
    """Group reasons that differ only past their first clause (one per finding)."""
    return reason.split("; ", 1)[0]


def read_accepted(path: Path | None) -> dict[str, set[str]]:
    """Read the accept file: {accepted: {collection: {id: why}}}; no file accepts nothing."""
    if path is None:
        return {}
    # libyaml's loader: a reviewed accept file can list hundreds of thousands of ids.
    loaded = yaml.load(path.read_text(), Loader=yaml.CSafeLoader) or {}
    accepted = loaded.get("accepted") or {}
    return {str(collection): {str(i) for i in ids or {}} for collection, ids in accepted.items()}

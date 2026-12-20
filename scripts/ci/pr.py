#!/usr/bin/env python3
"""pr.py — the declared PR label set, and syncing it to GitHub.

Agents set the labels while they work (path automation guesses wrong).
`.github/labels.yml` is the one declared set and
`.agents/skills/writing-pull-requests` says when to use each.

Subcommands:
    sync-labels
        Create or update every label in labels.yml on the repository with
        `gh label create --force`. Deletes nothing. Needs GH_TOKEN and
        GITHUB_REPOSITORY (or `--repo`).

Exit: 0 synced, 2 usage.
"""

from __future__ import annotations

import argparse
from collections.abc import Callable
from dataclasses import dataclass
import os
from pathlib import Path
import re
import subprocess
import sys

REPO_ROOT = Path(__file__).resolve().parents[2]
LABELS_FILE = REPO_ROOT / ".github" / "labels.yml"

ENTRY_FIELD = re.compile(r'^(?P<lead>- |  )(?P<key>[a-z]+): "(?P<value>[^"]*)"$')
ENTRY_KEYS = ("name", "color", "description")


@dataclass(frozen=True)
class Label:
    name: str
    color: str
    description: str


class LabelsFileError(Exception):
    """The labels file is not in the shape this reader accepts."""


def load_labels(path: Path = LABELS_FILE) -> list[Label]:
    """Read labels.yml in its strict one-quoted-scalar-per-line shape; refuse any other."""
    labels: list[Label] = []
    fields: dict[str, str] = {}

    def close() -> None:
        if not fields:
            return
        if tuple(fields) != ENTRY_KEYS:
            raise LabelsFileError(
                f"{path.name}: an entry has fields {list(fields)}, want {list(ENTRY_KEYS)}"
            )
        labels.append(Label(**fields))
        fields.clear()

    for number, line in enumerate(path.read_text().splitlines(), start=1):
        if not line.strip() or line.startswith("#"):
            continue
        match = ENTRY_FIELD.match(line)
        if not match:
            raise LabelsFileError(
                f'{path.name}:{number}: expected `- name: "…"` or `  key: "…"`, got {line!r}'
            )
        if match["lead"] == "- ":
            close()
        fields[match["key"]] = match["value"]
    close()
    return labels


def cmd_sync_labels(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(prog="pr.py sync-labels")
    parser.add_argument("--repo", default=os.environ.get("GITHUB_REPOSITORY"))
    args = parser.parse_args(argv)
    if not args.repo:
        parser.error("--repo or GITHUB_REPOSITORY is required")
    labels = load_labels()
    for label in labels:
        subprocess.run(
            [
                "gh",
                "label",
                "create",
                label.name,
                "--repo",
                args.repo,
                "--color",
                label.color,
                "--description",
                label.description,
                "--force",
            ],
            check=True,
        )
    print(f"pr sync-labels: {len(labels)} labels synced to {args.repo}")
    return 0


COMMANDS: dict[str, Callable[[list[str]], int]] = {
    "sync-labels": cmd_sync_labels,
}


def main(argv: list[str]) -> int:
    """Dispatch to a subcommand; exit 2 with the usage on an unknown one."""
    if not argv or argv[0] not in COMMANDS:
        print(f"usage: pr.py {{{'|'.join(COMMANDS)}}} [args]", file=sys.stderr)
        return 2
    return COMMANDS[argv[0]](argv[1:])


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))

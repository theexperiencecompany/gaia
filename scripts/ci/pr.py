#!/usr/bin/env python3
"""pr.py — the PR's labels and merge-readiness checklist, and keeping them consistent.

Agents set the labels while they work (path automation guesses wrong); CI only
checks that what they set agrees with itself. `.github/labels.yml` is the one
declared set, `.github/pull_request_template.md` the one checklist, and
`.agents/skills/writing-pull-requests` says when to tick, untick and label.

Subcommands:
    check
        Read the pull_request event ($GITHUB_EVENT_PATH: the body and labels as
        they are NOW, so a `labeled` run sees the label that fired it), or with
        `--pr <number>` and no event, `gh pr view` of that PR, and fail
        unless the body carries the five Merge readiness items, exactly one
        `ready: N%` label equals 20 x the ticked items, exactly one `size:` label
        is set, and at least one area label is set. The failure names the exact
        `gh pr edit` that fixes it. Needs no token on CI: it reads the payload only.
    sync-labels
        Create or update every label in labels.yml on the repository with
        `gh label create --force`. Deletes nothing. Needs GH_TOKEN and
        GITHUB_REPOSITORY (or `--repo`).

Exit: 0 consistent, 1 inconsistent, 2 usage.
"""

from __future__ import annotations

import argparse
from collections.abc import Callable
from dataclasses import dataclass
import json
import os
from pathlib import Path
import re
import subprocess
import sys

REPO_ROOT = Path(__file__).resolve().parents[2]
LABELS_FILE = REPO_ROOT / ".github" / "labels.yml"

READY_PREFIX = "ready: "
PERCENT_PER_ITEM = 20
CHECKLIST_ITEMS = ("Code complete", "Proven", "Review clear", "CI green", "PR body complete")

CHECKBOX = re.compile(r"^\s*[-*]\s+\[(?P<mark>[ xX])\]\s+(?P<text>.+?)\s*$")
ENTRY_FIELD = re.compile(r'^(?P<lead>- |  )(?P<key>[a-z]+): "(?P<value>[^"]*)"$')
ENTRY_KEYS = ("name", "color", "description", "group")


@dataclass(frozen=True)
class Label:
    name: str
    color: str
    description: str
    group: str


class ReadinessError(Exception):
    """The labels file or the PR body is not in the shape this check reads."""


def load_labels(path: Path = LABELS_FILE) -> list[Label]:
    """Read labels.yml in its strict one-quoted-scalar-per-line shape; refuse any other."""
    labels: list[Label] = []
    fields: dict[str, str] = {}

    def close() -> None:
        if not fields:
            return
        if tuple(fields) != ENTRY_KEYS:
            raise ReadinessError(
                f"{path.name}: an entry has fields {list(fields)}, want {list(ENTRY_KEYS)}"
            )
        labels.append(Label(**fields))
        fields.clear()

    for number, line in enumerate(path.read_text().splitlines(), start=1):
        if not line.strip() or line.startswith("#"):
            continue
        match = ENTRY_FIELD.match(line)
        if not match:
            raise ReadinessError(
                f'{path.name}:{number}: expected `- name: "…"` or `  key: "…"`, got {line!r}'
            )
        if match["lead"] == "- ":
            close()
        fields[match["key"]] = match["value"]
    close()
    return labels


def names_in(group: str, labels: list[Label]) -> list[str]:
    return [label.name for label in labels if label.group == group]


def ticked_items(body: str) -> int:
    """Count the ticked Merge readiness items; raise unless each of the five appears exactly once."""
    marks: dict[str, list[bool]] = {item: [] for item in CHECKLIST_ITEMS}
    for line in body.splitlines():
        match = CHECKBOX.match(line)
        if not match:
            continue
        for item in CHECKLIST_ITEMS:
            if match["text"].startswith(item):
                marks[item].append(match["mark"] != " ")
    wrong = [item for item, found in marks.items() if len(found) != 1]
    if wrong:
        raise ReadinessError(
            "the PR body must carry each Merge readiness item exactly once "
            f"(see .github/pull_request_template.md); missing or repeated: {', '.join(wrong)}"
        )
    return sum(found[0] for found in marks.values())


def problems(number: int, body: str, labels: list[str], declared: list[Label]) -> list[str]:
    """Every way this PR's labels disagree with its checklist, each with its exact fix."""
    edit = f"gh pr edit {number}"
    try:
        ticked = ticked_items(body)
    except ReadinessError as error:
        return [str(error)]

    found: list[str] = []
    want = f"{READY_PREFIX}{ticked * PERCENT_PER_ITEM}%"
    ready = [name for name in labels if name in names_in("ready", declared)]
    if ready != [want]:
        removals = "".join(f' --remove-label "{name}"' for name in ready)
        found.append(
            f'{ticked} of {len(CHECKLIST_ITEMS)} Merge readiness items are ticked, so the one ready label is "{want}" '
            f'(found: {ready or "none"}): {edit} --add-label "{want}"{removals}'
        )

    sizes = [name for name in labels if name in names_in("size", declared)]
    if len(sizes) != 1:
        options = ", ".join(f'"{name}"' for name in names_in("size", declared))
        removals = "".join(f' --remove-label "{name}"' for name in sizes)
        found.append(
            f"set exactly one size label (found: {sizes or 'none'}), one of {options}: "
            f"{edit} --add-label <size>{removals}"
        )

    if not [name for name in labels if name in names_in("area", declared)]:
        options = ", ".join(names_in("area", declared))
        found.append(f"set at least one area label ({options}): {edit} --add-label <area>")
    return found


@dataclass(frozen=True)
class PullRequest:
    number: int
    body: str
    labels: list[str]


def pull_from_event(event_path: str) -> PullRequest:
    pull = json.loads(Path(event_path).read_text())["pull_request"]
    return PullRequest(
        pull["number"], pull["body"] or "", [label["name"] for label in pull["labels"]]
    )


def pull_from_gh(number: int) -> PullRequest:
    view = subprocess.run(
        ["gh", "pr", "view", str(number), "--json", "body,labels"],
        stdout=subprocess.PIPE,
        text=True,
        check=True,
    )
    pull = json.loads(view.stdout)
    return PullRequest(number, pull["body"] or "", [label["name"] for label in pull["labels"]])


def cmd_check(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(prog="pr.py check")
    parser.add_argument("--pr", type=int, help="PR number to read with `gh pr view` (local runs)")
    args = parser.parse_args(argv)
    event_path = os.environ.get("GITHUB_EVENT_PATH")
    if event_path:
        pull = pull_from_event(event_path)
    elif args.pr is not None:
        pull = pull_from_gh(args.pr)
    else:
        parser.error("no pull_request event: set GITHUB_EVENT_PATH or pass --pr <number>")
    found = problems(pull.number, pull.body, pull.labels, load_labels())
    for problem in found:
        print(f"::error::{problem}")
    if found:
        print(f"pr check: {len(found)} problem(s) on #{pull.number}")
        return 1
    print(f"pr check: labels agree with the Merge readiness checklist on #{pull.number}")
    return 0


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
    "check": cmd_check,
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

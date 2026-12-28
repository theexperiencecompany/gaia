#!/usr/bin/env python3
"""cache_prune.py — keep the GitHub Actions cache pool under GitHub's 10 GB eviction cap.

    prune [--dry-run]
        List every Actions cache entry, delete superseded copies of master caches
        and stale PR branch caches, and post to Slack ONLY if usage still exceeds
        7.5 GB after pruning.

Env: GITHUB_REPOSITORY, GH_TOKEN (actions: write), SLACK_WEBHOOK (optional in --dry-run).
"""

from __future__ import annotations

import argparse
from datetime import datetime
import os
import sys

from lib import cache_prune, slack
from lib.cache_prune import ALERT_THRESHOLD_BYTES, CacheEntry, fmt_bytes
from lib.github import GitHub, GitHubError, field_of, text_of


def _parse_dt(raw: str) -> datetime:
    return datetime.fromisoformat(raw.replace("Z", "+00:00"))


def _list_caches(gh: GitHub, repo: str) -> list[CacheEntry]:
    entries: list[CacheEntry] = []
    for raw in gh.each(f"repos/{repo}/actions/caches?per_page=100", "actions_caches"):
        entries.append(
            CacheEntry(
                id=field_of(raw, "id", int),
                key=text_of(raw, "key"),
                ref=str(raw.get("ref") or ""),
                size_bytes=field_of(raw, "size_in_bytes", int),
                created_at=_parse_dt(text_of(raw, "created_at")),
                last_accessed_at=_parse_dt(text_of(raw, "last_accessed_at")),
            )
        )
    return entries


def cmd_prune(args: list[str]) -> int:
    parser = argparse.ArgumentParser(prog="cache_prune.py prune")
    parser.add_argument("--dry-run", action="store_true", help="print plan without deleting")
    opts = parser.parse_args(args)

    repo = os.environ["GITHUB_REPOSITORY"]
    gh = GitHub.from_env()
    entries = _list_caches(gh, repo)
    plan = cache_prune.plan_prune(entries)

    reclaimed = plan.before_bytes - plan.after_bytes
    print(
        f"cache-prune: {len(entries)} entries ({fmt_bytes(plan.before_bytes)}) -> "
        f"delete {len(plan.delete)} ({fmt_bytes(reclaimed)}), "
        f"keep {len(plan.keep)} ({fmt_bytes(plan.after_bytes)})"
    )
    for fam, count, size in cache_prune.top_consumers(plan.keep):
        print(f"  keep {fam:20s}: {fmt_bytes(size):>8s} ({count} entries)")

    deleted = 0
    if not opts.dry_run:
        for entry in plan.delete:
            try:
                gh.send("DELETE", f"repos/{repo}/actions/caches/{entry.id}")
                deleted += 1
            except GitHubError as err:
                if "404" in str(err):
                    continue
                print(
                    f"::warning::cache-prune: failed to delete cache {entry.id} ({entry.key}): {err}"
                )
        print(f"cache-prune: deleted {deleted} of {len(plan.delete)} stale cache entries")

    if plan.after_bytes >= ALERT_THRESHOLD_BYTES:
        message = cache_prune.overflow_alert_message(plan, deleted_count=deleted)
        if opts.dry_run:
            print(message)
        else:
            webhook = slack.webhook_from_env("cache-prune")
            if webhook is not None:
                slack.post(webhook, message)
    return 0


COMMANDS = {"prune": cmd_prune}


def main(argv: list[str]) -> int:
    if len(argv) < 2 or argv[1] not in COMMANDS:
        print(__doc__, file=sys.stderr)
        return 2
    return COMMANDS[argv[1]](argv[2:])


if __name__ == "__main__":
    sys.exit(main(sys.argv))

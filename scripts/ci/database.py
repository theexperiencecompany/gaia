#!/usr/bin/env python3
"""database.py — is the production database doing more work than it did?

Subcommands:
  slow-queries   Post to Slack when a query took much more of the database
                 yesterday than in the week before (lib/slow_queries.py holds the
                 bounds). --dry-run prints the message instead.

Env:
  PLANETSCALE_SERVICE_TOKEN_ID, PLANETSCALE_SERVICE_TOKEN
                            A service token that may read the gaia database's branch (required).
  SLACK_WEBHOOK             Where the alert goes (required unless --dry-run).

Exit codes: 0 = nothing got costly; 1 = something did, or a secret is missing.
"""

from __future__ import annotations

import argparse
from collections.abc import Mapping
from contextlib import closing
from datetime import UTC, datetime, timedelta
import http.client
import json
import os
from pathlib import Path
import sys
from typing import cast
from urllib.parse import urlencode

sys.path.insert(0, str(Path(__file__).resolve().parent))
from lib import slack, slow_queries

API_HOST = "api.planetscale.com"
INSIGHTS = "/v1/organizations/experience-inc/databases/gaia/branches/main/insights"
#: The API's largest page; the queries past it are under 0.1% of the time each.
PER_PAGE = 100
TIMEOUT_S = 60


def _patterns(token: str, start: datetime, end: datetime) -> list[slow_queries.QueryStats]:
    """Return the app's costliest query patterns between two instants."""
    query = urlencode(
        {
            "from": start.isoformat(),
            "to": end.isoformat(),
            "per_page": PER_PAGE,
            "sort": "totalTime",
            "dir": "desc",
            "q": f"tag:username:{slow_queries.APP_ROLE}",
        }
    )
    with closing(http.client.HTTPSConnection(API_HOST, timeout=TIMEOUT_S)) as connection:
        connection.request("GET", f"{INSIGHTS}?{query}", headers={"Authorization": token})
        response = connection.getresponse()
        answer = response.read().decode()
    if response.status != http.client.OK:
        raise RuntimeError(f"PlanetScale answered {response.status}: {answer[:200]}")
    body = cast("Mapping[str, object]", json.loads(answer))
    return slow_queries.stats_from_api(cast("list[Mapping[str, object]]", body["data"]))


def cmd_slow_queries(args: list[str]) -> int:
    """Alert when a query got costly yesterday; 1 then, and when there is nothing to compare."""
    parser = argparse.ArgumentParser(prog="database.py slow-queries")
    parser.add_argument("--dry-run", action="store_true")
    parser.add_argument("--day", help="the UTC day to check, YYYY-MM-DD (default: yesterday)")
    options = parser.parse_args(args)
    webhook = "" if options.dry_run else slack.webhook_from_env("slow-queries")
    token_id = os.environ.get("PLANETSCALE_SERVICE_TOKEN_ID", "")
    secret = os.environ.get("PLANETSCALE_SERVICE_TOKEN", "")
    if not (token_id and secret):
        print(
            "::error title=slow-queries::PLANETSCALE_SERVICE_TOKEN_ID and"
            " PLANETSCALE_SERVICE_TOKEN are not both set; nothing was checked",
            file=sys.stderr,
        )
        return 1
    if webhook is None:
        return 1
    today = datetime.now(UTC).replace(hour=0, minute=0, second=0, microsecond=0)
    start = (
        datetime.fromisoformat(options.day).replace(tzinfo=UTC)
        if options.day
        else today - timedelta(days=1)
    )
    token = f"{token_id}:{secret}"
    day = _patterns(token, start, start + timedelta(days=1))
    week = _patterns(token, start - timedelta(days=slow_queries.BASELINE_DAYS), start)
    if not (day and week):
        print(
            "::error title=slow-queries::PlanetScale returned no query statistics to compare",
            file=sys.stderr,
        )
        return 1
    costly = slow_queries.costly_queries(day, week)
    print(f"slow-queries: {len(day)} queries compared, {len(costly)} got costly")
    if not costly:
        return 0
    message = slow_queries.costly_message(costly)
    if options.dry_run:
        print(message)
    else:
        # The repository is public, so the queries go to Slack and not into the run's log.
        slack.post(webhook, message, echo=False)
    return 1


COMMANDS = {"slow-queries": cmd_slow_queries}


def main(argv: list[str]) -> int:
    """Run the named subcommand."""
    if not argv or argv[0] not in COMMANDS:
        print(__doc__)
        return 0 if argv in (["-h"], ["--help"]) else 2
    return COMMANDS[argv[0]](argv[1:])


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))

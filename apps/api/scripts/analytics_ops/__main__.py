"""python -m scripts.analytics_ops <command>: PostHog e2e, reconciliation and backfills.

Every backfill is a dry run that prints its plan unless --apply is given, and
reads before it writes, so a re-run after an apply plans nothing. Reads need a
personal API key (POSTHOG_PERSONAL_API_KEY for prod, POSTHOG_E2E_PERSONAL_API_KEY
for gaia-test); writes need that project's token. Postgres is read through
ANALYTICS_POSTGRES_URL. Order the backfills merge-email-persons, then
backfill-paid-status, then backfill-history. backfill-llm-costs corrects the llm_calls ledger
instead, on the app's own settings.
"""

from __future__ import annotations

import argparse
from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path
import sys
from typing import cast

from app.db.repositories.analytics_ground_truth import analytics_ground_truth
from app.db.repositories.subscriptions import subscription_repository

from . import (
    backfill_history,
    backfill_llm_costs,
    backfill_paid_status,
    e2e,
    merge_email_persons,
    reconcile,
)
from .ground_truth import analytics_postgres_url, read_truth, require_postgres_for
from .posthog_api import TARGETS, Sender, TargetName, reader

SAMPLE_SIZE = 5
MERGE_HELP = (
    "Merge email-keyed PostHog persons into their GAIA user's person. PostHog merges are "
    "IRREVERSIBLE: a merged person cannot be split again. Dry run by default; --pilot N merges "
    "the N oldest, --apply merges all. Every send first writes a JSONL snapshot of the persons."
)


def _target(args: argparse.Namespace) -> TargetName:
    return cast("TargetName", args.project)


def cmd_reconcile(args: argparse.Namespace) -> int:
    """Print the reconciliation table; exit 1 when any row disagrees."""
    read = reader(TARGETS[_target(args)])
    window = reconcile.Window.last_days(args.days, datetime.now(UTC))
    print(f"window {window.start:%Y-%m-%d} to {window.end:%Y-%m-%d} (UTC, end exclusive)")
    rows = reconcile.reconcile(read, read_truth(reconcile.truth_signals(window)), window)
    print(reconcile.render(rows))
    return 0 if all(row.matches for row in rows) else 1


def _paid_states() -> list[backfill_paid_status.PaidState]:
    return backfill_paid_status.latest_states(read_truth(subscription_repository.list_all()))


def cmd_paid_status(args: argparse.Namespace) -> int:
    """Plan, and with --apply send, the paid-state person properties."""
    target = TARGETS[_target(args)]
    states = _paid_states()
    print(f"Postgres: {backfill_paid_status.summarize(states)}")
    read = reader(target)
    stale = backfill_paid_status.stale_states(read, states)
    print(f"PostHog differs for {backfill_paid_status.summarize(stale)}")
    print(f"sample: {[state.user_id.distinct_id for state in stale[:SAMPLE_SIZE]]}")
    if not args.apply:
        print("dry run; --apply sends one $set per differing user")
        return 0
    require_postgres_for(_target(args), analytics_postgres_url())
    with Sender.open(target, read) as sender:
        backfill_paid_status.apply_until_settled(sender, stale, _paid_states)
    print(f"sent {len(stale)} $set")
    return 0


def cmd_merge(args: argparse.Namespace) -> int:
    """Plan, and with --pilot or --apply perform, the email-person merges."""
    target = TARGETS[_target(args)]
    read = reader(target)
    merge_plan = merge_email_persons.plan(read, read_truth(analytics_ground_truth.user_emails()))
    print(merge_plan.summary())
    print(f"sample person ids: {[m.person_id for m in merge_plan.merges[:SAMPLE_SIZE]]}")
    if args.pilot is None and not args.apply:
        print("dry run; --pilot N merges the N oldest, --apply merges all (IRREVERSIBLE)")
        return 0
    require_postgres_for(_target(args), analytics_postgres_url())
    merges = merge_plan.merges if args.apply else merge_plan.merges[: args.pilot]
    snapshot = merge_email_persons.write_snapshot(merges, args.snapshot_dir)
    print(f"snapshot of {len(merges)} persons: {snapshot}")
    with Sender.open(target, read) as sender:
        restored = merge_email_persons.apply(read, sender, merges)
    print(f"merged {len(merges)}; restored first-touch properties on {restored}")
    return 0


def cmd_history(args: argparse.Namespace) -> int:
    """Plan, and with --apply send, the historical signups and activations."""
    target = TARGETS[_target(args)]
    read = reader(target)
    merge_plan = merge_email_persons.plan(read, read_truth(analytics_ground_truth.user_emails()))
    pending_merges = merge_plan.merges
    facts = read_truth(backfill_history.load_facts())
    history = backfill_history.plan(read, facts).holding_out(merge_plan.held_users)
    print(history.summary())
    if merge_plan.held_users:
        print(
            f"  held out: {len(merge_plan.held_users)} users whose history is on an email person "
            "merge-email-persons will not merge; review those persons first"
        )
    for problem in history.unbuildable:
        print(f"  cannot build: {problem}")
    if not args.apply:
        print("dry run; --apply sends them at their records' own timestamps")
        return 0
    if pending_merges:
        print(
            f"{len(pending_merges)} email persons are not merged yet; run merge-email-persons "
            "first, or their existing events are invisible to this plan and get duplicated",
            file=sys.stderr,
        )
        return 1
    require_postgres_for(_target(args), analytics_postgres_url())
    with Sender.open(target, read) as sender:
        backfill_history.apply(sender, history.signups + history.activations)
    print(f"sent {len(history.signups) + len(history.activations)} historical events")
    return 0


def _at_least_one(text: str) -> int:
    """Parse a pilot size; 0 or a negative N would slice to a bulk merge, not a pilot."""
    value = int(text)
    if value < 1:
        raise argparse.ArgumentTypeError("N must be at least 1")
    return value


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="analytics_ops", description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)

    def add(
        name: str, run: Callable[[argparse.Namespace], int], text: str
    ) -> argparse.ArgumentParser:
        command = sub.add_parser(name, help=text, description=text)
        command.add_argument(
            "--project",
            type=TargetName,
            choices=list(TargetName),
            default=TargetName.PROD,
            help="which PostHog project to read and write (default prod)",
        )
        command.set_defaults(run=run)
        return command

    rec = add("reconcile", cmd_reconcile, "PostHog against Postgres for every dashboard signal.")
    rec.add_argument(
        "--days",
        type=int,
        choices=range(1, reconcile.MAX_WINDOW_DAYS + 1),
        default=reconcile.MAX_WINDOW_DAYS,
        metavar=f"1..{reconcile.MAX_WINDOW_DAYS}",
        help="whole UTC days up to today (at most 29: processed_webhooks keeps 30)",
    )
    paid = add("backfill-paid-status", cmd_paid_status, backfill_paid_status.__doc__ or "")
    paid.add_argument("--apply", action="store_true", help="send the $set calls")
    merge = add("merge-email-persons", cmd_merge, MERGE_HELP)
    mode = merge.add_mutually_exclusive_group()
    mode.add_argument(
        "--pilot", type=_at_least_one, metavar="N", help="merge only the N oldest persons"
    )
    mode.add_argument("--apply", action="store_true", help="merge every matched person")
    merge.add_argument(
        "--snapshot-dir",
        type=Path,
        default=merge_email_persons.DEFAULT_SNAPSHOT_DIR,
        help="where the pre-merge JSONL snapshot is written",
    )
    history = add("backfill-history", cmd_history, backfill_history.__doc__ or "")
    history.add_argument("--apply", action="store_true", help="send the historical events")
    backfill_llm_costs.add_parser(sub)
    e2e.add_parser(sub)
    return parser


def main() -> int:
    """Run the chosen command."""
    args = _parser().parse_args()
    run = cast("Callable[[argparse.Namespace], int]", args.run)
    return run(args)


if __name__ == "__main__":
    sys.exit(main())

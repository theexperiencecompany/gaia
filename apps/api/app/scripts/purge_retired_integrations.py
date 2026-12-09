#!/usr/bin/env python3
"""Remove what a retired built-in integration leaves behind.

Deleting an integration from OAUTH_INTEGRATIONS (browserbase, PR #876) leaves its
integrations row, so the user records, stored tools and MCP credentials naming it
stay. For each retired id this deletes that platform row, which cascades to all of
them, then busts the per-user integration caches and the global MCP tool roll-up so
nothing keeps serving the old state. An id the catalogue still defines, or a custom
integration's id, is refused before anything is read or deleted.

The dry run also lists every platform row the catalogue no longer defines, with the
user records naming it, so every retirement leftover shows up in one report. That
listing is report-only; only the ids named on the command line are deleted.

Idempotent: a second run finds nothing. Dry run by default; nothing is deleted
without ``--apply``.

Usage::

    cd apps/api
    uv run python -m app.scripts.purge_retired_integrations                  # report only
    uv run python -m app.scripts.purge_retired_integrations --apply
    uv run python -m app.scripts.purge_retired_integrations --retired-ids a b --apply
"""

from __future__ import annotations

import argparse
import asyncio
from collections.abc import Sequence
from dataclasses import dataclass

from app.config.oauth_config import get_integration_by_id
from app.db.postgresql import run_with_postgres
from app.db.repositories.integrations import integration_repository
from app.db.repositories.user_integrations import user_integration_repository
from app.services.composio.user_toolkits import load_user_toolkits
from app.services.integrations.user_integrations import invalidate_user_integration_caches
from app.services.mcp.mcp_tools_service import invalidate_mcp_tools_cache

DEFAULT_RETIRED_IDS = ["browserbase"]


@dataclass(frozen=True)
class RetiredIntegration:
    """What one retired id still has in the database."""

    integration_id: str
    user_ids: list[str]


async def require_retired(integration_ids: Sequence[str]) -> None:
    """Refuse an id the catalogue still defines, or a custom integration's: deleting it would disconnect users."""
    in_catalog = [i for i in integration_ids if get_integration_by_id(i) is not None]
    if in_catalog:
        raise ValueError(f"still in OAUTH_INTEGRATIONS, not retired: {', '.join(in_catalog)}")
    custom = [i for i in integration_ids if await integration_repository.get_custom(i)]
    if custom:
        raise ValueError(f"custom integrations, not retired built-ins: {', '.join(custom)}")


async def plan_retired(integration_id: str) -> RetiredIntegration:
    """Read the users whose records a retired id's row still carries."""
    return RetiredIntegration(
        integration_id=integration_id,
        user_ids=await user_integration_repository.user_ids_with_integration(integration_id),
    )


async def find_retired_rows() -> list[RetiredIntegration]:
    """Every platform row the catalogue no longer defines, with the users naming it."""
    return [
        await plan_retired(integration_id)
        for integration_id in sorted(await integration_repository.platform_ids())
        if get_integration_by_id(integration_id) is None
    ]


async def purge(plan: RetiredIntegration) -> bool:
    """Delete the plan's row, which cascades to its user records; bust the caches they fed."""
    deleted = await integration_repository.delete_platform(plan.integration_id)
    for user_id in plan.user_ids:
        await invalidate_user_integration_caches(user_id)
    if deleted:
        await invalidate_mcp_tools_cache()
    return deleted


async def _run(args: argparse.Namespace) -> None:
    await load_user_toolkits()
    await require_retired(args.retired_ids)

    for integration_id in args.retired_ids:
        plan = await plan_retired(integration_id)
        print(f"{integration_id}: {len(plan.user_ids)} user row(s)")
        if args.apply:
            deleted = await purge(plan)
            print(f"  row deleted: {'yes' if deleted else 'no'}")

    leftovers = await find_retired_rows()
    print(f"\nplatform rows outside OAUTH_INTEGRATIONS: {len(leftovers)}")
    for leftover in leftovers:
        print(f"  {leftover.integration_id}: {len(leftover.user_ids)} user row(s)")

    if not args.apply:
        print("\ndry run: nothing deleted. Re-run with --apply.")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--apply", action="store_true", help="Delete; default is report-only.")
    parser.add_argument(
        "--retired-ids",
        nargs="+",
        default=DEFAULT_RETIRED_IDS,
        metavar="ID",
        help="Integration ids removed from OAUTH_INTEGRATIONS (default: %(default)s).",
    )
    asyncio.run(run_with_postgres(_run(parser.parse_args())))


if __name__ == "__main__":
    main()

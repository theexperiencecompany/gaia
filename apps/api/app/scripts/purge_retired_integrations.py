#!/usr/bin/env python3
"""Remove what a retired integration leaves behind: built-ins, custom ones on a dead host, and moved servers.

Deleting an integration from OAUTH_INTEGRATIONS (browserbase, PR #876) leaves its
integrations row, so the user records, stored tools and MCP credentials naming it
stay. For each retired id this deletes that platform row, which cascades to all of
them, then busts the per-user integration caches and the global MCP tool roll-up so
nothing keeps serving the old state. An id the catalogue still defines, or a custom
integration's id, is refused before anything is read or deleted.

A custom integration whose MCP server sits on a dead host (--dead-hosts, Smithery by
default) is retired whoever made it: its row, every member's record, tools and
credentials go, and the marketplace forgets it. A built-in whose server moved to
another host (--moved-servers) keeps its users, but their stored credentials belong
to the old server, so they are dropped; where the new server needs a sign-in the
user is marked expired, so the app asks them to connect it again.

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
    uv run python -m app.scripts.purge_retired_integrations --dead-hosts smithery.ai --apply
"""

from __future__ import annotations

import argparse
import asyncio
from collections.abc import Sequence
from dataclasses import dataclass
from urllib.parse import urlparse

from app.config.oauth_config import get_integration_by_id
from app.constants.catalog import CATALOG_STORE_PROVIDER
from app.constants.integrations import IntegrationStatus
from app.core.lazy_loader import providers
from app.db.postgresql import run_with_postgres
from app.db.repositories.integrations import integration_repository
from app.db.repositories.user_integrations import user_integration_repository
from app.db.vector.catalog_store import CatalogStore, get_catalog_store
from app.models.integration_models import Integration
from app.models.oauth_models import MCPAuthType
from app.services.composio.user_toolkits import load_user_toolkits
from app.services.integrations.custom_crud import remove_custom_integration
from app.services.integrations.user_integrations import invalidate_user_integration_caches
from app.services.mcp.mcp_token_store import MCPTokenStore
from app.services.mcp.mcp_tools_service import invalidate_mcp_tools_cache

DEFAULT_RETIRED_IDS = ["browserbase"]
# Smithery stopped hosting the community servers custom integrations pointed at.
DEFAULT_DEAD_HOSTS = ["smithery.ai"]
# Built-ins moved off Smithery to their vendors' own servers (PR retiring Smithery).
DEFAULT_MOVED_SERVERS = ["context7", "perplexity"]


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


def is_on_host(server_url: str, host: str) -> bool:
    """Whether a server URL lives on host or one of its subdomains."""
    hostname = urlparse(server_url).hostname  # already lowercased by urlparse
    host = host.lower()
    return hostname is not None and (hostname == host or hostname.endswith(f".{host}"))


async def find_on_dead_hosts(hosts: Sequence[str]) -> list[Integration]:
    """Every custom integration whose MCP server sits on one of hosts."""
    return [
        doc
        for doc in await integration_repository.list_custom()
        if doc.mcp_config and any(is_on_host(doc.mcp_config.server_url, h) for h in hosts)
    ]


async def reset_moved_server(integration_id: str) -> list[str]:
    """Drop each user's old-server OAuth sign-in for a moved built-in; expire them where the new server needs a key.

    Only OAuth credentials are the old server's: a key pasted for the new one is kept, so a rerun undoes nothing.
    """
    integration = get_integration_by_id(integration_id)
    if integration is None or integration.mcp_config is None:
        raise ValueError(f"not a built-in MCP integration: {integration_id}")
    reset: list[str] = []
    for user_id in await user_integration_repository.user_ids_with_integration(integration_id):
        store = MCPTokenStore(user_id)
        credential = await store.get_credential(integration_id)
        if credential is None or credential.auth_type != MCPAuthType.OAUTH:
            continue
        # Expire first: a run stopped between the two writes leaves the credential, so a rerun finishes it.
        if integration.mcp_config.requires_auth:
            await user_integration_repository.set_status(
                user_id, integration_id, status=IntegrationStatus.EXPIRED
            )
        await store.delete_credentials(integration_id)
        await invalidate_user_integration_caches(user_id)
        reset.append(user_id)
    return reset


async def open_catalog_store() -> None:
    """Make the tool catalogue reachable before any row goes: its cleanup runs after the delete and is never retried.

    The API seeds the catalogue at boot; this process only removes rows, which needs no embedder or tool registry.
    """
    providers.register(name=CATALOG_STORE_PROVIDER, loader_func=CatalogStore)
    await get_catalog_store()


async def _retire_dead_hosts(hosts: Sequence[str], apply: bool) -> None:
    doomed = await find_on_dead_hosts(hosts)
    print(f"\ncustom integrations on {', '.join(hosts)}: {len(doomed)}")
    if apply and doomed:
        await open_catalog_store()
    for doc in doomed:
        users = await user_integration_repository.user_ids_with_integration(doc.integration_id)
        print(f"  {doc.name} ({doc.integration_id}): {len(users)} user row(s)")
        if apply:
            removed = await remove_custom_integration(doc, owner=None)
            print(f"    removed: {'yes' if removed else 'no'}")


async def _reset_moved(integration_ids: Sequence[str], apply: bool) -> None:
    print(f"\nmoved built-ins: {', '.join(integration_ids)}")
    for integration_id in integration_ids:
        if apply:
            reset = await reset_moved_server(integration_id)
            print(f"  {integration_id}: old sign-in dropped for {len(reset)} user(s)")
        else:
            users = await user_integration_repository.user_ids_with_integration(integration_id)
            print(f"  {integration_id}: {len(users)} user(s); those with an old sign-in lose it")


async def _run(args: argparse.Namespace) -> None:
    await load_user_toolkits()
    await require_retired(args.retired_ids)

    for integration_id in args.retired_ids:
        plan = await plan_retired(integration_id)
        print(f"{integration_id}: {len(plan.user_ids)} user row(s)")
        if args.apply:
            deleted = await purge(plan)
            print(f"  row deleted: {'yes' if deleted else 'no'}")

    await _retire_dead_hosts(args.dead_hosts, args.apply)
    await _reset_moved(args.moved_servers, args.apply)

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
    parser.add_argument(
        "--dead-hosts",
        nargs="*",
        default=DEFAULT_DEAD_HOSTS,
        metavar="HOST",
        help="Retire custom integrations served from these hosts (default: %(default)s).",
    )
    parser.add_argument(
        "--moved-servers",
        nargs="*",
        default=DEFAULT_MOVED_SERVERS,
        metavar="ID",
        help="Built-ins whose MCP server moved; their stored credentials are dropped (default: %(default)s).",
    )
    asyncio.run(run_with_postgres(_run(parser.parse_args())))


if __name__ == "__main__":
    main()

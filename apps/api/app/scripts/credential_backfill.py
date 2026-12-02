#!/usr/bin/env python3
"""Re-seal every secret stored before envelope encryption under its owner's data key.

Three stores: each sealed column of mcp_credentials (a Fernet token, a v2 ring value, or a
plaintext DCR registration), each provider_credentials row (Fernet under the instance secret,
re-sealed under the instance's own data key) and each browser_profiles blob (Fernet under
BROWSER_STATE_ENCRYPTION_KEY). Each one opens (audited) and is sealed again as v3, bound to its
cell. A value that does not open is counted and left as it is.

Idempotent: a v3 value is skipped. Dry run unless --apply; it prints counts per column and
format, never a value. Once it has run with --apply in a deployment, envelope/legacy.py
can be deleted, with INSTANCE_SECRET's Fernet role and BROWSER_STATE_ENCRYPTION_KEY.

Usage::

    cd apps/api
    uv run python -m app.scripts.credential_backfill            # counts only
    uv run python -m app.scripts.credential_backfill --apply
"""

from __future__ import annotations

import argparse
import asyncio
from collections import Counter
from collections.abc import Awaitable, Callable
from functools import partial

from sqlalchemy import select

from app.db.postgresql import get_db_session
from app.db.repositories.browser_profiles import browser_profile_repository
from app.db.repositories.provider_credentials import provider_credentials_repository
from app.models.db_oauth import MCPCredential
from app.services.envelope.cipher import (
    SEALED_FORMAT,
    BrowserStateCell,
    CredentialCell,
    CredentialColumn,
    CredentialPurpose,
    CredentialUnreadableError,
    ProviderCredentialCell,
    SealedCell,
    SealFormat,
)
from app.services.envelope.legacy import stored_format
from app.services.envelope.sealing import audited_open, seal
from app.services.mcp.credential_vault import stored_value

# What a count says of a value that did not open; every other state is the format it was found in.
UNREADABLE = "unreadable"
PROVIDER_STORE = "provider_credentials"
BROWSER_STORE = "browser_profiles"
_SEALED_PREFIX = f"{SEALED_FORMAT}."


def _write(cred: MCPCredential, column: CredentialColumn, sealed: str) -> None:
    match column:
        case CredentialColumn.ACCESS_TOKEN:
            cred.access_token = sealed
        case CredentialColumn.REFRESH_TOKEN:
            cred.refresh_token = sealed
        case CredentialColumn.CREDENTIAL:
            cred.credential = sealed
        case CredentialColumn.CLIENT_REGISTRATION:
            cred.client_registration = sealed


async def _reseal(
    cred: MCPCredential,
    column: CredentialColumn,
    stored: str,
    found: SealFormat,
    apply: bool,
) -> str:
    """Open one pre-envelope value and, applying, seal it as v3; return what to count it as."""
    cell = CredentialCell(cred.user_id, cred.integration_id, column)
    try:
        plaintext = (
            stored
            if found == SealFormat.PLAINTEXT
            else await audited_open(cell, stored, CredentialPurpose.BACKFILL)
        )
    except CredentialUnreadableError:
        return UNREADABLE
    if apply:
        _write(cred, column, await seal(cell, plaintext))
    return found.value


async def _move_fernet(
    store: str,
    cell: SealedCell,
    stored: str,
    apply: bool,
    write: Callable[[str], Awaitable[None]],
    counts: Counter[tuple[str, str]],
) -> None:
    """Open a Fernet value and, applying, write it back sealed as v3; count what happened."""
    try:
        plaintext = await audited_open(cell, stored, CredentialPurpose.BACKFILL)
    except CredentialUnreadableError:
        counts[(store, UNREADABLE)] += 1
        return
    if apply:
        await write(await seal(cell, plaintext))
    counts[(store, SealFormat.FERNET.value)] += 1


async def _backfill_providers(apply: bool, counts: Counter[tuple[str, str]]) -> None:
    repo = provider_credentials_repository
    if sealed := await repo.count_with_prefix(_SEALED_PREFIX):
        counts[(PROVIDER_STORE, SealFormat.SEALED.value)] = sealed
    for doc in await repo.list_without_prefix(_SEALED_PREFIX):
        await _move_fernet(
            PROVIDER_STORE,
            ProviderCredentialCell(doc.provider),
            doc.data_encrypted,
            apply,
            partial(repo.upsert_encrypted, doc.provider),
            counts,
        )


async def _backfill_browser(apply: bool, counts: Counter[tuple[str, str]]) -> None:
    repo = browser_profile_repository
    if sealed := await repo.count_with_prefix(_SEALED_PREFIX):
        counts[(BROWSER_STORE, SealFormat.SEALED.value)] = sealed
    for profile in await repo.list_without_prefix(_SEALED_PREFIX):
        await _move_fernet(
            BROWSER_STORE,
            BrowserStateCell(profile.user_id, profile.domain),
            profile.storage_state_blob,
            apply,
            partial(repo.upsert_storage_state_blob, profile.user_id, profile.domain),
            counts,
        )


async def backfill(apply: bool) -> Counter[tuple[str, str]]:
    """Re-seal what is not v3 yet; return counts by (column or store, format found)."""
    counts: Counter[tuple[str, str]] = Counter()
    async with get_db_session() as session:
        creds = (await session.execute(select(MCPCredential))).scalars().all()
        for cred in creds:
            for column in CredentialColumn:
                stored = stored_value(cred, column)
                if not stored:
                    continue
                found = stored_format(column, stored)
                outcome = found.value
                if found != SealFormat.SEALED:
                    outcome = await _reseal(cred, column, stored, found, apply)
                counts[(column.value, outcome)] += 1
        if apply:
            await session.commit()
        else:
            await session.rollback()
    await _backfill_providers(apply, counts)
    await _backfill_browser(apply, counts)
    return counts


async def _run(apply: bool) -> None:
    counts = await backfill(apply)
    verb = "re-sealed" if apply else "would re-seal"
    for (column, found), count in sorted(counts.items()):
        print(f"{column:20} {found:12} {count}")
    moved = sum(
        n for (_, found), n in counts.items() if found not in {SealFormat.SEALED, UNREADABLE}
    )
    print(
        f"{verb} {moved} value(s); {sum(n for (_, f), n in counts.items() if f == UNREADABLE)} unreadable left as they are"
    )


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--apply", action="store_true", help="write the re-sealed values")
    asyncio.run(_run(parser.parse_args().apply))


if __name__ == "__main__":
    main()

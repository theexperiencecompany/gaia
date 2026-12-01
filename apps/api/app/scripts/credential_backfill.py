#!/usr/bin/env python3
"""Re-seal every MCP credential stored before envelope encryption under its owner's data key.

Each sealed column of mcp_credentials is read as it is stored: a Fernet token, a v2 ring value,
or a plaintext DCR registration. Each one opens (audited) and is sealed again as v3, bound to its
user, integration and column. A value that does not open is counted and left as it is.

Idempotent: a v3 value is skipped. Dry run unless --apply; it prints counts per column and
format, never a value. Once it has run with --apply in a deployment, credential_legacy.py
can be deleted.

Usage::

    cd apps/api
    uv run python -m app.scripts.credential_backfill            # counts only
    uv run python -m app.scripts.credential_backfill --apply
"""

from __future__ import annotations

import argparse
import asyncio
from collections import Counter

from sqlalchemy import select

from app.db.postgresql import get_db_session
from app.models.db_oauth import MCPCredential
from app.services.mcp.credential_cipher import (
    CredentialCell,
    CredentialColumn,
    CredentialPurpose,
    CredentialUnreadableError,
    SealFormat,
    is_sealed,
)
from app.services.mcp.credential_vault import audited_open, seal, stored_value

PLAINTEXT = "plaintext"
UNREADABLE = "unreadable"


def _format(column: CredentialColumn, stored: str) -> str:
    if is_sealed(stored):
        return SealFormat.SEALED.value
    if column is CredentialColumn.CLIENT_REGISTRATION and stored.startswith("{"):
        return PLAINTEXT
    return SealFormat.RING.value if stored.startswith(f"{SealFormat.RING}.") else SealFormat.FERNET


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
    cred: MCPCredential, column: CredentialColumn, stored: str, found: str, apply: bool
) -> str:
    """Open one pre-envelope value and, applying, seal it as v3; return what to count it as."""
    cell = CredentialCell(cred.user_id, cred.integration_id, column)
    try:
        plaintext = (
            stored
            if found == PLAINTEXT
            else await audited_open(cell, stored, CredentialPurpose.BACKFILL)
        )
    except CredentialUnreadableError:
        return UNREADABLE
    if apply:
        _write(cred, column, await seal(cell, plaintext))
    return found


async def backfill(apply: bool) -> Counter[tuple[str, str]]:
    """Re-seal what is not v3 yet; return counts by (column, format found)."""
    counts: Counter[tuple[str, str]] = Counter()
    async with get_db_session() as session:
        creds = (await session.execute(select(MCPCredential))).scalars().all()
        for cred in creds:
            for column in CredentialColumn:
                stored = stored_value(cred, column)
                if not stored:
                    continue
                found = _format(column, stored)
                if found != SealFormat.SEALED:
                    found = await _reseal(cred, column, stored, found, apply)
                counts[(column.value, found)] += 1
        if apply:
            await session.commit()
        else:
            await session.rollback()
    return counts


async def _run(apply: bool) -> None:
    counts = await backfill(apply)
    verb = "re-sealed" if apply else "would re-seal"
    for (column, found), count in sorted(counts.items()):
        print(f"{column:20} {found:12} {count}")
    moved = sum(n for (_, found), n in counts.items() if found not in {"v3", UNREADABLE})
    print(
        f"{verb} {moved} value(s); {sum(n for (_, f), n in counts.items() if f == UNREADABLE)} unreadable left as they are"
    )


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--apply", action="store_true", help="write the re-sealed values")
    asyncio.run(_run(parser.parse_args().apply))


if __name__ == "__main__":
    main()

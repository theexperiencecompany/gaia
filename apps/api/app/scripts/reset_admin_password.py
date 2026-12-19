#!/usr/bin/env python3
"""Give the self-host administrator a new password when they are locked out.

Only the administrator's auth_credentials row changes: a new password hash,
and a bumped token_version that signs out every existing session. The account,
its data and every member are untouched. The new password is printed once;
sign in with it, then change it in Settings.

Usage (on the host that runs GAIA)::

    docker compose -p gaia-selfhost exec gaia-backend python -m app.scripts.reset_admin_password
"""

from __future__ import annotations

import argparse
import asyncio
import secrets

from app.constants.auth import RESET_PASSWORD_TOKEN_BYTES
from app.db.postgresql import run_with_postgres
from app.db.repositories.local_credentials import local_credentials_repository
from app.models.auth_models import LocalCredentialUpdate
from app.utils.password_hashing import hash_password


async def reset_admin_credential() -> str | None:
    """Set a new random admin password and revoke every admin session; None without an admin."""
    admin = await local_credentials_repository.get_admin()
    if admin is None:
        return None
    password = secrets.token_urlsafe(RESET_PASSWORD_TOKEN_BYTES)
    await local_credentials_repository.update(
        admin.user_id,
        LocalCredentialUpdate(
            password_hash=hash_password(password), token_version=admin.token_version + 1
        ),
    )
    return password


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.parse_args()

    password = asyncio.run(run_with_postgres(reset_admin_credential()))
    if password is None:
        print("No admin account found — create one at /signup")
        return
    print(f"New admin password: {password}")
    print("Every admin session was signed out. Sign in with it, then change it in Settings.")


if __name__ == "__main__":
    main()

"""Mint one-time links: an opaque code bound server-side to what it opens.

Nothing sensitive travels in the link. The repository (db/repositories/one_time_links.py)
reads a code without spending it, or spends it atomically (GETDEL) so it opens at most once.
"""

import secrets

from pydantic import BaseModel

from app.config.settings import settings
from app.constants.one_time_links import (
    ONE_TIME_LINK_CODE_BYTES,
    ONE_TIME_LINK_PATHS,
    OneTimeLinkKind,
)
from app.db.repositories.one_time_links import one_time_link_repository


async def mint_link(kind: OneTimeLinkKind, binding: BaseModel, ttl_seconds: int) -> str | None:
    """Store the binding under a new code and return the link's URL; None when it could not be stored."""
    if ttl_seconds <= 0:
        return None
    code = secrets.token_urlsafe(ONE_TIME_LINK_CODE_BYTES)
    if not await one_time_link_repository.save(kind, code, binding, ttl_seconds):
        return None
    return f"{settings.FRONTEND_URL.removesuffix('/')}{ONE_TIME_LINK_PATHS[kind]}/{code}"

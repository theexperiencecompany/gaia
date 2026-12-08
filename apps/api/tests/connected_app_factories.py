"""Connected-app grants written straight to their table, for tests of what follows a consent."""

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime
from uuid import uuid4

from sqlalchemy.ext.asyncio import AsyncSession

from app.models.connected_app import ConnectedAppGrant, ConnectedAppScope
from app.services.refresh_credential import generate_refresh_token, hash_refresh_token


@dataclass(frozen=True)
class SeededGrant:
    grant_id: str
    refresh_token: str


async def seed_grant(
    session: AsyncSession,
    user_id: str,
    client_id: str,
    *,
    last_seen_at: datetime,
    scopes: Sequence[ConnectedAppScope] = (ConnectedAppScope.READ,),
) -> SeededGrant:
    """Insert an active grant and return the refresh token only its app would hold."""
    grant_id = str(uuid4())
    refresh_token = generate_refresh_token()
    session.add(
        ConnectedAppGrant(
            id=grant_id,
            user_id=user_id,
            client_id=client_id,
            scopes=list(scopes),
            refresh_token_hash=hash_refresh_token(refresh_token),
            last_seen_at=last_seen_at,
        )
    )
    await session.commit()
    return SeededGrant(grant_id=grant_id, refresh_token=refresh_token)

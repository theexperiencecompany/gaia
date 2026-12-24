"""Account erasure on real Postgres: deleting the users row takes every row the user owns.

The erasure script's Postgres phase deletes the bot sessions of the user's linked platform
accounts (they key on the platform account, not the user), then the users row; the foreign keys
cascade to everything else. Only the checkpoint connection is a stand-in, since no conversation
is swept here.
"""

from __future__ import annotations

from datetime import UTC, datetime
from pathlib import Path
from unittest.mock import MagicMock

import pytest
from sqlalchemy.ext.asyncio import AsyncEngine
from tests.helpers import ensure_postgres_conversation

from app.db.repositories.bot_sessions import BotSessionsRepository
from app.db.repositories.device_tokens import DeviceTokensRepository
from app.db.repositories.subscriptions import SubscriptionsRepository
from app.db.repositories.users import UserRepository
from app.models.device_token_models import PlatformType
from app.models.payment_models import SubscriptionDocument, SubscriptionStatus
from app.models.user_models import (
    BioStatus,
    OnboardingPhase,
    OnboardingPreferences,
    UserDocument,
)
from app.scripts.delete_user_account import (
    _delete_postgres_data,
    _failures,
    _Footprint,
    _pg_inventory,
)
from app.services.platform_link_service import linked_platforms_of
from shared.py.ids import new_object_id

pytestmark = pytest.mark.usefixtures("pg_engine")

users = UserRepository()
AT = datetime(2026, 6, 1, tzinfo=UTC)


async def _owner_of_everything(engine: AsyncEngine) -> UserDocument:
    user = await users.create(UserDocument(email=f"{new_object_id()}@gaia.dev", name="Gone"))
    await users.complete_onboarding(
        user.id,
        phase=OnboardingPhase.COMPLETED,
        bio_status=BioStatus.PENDING,
        preferences=OnboardingPreferences(profession="eng"),
    )
    await users.link_platform(user.id, "telegram", {"id": f"tg-{user.id}"}, AT)
    conversation_id = new_object_id()
    await ensure_postgres_conversation(engine, conversation_id, user.id)
    await BotSessionsRepository().claim_session(
        session_key=f"telegram:tg-{user.id}:tg-{user.id}",
        platform="telegram",
        platform_user_id=f"tg-{user.id}",
        channel_id=None,
        candidate_conversation_id=conversation_id,
    )
    await DeviceTokensRepository().register(
        user_id=user.id,
        token=f"ExponentPushToken[{user.id}]",
        platform=PlatformType.IOS,
        device_id=f"iphone-{user.id}",
    )
    await SubscriptionsRepository().create(
        SubscriptionDocument(
            dodo_subscription_id=f"sub_{user.id}",
            user_id=user.id,
            product_id="pdt_pro",
            status=SubscriptionStatus.ACTIVE,
            created_at=AT,
        )
    )
    stored = await users.get(user.id)
    assert stored is not None
    return stored


def _footprint(user: UserDocument) -> _Footprint:
    return _Footprint(
        pg=MagicMock(),
        redis_client=MagicMock(),
        composio=MagicMock(),
        workos=MagicMock(),
        uid=user.id,
        email=user.email or "",
        platform_links=linked_platforms_of(user),
        conversation_ids=[],
        composio_accounts=[],
        sandbox_ids=[],
        workos_users=[],
        redis_keys=[],
        jfs_path=Path("/nonexistent"),
        link_snapshots=[],
        edition_keys=[],
    )


async def test_the_postgres_phase_leaves_nothing_of_the_user_and_spares_everyone_else(
    pg_engine: AsyncEngine,
) -> None:
    _failures.clear()
    gone, kept = await _owner_of_everything(pg_engine), await _owner_of_everything(pg_engine)
    before = await _pg_inventory(gone.id)
    kept_before = await _pg_inventory(kept.id)
    assert {
        "users",
        "user_onboarding",
        "user_platform_links",
        "device_tokens",
        "subscriptions",
    } <= set(before)

    await _delete_postgres_data(_footprint(gone))

    assert _failures == []
    assert await _pg_inventory(gone.id) == {}
    assert await users.get(gone.id) is None
    sessions = await BotSessionsRepository().list_sessions(platform="telegram")
    assert [session.platform_user_id for session in sessions] == [f"tg-{kept.id}"]
    assert await _pg_inventory(kept.id) == kept_before

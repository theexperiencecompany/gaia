"""Dev-only identity + seeding service.

Bootstraps users and sample data for agent-driven end-to-end testing. Every
write reuses the real production path (store_user_info, create_todo,
create_conversation_service, PlatformLinkService.link_account) so seeded
shapes can never drift from what the app actually produces. Mounted only in
development behind the auth bypass — see create_app.
"""

import asyncio
from datetime import UTC, datetime, timedelta
from typing import cast

from fastapi import UploadFile

from app.constants.auth import DEV_USER_MISSING_HINT
from app.constants.log_tags import LogTag
from app.constants.payments import (
    DEV_PRO_PRODUCT_ID,
    DEV_PRO_TERM_DAYS,
    DEV_SUBSCRIPTION_PREFIX,
)
from app.db.repositories.conversations import conversation_repository
from app.db.repositories.notifications import notification_repository
from app.db.repositories.projects import project_repository
from app.db.repositories.subscriptions import subscription_repository
from app.db.repositories.todos import todo_repository
from app.db.repositories.users import user_repository
from app.models.chat_models import ConversationModel, ConversationSource
from app.models.files_models import FileDocument
from app.models.notification.notification_models import (
    ChannelConfig,
    NotificationContent,
    NotificationRequest,
    NotificationStatus,
)
from app.models.payment_models import SubscriptionDocument, SubscriptionStatus
from app.models.todo_models import TodoModel
from app.models.user_models import (
    AuthenticatedUser,
    BioStatus,
    OnboardingPhase,
    OnboardingPreferences,
    UserDocument,
)
from app.schemas.dev_schemas import (
    DeleteDevUserResponse,
    DevDeletedCounts,
    SeedDevDataResponse,
    SeedHoloCardRequest,
    SeedHoloCardResponse,
    SeedNotificationItem,
    SeedNotificationsResponse,
)
from app.services.conversation_service import create_conversation_service
from app.services.files import FileService
from app.services.notification_service import notification_service
from app.services.oauth.oauth_service import store_user_info
from app.services.payments.plan_cache import invalidate_plan_cache
from app.services.platform_link_service import (
    AccountHasDifferentPlatformError,
    Platform,
    PlatformAccountTakenError,
    PlatformLinkService,
    link_conflict_error,
)
from app.services.todos.todo_service import TodoService
from app.services.triggers.subscription_service import teardown_subscriptions
from app.utils.errors import create_error
from shared.py.wide_events import log


async def require_dev_user(email: str) -> UserDocument:
    """Load a user by email or raise a 404 that points at the mint endpoint."""
    user = await user_repository.get_by_email(email)
    if user is None:
        raise create_error(
            message=f"No dev user exists for {email!r}",
            why="the user has not been minted yet",
            fix=DEV_USER_MISSING_HINT,
            status_code=404,
        )
    return user


async def mint_dev_user(email: str, name: str | None = None) -> UserDocument:
    """Idempotently find-or-create a dev user via the real signup path."""
    existing = await user_repository.get_by_email(email)
    if existing is not None:
        return existing

    user_id, is_new = await store_user_info(
        name=name,
        email=email,
        picture_url=None,
        auth_method=None,
        # Same stored shape as real signup, but a minted dev user must never
        # send a welcome email, join the marketing audience, or hit PostHog.
        external_side_effects=False,
    )
    log.info(f"{LogTag.DEV} minted dev user", email=email, user_id=str(user_id), is_new=is_new)
    user_doc = await user_repository.get(str(user_id))
    if user_doc is None:
        raise create_error(
            message="Dev user creation did not persist",
            why="store_user_info returned an id with no matching document",
            status_code=500,
        )
    return user_doc


async def attach_dev_file(
    email: str,
    conversation_id: str,
    file: UploadFile,
    content_length: int | None,
) -> FileDocument:
    """Ingest a file for a dev user's conversation through the real upload path.

    Calls the same FileService.upload the production upload handler calls, skipping
    only the conversation-ownership check (meaningless here; the router 404s outside
    development). conversation_id must match the one the subsequent dev/executor run
    uses, since prepare_executor_execution reconstructs uploads from that id alone.
    """
    user = await require_dev_user(email)
    # CacheInvalidator erases the wrapped function's return type; FileService.upload
    # is declared -> FileDocument, so this is correct by construction.
    document = cast(
        FileDocument,
        await FileService.upload(
            file=file,
            user_id=user.id,
            conversation_id=conversation_id,
            content_length=content_length,
        ),
    )
    log.info(
        f"{LogTag.DEV} attached file to dev conversation",
        email=email,
        user_id=user.id,
        conversation_id=conversation_id,
        file_id=document.file_id,
        content_type=document.type,
        extracted=document.page_wise_summary is not None,
    )
    return document


async def seed_dev_data(
    email: str,
    todos: int,
    conversations: int,
    platform_links: list[str],
    *,
    pro: bool = False,
) -> SeedDevDataResponse:
    """Create deterministic sample data for an existing dev user via real services."""
    for platform in platform_links:
        if not Platform.is_valid(platform):
            raise create_error(
                message=f"Unknown platform {platform!r}",
                why="not one of the supported bot platforms",
                fix=f"use one of: {', '.join(Platform.values())}",
                status_code=400,
            )

    user = await require_dev_user(email)
    user_id = user.id

    # Same complete_onboarding() gate/phase/bio placeholder, minus background
    # personalization jobs (seeding must not depend on Redis workers).
    await user_repository.complete_onboarding(
        user_id,
        phase=OnboardingPhase.COMPLETED,
        bio_status=BioStatus.NO_GMAIL,
        preferences=OnboardingPreferences(profession="Developer", response_style="casual"),
    )

    # The seeded platform_user_id is part of the seed CONTRACT (harness clients
    # inject messages as it) — it is returned in the response, never re-derived
    # by consumers.
    platform_user_ids = {platform: f"dev-{platform}-{user_id}" for platform in platform_links}

    # Every link is checked before any is written, so another user's account is a 409
    # with nothing written; a different account of this user's own is replaced, since
    # the seed decides who the harness's synthetic id reaches.
    try:
        replaced = [
            platform
            for platform, platform_user_id in platform_user_ids.items()
            if await _holds_other_account(user_id, platform, platform_user_id)
        ]
        await asyncio.gather(
            *(PlatformLinkService.unlink_account(user_id, platform) for platform in replaced)
        )
        await asyncio.gather(
            *(
                PlatformLinkService.link_account(
                    user_id=user_id,
                    platform=platform,
                    platform_user_id=platform_user_id,
                    profile={
                        "username": f"dev_{platform}",
                        "display_name": user.name or email,
                    },
                )
                for platform, platform_user_id in platform_user_ids.items()
            )
        )
    except (PlatformAccountTakenError, AccountHasDifferentPlatformError) as e:
        raise link_conflict_error(e) from e

    if pro:
        await _grant_dev_pro(user_id)

    await asyncio.gather(
        *(
            TodoService.create_todo_with_workflow(TodoModel(title=f"Sample todo {i + 1}"), user_id)
            for i in range(todos)
        ),
        *(
            create_conversation_service(
                ConversationModel(
                    conversation_id=f"dev-seed-{user_id}-{i + 1}",
                    description=f"Sample conversation {i + 1}",
                    source=ConversationSource.WEB,
                ),
                AuthenticatedUser(user_id=user_id),
            )
            for i in range(conversations)
        ),
    )

    log.info(
        f"{LogTag.DEV} seeded dev data",
        email=email,
        user_id=user_id,
        todos=todos,
        conversations=conversations,
        platforms=platform_links,
    )
    return SeedDevDataResponse(
        email=email,
        user_id=user_id,
        todos_created=todos,
        conversations_created=conversations,
        platforms_linked=platform_links,
        platform_user_ids=platform_user_ids,
        pro=pro,
    )


async def seed_dev_notifications(
    email: str, items: list[SeedNotificationItem]
) -> SeedNotificationsResponse:
    """Converge the user's demo notifications to `items`, keyed for idempotency.

    Creates through the real orchestrator and in-app channel, so a seeded row is
    the same delivered record the product writes. Only rows carrying a demo key
    are replaced; a user's own notifications are untouched.
    """
    user = await require_dev_user(email)
    keys = [f"demo:{item.key}" for item in items]
    deleted = await notification_repository.delete_demo_seeded(user.id, keys)

    created = 0
    for item in items:
        record = await notification_service.create_notification(
            NotificationRequest(
                user_id=user.id,
                source=item.source,
                type=item.type,
                priority=item.priority,
                channels=[ChannelConfig(channel_type="inapp")],
                content=NotificationContent(title=item.title, body=item.body),
                metadata={"demo_seed_key": f"demo:{item.key}"},
                created_at=item.created_at or datetime.now(UTC),
            )
        )
        if record is None:
            continue
        created += 1
        if item.read:
            await notification_repository.update_fields(
                record.id,
                status=NotificationStatus.READ.value,
                read_at=datetime.now(UTC),
            )

    log.info(
        f"{LogTag.DEV} seeded demo notifications",
        email=email,
        user_id=user.id,
        deleted=deleted,
        created=created,
    )
    return SeedNotificationsResponse(
        email=email,
        user_id=user.id,
        deleted=deleted,
        created=created,
    )


async def seed_dev_holo_card(payload: SeedHoloCardRequest) -> SeedHoloCardResponse:
    """Give the public `/profile/{user_id}` route a card with real content."""
    user = await require_dev_user(payload.email)
    updated = await user_repository.set_holo_card_profile(
        user.id,
        house=payload.house,
        personality_phrase=payload.personality_phrase,
        user_bio=payload.user_bio,
        account_number=payload.account_number,
        member_since=payload.member_since,
        overlay_color=payload.overlay_color,
        overlay_opacity=payload.overlay_opacity,
    )
    if not updated:
        raise create_error(
            message="Dev user disappeared while setting the holo card",
            why="the profile card write matched no user document",
            status_code=404,
        )
    log.info(
        f"{LogTag.DEV} seeded demo holo card",
        email=payload.email,
        user_id=user.id,
        house=payload.house,
    )
    return SeedHoloCardResponse(
        email=payload.email,
        user_id=user.id,
        house=payload.house,
        account_number=payload.account_number,
    )


async def _grant_dev_pro(user_id: str) -> None:
    """Give the user an active dev subscription unless one is already active."""
    if await subscription_repository.get_active_for_user(user_id):
        return
    now = datetime.now(UTC)
    await subscription_repository.create(
        SubscriptionDocument(
            dodo_subscription_id=f"{DEV_SUBSCRIPTION_PREFIX}{user_id}",
            user_id=user_id,
            product_id=DEV_PRO_PRODUCT_ID,
            status=SubscriptionStatus.ACTIVE.value,
            next_billing_date=(now + timedelta(days=DEV_PRO_TERM_DAYS)).isoformat(),
            previous_billing_date=now.isoformat(),
            created_at=now,
        )
    )
    await invalidate_plan_cache(user_id)


async def _holds_other_account(user_id: str, platform: str, platform_user_id: str) -> bool:
    """Return whether the user has a different account linked on platform; raise if another user holds this one."""
    try:
        await PlatformLinkService.ensure_linkable(user_id, platform, platform_user_id)
    except AccountHasDifferentPlatformError:
        return True
    return False


async def delete_dev_user(email: str) -> DeleteDevUserResponse:
    """Remove a dev user and the todos/conversations/projects it owns."""
    user = await require_dev_user(email)
    user_id = user.id

    # Same rule as every other delete path: unregister while the documents still
    # name their Composio triggers. Dev accounts are exactly where orphaned
    # triggers accumulate unnoticed, because nobody is watching that Composio org.
    for todo in await todo_repository.list_for_user(user_id):
        if todo.trigger_subscriptions and todo.id:
            await teardown_subscriptions(todo.id, user_id, reason="user_deleted")

    todos_deleted = await todo_repository.delete_all_for_user(user_id)
    conversations_deleted = len(await conversation_repository.delete_all_for_user(user_id))
    projects_deleted = await project_repository.delete_all_for_user(user_id)
    user_deleted = int(await user_repository.delete(user_id))

    log.info(
        f"{LogTag.DEV} deleted dev user",
        email=email,
        user_id=user_id,
        todos=todos_deleted,
        conversations=conversations_deleted,
        projects=projects_deleted,
    )
    return DeleteDevUserResponse(
        email=email,
        user_id=user_id,
        deleted=DevDeletedCounts(
            todos=todos_deleted,
            conversations=conversations_deleted,
            projects=projects_deleted,
            user=user_deleted,
        ),
    )

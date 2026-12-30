"""Dev-only identity + seeding service.

Bootstraps users and sample data for agent-driven end-to-end testing. Every
write reuses the real production path (store_user_info, create_todo,
create_conversation_service, PlatformLinkService.link_account) so seeded
shapes can never drift from what the app actually produces. Mounted only in
development behind the auth bypass — see create_app.
"""

import asyncio
from datetime import UTC, datetime, timedelta

from fastapi import UploadFile

from app.constants.auth import DEV_USER_MISSING_HINT
from app.constants.log_tags import LogTag
from app.constants.mascot import MascotEyeStyle, MascotSkin
from app.constants.notifications import DEV_SEED_NOTIFICATION_KIND, NotificationChannel
from app.constants.payments import (
    DEV_PRO_PRODUCT_ID,
    DEV_PRO_TERM_DAYS,
    DEV_SUBSCRIPTION_PREFIX,
)
from app.constants.platform_links import Platform
from app.db.repositories.conversations import conversation_repository
from app.db.repositories.projects import project_repository
from app.db.repositories.subscriptions import subscription_repository
from app.db.repositories.todos import todo_repository
from app.db.repositories.user_mascots import user_mascot_repository
from app.db.repositories.users import user_repository
from app.db.unit_of_work import unit_of_work
from app.models.chat_models import ConversationModel, ConversationSource
from app.models.conversation_models import ConversationDocument
from app.models.files_models import FileDocument
from app.models.mascot_models import Mascot
from app.models.notification.notification_models import (
    ChannelConfig,
    NotificationContent,
    NotificationRequest,
    NotificationSourceEnum,
    notification_id,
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
    SeedDevDataRequest,
    SeedDevDataResponse,
)
from app.services.conversation_service import create_conversation_service
from app.services.dev_postmarks_seed import seed_dev_editions, seed_dev_postmarks
from app.services.files import FileService
from app.services.notification_service import notification_service
from app.services.oauth.oauth_service import store_user_info
from app.services.payments.plan_cache import invalidate_plan_cache
from app.services.platform_link_service import (
    AccountHasDifferentPlatformError,
    PlatformAccountTakenError,
    PlatformLinkService,
    link_conflict_error,
)
from app.services.sandbox.lifecycle import mark_sandbox_dead
from app.services.todos.todo_service import TodoService
from app.services.triggers.subscription_service import teardown_subscriptions
from app.utils.errors import ConversationAlreadyExistsError, create_error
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
    user_id, is_new = await store_user_info(
        name=name,
        email=email,
        picture_url=None,
        auth_method=None,
        # Same stored shape as real signup, but a minted dev user must never
        # send a welcome email or hit PostHog.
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


async def ensure_dev_conversation(user_id: str, conversation_id: str) -> None:
    """Idempotently ensure a conversation head exists for a dev user and id.

    The files table enforces a foreign key to conversations(conversation_id, user_id),
    and executor preparation reads the conversation row for open items. Dev runs
    frequently mint a fresh conversation_id on the client, so seed the head row
    before uploading or executing.
    """
    if await conversation_repository.exists(conversation_id, user_id=user_id):
        return
    try:
        await conversation_repository.create(
            ConversationDocument(
                user_id=user_id,
                conversation_id=conversation_id,
                description="Dev conversation",
                source=ConversationSource.WEB,
            )
        )
    except ConversationAlreadyExistsError:
        return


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
    await ensure_dev_conversation(user.id, conversation_id)
    # CacheInvalidator erases the wrapped function's return type; FileService.upload
    # is declared -> FileDocument, so this is correct by construction.
    document = await FileService.upload(
        file=file,
        user_id=user.id,
        conversation_id=conversation_id,
        content_length=content_length,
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


@unit_of_work
async def _land_on_the_app(user_id: str) -> None:
    """Put a seeded user past onboarding and the introduction to their GAIA."""
    # Same complete_onboarding() gate/phase/bio placeholder, minus background
    # personalization jobs (seeding must not depend on Redis workers).
    await user_repository.complete_onboarding(
        user_id,
        phase=OnboardingPhase.COMPLETED,
        bio_status=BioStatus.NO_GMAIL,
        preferences=OnboardingPreferences(profession="Developer", response_style="casual"),
    )
    if await user_mascot_repository.get(user_id) is None:
        await user_mascot_repository.save(
            user_id,
            Mascot(name="GAIA", skin=MascotSkin.GAIA, eye_style=MascotEyeStyle.SMOOTH),
        )


async def seed_dev_data(request: SeedDevDataRequest) -> SeedDevDataResponse:
    """Create deterministic sample data for an existing dev user via real services."""
    for platform in request.platform_links:
        if not Platform.is_valid(platform):
            raise create_error(
                message=f"Unknown platform {platform!r}",
                why="not one of the supported bot platforms",
                fix=f"use one of: {', '.join(Platform.values())}",
                status_code=400,
            )

    user = await require_dev_user(request.email)
    user_id = user.id

    await _land_on_the_app(user_id)

    # The seeded platform_user_id is part of the seed CONTRACT (harness clients
    # inject messages as it) — it is returned in the response, never re-derived
    # by consumers.
    platform_user_ids = {
        platform: f"dev-{platform}-{user_id}" for platform in request.platform_links
    }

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
                        "display_name": user.name or request.email,
                    },
                )
                for platform, platform_user_id in platform_user_ids.items()
            )
        )
    except (PlatformAccountTakenError, AccountHasDifferentPlatformError) as e:
        raise link_conflict_error(e) from e

    if request.pro:
        await _grant_dev_pro(user_id)

    await asyncio.gather(
        *(
            TodoService.create_todo(TodoModel(title=f"Sample todo {i + 1}"), user_id)
            for i in range(request.todos)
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
            for i in range(request.conversations)
        ),
    )
    await seed_dev_postmarks(user, request.postmarks)
    await seed_dev_editions(user, request.editions)
    for title in request.notifications:
        await _notify_in_app(user_id, title)

    log.info(
        f"{LogTag.DEV} seeded dev data",
        email=request.email,
        user_id=user_id,
        todos=request.todos,
        conversations=request.conversations,
        postmarks=request.postmarks,
        editions=request.editions,
        platforms=request.platform_links,
        notifications=len(request.notifications),
    )
    return SeedDevDataResponse(
        email=request.email,
        user_id=user_id,
        todos_created=request.todos,
        conversations_created=request.conversations,
        postmarks_created=request.postmarks,
        editions_created=request.editions,
        platforms_linked=request.platform_links,
        platform_user_ids=platform_user_ids,
        pro=request.pro,
        notifications_created=len(request.notifications),
    )


async def _notify_in_app(user_id: str, title: str) -> None:
    """Deliver an in-app notification through the real delivery path, keyed by its title."""
    await notification_service.notify(
        NotificationRequest(
            id=notification_id(user_id, DEV_SEED_NOTIFICATION_KIND, title),
            user_id=user_id,
            source=NotificationSourceEnum.WORKFLOW_COMPLETED,
            channels=[ChannelConfig(channel_type=NotificationChannel.INAPP)],
            content=NotificationContent(title=title, body="Seeded for a dev run"),
        )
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
            status=SubscriptionStatus.ACTIVE,
            next_billing_date=now + timedelta(days=DEV_PRO_TERM_DAYS),
            previous_billing_date=now,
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
    """Remove a dev user and the todos, conversations, projects and subscriptions it owns."""
    user = await require_dev_user(email)
    user_id = user.id

    # Same rule as every other delete path: unregister while the documents still
    # name their Composio triggers. Dev accounts are exactly where orphaned
    # triggers accumulate unnoticed, because nobody is watching that Composio org.
    for todo in await todo_repository.list_for_user(user_id):
        if todo.trigger_subscriptions and todo.id:
            await teardown_subscriptions(todo.id, user_id, reason="user_deleted")

    @unit_of_work
    async def delete_rows() -> DevDeletedCounts:
        await mark_sandbox_dead(user_id)
        return DevDeletedCounts(
            todos=await todo_repository.delete_all_for_user(user_id),
            conversations=len(await conversation_repository.delete_all_for_user(user_id)),
            projects=await project_repository.delete_all_for_user(user_id),
            user=int(await user_repository.delete(user_id)),
        )

    deleted = await delete_rows()
    log.info(
        f"{LogTag.DEV} deleted dev user",
        email=email,
        user_id=user_id,
        todos=deleted.todos,
        conversations=deleted.conversations,
        projects=deleted.projects,
    )
    return DeleteDevUserResponse(email=email, user_id=user_id, deleted=deleted)

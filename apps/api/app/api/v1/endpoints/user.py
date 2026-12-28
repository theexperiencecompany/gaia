import asyncio
from typing import Annotated
from urllib.parse import urlencode

from fastapi import (
    APIRouter,
    Depends,
    File,
    Form,
    HTTPException,
    Request,
    Response,
    UploadFile,
)

from app.api.v1.dependencies.oauth_dependencies import (
    get_account_holder,
    get_current_user,
    get_user_id,
    get_user_timezone_from_preferences,
)
from app.config.settings import settings
from app.config.workos import get_workos_client, with_shared_signing_keys
from app.constants.auth import WOS_SESSION_COOKIE
from app.constants.log_tags import LogTag
from app.db.repositories.users import user_repository
from app.models.card_overlay import CardOverlay
from app.models.chat_channel_models import ChannelPriorityList, ChatChannelOrder
from app.models.mascot_models import Mascot
from app.models.quiet_hours_models import QuietHours
from app.models.user_models import (
    AuthenticatedUser,
    AuthenticatedUserResponse,
    LogoutResponse,
    OnboardingSubdocument,
    ProfilePictureUpload,
    PublicHoloCardResponse,
    UpdateHoloCardColorsResponse,
    UpdateTimezoneResponse,
    UserUpdateResponse,
)
from app.schemas.errors import error_responses
from app.services.account_fs import schedule_account_sync
from app.services.analytics_service import capture
from app.services.delivery.chat_channel import (
    read_channel_order,
    set_chat_channel_priority,
)
from app.services.mobile_device_service import sign_out_phone
from app.services.oauth.oauth_state_service import is_safe_redirect_path
from app.services.onboarding.onboarding_service import get_user_onboarding_status
from app.services.onboarding.profile_card import account_number, member_since
from app.services.quiet_hours import get_quiet_hours
from app.services.user_mascot import get_mascot, set_mascot
from app.services.user_quiet_hours import set_quiet_hours
from app.services.user_service import update_user_profile
from app.services.user_timezone import set_user_timezone
from app.utils.auth_utils import clear_session_cookie
from app.utils.configured import configured
from app.utils.errors import AppError
from app.utils.local_auth_utils import LOCAL_SESSION_COOKIE
from app.utils.mobile_device_tokens import mobile_device_bearer
from app.utils.timezone import is_valid_timezone
from shared.py.analytics import UserId
from shared.py.analytics.catalog.auth import UserLoggedOut
from shared.py.analytics.catalog.settings import ProfileUpdated
from shared.py.wide_events import log

PROFILE_UPDATED = "profile updated"
LOGGED_OUT = "logged out"


router = APIRouter()

#: ``AuthenticatedUser``'s per-auth-path flags — see ``get_me`` for why they are
#: serialized only when set.
_AUTH_PATH_FLAGS = ("impersonated", "bot_authenticated", "dev_bypass")


# exclude_none: the per-auth-path flags and optional profile fields are only
# meaningful when set; the response has always omitted nulls, and clients rely on that.
# evlog-map-disable-next-line audit -- read-only profile lookup, no state change to audit
@router.get("/me", response_model_exclude_none=True)
async def get_me(
    user: Annotated[AuthenticatedUser, Depends(get_account_holder)],
    home_timezone: Annotated[str, Depends(get_user_timezone_from_preferences)],
) -> AuthenticatedUserResponse:
    """Return the signed-in user; the app's session load also stores the browser's zone when none is saved."""
    onboarding_status = await get_user_onboarding_status(user.user_id)

    log.set(
        user={"id": user.user_id, "email": user.email},
        operation="get_me",
    )

    # The auth-path flags are on the wire only when set — a plain session has
    # never sent ``impersonated: false`` — so the False ones stay out here, the
    # same way ``response_model_exclude_none`` keeps the unset document fields out.
    flags = {
        name: True
        for name, value in (
            ("impersonated", user.impersonated),
            ("bot_authenticated", user.bot_authenticated),
            ("dev_bypass", user.dev_bypass),
        )
        if value
    }
    response = AuthenticatedUserResponse.model_validate(
        {
            **user.model_dump(exclude=set(_AUTH_PATH_FLAGS)),
            "timezone": home_timezone,
            **flags,
            "message": "User retrieved successfully",
            "onboarding": onboarding_status,
            "mascot": await get_mascot(user.user_id),
        }
    )

    log.set(outcome="success")
    return response


@router.patch("/me", responses=error_responses({400: "Bad Request"}))
async def update_me(
    user: Annotated[AuthenticatedUser, Depends(get_current_user)],
    name: Annotated[str | None, Form()] = None,
    picture: Annotated[UploadFile | None, File()] = None,
) -> UserUpdateResponse:
    """
    Update the current user's profile information.
    Supports updating name and profile picture.
    """
    user_id = user.user_id
    log.set(
        user={"id": user_id, "email": user.email},
        operation="update_me",
        has_picture_upload=bool(picture and picture.size and picture.size > 0),
    )

    if not user_id or not isinstance(user_id, str):
        raise HTTPException(status_code=400, detail="Invalid user ID")

    # Process profile picture if provided
    picture_upload: ProfilePictureUpload | None = None
    if picture and picture.size and picture.size > 0:
        # Validate file type
        allowed_types = ["image/jpeg", "image/png", "image/gif", "image/webp"]
        if picture.content_type not in allowed_types:
            raise HTTPException(
                status_code=400,
                detail=f"Invalid file type. Allowed types: {', '.join(allowed_types)}",
            )

        # Validate file size (max 5MB)
        max_size = 5 * 1024 * 1024  # 5MB
        if picture.size > max_size:
            raise HTTPException(status_code=400, detail="File size too large. Maximum size is 5MB")

        picture_upload = ProfilePictureUpload(
            data=await picture.read(), content_type=picture.content_type
        )
        log.set(picture_size_bytes=picture.size)

    updated_user = await update_user_profile(user_id=user_id, name=name, picture=picture_upload)

    changed_fields = [
        field
        for field, changed in (("name", name is not None), ("picture", picture_upload is not None))
        if changed
    ]
    log.audit(PROFILE_UPDATED, actor=user_id, changed_fields=changed_fields)
    capture(
        UserId(user_id),
        ProfileUpdated(
            changed_field_count=len(changed_fields),
            has_picture_upload=picture_upload is not None,
        ),
    )
    log.set(outcome="success")
    return updated_user


@router.patch(
    "/name", responses=error_responses({400: "Invalid user ID", 500: "Failed to update name"})
)
async def update_user_name(
    name: Annotated[str, Form()],
    user: Annotated[AuthenticatedUser, Depends(get_current_user)],
) -> UserUpdateResponse:
    """
    Update the user's name. This is the consolidated endpoint for name updates.
    """
    try:
        user_id = user.user_id
        log.set(user={"id": user_id}, operation="update_user_name")

        if not user_id or not isinstance(user_id, str):
            raise HTTPException(status_code=400, detail="Invalid user ID")

        updated_user = await update_user_profile(user_id=user_id, name=name)
        log.audit(PROFILE_UPDATED, actor=user_id, changed_fields=["name"])
        capture(UserId(user_id), ProfileUpdated(changed_field_count=1))
        log.set(outcome="success")
        return updated_user
    except HTTPException:
        raise
    except Exception as e:
        log.error(
            f"{LogTag.API} Error updating user name",
            user_id=user.user_id,
            error_type=type(e).__name__,
            error=str(e),
            exc_info=True,
        )
        raise HTTPException(status_code=500, detail="Failed to update name") from e


@router.patch(
    "/timezone", responses=error_responses({400: "Bad Request", 500: "Failed to update timezone"})
)
async def update_user_timezone(
    user_timezone: Annotated[
        str,
        Form(
            description="User's timezone (e.g., 'America/New_York', 'Asia/Kolkata')",
            alias="timezone",
        ),
    ],
    user_id: Annotated[str, Depends(get_user_id)],
) -> UpdateTimezoneResponse:
    """
    Update user's timezone setting.
    This updates the root-level timezone field for the user.
    """
    try:
        log.set(
            user={"id": user_id},
            operation="update_user_timezone",
            timezone=user_timezone.strip(),
        )
        if not is_valid_timezone(user_timezone.strip()):
            raise HTTPException(
                status_code=400,
                detail=f"Invalid timezone: {user_timezone}. Use standard timezone identifiers like 'America/New_York', 'UTC', 'Asia/Kolkata'",
            )

        await set_user_timezone(user_id, user_timezone.strip())

        schedule_account_sync(user_id)
        log.audit(PROFILE_UPDATED, actor=user_id, changed_fields=["timezone"])
        capture(UserId(user_id), ProfileUpdated(changed_field_count=1))
        log.set(outcome="success")
        return UpdateTimezoneResponse(
            success=True,
            message="Timezone updated successfully",
            timezone=user_timezone.strip(),
        )
    except (HTTPException, AppError):
        raise
    except Exception as e:
        log.error(
            f"{LogTag.API} Error updating timezone",
            user_id=user_id,
            timezone=user_timezone.strip(),
            error_type=type(e).__name__,
            error=str(e),
            exc_info=True,
        )
        raise HTTPException(status_code=500, detail="Failed to update timezone") from e


@router.get(
    "/holo-card/{card_id}",
    responses=error_responses(
        {400: "Invalid card ID", 404: "Card not found", 500: "Failed to fetch holo card data"}
    ),
)
# evlog-map-disable-next-line audit -- read-only public card lookup, no state change to audit
async def get_public_holo_card(card_id: str) -> PublicHoloCardResponse:
    """
    Get public holo card data by card ID (user ID).
    This endpoint is public and doesn't require authentication.
    Returns basic profile info without sensitive data like workflows.
    """
    try:
        log.set(operation="get_public_holo_card", card_id=card_id)

        if not user_repository.is_valid_id(card_id):
            raise HTTPException(status_code=400, detail="Invalid card ID")

        user_doc = await user_repository.get(card_id)

        if not user_doc or user_doc.deletion is not None:
            raise HTTPException(status_code=404, detail="Card not found")

        onboarding = user_doc.onboarding or OnboardingSubdocument()

        # Check if user has completed onboarding
        if not onboarding.house:
            raise HTTPException(status_code=404, detail="Card not found")

        log.set(outcome="success")
        return PublicHoloCardResponse(
            house=onboarding.house,
            personality_phrase=onboarding.personality_phrase,
            user_bio=onboarding.user_bio,
            account_number=await account_number(user_doc),
            member_since=member_since(user_doc),
            name=user_doc.name,
            overlay_color=onboarding.overlay_color,
            overlay_opacity=onboarding.overlay_opacity,
        )

    except HTTPException:
        raise
    except Exception as e:
        log.error(
            f"{LogTag.API} Error fetching holo card",
            card_id=card_id,
            error_type=type(e).__name__,
            error=str(e),
            exc_info=True,
        )
        raise HTTPException(status_code=500, detail="Failed to fetch holo card data") from e


@router.patch(
    "/holo-card/colors",
    responses=error_responses(
        {
            400: "Opacity must be between 0 and 100",
            404: "User not found",
            500: "Failed to update holo card colors",
        }
    ),
)
async def update_holo_card_colors(
    overlay_color: Annotated[CardOverlay, Form(description="Overlay color or gradient")],
    overlay_opacity: Annotated[int, Form(description="Overlay opacity (0-100)")],
    user_id: Annotated[str, Depends(get_user_id)],
) -> UpdateHoloCardColorsResponse:
    """
    Update holo card overlay color and opacity.
    """
    try:
        log.set(
            user={"id": user_id},
            operation="update_holo_card_colors",
            overlay_color=overlay_color,
            overlay_opacity=overlay_opacity,
        )

        # Validate opacity range
        if not 0 <= overlay_opacity <= 100:
            raise HTTPException(status_code=400, detail="Opacity must be between 0 and 100")

        # Update user's onboarding data
        matched = await user_repository.set_holo_card_colors(
            user_id, overlay_color, overlay_opacity
        )

        if not matched:
            raise HTTPException(status_code=404, detail="User not found")

        log.audit(
            PROFILE_UPDATED,
            actor=user_id,
            changed_fields=["overlay_color", "overlay_opacity"],
        )
        capture(UserId(user_id), ProfileUpdated(changed_field_count=2))
        log.set(outcome="success")
        return UpdateHoloCardColorsResponse(
            success=True,
            message="Holo card colors updated successfully",
            overlay_color=overlay_color,
            overlay_opacity=overlay_opacity,
        )

    except HTTPException:
        raise
    except Exception as e:
        log.error(
            f"{LogTag.API} Error updating holo card colors",
            user_id=user_id,
            error_type=type(e).__name__,
            error=str(e),
            exc_info=True,
        )
        raise HTTPException(status_code=500, detail="Failed to update holo card colors") from e


@router.post("/logout", responses=error_responses({401: "Unauthorized", 500: "Logout failed"}))
async def logout(
    request: Request,
    response: Response,
    user: Annotated[AuthenticatedUser, Depends(get_account_holder)],
    return_url: str | None = None,
) -> LogoutResponse:
    """Log the user out and return where the browser goes next.

    return_url, a path on this site, is for switching accounts: the identity
    provider's logout lands on the sign-in page, which then returns there.
    """
    if return_url is not None and not is_safe_redirect_path(return_url):
        raise AppError(
            message="return_url must be a path on this site",
            status_code=422,
            code="invalid_return_url",
        )
    # A phone holds its own token, in every deployment mode, and no cookie.
    phone_token = mobile_device_bearer(request.headers.get("Authorization"))
    if phone_token is not None:
        log.set(operation="logout")
        await sign_out_phone(phone_token)
        capture(UserId(user.user_id), UserLoggedOut())
        log.audit(LOGGED_OUT, actor=user.user_id, mode="phone")
        return LogoutResponse(logout_url=None)
    # Local mode: no hosted session to revoke; the JWT dies with the cookie.
    # This route still passes the auth middleware, so a valid session is
    # required to reach this point.
    if settings.deployment.local_auth:
        log.set(operation="logout")
        log.audit(LOGGED_OUT, actor=user.user_id, mode="local")
        # No logout_url: there is no hosted logout page, so the client stays put
        # and drops its state. The cookie still dies here, not client-side.
        clear_session_cookie(response, request, name=LOCAL_SESSION_COOKIE)
        log.set(outcome="success")
        return LogoutResponse(logout_url=None)

    wos_session = request.cookies.get(WOS_SESSION_COOKIE)

    if not wos_session:
        raise HTTPException(status_code=401, detail="No active session")

    try:
        log.set(operation="logout")

        session = with_shared_signing_keys(
            get_workos_client().user_management.load_sealed_session(
                sealed_session=wos_session,
                cookie_password=configured(
                    settings.WORKOS_COOKIE_PASSWORD, "WORKOS_COOKIE_PASSWORD"
                ),
            )
        )

        if not session:
            raise HTTPException(status_code=401, detail="Invalid session")

        user_email: str | None = user.email
        user_id: str | None = user.user_id

        # The auth model always carries both fields, so an or-flip of this
        # guard is behaviorally unreachable (the mutation gate would never see
        # it red). pragma: no mutate
        if user_email and user_id:  # pragma: no mutate
            capture(UserId(user_id), UserLoggedOut())

        # Verifies the session's JWT synchronously (a key fetch on a cache miss): off the loop.
        logout_url = (
            await asyncio.to_thread(
                session.get_logout_url,
                return_to=f"{settings.FRONTEND_URL}/login?{urlencode({'return_url': return_url})}",
            )
            if return_url
            else await asyncio.to_thread(session.get_logout_url)
        )

        log.audit(LOGGED_OUT, actor=user_id)

        clear_session_cookie(response, request, name=WOS_SESSION_COOKIE)

        log.set(outcome="success")
        return LogoutResponse(logout_url=logout_url)

    except Exception as e:
        log.error(
            f"{LogTag.API} Logout error",
            user_id=user.user_id,
            error_type=type(e).__name__,
            error=str(e),
        )
        raise HTTPException(status_code=500, detail="Logout failed") from e


# evlog-map-disable-next-line audit -- read-only preference lookup, no state change to audit
@router.get("/chat-channel-priority")
async def read_chat_channel_priority(
    user_id: Annotated[str, Depends(get_user_id)],
) -> ChatChannelOrder:
    """The order GAIA picks the one place it reaches the user on."""
    log.set(user={"id": user_id}, operation="read_chat_channel_priority")
    return await read_channel_order(user_id)


@router.patch("/chat-channel-priority")
async def update_chat_channel_priority(
    body: ChannelPriorityList,
    user_id: Annotated[str, Depends(get_user_id)],
) -> ChatChannelOrder:
    """Reorder where GAIA reaches the user first.

    The stored list is the validated one (duplicates collapsed), and it is read
    back so the UI shows what was saved rather than what was sent.
    """
    log.set(user={"id": user_id}, operation="update_chat_channel_priority")
    await set_chat_channel_priority(user_id, body.priority)
    log.audit("chat channel priority updated", actor=user_id, priority=body.priority)
    return await read_channel_order(user_id)


# evlog-map-disable-next-line audit -- read-only preference lookup, no state change to audit
@router.get("/quiet-hours")
async def read_quiet_hours(user_id: Annotated[str, Depends(get_user_id)]) -> QuietHours:
    """The local hours in which GAIA holds what can wait for the morning."""
    log.set(user={"id": user_id}, operation="read_quiet_hours")
    return await get_quiet_hours(user_id)


@router.patch("/quiet-hours")
async def update_quiet_hours(
    body: QuietHours, user_id: Annotated[str, Depends(get_user_id)]
) -> QuietHours:
    """Store the user's quiet hours and echo what was saved."""
    log.set(user={"id": user_id}, operation="update_quiet_hours")
    saved = await set_quiet_hours(user_id, body)
    log.audit("quiet hours updated", actor=user_id, quiet_hours=saved.model_dump())
    return saved


@router.put("/mascot")
async def update_mascot(body: Mascot, user_id: Annotated[str, Depends(get_user_id)]) -> Mascot:
    """Store the user's own GAIA (its name and look) and echo what was saved."""
    log.set(user={"id": user_id}, operation="update_mascot", skin=body.skin)
    saved = await set_mascot(user_id, body)
    log.audit("mascot updated", actor=user_id, skin=saved.skin)
    return saved

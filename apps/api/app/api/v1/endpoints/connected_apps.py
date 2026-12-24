"""Connected apps: the consent decision for an app's OAuth request, and the Settings list."""

from typing import Annotated

from fastapi import APIRouter, Depends

from app.agents.tools.execute.exposure import access_level_categories
from app.api.v1.dependencies.oauth_dependencies import get_user_id
from app.constants.error_codes import (
    ACCESS_NOT_OFFERED,
    CONNECTED_APP_NOT_FOUND,
    CONSENT_REQUEST_EXPIRED,
)
from app.models.connected_app_models import ConnectedAppAccess, ConnectedAppClientDocument
from app.schemas.connected_apps.requests import ApproveConsentRequest, NarrowConnectedAppRequest
from app.schemas.connected_apps.responses import (
    ConnectedAppAccessLevel,
    ConnectedAppIdentity,
    ConnectedAppListResponse,
    ConnectedAppResponse,
    ConsentPromptResponse,
    ConsentRedirectResponse,
)
from app.services.connected_apps import consent, grants
from app.services.connected_apps.clients import client_identity
from app.services.connected_apps.grants import GrantedApp
from app.utils.errors import AppError, create_error
from shared.py.wide_events import log

router = APIRouter(prefix="/connected-apps")


@router.get("/consent/{request_id}")
async def get_consent_prompt(
    request_id: str, user_id: Annotated[str, Depends(get_user_id)]
) -> ConsentPromptResponse:
    """Describe a pending app connection to the signed-in user; 410 once it expired or was decided."""
    log.set(connected_app={"operation": "consent_prompt"}, user={"id": user_id})
    try:
        prompt = await consent.consent_prompt(request_id, user_id)
    except consent.ConsentRequestExpired as expired:
        raise _consent_request_expired() from expired
    log.set_ns("connected_app", client_id=prompt.client_id)
    return ConsentPromptResponse(
        app=ConnectedAppIdentity.model_validate(prompt.identity, from_attributes=True),
        offered=prompt.offered,
        current_access=prompt.current_access,
        requires_upgrade=prompt.requires_upgrade,
        access_levels=[
            ConnectedAppAccessLevel(access=access, allows=categories)
            for access, categories in (await access_level_categories(user_id)).items()
        ],
    )


@router.post("/consent/{request_id}/decline")
async def decline_consent(
    request_id: str, user_id: Annotated[str, Depends(get_user_id)]
) -> ConsentRedirectResponse:
    """Refuse a pending connection and hand back where to send the browser."""
    log.set(connected_app={"operation": "consent_decline"}, user={"id": user_id})
    try:
        redirect_url = await consent.decline(request_id, user_id)
    except consent.ConsentRequestExpired as expired:
        raise _consent_request_expired() from expired
    return ConsentRedirectResponse(redirect_url=redirect_url)


@router.post("/approve")
async def approve_consent(
    payload: ApproveConsentRequest, user_id: Annotated[str, Depends(get_user_id)]
) -> ConsentRedirectResponse:
    """Approve a pending connection and hand back the app's redirect; the paywall gates this path."""
    log.set(
        connected_app={"operation": "consent_approve", "access": payload.access.value},
        user={"id": user_id},
    )
    try:
        redirect_url = await consent.approve(payload.request_id, user_id, payload.access)
    except consent.ConsentRequestExpired as expired:
        raise _consent_request_expired() from expired
    except consent.AccessNotOffered as refused:
        raise create_error(
            "The app did not ask for that much access",
            status_code=422,
            code=ACCESS_NOT_OFFERED,
        ) from refused
    return ConsentRedirectResponse(redirect_url=redirect_url)


@router.get("/grants")
async def list_connected_apps(
    user_id: Annotated[str, Depends(get_user_id)],
) -> ConnectedAppListResponse:
    """List the apps connected to the user's GAIA."""
    log.set(connected_app={"operation": "list"}, user={"id": user_id})
    listed = await grants.list_connected_apps(user_id)
    log.set_ns("connected_app", count=len(listed))
    return ConnectedAppListResponse(apps=[_connected_app(app) for app in listed])


@router.patch("/grants/{grant_id}")
async def narrow_connected_app(
    grant_id: str, payload: NarrowConnectedAppRequest, user_id: Annotated[str, Depends(get_user_id)]
) -> ConnectedAppResponse:
    """Make a connected app read-only; 404 when it is not the user's live connection."""
    log.set(
        connected_app={"operation": "narrow", "grant_id": grant_id, "access": payload.access},
        user={"id": user_id},
    )
    narrowed = await grants.narrow_to_read(user_id, grant_id)
    if narrowed is None:
        raise _not_found()
    return _connected_app(narrowed)


@router.delete("/grants/{grant_id}", status_code=204)
async def disconnect_connected_app(
    grant_id: str, user_id: Annotated[str, Depends(get_user_id)]
) -> None:
    """Disconnect an app now; its live access token stops on its next request. 404 when not live."""
    log.set(connected_app={"operation": "disconnect", "grant_id": grant_id}, user={"id": user_id})
    if not await grants.revoke_grant(user_id, grant_id):
        raise _not_found()


def _identity(client: ConnectedAppClientDocument) -> ConnectedAppIdentity:
    return ConnectedAppIdentity.model_validate(client_identity(client), from_attributes=True)


def _connected_app(app: GrantedApp) -> ConnectedAppResponse:
    return ConnectedAppResponse(
        grant_id=app.grant.id,
        app=_identity(app.client),
        access=ConnectedAppAccess.of(app.grant.scopes),
        connected_at=app.grant.created_at,
        last_used_at=app.grant.last_seen_at,
    )


def _consent_request_expired() -> AppError:
    return create_error(
        "This connection request has expired",
        fix="Go back to the app and connect again",
        status_code=410,
        code=CONSENT_REQUEST_EXPIRED,
    )


def _not_found() -> AppError:
    return create_error("No such connected app", status_code=404, code=CONNECTED_APP_NOT_FOUND)

from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Annotated
from urllib.parse import urlencode

from fastapi import APIRouter, Depends
from fastapi.responses import RedirectResponse
import httpx
from pydantic import BaseModel

from app.api.v1.dependencies.oauth_dependencies import ArrivingBrowser, arriving_browser
from app.config.settings import settings
from app.constants.log_tags import LogTag
from app.constants.platform_links import Platform
from app.models.oauth_models import OAuthStateData
from app.services.oauth.connect_finish import starter_may_finish
from app.services.platform_link_completion import complete_platform_link
from app.utils.errors import AppError
from app.utils.log_identifiers import hash_platform_user_id
from shared.py.wide_events import log


class _SlackAuthedUser(BaseModel):
    id: str | None = None
    access_token: str | None = None


class _TokenResponse(BaseModel):
    """The token body Discord or Slack answers with, limited to the keys either flow reads."""

    access_token: str | None = None
    # Slack answers 200 on a refused exchange and says so here.
    ok: bool | None = None
    error: str | None = None
    # Slack: the user-level token and id live under authed_user, not at the top level.
    authed_user: _SlackAuthedUser | None = None


class _SlackIdentity(BaseModel):
    name: str | None = None


class _UserInfoResponse(BaseModel):
    """The user-info body Discord (users/@me) or Slack (users.identity) answers with."""

    id: str | None = None
    username: str | None = None
    global_name: str | None = None
    user: _SlackIdentity | None = None


def _top_level_access_token(token_data: _TokenResponse) -> str | None:
    return token_data.access_token


def _slack_user_access_token(token_data: _TokenResponse) -> str | None:
    return token_data.authed_user.access_token if token_data.authed_user else None


def _slack_user_id(token_data: _TokenResponse, _access_token: str | None) -> str:
    if token_data.authed_user is None or token_data.authed_user.id is None:
        raise ValueError("Slack token response carries no authed_user.id")
    return token_data.authed_user.id


def _discord_style_profile(user_data: _UserInfoResponse) -> dict[str, str | None]:
    return {
        "username": user_data.username,
        "display_name": user_data.global_name or user_data.username,
    }


def _slack_profile(user_data: _UserInfoResponse) -> dict[str, str | None]:
    name = user_data.user.name if user_data.user else None
    return {"username": name, "display_name": name}


@dataclass(kw_only=True, frozen=True)
class PlatformOAuthConfig:
    """Configuration for platform-specific OAuth flows.

    The provider payloads are validated into ``_TokenResponse`` and
    ``_UserInfoResponse`` as they arrive; those model only the keys the flows
    read, not the providers' full schemas.
    """

    platform: str
    token_url: str
    get_client_id: Callable[[], str | None]
    get_client_secret: Callable[[], str | None]
    get_redirect_uri: Callable[[], str]
    extract_user_id: Callable[[_TokenResponse, str | None], str]
    user_info_url: str | None = None
    extra_token_headers: dict[str, str] = field(default_factory=dict)
    # Where the user-level access token sits in the token response.
    get_user_access_token: Callable[[_TokenResponse], str | None] = _top_level_access_token
    # How the user-info response maps to a profile.
    extract_profile_from_user_info: Callable[[_UserInfoResponse], dict[str, str | None]] = (
        _discord_style_profile
    )


PLATFORM_CONFIGS: dict[Platform, PlatformOAuthConfig] = {
    Platform.DISCORD: PlatformOAuthConfig(
        platform=Platform.DISCORD,
        token_url="https://discord.com/api/oauth2/token",  # nosec B106 - OAuth token URL, not a password
        get_client_id=lambda: settings.DISCORD_OAUTH_CLIENT_ID,
        get_client_secret=lambda: settings.DISCORD_OAUTH_CLIENT_SECRET,
        get_redirect_uri=lambda: settings.DISCORD_OAUTH_REDIRECT_URI,
        user_info_url="https://discord.com/api/users/@me",
        extract_user_id=lambda _token_data, _access_token: "",  # uses user_info_url instead
        extra_token_headers={"Content-Type": "application/x-www-form-urlencoded"},
    ),
    Platform.SLACK: PlatformOAuthConfig(
        platform=Platform.SLACK,
        token_url="https://slack.com/api/oauth.v2.access",  # nosec B106 - OAuth token URL, not a password
        get_client_id=lambda: settings.SLACK_OAUTH_CLIENT_ID,
        get_client_secret=lambda: settings.SLACK_OAUTH_CLIENT_SECRET,
        get_redirect_uri=lambda: settings.SLACK_OAUTH_REDIRECT_URI,
        user_info_url="https://slack.com/api/users.identity",
        extract_user_id=_slack_user_id,
        get_user_access_token=_slack_user_access_token,
        # users.identity returns {"user": {"id": ..., "name": ...}}
        extract_profile_from_user_info=_slack_profile,
    ),
}

router = APIRouter()


def _redirect_url(base: str, path: str, **params: str) -> str:
    """Build a redirect URL, correctly appending query params to a path that may already have them."""
    separator = "&" if "?" in path else "?"
    query = urlencode(params)
    return f"{base}{path}{separator}{query}"


FALLBACK_PATH = "/settings?section=linked-accounts"


def _bounce(path: str, **params: str) -> RedirectResponse:
    return RedirectResponse(url=_redirect_url(settings.FRONTEND_URL, path, **params))


class _CallbackRefused(Exception):
    """A step of the callback turned the user away; ``oauth_error`` names why."""

    def __init__(self, oauth_error: str) -> None:
        super().__init__(oauth_error)
        self.oauth_error = oauth_error


async def _exchange_code(config: PlatformOAuthConfig, code: str) -> _TokenResponse:
    """The provider's token response for ``code``."""
    async with httpx.AsyncClient() as client:
        token_response = await client.post(
            config.token_url,
            data={
                "client_id": config.get_client_id(),
                "client_secret": config.get_client_secret(),
                "code": code,
                "redirect_uri": config.get_redirect_uri(),
                "grant_type": "authorization_code",
            },
            headers=config.extra_token_headers,
        )
    if token_response.status_code != 200:
        log.error(
            f"{LogTag.API} Platform token exchange failed",
            platform=config.platform,
            status_code=token_response.status_code,
            error=token_response.text,
        )
        raise _CallbackRefused("token_failed")
    token_data = _TokenResponse.model_validate(token_response.json())
    # Slack answers 200 with ok=false on a bad exchange.
    if config.platform == Platform.SLACK and not token_data.ok:
        log.error(f"{LogTag.API} Slack OAuth failed", error=token_data.error)
        raise _CallbackRefused("token_failed")
    return token_data


async def _resolve_platform_user(
    config: PlatformOAuthConfig, token_data: _TokenResponse
) -> tuple[str, dict[str, str | None]]:
    """The platform user id and profile, from the token response or the user-info call."""
    access_token = config.get_user_access_token(token_data)
    if not (config.user_info_url and access_token):
        return config.extract_user_id(token_data, access_token), {}

    async with httpx.AsyncClient() as client:
        user_response = await client.get(
            config.user_info_url, headers={"Authorization": f"Bearer {access_token}"}
        )
    if user_response.status_code != 200:
        log.error(
            f"{LogTag.API} Platform user fetch failed",
            platform=config.platform,
            status_code=user_response.status_code,
            error=user_response.text,
        )
        raise _CallbackRefused("user_fetch_failed")
    user_data = _UserInfoResponse.model_validate(user_response.json())
    platform_user_id = (
        user_data.id
        if user_data.id is not None
        else config.extract_user_id(token_data, access_token)
    )
    return platform_user_id, config.extract_profile_from_user_info(user_data)


async def _link_platform_account(
    user_id: str, config: PlatformOAuthConfig, platform_user_id: str, profile: dict[str, str | None]
) -> None:
    try:
        completion = await complete_platform_link(
            user_id, config.platform, platform_user_id, profile=profile or None
        )
    except AppError as e:
        if e.status_code == 409:
            # complete_platform_link already audited the rejection.
            log.set(outcome="already_linked")
            raise _CallbackRefused("already_linked") from e
        log.error(
            f"{LogTag.API} Failed to link account",
            platform=config.platform,
            user_id=user_id,
            error_type=type(e).__name__,
            error=str(e),
        )
        log.audit(
            "platform account link failed",
            actor=user_id,
            resource=hash_platform_user_id(platform_user_id),
            provider=config.platform,
            error_type=type(e).__name__,
        )
        raise _CallbackRefused("failed") from e
    log.audit(
        "platform account linked",
        actor=user_id,
        resource=hash_platform_user_id(platform_user_id),
        provider=config.platform,
        is_new_link=completion.link.is_new_link,
    )


async def _handle_platform_oauth_callback(
    code: str | None,
    state: str | None,
    error: str | None,
    config: PlatformOAuthConfig,
    browser: ArrivingBrowser,
) -> RedirectResponse:
    """Generic OAuth callback handler for all platforms."""
    # Deferred import: deferred import kept out of module load path
    from app.services.oauth import oauth_state_service  # noqa: PLC0415 -- deferred

    if error:
        return _bounce(
            FALLBACK_PATH, oauth_error="cancelled" if error == "access_denied" else "failed"
        )
    if not code or not state:
        return _bounce(FALLBACK_PATH, oauth_error="missing_params")
    state_data: OAuthStateData | None = await oauth_state_service.validate_and_consume_oauth_state(
        state
    )
    # A state opens only the platform its sign-in was started for.
    if not state_data or state_data["integration_id"] != config.platform:
        return _bounce(FALLBACK_PATH, oauth_error="invalid_state")

    user_id = state_data["user_id"]
    redirect_path = state_data["redirect_path"]
    log.set(
        user={"id": user_id},
        platform=config.platform,
        operation="platform_oauth_callback",
    )
    try:
        if not await starter_may_finish(state_data, browser.user, browser.cookies):
            raise _CallbackRefused("not_started_here")
        token_data = await _exchange_code(config, code)
        platform_user_id, profile = await _resolve_platform_user(config, token_data)
        log.set(profile_fields_extracted=list(profile.keys()))
        await _link_platform_account(user_id, config, platform_user_id, profile)
    except _CallbackRefused as refused:
        return _bounce(redirect_path, oauth_error=refused.oauth_error)
    except Exception as e:
        log.set(outcome="failed")
        log.error(
            f"{LogTag.API} Platform OAuth callback error",
            platform=config.platform,
            error_type=type(e).__name__,
            error=str(e),
            exc_info=True,
        )
        return _bounce(redirect_path, oauth_error="failed")

    log.set(outcome="success")
    return _bounce(redirect_path, oauth_success="true", integration=config.platform)


@router.get("/discord/callback", response_class=RedirectResponse)
# evlog-map-disable-next-line audit -- audited at the state change in _handle_platform_oauth_callback
async def discord_oauth_callback(
    browser: Annotated[ArrivingBrowser, Depends(arriving_browser)],
    code: str | None = None,
    state: str | None = None,
    error: str | None = None,
) -> RedirectResponse:
    """Handle Discord OAuth callback."""
    log.set(oauth={"operation": "callback", "provider": "discord", "error_type": error})
    return await _handle_platform_oauth_callback(
        code, state, error, PLATFORM_CONFIGS[Platform.DISCORD], browser
    )


@router.get("/slack/callback", response_class=RedirectResponse)
# evlog-map-disable-next-line audit -- audited at the state change in _handle_platform_oauth_callback
async def slack_oauth_callback(
    browser: Annotated[ArrivingBrowser, Depends(arriving_browser)],
    code: str | None = None,
    state: str | None = None,
    error: str | None = None,
) -> RedirectResponse:
    """Handle Slack OAuth callback."""
    log.set(oauth={"operation": "callback", "provider": "slack", "error_type": error})
    return await _handle_platform_oauth_callback(
        code, state, error, PLATFORM_CONFIGS[Platform.SLACK], browser
    )

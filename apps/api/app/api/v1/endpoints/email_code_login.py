"""Email-code sign-in for the desktop app's own first-launch screen."""

from fastapi import APIRouter, Request

from app.api.v1.middleware.rate_limiter import limiter
from app.constants.auth import (
    EMAIL_CODE_SEND_RATE_LIMIT,
    EMAIL_CODE_VERIFY_RATE_LIMIT,
    OAUTH_FLOW_DESKTOP,
)
from app.models.oauth_models import (
    DesktopSignInResponse,
    EmailCodeRequest,
    EmailCodeSignInRequest,
)
from app.schemas.errors import error_responses
from app.services.oauth import email_code
from app.services.oauth.metrics import OAuthCallbackOutcome, OAuthFlow, observe_oauth_callback
from app.utils.errors import AppError
from shared.py.wide_events import OAuthContext, log

EMAIL_CODE_PROVIDER = "magic_auth"

router = APIRouter()


@router.post(
    "/login/email/desktop",
    status_code=204,
    responses=error_responses({429: "Too many codes sent"}),
)
@limiter.route(EMAIL_CODE_SEND_RATE_LIMIT)
# evlog-map-disable-next-line audit -- pre-auth; the auth event is audited when the code is used
async def send_desktop_email_code(
    request: Request,  # noqa: ARG001 -- slowapi's limit requires request in the handler signature
    body: EmailCodeRequest,
) -> None:
    """Email a six-digit sign-in code. The answer never says whether the address has an account."""
    log.set(
        oauth_flow_type=OAUTH_FLOW_DESKTOP,
        oauth=OAuthContext(operation="authorize", provider=EMAIL_CODE_PROVIDER),
    )
    await email_code.send_code(body.email)


@router.post(
    "/login/email/desktop/verify",
    responses=error_responses({400: "Wrong, expired or used code", 429: "Too many tries"}),
)
@limiter.route(EMAIL_CODE_VERIFY_RATE_LIMIT)
async def verify_desktop_email_code(
    request: Request,  # noqa: ARG001 -- slowapi's limit requires request in the handler signature
    body: EmailCodeSignInRequest,
) -> DesktopSignInResponse:
    """Sign in with an emailed code, creating the account of a new address."""
    log.set(
        oauth_flow_type=OAUTH_FLOW_DESKTOP,
        oauth=OAuthContext(operation="callback", provider=EMAIL_CODE_PROVIDER),
    )
    try:
        signed_in = await email_code.sign_in(body.email, body.code)
    except AppError:
        # A mistyped code is not a sign-in that broke, which is what the alert counts.
        raise
    except Exception:
        observe_oauth_callback(OAuthFlow.LOGIN, OAuthCallbackOutcome.FAILED)
        raise
    log.set(user_id=signed_in.user_id, is_new_user=signed_in.is_new_user)
    log.audit(
        "login succeeded",
        actor=signed_in.user_id,
        flow=OAUTH_FLOW_DESKTOP,
        provider=EMAIL_CODE_PROVIDER,
        is_new_user=signed_in.is_new_user,
    )
    observe_oauth_callback(OAuthFlow.LOGIN, OAuthCallbackOutcome.OK)
    return DesktopSignInResponse(token=signed_in.token, is_new_user=signed_in.is_new_user)

"""Who may finish connecting an app: only the person who started it.

A sign-in ends in whatever browser the provider sends back, so the callback asks for proof that
it is the starter's. Signed in to GAIA as them is proof. With nobody signed in, so is the cookie
GAIA's own connect link left in the browser it was opened in; someone else's session never is.
The phone's sign-in sheet has neither: its callback hands a one-time code to the app, which
finishes under its own session.
"""

from collections.abc import Mapping
import hashlib
import hmac
import secrets

from fastapi import BackgroundTasks
from pydantic import BaseModel, ConfigDict

from app.config.settings import settings
from app.constants.auth import (
    CONNECT_HANDBACK_TTL_SECONDS,
    MOBILE_CONNECT_DEEP_LINK,
    MOBILE_CONNECT_RETURN_PATH,
)
from app.constants.cache import CONNECT_HANDBACK_PREFIX
from app.constants.log_tags import LogTag
from app.db.redis import redis_cache
from app.db.repositories.outbox import outbox_repository
from app.helpers.mcp_helpers import get_mcp_oauth_redirect_uri
from app.models.mcp_config import McpGrant
from app.models.oauth_models import OAuthStateData
from app.models.outbox_models import Owed, ProviderAccountRevoke
from app.models.user_models import AuthenticatedUser
from app.services.integrations.integration_accounts import get_account_record
from app.services.mcp.mcp_client import get_mcp_client
from app.services.mcp.mcp_token_store import oauth_browser_cookie
from app.services.mcp.oauth_callback import complete_oauth
from app.services.oauth.composio_callback import (
    ConnectionCompleted,
    ConnectionRejected,
    complete_composio_connection,
)
from app.services.oauth.oauth_state_service import browser_proof
from app.utils.mcp_oauth_utils import OAuthDiscoveryError, OAuthSecurityError
from shared.py.wide_events import log


def finished_by_starter(
    starter_id: str, visitor: AuthenticatedUser | None, *, opened_link: bool
) -> bool:
    """Whether the finishing browser is signed in as the starter or, with nobody signed in, opened their link."""
    return opened_link if visitor is None else visitor.user_id == starter_id


def note_unrecognised(*, entry: str, integration_id: str, signed_in: bool, refused: bool) -> None:
    """Record a finish nobody could be recognised in, by its way in; never the link or an address."""
    log.warning(
        f"{LogTag.OAUTH} Connection finished by an unrecognised browser",
        connect_entry=entry,
        integration_id=integration_id,
        signed_in=signed_in,
        refused=refused,
    )


async def starter_may_finish(
    state: OAuthStateData, visitor: AuthenticatedUser | None, cookies: Mapping[str, str]
) -> bool:
    """Whether a sign-in's callback goes on; a refused one is logged, and what it opened at Composio removed.

    With the check off everyone goes on, and only the log says who would not have.
    """
    nonce = cookies.get(oauth_browser_cookie(state["integration_id"]))
    opened_link = nonce is not None and hmac.compare_digest(
        state["browser_proof"], browser_proof(nonce)
    )
    if finished_by_starter(state["user_id"], visitor, opened_link=opened_link):
        return True
    if not settings.CONNECT_STARTER_CHECK and state["redirect_path"] == MOBILE_CONNECT_RETURN_PATH:
        # The phone's sheet is never recognised; it hands back once the check is on.
        return True
    refused = settings.CONNECT_STARTER_CHECK
    note_unrecognised(
        entry=state["started_from"],
        integration_id=state["integration_id"],
        signed_in=visitor is not None,
        refused=refused,
    )
    if refused:
        await _discard(state)
    return not refused


async def _discard(state: OAuthStateData) -> None:
    """Have Composio forget the account a refused sign-in opened; one GAIA already holds is left alone."""
    account_id = state["connected_account_id"]
    if not account_id:
        return
    record = await get_account_record(state["user_id"], state["integration_id"])
    if record is not None and record.find_provider_account(account_id):
        return
    owed = Owed(payload=ProviderAccountRevoke(connected_account_id=account_id), key=account_id)
    await outbox_repository.add([owed], user_id=state["user_id"])


async def finish_composio(
    state: OAuthStateData, background_tasks: BackgroundTasks
) -> ConnectionCompleted | ConnectionRejected:
    """Record the account a recognised sign-in opened, in place of the one it reconnects."""
    outcome = await complete_composio_connection(
        state["connected_account_id"],
        expected_user_id=state["user_id"],
        background_tasks=background_tasks,
        replaces_account_id=state["replaces_account_id"],
    )
    if isinstance(outcome, ConnectionRejected) and outcome.reason == "not_authorized":
        await _discard(state)
    return outcome


class HandedBack(BaseModel):
    """A sign-in the phone started, held until the app that started it finishes it."""

    model_config = ConfigDict(frozen=True)

    user_id: str
    integration_id: str
    grant: OAuthStateData | McpGrant


def _handback_key(code: str) -> str:
    return f"{CONNECT_HANDBACK_PREFIX}:{hashlib.sha256(code.encode()).hexdigest()}"


async def hand_back(held: HandedBack) -> str:
    """Hold a finished sign-in and return the address that takes its one-time code to the app."""
    code = secrets.token_urlsafe(32)  # pragma: no mutate — more is as good
    await redis_cache.client.setex(
        _handback_key(code), CONNECT_HANDBACK_TTL_SECONDS, held.model_dump_json()
    )
    return f"{MOBILE_CONNECT_DEEP_LINK}?handback={code}"


async def finish_handed_back(
    code: str, visitor: AuthenticatedUser, background_tasks: BackgroundTasks
) -> str | None:
    """Finish a sign-in the phone app brings back; the integration connected, or None when it was not.

    The code is spent on first use, whoever brings it.
    """
    stored = await redis_cache.client.getdel(_handback_key(code))
    if stored is None:
        return None
    held = HandedBack.model_validate_json(stored)
    if visitor.user_id != held.user_id:
        note_unrecognised(
            entry="phone", integration_id=held.integration_id, signed_in=True, refused=True
        )
        if not isinstance(held.grant, McpGrant):
            await _discard(held.grant)
        return None
    if not isinstance(held.grant, McpGrant):
        outcome = await finish_composio(held.grant, background_tasks)
        return held.integration_id if isinstance(outcome, ConnectionCompleted) else None
    try:
        await complete_oauth(
            await get_mcp_client(user_id=held.user_id),
            user_id=held.user_id,
            integration_id=held.integration_id,
            grant=held.grant,
            redirect_uri=get_mcp_oauth_redirect_uri(),
        )
    except (OAuthDiscoveryError, OAuthSecurityError) as refused:
        log.warning(
            f"{LogTag.OAUTH} MCP sign-in refused",
            integration_id=held.integration_id,
            error=str(refused),
        )
        return None
    return held.integration_id

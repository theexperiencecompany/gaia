"""Surfacing an integration the user has to (re)connect, and the agent copy for it.

The card and the copy are one operation, never two: the UI wording promises a
connect button "has been shown to the user", so anything that produces it must
also produce the card.

The wording depends on the client: UI clients render a connect card, so the
agent text points at it; bots need a link inline. An OAuth-capable MCP
integration also gets its standalone provider authorization URL, so the user
can (re)connect even when the card is not visible. A token-only MCP server
says plainly that no such URL exists. A background run has no user present, so
it is told to record the gap and carry on.
"""

from typing import Literal, NamedTuple
from uuid import uuid4

from langgraph.config import get_config

from app.agents.tools.run_record import block_integration, is_integration_blocked
from app.config.oauth_config import get_integration_by_id, integrations_for_provider
from app.config.settings import settings
from app.constants.chat import INTEGRATION_CONNECTION_CARD
from app.constants.connectors import CONNECTOR_CHAT_CONNECT_TASK, MANAGED_BY_CONNECTOR
from app.constants.integrations import (
    ACCOUNT_NEEDS_RECONNECT_HINT,
    MANAGED_BY_MCP,
    ConnectMode,
)
from app.constants.waits import WaitCondition
from app.db.repositories.user_integrations import user_integration_repository
from app.helpers.mcp_helpers import get_mcp_oauth_redirect_uri
from app.models.agent_models import (
    AgentConfigurableView,
    current_stream_writer,
    read_agent_configurable,
)
from app.models.chat_models import SourceCategory
from app.models.connector_auth import AuthMethod, CliLoginAuth, KeyAuth
from app.models.connector_models import ConnectorSpec
from app.models.integration_card_models import (
    IntegrationConnectionData,
    ReconnectAccount,
)
from app.models.integration_models import IntegrationAccount
from app.models.oauth_models import OAuthIntegration
from app.models.tool_card_registry import tool_card
from app.schemas.vault import ConnectorKeyTarget, McpTokenTarget
from app.services.connect_link_service import build_connect_link_url
from app.services.connectors.chat_notice import tell_secret_link
from app.services.conversation.integration_log import record_integration_needed
from app.services.integrations.integration_resolver import IntegrationResolver
from app.services.integrations.surface_choice import preferred_surface
from app.services.mcp.mcp_client import get_mcp_client
from app.services.mcp.mcp_oauth import build_oauth_auth_url
from app.services.vault.request_links import link_for, open_request
from app.services.wait_service import wait_for_user
from app.utils.redis_utils import RedisPoolManager
from app.workers.queue import enqueue_worker_job
from shared.py.wide_events import log


def _current_run() -> AgentConfigurableView | None:
    """Read the active graph run's configurable (source category, execution mode).

    Uses LangGraph's ambient config (same mechanism as get_stream_writer), so
    no config threading is needed. Returns None outside a runnable context.
    """
    try:
        config = get_config()
    except RuntimeError:
        return None
    return read_agent_configurable(config)


async def _log_need(user_id: str, integration_id: str, integration_name: str) -> None:
    """Log the need on a conversation the step runs, so the connect continues its work."""
    run = _current_run()
    if run is None or run.conversation_step is None or not run.thread_id:
        return
    await record_integration_needed(
        run.conversation_step, run.thread_id, user_id, integration_id, integration_name
    )


class _StandaloneAuth(NamedTuple):
    """Whether an MCP integration can hand the model a provider OAuth URL, and what it is."""

    kind: Literal["oauth", "token_only", "unavailable", "connector", "not_mcp"]
    url: str | None = None
    card_offer: str | None = None
    connector: ConnectorSpec | None = None


def _key_labels(method: KeyAuth) -> str:
    return " and ".join(field.label for field in method.fields)


def _auth_method_phrase(method: AuthMethod) -> str:
    if isinstance(method, CliLoginAuth):
        return "sign in through the CLI's own login"
    return f"enter the {_key_labels(method)}"


def _connector_card_offer(spec: ConnectorSpec) -> str:
    """Say what the connect card of spec offers, in the card's own order, for the agent to relay."""
    first, *others = spec.auth
    if not others and isinstance(first, KeyAuth):
        return f"asks them for the {_key_labels(first)}"
    alternatives = " or ".join(_auth_method_phrase(method) for method in others)
    return f"lets them {_auth_method_phrase(first)} (the default) or {alternatives} instead"


async def _standalone_mcp_auth(
    user_id: str, integration_id: str, *, build_url: bool
) -> _StandaloneAuth:
    """Build the provider authorization URL for an OAuth MCP integration, or say why not.

    Only MCP has one. A bearer server has no OAuth endpoint, so callers must never
    offer it a login link. build_url=False classifies without paying for OAuth
    discovery or minting a state nobody will spend (a background run, a chat app).
    """
    try:
        resolved = await IntegrationResolver.resolve(integration_id)
        if (
            resolved is not None
            and resolved.managed_by == MANAGED_BY_CONNECTOR
            and resolved.connector_config is not None
        ):
            return _StandaloneAuth(
                kind="connector",
                card_offer=_connector_card_offer(resolved.connector_config),
                connector=resolved.connector_config,
            )
        if resolved is None or resolved.managed_by != MANAGED_BY_MCP or resolved.mcp_config is None:
            return _StandaloneAuth(kind="not_mcp")
        if resolved.auth_type == "bearer":
            return _StandaloneAuth(kind="token_only")
        if not resolved.requires_auth:
            return _StandaloneAuth(kind="not_mcp")
        if not build_url:
            return _StandaloneAuth(kind="oauth")

        mcp_client = await get_mcp_client(user_id=user_id)
        auth_url = await build_oauth_auth_url(
            mcp_client.token_store,
            integration_id=integration_id,
            redirect_uri=get_mcp_oauth_redirect_uri(),
            redirect_path="/integrations",
        )
        return _StandaloneAuth(kind="oauth", url=auth_url)
    except Exception as e:
        log.warning(
            "MCP standalone authorization URL unavailable",
            integration_id=integration_id,
            error_type=type(e).__name__,
            error=str(e),
        )
        return _StandaloneAuth(kind="unavailable")


class _Ask(NamedTuple):
    """What the user is asked to do, as the card says it and as the agent is told."""

    card: str
    lead: str
    verb: str
    gap: str
    button: str


def _ask(mode: ConnectMode, expired: bool, name: str, account: str | None) -> _Ask:
    if account is not None:
        return _Ask(
            card=f"Your {name} account {account} lost its connection. Sign in as {account} "
            "again to keep using it.",
            lead=f"The user's {name} account {account} lost its connection and must be signed "
            f"in again. {ACCOUNT_NEEDS_RECONNECT_HINT}",
            verb="reconnect",
            gap=f"the {name} account {account} lost its connection",
            button="reconnect button",
        )
    if mode is ConnectMode.ADD_ACCOUNT:
        return _Ask(
            card=f"Add another {name} account. Sign in with the account you want to add.",
            lead=f"The user wants to add another {name} account; their current accounts stay "
            "connected.",
            verb="add another account to",
            gap=f"another {name} account was not added",
            button="button to add the account",
        )
    if mode is ConnectMode.RECONNECT and not expired:
        return _Ask(
            card=f"Your {name} connection needs fresh authorization. Reauthorize to keep using it.",
            lead=f"The user's {name} connection needs fresh authorization; they need to "
            "reconnect to refresh access.",
            verb="reconnect",
            gap=f"the {name} connection needs a refresh",
            button="reconnect button",
        )
    if expired:
        return _Ask(
            card=f"Your {name} connection expired. Sign in again to keep using it.",
            lead=f"The user's {name} connection EXPIRED. They had it connected and the "
            f"access has since died, so they must sign in again. Do NOT tell them to connect "
            f"{name} for the first time.",
            verb="reconnect",
            gap=f"the {name} connection expired",
            button="reconnect button",
        )
    return _Ask(
        card=f"To use {name} features, please connect your account first.",
        lead=f"{name} needs to be connected.",
        verb="connect",
        gap=f"{name} is not connected",
        button="connect button",
    )


async def _connected_account_names(user_id: str, integration_id: str) -> list[str]:
    """Name the accounts already connected, primary first, for a card adding another."""
    record = await user_integration_repository.get_for_user(user_id, integration_id)
    if record is None:
        return []
    ordered = sorted(record.accounts, key=lambda a: a.id != record.primary_account_id)
    return [a.display_name for a in ordered]


class _Prompt(NamedTuple):
    """The facts every channel-specific instruction needs."""

    ask: _Ask
    integration_id: str
    integration_name: str
    user_id: str
    account: IntegrationAccount | None
    auth: _StandaloneAuth
    integrations_url: str
    conversation_id: str | None
    # Names this run's ask, so a replayed tool call tells the user once.
    ask_id: str


def _background_message(prompt: _Prompt) -> str:
    """Record the gap and carry on: a background run has nobody to act."""
    ask = prompt.ask
    if prompt.auth.kind == "token_only":
        return (
            f"{ask.lead} This integration authenticates with an API key, so no standalone "
            "authorization URL exists. This is a background run and no user is present to "
            f"enter it, so retrying {prompt.integration_name} this run cannot succeed. Record in "
            f"your result that {ask.gap} and that the user must enter the API key at "
            f"{prompt.integrations_url}, then carry on with the rest of the task."
        )
    if prompt.auth.kind in ("unavailable", "connector"):
        return (
            f"{ask.lead} No standalone authorization URL is available for this integration. "
            "This is a background run and no user is present, so retrying "
            f"{prompt.integration_name} this run cannot succeed. Record in your result that "
            f"{ask.gap} (the user can {ask.verb} it at {prompt.integrations_url}), then carry on "
            "with the rest of the task."
        )
    return (
        f"{ask.lead} This is a background run and no user is present to {ask.verb} it, so "
        f"retrying {prompt.integration_name} this run cannot succeed. Record in your result that "
        f"{ask.gap} (the user can {ask.verb} it at {prompt.integrations_url}), then carry on with "
        "the rest of the task."
    )


# The card asks on its own; words asking again go stale the moment the user acts on it.
_NO_ASK = "never ask them to connect, paste or click anything, and never mention the card."


def _stop_note(integration_name: str) -> str:
    """Tell the agent to end the integration's part of the run: the user's action starts a new turn."""
    return (
        f"Nothing more can be done with {integration_name} until they do, so do not "
        f"call any {integration_name} tool again this run. The work picks up by itself "
        "once they do, so finish the rest of the task and say in a few words what will happen "
        "then."
    )


def _ui_message(prompt: _Prompt) -> str:
    """Point at the card a UI client renders, relaying any standalone URL, and end the integration's part of the run."""
    ask = prompt.ask
    stop = _stop_note(prompt.integration_name)
    if prompt.auth.kind == "oauth" and prompt.auth.url:
        return (
            f"{ask.lead} A {ask.button} has been shown to the user, and a standalone "
            f"authorization URL is available: {prompt.auth.url}. Relay that URL verbatim as a "
            f"clickable link so the user can {ask.verb} even if the card is not visible. {stop}"
        )
    if prompt.auth.kind == "token_only":
        return (
            f"{ask.lead} This integration authenticates with an API key, so no standalone "
            f"authorization URL exists. A {ask.button} has been shown to the user, and the card "
            f"asks for the key itself, so {_NO_ASK} {stop}"
        )
    if prompt.auth.kind == "connector":
        return (
            f"{ask.lead} A {ask.button} has been shown to the user. The card "
            f"{prompt.auth.card_offer}, so {_NO_ASK} {stop}"
        )
    if prompt.auth.kind == "unavailable":
        return (
            f"{ask.lead} A {ask.button} has been shown to the user, but no standalone "
            f"authorization URL is available right now. The card asks them itself, so {_NO_ASK} "
            f"{stop}"
        )
    return (
        f"{ask.lead} A {ask.button} has been shown to the user, so do NOT include any URL in "
        f"your reply, the UI card handles it. The card asks them itself, so {_NO_ASK} {stop}"
    )


async def _offer_connector_in_chat(
    prompt: _Prompt, spec: ConnectorSpec, conversation_id: str
) -> str:
    """Send the chat user their way to connect a connector, and tell the agent not to repeat it.

    The key page's link goes now, ahead of the run's end. A CLI sign-in takes seconds to
    produce its link, so a worker job starts it and tells it as it comes.
    """
    if isinstance(spec.auth[0], CliLoginAuth):
        await enqueue_worker_job(
            await RedisPoolManager.get_pool(),
            CONNECTOR_CHAT_CONNECT_TASK,
            prompt.user_id,
            conversation_id,
            prompt.integration_id,
        )
        sent = "sign-in link"
    else:
        await _send_secret_link(
            prompt, ConnectorKeyTarget(integration_id=prompt.integration_id), conversation_id
        )
        sent = "link where they add their key"
    return (
        f"{prompt.ask.lead} The {sent} is being sent to the user in this chat, so "
        f"{_NO_ASK} Do not repeat the link. {_stop_note(prompt.integration_name)}"
    )


async def _send_secret_link(
    prompt: _Prompt, target: ConnectorKeyTarget | McpTokenTarget, conversation_id: str
) -> None:
    """Send the chat user the short link to the page where the key or token goes."""
    request = await open_request(
        prompt.user_id,
        target,
        f"to connect {prompt.integration_name} to GAIA",
        conversation_id,
        by_link=True,
    )
    await tell_secret_link(
        conversation_id,
        prompt.user_id,
        f"Connect {prompt.integration_name}",
        prompt.ask_id,
        await link_for(request),
    )


async def _text_only_message(prompt: _Prompt) -> str:
    """Inline what a bot user needs: the login-free connect link or the integrations page."""
    ask = prompt.ask
    if prompt.auth.kind == "token_only" and prompt.conversation_id is not None:
        await _send_secret_link(
            prompt, McpTokenTarget(integration_id=prompt.integration_id), prompt.conversation_id
        )
        return (
            f"{ask.lead} The link where they add the API token is being sent to the user in "
            f"this chat, so {_NO_ASK} Do not repeat the link. {_stop_note(prompt.integration_name)}"
        )
    if prompt.auth.kind == "token_only":
        return (
            f"{ask.lead} This integration authenticates with an API key, so no standalone "
            "authorization URL exists. The user is on a text-only platform (no UI); ask them "
            f"to open {prompt.integrations_url} and enter the API key to connect "
            f"{prompt.integration_name} there."
        )
    if prompt.auth.kind == "connector":
        if prompt.auth.connector is not None and prompt.conversation_id is not None:
            return await _offer_connector_in_chat(
                prompt, prompt.auth.connector, prompt.conversation_id
            )
        return (
            f"{ask.lead} No standalone authorization URL is available for this integration. "
            f"The user is on a text-only platform (no UI); ask them to open "
            f"{prompt.integrations_url} and {ask.verb} {prompt.integration_name} there."
        )
    connect_url = await build_connect_link_url(
        prompt.user_id, prompt.integration_id, prompt.account.id if prompt.account else None
    )
    if not connect_url:
        return (
            f"{ask.lead} The user is on a text-only platform (no UI). Ask them to open "
            f"{prompt.integrations_url} and {ask.verb} {prompt.integration_name} there."
        )
    return (
        f"{ask.lead} The user is on a text-only platform (no UI). "
        f"Include this URL verbatim in your result so the comms agent can relay it to the user, "
        f"and tell them it is valid for 1 hour: {connect_url}"
    )


async def _block_for_run(run: AgentConfigurableView | None, integration_id: str) -> bool:
    """Block the integration for the rest of the run; False when the run already asked once.

    invoke_tool refuses a blocked integration's calls, so the stop the agent is told
    about does not depend on the model obeying it.
    """
    if run is None or not run.stream_id:
        return True
    return await block_integration(run.stream_id, integration_id)


async def _sibling_already_asked(
    run: AgentConfigurableView | None, integration_id: str
) -> OAuthIntegration | None:
    """Return the integration for the same provider whose card this run already showed, if any."""
    integration = get_integration_by_id(integration_id)
    if run is None or not run.stream_id or integration is None:
        return None
    for sibling in integrations_for_provider(integration.provider_key):
        if sibling.id != integration_id and await is_integration_blocked(run.stream_id, sibling.id):
            return sibling
    return None


async def request_integration_connection(
    integration_id: str,
    integration_name: str,
    user_id: str,
    *,
    mode: ConnectMode = ConnectMode.CONNECT,
    account: IntegrationAccount | None = None,
) -> str:
    """Show the connect card for mode and return the agent instruction.

    In the app an OAuth MCP integration also yields its standalone provider URL; a chat
    app gets the single-use connect link instead, and a token-only MCP server the
    integrations page. A background run gets the integrations page and carries on.
    """
    # Only Composio grants ever reach the ``expired`` status, so MCP integrations
    # fall through to the never-connected wording without needing a special case.
    run = _current_run()
    if mode is ConnectMode.CONNECT and (
        surface := preferred_surface(integration_id, run.user_request if run else None)
    ):
        return await request_integration_connection(
            surface.id, surface.name, user_id, account=account
        )
    expired = await user_integration_repository.is_expired(user_id, integration_id)
    ask = _ask(mode, expired, integration_name, account.display_name if account else None)
    source_category = run.source_category if run is not None else None
    adding = mode is ConnectMode.ADD_ACCOUNT
    if not adding and (sibling := await _sibling_already_asked(run, integration_id)):
        return (
            f"This run already asked the user to connect {sibling.name} ('{sibling.id}'), which "
            f"reaches the same provider as {integration_name}, so no second card was shown. Use "
            f"'{sibling.id}' once it is connected; offer {integration_name} only if the user asks "
            "for it by name."
        )
    first_ask = await _block_for_run(run, integration_id) if not adding else True

    # None means no runnable context at all (e.g. the dev direct-invocation
    # endpoints), so there is no stream for a card to travel on. A run shows
    # one card per integration however many calls hit the gap.
    if source_category is not None and first_ask:
        await wait_for_user(
            run, user_id, WaitCondition.INTEGRATION_CONNECTED, integration_id, integration_name
        )
        card = IntegrationConnectionData(
            integration_id=integration_id,
            integration_name=integration_name,
            expired=not adding
            and (expired or mode is ConnectMode.RECONNECT or account is not None),
            add_account=adding,
            message=ask.card,
            connected_accounts=(
                await _connected_account_names(user_id, integration_id) if adding else []
            ),
            reconnect_account=(
                ReconnectAccount(id=account.id, name=account.display_name) if account else None
            ),
        )
        current_stream_writer()(tool_card(INTEGRATION_CONNECTION_CARD, card))

    if first_ask:
        await _log_need(user_id, integration_id, integration_name)

    # Login-required but permanent: the fallback when no single-use link applies.
    integrations_url = f"{settings.FRONTEND_URL.rstrip('/')}/integrations"
    background = run is not None and run.execution_mode == "background"
    # Only a card shows the provider URL; a chat app gets the connect link, which starts its own flow.
    shows_card = source_category == SourceCategory.UI.value
    auth = await _standalone_mcp_auth(
        user_id, integration_id, build_url=shows_card and not background
    )
    prompt = _Prompt(
        ask=ask,
        integration_id=integration_id,
        integration_name=integration_name,
        user_id=user_id,
        account=account,
        auth=auth,
        integrations_url=integrations_url,
        conversation_id=run.conversation_id if run else None,
        ask_id=f"{run.stream_id}:{integration_id}" if run and run.stream_id else uuid4().hex,
    )

    if background:
        return _background_message(prompt)
    if shows_card:
        return _ui_message(prompt)
    return await _text_only_message(prompt)

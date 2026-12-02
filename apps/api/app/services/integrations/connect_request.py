"""Surface an integration the user has to (re)connect: the card, the run's block, the agent copy.

The card and the copy are one operation, never two: the UI wording promises a
connect button "has been shown to the user", so anything that produces it must
also produce the card.
"""

from uuid import uuid4

from langgraph.config import get_config

from app.agents.tools.run_record import block_integration, is_integration_blocked
from app.config.settings import settings
from app.constants.chat import INTEGRATION_CONNECTION_CARD
from app.constants.integrations import ConnectMode
from app.constants.waits import WaitCondition
from app.db.repositories.user_integrations import user_integration_repository
from app.models.agent_models import (
    AgentConfigurableView,
    current_stream_writer,
    read_agent_configurable,
)
from app.models.chat_models import SourceCategory
from app.models.integration_card_models import (
    IntegrationConnectionData,
    ReconnectAccount,
)
from app.models.integration_models import IntegrationAccount
from app.models.oauth_models import OAuthIntegration
from app.models.tool_card_registry import tool_card
from app.services.conversation.integration_log import record_integration_needed
from app.services.integrations.catalog_lookup import preferred_surface, sibling_surfaces
from app.services.integrations.connect_copy import (
    ConnectPrompt,
    ask_for,
    background_message,
    renewal_for,
    text_only_message,
    ui_message,
)
from app.services.integrations.standalone_auth import standalone_mcp_auth
from app.services.wait_service import wait_for_user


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


async def _connected_account_names(user_id: str, integration_id: str) -> list[str]:
    """Name the accounts already connected, primary first, for a card adding another."""
    record = await user_integration_repository.get_for_user(user_id, integration_id)
    if record is None:
        return []
    ordered = sorted(record.accounts, key=lambda a: a.id != record.primary_account_id)
    return [a.display_name for a in ordered]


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
    if run is None or not run.stream_id:
        return None
    for sibling in sibling_surfaces(integration_id):
        if await is_integration_blocked(run.stream_id, sibling.id):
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
    source_category = run.source_category if run is not None else None
    adding = mode is ConnectMode.ADD_ACCOUNT
    if not adding and (sibling := await _sibling_already_asked(run, integration_id)):
        return (
            f"This run already asked the user to connect {sibling.name} ('{sibling.id}'), which "
            f"reaches the same provider as {integration_name}, so no second card was shown. Use "
            f"'{sibling.id}' once it is connected; offer {integration_name} only if the user asks "
            "for it by name."
        )
    background = run is not None and run.execution_mode == "background"
    # Only a card shows the provider URL; a chat app gets the connect link, which starts its own flow.
    shows_card = source_category == SourceCategory.UI.value
    auth = await standalone_mcp_auth(
        user_id, integration_id, build_url=shows_card and not background
    )
    ask = ask_for(
        mode,
        expired,
        integration_name,
        account.display_name if account else None,
        renewal_for(auth.connector),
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
    prompt = ConnectPrompt(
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
        return background_message(prompt)
    if shows_card:
        return ui_message(prompt)
    return await text_only_message(prompt)
